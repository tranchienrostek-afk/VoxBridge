from fastapi.testclient import TestClient

from app import jobs_store, live_sync, main


client = TestClient(main.app)


def _make_job(job_id, url="https://fpt.udemy.com/course/x/learn/lecture/1"):
    return main.Job(
        job_id, url,
        source="udemy",
        tts_engine="vieneu",
        voice="Ngọc Linh",
        content_mode="education",
        ai_auto=True,
        output_mode="video",
    )


def test_jobs_history_lists_persisted_snapshots(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)

    job = _make_job("job-a")
    job.update("downloading", 20, "Dang tai...")
    jobs_store.save_job_snapshot(output_dir, job)

    response = client.get("/api/jobs/history")
    assert response.status_code == 200
    body = response.json()
    assert len(body["jobs"]) == 1
    assert body["jobs"][0]["id"] == "job-a"
    assert body["jobs"][0]["status"] == "downloading"


def test_jobs_history_flags_still_live_jobs(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)

    job = _make_job("job-b")
    job.update("translating", 50, "Dang dich...")
    jobs_store.save_job_snapshot(output_dir, job)
    main.jobs["job-b"] = job
    try:
        response = client.get("/api/jobs/history")
        body = response.json()
        entry = next(j for j in body["jobs"] if j["id"] == "job-b")
        assert entry["is_live"] is True
    finally:
        main.jobs.pop("job-b", None)


def test_jobs_history_hides_live_flag_after_server_restart_simulation(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)

    job = _make_job("job-c")
    job.update("translating", 50, "Dang dich...")
    jobs_store.save_job_snapshot(output_dir, job)
    # job-c is NOT in main.jobs, simulating a server restart that wiped in-memory state.

    response = client.get("/api/jobs/history")
    body = response.json()
    entry = next(j for j in body["jobs"] if j["id"] == "job-c")
    assert entry["is_live"] is False


def test_jobs_history_recovers_completed_live_sync_jobs_from_manifest(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))

    url = "https://fpt.udemy.com/course/x/learn/lecture/55907505"
    job = _make_job("job-live-done", url=url)
    job.output_mode = "live_sync"
    job.update("translating", 85, "Da xu ly 2/2 phan doan")
    jobs_store.save_job_snapshot(str(output_dir), job)

    sync_dir = output_dir / "live_sync" / "ud_55907505_abc"
    sync_dir.mkdir(parents=True)
    (sync_dir / "audio.mp3").write_bytes(b"audio")
    live_sync.save_manifest(
        str(output_dir),
        {
            "sync_id": "ud_55907505_abc",
            "lecture_id": "55907505",
            "settings_hash": "abc",
            "audio_filename": "audio.mp3",
            "source_url": url,
            "segments_total": 2,
            "segments_ready": 2,
            "segments": [
                {"start": 0.0, "end": 1.0, "text": "a", "translation": "va", "ready": True},
                {"start": 1.0, "end": 2.0, "text": "b", "translation": "vb", "ready": True},
            ],
        },
    )

    response = client.get("/api/jobs/history")

    assert response.status_code == 200
    body = response.json()
    entry = next(j for j in body["jobs"] if j["id"] == "job-live-done")
    assert entry["is_live"] is False
    assert entry["status"] == "done"
    assert entry["progress"] == 100
    assert entry["live_sync"]["sync_id"] == "ud_55907505_abc"
    assert "Live sync" in entry["message"]


def test_get_recent_job_detail_returns_settings_for_redo(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)

    job = _make_job("job-d")
    job.update("error", 30, "Loi mang")
    jobs_store.save_job_snapshot(output_dir, job)

    response = client.get("/api/jobs/history/job-d")
    assert response.status_code == 200
    body = response.json()
    assert body["settings"]["tts_engine"] == "vieneu"
    assert body["url"]


def test_get_recent_job_detail_404_for_unknown_job(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    response = client.get("/api/jobs/history/does-not-exist")
    assert response.status_code == 404


import pytest


@pytest.mark.asyncio
async def test_cancel_job_endpoint(monkeypatch):
    import asyncio
    job = _make_job("job-cancel-test")
    main.jobs["job-cancel-test"] = job

    # Simulate running task
    async def dummy_run():
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            pass

    task = asyncio.create_task(dummy_run())
    main.active_tasks["job-cancel-test"] = task

    try:
        # Cancel running job
        response = await main.cancel_job("job-cancel-test")
        assert response["status"] == "cancelling"
        await asyncio.sleep(0.01)
        assert task.cancelled() or task.done()
        assert job.status == "error"
        assert "hủy bởi người dùng" in job.message

        # Cancel already cancelled job
        response = await main.cancel_job("job-cancel-test")
        assert response["status"] == "inactive"

        # Cancel unknown job
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as exc_info:
            await main.cancel_job("job-unknown")
        assert exc_info.value.status_code == 404
    finally:
        task.cancel()
        main.jobs.pop("job-cancel-test", None)
        main.active_tasks.pop("job-cancel-test", None)
