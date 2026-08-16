import asyncio
import os

from fastapi.testclient import TestClient

from app import main

client = TestClient(main.app)


def _make_awaiting_subtitle_choice_job(job_id: str) -> main.Job:
    job = main.Job(job_id, "https://www.youtube.com/watch?v=abc123XYZ", source="youtube", output_mode="live_sync")
    job.status = "awaiting_subtitle_choice"
    job._subtitle_choice_event = asyncio.Event()
    return job


def _cleanup_job(job: main.Job) -> None:
    main.jobs.pop(job.id, None)
    if job.manual_subtitle_path and os.path.exists(job.manual_subtitle_path):
        os.remove(job.manual_subtitle_path)


def test_subtitle_choice_download_video_resumes_job():
    job = _make_awaiting_subtitle_choice_job("job-sub-choice-download")
    main.jobs[job.id] = job
    try:
        resp = client.post(f"/api/jobs/{job.id}/subtitle-choice", data={"choice": "download_video"})
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok", "choice": "download_video"}
        assert job.subtitle_choice == "download_video"
        assert job.manual_subtitle_path is None
        assert job._subtitle_choice_event.is_set()
    finally:
        _cleanup_job(job)


def test_subtitle_choice_manual_import_saves_file_and_resumes():
    job = _make_awaiting_subtitle_choice_job("job-sub-choice-manual")
    main.jobs[job.id] = job
    try:
        content = b"0:00\nHello world.\n0:05\nSecond line.\n"
        resp = client.post(
            f"/api/jobs/{job.id}/subtitle-choice",
            data={"choice": "manual_import"},
            files={"file": ("Video 1.md", content, "text/markdown")},
        )
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok", "choice": "manual_import"}
        assert job.subtitle_choice == "manual_import"
        assert job._subtitle_choice_event.is_set()
        assert job.manual_subtitle_path is not None
        assert os.path.exists(job.manual_subtitle_path)
        assert os.path.dirname(job.manual_subtitle_path) == main.SUB_MANUAL_DIR
        with open(job.manual_subtitle_path, "rb") as f:
            assert f.read() == content
    finally:
        _cleanup_job(job)


def test_subtitle_choice_rejects_wrong_status():
    job = _make_awaiting_subtitle_choice_job("job-sub-choice-wrong-status")
    job.status = "downloading"
    main.jobs[job.id] = job
    try:
        resp = client.post(f"/api/jobs/{job.id}/subtitle-choice", data={"choice": "download_video"})
        assert resp.status_code == 400
        assert not job._subtitle_choice_event.is_set()
    finally:
        _cleanup_job(job)


def test_subtitle_choice_rejects_invalid_choice_value():
    job = _make_awaiting_subtitle_choice_job("job-sub-choice-invalid-value")
    main.jobs[job.id] = job
    try:
        resp = client.post(f"/api/jobs/{job.id}/subtitle-choice", data={"choice": "bogus"})
        assert resp.status_code == 400
        assert not job._subtitle_choice_event.is_set()
    finally:
        _cleanup_job(job)


def test_subtitle_choice_manual_import_requires_file():
    job = _make_awaiting_subtitle_choice_job("job-sub-choice-missing-file")
    main.jobs[job.id] = job
    try:
        resp = client.post(f"/api/jobs/{job.id}/subtitle-choice", data={"choice": "manual_import"})
        assert resp.status_code == 400
        assert not job._subtitle_choice_event.is_set()
    finally:
        _cleanup_job(job)


def test_subtitle_choice_manual_import_rejects_wrong_extension():
    job = _make_awaiting_subtitle_choice_job("job-sub-choice-bad-ext")
    main.jobs[job.id] = job
    try:
        resp = client.post(
            f"/api/jobs/{job.id}/subtitle-choice",
            data={"choice": "manual_import"},
            files={"file": ("video.mp4", b"not a transcript", "video/mp4")},
        )
        assert resp.status_code == 400
        assert not job._subtitle_choice_event.is_set()
    finally:
        _cleanup_job(job)


def test_subtitle_choice_manual_import_rejects_oversized_file(monkeypatch):
    monkeypatch.setattr(main, "MAX_MANUAL_SUBTITLE_UPLOAD_BYTES", 10)
    job = _make_awaiting_subtitle_choice_job("job-sub-choice-oversized")
    main.jobs[job.id] = job
    try:
        resp = client.post(
            f"/api/jobs/{job.id}/subtitle-choice",
            data={"choice": "manual_import"},
            files={"file": ("transcript.md", b"0:00\nThis line is longer than ten bytes.\n", "text/markdown")},
        )
        assert resp.status_code == 400
        assert job.manual_subtitle_path is None
        assert not job._subtitle_choice_event.is_set()
    finally:
        _cleanup_job(job)


def test_subtitle_choice_job_not_found():
    resp = client.post("/api/jobs/does-not-exist/subtitle-choice", data={"choice": "download_video"})
    assert resp.status_code == 404
