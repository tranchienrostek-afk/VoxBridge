def test_quality_event_summary_is_empty_without_file(tmp_path):
    from app import dub_helpers

    assert dub_helpers.summarize_tts_quality_events(str(tmp_path)) == {
        "tts_quality_event_count": 0,
        "tts_fallback_count": 0,
        "tts_retake_count": 0,
        "tts_cue_failed_count": 0,
    }


def test_dubbing_builds_quality_event_meta(tmp_path):
    from app import dub_helpers
    from app import dubbing

    dub_helpers.record_tts_quality_event(
        str(tmp_path),
        {"idx": 0, "event": "fallback", "engine": "edge_tts"},
    )

    meta = dubbing._build_quality_event_meta(str(tmp_path))

    assert meta["tts_fallback_count"] == 1
    assert meta["tts_quality_event_count"] == 1


def test_quality_event_meta_for_emit_includes_zero_summary_when_cinematic(monkeypatch, tmp_path):
    from app import dubbing

    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")

    meta = dubbing._quality_event_meta_for_emit(str(tmp_path), content_mode="education")

    assert meta == {
        "tts_quality_event_count": 0,
        "tts_fallback_count": 0,
        "tts_retake_count": 0,
        "tts_cue_failed_count": 0,
    }


def test_should_run_quality_metrics_for_cinematic(monkeypatch):
    from app import dubbing

    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")

    assert dubbing._should_run_quality_metrics(content_mode="education")


def test_should_run_quality_metrics_for_drama_even_without_profile(monkeypatch):
    from app import dubbing

    monkeypatch.delenv("TTS_QUALITY_PROFILE", raising=False)

    assert dubbing._should_run_quality_metrics(content_mode="drama")
