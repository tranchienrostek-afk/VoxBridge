"""Sequentially process every video lecture in a tracked Udemy course into
live-sync narration, unattended (always AI-translated, never a manual pause).

One lecture at a time (never parallel) — matches the resource assumptions the
rest of this codebase already makes about VieNeu worker/RAM limits (see
CLAUDE.md "Render speed tuning"). Reuses `run_live_sync_job` unmodified by
constructing a synthetic, unregistered `Job` per lecture.
"""
from __future__ import annotations

import asyncio
from typing import Optional

from app import course_batches
from app import live_sync as _live_sync
from app.run_context import cleanup_run_dir, create_run_dir

running_course_batches: set[str] = set()
# Task references for running batches, so a course-batch can actually be
# cancelled (POST /api/courses/{course_id}/batch/cancel) — running_course_batches
# above is only a re-entrancy dedupe guard, not a cancellation handle.
course_batch_tasks: dict[str, asyncio.Task] = {}


def track_course_batch_task(course_id: str, task: asyncio.Task) -> asyncio.Task:
    course_batch_tasks[course_id] = task

    def _forget(done_task: asyncio.Task, cid: str = course_id) -> None:
        if course_batch_tasks.get(cid) is done_task:
            course_batch_tasks.pop(cid, None)

    task.add_done_callback(_forget)
    return task


def _resolve_cookie_info(cookie_ref: Optional[str], cookie_refs: dict) -> tuple[Optional[str], Optional[str]]:
    if not cookie_ref:
        return None, None
    info = cookie_refs.get(cookie_ref)
    if not info:
        return None, None
    return info.get("path"), info.get("user_agent")


def _synthetic_job_for_lecture(state: dict, lecture: dict, cookie_refs: dict):
    from app.main import Job  # local import to avoid a circular import at module load time

    settings = state["settings"]
    cookies_file, user_agent = _resolve_cookie_info(state.get("cookie_ref"), cookie_refs)
    return Job(
        job_id=f"course-{state['course_id']}-{lecture['lecture_id']}",
        url=lecture["url"],
        cookies_file=cookies_file,
        user_agent=user_agent,
        source="udemy",
        tts_engine=settings["tts_engine"],
        voice=settings["voice"] or None,
        content_mode=settings["content_mode"],
        ai_auto=True,             # always AI-translated — never the manual pause branch
        auto_translate=False,
        output_mode="live_sync",  # never download the full video
        force_rebuild_live_sync=False,
        use_cache=False,
        create_quiz=settings.get("quiz_enabled", True),
    )


async def run_course_batch(output_dir: str, base_dir: str, course_id: str, cookie_refs: dict) -> None:
    """Process every pending video lecture in `course_id`, in curriculum order.

    Idempotent and safe to call again at any time (after a partial run, an
    error, or a server restart) — already-`done` lectures are skipped, and a
    cache hit short-circuits TTS even for lectures another job already
    produced a manifest for under matching settings.
    """
    from app.main import run_live_sync_job  # local import: avoid circular import with app.main

    if course_id in running_course_batches:
        return
    running_course_batches.add(course_id)
    try:
        state = course_batches.load_course_batch(output_dir, course_id)
        if state is None:
            return

        for lecture in state["lectures"]:
            if lecture["status"] == "done":
                continue

            job = _synthetic_job_for_lecture(state, lecture, cookie_refs)

            cached = _live_sync.get_cached_manifest(
                output_dir, job.download_url, state["settings"], source="udemy"
            )
            if cached:
                course_batches.set_lecture_status(
                    output_dir, course_id, lecture["lecture_id"], "done",
                    sync_id=cached["sync_id"],
                )
                continue

            course_batches.mark_lecture_running(output_dir, course_id, lecture["lecture_id"])
            run_dir = create_run_dir(base_dir)

            async def progress_cb(stage, pct, msg, meta=None, _lecture_id=lecture["lecture_id"]):
                job.update(stage, pct, msg, meta)
                course_batches.set_lecture_progress(
                    output_dir, course_id, _lecture_id, stage, msg
                )

            try:
                await run_live_sync_job(job, run_dir, progress_cb)
                if job.live_sync_id:
                    course_batches.set_lecture_status(
                        output_dir, course_id, lecture["lecture_id"], "done",
                        sync_id=job.live_sync_id,
                    )
                else:
                    course_batches.set_lecture_status(
                        output_dir, course_id, lecture["lecture_id"], "error",
                        error=job.error or job.message or "Khong ro nguyen nhan loi",
                    )
            except asyncio.CancelledError:
                # Unlike the single-job path (run_job in main.py), this batch's
                # own Task has no /cancel-endpoint-side kill — cancelling here
                # is the only place that can stop a still-running yt-dlp/ffmpeg
                # subprocess for the CURRENT lecture before cleanup_run_dir
                # below deletes the directory it's writing into.
                from app.main import _kill_job_subprocesses
                _kill_job_subprocesses(job)
                course_batches.set_lecture_status(
                    output_dir,
                    course_id,
                    lecture["lecture_id"],
                    "pending",
                    error="Da huy boi nguoi dung",
                    course_status="pending",
                )
                raise
            except Exception as exc:  # a single lecture's failure must not abort the batch
                course_batches.set_lecture_status(
                    output_dir, course_id, lecture["lecture_id"], "error", error=str(exc)
                )
                print(
                    f"[WARN] course batch {course_id}: lecture {lecture['lecture_id']} that bai: {exc}",
                    flush=True,
                )
            finally:
                cleanup_run_dir(run_dir)
    finally:
        running_course_batches.discard(course_id)
