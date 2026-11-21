"""Sequentially dub every video lecture in a LinkedIn Learning whole-course
translation batch, unattended — using a Vietnamese translation the user
already supplied for the ENTIRE course up front (pasted from an external AI),
never the manual per-lecture pause a human would otherwise have to answer.

One lecture at a time (never parallel) — matches the resource assumptions
`app/course_batch.py` (Udemy's equivalent) already makes, and the same
reasoning applies here unchanged (see CLAUDE.md "Render speed tuning").
Reuses `run_live_sync_job` unmodified by constructing a synthetic,
unregistered `Job` per lecture, exactly like `course_batch.py` does — the
only real divergence is the job is built with `ai_auto=False,
auto_translate=False` (forces `run_live_sync_job`'s manual/awaiting_translation
branch), and this module's wrapped `progress_cb` applies the pre-supplied
translation the INSTANT that stage fires, via
`app.dub_helpers.apply_manual_translation` — the same function
`POST /api/jobs/{id}/translation` uses for a real human paste. No changes to
`run_live_sync_job` were needed to support this.
"""
from __future__ import annotations

import asyncio
from typing import Optional

from app import linkedin_translate_batches as batches
from app import live_sync as _live_sync
from app.run_context import cleanup_run_dir, create_run_dir

running_translate_batches: set[str] = set()
# Task references so a running batch can actually be cancelled
# (POST /api/linkedin-learning/translate-batch/{course_id}/cancel) —
# running_translate_batches above is only a re-entrancy dedupe guard.
translate_batch_tasks: dict[str, asyncio.Task] = {}


def track_translate_batch_task(course_id: str, task: asyncio.Task) -> asyncio.Task:
    translate_batch_tasks[course_id] = task

    def _forget(done_task: asyncio.Task, cid: str = course_id) -> None:
        if translate_batch_tasks.get(cid) is done_task:
            translate_batch_tasks.pop(cid, None)

    task.add_done_callback(_forget)
    return task


def _resolve_cookie_info(
    cookie_ref: Optional[str],
    cookie_refs: dict,
    source: str = "linkedin_learning",
) -> tuple[Optional[str], Optional[str]]:
    """Explicit cookie_ref first; otherwise fall back to whatever LinkedIn
    cookies are currently usable on disk.

    `export_translate_batch` (routes_linkedin_translate.py) persists the RAW
    cookie_ref request param into state — which is None in the common case
    where the user relied on the dashboard's "auto-reuse latest cookies"
    fallback instead of explicitly picking one. Without this fallback here
    too, every synthetic job this orchestrator builds would silently run
    with cookies_file=None — no LinkedIn authentication at all — and every
    single lecture would fail identically ("Audio download failed for live
    sync fallback"), because neither subtitle nor full-video download can
    reach Business-only LinkedIn Learning content unauthenticated. Found via
    a real run: export succeeded (its own cookie resolution already had this
    fallback), but every one of 12 lectures then failed at run time.
    """
    if source != "linkedin_learning":
        return _resolve_non_linkedin_cookies(cookie_ref, cookie_refs, source)

    if cookie_ref:
        info = cookie_refs.get(cookie_ref)
        if info and info.get("path"):
            return info.get("path"), info.get("user_agent")

    from app.routes_linkedin_course import find_latest_usable_linkedin_cookies
    return find_latest_usable_linkedin_cookies()


def _resolve_non_linkedin_cookies(
    cookie_ref: Optional[str], cookie_refs: dict, source: str
) -> tuple[Optional[str], Optional[str]]:
    """Lô "danh sách link" có thể trộn nguồn (Coursera, YouTube, Udemy...).

    Cookie_ref chỉ được dùng khi đúng domain của nguồn bài đó — dashboard giữ
    MỘT ref chung cho mọi nền tảng, nên ref Udemy cũ không được lọt sang bài
    Coursera. Nguồn cần đăng nhập (Udemy...) rơi về cookies còn dùng được gần
    nhất trên đĩa; nguồn không cần cookies (Coursera học thử, YouTube) chạy
    ẩn danh."""
    from app.cookies import cookie_file_matches_source

    if cookie_ref:
        info = cookie_refs.get(cookie_ref) or {}
        path = info.get("path")
        if path and cookie_file_matches_source(path, source):
            return path, info.get("user_agent")

    from app.cookie_registry import PLATFORM_FOR_SOURCE, find_usable_cookies
    platform = PLATFORM_FOR_SOURCE.get(source)
    if not platform:
        return None, None
    from app.main import COOKIES_DIR
    usable = find_usable_cookies(COOKIES_DIR, platform)
    if not usable:
        return None, None
    return usable.get("path"), usable.get("user_agent")


def lecture_source(lecture: dict) -> str:
    # Lô cũ (chỉ LinkedIn) không lưu "source" theo từng bài.
    return lecture.get("source") or "linkedin_learning"


def _synthetic_job_for_lecture(state: dict, lecture: dict, cookie_refs: dict):
    from app.main import Job  # local import to avoid a circular import at module load time

    settings = state["settings"]
    source = lecture_source(lecture)
    cookies_file, user_agent = _resolve_cookie_info(state.get("cookie_ref"), cookie_refs, source)
    prefix = "li-translate" if source == "linkedin_learning" else "list-translate"
    return Job(
        job_id=f"{prefix}-{state['course_id']}-{lecture['lecture_id']}",
        url=lecture["url"],
        cookies_file=cookies_file,
        user_agent=user_agent,
        source=source,
        tts_engine=settings["tts_engine"],
        voice=settings["voice"] or None,
        content_mode=settings["content_mode"],
        ai_auto=False,            # manual path — translation is already known, never AI-auto
        # Bài không lấy được phụ đề lúc xuất (0 dòng trong file) thì không có
        # bản dịch nào để áp — chạy Whisper + dịch tự động thay vì ra bản câm.
        auto_translate=not lecture.get("segment_count"),
        output_mode="live_sync",  # never download the full video
        force_rebuild_live_sync=False,
        use_cache=True,           # lets a cached subtitle (from export's own fetch) short-circuit re-download
        create_quiz=settings.get("quiz_enabled", True),
    )


async def run_lecture_translate_batch(output_dir: str, base_dir: str, course_id: str, cookie_refs: dict) -> None:
    """Process every pending lecture in `course_id`'s translate batch, in
    curriculum order, applying each lecture's pre-supplied translation the
    moment its job reaches `awaiting_translation` — no human interaction.

    Idempotent and safe to call again at any time (after a partial run, an
    error, or a server restart) — already-`done` lectures are skipped, and a
    cache hit short-circuits TTS even for a lecture another job already
    produced a manifest for under matching settings.
    """
    from app.main import run_live_sync_job, _kill_job_subprocesses  # local import: avoid circular import
    from app.dub_helpers import apply_manual_translation

    if course_id in running_translate_batches:
        return
    running_translate_batches.add(course_id)
    try:
        state = batches.load_translate_batch(output_dir, course_id)
        if state is None:
            return

        for lecture in state["lectures"]:
            if lecture["status"] == "done":
                continue

            job = _synthetic_job_for_lecture(state, lecture, cookie_refs)
            expected_count = lecture.get("segment_count", 0)
            translation_text = lecture.get("translation_text") or ""

            cached = _live_sync.get_cached_manifest(
                output_dir, job.download_url, state["settings"], source=job.source
            )
            if cached:
                batches.set_lecture_status(
                    output_dir, course_id, lecture["lecture_id"], "done",
                    sync_id=cached["sync_id"],
                )
                continue

            batches.mark_lecture_running(output_dir, course_id, lecture["lecture_id"])
            run_dir = create_run_dir(base_dir)

            async def progress_cb(
                stage, pct, msg, meta=None,
                _lecture_id=lecture["lecture_id"], _job=job,
                _expected=expected_count, _text=translation_text,
            ):
                _job.update(stage, pct, msg, meta)
                batches.set_lecture_progress(output_dir, course_id, _lecture_id, stage, msg, pct)

                if stage == "awaiting_subtitle_choice":
                    # run_live_sync_job has a SECOND pause point besides the
                    # translation one: _resolve_subtitle_gap() blocks on a
                    # separate job._subtitle_choice_event when automatic
                    # subtitle download comes back empty at RUN time (export
                    # time succeeded, but LinkedIn can rate-limit/hiccup
                    # later). Nothing else in this orchestrator answers that
                    # event — without this, the whole SEQUENTIAL batch hangs
                    # forever on this one lecture, no human watching to
                    # notice. Auto-resolve to the fully-automated fallback
                    # (download the video, transcribe via Whisper) — never
                    # "manual_import", which needs a human-supplied file we
                    # don't have here. If Whisper's segment count doesn't
                    # match what export recorded, the drift check below
                    # (which fires on the awaiting_translation pause that
                    # follows) isolates this lecture as an error instead of
                    # misapplying the saved translation.
                    _job.subtitle_choice = "download_video"
                    _job._subtitle_choice_event.set()
                    return

                if stage != "awaiting_translation":
                    return

                # Segment count at THIS run must match what export computed —
                # if the subtitle content changed or LIVE_SYNC_PACKING was
                # toggled server-side since export, the saved translation's
                # numbering no longer lines up with this job's real segments.
                # Refuse to apply it (isolate this one lecture) rather than
                # feed a silently-misaligned translation into TTS.
                actual_count = len(_job.transcript_en or [])
                if actual_count != _expected:
                    print(
                        f"[WARN] translate-batch {course_id}: lecture {_lecture_id} "
                        f"segment count drift (export={_expected}, now={actual_count}) — "
                        f"khong the ap dung ban dich da luu, bo qua bai nay.",
                        flush=True,
                    )
                    _job.transcript_vi = ["" for _ in range(actual_count)]
                    _job._resume_event.set()
                    return

                result = apply_manual_translation(_job, _text)
                if not result["ok"]:
                    print(
                        f"[WARN] translate-batch {course_id}: lecture {_lecture_id} "
                        f"apply_manual_translation loi: {result['error']}",
                        flush=True,
                    )
                    # MUST still set the event — unlike the HTTP path, there is
                    # no client to retry; failing to set it hangs this
                    # lecture's coroutine forever.
                    _job.transcript_vi = ["" for _ in range(actual_count)]
                    _job._resume_event.set()

            try:
                await run_live_sync_job(job, run_dir, progress_cb)
                if job.live_sync_id:
                    batches.set_lecture_status(
                        output_dir, course_id, lecture["lecture_id"], "done",
                        sync_id=job.live_sync_id,
                    )
                else:
                    batches.set_lecture_status(
                        output_dir, course_id, lecture["lecture_id"], "error",
                        error=job.error or job.message or "Khong ro nguyen nhan loi",
                    )
            except asyncio.CancelledError:
                _kill_job_subprocesses(job)
                batches.set_lecture_status(
                    output_dir,
                    course_id,
                    lecture["lecture_id"],
                    "pending",
                    error="Da huy boi nguoi dung",
                    course_status="pending",
                )
                raise
            except Exception as exc:  # a single lecture's failure must not abort the batch
                batches.set_lecture_status(
                    output_dir, course_id, lecture["lecture_id"], "error", error=str(exc)
                )
                print(
                    f"[WARN] translate-batch {course_id}: lecture {lecture['lecture_id']} that bai: {exc}",
                    flush=True,
                )
            finally:
                cleanup_run_dir(run_dir)
    finally:
        running_translate_batches.discard(course_id)
