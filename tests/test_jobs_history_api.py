import os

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


def test_jobs_history_list_repair_scan_runs_off_the_event_loop(monkeypatch, tmp_path):
    """Regression: _build_recent_jobs_list resolves every stale live_sync
    entry's manifest via a synchronous directory scan
    (app.live_sync.resolve_manifests_for_urls) — calling it directly on the
    request coroutine blocked the WHOLE server for every other request
    while it ran (confirmed via py-spy: MainThread stuck inside
    load_manifest, 2026-08-12). list_recent_jobs must offload it to the
    executor instead."""
    import asyncio
    from app import routes_jobs_history

    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)

    job = _make_job("job-off-loop", url="https://www.youtube.com/watch?v=offloop")
    job.output_mode = "live_sync"
    job.update("translating", 50, "Dang dich...")
    jobs_store.save_job_snapshot(output_dir, job)

    real_build = routes_jobs_history._build_recent_jobs_list
    ran_with_no_running_loop = []

    def spy_build(output_dir_arg, live_job_ids):
        try:
            asyncio.get_running_loop()
            ran_with_no_running_loop.append(False)  # still on the event loop thread
        except RuntimeError:
            ran_with_no_running_loop.append(True)  # executor thread — offloaded correctly
        return real_build(output_dir_arg, live_job_ids)

    monkeypatch.setattr(routes_jobs_history, "_build_recent_jobs_list", spy_build)

    list_response = client.get("/api/jobs/history")
    assert list_response.status_code == 200
    assert ran_with_no_running_loop == [True]


def test_get_recent_job_detail_repair_scan_runs_off_the_event_loop(monkeypatch, tmp_path):
    """Same regression as the list endpoint, but for the per-job detail path
    (which still resolves a single URL directly via
    resolve_manifest_for_url, not the batched resolver)."""
    import asyncio
    from app import routes_jobs_history

    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)

    job = _make_job("job-off-loop-2", url="https://www.youtube.com/watch?v=offloop2")
    job.output_mode = "live_sync"
    job.update("translating", 50, "Dang dich...")
    jobs_store.save_job_snapshot(output_dir, job)

    real_repair = routes_jobs_history._repair_stale_live_sync_entry
    ran_with_no_running_loop = []

    def spy_repair(output_dir_arg, entry):
        try:
            asyncio.get_running_loop()
            ran_with_no_running_loop.append(False)  # still on the event loop thread
        except RuntimeError:
            ran_with_no_running_loop.append(True)  # executor thread — offloaded correctly
        return real_repair(output_dir_arg, entry)

    monkeypatch.setattr(routes_jobs_history, "_repair_stale_live_sync_entry", spy_repair)

    detail_response = client.get("/api/jobs/history/job-off-loop-2")
    assert detail_response.status_code == 200
    assert ran_with_no_running_loop == [True]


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


def test_job_snapshot_preserves_full_source_url_for_redo(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)

    full_url = "https://www.youtube.com/watch?v=abc123XYZ&t=42#frag"
    job = _make_job("job-redo-source", url=full_url)
    job.source = "youtube"
    job.update("error", 10, "Interrupted")

    snapshot = jobs_store.save_job_snapshot(output_dir, job)

    assert snapshot["url"] == "https://www.youtube.com/watch"
    assert snapshot["source_url"] == full_url

    response = client.get("/api/jobs/history/job-redo-source")
    assert response.status_code == 200
    assert response.json()["source_url"] == full_url


def test_get_recent_job_detail_404_for_unknown_job(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    response = client.get("/api/jobs/history/does-not-exist")
    assert response.status_code == 404


def test_delete_recent_job_removes_snapshot_index_and_output_files(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    downloads_dir = str(tmp_path / "downloads")
    cookies_dir = str(tmp_path / "cookies")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    monkeypatch.setattr(main, "DOWNLOADS_DIR", downloads_dir)
    monkeypatch.setattr(main, "COOKIES_DIR", cookies_dir)

    job = _make_job("job-delete")
    job.video_filename = "job-delete_vi.mp4"
    job.subtitle_filename = "job-delete_vi.srt"
    job.update("done", 100, "Xong")
    jobs_store.save_job_snapshot(output_dir, job)

    os.makedirs(output_dir, exist_ok=True)
    output_video = os.path.join(output_dir, "job-delete_vi.mp4")
    output_srt = os.path.join(output_dir, "job-delete_vi.srt")
    with open(output_video, "wb") as f:
        f.write(b"video")
    with open(output_srt, "wb") as f:
        f.write(b"srt")

    job_download_dir = os.path.join(downloads_dir, "job-delete")
    os.makedirs(job_download_dir, exist_ok=True)
    with open(os.path.join(job_download_dir, "input.mp4"), "wb") as f:
        f.write(b"input")

    os.makedirs(cookies_dir, exist_ok=True)
    cookies_file = os.path.join(cookies_dir, "cookies_job-delete.txt")
    with open(cookies_file, "w") as f:
        f.write("cookie")

    response = client.post("/api/jobs/history/job-delete/delete")
    assert response.status_code == 200
    assert response.json()["deleted"] is True

    assert jobs_store.load_job_snapshot(output_dir, "job-delete") is None
    assert "job-delete" not in jobs_store.load_jobs_index(output_dir)
    assert not os.path.exists(output_video)
    assert not os.path.exists(output_srt)
    assert not os.path.exists(job_download_dir)
    assert not os.path.exists(cookies_file)


def test_delete_recent_job_removes_presentation_and_combined_artifacts(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    downloads_dir = str(tmp_path / "downloads")
    cookies_dir = str(tmp_path / "cookies")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    monkeypatch.setattr(main, "DOWNLOADS_DIR", downloads_dir)
    monkeypatch.setattr(main, "COOKIES_DIR", cookies_dir)

    job = _make_job("job-present-delete")
    job.video_filename = "job-present-delete_vi.mp4"
    job.presentation_filename = "job-present-delete_vi_present.mp4"
    job.combined_filename = "job-present-delete_vi_combined.mp4"
    job.update("done", 100, "Xong")
    jobs_store.save_job_snapshot(output_dir, job)

    os.makedirs(output_dir, exist_ok=True)
    paths = {
        name: os.path.join(output_dir, name)
        for name in (
            "job-present-delete_vi.mp4",
            "job-present-delete_vi_present.mp4",
            "job-present-delete_vi_present.json",
            "job-present-delete_vi_combined.mp4",
        )
    }
    for path in paths.values():
        with open(path, "wb") as f:
            f.write(b"x")

    response = client.post("/api/jobs/history/job-present-delete/delete")
    assert response.status_code == 200
    assert response.json()["deleted"] is True

    for path in paths.values():
        assert not os.path.exists(path)


def test_delete_recent_job_refuses_while_job_is_live(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)

    job = _make_job("job-live-delete")
    job.update("translating", 50, "Dang dich...")
    jobs_store.save_job_snapshot(output_dir, job)
    main.jobs["job-live-delete"] = job
    try:
        response = client.post("/api/jobs/history/job-live-delete/delete")
        assert response.status_code == 409
        assert jobs_store.load_job_snapshot(output_dir, "job-live-delete") is not None
    finally:
        main.jobs.pop("job-live-delete", None)


def test_delete_recent_job_404_for_unknown_job(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    response = client.post("/api/jobs/history/does-not-exist/delete")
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


class _FakeSubprocess:
    """Stand-in for a subprocess.Popen handle — used to verify
    _kill_job_subprocesses actually calls .kill() rather than just flipping
    the job's status, which is the exact gap test_cancel_job_endpoint above
    cannot catch (its dummy_run() never touches a real subprocess)."""

    def __init__(self):
        self.killed = False

    def poll(self):
        return None if not self.killed else 0

    def kill(self):
        self.killed = True


@pytest.mark.asyncio
async def test_cancel_job_kills_registered_subprocess(monkeypatch):
    import asyncio
    job = _make_job("job-kill-test")
    main.jobs["job-kill-test"] = job
    fake_proc = _FakeSubprocess()
    job.active_subprocesses.append(fake_proc)

    async def dummy_run():
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            pass

    task = asyncio.create_task(dummy_run())
    main.active_tasks["job-kill-test"] = task

    try:
        response = await main.cancel_job("job-kill-test")
        assert response["status"] == "cancelling"
        assert fake_proc.killed is True
    finally:
        task.cancel()
        main.jobs.pop("job-kill-test", None)
        main.active_tasks.pop("job-kill-test", None)


def test_kill_job_subprocesses_is_idempotent():
    """Calling the kill sweep twice (once from the /cancel endpoint, once
    from run_job's CancelledError safety net) must not raise or double-kill
    in a way that breaks anything — the poll() is None guard should make the
    second call a harmless no-op."""
    job = _make_job("job-kill-idempotent-test")
    fake_proc = _FakeSubprocess()
    job.active_subprocesses.append(fake_proc)

    main._kill_job_subprocesses(job)
    assert fake_proc.killed is True

    # Second call: already dead (poll() returns 0), must not raise.
    main._kill_job_subprocesses(job)
    assert fake_proc.killed is True


def test_kill_job_subprocesses_handles_kill_exception_gracefully():
    """A subprocess whose .kill() itself raises (e.g. already reaped by the
    OS) must not propagate — killing one subprocess must not stop the sweep
    from continuing to the next, or crash the cancel endpoint."""
    class _ExplodingSubprocess:
        def poll(self):
            return None

        def kill(self):
            raise OSError("process already terminated")

    job = _make_job("job-kill-exploding-test")
    job.active_subprocesses.append(_ExplodingSubprocess())

    main._kill_job_subprocesses(job)  # must not raise
