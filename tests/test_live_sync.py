from pydub import AudioSegment

from app import live_sync


def test_build_settings_key_is_stable_for_same_lecture_and_settings():
    url = "https://fpt.udemy.com/course/x/learn/lecture/55907463?token=secret"
    settings = {
        "tts_engine": "vieneu",
        "voice": "Ngoc Linh",
        "content_mode": "education",
        "translation_mode": "auto",
    }

    key1 = live_sync.build_settings_key(url, settings)
    key2 = live_sync.build_settings_key(url, dict(reversed(settings.items())))

    assert key1.lecture_id == "55907463"
    assert key1.sync_id.startswith("ud_55907463_")
    assert key1.sync_id == key2.sync_id


def test_manifest_roundtrip_reuses_existing_audio(tmp_path):
    audio_path = tmp_path / "output" / "live_sync" / "ud_1_abc" / "audio.mp3"
    audio_path.parent.mkdir(parents=True)
    audio_path.write_bytes(b"audio-bytes")

    manifest = {
        "sync_id": "ud_1_abc",
        "lecture_id": "1",
        "audio_filename": "audio.mp3",
        "settings_hash": "abc",
        "segments": [],
    }
    live_sync.save_manifest(str(tmp_path / "output"), manifest)

    loaded = live_sync.load_manifest(str(tmp_path / "output"), "ud_1_abc")

    assert loaded["sync_id"] == "ud_1_abc"
    assert loaded["audio_path"] == str(audio_path.resolve())


def test_resolve_manifest_by_udemy_url_uses_saved_source_url(tmp_path):
    output_dir = tmp_path / "output"
    audio_path = output_dir / "live_sync" / "ud_55907505_abc" / "audio.mp3"
    audio_path.parent.mkdir(parents=True)
    audio_path.write_bytes(b"audio-bytes")

    manifest = {
        "sync_id": "ud_55907505_abc",
        "lecture_id": "55907505",
        "audio_filename": "audio.mp3",
        "settings_hash": "abc",
        "source_url": "https://fpt.udemy.com/course/claude-code-bootcamp/learn/lecture/55907505#overview",
        "segments": [],
    }
    live_sync.save_manifest(str(output_dir), manifest)

    resolved = live_sync.resolve_manifest_for_url(
        str(output_dir),
        "https://fpt.udemy.com/course/claude-code-bootcamp/learn/lecture/55907505?start=10",
    )

    assert resolved["sync_id"] == "ud_55907505_abc"


def test_resolve_manifest_by_udemy_url_scans_old_manifest_without_index(tmp_path):
    output_dir = tmp_path / "output"
    sync_dir = output_dir / "live_sync" / "ud_55907505_old"
    sync_dir.mkdir(parents=True)
    (sync_dir / "audio.mp3").write_bytes(b"audio-bytes")
    (sync_dir / "manifest.json").write_text(
        (
            '{"sync_id":"ud_55907505_old","lecture_id":"55907505",'
            '"audio_filename":"audio.mp3","source_url":'
            '"https://fpt.udemy.com/course/x/learn/lecture/55907505","segments":[]}'
        ),
        encoding="utf-8",
    )

    resolved = live_sync.resolve_manifest_for_url(
        str(output_dir),
        "https://fpt.udemy.com/course/y/learn/lecture/55907505#questions",
    )

    assert resolved["sync_id"] == "ud_55907505_old"


def test_resolve_manifest_by_udemy_url_returns_none_for_unknown_lecture(tmp_path):
    assert live_sync.resolve_manifest_for_url(
        str(tmp_path / "output"),
        "https://fpt.udemy.com/course/x/learn/lecture/111",
    ) is None


def test_extract_video_id_youtube_variants():
    assert live_sync.extract_video_id(
        "https://www.youtube.com/watch?v=abc123XYZ&list=PL1"
    ) == ("abc123XYZ", "yt")
    assert live_sync.extract_video_id("https://youtu.be/abc123XYZ") == ("abc123XYZ", "yt")
    assert live_sync.extract_video_id("https://www.youtube.com/watch?list=PL1") == (None, "yt")
    assert live_sync.extract_video_id(
        "https://fpt.udemy.com/course/x/learn/lecture/55907463"
    ) == ("55907463", "ud")


def test_build_settings_key_is_stable_for_youtube_url():
    url = "https://www.youtube.com/watch?v=abc123XYZ&t=42s"
    settings = {
        "tts_engine": "vieneu",
        "voice": "Ngoc Linh",
        "content_mode": "education",
        "translation_mode": "auto",
    }

    key1 = live_sync.build_settings_key(url, settings)
    key2 = live_sync.build_settings_key(url, dict(reversed(settings.items())))

    assert key1.lecture_id == "abc123XYZ"
    assert key1.source_prefix == "yt"
    assert key1.sync_id.startswith("yt_abc123XYZ_")
    assert key1.sync_id == key2.sync_id


def test_resolve_manifest_by_youtube_url_uses_saved_source_url(tmp_path):
    output_dir = tmp_path / "output"
    audio_path = output_dir / "live_sync" / "yt_abc123XYZ_abc" / "audio.mp3"
    audio_path.parent.mkdir(parents=True)
    audio_path.write_bytes(b"audio-bytes")

    manifest = {
        "sync_id": "yt_abc123XYZ_abc",
        "lecture_id": "abc123XYZ",
        "audio_filename": "audio.mp3",
        "settings_hash": "abc",
        "source_url": "https://www.youtube.com/watch?v=abc123XYZ",
        "segments": [],
    }
    live_sync.save_manifest(str(output_dir), manifest)

    resolved = live_sync.resolve_manifest_for_url(
        str(output_dir),
        "https://www.youtube.com/watch?v=abc123XYZ&list=PLxyz&t=30s",
    )

    assert resolved["sync_id"] == "yt_abc123XYZ_abc"


def test_resolve_manifest_by_youtube_url_returns_none_for_unknown_video(tmp_path):
    assert live_sync.resolve_manifest_for_url(
        str(tmp_path / "output"),
        "https://www.youtube.com/watch?v=doesNotExist1",
    ) is None


def test_resolve_artifact_rejects_path_traversal(tmp_path):
    assert live_sync.load_manifest(str(tmp_path), "../secret") is None


def test_export_timeline_audio_places_clips_at_segment_times(tmp_path):
    clip_a = tmp_path / "a.wav"
    clip_b = tmp_path / "b.wav"
    AudioSegment.silent(duration=250, frame_rate=24000).export(clip_a, format="wav")
    AudioSegment.silent(duration=300, frame_rate=24000).export(clip_b, format="wav")

    out = tmp_path / "timeline.wav"
    segments = [
        {"start": 0.5, "end": 0.75, "text": "A"},
        {"start": 1.2, "end": 1.5, "text": "B"},
    ]
    results = [
        (500, 250, str(clip_a), 0, True),
        (1200, 300, str(clip_b), 0, True),
    ]

    duration_ms = live_sync.export_timeline_audio(segments, results, str(out))

    assert out.exists()
    assert duration_ms >= 1500
    assert len(AudioSegment.from_file(out)) >= 1500


def test_export_timeline_audio_can_be_called_repeatedly_as_results_grow(tmp_path):
    """Progressive live-sync delivery re-exports the same file as more
    segments finish — later results being None (not yet done) must not
    erase content already placed by an earlier partial export."""
    clip_a = tmp_path / "a.wav"
    clip_b = tmp_path / "b.wav"
    AudioSegment.silent(duration=250, frame_rate=24000).export(clip_a, format="wav")
    AudioSegment.silent(duration=300, frame_rate=24000).export(clip_b, format="wav")

    out = tmp_path / "timeline.wav"
    segments = [
        {"start": 0.5, "end": 0.75, "text": "A"},
        {"start": 1.2, "end": 1.5, "text": "B"},
    ]

    # First export: only segment A is done.
    partial_results = [(500, 250, str(clip_a), 0, True), None]
    duration_ms_1 = live_sync.export_timeline_audio(segments, partial_results, str(out))
    assert out.exists()
    assert duration_ms_1 >= 750  # at least covers clip A's placement

    # Second export: segment B has now finished too.
    full_results = [(500, 250, str(clip_a), 0, True), (1200, 300, str(clip_b), 0, True)]
    duration_ms_2 = live_sync.export_timeline_audio(segments, full_results, str(out))
    assert duration_ms_2 >= 1500
    assert len(AudioSegment.from_file(out)) >= 1500
