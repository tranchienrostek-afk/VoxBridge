import asyncio

import pytest

from app import course_batch, course_batches, live_sync
from app import main


def _settings():
    return {
        "target_language": "vi",
        "tts_engine": "vieneu",
        "voice": "Ngọc Linh",
        "content_mode": "education",
        "translation_mode": "ai_auto",
    }


def _lecture(lecture_id, order):
    return {
        "lecture_id": lecture_id,
        "title": f"Lecture {lecture_id}",
        "order": order,
        "url": f"https://fpt.udemy.com/course/x/learn/lecture/{lecture_id}",
        "status": "pending",
        "sync_id": None,
        "error": None,
        "updated_at": None,
    }


def _seed_state(output_dir, course_id="1", lecture_ids=("100", "101", "102")):
    lectures = [_lecture(lid, i + 1) for i, lid in enumerate(lecture_ids)]
    state = course_batches.new_course_batch_state(
        course_id=course_id,
        course_url="https://fpt.udemy.com/course/x/learn/lecture/100",
        course_slug="x",
        source_host="fpt.udemy.com",
        cookie_ref=None,
        settings=_settings(),
        lectures=lectures,
    )
    course_batches.save_course_batch(output_dir, state)
    return state


@pytest.mark.asyncio
async def test_run_course_batch_skips_lectures_with_cached_manifest(tmp_path, monkeypatch):
    output_dir = str(tmp_path / "output")
    _seed_state(output_dir, lecture_ids=("100",))

    url = "https://fpt.udemy.com/course/x/learn/lecture/100"
    key = live_sync.build_settings_key(url, _settings(), source="udemy")
    manifest = {
        "sync_id": key.sync_id,
        "lecture_id": key.lecture_id,
        "settings_hash": key.settings_hash,
        "audio_filename": "audio.mp3",
        "source_url": url,
        "segments": [],
    }
    audio_dir = live_sync.artifact_dir(output_dir, key.sync_id)
    audio_dir.mkdir(parents=True)
    (audio_dir / "audio.mp3").write_bytes(b"x")
    live_sync.save_manifest(output_dir, manifest)

    called = {"n": 0}

    async def spy_run_live_sync_job(job, run_dir, progress_cb):
        called["n"] += 1

    monkeypatch.setattr(main, "run_live_sync_job", spy_run_live_sync_job)

    await course_batch.run_course_batch(output_dir, str(tmp_path), "1", {})

    assert called["n"] == 0
    state = course_batches.load_course_batch(output_dir, "1")
    assert state["lectures"][0]["status"] == "done"
    assert state["lectures"][0]["sync_id"] == key.sync_id


@pytest.mark.asyncio
async def test_run_course_batch_continues_after_one_lecture_error(tmp_path, monkeypatch):
    output_dir = str(tmp_path / "output")
    _seed_state(output_dir, lecture_ids=("1", "2", "3"))

    processed = []

    async def spy_run_live_sync_job(job, run_dir, progress_cb):
        processed.append(job.download_url)
        if "lecture/2" in job.download_url:
            raise RuntimeError("DRM protected")
        job.live_sync_id = f"ud_{job.download_url[-1]}_fake"

    monkeypatch.setattr(main, "run_live_sync_job", spy_run_live_sync_job)

    await course_batch.run_course_batch(output_dir, str(tmp_path), "1", {})

    assert len(processed) == 3  # all three attempted despite lecture 2 failing
    state = course_batches.load_course_batch(output_dir, "1")
    by_id = {l["lecture_id"]: l for l in state["lectures"]}
    assert by_id["1"]["status"] == "done"
    assert by_id["2"]["status"] == "error"
    assert "DRM protected" in by_id["2"]["error"]
    assert by_id["3"]["status"] == "done"


@pytest.mark.asyncio
async def test_run_course_batch_never_uses_manual_translation(tmp_path, monkeypatch):
    output_dir = str(tmp_path / "output")
    _seed_state(output_dir, lecture_ids=("1",))

    seen_jobs = []

    async def spy_run_live_sync_job(job, run_dir, progress_cb):
        seen_jobs.append(job)
        job.live_sync_id = "ud_1_fake"

    monkeypatch.setattr(main, "run_live_sync_job", spy_run_live_sync_job)

    await course_batch.run_course_batch(output_dir, str(tmp_path), "1", {})

    assert len(seen_jobs) == 1
    assert seen_jobs[0].ai_auto is True
    assert seen_jobs[0].auto_translate is False
    assert seen_jobs[0].output_mode == "live_sync"


@pytest.mark.asyncio
async def test_run_course_batch_is_idempotent_on_resume(tmp_path, monkeypatch):
    output_dir = str(tmp_path / "output")
    _seed_state(output_dir, lecture_ids=("1", "2"))

    call_count = {"n": 0}

    async def spy_run_live_sync_job(job, run_dir, progress_cb):
        call_count["n"] += 1
        job.live_sync_id = "ud_fake"

    monkeypatch.setattr(main, "run_live_sync_job", spy_run_live_sync_job)

    await course_batch.run_course_batch(output_dir, str(tmp_path), "1", {})
    assert call_count["n"] == 2

    # Resume: both lectures already "done" — should not reprocess either.
    await course_batch.run_course_batch(output_dir, str(tmp_path), "1", {})
    assert call_count["n"] == 2


@pytest.mark.asyncio
async def test_run_course_batch_marks_lecture_running_and_persists_progress(tmp_path, monkeypatch):
    output_dir = str(tmp_path / "output")
    _seed_state(output_dir, lecture_ids=("1",))

    seen_statuses_during_processing = []

    async def spy_run_live_sync_job(job, run_dir, progress_cb):
        # At this point course_batch.py must have already flipped the lecture
        # to "running" before calling into the pipeline.
        state = course_batches.load_course_batch(output_dir, "1")
        seen_statuses_during_processing.append(state["lectures"][0]["status"])
        await progress_cb("translating", 60, "Dang dich...")
        job.live_sync_id = "ud_1_fake"

    monkeypatch.setattr(main, "run_live_sync_job", spy_run_live_sync_job)

    await course_batch.run_course_batch(output_dir, str(tmp_path), "1", {})

    assert seen_statuses_during_processing == ["running"]
    final_state = course_batches.load_course_batch(output_dir, "1")
    lec = final_state["lectures"][0]
    assert lec["status"] == "done"  # terminal status clears progress fields
    assert lec["current_message"] is None


@pytest.mark.asyncio
async def test_settings_fixed_across_all_lectures_in_batch(tmp_path, monkeypatch):
    output_dir = str(tmp_path / "output")
    _seed_state(output_dir, lecture_ids=("1", "2"))

    seen_jobs = []

    async def spy_run_live_sync_job(job, run_dir, progress_cb):
        seen_jobs.append(job)
        job.live_sync_id = "ud_fake"

    monkeypatch.setattr(main, "run_live_sync_job", spy_run_live_sync_job)

    await course_batch.run_course_batch(output_dir, str(tmp_path), "1", {})

    assert len(seen_jobs) == 2
    assert all(j.tts_engine == "vieneu" for j in seen_jobs)
    assert all(j.voice == "Ngọc Linh" for j in seen_jobs)
    assert all(j.content_mode == "education" for j in seen_jobs)


class _FakeSubprocess:
    def __init__(self):
        self.killed = False

    def poll(self):
        return None if not self.killed else 0

    def kill(self):
        self.killed = True


@pytest.mark.asyncio
async def test_run_course_batch_can_be_cancelled_and_kills_subprocess(tmp_path, monkeypatch):
    """Regression for the audit finding that course batches had NO
    cancellation mechanism at all — no stored task, no route. Cancelling the
    batch's own asyncio.Task must propagate CancelledError out of the
    awaited run_live_sync_job() call, kill any subprocess the current
    lecture's job had registered, and leave running_course_batches clean."""
    output_dir = str(tmp_path / "output")
    _seed_state(output_dir, lecture_ids=("1", "2"))
    course_batches.set_lecture_status(output_dir, "1", "1", "done", sync_id="already_done")

    started = asyncio.Event()
    fake_proc_holder = {}

    async def spy_run_live_sync_job(job, run_dir, progress_cb):
        fake_proc = _FakeSubprocess()
        job.active_subprocesses.append(fake_proc)
        fake_proc_holder["proc"] = fake_proc
        started.set()
        await asyncio.sleep(10)  # blocks until cancelled

    monkeypatch.setattr(main, "run_live_sync_job", spy_run_live_sync_job)

    task = asyncio.create_task(course_batch.run_course_batch(output_dir, str(tmp_path), "1", {}))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert "1" not in course_batch.running_course_batches
    assert fake_proc_holder["proc"].killed is True

    state = course_batches.load_course_batch(output_dir, "1")
    assert state["lectures"][0]["status"] == "done"
    lec = state["lectures"][1]
    assert lec["status"] == "pending"
    assert lec["current_stage"] is None
    assert lec["current_message"] is None
    assert "huy" in (lec["error"] or "").lower()
    assert state["status"] == "pending"


@pytest.mark.asyncio
async def test_course_batch_task_done_callback_keeps_newer_task_registered():
    async def finished_immediately():
        return None

    first = asyncio.create_task(finished_immediately())
    second = asyncio.create_task(asyncio.sleep(10))
    try:
        course_batch.course_batch_tasks.clear()
        course_batch.track_course_batch_task("1", first)
        course_batch.track_course_batch_task("1", second)
        await asyncio.sleep(0)

        assert course_batch.course_batch_tasks["1"] is second
    finally:
        second.cancel()
        course_batch.course_batch_tasks.clear()
