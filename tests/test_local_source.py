"""Tests for local video files (already on disk) as a dub source alongside
youtube/udemy/facebook/etc. No yt-dlp/cookies involved - the path itself is
the source."""

import os

import pytest


def test_create_job_accepts_local_file_path(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from app import main

    monkeypatch.setattr(main, "DOWNLOADS_DIR", str(tmp_path / "downloads"))
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    os.makedirs(str(tmp_path / "downloads"), exist_ok=True)
    os.makedirs(str(tmp_path / "output"), exist_ok=True)

    local_video = tmp_path / "My Recording.mp4"
    local_video.write_bytes(b"fake video bytes")

    started = []

    class FakeTask:
        def cancel(self):
            pass

    def fake_create_task(coro):
        started.append(coro)
        coro.close()  # don't actually run the job
        return FakeTask()

    monkeypatch.setattr(main.asyncio, "create_task", fake_create_task)

    client = TestClient(main.app)
    resp = client.post(
        "/api/jobs",
        data={
            "url": str(local_video),
            "auto_translate": "on",
            "output_mode": "live_sync",  # must be coerced to "video" for local
        },
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    job = main.jobs.get(body.get("id") or body.get("job_id"))
    assert job is not None
    assert job.source == "local"
    assert job.output_mode == "video"


def test_create_job_accepts_uploaded_video_file(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from app import main

    monkeypatch.setattr(main, "DOWNLOADS_DIR", str(tmp_path / "downloads"))
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    monkeypatch.setattr(main, "UPLOADS_DIR", str(tmp_path / "downloads" / "_uploads"))
    os.makedirs(str(tmp_path / "downloads" / "_uploads"), exist_ok=True)
    os.makedirs(str(tmp_path / "output"), exist_ok=True)

    started = []

    class FakeTask:
        def cancel(self):
            pass

    def fake_create_task(coro):
        started.append(coro)
        coro.close()
        return FakeTask()

    monkeypatch.setattr(main.asyncio, "create_task", fake_create_task)

    client = TestClient(main.app)
    resp = client.post(
        "/api/jobs",
        data={"auto_translate": "on"},
        files={"local_video": ("My Recording.mp4", b"fake video bytes", "video/mp4")},
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    job = main.jobs.get(body.get("id") or body.get("job_id"))
    assert job is not None
    assert job.source == "local"
    assert job.output_mode == "video"
    assert os.path.isfile(job.download_url)
    assert os.path.dirname(job.download_url) == str(tmp_path / "downloads" / "_uploads")


def test_create_job_rejects_when_neither_url_nor_file_given():
    from fastapi.testclient import TestClient
    from app import main

    client = TestClient(main.app)
    resp = client.post("/api/jobs", data={"auto_translate": "on"})

    assert resp.status_code == 400


def test_create_job_rejects_nonexistent_path_as_invalid_url(tmp_path):
    from fastapi.testclient import TestClient
    from app import main

    client = TestClient(main.app)
    resp = client.post(
        "/api/jobs",
        data={
            "url": str(tmp_path / "does_not_exist.mp4"),
            "auto_translate": "on",
        },
    )

    assert resp.status_code == 400
