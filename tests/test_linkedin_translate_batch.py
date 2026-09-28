import asyncio

import pytest

from app import linkedin_translate_batch as translate_batch
from app import linkedin_translate_batches as batches
from app import live_sync
from app import main


def _settings():
    return {
        "target_language": "vi",
        "tts_engine": "vieneu",
        "voice": "Ngọc Linh",
        "content_mode": "education",
        "translation_mode": "manual_batch",
        "quiz_enabled": True,
    }


def _lecture(lecture_id, order, global_start, global_end, translation_text=None):
    return {
        "lecture_id": lecture_id,
        "title": f"Lecture {lecture_id}",
        "order": order,
        "chapter": "",
        "url": f"https://www.linkedin.com/learning/x/lesson-{lecture_id}",
        "global_start_index": global_start,
        "global_end_index": global_end,
        "segment_count": global_end - global_start + 1,
        "status": "pending",
        "sync_id": None,
        "error": None,
        "current_stage": None,
        "current_message": None,
        "updated_at": None,
        "translation_text": translation_text,
    }


def _seed_state(output_dir, course_id="1", lectures=None):
    lectures = lectures if lectures is not None else [
        _lecture("100", 1, 1, 1, "[1] Xin chao."),
    ]
    state = batches.new_translate_batch_state(
        course_id=course_id,
        course_url="https://www.linkedin.com/learning/x",
        course_title="X Course", cookie_ref=None, settings=_settings(),
        lectures=lectures, total_segments=sum(l["segment_count"] for l in lectures),
    )
    batches.save_translate_batch(output_dir, state)
    return state


# ─────────────────────────────────────────────────────────────────────────
# _resolve_cookie_info — regression for a real run where every single lecture
# in a 12-lecture course failed identically with "Audio download failed for
# live sync fallback". Root cause: export_translate_batch persists the RAW
# cookie_ref request param (None in the common case, where the user relies
# on the dashboard's "auto-reuse latest cookies" fallback instead of picking
# an explicit ref) into state. Without also falling back here, every
# synthetic job this orchestrator builds ran with cookies_file=None — no
# LinkedIn authentication at all, so neither subtitle nor full-video
# download could reach Business-only LinkedIn Learning content.
# ─────────────────────────────────────────────────────────────────────────

def test_resolve_cookie_info_falls_back_to_latest_usable_cookies_when_no_explicit_ref(monkeypatch):
    monkeypatch.setattr(
        "app.routes_linkedin_course.find_latest_usable_linkedin_cookies",
        lambda: ("/path/to/latest_cookies.txt", "UA-fallback"),
    )
    path, ua = translate_batch._resolve_cookie_info(None, {})
    assert path == "/path/to/latest_cookies.txt"
    assert ua == "UA-fallback"


def test_resolve_cookie_info_prefers_explicit_cookie_ref_over_fallback(monkeypatch):
    called = {"n": 0}

    def fake_fallback():
        called["n"] += 1
        return ("/should/not/be/used.txt", None)

    monkeypatch.setattr("app.routes_linkedin_course.find_latest_usable_linkedin_cookies", fake_fallback)
    cookie_refs = {"li-ref": {"path": "/explicit/cookies.txt", "user_agent": "UA-explicit"}}
    path, ua = translate_batch._resolve_cookie_info("li-ref", cookie_refs)
    assert path == "/explicit/cookies.txt"
    assert ua == "UA-explicit"
    assert called["n"] == 0


def test_resolve_cookie_info_falls_back_when_explicit_ref_is_stale(monkeypatch):
    monkeypatch.setattr(
        "app.routes_linkedin_course.find_latest_usable_linkedin_cookies",
        lambda: ("/path/to/latest_cookies.txt", "UA-fallback"),
    )
    # cookie_ref names a ref that no longer exists (server restarted, ref pruned, etc).
    path, ua = translate_batch._resolve_cookie_info("stale-ref", {})
    assert path == "/path/to/latest_cookies.txt"
    assert ua == "UA-fallback"


@pytest.mark.asyncio
async def test_run_lecture_translate_batch_skips_lectures_with_cached_manifest(tmp_path, monkeypatch):
    output_dir = str(tmp_path / "output")
    _seed_state(output_dir, lectures=[_lecture("100", 1, 1, 1)])

    url = "https://www.linkedin.com/learning/x/lesson-100"
    key = live_sync.build_settings_key(url, _settings(), source="linkedin_learning")
    manifest = {
        "sync_id": key.sync_id, "lecture_id": key.lecture_id, "settings_hash": key.settings_hash,
        "audio_filename": "audio.mp3", "source_url": url, "segments": [],
    }
    audio_dir = live_sync.artifact_dir(output_dir, key.sync_id)
    audio_dir.mkdir(parents=True)
    (audio_dir / "audio.mp3").write_bytes(b"x")
    live_sync.save_manifest(output_dir, manifest)

    called = {"n": 0}

    async def spy_run_live_sync_job(job, run_dir, progress_cb):
        called["n"] += 1

    monkeypatch.setattr(main, "run_live_sync_job", spy_run_live_sync_job)

    await translate_batch.run_lecture_translate_batch(output_dir, str(tmp_path), "1", {})

    assert called["n"] == 0
    state = batches.load_translate_batch(output_dir, "1")
    assert state["lectures"][0]["status"] == "done"
    assert state["lectures"][0]["sync_id"] == key.sync_id


@pytest.mark.asyncio
async def test_run_lecture_translate_batch_applies_saved_translation_on_awaiting_translation(tmp_path, monkeypatch):
    """Core behavior: no human ever calls POST /api/jobs/{id}/translation —
    the orchestrator's own progress_cb applies the pre-supplied translation
    the instant run_live_sync_job pauses for one."""
    output_dir = str(tmp_path / "output")
    _seed_state(output_dir, lectures=[_lecture("100", 1, 1, 2, "[1] Xin chao.\n[2] Tam biet.")])

    applied = {}

    async def spy_run_live_sync_job(job, run_dir, progress_cb):
        job.transcript_en = [{"idx": 1, "text": "Hi."}, {"idx": 2, "text": "Bye."}]
        job.segments_prepack = job.transcript_en
        job._resume_event = asyncio.Event()
        await progress_cb("awaiting_translation", 45, "Cho ban dich...", {"segment_total": 2})
        applied["transcript_vi"] = job.transcript_vi
        applied["resume_set"] = job._resume_event.is_set()
        job.live_sync_id = "lil_100_fake"

    monkeypatch.setattr(main, "run_live_sync_job", spy_run_live_sync_job)

    await translate_batch.run_lecture_translate_batch(output_dir, str(tmp_path), "1", {})

    assert applied["transcript_vi"] == ["Xin chao.", "Tam biet."]
    assert applied["resume_set"] is True
    state = batches.load_translate_batch(output_dir, "1")
    assert state["lectures"][0]["status"] == "done"


@pytest.mark.asyncio
async def test_run_lecture_translate_batch_auto_resolves_subtitle_choice_pause(tmp_path, monkeypatch):
    """run_live_sync_job has a SECOND pause point besides awaiting_translation
    — _resolve_subtitle_gap blocks on job._subtitle_choice_event when
    automatic subtitle download fails at RUN time (a separate event from
    _resume_event). Regression: nothing answering this used to hang the
    whole sequential batch forever with no human watching. Must resolve
    within a short timeout, not hang."""
    output_dir = str(tmp_path / "output")
    _seed_state(output_dir, lectures=[_lecture("100", 1, 1, 1, "[1] Xin chao.")])

    resolved = {}

    async def spy_run_live_sync_job(job, run_dir, progress_cb):
        job._subtitle_choice_event = asyncio.Event()
        await progress_cb(
            "awaiting_subtitle_choice", 10,
            "Khong tai duoc phu de tu dong...",
        )
        resolved["choice"] = job.subtitle_choice
        resolved["event_set"] = job._subtitle_choice_event.is_set()
        # Sau khi tu dong resolve, pipeline that se roi tiep vao nhanh
        # awaiting_translation nhu binh thuong.
        job.transcript_en = [{"idx": 1, "text": "Hi."}]
        job.segments_prepack = job.transcript_en
        job._resume_event = asyncio.Event()
        await progress_cb("awaiting_translation", 45, "Cho ban dich...", {"segment_total": 1})
        job.live_sync_id = "lil_100_fake"

    monkeypatch.setattr(main, "run_live_sync_job", spy_run_live_sync_job)

    await asyncio.wait_for(
        translate_batch.run_lecture_translate_batch(output_dir, str(tmp_path), "1", {}),
        timeout=5.0,
    )

    assert resolved["choice"] == "download_video"
    assert resolved["event_set"] is True
    state = batches.load_translate_batch(output_dir, "1")
    assert state["lectures"][0]["status"] == "done"


@pytest.mark.asyncio
async def test_run_lecture_translate_batch_builds_manual_translation_jobs(tmp_path, monkeypatch):
    output_dir = str(tmp_path / "output")
    _seed_state(output_dir, lectures=[_lecture("100", 1, 1, 1, "[1] Xin chao.")])

    seen_jobs = []

    async def spy_run_live_sync_job(job, run_dir, progress_cb):
        seen_jobs.append(job)
        job.live_sync_id = "lil_1_fake"

    monkeypatch.setattr(main, "run_live_sync_job", spy_run_live_sync_job)

    await translate_batch.run_lecture_translate_batch(output_dir, str(tmp_path), "1", {})

    assert len(seen_jobs) == 1
    assert seen_jobs[0].ai_auto is False
    assert seen_jobs[0].auto_translate is False
    assert seen_jobs[0].output_mode == "live_sync"
    assert seen_jobs[0].source == "linkedin_learning"


@pytest.mark.asyncio
async def test_run_lecture_translate_batch_detects_segment_count_drift_and_marks_error(tmp_path, monkeypatch):
    """If the real segment count at process time doesn't match what export
    computed (subtitle content changed, or LIVE_SYNC_PACKING toggled since),
    the saved translation's numbering no longer lines up — must not be
    applied; the lecture is isolated as an error, not silently misapplied."""
    output_dir = str(tmp_path / "output")
    _seed_state(output_dir, lectures=[_lecture("100", 1, 1, 2, "[1] Xin chao.\n[2] Tam biet.")])

    async def spy_run_live_sync_job(job, run_dir, progress_cb):
        # Real run now finds 3 segments, not the 2 recorded at export time.
        job.transcript_en = [{"idx": i + 1, "text": f"s{i}"} for i in range(3)]
        job.segments_prepack = job.transcript_en
        job._resume_event = asyncio.Event()
        await progress_cb("awaiting_translation", 45, "Cho ban dich...", {"segment_total": 3})
        # Job never gets a real translation applied — simulate what
        # run_live_sync_job would do with an all-empty transcript_vi.
        job.status = "error"
        job.error = "Trong ban dich (segment count drift)"

    monkeypatch.setattr(main, "run_live_sync_job", spy_run_live_sync_job)

    await translate_batch.run_lecture_translate_batch(output_dir, str(tmp_path), "1", {})

    state = batches.load_translate_batch(output_dir, "1")
    assert state["lectures"][0]["status"] == "error"


@pytest.mark.asyncio
async def test_run_lecture_translate_batch_continues_after_one_lecture_error(tmp_path, monkeypatch):
    output_dir = str(tmp_path / "output")
    _seed_state(output_dir, lectures=[
        _lecture("1", 1, 1, 1, "[1] a"),
        _lecture("2", 2, 2, 2, "[1] b"),
        _lecture("3", 3, 3, 3, "[1] c"),
    ])

    processed = []

    async def spy_run_live_sync_job(job, run_dir, progress_cb):
        processed.append(job.download_url)
        if "lesson-2" in job.download_url:
            raise RuntimeError("No captions available")
        job.live_sync_id = f"lil_{job.download_url[-1]}_fake"

    monkeypatch.setattr(main, "run_live_sync_job", spy_run_live_sync_job)

    await translate_batch.run_lecture_translate_batch(output_dir, str(tmp_path), "1", {})

    assert len(processed) == 3
    state = batches.load_translate_batch(output_dir, "1")
    by_id = {l["lecture_id"]: l for l in state["lectures"]}
    assert by_id["1"]["status"] == "done"
    assert by_id["2"]["status"] == "error"
    assert "No captions" in by_id["2"]["error"]
    assert by_id["3"]["status"] == "done"


@pytest.mark.asyncio
async def test_run_lecture_translate_batch_is_idempotent_on_resume(tmp_path, monkeypatch):
    output_dir = str(tmp_path / "output")
    _seed_state(output_dir, lectures=[
        _lecture("1", 1, 1, 1, "[1] a"),
        _lecture("2", 2, 2, 2, "[1] b"),
    ])

    call_count = {"n": 0}

    async def spy_run_live_sync_job(job, run_dir, progress_cb):
        call_count["n"] += 1
        job.live_sync_id = "lil_fake"

    monkeypatch.setattr(main, "run_live_sync_job", spy_run_live_sync_job)

    await translate_batch.run_lecture_translate_batch(output_dir, str(tmp_path), "1", {})
    assert call_count["n"] == 2

    await translate_batch.run_lecture_translate_batch(output_dir, str(tmp_path), "1", {})
    assert call_count["n"] == 2


class _FakeSubprocess:
    def __init__(self):
        self.killed = False

    def poll(self):
        return None if not self.killed else 0

    def kill(self):
        self.killed = True


@pytest.mark.asyncio
async def test_run_lecture_translate_batch_can_be_cancelled_and_kills_subprocess(tmp_path, monkeypatch):
    output_dir = str(tmp_path / "output")
    _seed_state(output_dir, lectures=[
        _lecture("1", 1, 1, 1, "[1] a"),
        _lecture("2", 2, 2, 2, "[1] b"),
    ])
    batches.set_lecture_status(output_dir, "1", "1", "done", sync_id="already_done")

    started = asyncio.Event()
    fake_proc_holder = {}

    async def spy_run_live_sync_job(job, run_dir, progress_cb):
        fake_proc = _FakeSubprocess()
        job.active_subprocesses.append(fake_proc)
        fake_proc_holder["proc"] = fake_proc
        started.set()
        await asyncio.sleep(10)

    monkeypatch.setattr(main, "run_live_sync_job", spy_run_live_sync_job)

    task = asyncio.create_task(
        translate_batch.run_lecture_translate_batch(output_dir, str(tmp_path), "1", {})
    )
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert "1" not in translate_batch.running_translate_batches
    assert fake_proc_holder["proc"].killed is True

    state = batches.load_translate_batch(output_dir, "1")
    lec = state["lectures"][1]
    assert lec["status"] == "pending"
    assert "huy" in (lec["error"] or "").lower()


@pytest.mark.asyncio
async def test_translate_batch_task_done_callback_keeps_newer_task_registered():
    async def finished_immediately():
        return None

    first = asyncio.create_task(finished_immediately())
    second = asyncio.create_task(asyncio.sleep(10))
    try:
        translate_batch.translate_batch_tasks.clear()
        translate_batch.track_translate_batch_task("1", first)
        translate_batch.track_translate_batch_task("1", second)
        await asyncio.sleep(0)

        assert translate_batch.translate_batch_tasks["1"] is second
    finally:
        second.cancel()
        translate_batch.translate_batch_tasks.clear()
