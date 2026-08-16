import os

from fastapi.testclient import TestClient

from app import jobs_store, main


client = TestClient(main.app)


async def _noop_run_job(_job):
    return None


def _make_job(job_id, url="https://fpt.udemy.com/course/x/learn/lecture/1", **kwargs):
    return main.Job(
        job_id, url,
        source="udemy",
        tts_engine="vieneu",
        voice="Ngọc Linh",
        content_mode="education",
        ai_auto=True,
        output_mode="video",
        **kwargs,
    )


# ─────────────────────────────────────────────────────────────────────────
# POST /api/jobs — create_presentation plumbing
# ─────────────────────────────────────────────────────────────────────────

def test_create_job_sets_presentation_flag_when_checked(monkeypatch):
    monkeypatch.setattr(main, "run_job", _noop_run_job)
    response = client.post(
        "/api/jobs",
        data={
            "url": "https://www.youtube.com/watch?v=abc123",
            "output_mode": "video",
            "create_presentation": "on",
        },
    )
    assert response.status_code == 200
    body = response.json()
    job = main.jobs[body["id"]]
    assert job.create_presentation is True
    assert "presentation_file" in body
    assert "combined_file" in body
    assert body["presentation_file"] is None
    assert body["combined_file"] is None


def test_create_job_defaults_presentation_flag_to_false_when_omitted(monkeypatch):
    monkeypatch.setattr(main, "run_job", _noop_run_job)
    response = client.post(
        "/api/jobs",
        data={"url": "https://www.youtube.com/watch?v=def456", "output_mode": "video"},
    )
    assert response.status_code == 200
    job = main.jobs[response.json()["id"]]
    assert job.create_presentation is False


def test_create_job_forces_presentation_off_for_live_sync(monkeypatch):
    monkeypatch.setattr(main, "run_job", _noop_run_job)
    response = client.post(
        "/api/jobs",
        data={
            "url": "https://www.youtube.com/watch?v=ghi789",
            "output_mode": "live_sync",
            "create_presentation": "on",
        },
    )
    assert response.status_code == 200
    job = main.jobs[response.json()["id"]]
    assert job.create_presentation is False


# ─────────────────────────────────────────────────────────────────────────
# course_batch synthetic Job regression — must still construct without the
# new kwarg (course batches never pass create_presentation).
# ─────────────────────────────────────────────────────────────────────────

def test_course_batch_synthetic_job_still_constructs():
    from app import course_batch

    state = {
        "course_id": "c1",
        "cookie_ref": None,
        "settings": {"tts_engine": "vieneu", "voice": None, "content_mode": "education"},
    }
    lecture = {"lecture_id": "1", "url": "https://fpt.udemy.com/course/x/learn/lecture/1"}

    job = course_batch._synthetic_job_for_lecture(state, lecture, {})
    assert job.create_presentation is False


# ─────────────────────────────────────────────────────────────────────────
# Export-combined endpoint
# ─────────────────────────────────────────────────────────────────────────

def test_export_combined_404_for_unknown_job(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    response = client.post("/api/jobs/unknown-job/export-combined")
    assert response.status_code == 404


def test_export_combined_400_when_no_presentation_file(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)

    job = _make_job("job-no-present")
    job.video_filename = "job-no-present_vi.mp4"
    job.update("done", 100, "Xong")
    jobs_store.save_job_snapshot(output_dir, job)

    response = client.post("/api/jobs/job-no-present/export-combined")
    assert response.status_code == 400


def test_export_combined_idempotent_when_file_already_exists(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    os.makedirs(output_dir, exist_ok=True)
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)

    job = _make_job("job-already-combined")
    job.video_filename = "job-already-combined_vi.mp4"
    job.presentation_filename = "job-already-combined_vi_present.mp4"
    job.update("done", 100, "Xong")
    jobs_store.save_job_snapshot(output_dir, job)

    combined_path = os.path.join(output_dir, "job-already-combined_vi_combined.mp4")
    with open(combined_path, "wb") as f:
        f.write(b"already-there")

    response = client.post("/api/jobs/job-already-combined/export-combined")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "done"
    assert body["combined_file"] == "job-already-combined_vi_combined.mp4"


def test_export_combined_404_when_source_files_missing_on_disk(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)

    job = _make_job("job-missing-files")
    job.video_filename = "job-missing-files_vi.mp4"
    job.presentation_filename = "job-missing-files_vi_present.mp4"
    job.update("done", 100, "Xong")
    jobs_store.save_job_snapshot(output_dir, job)
    # Khong tao file that tren dia -> ca hai file nguon deu thieu.

    response = client.post("/api/jobs/job-missing-files/export-combined")
    assert response.status_code == 404


def test_export_combined_success_path_runs_ffmpeg_and_persists(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    os.makedirs(output_dir, exist_ok=True)
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    monkeypatch.setattr(main, "FFMPEG_EXE", "ffmpeg")

    job = _make_job("job-export-ok")
    job.video_filename = "job-export-ok_vi.mp4"
    job.presentation_filename = "job-export-ok_vi_present.mp4"
    job.update("done", 100, "Xong")
    jobs_store.save_job_snapshot(output_dir, job)

    for name in ("job-export-ok_vi.mp4", "job-export-ok_vi_present.mp4"):
        with open(os.path.join(output_dir, name), "wb") as f:
            f.write(b"x")

    class _FakeProc:
        returncode = 0

        async def communicate(self):
            return (b"", b"")

    async def fake_create_subprocess_exec(*cmd, **kwargs):
        # Cmd cuoi cung la duong dan file tmp output -> tao file gia de
        # gia lap ffmpeg render thanh cong.
        out_path = cmd[-1]
        with open(out_path, "wb") as f:
            f.write(b"combined-video-bytes")
        return _FakeProc()

    import asyncio as _asyncio
    monkeypatch.setattr(_asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    response = client.post("/api/jobs/job-export-ok/export-combined")
    assert response.status_code == 200
    assert response.json()["status"] == "running"

    import time as _time
    combined_path = os.path.join(output_dir, "job-export-ok_vi_combined.mp4")
    deadline = _time.time() + 5
    while _time.time() < deadline and not os.path.exists(combined_path):
        _time.sleep(0.05)

    assert os.path.exists(combined_path)
    snapshot = jobs_store.load_job_snapshot(output_dir, "job-export-ok")
    assert snapshot["combined_file"] == "job-export-ok_vi_combined.mp4"


def test_export_combined_running_guard_prevents_double_spawn(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    os.makedirs(output_dir, exist_ok=True)
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    monkeypatch.setattr(main, "FFMPEG_EXE", "ffmpeg")

    job = _make_job("job-export-twice")
    job.video_filename = "job-export-twice_vi.mp4"
    job.presentation_filename = "job-export-twice_vi_present.mp4"
    job.update("done", 100, "Xong")
    jobs_store.save_job_snapshot(output_dir, job)

    for name in ("job-export-twice_vi.mp4", "job-export-twice_vi_present.mp4"):
        with open(os.path.join(output_dir, name), "wb") as f:
            f.write(b"x")

    spawn_count = {"n": 0}

    async def slow_create_subprocess_exec(*cmd, **kwargs):
        spawn_count["n"] += 1

        class _NeverDoneProc:
            returncode = 0

            async def communicate(self):
                await __import__("asyncio").sleep(3600)
                return (b"", b"")

        return _NeverDoneProc()

    import asyncio as _asyncio
    monkeypatch.setattr(_asyncio, "create_subprocess_exec", slow_create_subprocess_exec)

    r1 = client.post("/api/jobs/job-export-twice/export-combined")
    r2 = client.post("/api/jobs/job-export-twice/export-combined")
    assert r1.status_code == 200 and r1.json()["status"] == "running"
    assert r2.status_code == 200 and r2.json()["status"] == "running"
    assert spawn_count["n"] == 1
