import asyncio

from fastapi.testclient import TestClient

from app import jobs_store, main


client = TestClient(main.app)


def test_create_live_sync_job_accepts_youtube_without_cookies(monkeypatch):
    async def noop_run_job(_job):
        return None

    monkeypatch.setattr(main, "run_job", noop_run_job)

    response = client.post(
        "/api/jobs",
        data={
            "url": "https://www.youtube.com/watch?v=abc123XYZ",
            "output_mode": "live_sync",
        },
    )

    assert response.status_code == 200
    job = main.jobs[response.json()["id"]]
    assert job.output_mode == "live_sync"
    assert job.source == "youtube"
    assert job.cookies_file is None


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


def test_live_sync_resolve_endpoint_finds_manifest_by_youtube_url(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    sync_dir = output_dir / "live_sync" / "yt_abc123XYZ_abc"
    sync_dir.mkdir(parents=True)
    (sync_dir / "audio.mp3").write_bytes(b"audio")
    (sync_dir / "manifest.json").write_text(
        (
            '{"sync_id":"yt_abc123XYZ_abc","lecture_id":"abc123XYZ",'
            '"audio_filename":"audio.mp3","source_url":'
            '"https://www.youtube.com/watch?v=abc123XYZ","segments":[]}'
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))

    response = client.get(
        "/api/live-sync/resolve",
        params={"url": "https://www.youtube.com/watch?v=abc123XYZ&list=PLxyz"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["sync_id"] == "yt_abc123XYZ_abc"
    assert body["audio_url"] == "/api/live-sync/yt_abc123XYZ_abc/audio"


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


def test_run_live_sync_job_saves_initial_manifest_before_tts_completes(monkeypatch, tmp_path):
    """The manifest must exist (unready) as soon as translation is done, well
    before TTS finishes — this is what lets the extension start polling and
    playing content within minutes of a very long video, instead of waiting
    for job.status == "done"."""
    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(main, "FFMPEG_EXE", "ffmpeg")

    sub_file = tmp_path / "sub.vtt"
    sub_file.write_text("WEBVTT\n", encoding="utf-8")

    segments = [
        {"start": 0.0, "end": 2.0, "text": "Hello one, this is the first sentence."},
        {"start": 3.0, "end": 5.0, "text": "Hello two, this is the second sentence."},
        {"start": 6.0, "end": 8.0, "text": "Hello three, this is the third sentence."},
    ]

    async def fake_download_subtitles_only(**kwargs):
        return str(sub_file)

    def fake_parse_subtitle_file(_path):
        return list(segments)

    async def fake_acquire_guarded_translations(job, segs, content_mode, ai_mode=False, run_dir=None):
        return [f"vi {i}" for i in range(len(segs))]

    saved_manifests = []

    manifest_seen_before_tts = {}

    async def fake_synthesize_tts_parallel(**kwargs):
        # At this point the *initial* manifest (unready) must already be on disk.
        loaded = _live_sync_module.load_manifest(str(output_dir), manifest_seen_before_tts["sync_id"])
        manifest_seen_before_tts["snapshot"] = loaded
        n = len(kwargs["segments"])
        results = []
        for i in range(n):
            if kwargs.get("on_segment_start"):
                await kwargs["on_segment_start"](i)
                if i == 1:
                    manifest_seen_before_tts["processing_snapshot"] = _live_sync_module.load_manifest(
                        str(output_dir),
                        manifest_seen_before_tts["sync_id"],
                    )
            path = tmp_path / f"seg_{i}.wav"
            from pydub import AudioSegment
            AudioSegment.silent(duration=200, frame_rate=24000).export(path, format="wav")
            results.append((i * 2000, 200, str(path), 0, {}))
            if kwargs.get("on_segment_done"):
                await kwargs["on_segment_done"](i, results[-1])
        return results

    async def fake_warm_vieneu_pool():
        return None

    monkeypatch.setattr("app.downloader.download_subtitles_only", fake_download_subtitles_only)
    monkeypatch.setattr("app.dub_helpers.parse_subtitle_file", fake_parse_subtitle_file)
    monkeypatch.setattr(main, "acquire_guarded_translations", fake_acquire_guarded_translations)
    monkeypatch.setattr("app.dubbing.synthesize_tts_parallel", fake_synthesize_tts_parallel)
    monkeypatch.setattr("app.dub_helpers.warm_vieneu_pool", fake_warm_vieneu_pool)

    from app import live_sync as _live_sync_module

    job = main.Job(
        "job-stream-1",
        "https://www.youtube.com/watch?v=streamtest1",
        source="youtube",
        ai_auto=True,
        tts_engine="edge_tts",  # skip the vieneu warm-pool branch's real engine work
    )

    # Compute the sync_id ahead of time so the fake TTS function can check the
    # manifest that should already be on disk before it's called.
    settings = main._live_sync_settings(job)
    key = _live_sync_module.build_settings_key(job.download_url, settings, source=job.source)
    manifest_seen_before_tts["sync_id"] = key.sync_id

    async def _fake_progress_cb(stage, pct, msg, meta=None):
        # Mirrors the real progress_cb in run_job() exactly (job.update +
        # persisted snapshot): run_live_sync_job now routes ALL of its own
        # status transitions (not just TTS-phase ones) through this callback,
        # not through direct job.update() calls that would never reach the
        # on-disk snapshot the "Lich su xu ly" dashboard reads from.
        job.update(stage, pct, msg, meta)
        jobs_store.save_job_snapshot(str(output_dir), job)

    run_dir = str(tmp_path / "run")
    asyncio.run(main.run_live_sync_job(job, run_dir, _fake_progress_cb))

    initial = manifest_seen_before_tts.get("snapshot")
    assert initial is not None, "initial manifest was not saved before TTS started"
    assert initial["segments_total"] == 3
    assert initial["segments_ready"] == 0
    assert all(seg["ready"] is False for seg in initial["segments"])

    processing = manifest_seen_before_tts.get("processing_snapshot")
    assert processing is not None, "processing manifest was not saved when TTS segment started"
    assert processing["segments_processing"] == [1]
    assert processing["segments"][1]["processing"] is True
    assert processing["segments"][0]["processing"] is False

    final = _live_sync_module.load_manifest(str(output_dir), key.sync_id)
    assert final["segments_ready"] == 3
    assert final["segments_processing"] == []
    assert all(seg["ready"] is True for seg in final["segments"])
    assert job.status == "done"

    # Regression: the persisted job snapshot (what "Lich su xu ly video don
    # le" reads via /api/jobs/history) must also reach "done" — it used to
    # freeze at whatever the last TTS-phase progress_cb call reported (e.g.
    # "85%, processed 166/166 segments") because run_live_sync_job's other
    # status transitions, including the terminal one, called job.update()
    # directly instead of the progress_cb it was given.
    persisted = jobs_store.load_job_snapshot(str(output_dir), job.id)
    assert persisted is not None
    assert persisted["status"] == "done"
    assert persisted["progress"] == 100


def test_run_job_persists_terminal_live_sync_snapshot(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    run_dir = tmp_path / "run"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(main, "create_run_dir", lambda _base_dir: str(run_dir))
    monkeypatch.setattr(main, "cleanup_run_dir", lambda _run_dir: None)

    async def fake_run_live_sync_job(job, _run_dir, _progress_cb):
        job.live_sync_id = "yt_abc123XYZ_abc"
        job.live_sync_audio_url = "/api/live-sync/yt_abc123XYZ_abc/audio"
        job.live_sync_manifest_url = "/api/live-sync/yt_abc123XYZ_abc/manifest"
        job.update("done", 100, "Live sync da san sang: yt_abc123XYZ_abc")

    monkeypatch.setattr(main, "run_live_sync_job", fake_run_live_sync_job)

    job = main.Job(
        "job-persist-live-sync",
        "https://www.youtube.com/watch?v=abc123XYZ",
        source="youtube",
        ai_auto=True,
        output_mode="live_sync",
    )

    asyncio.run(main.run_job(job))

    snapshot = jobs_store.load_job_snapshot(str(output_dir), job.id)
    assert snapshot is not None
    assert snapshot["status"] == "done"
    assert snapshot["progress"] == 100
    assert snapshot["live_sync"]["sync_id"] == "yt_abc123XYZ_abc"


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
