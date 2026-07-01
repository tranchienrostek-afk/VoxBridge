from fastapi.testclient import TestClient

from app import main


client = TestClient(main.app)


def test_create_live_sync_job_requires_udemy(monkeypatch):
    response = client.post(
        "/api/jobs",
        data={
            "url": "https://www.youtube.com/watch?v=abc",
            "output_mode": "live_sync",
        },
    )

    assert response.status_code == 400
    assert "udemy" in response.json()["detail"].lower()


def test_create_live_sync_job_uses_cookie_ref(monkeypatch, tmp_path):
    async def noop_run_job(_job):
        return None

    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    main.cookie_refs.clear()
    main.cookie_refs["live-ref"] = {"path": str(cookie_file), "user_agent": "UA"}
    monkeypatch.setattr(main, "run_job", noop_run_job)

    response = client.post(
        "/api/jobs",
        data={
            "url": "https://fpt.udemy.com/course/a/learn/lecture/55907463",
            "cookie_ref": "live-ref",
            "output_mode": "live_sync",
            "auto_translate": "on",
        },
    )

    assert response.status_code == 200
    job = main.jobs[response.json()["id"]]
    assert job.output_mode == "live_sync"
    assert job.cookies_file == str(cookie_file)


def test_live_sync_manifest_endpoint_serves_safe_manifest(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    sync_dir = output_dir / "live_sync" / "ud_1_abc"
    sync_dir.mkdir(parents=True)
    (sync_dir / "audio.mp3").write_bytes(b"audio")
    (sync_dir / "manifest.json").write_text(
        '{"sync_id":"ud_1_abc","lecture_id":"1","audio_filename":"audio.mp3","segments":[]}',
        encoding="utf-8",
    )
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))

    response = client.get("/api/live-sync/ud_1_abc/manifest")

    assert response.status_code == 200
    assert response.json()["sync_id"] == "ud_1_abc"
    assert "audio_url" in response.json()


def test_live_sync_resolve_endpoint_finds_manifest_by_url(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    sync_dir = output_dir / "live_sync" / "ud_55907505_abc"
    sync_dir.mkdir(parents=True)
    (sync_dir / "audio.mp3").write_bytes(b"audio")
    (sync_dir / "manifest.json").write_text(
        (
            '{"sync_id":"ud_55907505_abc","lecture_id":"55907505",'
            '"audio_filename":"audio.mp3","source_url":'
            '"https://fpt.udemy.com/course/x/learn/lecture/55907505","segments":[]}'
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))

    response = client.get(
        "/api/live-sync/resolve",
        params={"url": "https://fpt.udemy.com/course/y/learn/lecture/55907505#overview"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["sync_id"] == "ud_55907505_abc"
    assert body["audio_url"] == "/api/live-sync/ud_55907505_abc/audio"


def test_live_sync_resolve_endpoint_reports_missing_translation(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))

    response = client.get(
        "/api/live-sync/resolve",
        params={"url": "https://fpt.udemy.com/course/y/learn/lecture/55907505"},
    )

    assert response.status_code == 404
    assert "Chua co ban dich" in response.json()["detail"]


def test_live_sync_audio_endpoint_rejects_unknown_id(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path))

    response = client.get("/api/live-sync/../secret/audio")

    assert response.status_code in (404, 422)


def test_video_download_failure_preserves_specific_udemy_error():
    job = main.Job(
        "job1",
        "https://fpt.udemy.com/course/a/learn/lecture/55907505",
        source="udemy",
    )
    job.update("error", 18, "Bai giang nay co DRM/protected stream.")

    main._mark_video_download_failed(job, "Tai video that bai.")

    assert job.status == "error"
    assert "DRM/protected" in job.message
    assert "Live sync" in job.message
    assert job.error == job.message


def test_video_download_failure_uses_last_error_log_after_parallel_progress():
    job = main.Job(
        "job2",
        "https://fpt.udemy.com/course/a/learn/lecture/55907505",
        source="udemy",
    )
    job.update("error", 18, "Bai giang nay co DRM/protected stream.")
    job.update("translating", 55, "Dang tong hop TTS song song...")

    main._mark_video_download_failed(job, "Tai video ngam that bai.")

    assert "DRM/protected" in job.message
    assert "Live sync" in job.message
    assert job.error == job.message
