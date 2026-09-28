import os

from fastapi.testclient import TestClient

from app import jobs_store, main, routes_presentation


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


def test_create_job_allows_presentation_for_live_sync(monkeypatch):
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
    # Live Sync giờ hỗ trợ bài trình bày qua slide plan nhúng trong manifest.
    assert job.create_presentation is True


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


# ─────────────────────────────────────────────────────────────────────────
# POST /api/jobs/{job_id}/presentation — import bài trình bày dựng ngoài
# (vd. từ skill sub-to-presentation)
# ─────────────────────────────────────────────────────────────────────────

def _upload_presentation(job_id, content=b"fake-mp4-bytes", filename="deck_present.mp4", plan=None):
    files = {"file": (filename, content, "video/mp4")}
    if plan is not None:
        files["plan"] = ("plan.json", plan, "application/json")
    return client.post(f"/api/jobs/{job_id}/presentation", files=files)


def _make_done_job_with_output(output_dir, job_id):
    job = _make_job(job_id)
    job.video_filename = f"{job_id}_vi.mp4"
    job.update("done", 100, "Xong")
    jobs_store.save_job_snapshot(output_dir, job)
    return job


def test_import_presentation_404_for_unknown_job(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    assert _upload_presentation("unknown-job").status_code == 404


def test_import_presentation_400_when_job_has_no_output(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    job = _make_job("job-imp-noout")
    job.update("done", 100, "Xong")
    jobs_store.save_job_snapshot(output_dir, job)
    assert _upload_presentation("job-imp-noout").status_code == 400


def test_import_presentation_400_for_non_mp4_extension(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    _make_done_job_with_output(output_dir, "job-imp-avi")
    response = _upload_presentation("job-imp-avi", filename="deck.avi")
    assert response.status_code == 400
    assert not os.path.exists(os.path.join(output_dir, "job-imp-avi_vi_present.mp4"))


def test_import_presentation_400_when_not_a_valid_video(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    monkeypatch.setattr(routes_presentation, "_probe_uploaded_video", lambda *_a: 0.0)
    _make_done_job_with_output(output_dir, "job-imp-badvid")

    response = _upload_presentation("job-imp-badvid")
    assert response.status_code == 400
    assert not os.path.exists(os.path.join(output_dir, "job-imp-badvid_vi_present.mp4"))
    # File tạm phải được dọn sạch khi validate thất bại.
    assert not os.path.exists(os.path.join(output_dir, "job-imp-badvid_vi_present.mp4.tmp.upload"))


def test_import_presentation_400_for_invalid_plan_json(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    monkeypatch.setattr(routes_presentation, "_probe_uploaded_video", lambda *_a: 10.0)
    _make_done_job_with_output(output_dir, "job-imp-badplan")

    response = _upload_presentation("job-imp-badplan", plan=b"khong-phai-json")
    assert response.status_code == 400
    # Plan hỏng phải chặn TRƯỚC khi ghi file mp4.
    assert not os.path.exists(os.path.join(output_dir, "job-imp-badplan_vi_present.mp4"))


def test_import_presentation_success_persists_and_invalidates_combined(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    os.makedirs(output_dir, exist_ok=True)
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    monkeypatch.setattr(routes_presentation, "_probe_uploaded_video", lambda *_a: 42.5)

    job = _make_job("job-imp-ok")
    job.video_filename = "job-imp-ok_vi.mp4"
    job.combined_filename = "job-imp-ok_vi_combined.mp4"
    job.update("done", 100, "Xong")
    jobs_store.save_job_snapshot(output_dir, job)

    combined_path = os.path.join(output_dir, "job-imp-ok_vi_combined.mp4")
    with open(combined_path, "wb") as f:
        f.write(b"stale-combined")

    response = _upload_presentation("job-imp-ok", content=b"mp4-bytes", plan=b'{"version": 2}')
    assert response.status_code == 200
    body = response.json()
    assert body["presentation_file"] == "job-imp-ok_vi_present.mp4"
    assert body["duration_s"] == 42.5
    assert body["combined_invalidated"] is True

    with open(os.path.join(output_dir, "job-imp-ok_vi_present.mp4"), "rb") as f:
        assert f.read() == b"mp4-bytes"
    assert os.path.exists(os.path.join(output_dir, "job-imp-ok_vi_present.json"))
    assert not os.path.exists(combined_path)

    snapshot = jobs_store.load_job_snapshot(output_dir, "job-imp-ok")
    assert snapshot["presentation_file"] == "job-imp-ok_vi_present.mp4"
    assert snapshot["combined_file"] is None


def test_import_presentation_replaces_existing_and_updates_live_job(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    os.makedirs(output_dir, exist_ok=True)
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    monkeypatch.setattr(routes_presentation, "_probe_uploaded_video", lambda *_a: 10.0)

    job = _make_job("job-imp-live")
    job.video_filename = "job-imp-live_vi.mp4"
    job.presentation_filename = "job-imp-live_vi_present.mp4"
    job.update("done", 100, "Xong")
    main.jobs["job-imp-live"] = job

    present_path = os.path.join(output_dir, "job-imp-live_vi_present.mp4")
    with open(present_path, "wb") as f:
        f.write(b"old-presentation")

    try:
        response = _upload_presentation("job-imp-live", content=b"new-presentation")
        assert response.status_code == 200
        with open(present_path, "rb") as f:
            assert f.read() == b"new-presentation"
        assert job.presentation_filename == "job-imp-live_vi_present.mp4"
        assert job.combined_filename is None
    finally:
        main.jobs.pop("job-imp-live", None)


# ─────────────────────────────────────────────────────────────────────────
# Fix từ code review: Windows file-lock retry + generation guard chống
# export chạy dở "hồi sinh" video ghép lỗi thời sau khi import.
# ─────────────────────────────────────────────────────────────────────────

def test_import_presentation_retries_replace_on_windows_file_lock(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    os.makedirs(output_dir, exist_ok=True)
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    monkeypatch.setattr(routes_presentation, "_probe_uploaded_video", lambda *_a: 5.0)
    _make_done_job_with_output(output_dir, "job-imp-lock")

    calls = {"n": 0}
    real_replace = os.replace

    def flaky_replace(src, dst):
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError(32, "sharing violation")
        return real_replace(src, dst)

    monkeypatch.setattr(routes_presentation.os, "replace", flaky_replace)

    response = _upload_presentation("job-imp-lock")
    assert response.status_code == 200
    assert calls["n"] == 3
    assert os.path.exists(os.path.join(output_dir, "job-imp-lock_vi_present.mp4"))


def test_import_presentation_returns_500_json_on_unexpected_error(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)

    def boom(*_a):
        raise RuntimeError("no du break")

    monkeypatch.setattr(routes_presentation, "_probe_uploaded_video", boom)
    _make_done_job_with_output(output_dir, "job-imp-boom")

    response = _upload_presentation("job-imp-boom")
    assert response.status_code == 500
    assert "Không lưu được file bài trình bày" in response.json()["detail"]
    # File tạm phải được dọn sạch.
    assert not os.path.exists(os.path.join(output_dir, "job-imp-boom_vi_present.mp4.tmp.upload"))


def test_import_presentation_bumps_export_generation(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    os.makedirs(output_dir, exist_ok=True)
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    monkeypatch.setattr(routes_presentation, "_probe_uploaded_video", lambda *_a: 5.0)
    _make_done_job_with_output(output_dir, "job-imp-gen")

    before = routes_presentation._current_generation("job-imp-gen")
    assert _upload_presentation("job-imp-gen").status_code == 200
    assert routes_presentation._current_generation("job-imp-gen") == before + 1


def test_run_export_discards_result_when_generation_is_stale(monkeypatch, tmp_path):
    import asyncio

    output_dir = str(tmp_path / "output")
    os.makedirs(output_dir, exist_ok=True)
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)

    job = _make_job("job-stale-export")
    job.video_filename = "job-stale-export_vi.mp4"
    job.update("done", 100, "Xong")
    jobs_store.save_job_snapshot(output_dir, job)

    output_path = os.path.join(output_dir, "job-stale-export_vi.mp4")
    present_path = os.path.join(output_dir, "job-stale-export_vi_present.mp4")
    combined_path = os.path.join(output_dir, "job-stale-export_vi_combined.mp4")
    for path in (output_path, present_path):
        with open(path, "wb") as f:
            f.write(b"x")

    class _FakeProc:
        returncode = 0

        async def communicate(self):
            return (b"", b"")

    async def fake_create_subprocess_exec(*cmd, **kwargs):
        with open(cmd[-1], "wb") as f:
            f.write(b"stale-combined-bytes")
        return _FakeProc()

    import asyncio as _asyncio
    monkeypatch.setattr(_asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    # Export khởi động ở generation 0, nhưng import đã bump lên 1 trong lúc chạy.
    routes_presentation._export_generation["job-stale-export"] = 1
    routes_presentation._export_tasks.pop("job-stale-export", None)
    try:
        asyncio.run(routes_presentation._run_export(
            "job-stale-export", output_path, present_path, combined_path, "ffmpeg", generation=0,
        ))
        # Kết quả lỗi thời phải bị bỏ: không có file ghép, không ghi status,
        # không persist combined_file, file tạm được dọn.
        assert not os.path.exists(combined_path)
        assert routes_presentation._export_tasks.get("job-stale-export") is None
        snapshot = jobs_store.load_job_snapshot(output_dir, "job-stale-export")
        assert not snapshot.get("combined_file")
        assert not os.path.exists(f"{combined_path}.tmp.g0.mp4")
    finally:
        routes_presentation._export_generation.pop("job-stale-export", None)


def test_run_export_still_writes_when_generation_current(monkeypatch, tmp_path):
    import asyncio

    output_dir = str(tmp_path / "output")
    os.makedirs(output_dir, exist_ok=True)
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)

    job = _make_job("job-fresh-export")
    job.video_filename = "job-fresh-export_vi.mp4"
    job.update("done", 100, "Xong")
    jobs_store.save_job_snapshot(output_dir, job)

    output_path = os.path.join(output_dir, "job-fresh-export_vi.mp4")
    present_path = os.path.join(output_dir, "job-fresh-export_vi_present.mp4")
    combined_path = os.path.join(output_dir, "job-fresh-export_vi_combined.mp4")
    for path in (output_path, present_path):
        with open(path, "wb") as f:
            f.write(b"x")

    class _FakeProc:
        returncode = 0

        async def communicate(self):
            return (b"", b"")

    async def fake_create_subprocess_exec(*cmd, **kwargs):
        with open(cmd[-1], "wb") as f:
            f.write(b"fresh-combined-bytes")
        return _FakeProc()

    import asyncio as _asyncio
    monkeypatch.setattr(_asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    try:
        asyncio.run(routes_presentation._run_export(
            "job-fresh-export", output_path, present_path, combined_path, "ffmpeg", generation=0,
        ))
        assert os.path.exists(combined_path)
        task = routes_presentation._export_tasks.get("job-fresh-export")
        assert task and task["status"] == "done"
    finally:
        routes_presentation._export_tasks.pop("job-fresh-export", None)
        routes_presentation._export_generation.pop("job-fresh-export", None)


# ─────────────────────────────────────────────────────────────────────────
# POST /api/live-sync/{sync_id}/presentation-plan — nạp plan dựng ngoài
# vào manifest live-sync (thay plan AI yếu)
# ─────────────────────────────────────────────────────────────────────────

def _make_live_sync_manifest(tmp_path, monkeypatch, sync_id="yt_abc_deadbeef01"):
    import json as _json

    output_dir = tmp_path / "output"
    sync_dir = output_dir / "live_sync" / sync_id
    sync_dir.mkdir(parents=True)
    (sync_dir / "audio.mp3").write_bytes(b"audio")
    manifest = {
        "sync_id": sync_id,
        "lecture_id": "abc",
        "audio_filename": "audio.mp3",
        "duration_seconds": 10.0,
        "segments": [
            {"start": 0.0, "end": 4.0, "orig_start": 0.0, "orig_end": 4.0,
             "text": "hello one", "translation": "xin chao mot"},
            {"start": 5.0, "end": 9.0, "orig_start": 5.0, "orig_end": 9.0,
             "text": "hello two", "translation": "xin chao hai"},
        ],
    }
    (sync_dir / "manifest.json").write_text(
        _json.dumps(manifest, ensure_ascii=False), encoding="utf-8",
    )
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    return str(output_dir), sync_id


def test_import_live_sync_plan_404_for_unknown_sync_id(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    response = client.post(
        "/api/live-sync/yt_nothere_00000000/presentation-plan",
        json={"slides": []},
    )
    assert response.status_code == 404


def test_import_live_sync_plan_400_for_invalid_plan(monkeypatch, tmp_path):
    _make_live_sync_manifest(tmp_path, monkeypatch)
    response = client.post(
        "/api/live-sync/yt_abc_deadbeef01/presentation-plan",
        json={"slides": []},
    )
    assert response.status_code == 400


def test_import_live_sync_plan_replaces_plan_in_manifest(monkeypatch, tmp_path):
    from app import live_sync as live_sync_module

    output_dir, sync_id = _make_live_sync_manifest(tmp_path, monkeypatch)
    plan = {
        "slides": [{
            "title": "Slide dep tu skill",
            "bullets": [
                {"text": "y mot", "cue_from": 0, "cue_to": 0},
                {"text": "y hai", "cue_from": 1, "cue_to": 1},
            ],
        }],
    }

    response = client.post(f"/api/live-sync/{sync_id}/presentation-plan", json=plan)
    assert response.status_code == 200
    body = response.json()
    assert body["slides"] == 1
    assert body["generated_by"] == "external"

    saved = live_sync_module.load_manifest(output_dir, sync_id)
    stored = saved["presentation_plan"]
    assert stored["generated_by"] == "external"
    assert stored["slides"][0]["title"] == "Slide dep tu skill"
    # validate_and_repair_plan phải gắn mốc thời gian ms từ segments.
    assert stored["slides"][0]["bullets"][0]["cue_start_ms"] == 0
    assert stored["slides"][0]["bullets"][1]["cue_end_ms"] == 9000
    # Các field manifest khác không bị mất.
    assert saved["audio_filename"] == "audio.mp3"
    assert len(saved["segments"]) == 2


def test_import_live_sync_plan_clamps_out_of_range_cues(monkeypatch, tmp_path):
    from app import live_sync as live_sync_module

    output_dir, sync_id = _make_live_sync_manifest(tmp_path, monkeypatch)
    plan = {
        "slides": [{
            "title": "Cue vuot bien",
            "bullets": [{"text": "y", "cue_from": 0, "cue_to": 99}],
        }],
    }

    response = client.post(f"/api/live-sync/{sync_id}/presentation-plan", json=plan)
    assert response.status_code == 200
    saved = live_sync_module.load_manifest(output_dir, sync_id)
    bullet = saved["presentation_plan"]["slides"][0]["bullets"][0]
    assert bullet["cue_to"] == 1  # clamp về segment cuối
