import asyncio
import threading
from pathlib import Path

from fastapi.testclient import TestClient

from app import jobs_store, main
from app import live_sync as _live_sync_module_top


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


def test_job_to_dict_live_sync_source_url_keeps_query_string(monkeypatch):
    """Regression: the "Mo video goc" link on the frontend uses
    live_sync.source_url as its href. That field must be the full,
    unmodified URL (with query string intact) — NOT job.url, which is
    sanitize_url_for_display()'d (query string and fragment stripped for
    the job-history list) and would produce a broken link for any URL
    that needs its query string to resolve, e.g. YouTube's ?v=<id>."""
    full_url = "https://www.youtube.com/watch?v=abc123XYZ&t=154s"
    job = main.Job("job-url-1", full_url, source="youtube", output_mode="live_sync")
    job.live_sync_id = "yt_abc123XYZ_deadbeef"
    job.live_sync_audio_url = "/api/live-sync/yt_abc123XYZ_deadbeef/audio"
    job.live_sync_manifest_url = "/api/live-sync/yt_abc123XYZ_deadbeef/manifest"
    job.live_sync_cache_hit = False

    d = job.to_dict()

    # The plain "url" field is deliberately sanitized for display — that's
    # unaffected by this fix and should stay stripped.
    assert d["url"] == "https://www.youtube.com/watch"
    # But the link target must keep the query string, or it points at a
    # video-less YouTube URL.
    assert d["live_sync"]["source_url"] == full_url


def test_create_live_sync_job_uses_cookie_ref(monkeypatch, tmp_path):
    async def noop_run_job(_job):
        return None

    cookie_file = tmp_path / "cookies.txt"
    # Phai la cookies Udemy that: create_job bo cookies khong thuoc domain cua
    # nguon (chan ref cua nen tang khac bi keo sang nham job).
    cookie_file.write_text(
        "# Netscape HTTP Cookie File\n"
        ".udemy.com\tTRUE\t/\tTRUE\t2000000000\taccess_token\ttoken-value\n",
        encoding="utf-8",
    )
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
    monkeypatch.setenv("LIVE_SYNC_START_SAVE_INTERVAL_S", "0.1")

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
                    # Ghi manifest "đang xử lý" giờ được gộp và chạy nền
                    # (không chặn TTS) — chỉ cần tới đĩa trong vài giây.
                    for _ in range(60):
                        await asyncio.sleep(0.05)
                        snap = _live_sync_module.load_manifest(
                            str(output_dir),
                            manifest_seen_before_tts["sync_id"],
                        )
                        if snap and snap.get("segments_processing") == [1]:
                            break
                    manifest_seen_before_tts["processing_snapshot"] = snap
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


def test_run_live_sync_job_exports_progressive_audio_to_versioned_files(monkeypatch, tmp_path):
    """Progressive exports must not overwrite the file the extension may be reading."""
    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(main, "FFMPEG_EXE", "ffmpeg")
    monkeypatch.setenv("LIVE_SYNC_PACKING", "0")
    monkeypatch.setenv("PUNCT_REALIGN_LIVE_SYNC", "0")

    sub_file = tmp_path / "sub.vtt"
    sub_file.write_text("WEBVTT\n", encoding="utf-8")
    segments = [
        {"start": float(i), "end": float(i) + 0.5, "text": f"segment {i}"}
        for i in range(9)
    ]

    async def fake_download_subtitles_only(**_kwargs):
        return str(sub_file)

    def fake_parse_subtitle_file(_path):
        return list(segments)

    async def fake_acquire_guarded_translations(_job, segs, _content_mode, ai_mode=False, run_dir=None):
        return [f"vi {i}" for i in range(len(segs))]

    export_paths = []

    def fake_export_timeline_audio(_segments, _results, output_path, **_kwargs):
        export_paths.append(output_path)
        from pathlib import Path
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "wb") as handle:
            handle.write(b"audio")
        return 1000

    async def fake_synthesize_tts_parallel(**kwargs):
        results = []
        for i in range(len(kwargs["segments"])):
            if kwargs.get("on_segment_start"):
                await kwargs["on_segment_start"](i)
            path = tmp_path / f"seg_{i}.wav"
            path.write_bytes(b"wav")
            result = (i * 1000, 200, str(path), 0, {})
            results.append(result)
            if kwargs.get("on_segment_done"):
                await kwargs["on_segment_done"](i, result)
        return results

    monkeypatch.setattr("app.downloader.download_subtitles_only", fake_download_subtitles_only)
    monkeypatch.setattr("app.dub_helpers.parse_subtitle_file", fake_parse_subtitle_file)
    monkeypatch.setattr(main, "acquire_guarded_translations", fake_acquire_guarded_translations)
    monkeypatch.setattr("app.live_sync.export_timeline_audio", fake_export_timeline_audio)
    monkeypatch.setattr("app.dubbing.synthesize_tts_parallel", fake_synthesize_tts_parallel)

    job = main.Job(
        "job-versioned-audio",
        "https://www.youtube.com/watch?v=versioned1",
        source="youtube",
        ai_auto=True,
        tts_engine="edge_tts",
    )

    async def fake_progress_cb(stage, pct, msg, meta=None):
        job.update(stage, pct, msg, meta)

    asyncio.run(main.run_live_sync_job(job, str(tmp_path / "run"), fake_progress_cb))

    basenames = [str(path).split("\\")[-1].split("/")[-1] for path in export_paths]
    assert len(set(basenames)) >= 2
    assert basenames[0] == "audio_000000.mp3"
    assert "audio.mp3" not in basenames

    settings = main._live_sync_settings(job)
    key = _live_sync_module_top.build_settings_key(job.download_url, settings, source=job.source)
    final = _live_sync_module_top.load_manifest(str(output_dir), key.sync_id)
    assert final["audio_filename"].startswith("audio_")


def test_run_live_sync_job_does_not_publish_missing_progressive_audio_file(monkeypatch, tmp_path):
    """If a non-final progressive export is skipped, manifest must keep the last real audio file."""
    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(main, "FFMPEG_EXE", "ffmpeg")
    monkeypatch.setenv("LIVE_SYNC_PACKING", "0")
    monkeypatch.setenv("PUNCT_REALIGN_LIVE_SYNC", "0")

    sub_file = tmp_path / "sub.vtt"
    sub_file.write_text("WEBVTT\n", encoding="utf-8")
    # Long enough (words + duration) that merge_short_segments keeps all 12
    # cues distinct — the periodic export threshold (EXPORT_EVERY_N=8) must
    # actually be crossed for this test to exercise the skipped export.
    segments = [
        {
            "start": float(i * 3),
            "end": float(i * 3 + 1.5),
            "text": f"Hello there this is test segment number {i} speaking now.",
        }
        for i in range(12)
    ]

    async def fake_download_subtitles_only(**_kwargs):
        return str(sub_file)

    def fake_parse_subtitle_file(_path):
        return list(segments)

    async def fake_acquire_guarded_translations(_job, segs, _content_mode, ai_mode=False, run_dir=None):
        return [f"vi {i}" for i in range(len(segs))]

    export_calls = []

    def fake_export_timeline_audio(_segments, _results, output_path, **kwargs):
        export_calls.append((output_path, kwargs.get("force")))
        from pathlib import Path
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.name == "audio_000001.mp3" and not kwargs.get("force"):
            # Simulate a lying/failed progressive export: reports a duration
            # but never writes the file (real single-flight skips return
            # None; a crash between temp-write and rename looks like this).
            return 1000
        path.write_bytes(b"audio")
        return 1000

    real_save_manifest = _live_sync_module_top.save_manifest
    missing_publications = []

    def spy_save_manifest(output_dir_arg, manifest):
        audio_path = Path(output_dir_arg) / "live_sync" / manifest["sync_id"] / manifest["audio_filename"]
        if not audio_path.is_file():
            missing_publications.append(manifest["audio_filename"])
        return real_save_manifest(output_dir_arg, manifest)

    async def fake_synthesize_tts_parallel(**kwargs):
        results = []
        for i in range(len(kwargs["segments"])):
            if kwargs.get("on_segment_start"):
                await kwargs["on_segment_start"](i)
            path = tmp_path / f"seg_{i}.wav"
            path.write_bytes(b"wav")
            result = (i * 1000, 200, str(path), 0, {})
            results.append(result)
            if kwargs.get("on_segment_done"):
                await kwargs["on_segment_done"](i, result)
        return results

    monkeypatch.setattr("app.downloader.download_subtitles_only", fake_download_subtitles_only)
    monkeypatch.setattr("app.dub_helpers.parse_subtitle_file", fake_parse_subtitle_file)
    monkeypatch.setattr(main, "acquire_guarded_translations", fake_acquire_guarded_translations)
    monkeypatch.setattr("app.live_sync.export_timeline_audio", fake_export_timeline_audio)
    monkeypatch.setattr("app.live_sync.save_manifest", spy_save_manifest)
    monkeypatch.setattr("app.dubbing.synthesize_tts_parallel", fake_synthesize_tts_parallel)

    job = main.Job(
        "job-missing-audio-version",
        "https://www.youtube.com/watch?v=missingaudio1",
        source="youtube",
        ai_auto=True,
        tts_engine="edge_tts",
    )

    async def fake_progress_cb(stage, pct, msg, meta=None):
        job.update(stage, pct, msg, meta)

    asyncio.run(main.run_live_sync_job(job, str(tmp_path / "run"), fake_progress_cb))

    assert missing_publications == []
    assert any(path.endswith("audio_000001.mp3") and force is False for path, force in export_calls)
    # The refused write must NOT poison audio_export_state: no manifest-only
    # save (on_segment_start) may react to the "missing" audio_000001 by
    # forcing extra exports (that reaction — with an inconsistent snapshot —
    # was one leg of the mass ready-but-silent bug), and the final forced
    # save retries the SAME version number instead of skipping past it.
    assert [Path(p).name for p, f in export_calls if f] == ["audio_000001.mp3"]
    versions_attempted = {Path(p).name for p, _f in export_calls}
    assert versions_attempted == {"audio_000000.mp3", "audio_000001.mp3"}


def test_run_live_sync_job_auto_applies_translation_from_whole_course_batch(monkeypatch, tmp_path):
    """Regression: a manual live-sync job for a LinkedIn lecture whose
    translation was ALREADY supplied via the whole-course translate-batch
    import (app/routes_linkedin_translate.py) must reuse it instead of
    pausing at awaiting_translation and asking the user to paste "just this
    one video"'s translation again — this happens whenever a job for that
    lecture is created OUTSIDE the batch orchestrator (the user resubmitting
    the main dub form, or the browser extension creating a job as it
    navigates to the lecture's page)."""
    from app import linkedin_translate_batches as batches

    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(main, "FFMPEG_EXE", "ffmpeg")
    monkeypatch.setenv("LIVE_SYNC_PACKING", "0")
    monkeypatch.setenv("PUNCT_REALIGN_LIVE_SYNC", "0")

    lecture_url = "https://www.linkedin.com/learning/some-course/lesson-two"
    sub_file = tmp_path / "sub.vtt"
    sub_file.write_text("WEBVTT\n", encoding="utf-8")
    # >= 6 words/cue and >= 1.5s gaps so merge_short_segments (min 6 words)
    # doesn't collapse these into 1 segment before the count-match check.
    segments = [
        {"start": float(i) * 5.0, "end": float(i) * 5.0 + 3.5,
         "text": f"This is sentence number {i} for testing purposes here."}
        for i in range(2)
    ]

    state = batches.new_translate_batch_state(
        course_id="some-course", course_url=lecture_url, course_title="Some course",
        cookie_ref=None,
        settings={"target_language": "vi", "tts_engine": "vieneu", "voice": "", "content_mode": "default",
                  "translation_mode": "manual_batch", "quiz_enabled": True},
        lectures=[{
            "lecture_id": "2", "title": "Lesson two", "order": 2, "chapter": "", "url": lecture_url,
            "global_start_index": 1, "global_end_index": 2, "segment_count": 2,
            "status": "pending", "sync_id": None, "error": None,
            "current_stage": None, "current_message": None, "updated_at": None,
            # Already imported via the whole-course batch — different from this
            # job's own on-the-fly numbering, proving it was actually reused.
            "translation_text": "[1] Cau tieng Viet mot.\n[2] Cau tieng Viet hai.",
        }],
        total_segments=2,
    )
    batches.save_translate_batch(str(output_dir), state)

    async def fake_download_subtitles_only(**_kwargs):
        return str(sub_file)

    def fake_parse_subtitle_file(_path):
        return list(segments)

    def fake_export_timeline_audio(_segments, _results, output_path, **_kwargs):
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(b"audio")
        return 1000

    async def fake_synthesize_tts_parallel(**kwargs):
        results = []
        for i in range(len(kwargs["segments"])):
            if kwargs.get("on_segment_start"):
                await kwargs["on_segment_start"](i)
            path = tmp_path / f"seg_{i}.wav"
            path.write_bytes(b"wav")
            result = (i * 1000, 200, str(path), 0, {})
            results.append(result)
            if kwargs.get("on_segment_done"):
                await kwargs["on_segment_done"](i, result)
        return results

    monkeypatch.setattr("app.downloader.download_subtitles_only", fake_download_subtitles_only)
    monkeypatch.setattr("app.dub_helpers.parse_subtitle_file", fake_parse_subtitle_file)
    monkeypatch.setattr("app.live_sync.export_timeline_audio", fake_export_timeline_audio)
    monkeypatch.setattr("app.dubbing.synthesize_tts_parallel", fake_synthesize_tts_parallel)

    # Lesson URL has DIFFERENT tracking query params than what was stored at
    # export time — must still match via sanitize_url_for_display normalization.
    job = main.Job(
        "job-reuse-batch-translation",
        lecture_url + "?resume=false&u=999",
        source="linkedin_learning",
        ai_auto=False,
        auto_translate=False,
        output_mode="live_sync",
        tts_engine="edge_tts",
    )

    async def fake_progress_cb(stage, pct, msg, meta=None):
        job.update(stage, pct, msg, meta)

    # A broken fix would hang forever on job._resume_event.wait() — nothing
    # else in this test would ever set it, unlike a real human paste via
    # POST /api/jobs/{id}/translation. Timeout turns that into a fast failure.
    asyncio.run(asyncio.wait_for(
        main.run_live_sync_job(job, str(tmp_path / "run"), fake_progress_cb), timeout=10.0,
    ))

    assert job.status == "done"
    assert job.transcript_vi == ["Cau tieng Viet mot.", "Cau tieng Viet hai."]


def test_run_live_sync_job_tracks_voiced_and_in_audio_and_prunes_old_versions(monkeypatch, tmp_path):
    """The streaming-frontier contract: a cue flips `voiced` the moment its
    TTS result lands, but `in_audio` only after a VERIFIED export actually
    contains it — the extension gates playback on voiced && !in_audio to
    avoid playing silent windows at the frontier. After the final save, all
    voiced cues are in_audio and superseded audio_NNNNNN versions are pruned."""
    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(main, "FFMPEG_EXE", "ffmpeg")
    monkeypatch.setattr("app.dub_helpers.is_live_sync_packing_enabled", lambda: False)

    sub_file = tmp_path / "sub.vtt"
    sub_file.write_text("WEBVTT\n", encoding="utf-8")
    segments = [
        {
            "start": float(i * 3),
            "end": float(i * 3 + 1.5),
            "text": f"Hello there this is test segment number {i} speaking now.",
        }
        for i in range(12)
    ]

    async def fake_download_subtitles_only(**_kwargs):
        return str(sub_file)

    def fake_parse_subtitle_file(_path):
        return list(segments)

    async def fake_acquire_guarded_translations(_job, segs, _content_mode, ai_mode=False, run_dir=None):
        return [f"vi {i}" for i in range(len(segs))]

    # Drive the REAL accumulator and export_to (so exported_indices reflects
    # what each file really contains) but skip the mp3 encode — touch the file.
    def fake_encode(_segment, out, _fmt, **_kwargs):
        path = Path(out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"audio")

    monkeypatch.setattr(_live_sync_module_top, "_atomic_export_audio", fake_encode)
    fake_export_timeline_audio = _live_sync_module_top.export_timeline_audio

    saved_manifests = []
    real_save_manifest = _live_sync_module_top.save_manifest

    def spy_save_manifest(output_dir_arg, manifest):
        saved_manifests.append(manifest)
        return real_save_manifest(output_dir_arg, manifest)

    async def fake_synthesize_tts_parallel(**kwargs):
        from pydub import AudioSegment
        results = []
        for i in range(len(kwargs["segments"])):
            if kwargs.get("on_segment_start"):
                await kwargs["on_segment_start"](i)
            path = tmp_path / f"seg_{i}.wav"
            AudioSegment.silent(duration=200, frame_rate=24000).export(path, format="wav")
            result = (i * 3000, 1500, str(path), 0, {})
            results.append(result)
            if kwargs.get("on_segment_done"):
                await kwargs["on_segment_done"](i, result)
        return results

    monkeypatch.setattr("app.downloader.download_subtitles_only", fake_download_subtitles_only)
    monkeypatch.setattr("app.dub_helpers.parse_subtitle_file", fake_parse_subtitle_file)
    monkeypatch.setattr(main, "acquire_guarded_translations", fake_acquire_guarded_translations)
    monkeypatch.setattr("app.live_sync.export_timeline_audio", fake_export_timeline_audio)
    monkeypatch.setattr("app.live_sync.save_manifest", spy_save_manifest)
    monkeypatch.setattr("app.dubbing.synthesize_tts_parallel", fake_synthesize_tts_parallel)

    job = main.Job(
        "job-frontier-1",
        "https://www.youtube.com/watch?v=frontier00001",
        source="youtube",
        ai_auto=True,
        tts_engine="edge_tts",
    )

    async def fake_progress_cb(stage, pct, msg, meta=None):
        job.update(stage, pct, msg, meta)

    asyncio.run(main.run_live_sync_job(job, str(tmp_path / "run"), fake_progress_cb))

    # At least one PROGRESSIVE save must show the frontier: a cue already
    # voiced whose audio hasn't been exported yet.
    frontier_seen = any(
        any(seg.get("voiced") and not seg.get("in_audio") for seg in m.get("segments", []))
        for m in saved_manifests[:-1]
    )
    assert frontier_seen, "no manifest ever showed voiced && !in_audio at the streaming frontier"

    final = saved_manifests[-1]
    voiced = [seg for seg in final["segments"] if seg.get("voiced")]
    assert voiced, "no voiced segments in final manifest"
    assert all(seg.get("in_audio") for seg in voiced)

    # Superseded progressive exports are pruned — only the final version
    # (the one the manifest references) survives.
    sync_dir = output_dir / "live_sync" / final["sync_id"]
    remaining = sorted(p.name for p in sync_dir.glob("audio_*.mp3"))
    assert remaining == [final["audio_filename"]]
    assert not list(sync_dir.glob("*.tmp"))


def test_run_live_sync_job_counts_permanently_skippable_cues_as_ready(monkeypatch, tmp_path):
    """A [Music]/too-short cue that synthesize_and_fit always returns None
    for must still count toward segments_ready, or segments_ready can never
    reach segments_total — which stalls the extension's isFullyStreamed()
    check forever and can pause playback indefinitely at that cue's window."""
    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(main, "FFMPEG_EXE", "ffmpeg")

    sub_file = tmp_path / "sub.vtt"
    sub_file.write_text("WEBVTT\n", encoding="utf-8")

    segments = [
        {"start": 0.0, "end": 2.0, "text": "Hello one, this is the first sentence."},
        {"start": 3.0, "end": 3.2, "text": "[Music]"},
        {"start": 6.0, "end": 8.0, "text": "Hello three, this is the third sentence."},
    ]

    async def fake_download_subtitles_only(**kwargs):
        return str(sub_file)

    def fake_parse_subtitle_file(_path):
        return list(segments)

    async def fake_acquire_guarded_translations(job, segs, content_mode, ai_mode=False, run_dir=None):
        return ["vi 0", "[nhac]", "vi 2"]

    async def fake_synthesize_tts_parallel(**kwargs):
        n = len(kwargs["segments"])
        results = []
        for i in range(n):
            if kwargs.get("on_segment_start"):
                await kwargs["on_segment_start"](i)
            if i == 1:
                # Mirrors the real synthesize_and_fit: a bracketed non-speech
                # cue always yields None, never a real TTS result.
                results.append(None)
            else:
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
        "job-skippable-1",
        "https://www.youtube.com/watch?v=skippabletest1",
        source="youtube",
        ai_auto=True,
        tts_engine="edge_tts",
    )

    settings = main._live_sync_settings(job)
    key = _live_sync_module.build_settings_key(job.download_url, settings, source=job.source)

    async def _fake_progress_cb(stage, pct, msg, meta=None):
        job.update(stage, pct, msg, meta)
        jobs_store.save_job_snapshot(str(output_dir), job)

    run_dir = str(tmp_path / "run")
    asyncio.run(main.run_live_sync_job(job, run_dir, _fake_progress_cb))

    final = _live_sync_module.load_manifest(str(output_dir), key.sync_id)
    assert final["segments_total"] == 3
    # Without the fix this stays 2 forever (the [Music] cue's result is
    # permanently None), so segments_ready never reaches segments_total.
    assert final["segments_ready"] == 3
    assert all(seg["ready"] is True for seg in final["segments"])
    assert final["segments"][1]["text"] == "[Music]"


def test_run_live_sync_job_counts_permanently_failed_cues_as_ready(monkeypatch, tmp_path):
    """A cue that LOOKS synthesizable (ordinary text, not caught by
    is_permanently_skippable_cue) but permanently fails TTS after exhausting
    the whole retry ladder (garbled/unsupported characters, etc.) must still
    count toward segments_ready once on_segment_done fires for it — not just
    cues is_permanently_skippable_cue recognized in advance. Without this,
    segments_ready can never reach segments_total even after the job is 100%
    done, and the extension pauses playback forever at that cue's window."""
    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(main, "FFMPEG_EXE", "ffmpeg")

    sub_file = tmp_path / "sub.vtt"
    sub_file.write_text("WEBVTT\n", encoding="utf-8")

    segments = [
        {"start": 0.0, "end": 2.0, "text": "Hello one, this is the first sentence."},
        {"start": 3.0, "end": 5.0, "text": "Hello two, ordinary text that just fails TTS."},
        {"start": 6.0, "end": 8.0, "text": "Hello three, this is the third sentence."},
    ]

    async def fake_download_subtitles_only(**kwargs):
        return str(sub_file)

    def fake_parse_subtitle_file(_path):
        return list(segments)

    async def fake_acquire_guarded_translations(job, segs, content_mode, ai_mode=False, run_dir=None):
        return ["vi 0", "vi 1", "vi 2"]

    async def fake_synthesize_tts_parallel(**kwargs):
        n = len(kwargs["segments"])
        results = []
        for i in range(n):
            if kwargs.get("on_segment_start"):
                await kwargs["on_segment_start"](i)
            if i == 1:
                # Mirrors synthesize_and_fit exhausting its whole retry
                # ladder (normalize -> LLM simplify/shorten -> split-cue ->
                # pool recycle -> edge_tts) and still returning None — not a
                # deliberate pre-check skip, a genuine permanent failure.
                results.append(None)
            else:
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
    from app import dub_helpers

    # Sanity check the premise: this cue must NOT be pre-classified as
    # skippable, or the test wouldn't be exercising the failure path at all.
    assert dub_helpers.is_permanently_skippable_cue(segments[1]["text"], "vi 1", 2000) is False

    job = main.Job(
        "job-permafail-1",
        "https://www.youtube.com/watch?v=permafailtest1",
        source="youtube",
        ai_auto=True,
        tts_engine="edge_tts",
    )

    settings = main._live_sync_settings(job)
    key = _live_sync_module.build_settings_key(job.download_url, settings, source=job.source)

    async def _fake_progress_cb(stage, pct, msg, meta=None):
        job.update(stage, pct, msg, meta)
        jobs_store.save_job_snapshot(str(output_dir), job)

    run_dir = str(tmp_path / "run")
    asyncio.run(main.run_live_sync_job(job, run_dir, _fake_progress_cb))

    final = _live_sync_module.load_manifest(str(output_dir), key.sync_id)
    assert final["segments_total"] == 3
    # Without the fix this stays 2 forever (segment 1's result is permanently
    # None, and it's not in skippable_indices since it looked synthesizable).
    assert final["segments_ready"] == 3
    assert all(seg["ready"] is True for seg in final["segments"])
    assert final["segments"][1]["ready"] is True


def test_run_live_sync_job_persists_manifest_only_fallback_when_final_audio_export_fails(monkeypatch, tmp_path):
    """Regression: when the final (force_export=True) audio export keeps
    failing (e.g. the extension is actively streaming audio.mp3 via
    FileResponse, which holds an open file handle on Windows — exactly what
    happens when a viewer is watching the video while the job is still
    running), the code used to build a corrected manifest-only fallback
    (export_audio=False) but never actually call save_manifest() on it — it
    only lived in a local variable. Since manifest.json still existed on
    disk (from the last successful periodic on_segment_done save),
    load_manifest() found that STALE file instead of falling back to the
    in-memory fallback, and it never gets corrected again because the job
    has already finished. The on-disk manifest stays permanently stuck
    below segments_total, so the extension's isFullyStreamed() check never
    becomes true and playback pauses forever at that point — even though
    every segment actually finished synthesizing successfully."""
    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(main, "FFMPEG_EXE", "ffmpeg")

    sub_file = tmp_path / "sub.vtt"
    sub_file.write_text("WEBVTT\n", encoding="utf-8")

    # Fewer segments than EXPORT_EVERY_N=8 so no periodic on_segment_done
    # save ever fires — only the initial placeholder (0 ready) exists on
    # disk before the final save, isolating the exact bug: does the final
    # attempt's fallback ever get persisted, or does the placeholder stick?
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

    def fake_export_timeline_audio(segments, results, output_path, frame_rate=24000,
                                    accumulator=None, force=False, completed_indices=None):
        if force:
            # Simulates the real WinError 5 (Access Denied) contention when
            # a viewer is actively streaming audio.mp3 during the final save.
            raise OSError("Simulated: audio.mp3 is locked by an active reader")
        from pathlib import Path
        out_path = Path(output_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"fake-mp3-bytes")
        return 8000

    monkeypatch.setattr("app.live_sync.export_timeline_audio", fake_export_timeline_audio)

    async def fake_synthesize_tts_parallel(**kwargs):
        n = len(kwargs["segments"])
        results = []
        for i in range(n):
            if kwargs.get("on_segment_start"):
                await kwargs["on_segment_start"](i)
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
        "job-final-fallback-1",
        "https://www.youtube.com/watch?v=finalfallbacktest1",
        source="youtube",
        ai_auto=True,
        tts_engine="edge_tts",
    )

    settings = main._live_sync_settings(job)
    key = _live_sync_module.build_settings_key(job.download_url, settings, source=job.source)

    async def _fake_progress_cb(stage, pct, msg, meta=None):
        job.update(stage, pct, msg, meta)
        jobs_store.save_job_snapshot(str(output_dir), job)

    run_dir = str(tmp_path / "run")
    import pytest
    Path(run_dir).mkdir()
    recovery_file = Path(run_dir) / "fitted-cue.wav"
    recovery_file.write_bytes(b"keep for recovery")
    with pytest.raises(RuntimeError, match="Khong xuat duoc audio live sync cuoi"):
        asyncio.run(main.run_live_sync_job(job, run_dir, _fake_progress_cb))
    assert job.status != "done"
    assert recovery_file.read_bytes() == b"keep for recovery"
    import json
    events_path = output_dir / "live_sync" / key.sync_id / "export_events.jsonl"
    events = [json.loads(line) for line in events_path.read_text().splitlines()]
    failures = [event for event in events if event["phase"] == "finalize_error"]
    assert [event["attempt"] for event in failures] == [1, 2, 3, 4, 5]
    assert all(event["job_id"] == job.id for event in failures)
    assert "locked by an active reader" in failures[-1]["traceback"]

    final = _live_sync_module.load_manifest(str(output_dir), key.sync_id)
    assert final is not None
    assert final["segments_total"] == 3
    # Without the fix this stays at 0 (the initial placeholder) forever,
    # since the corrected fallback manifest was never written to disk.
    assert final["segments_ready"] == 3
    assert all(seg["ready"] is True for seg in final["segments"])


def test_run_live_sync_job_completed_snapshot_never_outruns_results(monkeypatch, tmp_path):
    """Regression for the two-silent-segment bug: _build_manifest's
    completed_indices argument must be snapshotted at the exact same instant
    as its results_so_far argument. Before the fix, _build_manifest read the
    LIVE completed_indices set lazily, inside the executor-thread lambda, at
    whatever time that lambda actually got to run — so a call queued behind a
    busy single-worker executor would, by the time it finally ran, see
    completed_indices already containing segments whose real result wasn't in
    ITS OWN frozen results_so_far snapshot (captured earlier, before
    scheduling). TimelineAccumulator's sequential walk marks any such index
    "done, nothing to place" PERMANENTLY (self._placed short-circuits every
    later call, including the guaranteed final save) — the manifest still
    reports ready=true (from the final results list) but the exported track
    is silent at that segment's window forever.

    Reproduced deterministically here by pinning the event loop's executor to
    a single worker: segment 7 (which crosses EXPORT_EVERY_N=8 and triggers
    an export) has its executor call forced to queue behind a blocker while
    segments 8-11 complete and mutate live_results/completed_indices on the
    event-loop thread in the meantime — exactly the interleaving that broke
    the old code. With the fix (completed_indices frozen synchronously
    alongside results_so_far in on_segment_done, same statement group, no
    await between them), every segment still ends up placed regardless of
    when its queued executor call actually runs.
    """
    from concurrent.futures import ThreadPoolExecutor

    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(main, "FFMPEG_EXE", "ffmpeg")

    sub_file = tmp_path / "sub.vtt"
    sub_file.write_text("WEBVTT\n", encoding="utf-8")

    n_segments = 12
    segments = [
        {
            "start": float(i * 3),
            "end": float(i * 3 + 1.5),
            "text": f"Hello there this is test segment number {i} speaking now.",
        }
        for i in range(n_segments)
    ]

    async def fake_download_subtitles_only(**kwargs):
        return str(sub_file)

    def fake_parse_subtitle_file(_path):
        return list(segments)

    # Isolate this test to the race condition itself — merge_short_segments
    # (min_words gate) and pack_segments (close-adjacent gate) are unrelated
    # pipeline stages that would otherwise collapse these 12 segments into
    # fewer, defeating the fixed indices this test relies on.
    monkeypatch.setattr("app.dub_helpers.is_live_sync_packing_enabled", lambda: False)

    async def fake_acquire_guarded_translations(job, segs, content_mode, ai_mode=False, run_dir=None):
        return [f"vi {i}" for i in range(len(segs))]

    captured_accumulator = {"instance": None}
    real_add_new_clips = _live_sync_module_top.TimelineAccumulator.add_new_clips

    def patched_add_new_clips(self, results, completed_indices=None, force_seal=False):
        captured_accumulator["instance"] = self
        return real_add_new_clips(
            self, results, completed_indices=completed_indices, force_seal=force_seal
        )

    monkeypatch.setattr(
        _live_sync_module_top.TimelineAccumulator, "add_new_clips", patched_add_new_clips
    )

    block_event = threading.Event()

    async def fake_synthesize_tts_parallel(**kwargs):
        n = len(kwargs["segments"])
        on_done = kwargs.get("on_segment_done")
        results = []
        for i in range(n):
            path = tmp_path / f"seg_{i}.wav"
            from pydub import AudioSegment
            AudioSegment.silent(duration=200, frame_rate=24000).export(path, format="wav")
            results.append((i * 2000, 200, str(path), 0, {}))

        loop = asyncio.get_running_loop()

        # 0..6: below the EXPORT_EVERY_N=8 threshold, on_segment_done returns
        # without touching the executor at all — nothing to queue yet.
        for i in range(7):
            await on_done(i, results[i])

        # Occupy the single-worker executor BEFORE segment 7 crosses the
        # threshold, so its export call is forced to queue behind this.
        blocker_future = loop.run_in_executor(None, lambda: block_event.wait(timeout=5))
        await asyncio.sleep(0.05)  # let the blocker actually claim the one worker

        # idx 7 crosses the threshold -> schedules its own executor call,
        # which queues (blocked). Run as a background task so this coroutine
        # can keep going without waiting for it.
        task7 = asyncio.create_task(on_done(7, results[7]))
        await asyncio.sleep(0.05)  # let task7 reach run_in_executor and enqueue

        # While segment 7's export sits queued, complete 8-11 — mutating
        # live_results/completed_indices on the event-loop thread right now,
        # before segment 7's queued call ever gets to run.
        for i in range(8, n):
            await on_done(i, results[i])

        block_event.set()
        await blocker_future
        await task7
        return results

    async def fake_warm_vieneu_pool():
        return None

    monkeypatch.setattr("app.downloader.download_subtitles_only", fake_download_subtitles_only)
    monkeypatch.setattr("app.dub_helpers.parse_subtitle_file", fake_parse_subtitle_file)
    monkeypatch.setattr(main, "acquire_guarded_translations", fake_acquire_guarded_translations)
    monkeypatch.setattr("app.dubbing.synthesize_tts_parallel", fake_synthesize_tts_parallel)
    monkeypatch.setattr("app.dub_helpers.warm_vieneu_pool", fake_warm_vieneu_pool)

    job = main.Job(
        "job-race-1",
        "https://www.youtube.com/watch?v=racetest1",
        source="youtube",
        ai_auto=True,
        tts_engine="edge_tts",
    )

    settings = main._live_sync_settings(job)
    key = _live_sync_module_top.build_settings_key(job.download_url, settings, source=job.source)

    async def _fake_progress_cb(stage, pct, msg, meta=None):
        job.update(stage, pct, msg, meta)
        jobs_store.save_job_snapshot(str(output_dir), job)

    async def _run_with_single_worker_executor():
        loop = asyncio.get_running_loop()
        executor = ThreadPoolExecutor(max_workers=1)
        loop.set_default_executor(executor)
        try:
            await main.run_live_sync_job(job, run_dir, _fake_progress_cb)
        finally:
            executor.shutdown(wait=True)

    run_dir = str(tmp_path / "run")
    asyncio.run(_run_with_single_worker_executor())

    final = _live_sync_module_top.load_manifest(str(output_dir), key.sync_id)
    assert final["segments_total"] == n_segments
    assert final["segments_ready"] == n_segments

    # The real regression: before the fix, segments 8-11 (completed while
    # segment 7's queued call was still waiting on the busy executor) would
    # be marked "done, nothing to place" by that delayed call — permanently
    # silent in the exported track even though the manifest reports
    # ready=true. Check the accumulator's own bookkeeping directly, since the
    # manifest's per-segment start/end falls back to the original (still
    # non-zero) timestamps for a never-placed cue and wouldn't reveal the gap.
    acc = captured_accumulator["instance"]
    assert acc is not None
    assert acc.stats["placed_count"] == n_segments
    assert len(acc.placed_windows) == n_segments
    assert len(acc.placed_windows) == n_segments


def _live_sync_packed_from_fixture():
    """Shared fixture for the two realign/packed_from tests below — 4
    contiguous (0-gap) original lines that pack_segments merges into ONE
    packed cue, whose single translated blob contains a mid-text period that
    lands realign's split boundary INSIDE what was originally line 1's time
    window (2.0-4.0s) — verified directly against realign_segments_by_punctuation
    before being wired into this end-to-end test."""
    segments_prepack = [
        {"start": 0.0, "end": 2.0, "text": "Hello everyone welcome to this course today"},
        {"start": 2.0, "end": 4.0, "text": "We will learn something very important now"},
        {"start": 4.0, "end": 6.0, "text": "Please pay attention to every single detail"},
        {"start": 6.0, "end": 8.0, "text": "Thank you very much for watching this video"},
    ]
    translation = (
        "Xin chao tat ca cac ban toi day de cung nhau bat dau bai hoc thu vi ngay hom nay nhe. "
        "Va bay gio chung ta se cung nhau kham pha nhung dieu thu vi va bo ich trong bai giang nay."
    )
    return segments_prepack, translation


def test_run_live_sync_job_realign_preserves_packed_from_for_manifest_sub_segments(monkeypatch, tmp_path):
    """Regression for the audit finding that realign_segments_by_punctuation
    silently dropped `packed_from` after pack_segments attached it — breaking
    the manifest's sub_segments re-split-for-display feature. The punctuation
    split here lands INSIDE original line 1's window, so packed_from must be
    RECOMPUTED from actual time overlap (not simply carried over from
    pack_segments' [0,1,2,3])."""
    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(main, "FFMPEG_EXE", "ffmpeg")

    sub_file = tmp_path / "sub.vtt"
    sub_file.write_text("WEBVTT\n", encoding="utf-8")

    segments_prepack, translation = _live_sync_packed_from_fixture()

    async def fake_download_subtitles_only(**kwargs):
        return str(sub_file)

    def fake_parse_subtitle_file(_path):
        return [dict(s) for s in segments_prepack]

    async def fake_acquire_guarded_translations(job, segs, content_mode, ai_mode=False, run_dir=None):
        assert len(segs) == 1, "expected pack_segments to have merged all 4 lines into one cue"
        return [translation]

    async def fake_synthesize_tts_parallel(**kwargs):
        n = len(kwargs["segments"])
        results = []
        for i in range(n):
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
        "job-packed-from-1",
        "https://www.youtube.com/watch?v=packedfromtest1",
        source="youtube",
        ai_auto=True,
        tts_engine="edge_tts",
    )

    settings = main._live_sync_settings(job)
    key = _live_sync_module.build_settings_key(job.download_url, settings, source=job.source)

    async def _fake_progress_cb(stage, pct, msg, meta=None):
        job.update(stage, pct, msg, meta)

    run_dir = str(tmp_path / "run")
    asyncio.run(main.run_live_sync_job(job, run_dir, _fake_progress_cb))

    final = _live_sync_module.load_manifest(str(output_dir), key.sync_id)
    assert final["segments_total"] == 2, "realign should have split the one packed cue back into two"

    seg0, seg1 = final["segments"][0], final["segments"][1]
    # Recomputed via time overlap against segments_prepack — line 1 (2.0-4.0s)
    # overlaps BOTH realigned cues since the split lands inside its window.
    assert seg0["packed_from"] == [0, 1]
    assert seg1["packed_from"] == [1, 2, 3]

    assert [s["text"] for s in seg0["sub_segments"]] == [
        segments_prepack[0]["text"], segments_prepack[1]["text"],
    ]
    assert [s["text"] for s in seg1["sub_segments"]] == [
        segments_prepack[1]["text"], segments_prepack[2]["text"], segments_prepack[3]["text"],
    ]


def test_run_live_sync_job_manifest_stores_packed_stage_translation_for_resume(monkeypatch, tmp_path):
    """Regression for the root-cause bug found 2026-08-21 (see
    scratch/reports/live_sync_resume_root_cause_2026-08-21.md): the
    resume-hook in `run_live_sync_job` compares an OLD manifest's cue count
    against the NEW run's cue count at the moment translation is awaited —
    which is the PACKED stage (before realign), not the manifest's final
    REALIGNED stage. Those two stages have structurally different counts by
    design (realign intentionally re-cuts cue boundaries), so a manifest
    that only stores the realigned segments can never support a correct
    resume comparison. This test reuses the exact fixture from
    test_run_live_sync_job_realign_preserves_packed_from_for_manifest_sub_segments
    (4 lines packed into ONE cue, realign splits it back into TWO) and
    asserts the manifest ALSO persists the packed-stage snapshot — 1 cue,
    not 2 — so `stored_translation_text` has something apples-to-apples to
    hand back on a later resume."""
    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(main, "FFMPEG_EXE", "ffmpeg")

    sub_file = tmp_path / "sub.vtt"
    sub_file.write_text("WEBVTT\n", encoding="utf-8")

    segments_prepack, translation = _live_sync_packed_from_fixture()

    async def fake_download_subtitles_only(**kwargs):
        return str(sub_file)

    def fake_parse_subtitle_file(_path):
        return [dict(s) for s in segments_prepack]

    async def fake_acquire_guarded_translations(job, segs, content_mode, ai_mode=False, run_dir=None):
        assert len(segs) == 1, "expected pack_segments to have merged all 4 lines into one cue"
        return [translation]

    async def fake_synthesize_tts_parallel(**kwargs):
        n = len(kwargs["segments"])
        results = []
        for i in range(n):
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
        "job-packed-stage-1",
        "https://www.youtube.com/watch?v=packedstagetest1",
        source="youtube",
        ai_auto=True,
        tts_engine="edge_tts",
    )

    settings = main._live_sync_settings(job)
    key = _live_sync_module.build_settings_key(job.download_url, settings, source=job.source)

    async def _fake_progress_cb(stage, pct, msg, meta=None):
        job.update(stage, pct, msg, meta)

    run_dir = str(tmp_path / "run")
    asyncio.run(main.run_live_sync_job(job, run_dir, _fake_progress_cb))

    final = _live_sync_module.load_manifest(str(output_dir), key.sync_id)
    # Final (realigned) stage really did change the count — otherwise this
    # test wouldn't be exercising the bug at all.
    assert final["segments_total"] == 2

    # But the PACKED-stage snapshot (pre-realign) must be preserved
    # separately, matching what the awaiting_translation checkpoint actually
    # showed the user (1 packed cue, per the assert inside
    # fake_acquire_guarded_translations above).
    assert final["packed_segment_count"] == 1
    assert final["packed_translations"] == [translation]

    from app.live_sync_resume import stored_translation_text

    text, count = stored_translation_text(str(output_dir), key.sync_id)
    # A resume-hook comparing against a FRESH packed run (also 1 cue, same
    # subtitle source) must see a MATCHING count here — not 2.
    assert count == 1
    assert text == f"[1] {translation}"


def test_run_live_sync_job_disables_punct_realign_via_own_flag(monkeypatch, tmp_path):
    """PUNCT_REALIGN_LIVE_SYNC must be toggle-able independently of
    LIVE_SYNC_PACKING — disabling only the realign flag should still let
    pack_segments merge cues, but the resulting manifest must reflect the
    pack-only boundaries (no further punctuation-driven split/shift)."""
    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(main, "FFMPEG_EXE", "ffmpeg")

    sub_file = tmp_path / "sub.vtt"
    sub_file.write_text("WEBVTT\n", encoding="utf-8")

    segments_prepack, translation = _live_sync_packed_from_fixture()

    async def fake_download_subtitles_only(**kwargs):
        return str(sub_file)

    def fake_parse_subtitle_file(_path):
        return [dict(s) for s in segments_prepack]

    async def fake_acquire_guarded_translations(job, segs, content_mode, ai_mode=False, run_dir=None):
        assert len(segs) == 1
        return [translation]

    async def fake_synthesize_tts_parallel(**kwargs):
        n = len(kwargs["segments"])
        results = []
        for i in range(n):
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
    # LIVE_SYNC_PACKING stays at its default (True) — only the realign flag
    # is disabled, proving the two mechanisms are independently toggleable.
    monkeypatch.setattr("app.dub_helpers.is_live_sync_punct_realign_enabled", lambda: False)

    from app import live_sync as _live_sync_module

    job = main.Job(
        "job-packed-from-2",
        "https://www.youtube.com/watch?v=packedfromtest2",
        source="youtube",
        ai_auto=True,
        tts_engine="edge_tts",
    )

    settings = main._live_sync_settings(job)
    key = _live_sync_module.build_settings_key(job.download_url, settings, source=job.source)

    async def _fake_progress_cb(stage, pct, msg, meta=None):
        job.update(stage, pct, msg, meta)

    run_dir = str(tmp_path / "run")
    asyncio.run(main.run_live_sync_job(job, run_dir, _fake_progress_cb))

    final = _live_sync_module.load_manifest(str(output_dir), key.sync_id)
    # pack_segments still ran (merged all 4 lines into one cue) — realign
    # being off just means no further split/shift on top of that.
    assert final["segments_total"] == 1
    assert final["segments"][0]["packed_from"] == [0, 1, 2, 3]
    assert final["segments"][0]["translation"] == translation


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


def test_run_live_sync_job_whisper_fallback(monkeypatch, tmp_path):
    import os
    output_dir = tmp_path / "output"
    downloads_dir = tmp_path / "downloads"
    run_dir = tmp_path / "run"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(main, "DOWNLOADS_DIR", str(downloads_dir))
    monkeypatch.setattr(main, "FFMPEG_EXE", "ffmpeg")

    # Mocks
    async def fake_download_subtitles_only(**kwargs):
        # Return None to trigger fallback
        return None

    async def fake_resolve_subtitle_gap(_job, _progress_cb, _job_download_dir):
        # Simulate the user immediately picking "download video" so this
        # test can keep exercising the Whisper fallback path end-to-end
        # without an external call to resume the awaiting_subtitle_choice pause.
        return None

    # We mock download_audio_only to write a dummy WAV file
    download_audio_called = []
    async def fake_download_audio_only(**kwargs):
        download_audio_called.append(kwargs)
        wav_path = os.path.join(kwargs["output_dir"], "temp.wav")
        import wave
        with wave.open(wav_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(b"\x00" * 32000) # 1 second of silence
        return wav_path

    transcribe_called = []
    def fake_transcribe_audio(audio_path, **kwargs):
        transcribe_called.append(kwargs)
        return {
            "segments": [
                {"start": 0.0, "end": 1.0, "text": "Hello world from Whisper"}
            ],
            "language": "ja"
        }

    async def fake_acquire_guarded_translations(job, segs, content_mode, ai_mode=False, run_dir=None):
        return ["こんにちは世界"]

    async def fake_synthesize_tts_parallel(**kwargs):
        n = len(kwargs["segments"])
        results = []
        for i in range(n):
            path = tmp_path / f"seg_{i}.wav"
            from pydub import AudioSegment
            AudioSegment.silent(duration=200, frame_rate=24000).export(path, format="wav")
            results.append((i * 2000, 200, str(path), 0, {}))
        return results

    def fake_warm_vieneu_pool():
        return None

    monkeypatch.setattr("app.downloader.download_subtitles_only", fake_download_subtitles_only)
    monkeypatch.setattr(main, "_resolve_subtitle_gap", fake_resolve_subtitle_gap)
    monkeypatch.setattr("app.downloader.download_audio_only", fake_download_audio_only)
    monkeypatch.setattr("app.dub_helpers.transcribe_audio", fake_transcribe_audio)
    monkeypatch.setattr(main, "acquire_guarded_translations", fake_acquire_guarded_translations)
    monkeypatch.setattr("app.dubbing.synthesize_tts_parallel", fake_synthesize_tts_parallel)
    monkeypatch.setattr("app.dub_helpers.warm_vieneu_pool", fake_warm_vieneu_pool)

    job = main.Job(
        "job-fallback-1",
        "https://www.youtube.com/watch?v=fallbacktest1",
        source="youtube",
        ai_auto=True,
        use_cache=True,
    )

    def make_progress_cb(j):
        async def cb(stage, pct, msg, meta=None):
            j.update(stage, pct, msg, meta)
        return cb

    # 1. Run with fallback enabled (default)
    asyncio.run(main.run_live_sync_job(job, str(run_dir), make_progress_cb(job)))

    assert job.status == "done"
    assert len(download_audio_called) == 1
    assert len(transcribe_called) == 1
    # Check that transcribe_audio was called with vad=True, word_timestamps=True
    assert transcribe_called[0]["vad"] is True
    assert transcribe_called[0]["word_timestamps"] is True

    # Check generated subtitle file path
    from app import cache as _vcache
    cached_sub = _vcache.get_cached_subtitle(job.download_url, str(downloads_dir))
    assert cached_sub is not None
    assert os.path.exists(cached_sub)

    # Check segments cached
    cached_segs = _vcache.get_cached_segments(job.download_url, str(downloads_dir))
    assert cached_segs is not None
    assert cached_segs[0]["text"] == "Hello world from Whisper"

    # 2. Test flag=0 (fallback disabled)
    job2 = main.Job(
        "job-fallback-2",
        "https://www.youtube.com/watch?v=fallbacktest2",
        source="youtube",
        ai_auto=True,
    )
    monkeypatch.setenv("LIVE_SYNC_WHISPER_FALLBACK", "0")
    asyncio.run(main.run_live_sync_job(job2, str(run_dir), make_progress_cb(job2)))
    assert job2.status == "error"
    assert "Missing subtitles" in job2.error

    # 3. Test caching: run again with cache=True, should skip downloading and transcribing
    monkeypatch.delenv("LIVE_SYNC_WHISPER_FALLBACK", raising=False)
    download_audio_called.clear()
    transcribe_called.clear()
    
    job3 = main.Job(
        "job-fallback-3",
        "https://www.youtube.com/watch?v=fallbacktest1",  # Reuse URL from job 1
        source="youtube",
        ai_auto=True,
        use_cache=True,
    )
    asyncio.run(main.run_live_sync_job(job3, str(run_dir), make_progress_cb(job3)))
    assert job3.status == "done"
    assert len(download_audio_called) == 0
    assert len(transcribe_called) == 0


def _make_translation_job(job_id, segments_en, segments_prepack=None):
    job = main.Job(job_id, "https://www.youtube.com/watch?v=abc123XYZ", source="youtube", output_mode="live_sync")
    job.status = "awaiting_translation"
    job.transcript_en = segments_en
    job.segments_prepack = segments_prepack or segments_en
    job._resume_event = asyncio.Event()
    return job


def test_submit_translation_accepts_packed_numbering(monkeypatch):
    """Straightforward case: user's translation is numbered against the
    PACKED transcript (matches segment_count exactly)."""
    segments_en = [{"idx": 1, "text": "Hello there, welcome."}]
    job = _make_translation_job("job-pack-1", segments_en)
    main.jobs[job.id] = job
    try:
        resp = client.post(f"/api/jobs/{job.id}/translation", json={"translation": "[1] Xin chao, chao mung."})
        assert resp.status_code == 200
        body = resp.json()
        assert body["used_prepack_numbering"] is False
        assert body["total"] == 1
        assert job.transcript_vi == ["Xin chao, chao mung."]
    finally:
        main.jobs.pop(job.id, None)


def test_submit_translation_accepts_prepack_numbering_and_joins_via_packed_from(monkeypatch):
    """User pastes a translation numbered against the ORIGINAL (pre-pack)
    per-caption transcript — packed cue 1 (packed_from=[0,1]) must be built
    by joining prepack lines 1 and 2."""
    segments_prepack = [
        {"text": "Hello there,"},
        {"text": "welcome to the show."},
        {"text": "Let's get started."},
    ]
    # Packed: cue 1 merges prepack lines 1+2 (idx 0,1); cue 2 is prepack line 3
    # (idx 2), unpacked but STILL carries packed_from=[2] because
    # run_live_sync_job calls pack_segments(always_attach_packed_from=True)
    # for every segment, not just merged ones.
    segments_en = [
        {"idx": 1, "text": "Hello there, welcome to the show.", "packed_from": [0, 1]},
        {"idx": 2, "text": "Let's get started.", "packed_from": [2]},
    ]
    job = _make_translation_job("job-pack-2", segments_en, segments_prepack)
    main.jobs[job.id] = job
    try:
        # Translation numbered 1..3 against segments_prepack, NOT 1..2 against segments_en.
        translation_text = "[1] Xin chao,\n[2] chao mung den voi chuong trinh.\n[3] Bat dau nao."
        resp = client.post(f"/api/jobs/{job.id}/translation", json={"translation": translation_text})
        assert resp.status_code == 200
        body = resp.json()
        assert body["used_prepack_numbering"] is True
        assert body["total"] == 2  # packed count, not prepack count
        assert job.transcript_vi == [
            "Xin chao, chao mung den voi chuong trinh.",
            "Bat dau nao.",
        ]
    finally:
        main.jobs.pop(job.id, None)


def test_submit_translation_prepack_numbering_fills_missing_lines_via_google(monkeypatch):
    segments_prepack = [{"text": "One."}, {"text": "Two."}]
    segments_en = [{"idx": 1, "text": "One. Two.", "packed_from": [0, 1]}]
    job = _make_translation_job("job-pack-3", segments_en, segments_prepack)
    main.jobs[job.id] = job

    calls = []

    def fake_translate(translator, text, **kwargs):
        calls.append(text)
        return f"[MT] {text}"

    monkeypatch.setattr(main, "translate_text_google", fake_translate)
    try:
        # Only line 1 supplied; line 2 must fall back to Google translation
        # of segments_prepack[1]["text"], and line "3" (beyond prepack_count)
        # still triggers prepack-numbering detection since it's > segment_count(1).
        translation_text = "[1] Mot.\n[3] khong ton tai."
        resp = client.post(f"/api/jobs/{job.id}/translation", json={"translation": translation_text})
        assert resp.status_code == 200
        assert resp.json()["fallback_pending"] == 1
        # The Google fill no longer runs inside the endpoint (it used to
        # block the whole event loop) — it's handed to the resumed job
        # coroutine. Run that step explicitly, like run_live_sync_job does
        # right after _resume_event.wait().
        assert job._resume_event.is_set()
        asyncio.run(main._complete_pending_translation(job))
        assert job.transcript_vi == ["Mot. [MT] Two."]
        assert calls == ["Two."]
    finally:
        main.jobs.pop(job.id, None)


def test_submit_translation_with_missing_lines_returns_fast_and_never_blocks_the_loop(monkeypatch):
    """Regression for the frozen-server incident (2026-07-08): a paste whose
    numbering doesn't match this job's segmentation used to trigger one
    SYNCHRONOUS Google-Translate HTTP call per missing line, on the event
    loop, inside the endpoint — py-spy caught MainThread mid-SSL-handshake
    and the entire server was unresponsive for minutes while the job never
    reached TTS. The endpoint must now return immediately and leave the
    fill to _complete_pending_translation on the job's own loop."""
    import time as _time

    segments_en = [{"idx": i + 1, "text": f"Sentence number {i}."} for i in range(20)]
    job = _make_translation_job("job-slow-fill", segments_en)
    main.jobs[job.id] = job

    def slow_translate(translator, text, **kwargs):
        _time.sleep(0.2)  # 19 missing lines x 0.2s = ~4s if run serially inline
        return f"[MT] {text}"

    monkeypatch.setattr(main, "translate_text_google", slow_translate)
    try:
        t0 = _time.perf_counter()
        resp = client.post(f"/api/jobs/{job.id}/translation", json={"translation": "[1] Chao."})
        elapsed = _time.perf_counter() - t0
        assert resp.status_code == 200
        body = resp.json()
        assert body["fallback_pending"] == 19
        assert body["missing"] == 19
        assert elapsed < 1.0, f"endpoint blocked for {elapsed:.2f}s — sync translate leaked back in"
        # The job was resumed immediately; the fill completes on the job loop.
        assert job._resume_event.is_set()
        asyncio.run(main._complete_pending_translation(job))
        assert len(job.transcript_vi) == 20
        assert job.transcript_vi[0] == "Chao."
        assert all(t.startswith("[MT] ") for t in job.transcript_vi[1:])
        # Pending state consumed — a second call must be a no-op.
        assert job._pending_translation_fill is None
    finally:
        main.jobs.pop(job.id, None)


def test_watchdog_marks_job_error_when_task_dies_without_terminal_status(monkeypatch, tmp_path):
    """Regression for the invisible-death incident (2026-07-08): two jobs'
    runner tasks ended while their jobs still said 'translating 56' — no
    error, no traceback, dashboard frozen forever. The done-callback must
    convert any such silent death into a visible error status."""
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))

    async def scenario():
        job = main.Job("job-dead-1", "https://www.youtube.com/watch?v=abc123XYZ", source="youtube")
        job.update("translating", 56, "Đã nhận 220/220 câu dịch. Tiếp tục lồng tiếng...")

        async def dies_silently():
            return None  # ends without ever setting done/error

        task = asyncio.create_task(dies_silently())
        task.add_done_callback(lambda t: main._report_dead_job_task(t, job))
        await task
        await asyncio.sleep(0)  # let the done-callback run
        return job

    job = asyncio.run(scenario())
    assert job.status == "error"
    assert "bất thường" in (job.message or "")


def test_watchdog_surfaces_unhandled_task_exception(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))

    async def scenario():
        job = main.Job("job-dead-2", "https://www.youtube.com/watch?v=abc123XYZ", source="youtube")
        job.update("translating", 56, "processing...")

        async def explodes():
            raise RuntimeError("boom-in-runner")

        task = asyncio.create_task(explodes())
        task.add_done_callback(lambda t: main._report_dead_job_task(t, job))
        try:
            await task
        except RuntimeError:
            pass
        await asyncio.sleep(0)
        return job

    job = asyncio.run(scenario())
    assert job.status == "error"
    assert "boom-in-runner" in (job.error or "")
    assert "WATCHDOG" in capsys.readouterr().out


def test_watchdog_leaves_cleanly_finished_and_user_cancelled_jobs_alone(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))

    async def scenario():
        done_job = main.Job("job-ok-1", "https://www.youtube.com/watch?v=abc123XYZ", source="youtube")
        done_job.update("done", 100, "Live sync da san sang")

        async def finishes():
            return None

        t1 = asyncio.create_task(finishes())
        t1.add_done_callback(lambda t: main._report_dead_job_task(t, done_job))
        await t1

        # User cancel: cancel_job sets error BEFORE cancelling the task.
        cancelled_job = main.Job("job-ok-2", "https://www.youtube.com/watch?v=abc123XYZ", source="youtube")
        cancelled_job.update("error", 0, "Tiến trình bị hủy bởi người dùng")
        cancelled_job.error = "Cancelled by user"

        async def runs_forever():
            await asyncio.sleep(3600)

        t2 = asyncio.create_task(runs_forever())
        t2.add_done_callback(lambda t: main._report_dead_job_task(t, cancelled_job))
        t2.cancel()
        try:
            await t2
        except asyncio.CancelledError:
            pass
        await asyncio.sleep(0)
        return done_job, cancelled_job

    done_job, cancelled_job = asyncio.run(scenario())
    assert done_job.status == "done"
    assert cancelled_job.message == "Tiến trình bị hủy bởi người dùng"


def test_cancel_closes_job_known_only_from_disk_snapshot(monkeypatch, tmp_path):
    """Regression: after a server restart, a job exists only as an on-disk
    snapshot — the cancel button used to get a 404 and the dashboard stayed
    frozen on 'Đang xử lý' forever. Cancel must close the snapshot instead."""
    from app import jobs_store

    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))

    ghost = main.Job("ghost123", "https://www.youtube.com/watch?v=abc123XYZ", source="youtube")
    ghost.update("translating", 56, "Đã nhận 220/220 câu dịch. Tiếp tục lồng tiếng...")
    jobs_store.save_job_snapshot(str(output_dir), ghost)
    # Simulate the restart: snapshot on disk, nothing in memory.
    assert "ghost123" not in main.jobs

    resp = client.post("/api/jobs/ghost123/cancel")
    assert resp.status_code == 200
    assert resp.json()["status"] == "closed"

    snapshot = jobs_store.load_job_snapshot(str(output_dir), "ghost123")
    assert snapshot["status"] == "error"
    assert "đã đóng" in snapshot["message"]


def test_cancel_closes_in_memory_job_whose_task_already_died(monkeypatch, tmp_path):
    """Regression: cancel on a job whose runner task silently died returned
    'inactive' WITHOUT touching the status — dashboard frozen. It must force
    a terminal state."""
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    job = main.Job("dead-task-1", "https://www.youtube.com/watch?v=abc123XYZ", source="youtube")
    job.update("translating", 56, "Đã nhận 220/220 câu dịch. Tiếp tục lồng tiếng...")
    main.jobs[job.id] = job
    main.active_tasks.pop(job.id, None)  # task gone — the silent-death shape
    try:
        resp = client.post(f"/api/jobs/{job.id}/cancel")
        assert resp.status_code == 200
        assert resp.json()["status"] == "closed"
        assert job.status == "error"
    finally:
        main.jobs.pop(job.id, None)


def test_complete_pending_translation_noop_without_pending_fill():
    segments_en = [{"idx": 1, "text": "Hello."}]
    job = _make_translation_job("job-noop-fill", segments_en)
    job.transcript_vi = ["Xin chao."]
    asyncio.run(main._complete_pending_translation(job))
    assert job.transcript_vi == ["Xin chao."]


# ─────────────────────────────────────────────────────────────────────────
# Presentation plan nhúng trong manifest live-sync (panel nổi qua extension)
# ─────────────────────────────────────────────────────────────────────────

def _presentation_harness(monkeypatch, tmp_path, *, create_presentation, fake_plan):
    """Harness chung: chạy run_live_sync_job với TTS/translate/download giả,
    trả về (job, sync_id, output_dir) sau khi job + task nền hoàn tất."""
    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(main, "FFMPEG_EXE", "ffmpeg")
    # Tắt packing/realign để số cue vào generate_slide_plan là deterministic.
    monkeypatch.setenv("LIVE_SYNC_PACKING", "0")
    monkeypatch.setenv("PUNCT_REALIGN_LIVE_SYNC", "0")

    sub_file = tmp_path / "sub.vtt"
    sub_file.write_text("WEBVTT\n", encoding="utf-8")
    segments = [
        {"start": 0.0, "end": 2.0, "text": "Sentence one for the plan."},
        {"start": 3.0, "end": 5.0, "text": "Sentence two for the plan."},
    ]

    async def fake_download_subtitles_only(**_kwargs):
        return str(sub_file)

    async def fake_acquire_guarded_translations(job, segs, content_mode, ai_mode=False, run_dir=None):
        return [f"vi {i}" for i in range(len(segs))]

    async def fake_synthesize_tts_parallel(**kwargs):
        n = len(kwargs["segments"])
        results = []
        for i in range(n):
            path = tmp_path / f"seg_plan_{i}.wav"
            from pydub import AudioSegment
            AudioSegment.silent(duration=200, frame_rate=24000).export(path, format="wav")
            results.append((i * 2000, 200, str(path), 0, {}))
            if kwargs.get("on_segment_done"):
                await kwargs["on_segment_done"](i, results[-1])
        return results

    async def fake_warm_vieneu_pool():
        return None

    monkeypatch.setattr("app.downloader.download_subtitles_only", fake_download_subtitles_only)
    monkeypatch.setattr("app.dub_helpers.parse_subtitle_file", lambda _p: list(segments))
    monkeypatch.setattr(main, "acquire_guarded_translations", fake_acquire_guarded_translations)
    monkeypatch.setattr("app.dubbing.synthesize_tts_parallel", fake_synthesize_tts_parallel)
    monkeypatch.setattr("app.dub_helpers.warm_vieneu_pool", fake_warm_vieneu_pool)
    monkeypatch.setattr("app.presentation.generate_slide_plan", fake_plan)

    from app import live_sync as _live_sync_module

    job = main.Job(
        "job-present-plan",
        "https://www.youtube.com/watch?v=planstream1",
        source="youtube",
        ai_auto=True,
        tts_engine="edge_tts",
        create_presentation=create_presentation,
    )
    settings = main._live_sync_settings(job)
    key = _live_sync_module.build_settings_key(job.download_url, settings, source=job.source)

    async def _fake_progress_cb(stage, pct, msg, meta=None):
        job.update(stage, pct, msg, meta)

    async def _run():
        await main.run_live_sync_job(job, str(tmp_path / "run"), _fake_progress_cb)
        # Chờ task nền (slide plan + tail-safety merge) chạy nốt.
        for _ in range(50):
            if not main._presentation_bg_tasks:
                break
            await asyncio.sleep(0.02)

    asyncio.run(_run())
    return job, key.sync_id, str(output_dir)


def test_run_live_sync_job_embeds_presentation_plan_when_enabled(monkeypatch, tmp_path):
    calls = {"n": 0}
    plan = {
        "version": 1,
        "video_duration_ms": 5000,
        "generated_by": "test",
        "slides": [{
            "title": "Slide test",
            "start_ms": 0, "end_ms": 5000,
            "bullets": [{"text": "y mot", "cue_from": 0, "cue_to": 1,
                         "cue_start_ms": 0, "cue_end_ms": 5000}],
        }],
    }

    async def fake_generate_slide_plan(segments, translations, video_duration_ms):
        calls["n"] += 1
        # Pipeline có thể pack/merge cue trước khi sinh plan — chỉ cần bảo
        # đảm segments/translations đồng bộ và không rỗng.
        assert len(segments) == len(translations) >= 1
        assert video_duration_ms > 0
        return plan

    job, sync_id, output_dir = _presentation_harness(
        monkeypatch, tmp_path, create_presentation=True, fake_plan=fake_generate_slide_plan,
    )

    from app import live_sync as _live_sync_module
    assert job.status == "done"
    assert calls["n"] == 1
    final = _live_sync_module.load_manifest(output_dir, sync_id)
    assert final is not None
    assert final["presentation_plan"] is not None
    assert final["presentation_plan"]["slides"][0]["title"] == "Slide test"


def test_run_live_sync_job_skips_presentation_plan_when_disabled(monkeypatch, tmp_path):
    async def fake_generate_slide_plan(*_a, **_k):
        raise AssertionError("generate_slide_plan không được gọi khi create_presentation=False")

    job, sync_id, output_dir = _presentation_harness(
        monkeypatch, tmp_path, create_presentation=False, fake_plan=fake_generate_slide_plan,
    )

    from app import live_sync as _live_sync_module
    assert job.status == "done"
    final = _live_sync_module.load_manifest(output_dir, sync_id)
    assert final is not None
    assert final.get("presentation_plan") is None


def test_run_live_sync_job_survives_presentation_plan_failure(monkeypatch, tmp_path):
    async def fake_generate_slide_plan(*_a, **_k):
        raise RuntimeError("AI het quota")

    job, sync_id, output_dir = _presentation_harness(
        monkeypatch, tmp_path, create_presentation=True, fake_plan=fake_generate_slide_plan,
    )

    from app import live_sync as _live_sync_module
    # Plan lỗi KHÔNG được làm hỏng job — chỉ thiếu field trong manifest.
    assert job.status == "done"
    final = _live_sync_module.load_manifest(output_dir, sync_id)
    assert final is not None
    assert final.get("presentation_plan") is None


def test_run_live_sync_job_publishes_prioritized_cue_without_throttle(monkeypatch, tmp_path):
    """Viewer started mid-video: /prioritize bumped cue 10, which finishes
    while the frontier from 0 is still at cue 2. The accumulator places it
    out of order, and on_segment_done must export right away (not after
    EXPORT_EVERY_N cues / 25s) so the served file — and in_audio — has it
    while the viewer is paused there."""
    from app.dubbing import TTSScheduler, register_scheduler, unregister_scheduler

    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(main, "FFMPEG_EXE", "ffmpeg")
    monkeypatch.setattr("app.dub_helpers.is_live_sync_packing_enabled", lambda: False)

    sub_file = tmp_path / "sub.vtt"
    sub_file.write_text("WEBVTT\n", encoding="utf-8")
    n_segments = 12
    segments = [
        {
            "start": float(i * 3),
            "end": float(i * 3 + 1.5),
            "text": f"Hello there this is test segment number {i} speaking now.",
        }
        for i in range(n_segments)
    ]

    async def fake_download_subtitles_only(**kwargs):
        return str(sub_file)

    async def fake_acquire_guarded_translations(job, segs, content_mode, ai_mode=False, run_dir=None):
        return [f"vi {i}" for i in range(len(segs))]

    seen_mid_run = {}

    async def fake_synthesize_tts_parallel(**kwargs):
        from pydub import AudioSegment

        on_done = kwargs["on_segment_done"]
        sync_id = kwargs["scheduler_key"]
        scheduler = TTSScheduler(list(range(n_segments)))
        register_scheduler(sync_id, scheduler)
        results = []
        for i in range(n_segments):
            path = tmp_path / f"seg_{i}.wav"
            AudioSegment.silent(duration=200, frame_rate=24000).export(path, format="wav")
            results.append((i * 3000, 1500, str(path), 0, {}))
        try:
            await on_done(0, results[0])  # first export (file held no cue yet)
            await on_done(1, results[1])  # throttled: 1 cue since last export
            scheduler.bump([10])
            await on_done(10, results[10])
            # Xuất chạy nền: câu ưu tiên phải vào file trong vài giây (kể cả
            # khi lúc nó xong đang có một lượt xuất khác dở dang).
            for _ in range(100):
                await asyncio.sleep(0.05)
                manifest = _live_sync_module_top.load_manifest(str(output_dir), sync_id)
                if manifest["segments"][10]["in_audio"]:
                    break
            seen_mid_run["in_audio"] = manifest["segments"][10]["in_audio"]
            for i in range(n_segments):
                if i not in (0, 1, 10):
                    await on_done(i, results[i])
        finally:
            unregister_scheduler(sync_id)
        return results

    async def fake_warm_vieneu_pool():
        return None

    monkeypatch.setattr("app.downloader.download_subtitles_only", fake_download_subtitles_only)
    monkeypatch.setattr("app.dub_helpers.parse_subtitle_file", lambda _p: list(segments))
    monkeypatch.setattr(main, "acquire_guarded_translations", fake_acquire_guarded_translations)
    monkeypatch.setattr("app.dubbing.synthesize_tts_parallel", fake_synthesize_tts_parallel)
    monkeypatch.setattr("app.dub_helpers.warm_vieneu_pool", fake_warm_vieneu_pool)

    job = main.Job(
        "job-prioritized-1",
        "https://www.youtube.com/watch?v=prioritized1",
        source="youtube",
        ai_auto=True,
        tts_engine="edge_tts",
    )

    async def _fake_progress_cb(stage, pct, msg, meta=None):
        job.update(stage, pct, msg, meta)

    asyncio.run(main.run_live_sync_job(job, str(tmp_path / "run"), _fake_progress_cb))

    assert seen_mid_run["in_audio"] is True


def test_run_live_sync_job_tts_worker_is_not_blocked_by_slow_manifest_io(monkeypatch, tmp_path):
    """Đo thật (job 35 phút, 2026-10-12): ghi manifest mỗi câu 3,3s + xuất mp3
    9,6s/lần nằm NGAY trong worker TTS. Nay các callback chỉ lên lịch ghi nền
    (gộp + thưa) và trả về ngay; manifest cuối vẫn đầy đủ."""
    import time as _time

    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(main, "FFMPEG_EXE", "ffmpeg")
    monkeypatch.setattr("app.dub_helpers.is_live_sync_packing_enabled", lambda: False)
    monkeypatch.setenv("PUNCT_REALIGN_LIVE_SYNC", "0")

    sub_file = tmp_path / "sub.vtt"
    sub_file.write_text("WEBVTT\n", encoding="utf-8")
    segments = [
        {"start": float(i * 3), "end": float(i * 3 + 1.5),
         "text": f"Hello there this is test segment number {i} speaking now."}
        for i in range(20)
    ]

    async def fake_download_subtitles_only(**_kwargs):
        return str(sub_file)

    async def fake_acquire_guarded_translations(_job, segs, _content_mode, ai_mode=False, run_dir=None):
        return [f"vi {i}" for i in range(len(segs))]

    real_save_manifest = _live_sync_module_top.save_manifest

    def slow_save_manifest(output_dir_arg, manifest):
        _time.sleep(0.2)  # mô phỏng ghi chậm khi CPU/GIL bị TTS chiếm
        return real_save_manifest(output_dir_arg, manifest)

    callback_seconds = []

    async def fake_synthesize_tts_parallel(**kwargs):
        from pydub import AudioSegment
        results = []
        for i in range(len(kwargs["segments"])):
            t0 = _time.monotonic()
            await kwargs["on_segment_start"](i)
            path = tmp_path / f"seg_{i}.wav"
            AudioSegment.silent(duration=200, frame_rate=24000).export(path, format="wav")
            res = (i * 3000, 1500, str(path), 0, {})
            results.append(res)
            await kwargs["on_segment_done"](i, res)
            callback_seconds.append(_time.monotonic() - t0)
        return results

    async def fake_warm_vieneu_pool():
        return None

    monkeypatch.setattr("app.downloader.download_subtitles_only", fake_download_subtitles_only)
    monkeypatch.setattr("app.dub_helpers.parse_subtitle_file", lambda _p: list(segments))
    monkeypatch.setattr(main, "acquire_guarded_translations", fake_acquire_guarded_translations)
    monkeypatch.setattr("app.live_sync.save_manifest", slow_save_manifest)
    monkeypatch.setattr("app.dubbing.synthesize_tts_parallel", fake_synthesize_tts_parallel)
    monkeypatch.setattr("app.dub_helpers.warm_vieneu_pool", fake_warm_vieneu_pool)

    job = main.Job(
        "job-nonblocking-io", "https://www.youtube.com/watch?v=nonblock1",
        source="youtube", ai_auto=True, tts_engine="edge_tts",
    )

    async def _fake_progress_cb(stage, pct, msg, meta=None):
        job.update(stage, pct, msg, meta)

    asyncio.run(main.run_live_sync_job(job, str(tmp_path / "run"), _fake_progress_cb))

    # Trước đây mỗi câu phải chờ >= 0,2s ghi manifest (+ xuất mp3) ngay trong worker.
    assert max(callback_seconds) < 0.2
    assert job.status == "done"
    settings = main._live_sync_settings(job)
    key = _live_sync_module_top.build_settings_key(job.download_url, settings, source=job.source)
    final = _live_sync_module_top.load_manifest(str(output_dir), key.sync_id)
    assert final["segments_ready"] == 20
    assert final["segments_processing"] == []
