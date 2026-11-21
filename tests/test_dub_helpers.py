import asyncio
import json
import os
from unittest.mock import MagicMock, AsyncMock

import pytest

from app.voice_models import VoiceDirective
from app import dub_helpers

def test_get_voice_slug():
    assert dub_helpers.get_voice_slug("Ngọc Lan") == "ngoc_lan"
    assert dub_helpers.get_voice_slug("Gia Bảo") == "gia_bao"
    assert dub_helpers.get_voice_slug("Đức Trí") == "duc_tri"
    assert dub_helpers.get_voice_slug(None) == "default"
    assert dub_helpers.get_voice_slug("") == "default"


# ── Acronym pronunciation glossary ─────────────────────────────────────────

def test_apply_acronym_glossary_replaces_whole_word_matches():
    from app.tts_text_repair import apply_acronym_glossary
    glossary = {"AI": "êi ai", "CLI": "xê lờ i"}
    result = apply_acronym_glossary("Chung ta dung AI va CLI de code.", glossary)
    assert result == "Chung ta dung êi ai va xê lờ i de code."


def test_apply_acronym_glossary_does_not_touch_unrelated_text():
    from app.tts_text_repair import apply_acronym_glossary
    glossary = {"AI": "êi ai"}
    # Lowercase "ai" (a common Vietnamese word) must not be touched — the
    # match is case-sensitive and word-boundary-anchored.
    assert apply_acronym_glossary("ai cung thich khoa hoc nay", glossary) == "ai cung thich khoa hoc nay"
    # A longer acronym that merely CONTAINS the glossary key is untouched.
    assert apply_acronym_glossary("AIX chua duoc ho tro", glossary) == "AIX chua duoc ho tro"


def test_apply_acronym_glossary_leaves_unknown_acronyms_for_naive_fallback():
    from app.tts_text_repair import apply_acronym_glossary, normalize_for_tts
    glossary = {"AI": "êi ai"}
    text = apply_acronym_glossary("Su dung AI va API cho du an", glossary)
    assert text == "Su dung êi ai va API cho du an"
    # API isn't in the glossary — it still falls through to the old
    # letter-by-letter hyphenation via normalize_for_tts, unchanged behavior.
    assert "A-P-I" in normalize_for_tts(text)


def test_apply_acronym_glossary_handles_empty_inputs():
    from app.tts_text_repair import apply_acronym_glossary
    assert apply_acronym_glossary("", {"AI": "êi ai"}) == ""
    assert apply_acronym_glossary("AI", {}) == "AI"


def test_load_acronym_glossary_merges_custom_over_defaults(tmp_path):
    custom_path = tmp_path / "custom_acronym_glossary.json"
    custom_path.write_text(
        json.dumps({"AI": "ây ai (tuy chinh)", "API": "ây pi ai"}, ensure_ascii=False),
        encoding="utf-8",
    )
    glossary = dub_helpers.load_acronym_glossary(base_dir=str(tmp_path))
    assert glossary["AI"] == "ây ai (tuy chinh)"  # custom overrides default
    assert glossary["API"] == "ây pi ai"  # custom-only addition
    assert glossary["CLI"] == "xê lờ i"  # untouched default survives the merge


def test_load_acronym_glossary_falls_back_to_defaults_when_no_custom_file(tmp_path):
    glossary = dub_helpers.load_acronym_glossary(base_dir=str(tmp_path))
    assert glossary == dub_helpers.DEFAULT_ACRONYM_GLOSSARY


@pytest.mark.asyncio
async def test_synthesize_and_fit_applies_acronym_glossary_on_first_attempt(monkeypatch, tmp_path):
    """Regression for the original bug: retry==0 used to send raw
    translated_text straight to the engine, unnormalized — so a
    user-customized acronym reading only ever applied starting on retry 1+.
    The very first TTS attempt must already carry the glossary substitution."""
    monkeypatch.setattr(dub_helpers, "load_acronym_glossary", lambda: {"AI": "êi ai"})

    captured_text = {}

    async def fake_synthesize_tts(text, out_path, **kwargs):
        captured_text["text"] = text
        with open(out_path, "wb") as f:
            f.write(b"\x00")  # just needs to exist for the post-loop os.path.exists check
        return True  # succeed on the very first (retry==0) attempt

    monkeypatch.setattr(dub_helpers, "synthesize_tts", fake_synthesize_tts)

    class _StopAfterTTS(Exception):
        pass

    def fake_stretch_then_prosody(*a, **kw):
        raise _StopAfterTTS()

    # Nothing downstream of a successful TTS call matters for this test —
    # short-circuit right after the retry loop by making the next real
    # processing step raise, so we don't need to fake ffmpeg/soundfile for
    # the rest of synthesize_and_fit.
    monkeypatch.setattr(dub_helpers.prosody, "_stretch_then_prosody", fake_stretch_then_prosody)

    segment = {"start": 0.0, "end": 2.0, "text": "Hello there"}
    stretch_sem = asyncio.Semaphore(1)

    with pytest.raises(_StopAfterTTS):
        await dub_helpers.synthesize_and_fit(
            0, segment, "Chung ta dung AI de code.",
            "ffmpeg", str(tmp_path), stretch_sem,
        )

    assert captured_text["text"] == "Chung ta dung êi ai de code."


def test_resolve_voice_codes(monkeypatch):
    called = []
    def mock_load_preset(name):
        called.append(name)
        return (name or "Ngọc Linh", b"dummy_codes", b"dummy_token")

    monkeypatch.setattr(dub_helpers, "_load_preset_voice", mock_load_preset)
    
    # Reset cache to be clean
    dub_helpers._VOICE_CODES_CACHE.clear()
    
    codes, token = dub_helpers.resolve_voice_codes("Gia Bảo")
    assert codes == b"dummy_codes"
    assert token == b"dummy_token"
    assert called == ["Gia Bảo"]

    # Call again, should load from cache (called should not grow)
    codes2, token2 = dub_helpers.resolve_voice_codes("Gia Bảo")
    assert codes2 == b"dummy_codes"
    assert called == ["Gia Bảo"]


@pytest.mark.asyncio
async def test_synthesize_tts_with_directive(monkeypatch):
    # Mock pool and submit
    mock_pool = MagicMock()
    mock_pool.submit = MagicMock()
    
    # Mock pool's future response
    mock_future = asyncio.Future()
    mock_future.set_result(("out.wav", True))
    mock_pool.submit.return_value = mock_future
    
    monkeypatch.setattr(dub_helpers, "_get_vieneu_pool", lambda: mock_pool)
    
    # Mock resolve_voice_codes
    monkeypatch.setattr(dub_helpers, "resolve_voice_codes", lambda name: (b"custom_codes", b"custom_token"))
    
    # Mock set_preset_voice to verify it's NOT called
    mock_set_preset = MagicMock()
    monkeypatch.setattr(dub_helpers, "set_preset_voice", mock_set_preset)
    
    directive = VoiceDirective(turn_idx=0, voice_name="Gia Bảo")
    ok = await dub_helpers.synthesize_tts(
        text="Xin chào",
        outfile="out.wav",
        engine="vieneu",
        voice_directive=directive
    )
    
    assert ok is True
    # Verify pool.submit was called with custom codes and token
    mock_pool.submit.assert_called_once_with("out.wav", "Xin chào", b"custom_codes", b"custom_token", directive)
    # Verify global voice preset was NOT changed (no race condition)
    mock_set_preset.assert_not_called()


@pytest.mark.asyncio
async def test_synthesize_tts_uses_job_voice_name_without_directive(monkeypatch):
    mock_pool = MagicMock()
    mock_pool.submit = MagicMock()

    mock_future = asyncio.Future()
    mock_future.set_result(("out.wav", True))
    mock_pool.submit.return_value = mock_future

    monkeypatch.setattr(dub_helpers, "_get_vieneu_pool", lambda: mock_pool)

    resolved = []

    def mock_resolve_voice_codes(name):
        resolved.append(name)
        return b"job_codes", b"job_token"

    monkeypatch.setattr(dub_helpers, "resolve_voice_codes", mock_resolve_voice_codes)

    ok = await dub_helpers.synthesize_tts(
        text="Xin chao",
        outfile="out.wav",
        engine="vieneu",
        voice_name="Gia Bao",
    )

    assert ok is True
    assert resolved == ["Gia Bao"]
    mock_pool.submit.assert_called_once_with(
        "out.wav", "Xin chao", b"job_codes", b"job_token", None
    )


def test_stretch_concurrency_defaults_to_low_memory_safe_value(monkeypatch):
    monkeypatch.delenv("VIENEU_STRETCH_WORKERS", raising=False)

    assert dub_helpers._vieneu_stretch_worker_count(1) == 1
    assert dub_helpers._vieneu_stretch_worker_count(2) == 2
    assert dub_helpers._vieneu_stretch_worker_count(4) == 2


def test_quality_profile_detects_cinematic(monkeypatch):
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")

    assert dub_helpers.tts_quality_profile() == "cinematic"
    assert dub_helpers.is_cinematic_quality_enabled()


def test_worker_count_quality_profile_can_use_more_than_one_worker(monkeypatch):
    monkeypatch.delenv("VIENEU_WORKERS", raising=False)
    monkeypatch.setenv("VIENEU_AUTOSCALE", "1")
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    monkeypatch.setattr(dub_helpers.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(dub_helpers, "_total_memory_gb", lambda: 32.0)
    monkeypatch.setattr(dub_helpers, "_memory_headroom_gb", lambda: 12.0)
    # Isolate from a real validation/perf_profile.json or config/tts_settings.json
    # possibly present on disk (from an actual benchmark_tts.py run or a UI
    # setting saved via POST /api/tts-settings) — this test wants the pure
    # RAM-heuristic path, not whatever happens to be configured on this machine.
    monkeypatch.setattr(dub_helpers, "_load_perf_profile", lambda: None)
    monkeypatch.setattr(dub_helpers, "load_tts_worker_setting", lambda: None)

    assert dub_helpers._vieneu_worker_count() == 3


def test_worker_count_cinematic_requires_explicit_autoscale(monkeypatch):
    monkeypatch.delenv("VIENEU_WORKERS", raising=False)
    monkeypatch.delenv("VIENEU_AUTOSCALE", raising=False)
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    monkeypatch.setattr(dub_helpers.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(dub_helpers, "_total_memory_gb", lambda: 32.0)
    monkeypatch.setattr(dub_helpers, "_memory_headroom_gb", lambda: 12.0)
    monkeypatch.setattr(dub_helpers, "_load_perf_profile", lambda: None)
    monkeypatch.setattr(dub_helpers, "load_tts_worker_setting", lambda: None)

    assert dub_helpers._vieneu_worker_count() == 1


def test_worker_count_autoscale_requires_memory_headroom(monkeypatch):
    monkeypatch.delenv("VIENEU_WORKERS", raising=False)
    monkeypatch.setenv("VIENEU_AUTOSCALE", "1")
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    monkeypatch.setattr(dub_helpers.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(dub_helpers, "_total_memory_gb", lambda: 32.0)
    monkeypatch.setattr(dub_helpers, "_memory_headroom_gb", lambda: 3.0)
    monkeypatch.setattr(dub_helpers, "_load_perf_profile", lambda: None)
    monkeypatch.setattr(dub_helpers, "load_tts_worker_setting", lambda: None)

    assert dub_helpers._vieneu_worker_count() == 1


def test_worker_count_cinematic_stays_safe_on_low_memory(monkeypatch):
    monkeypatch.delenv("VIENEU_WORKERS", raising=False)
    monkeypatch.setenv("VIENEU_AUTOSCALE", "1")
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    monkeypatch.setattr(dub_helpers.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(dub_helpers, "_total_memory_gb", lambda: 8.0)
    monkeypatch.setattr(dub_helpers, "_memory_headroom_gb", lambda: 12.0)
    monkeypatch.setattr(dub_helpers, "_load_perf_profile", lambda: None)
    monkeypatch.setattr(dub_helpers, "load_tts_worker_setting", lambda: None)

    assert dub_helpers._vieneu_worker_count() == 1


def test_worker_count_autoscale_prefers_measured_profile_within_ram_ceiling(monkeypatch):
    monkeypatch.delenv("VIENEU_WORKERS", raising=False)
    monkeypatch.setenv("VIENEU_AUTOSCALE", "1")
    monkeypatch.setattr(dub_helpers.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(dub_helpers, "_total_memory_gb", lambda: 32.0)
    monkeypatch.setattr(dub_helpers, "_memory_headroom_gb", lambda: 12.0)
    monkeypatch.setattr(dub_helpers, "_load_perf_profile", lambda: {"workers": 2})
    monkeypatch.setattr(dub_helpers, "load_tts_worker_setting", lambda: None)

    # RAM heuristic alone would allow 3 here, but a measured profile saying
    # 2 is a stronger real-world signal than the generic cpu-based guess.
    assert dub_helpers._vieneu_worker_count() == 2


def test_worker_count_autoscale_profile_still_ram_capped(monkeypatch):
    monkeypatch.delenv("VIENEU_WORKERS", raising=False)
    monkeypatch.setenv("VIENEU_AUTOSCALE", "1")
    monkeypatch.setattr(dub_helpers.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(dub_helpers, "_total_memory_gb", lambda: 16.0)
    monkeypatch.setattr(dub_helpers, "_memory_headroom_gb", lambda: 12.0)
    # Profile claims 3 workers, but this machine is below the 24GB threshold
    # for 3 workers — the RAM ceiling must still win regardless of the profile.
    monkeypatch.setattr(dub_helpers, "_load_perf_profile", lambda: {"workers": 3})
    monkeypatch.setattr(dub_helpers, "load_tts_worker_setting", lambda: None)

    assert dub_helpers._vieneu_worker_count() == 2


def test_worker_count_env_override_still_wins(monkeypatch):
    monkeypatch.setenv("VIENEU_WORKERS", "2")
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")

    assert dub_helpers._vieneu_worker_count() == 2


# ── TTS worker-count UI setting (config/tts_settings.json) ───────────────


def test_load_tts_worker_setting_none_when_file_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(dub_helpers, "_tts_settings_path", lambda: str(tmp_path / "missing.json"))

    assert dub_helpers.load_tts_worker_setting() is None


def test_save_and_load_tts_worker_setting_round_trip(monkeypatch, tmp_path):
    path = str(tmp_path / "tts_settings.json")
    monkeypatch.setattr(dub_helpers, "_tts_settings_path", lambda: path)

    dub_helpers.save_tts_worker_setting(2)

    assert dub_helpers.load_tts_worker_setting() == 2


def test_load_tts_worker_setting_ignores_invalid_value(monkeypatch, tmp_path):
    path = tmp_path / "tts_settings.json"
    path.write_text('{"workers": "not_a_number"}', encoding="utf-8")
    monkeypatch.setattr(dub_helpers, "_tts_settings_path", lambda: str(path))

    assert dub_helpers.load_tts_worker_setting() is None


def test_save_and_load_tts_onnx_threads_setting_round_trip(monkeypatch, tmp_path):
    path = str(tmp_path / "tts_settings.json")
    monkeypatch.setattr(dub_helpers, "_tts_settings_path", lambda: path)

    dub_helpers.save_tts_onnx_threads_setting(3)
    assert dub_helpers.load_tts_onnx_threads_setting() == 3


def test_save_settings_preserves_other_settings(monkeypatch, tmp_path):
    path = str(tmp_path / "tts_settings.json")
    monkeypatch.setattr(dub_helpers, "_tts_settings_path", lambda: path)

    dub_helpers.save_tts_worker_setting(4)
    dub_helpers.save_tts_onnx_threads_setting(2)

    assert dub_helpers.load_tts_worker_setting() == 4
    assert dub_helpers.load_tts_onnx_threads_setting() == 2

    # Save worker again, should preserve threads
    dub_helpers.save_tts_worker_setting(5)
    assert dub_helpers.load_tts_worker_setting() == 5
    assert dub_helpers.load_tts_onnx_threads_setting() == 2


def test_vieneu_engine_threads_precedence(monkeypatch):
    monkeypatch.delenv("VIENEU_ONNX_THREADS", raising=False)
    
    # 1. UI setting active, no env var
    monkeypatch.setattr(dub_helpers, "load_tts_onnx_threads_setting", lambda: 3)
    monkeypatch.setattr(dub_helpers, "_load_perf_profile", lambda: {"onnx_threads": 2})
    assert dub_helpers._vieneu_engine_threads() == 3

    # 2. Env var active, overrides UI setting
    monkeypatch.setenv("VIENEU_ONNX_THREADS", "4")
    assert dub_helpers._vieneu_engine_threads() == 4

    # 3. No UI setting, fall back to profile
    monkeypatch.delenv("VIENEU_ONNX_THREADS", raising=False)
    monkeypatch.setattr(dub_helpers, "load_tts_onnx_threads_setting", lambda: None)
    assert dub_helpers._vieneu_engine_threads() == 2



def test_vieneu_worker_count_ui_setting_beats_default_but_not_env(monkeypatch):
    monkeypatch.delenv("VIENEU_WORKERS", raising=False)
    monkeypatch.delenv("VIENEU_AUTOSCALE", raising=False)
    monkeypatch.setattr(dub_helpers, "load_tts_worker_setting", lambda: 2)
    monkeypatch.setattr(dub_helpers.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(dub_helpers, "_total_memory_gb", lambda: 16.0)
    monkeypatch.setattr(dub_helpers, "_memory_headroom_gb", lambda: 10.0)

    assert dub_helpers._vieneu_worker_count() == 2


def test_vieneu_worker_count_env_override_beats_ui_setting(monkeypatch):
    monkeypatch.setenv("VIENEU_WORKERS", "1")
    monkeypatch.setattr(dub_helpers, "load_tts_worker_setting", lambda: 2)

    assert dub_helpers._vieneu_worker_count() == 1


def test_vieneu_worker_count_ui_setting_is_ram_capped(monkeypatch):
    monkeypatch.delenv("VIENEU_WORKERS", raising=False)
    monkeypatch.delenv("VIENEU_AUTOSCALE", raising=False)
    # UI says 2, but this machine's RAM guard only allows 1 right now.
    monkeypatch.setattr(dub_helpers, "load_tts_worker_setting", lambda: 2)
    monkeypatch.setattr(dub_helpers.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(dub_helpers, "_total_memory_gb", lambda: 8.0)
    monkeypatch.setattr(dub_helpers, "_memory_headroom_gb", lambda: 12.0)

    assert dub_helpers._vieneu_worker_count() == 1


def test_max_safe_vieneu_workers_reflects_ram_ceiling(monkeypatch):
    # Physical-engine ceiling only applies with shared-sessions off.
    monkeypatch.setenv("VIENEU_SHARED_SESSIONS", "0")
    monkeypatch.setattr(dub_helpers.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(dub_helpers, "_total_memory_gb", lambda: 32.0)
    monkeypatch.setattr(dub_helpers, "_memory_headroom_gb", lambda: 12.0)

    assert dub_helpers.max_safe_vieneu_workers() == 3


def test_max_safe_vieneu_workers_low_ram_machine(monkeypatch):
    monkeypatch.setenv("VIENEU_SHARED_SESSIONS", "0")
    monkeypatch.setattr(dub_helpers.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(dub_helpers, "_total_memory_gb", lambda: 8.0)
    monkeypatch.setattr(dub_helpers, "_memory_headroom_gb", lambda: 12.0)

    assert dub_helpers.max_safe_vieneu_workers() == 1


def test_max_safe_vieneu_workers_shared_sessions_uses_cpu_bound_ceiling(monkeypatch):
    # Default config (shared-sessions on): the ceiling must reflect the far
    # cheaper virtual-worker model (CPU-bound, cpu-2) instead of the old
    # ~1.1GB-per-engine RAM ceiling — otherwise the UI dropdown stays stuck
    # offering 1-2 workers while the system actually runs several times that
    # many (the bug this test guards: UI said max=2, real run used 6).
    monkeypatch.setenv("VIENEU_SHARED_SESSIONS", "1")
    monkeypatch.delenv("VIENEU_POOL", raising=False)
    monkeypatch.setattr(dub_helpers.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(dub_helpers, "_memory_headroom_gb", lambda: 12.0)

    assert dub_helpers.max_safe_vieneu_workers() == 6  # cpu - 2


def test_is_vieneu_pool_built_false_initially(monkeypatch):
    monkeypatch.setattr(dub_helpers, "_POOL", None)

    assert dub_helpers.is_vieneu_pool_built() is False


def test_is_vieneu_pool_built_true_when_pool_set(monkeypatch):
    monkeypatch.setattr(dub_helpers, "_POOL", object())

    assert dub_helpers.is_vieneu_pool_built() is True


# ── _vieneu_engine_threads (Latency Phase 4: ONNX thread calibration) ────


def test_engine_threads_defaults_to_one(monkeypatch):
    monkeypatch.delenv("VIENEU_ONNX_THREADS", raising=False)
    monkeypatch.setattr(dub_helpers, "_load_perf_profile", lambda: None)

    assert dub_helpers._vieneu_engine_threads() == 1


def test_engine_threads_env_override_wins(monkeypatch):
    monkeypatch.setenv("VIENEU_ONNX_THREADS", "3")
    monkeypatch.setattr(dub_helpers, "_load_perf_profile", lambda: {"onnx_threads": 2})

    assert dub_helpers._vieneu_engine_threads() == 3


def test_engine_threads_falls_back_to_perf_profile(monkeypatch):
    monkeypatch.delenv("VIENEU_ONNX_THREADS", raising=False)
    monkeypatch.setattr(dub_helpers, "_load_perf_profile", lambda: {"onnx_threads": 4})

    assert dub_helpers._vieneu_engine_threads() == 4


def test_engine_threads_ignores_invalid_env(monkeypatch):
    monkeypatch.setenv("VIENEU_ONNX_THREADS", "not_a_number")
    monkeypatch.setattr(dub_helpers, "_load_perf_profile", lambda: None)

    assert dub_helpers._vieneu_engine_threads() == 1


def test_load_perf_profile_returns_none_when_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(dub_helpers.os.path, "exists", lambda p: False)

    assert dub_helpers._load_perf_profile() is None


def test_fit_needs_quality_retake_when_lite_score_low():
    fit = {"required_tempo": 1.5, "applied_tempo": 1.5, "exceeded_cap": True}

    assert dub_helpers.fit_needs_quality_retake(fit, threshold=0.55)


def test_fit_does_not_retake_good_score():
    fit = {"required_tempo": 1.0, "applied_tempo": 1.0, "exceeded_cap": False}

    assert not dub_helpers.fit_needs_quality_retake(fit, threshold=0.55)


def test_record_tts_quality_event_writes_jsonl(tmp_path):
    event_path = dub_helpers.record_tts_quality_event(
        str(tmp_path),
        {"idx": 3, "event": "fallback", "engine": "edge_tts"},
    )

    assert event_path.endswith("tts_quality_events.jsonl")
    data = json.loads((tmp_path / "tts_quality_events.jsonl").read_text(encoding="utf-8").strip())
    assert data["idx"] == 3
    assert data["event"] == "fallback"


def test_summarize_tts_quality_events_counts_fallbacks(tmp_path):
    dub_helpers.record_tts_quality_event(
        str(tmp_path),
        {"idx": 1, "event": "fallback", "engine": "edge_tts"},
    )
    dub_helpers.record_tts_quality_event(
        str(tmp_path),
        {"idx": 2, "event": "retake", "engine": "vieneu"},
    )

    summary = dub_helpers.summarize_tts_quality_events(str(tmp_path))

    assert summary == {
        "tts_quality_event_count": 2,
        "tts_fallback_count": 1,
        "tts_retake_count": 1,
        "tts_cue_failed_count": 0,
    }


@pytest.mark.asyncio
async def test_synthesize_tts_records_fallback_event(monkeypatch, tmp_path):
    monkeypatch.setattr(dub_helpers, "_get_vieneu_pool", lambda: None)

    async def fake_edge_tts(text, outfile):
        return True

    monkeypatch.setattr(dub_helpers, "_synthesize_edge_tts", fake_edge_tts)

    ok = await dub_helpers.synthesize_tts(
        text="xin chao",
        outfile=str(tmp_path / "out.wav"),
        engine="vieneu",
        quality_context={"work_dir": str(tmp_path), "idx": 7},
    )

    assert ok is True
    summary = dub_helpers.summarize_tts_quality_events(str(tmp_path))
    assert summary["tts_fallback_count"] == 1


def test_job_scoped_voice_name_does_not_override_clone_voice():
    from app import dubbing

    assert dubbing._job_scoped_voice_name(
        voice="Gia Bao",
        tts_engine="vieneu",
        performance_plan=None,
        clone_voice=False,
    ) == "Gia Bao"
    assert dubbing._job_scoped_voice_name(
        voice="Gia Bao",
        tts_engine="vieneu",
        performance_plan=object(),
        clone_voice=False,
    ) == "Gia Bao"
    assert dubbing._job_scoped_voice_name(
        voice="Gia Bao",
        tts_engine="vieneu",
        performance_plan=None,
        clone_voice=True,
    ) is None


# ---- Tests: _maybe_build_single_voice_plan (Phase 2 wiring) ----

def test_maybe_build_single_voice_plan_skips_when_plan_already_exists():
    from app import dubbing

    existing = object()
    result = dubbing._maybe_build_single_voice_plan(
        performance_plan=existing, content_mode="default",
        prosody_ctx=object(), segments=[{"start": 0.0, "end": 1.0, "text": "hi"}],
        single_voice_name="Gia Bao",
    )
    assert result is existing


def test_maybe_build_single_voice_plan_skips_for_drama():
    from app import dubbing

    result = dubbing._maybe_build_single_voice_plan(
        performance_plan=None, content_mode="drama",
        prosody_ctx=object(), segments=[{"start": 0.0, "end": 1.0, "text": "hi"}],
        single_voice_name="Gia Bao",
    )
    assert result is None


def test_maybe_build_single_voice_plan_skips_without_prosody_ctx():
    from app import dubbing

    result = dubbing._maybe_build_single_voice_plan(
        performance_plan=None, content_mode="default",
        prosody_ctx=None, segments=[{"start": 0.0, "end": 1.0, "text": "hi"}],
        single_voice_name="Gia Bao",
    )
    assert result is None


def test_maybe_build_single_voice_plan_skips_when_dynamics_disabled(monkeypatch):
    from app import dubbing

    monkeypatch.setenv("TTS_DYNAMICS", "0")
    result = dubbing._maybe_build_single_voice_plan(
        performance_plan=None, content_mode="default",
        prosody_ctx=object(), segments=[{"start": 0.0, "end": 1.0, "text": "hi"}],
        single_voice_name="Gia Bao",
    )
    assert result is None


def test_maybe_build_single_voice_plan_builds_plan_when_enabled(monkeypatch):
    from app import dubbing
    from app import performance_lite
    from app.voice_models import TurnPerformancePlan

    monkeypatch.setenv("TTS_DYNAMICS", "1")

    fake_dynamics = [performance_lite.CueDynamics(
        idx=0, rms_dbfs=-20.0, loudness_pct=0.5, f0_median_hz=150.0,
        f0_slope=0.0, rate_cps=10.0, intensity=0.6, label="natural",
    )]
    monkeypatch.setattr(performance_lite, "analyze_cue_dynamics", lambda ctx, segs: fake_dynamics)

    result = dubbing._maybe_build_single_voice_plan(
        performance_plan=None, content_mode="default",
        prosody_ctx=object(), segments=[{"start": 0.0, "end": 1.0, "text": "hi"}],
        single_voice_name="Gia Bao",
    )

    assert isinstance(result, TurnPerformancePlan)
    assert result.directive_for(0).voice_name == "Gia Bao"
    assert result.directive_for(0).intensity == 0.6


def test_maybe_build_single_voice_plan_fails_open_on_analysis_error(monkeypatch):
    from app import dubbing
    from app import performance_lite

    monkeypatch.setenv("TTS_DYNAMICS", "1")

    def boom(ctx, segs):
        raise RuntimeError("synthetic DSP failure")

    monkeypatch.setattr(performance_lite, "analyze_cue_dynamics", boom)

    result = dubbing._maybe_build_single_voice_plan(
        performance_plan=None, content_mode="default",
        prosody_ctx=object(), segments=[{"start": 0.0, "end": 1.0, "text": "hi"}],
        single_voice_name="Gia Bao",
    )

    assert result is None  # fail-open: no plan, pipeline continues without dynamics


@pytest.mark.asyncio
async def test_synthesize_and_fit_filename(monkeypatch, tmp_path):
    work_dir = str(tmp_path)
    
    # Mock synthesize_tts to just return True (we don't want to run ONNX)
    async def mock_synth(text, outfile, engine, voice_directive, voice_name=None, quality_context=None, allow_edge_fallback=True):
        # Create empty file so it exists
        with open(outfile, "wb") as f:
            f.write(b"dummy wav data")
        return True
        
    monkeypatch.setattr(dub_helpers, "synthesize_tts", mock_synth)
    
    from app import prosody
    monkeypatch.setattr(
        prosody,
        "_stretch_then_prosody",
        lambda temp_path, orig_dur, ffmpeg_exe, max_tempo, rate, segment, ctx, voice_directive=None, active_subprocesses=None: (
            temp_path,
            orig_dur,
            0.0,
            1.0,
            1.0,
        ),
    )
    
    directive = VoiceDirective(turn_idx=5, voice_name="Gia Bảo")
    segment = {"start": 0.0, "end": 2.0, "text": "Hello world"}
    
    res = await dub_helpers.synthesize_and_fit(
        idx=5,
        segment=segment,
        translated_text="Xin chào thế giới",
        ffmpeg_exe="ffmpeg",
        work_dir=work_dir,
        stretch_sem=asyncio.Semaphore(1),
        engine="vieneu",
        prosody_ctx=None,
        voice_directive=directive
    )
    
    assert res is not None
    start_ms, orig_dur_ms, wav_path, en_onset, fit = res
    assert start_ms == 0
    assert orig_dur_ms == 2000
    
    # Filename should contain index and voice slug
    expected_slug = "gia_bao"
    assert f"temp_vi_5_{expected_slug}" in wav_path
    assert "synth_ms" in fit
    assert fit["synth_ms"] >= 0.0


@pytest.mark.asyncio
async def test_synthesize_and_fit_synth_ms_near_zero_on_cache_hit(monkeypatch, tmp_path):
    """Reusing an on-disk WAV (cache hit) should report ~0 synth_ms — no new
    TTS work was actually done this call."""
    work_dir = str(tmp_path)

    async def mock_synth(*args, **kwargs):
        raise AssertionError("synthesize_tts must not be called on a cache hit")

    monkeypatch.setattr(dub_helpers, "synthesize_tts", mock_synth)

    # Mock soundfile.info to bypass validation check
    import soundfile as sf
    class DummyInfo:
        duration = 1.0
    monkeypatch.setattr(sf, "info", lambda path: DummyInfo())

    from app import prosody
    monkeypatch.setattr(
        prosody,
        "_stretch_then_prosody",
        lambda temp_path, orig_dur, ffmpeg_exe, max_tempo, rate, segment, ctx, voice_directive=None, active_subprocesses=None: (
            temp_path, orig_dur, 0.0, 1.0, 1.0,
        ),
    )

    # Pre-create the cached WAV so synthesize_and_fit skips the synth ladder.
    cached_path = os.path.join(work_dir, "temp_vi_7.wav")
    with open(cached_path, "wb") as f:
        f.write(b"dummy wav data")

    segment = {"start": 0.0, "end": 1.0, "text": "Hello"}
    res = await dub_helpers.synthesize_and_fit(
        idx=7, segment=segment, translated_text="Xin chào",
        ffmpeg_exe="ffmpeg", work_dir=work_dir, stretch_sem=asyncio.Semaphore(1),
        engine="vieneu", prosody_ctx=None,
    )

    assert res is not None
    fit = res[4]
    assert "synth_ms" in fit
    assert fit["synth_ms"] < 50.0  # just an os.path.exists check, not real synth


@pytest.mark.asyncio
async def test_synthesize_and_fit_defines_clean_text_for_cache_lookup_and_save(monkeypatch, tmp_path):
    """Regression: a normal (non-skippable, cache-miss, non-reuse) cue must
    reach the persistent TTS cue cache lookup/save calls without a NameError
    on `clean_text` — a variable previously computed inline right before the
    bracket-tag check, then accidentally dropped when that check was
    refactored into is_permanently_skippable_cue(). Neither of the OTHER
    synthesize_and_fit tests exercises this: the cache-hit test takes the
    `reuse_ok` branch (skips the `if video_id:` block entirely), and none of
    them pass a real video_id, so get_cached_tts_cue/save_tts_cue_cache were
    never actually called with clean_text in the existing suite."""
    work_dir = str(tmp_path)

    captured = {"get_args": None, "save_args": None}

    def fake_get_cached_tts_cue(downloads_dir, video_id, text_vi, voice_slug, engine):
        captured["get_args"] = (video_id, text_vi, voice_slug, engine)
        return None  # cache miss -> falls through to the real synth ladder

    def fake_save_tts_cue_cache(downloads_dir, video_id, text_vi, voice_slug, engine, wav_path):
        captured["save_args"] = (video_id, text_vi, voice_slug, engine, wav_path)

    monkeypatch.setattr("app.cache.get_cached_tts_cue", fake_get_cached_tts_cue)
    monkeypatch.setattr("app.cache.save_tts_cue_cache", fake_save_tts_cue_cache)

    async def fake_synthesize_tts(text, outfile, engine="vieneu", voice_directive=None,
                                   voice_name=None, quality_context=None, allow_edge_fallback=True):
        from pydub import AudioSegment
        AudioSegment.silent(duration=500, frame_rate=48000).export(outfile, format="wav")
        if quality_context is not None:
            quality_context["engine_used"] = "vieneu"
        return True

    monkeypatch.setattr(dub_helpers, "synthesize_tts", fake_synthesize_tts)

    from app import prosody
    monkeypatch.setattr(
        prosody,
        "_stretch_then_prosody",
        lambda temp_path, orig_dur, ffmpeg_exe, max_tempo, rate, segment, ctx, voice_directive=None, active_subprocesses=None: (
            temp_path, orig_dur, 0.0, 1.0, 1.0,
        ),
    )

    segment = {"start": 0.0, "end": 1.0, "text": "Hello there, ordinary speech."}
    res = await dub_helpers.synthesize_and_fit(
        idx=99, segment=segment, translated_text="  Xin chào bạn  ",
        ffmpeg_exe="ffmpeg", work_dir=work_dir, stretch_sem=asyncio.Semaphore(1),
        engine="vieneu", prosody_ctx=None, video_id="video-abc",
    )

    assert res is not None
    assert captured["get_args"] == ("video-abc", "Xin chào bạn", None, "vieneu")
    assert captured["save_args"][0] == "video-abc"
    assert captured["save_args"][1] == "Xin chào bạn"


@pytest.mark.asyncio
async def test_synthesize_tts_parallel_auto_translate_populates_translations_out(monkeypatch):
    """translations_out list phải được điền VI text khi auto_translate=True."""
    from app import dubbing

    def mock_translate(translator, text):
        return f"VI:{text}"

    monkeypatch.setattr(dubbing, "translate_text_google", mock_translate)

    async def mock_synth_and_fit(idx, seg, vi_text, ffmpeg_exe, work_dir,
                                  stretch_sem, engine, prosody_ctx, max_tempo,
                                  voice_directive=None, voice_name=None, **kwargs):
        return (int(seg["start"] * 1000), 500, None, 0,
                {"required_tempo": 1.0, "applied_tempo": 1.0,
                 "exceeded_cap": False, "overflow_ms": 0})

    monkeypatch.setattr(dubbing, "synthesize_and_fit", mock_synth_and_fit)

    segments = [
        {"start": 0.0, "end": 1.0, "text": "Hello"},
        {"start": 1.0, "end": 2.0, "text": "World"},
    ]
    translations_out: list = []
    await dubbing.synthesize_tts_parallel(
        segments=segments,
        translations=[],
        ffmpeg_exe="ffmpeg",
        work_dir="/tmp",
        auto_translate=True,
        translations_out=translations_out,
    )

    assert translations_out == ["VI:Hello", "VI:World"]


@pytest.mark.asyncio
async def test_synthesize_tts_parallel_auto_translate_pipelines_tts_with_translation(monkeypatch):
    """Regression for the fake-streaming bug: TTS for an early segment must
    start before a LATER segment's translation finishes — proving genuine
    per-segment pipelining instead of translate-everything-then-synth-everything."""
    from app import dubbing
    import time

    call_order: list = []

    def mock_translate(translator, text):
        if text == "slow":
            time.sleep(0.3)
        call_order.append(("translate_done", text))
        # Trailing "." matters: the streaming lookahead-borrow feature makes
        # a segment whose OWN translation lacks sentence-ending punctuation
        # wait briefly on the next segment's translation before submitting
        # TTS. Both texts here already end a sentence, so borrowing never
        # triggers and the original "genuine pipelining" ordering this test
        # checks is preserved.
        return f"VI:{text}."

    monkeypatch.setattr(dubbing, "translate_text_google", mock_translate)

    async def mock_synth_and_fit(idx, seg, vi_text, ffmpeg_exe, work_dir,
                                  stretch_sem, engine, prosody_ctx, max_tempo,
                                  voice_directive=None, voice_name=None, **kwargs):
        call_order.append(("synth_start", idx))
        return (int(seg["start"] * 1000), 500, None, 0,
                {"required_tempo": 1.0, "applied_tempo": 1.0,
                 "exceeded_cap": False, "overflow_ms": 0})

    monkeypatch.setattr(dubbing, "synthesize_and_fit", mock_synth_and_fit)

    segments = [
        {"start": 0.0, "end": 1.0, "text": "fast"},
        {"start": 1.0, "end": 2.0, "text": "slow"},
    ]
    await dubbing.synthesize_tts_parallel(
        segments=segments,
        translations=[],
        ffmpeg_exe="ffmpeg",
        work_dir="/tmp",
        auto_translate=True,
    )

    synth0_pos = call_order.index(("synth_start", 0))
    translate_slow_pos = call_order.index(("translate_done", "slow"))
    assert synth0_pos < translate_slow_pos, (
        "segment 0's TTS must start before segment 1's translation finishes "
        f"(call order was: {call_order})"
    )


@pytest.mark.asyncio
async def test_synthesize_tts_parallel_auto_translate_borrows_punctuation_without_full_reserialization(monkeypatch):
    """Segment 0's own translation lacks a sentence-ending mark; it should
    borrow one from segment 1's translation before submitting TTS — but this
    must be a BOUNDED 1-lookahead, not a reversion to translate-everything-
    then-synth: segment 0's TTS must still start before segment 2's
    translation finishes."""
    from app import dubbing
    import time

    call_order: list = []

    # Text lengths matter here: borrow_punctuation_boundary_from_next's
    # default min_chars=80 means the punctuation search only starts looking
    # 80 characters into the combined text — these fixtures are deliberately
    # long enough (unlike a short "fast"/"slow" placeholder) to land the
    # mid-text period within that search window.
    seg0_text = "khong co dau cham nao ca va cau nay can phai du dai de vuot qua nguong toi thieu tam muoi ky tu"
    seg1_text = "vi du nay se ket thuc bang mot dau cham ro rang ngay o day. con lai la phan tiep theo cua doan tiep sau"
    seg2_text = "day la cau cuoi cung cua doan van ban nay va no cung ket thuc bang mot dau cham ro rang."

    def mock_translate(translator, text):
        if text == "seg1":
            time.sleep(0.1)
        elif text == "seg2":
            time.sleep(0.3)
        call_order.append(("translate_done", text))
        return {"seg0": seg0_text, "seg1": seg1_text, "seg2": seg2_text}[text]

    monkeypatch.setattr(dubbing, "translate_text_google", mock_translate)

    synth_texts: dict = {}

    async def mock_synth_and_fit(idx, seg, vi_text, ffmpeg_exe, work_dir,
                                  stretch_sem, engine, prosody_ctx, max_tempo,
                                  voice_directive=None, voice_name=None, **kwargs):
        call_order.append(("synth_start", idx))
        synth_texts[idx] = vi_text
        return (int(seg["start"] * 1000), 500, None, 0,
                {"required_tempo": 1.0, "applied_tempo": 1.0,
                 "exceeded_cap": False, "overflow_ms": 0})

    monkeypatch.setattr(dubbing, "synthesize_and_fit", mock_synth_and_fit)

    segments = [
        {"start": 0.0, "end": 1.0, "text": "seg0"},
        {"start": 1.0, "end": 2.0, "text": "seg1"},
        {"start": 2.0, "end": 3.0, "text": "seg2"},
    ]
    await dubbing.synthesize_tts_parallel(
        segments=segments,
        translations=[],
        ffmpeg_exe="ffmpeg",
        work_dir="/tmp",
        auto_translate=True,
    )

    # (a) segment 0's synthesized text ends in punctuation and includes
    # content borrowed from segment 1's original translation.
    assert synth_texts[0].endswith(".")
    assert synth_texts[0].startswith(seg0_text)
    assert "ro rang ngay o day." in synth_texts[0]
    assert synth_texts[1] == "con lai la phan tiep theo cua doan tiep sau"

    # (b) bounded 1-lookahead: segment 0's TTS starts after segment 1's
    # translation finishes, but before segment 2's — proving it did NOT wait
    # for the whole list (which would defeat the streaming design).
    synth0_pos = call_order.index(("synth_start", 0))
    translate_seg1_pos = call_order.index(("translate_done", "seg1"))
    translate_seg2_pos = call_order.index(("translate_done", "seg2"))
    assert translate_seg1_pos < synth0_pos < translate_seg2_pos, (
        f"expected segment 0's TTS between seg1 and seg2 translation (call order: {call_order})"
    )


@pytest.mark.asyncio
async def test_synthesize_tts_parallel_auto_translate_borrow_times_out_gracefully(monkeypatch):
    """If the next segment's translation is too slow, the current segment
    must still proceed (with its own unmodified text) rather than hang."""
    from app import dubbing

    monkeypatch.setattr(dubbing, "STREAM_BORROW_TIMEOUT_S", 0.05)

    def mock_translate(translator, text):
        if text == "seg1":
            import time
            time.sleep(0.5)  # much slower than the 0.05s borrow timeout
            return "cau tra loi cham."
        return "khong co dau cham nao ca"

    monkeypatch.setattr(dubbing, "translate_text_google", mock_translate)

    synth_texts: dict = {}

    async def mock_synth_and_fit(idx, seg, vi_text, ffmpeg_exe, work_dir,
                                  stretch_sem, engine, prosody_ctx, max_tempo,
                                  voice_directive=None, voice_name=None, **kwargs):
        synth_texts[idx] = vi_text
        return (int(seg["start"] * 1000), 500, None, 0,
                {"required_tempo": 1.0, "applied_tempo": 1.0,
                 "exceeded_cap": False, "overflow_ms": 0})

    monkeypatch.setattr(dubbing, "synthesize_and_fit", mock_synth_and_fit)

    segments = [
        {"start": 0.0, "end": 1.0, "text": "seg0"},
        {"start": 1.0, "end": 2.0, "text": "seg1"},
    ]
    results = await dubbing.synthesize_tts_parallel(
        segments=segments,
        translations=[],
        ffmpeg_exe="ffmpeg",
        work_dir="/tmp",
        auto_translate=True,
    )

    # Segment 0 proceeds with its own unmodified (unpunctuated) text after
    # timing out on the borrow attempt — not hung forever, not merged with
    # segment 1's (unrelated, much-delayed) text.
    assert synth_texts[0] == "khong co dau cham nao ca"
    assert len(results) == 2


# ── dub_video(): realign wiring for branches that build segments internally ─

class _StopAfterTTSSubmit(Exception):
    """Raised from a fake synthesize_tts_parallel to short-circuit dub_video
    right after the point we want to inspect — dub_video's outer try/except
    catches any exception and returns False, so this doesn't need special
    handling by the caller."""


def _fake_audio_segment_class(default_ms=6000):
    class _FakeAudioSegment:
        def __init__(self, ms):
            self._ms = ms

        def __len__(self):
            return self._ms

        @staticmethod
        def from_wav(path):
            return _FakeAudioSegment(default_ms)

        @staticmethod
        def silent(duration, frame_rate=None):
            return _FakeAudioSegment(duration)

    return _FakeAudioSegment


def _patch_dub_video_io(monkeypatch, work_dir):
    """Shared plumbing so dub_video() can run past audio-extraction/prosody
    without touching real ffmpeg/audio files — used by both branch-5/7
    regression tests below."""
    from app import dubbing

    temp_audio = os.path.join(work_dir, "temp_original_audio.wav")

    class _FakeCompletedProcess:
        returncode = 0

    def fake_run_subprocess_tracked(cmd, active_subprocesses=None, **kwargs):
        with open(temp_audio, "wb") as f:
            f.write(b"RIFF....WAVEfmt ")
        return _FakeCompletedProcess()

    monkeypatch.setattr(dubbing, "run_subprocess_tracked", fake_run_subprocess_tracked)
    monkeypatch.setattr(dubbing, "warm_vieneu_pool", lambda: None)
    monkeypatch.setattr(dubbing, "AudioSegment", _fake_audio_segment_class())
    monkeypatch.setattr(dubbing.prosody, "build_context", lambda *a, **kw: None)


@pytest.mark.asyncio
async def test_dub_video_realigns_translations_when_segments_built_internally(monkeypatch, tmp_path):
    """Regression for the audit finding that branches 5/7 (dub_video builds
    segments itself — no subtitle/cache segments= passed in by main.py) never
    ran realign_segments_by_punctuation at all. Three short, punctuation-free
    per-line translations should reach synthesize_tts_parallel already
    merged/realigned to end on punctuation, not as three separate mid-thought
    cues."""
    from app import dubbing, dub_helpers

    work_dir = str(tmp_path)
    _patch_dub_video_io(monkeypatch, work_dir)

    segments = [
        {"start": 0.0, "end": 2.0, "text": "Hello there my very good old friend"},
        {"start": 2.0, "end": 4.0, "text": "Welcome back to this great show"},
        {"start": 4.0, "end": 6.0, "text": "Goodbye now and see you later"},
    ]
    translations = [
        "Xin chao cac ban hom nay",
        "chung ta cung nhau hoc. Bay gio",
        "chung ta se tiep tuc bai hoc nay.",
    ]

    monkeypatch.setattr(dub_helpers, "find_subtitle_file", lambda directory, video_id=None: "fake.srt")
    monkeypatch.setattr(dub_helpers, "parse_subtitle_file", lambda path: [dict(s) for s in segments])
    # Isolate this test to the realign wiring — pack_segments' own merging
    # behavior (based on English gap/char caps) is covered separately.
    monkeypatch.setattr(dub_helpers, "is_segment_packing_enabled", lambda: False)

    captured: dict = {}

    async def fake_wait_translation_cb():
        return list(translations)

    async def fake_synthesize_tts_parallel(segs, trans, *args, **kwargs):
        captured["segments"] = segs
        captured["translations"] = trans
        raise _StopAfterTTSSubmit()

    monkeypatch.setattr(dubbing, "synthesize_tts_parallel", fake_synthesize_tts_parallel)

    await dubbing.dub_video(
        video_path="fake_video.mp4",
        output_path=os.path.join(work_dir, "out.mp4"),
        ffmpeg_exe="ffmpeg",
        wait_translation_cb=fake_wait_translation_cb,
        work_dir=work_dir,
    )

    assert "segments" in captured, "synthesize_tts_parallel was never reached"
    # Realigned: fewer cues than the original 3 per-line translations, and
    # the merged translation(s) all end on sentence-ending punctuation.
    assert len(captured["segments"]) < len(segments)
    for text in captured["translations"]:
        assert text.strip()[-1] in ".,!?;:…", f"cue does not end on punctuation: {text!r}"
    # packed_from recomputed against the true original per-line segments.
    assert all("packed_from" in seg for seg in captured["segments"])


@pytest.mark.asyncio
async def test_dub_video_skips_internal_realign_when_segments_passed_by_caller(monkeypatch, tmp_path):
    """Branches 4/6 already ran realign_segments_by_punctuation themselves in
    main.py before calling dub_video with segments=/translations= filled in
    — dub_video must NOT realign them a second time."""
    from app import dubbing

    work_dir = str(tmp_path)
    _patch_dub_video_io(monkeypatch, work_dir)

    segments = [
        {"start": 0.0, "end": 2.0, "text": "Hello there"},
        {"start": 2.0, "end": 4.0, "text": "Welcome back"},
    ]
    translations = ["Xin chao khong dau cham", "Tam biet khong dau cham nua"]

    captured: dict = {}

    async def fake_synthesize_tts_parallel(segs, trans, *args, **kwargs):
        captured["segments"] = segs
        captured["translations"] = trans
        raise _StopAfterTTSSubmit()

    monkeypatch.setattr(dubbing, "synthesize_tts_parallel", fake_synthesize_tts_parallel)

    await dubbing.dub_video(
        video_path="fake_video.mp4",
        output_path=os.path.join(work_dir, "out.mp4"),
        ffmpeg_exe="ffmpeg",
        segments=segments,
        translations=translations,
        work_dir=work_dir,
    )

    assert captured["translations"] == translations
    assert len(captured["segments"]) == len(segments)
    assert all("packed_from" not in seg for seg in captured["segments"])


def _write_silent_wav(path, duration_ms=2000, frame_rate=24000):
    import wave
    n_frames = int(frame_rate * duration_ms / 1000)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(frame_rate)
        w.writeframes(b"\x00\x00" * n_frames)


def _patch_dub_video_through_merge(monkeypatch):
    """Lets dub_video() run all the way past the ffmpeg merge step (so
    `os.path.exists(output_path)` is True and the subtitle/presentation hooks
    execute) using a REAL pydub AudioSegment — unlike `_patch_dub_video_io`,
    which fakes AudioSegment entirely and only needs to survive up to the
    synthesize_tts_parallel() call. Every faked ffmpeg call just writes a
    stand-in file at its own output path (cmd[-1])."""
    from app import dubbing

    class _FakeCompletedProcess:
        returncode = 0

    def fake_run_subprocess_tracked(cmd, active_subprocesses=None, **kwargs):
        out = cmd[-1]
        if out.endswith(".wav"):
            _write_silent_wav(out, duration_ms=2000)
        else:
            with open(out, "wb") as f:
                f.write(b"fake-mp4-bytes")
        return _FakeCompletedProcess()

    monkeypatch.setattr(dubbing, "run_subprocess_tracked", fake_run_subprocess_tracked)
    monkeypatch.setattr(dubbing, "warm_vieneu_pool", lambda: None)
    monkeypatch.setattr(dubbing.prosody, "build_context", lambda *a, **kw: None)

    async def fake_synthesize_tts_parallel(segs, trans, *args, **kwargs):
        return []

    monkeypatch.setattr(dubbing, "synthesize_tts_parallel", fake_synthesize_tts_parallel)


@pytest.mark.asyncio
async def test_dub_video_invokes_presentation_hook_when_enabled(monkeypatch, tmp_path):
    """create_presentation=True must call app.presentation.generate_presentation
    with the final segments/translations/output video, and merge its returned
    presentation_file/presentation_plan_file into the 'done' emit meta."""
    from app import dubbing, presentation as presentation_module

    work_dir = str(tmp_path)
    output_path = os.path.join(work_dir, "out.mp4")
    _patch_dub_video_through_merge(monkeypatch)

    captured: dict = {}

    async def fake_generate_presentation(**kwargs):
        captured.update(kwargs)
        return {
            "presentation_file": "out_present.mp4",
            "presentation_plan_file": "out_present.json",
            "error": None,
        }

    monkeypatch.setattr(presentation_module, "generate_presentation", fake_generate_presentation)

    emitted = []

    async def progress_cb(stage, pct, msg, meta=None):
        emitted.append((stage, pct, msg, meta or {}))

    segments = [
        {"start": 0.0, "end": 1.0, "text": "Hello there"},
        {"start": 1.0, "end": 2.0, "text": "Welcome back"},
    ]
    translations = ["Xin chao", "Chao mung tro lai"]

    success = await dubbing.dub_video(
        video_path="fake_video.mp4",
        output_path=output_path,
        ffmpeg_exe="ffmpeg",
        segments=segments,
        translations=translations,
        work_dir=work_dir,
        progress_callback=progress_cb,
        create_presentation=True,
    )

    assert success is True
    # dub_video deep-copies `segments` and stamps an "idx" key onto each entry
    # before this point, so compare on the fields that matter instead of
    # exact dict equality against the caller's original (unstamped) list.
    got_segments = captured.get("segments")
    assert got_segments is not None
    assert [{"start": s["start"], "end": s["end"], "text": s["text"]} for s in got_segments] == segments
    assert captured.get("output_video") == output_path
    assert captured.get("work_dir") == work_dir

    done_events = [e for e in emitted if e[0] == "done"]
    assert done_events, "done event was never emitted"
    done_meta = done_events[-1][3]
    assert done_meta.get("presentation_file") == "out_present.mp4"
    assert done_meta.get("presentation_plan_file") == "out_present.json"


@pytest.mark.asyncio
async def test_dub_video_skips_presentation_hook_when_disabled(monkeypatch, tmp_path):
    """create_presentation=False (the default) must never call generate_presentation."""
    from app import dubbing, presentation as presentation_module

    work_dir = str(tmp_path)
    output_path = os.path.join(work_dir, "out.mp4")
    _patch_dub_video_through_merge(monkeypatch)

    called = {"n": 0}

    async def fake_generate_presentation(**kwargs):
        called["n"] += 1
        return {"presentation_file": None, "presentation_plan_file": None, "error": None}

    monkeypatch.setattr(presentation_module, "generate_presentation", fake_generate_presentation)

    segments = [{"start": 0.0, "end": 1.0, "text": "Hello there"}]
    translations = ["Xin chao"]

    success = await dubbing.dub_video(
        video_path="fake_video.mp4",
        output_path=output_path,
        ffmpeg_exe="ffmpeg",
        segments=segments,
        translations=translations,
        work_dir=work_dir,
        create_presentation=False,
    )

    assert success is True
    assert called["n"] == 0


@pytest.mark.asyncio
async def test_synthesize_tts_parallel_non_auto_does_not_touch_translations_out(monkeypatch):
    """translations_out không bị thay đổi khi auto_translate=False."""
    from app import dubbing

    async def mock_synth_and_fit(idx, seg, vi_text, ffmpeg_exe, work_dir,
                                  stretch_sem, engine, prosody_ctx, max_tempo,
                                  voice_directive=None, voice_name=None, **kwargs):
        return (0, 500, None, 0, None)

    monkeypatch.setattr(dubbing, "synthesize_and_fit", mock_synth_and_fit)

    segments = [{"start": 0.0, "end": 1.0, "text": "Hello"}]
    translations_out: list = []
    await dubbing.synthesize_tts_parallel(
        segments=segments,
        translations=["Xin chào"],
        ffmpeg_exe="ffmpeg",
        work_dir="/tmp",
        auto_translate=False,
        translations_out=translations_out,
    )

    # translations_out không được thay đổi trong path non-auto
    assert translations_out == []


@pytest.mark.asyncio
async def test_synthesize_tts_parallel_forwards_single_voice_name(monkeypatch):
    from app import dubbing

    seen_voice_names = []

    async def mock_synth_and_fit(idx, seg, vi_text, ffmpeg_exe, work_dir,
                                  stretch_sem, engine, prosody_ctx, max_tempo,
                                  voice_directive=None, voice_name=None, **kwargs):
        seen_voice_names.append(voice_name)
        return (0, 500, None, 0, None)

    monkeypatch.setattr(dubbing, "synthesize_and_fit", mock_synth_and_fit)

    await dubbing.synthesize_tts_parallel(
        segments=[{"start": 0.0, "end": 1.0, "text": "Hello"}],
        translations=["Xin chao"],
        ffmpeg_exe="ffmpeg",
        work_dir="/tmp",
        voice_name="Gia Bao",
    )

    assert seen_voice_names == ["Gia Bao"]


@pytest.mark.asyncio
async def test_synthesize_tts_parallel_auto_translate_forwards_single_voice_name(monkeypatch):
    from app import dubbing

    monkeypatch.setattr(dubbing, "translate_text_google", lambda translator, text: f"VI:{text}")

    seen_voice_names = []

    async def mock_synth_and_fit(idx, seg, vi_text, ffmpeg_exe, work_dir,
                                  stretch_sem, engine, prosody_ctx, max_tempo,
                                  voice_directive=None, voice_name=None, **kwargs):
        seen_voice_names.append(voice_name)
        return (0, 500, None, 0, None)

    monkeypatch.setattr(dubbing, "synthesize_and_fit", mock_synth_and_fit)

    await dubbing.synthesize_tts_parallel(
        segments=[{"start": 0.0, "end": 1.0, "text": "Hello"}],
        translations=[],
        ffmpeg_exe="ffmpeg",
        work_dir="/tmp",
        auto_translate=True,
        voice_name="Gia Bao",
    )

    assert seen_voice_names == ["Gia Bao"]


# ---- Tests: worker fallback về giọng đã ghim khi codes=None (bug 1-giọng) ----

import numpy as np


def _make_fake_codes():
    return np.zeros((1, 256), dtype=np.float32)


def test_thread_worker_falls_back_to_pinned_codes_when_codes_none(monkeypatch, tmp_path):
    """Chế độ 1 giọng gửi codes=None → worker phải dùng _T_CODES/_T_TOK đã ghim."""
    pinned_codes = _make_fake_codes()
    pinned_token = 42

    monkeypatch.setattr(dub_helpers, "_T_CODES", pinned_codes)
    monkeypatch.setattr(dub_helpers, "_T_TOK", pinned_token)

    received = {}

    def mock_engine_synth(engine, codes, token, out_path, text, voice_directive):
        received["codes"] = codes
        received["token"] = token
        return (out_path, True)

    monkeypatch.setattr(dub_helpers, "_engine_synth", mock_engine_synth)

    mock_engine = MagicMock()
    mock_queue = MagicMock()
    mock_queue.get.return_value = mock_engine
    monkeypatch.setattr(dub_helpers, "_T_QUEUE", mock_queue)

    out_path = str(tmp_path / "out.wav")
    result = dub_helpers._vieneu_thread_synth((out_path, "xin chào", None, None, None))

    assert result == (out_path, True)
    assert received["codes"] is pinned_codes
    assert received["token"] == pinned_token


def test_thread_worker_uses_provided_codes_when_not_none(monkeypatch, tmp_path):
    """Multi-voice gửi codes thật → worker KHÔNG override bằng giọng ghim."""
    pinned_codes = _make_fake_codes()
    directive_codes = _make_fake_codes() + 1.0
    directive_token = 99

    monkeypatch.setattr(dub_helpers, "_T_CODES", pinned_codes)
    monkeypatch.setattr(dub_helpers, "_T_TOK", 0)

    received = {}

    def mock_engine_synth(engine, codes, token, out_path, text, voice_directive):
        received["codes"] = codes
        received["token"] = token
        return (out_path, True)

    monkeypatch.setattr(dub_helpers, "_engine_synth", mock_engine_synth)

    mock_engine = MagicMock()
    mock_queue = MagicMock()
    mock_queue.get.return_value = mock_engine
    monkeypatch.setattr(dub_helpers, "_T_QUEUE", mock_queue)

    out_path = str(tmp_path / "out.wav")
    result = dub_helpers._vieneu_thread_synth(
        (out_path, "xin chào", directive_codes, directive_token, None)
    )

    assert result == (out_path, True)
    assert received["codes"] is directive_codes
    assert received["token"] == directive_token


def test_proc_worker_falls_back_to_pinned_codes_when_codes_none(monkeypatch, tmp_path):
    """Process pool: codes=None → dùng _W_CODES/_W_TOK đã ghim."""
    import app.dub_helpers as dh

    pinned_codes = _make_fake_codes()
    pinned_token = 7

    monkeypatch.setattr(dh, "_W_CODES", pinned_codes)
    monkeypatch.setattr(dh, "_W_TOK", pinned_token)
    monkeypatch.setattr(dh, "_W_ENGINE", MagicMock())

    received = {}

    def mock_engine_synth(engine, codes, token, out_path, text, voice_directive):
        received["codes"] = codes
        received["token"] = token
        return (out_path, True)

    monkeypatch.setattr(dh, "_engine_synth", mock_engine_synth)

    out_path = str(tmp_path / "out.wav")
    result = dh._vieneu_proc_synth((out_path, "xin chào", None, None, None))

    assert result == (out_path, True)
    assert received["codes"] is pinned_codes
    assert received["token"] == pinned_token


# ---- Tests: single-voice lock (Phase 1) ----

def test_single_voice_lock_auto_on_cinematic(monkeypatch):
    monkeypatch.delenv("SINGLE_VOICE_LOCK", raising=False)
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")

    assert dub_helpers.single_voice_lock_enabled() is True


def test_single_voice_lock_off_by_default_on_balanced(monkeypatch):
    monkeypatch.delenv("SINGLE_VOICE_LOCK", raising=False)
    monkeypatch.delenv("TTS_QUALITY_PROFILE", raising=False)

    assert dub_helpers.single_voice_lock_enabled() is False


def test_single_voice_lock_explicit_off_wins_over_cinematic(monkeypatch):
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    monkeypatch.setenv("SINGLE_VOICE_LOCK", "0")

    assert dub_helpers.single_voice_lock_enabled() is False


def test_single_voice_lock_explicit_on_wins_over_balanced(monkeypatch):
    monkeypatch.delenv("TTS_QUALITY_PROFILE", raising=False)
    monkeypatch.setenv("SINGLE_VOICE_LOCK", "1")

    assert dub_helpers.single_voice_lock_enabled() is True


# ---- Tests: split-cue rung (Phase 1) ----

def test_find_split_point_prefers_punctuation_near_middle():
    text = "Đây là phần đầu của câu, và đây là phần sau của câu rất dài này."
    pos = dub_helpers._find_split_point(text)

    assert pos is not None
    # The comma boundary sits near the middle of the sentence.
    assert 20 < pos < 45


def test_find_split_point_returns_none_for_short_text():
    assert dub_helpers._find_split_point("Xin chào") is None


def test_find_split_point_falls_back_to_whitespace_without_punctuation():
    text = "mot hai ba bon nam sau bay tam chin muoi mot hai ba bon nam"
    pos = dub_helpers._find_split_point(text)

    assert pos is not None
    assert text[pos - 1] == " "


@pytest.mark.asyncio
async def test_synthesize_split_cue_joins_two_same_voice_takes(monkeypatch, tmp_path):
    from pydub import AudioSegment as _AS

    calls = []

    async def fake_synth(text, outfile, engine, voice_directive, voice_name=None,
                          quality_context=None, allow_edge_fallback=True):
        calls.append((text, allow_edge_fallback))
        _AS.silent(duration=80).export(outfile, format="wav")
        return True

    monkeypatch.setattr(dub_helpers, "synthesize_tts", fake_synth)

    out_path = str(tmp_path / "temp_vi_9.wav")
    text = "Đây là phần đầu của câu, và đây là phần sau của câu rất dài này."
    ok = await dub_helpers._synthesize_split_cue(
        text, out_path, engine="vieneu", voice_directive=None,
        voice_name="Gia Bảo", quality_context={},
    )

    assert ok is True
    assert os.path.exists(out_path) and os.path.getsize(out_path) > 0
    # Both halves synthesized with the SAME voice, edge fallback disabled.
    assert len(calls) == 2
    assert all(allow_edge is False for _text, allow_edge in calls)
    # Temp half-files must be cleaned up.
    assert not os.path.exists(out_path.replace(".wav", "_splitA.wav"))
    assert not os.path.exists(out_path.replace(".wav", "_splitB.wav"))


@pytest.mark.asyncio
async def test_synthesize_split_cue_false_when_first_half_fails(monkeypatch, tmp_path):
    async def fake_synth(text, outfile, engine, voice_directive, voice_name=None,
                          quality_context=None, allow_edge_fallback=True):
        return False

    monkeypatch.setattr(dub_helpers, "synthesize_tts", fake_synth)

    out_path = str(tmp_path / "temp_vi_9.wav")
    text = "Đây là phần đầu của câu, và đây là phần sau của câu rất dài này."
    ok = await dub_helpers._synthesize_split_cue(
        text, out_path, engine="vieneu", voice_directive=None,
        voice_name=None, quality_context={},
    )

    assert ok is False


@pytest.mark.asyncio
async def test_synthesize_split_cue_false_when_no_boundary():
    ok = await dub_helpers._synthesize_split_cue(
        "Xin chào", "/tmp/whatever.wav", engine="vieneu", voice_directive=None,
        voice_name=None, quality_context={},
    )

    assert ok is False


# ---- Tests: synthesize_and_fit voice-lock ladder ordering (Phase 1) ----

@pytest.mark.asyncio
async def test_synthesize_and_fit_tries_split_cue_before_edge_tts(monkeypatch, tmp_path):
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    monkeypatch.delenv("AZURE_OPENAI_API_KEY", raising=False)
    work_dir = str(tmp_path)

    async def always_fail_synth(text, outfile, engine, voice_directive, voice_name=None,
                                 quality_context=None, allow_edge_fallback=True):
        return False

    monkeypatch.setattr(dub_helpers, "synthesize_tts", always_fail_synth)

    edge_calls = []

    async def fake_edge(text, outfile):
        edge_calls.append(text)
        return True

    monkeypatch.setattr(dub_helpers, "_synthesize_edge_tts", fake_edge)

    split_calls = []

    async def fake_split(text, out_path, *, engine, voice_directive, voice_name, quality_context):
        split_calls.append(text)
        with open(out_path, "wb") as f:
            f.write(b"dummy-wav-bytes")
        if quality_context is not None:
            quality_context["engine_used"] = "vieneu"
        return True

    monkeypatch.setattr(dub_helpers, "_synthesize_split_cue", fake_split)

    from app import prosody
    monkeypatch.setattr(
        prosody,
        "_stretch_then_prosody",
        lambda temp_path, orig_dur, ffmpeg_exe, max_tempo, rate, segment, ctx, voice_directive=None, active_subprocesses=None: (
            temp_path, orig_dur, 0.0, 1.0, 1.0,
        ),
    )

    segment = {"start": 0.0, "end": 2.0, "text": "a pathologically long english sentence"}
    res = await dub_helpers.synthesize_and_fit(
        idx=9, segment=segment,
        translated_text="Đây là một câu tiếng Việt rất dài mà VieNeu liên tục thất bại.",
        ffmpeg_exe="ffmpeg", work_dir=work_dir, stretch_sem=asyncio.Semaphore(1),
        engine="vieneu", prosody_ctx=None,
    )

    assert res is not None
    assert split_calls, "split-cue rung should have been attempted under the voice lock"
    assert not edge_calls, "edge_tts must not be used while split-cue can still succeed"


@pytest.mark.asyncio
async def test_synthesize_and_fit_allows_edge_tts_only_after_ladder_exhausted(monkeypatch, tmp_path):
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    monkeypatch.delenv("AZURE_OPENAI_API_KEY", raising=False)
    work_dir = str(tmp_path)

    calls = []

    async def mock_synth(text, outfile, engine, voice_directive, voice_name=None,
                          quality_context=None, allow_edge_fallback=True):
        calls.append(allow_edge_fallback)
        if allow_edge_fallback:
            if quality_context is not None:
                quality_context["engine_used"] = "edge_tts"
            with open(outfile, "wb") as f:
                f.write(b"dummy-wav-bytes")
            return True
        return False

    monkeypatch.setattr(dub_helpers, "synthesize_tts", mock_synth)

    async def fake_split(*args, **kwargs):
        return False

    monkeypatch.setattr(dub_helpers, "_synthesize_split_cue", fake_split)

    recycled = []
    monkeypatch.setattr(dub_helpers, "_handle_broken_pool", lambda: recycled.append(True))

    from app import prosody
    monkeypatch.setattr(
        prosody,
        "_stretch_then_prosody",
        lambda temp_path, orig_dur, ffmpeg_exe, max_tempo, rate, segment, ctx, voice_directive=None, active_subprocesses=None: (
            temp_path, orig_dur, 0.0, 1.0, 1.0,
        ),
    )

    segment = {"start": 0.0, "end": 2.0, "text": "some english text"}
    res = await dub_helpers.synthesize_and_fit(
        idx=11, segment=segment, translated_text="mot cau tieng viet ngan",
        ffmpeg_exe="ffmpeg", work_dir=work_dir, stretch_sem=asyncio.Semaphore(1),
        engine="vieneu", prosody_ctx=None,
    )

    assert res is not None
    # Every same-voice attempt (text ladder + pool-recycle retry) must be tried
    # with allow_edge_fallback=False before the single True (edge_tts) call.
    assert calls[:-1] == [False] * (len(calls) - 1)
    assert calls[-1] is True
    assert recycled, "pool must be recycled once before permitting edge_tts"


@pytest.mark.asyncio
async def test_synthesize_and_fit_records_cue_failed_when_everything_fails(monkeypatch, tmp_path):
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    monkeypatch.setenv("DISABLE_EDGE_TTS_FALLBACK", "1")
    monkeypatch.delenv("AZURE_OPENAI_API_KEY", raising=False)
    work_dir = str(tmp_path)

    async def always_fail(text, outfile, engine, voice_directive, voice_name=None,
                           quality_context=None, allow_edge_fallback=True):
        return False

    monkeypatch.setattr(dub_helpers, "synthesize_tts", always_fail)

    async def fake_split(*args, **kwargs):
        return False

    monkeypatch.setattr(dub_helpers, "_synthesize_split_cue", fake_split)
    monkeypatch.setattr(dub_helpers, "_handle_broken_pool", lambda: None)

    segment = {"start": 0.0, "end": 2.0, "text": "some english text"}
    res = await dub_helpers.synthesize_and_fit(
        idx=13, segment=segment, translated_text="mot cau tieng viet ngan",
        ffmpeg_exe="ffmpeg", work_dir=work_dir, stretch_sem=asyncio.Semaphore(1),
        engine="vieneu", prosody_ctx=None,
    )

    assert res is None
    summary = dub_helpers.summarize_tts_quality_events(work_dir)
    assert summary["tts_cue_failed_count"] == 1


@pytest.mark.asyncio
async def test_synthesize_and_fit_voice_lock_off_restores_old_behavior(monkeypatch, tmp_path):
    """SINGLE_VOICE_LOCK=0 trong cinematic khôi phục hành vi cũ: edge_tts là
    rung cuối tự động của vòng lặp chính, không có split-cue/pool-recycle."""
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    monkeypatch.setenv("SINGLE_VOICE_LOCK", "0")
    monkeypatch.delenv("AZURE_OPENAI_API_KEY", raising=False)
    work_dir = str(tmp_path)

    split_calls = []

    async def fake_split(*args, **kwargs):
        split_calls.append(True)
        return True

    monkeypatch.setattr(dub_helpers, "_synthesize_split_cue", fake_split)

    async def mock_synth(text, outfile, engine, voice_directive, voice_name=None,
                          quality_context=None, allow_edge_fallback=True):
        if allow_edge_fallback:
            with open(outfile, "wb") as f:
                f.write(b"dummy-wav-bytes")
            return True
        return False

    monkeypatch.setattr(dub_helpers, "synthesize_tts", mock_synth)

    from app import prosody
    monkeypatch.setattr(
        prosody,
        "_stretch_then_prosody",
        lambda temp_path, orig_dur, ffmpeg_exe, max_tempo, rate, segment, ctx, voice_directive=None, active_subprocesses=None: (
            temp_path, orig_dur, 0.0, 1.0, 1.0,
        ),
    )

    segment = {"start": 0.0, "end": 2.0, "text": "some english text"}
    res = await dub_helpers.synthesize_and_fit(
        idx=15, segment=segment, translated_text="mot cau tieng viet ngan",
        ffmpeg_exe="ffmpeg", work_dir=work_dir, stretch_sem=asyncio.Semaphore(1),
        engine="vieneu", prosody_ctx=None,
    )

    assert res is not None
    assert not split_calls, "split-cue rung must not run when the voice lock is off"


# ---- Tests: clone-mode directive must not resolve the default preset (Phase 1) ----

@pytest.mark.asyncio
async def test_synthesize_tts_clone_directive_does_not_resolve_preset(monkeypatch, tmp_path):
    """VoiceDirective(voice_name=None) là chế độ clone/plan chung — codes phải
    ở lại None để rơi xuống mã đã ghim của worker, KHÔNG resolve preset mặc định."""
    resolve_calls = []

    def fake_resolve(name):
        resolve_calls.append(name)
        return (b"codes", 0)

    monkeypatch.setattr(dub_helpers, "resolve_voice_codes", fake_resolve)

    submitted = {}

    class FakePool:
        def submit(self, outfile, text, codes, token, voice_directive):
            submitted["codes"] = codes
            submitted["token"] = token
            fut = asyncio.get_event_loop().create_future()
            fut.set_result((outfile, True))
            return fut

    monkeypatch.setattr(dub_helpers, "_get_vieneu_pool", lambda: FakePool())

    directive = VoiceDirective(turn_idx=0, voice_name=None)
    ok = await dub_helpers.synthesize_tts(
        text="xin chào",
        outfile=str(tmp_path / "out.wav"),
        engine="vieneu",
        voice_directive=directive,
    )

    assert ok is True
    assert resolve_calls == [], "resolve_voice_codes must not be called for a clone-mode directive"
    assert submitted["codes"] is None


# ---- Tests: _engine_synth must not inject unrecognized emotion tags (Phase 2) ----

def test_engine_synth_does_not_prefix_unrecognized_emotion_label(monkeypatch, tmp_path):
    import vieneu_utils.phonemize_text as ptx

    captured = {}

    def fake_phonemize(text):
        captured["text"] = text
        return text

    monkeypatch.setattr(ptx, "phonemize_text_with_emotions", fake_phonemize)

    class FakeEngine:
        def infer(self, **kwargs):
            captured["kwargs"] = kwargs
            return np.zeros(100, dtype=np.float32)

    directive = VoiceDirective(turn_idx=0, voice_name="Gia Bảo", emotion="expressive", intensity=0.9)
    out_path = str(tmp_path / "out.wav")

    dub_helpers._engine_synth(FakeEngine(), b"codes", 1, out_path, "xin chào", directive)

    assert captured["text"] == "xin chào"
    assert captured["kwargs"]["emotion"] == "expressive"


def test_engine_synth_prefixes_recognized_nonverbal_tag(monkeypatch, tmp_path):
    import vieneu_utils.phonemize_text as ptx

    captured = {}

    def fake_phonemize(text):
        captured["text"] = text
        return text

    monkeypatch.setattr(ptx, "phonemize_text_with_emotions", fake_phonemize)

    class FakeEngine:
        def infer(self, **kwargs):
            return np.zeros(100, dtype=np.float32)

    directive = VoiceDirective(turn_idx=0, voice_name="Gia Bảo", emotion="cười", intensity=0.5)
    out_path = str(tmp_path / "out2.wav")

    dub_helpers._engine_synth(FakeEngine(), b"codes", 1, out_path, "ha ha", directive)

    assert captured["text"] == "[cười] ha ha"


def test_engine_synth_no_prefix_for_neutral_or_natural(monkeypatch, tmp_path):
    import vieneu_utils.phonemize_text as ptx

    captured = {}

    def fake_phonemize(text):
        captured["text"] = text
        return text

    monkeypatch.setattr(ptx, "phonemize_text_with_emotions", fake_phonemize)

    class FakeEngine:
        def infer(self, **kwargs):
            return np.zeros(100, dtype=np.float32)

    directive = VoiceDirective(turn_idx=0, voice_name="Gia Bảo", emotion="natural", intensity=0.5)
    out_path = str(tmp_path / "out3.wav")

    dub_helpers._engine_synth(FakeEngine(), b"codes", 1, out_path, "xin chào", directive)

    assert captured["text"] == "xin chào"


def test_engine_synth_actually_writes_a_readable_wav_file(monkeypatch, tmp_path):
    """Regression guard: _engine_synth writes through a `<out_path>.tmp` +
    os.replace atomic pattern. soundfile.write() infers output FORMAT from
    the file extension when none is given — ".tmp" isn't a recognized
    extension, so every write silently failed with "No format specified and
    unable to get format from file extension" until format="WAV" was made
    explicit. The 3 tests above never caught this because they only assert
    on values a monkeypatched phonemize/infer captured, never the return
    value or whether a file actually landed on disk — this test checks both.
    """
    import vieneu_utils.phonemize_text as ptx
    import soundfile as sf

    monkeypatch.setattr(ptx, "phonemize_text_with_emotions", lambda text: text)

    class FakeEngine:
        def infer(self, **kwargs):
            return np.zeros(4800, dtype=np.float32)  # 0.1s at 48kHz

    out_path = str(tmp_path / "out_real.wav")

    result_path, ok = dub_helpers._engine_synth(FakeEngine(), b"codes", 1, out_path, "xin chào", None)

    assert ok is True
    assert os.path.exists(out_path)
    assert os.path.getsize(out_path) > 0
    # No leftover .tmp file after a successful atomic replace.
    assert not os.path.exists(out_path + ".tmp")
    info = sf.info(out_path)
    assert info.samplerate == dub_helpers._VIENEU_SR
    assert info.frames == 4800


def test_engine_synth_temperature_env_overrides_no_directive_default(monkeypatch, tmp_path):
    monkeypatch.setattr("vieneu_utils.phonemize_text.phonemize_text_with_emotions", lambda text: text)
    captured = {}

    class FakeEngine:
        def infer(self, **kwargs):
            captured["kwargs"] = kwargs
            return np.zeros(100, dtype=np.float32)

    out_path = str(tmp_path / "out.wav")

    # No env set -> long-standing default of 0.8.
    monkeypatch.delenv("VIENEU_TEMPERATURE", raising=False)
    dub_helpers._engine_synth(FakeEngine(), b"codes", 1, out_path, "xin chào", None)
    assert captured["kwargs"]["temperature"] == 0.8

    # Env set -> overrides the no-directive default.
    monkeypatch.setenv("VIENEU_TEMPERATURE", "0.65")
    dub_helpers._engine_synth(FakeEngine(), b"codes", 1, out_path, "xin chào", None)
    assert captured["kwargs"]["temperature"] == 0.65


def test_engine_synth_temperature_directive_always_wins_over_env(monkeypatch, tmp_path):
    monkeypatch.setattr("vieneu_utils.phonemize_text.phonemize_text_with_emotions", lambda text: text)
    captured = {}

    class FakeEngine:
        def infer(self, **kwargs):
            captured["kwargs"] = kwargs
            return np.zeros(100, dtype=np.float32)

    out_path = str(tmp_path / "out.wav")
    monkeypatch.setenv("VIENEU_TEMPERATURE", "0.2")

    directive = VoiceDirective(turn_idx=0, voice_name="Gia Bảo", emotion="natural", intensity=1.0)
    dub_helpers._engine_synth(FakeEngine(), b"codes", 1, out_path, "xin chào", directive)

    # intensity=1.0 -> 1.0*0.4+0.6 = 1.0, regardless of VIENEU_TEMPERATURE.
    assert captured["kwargs"]["temperature"] == 1.0


# ── pack_segments (Latency Phase 3: -30% TTS cue count) ──────────────────


def test_pack_segments_merges_close_adjacent_captions():
    segments = [
        {"start": 0.0, "end": 1.0, "text": "Hello"},
        {"start": 1.1, "end": 2.0, "text": "world"},
    ]
    packed = dub_helpers.pack_segments(segments)

    assert len(packed) == 1
    assert packed[0]["text"] == "Hello world"
    assert packed[0]["start"] == 0.0
    assert packed[0]["end"] == 2.0
    assert packed[0]["packed_from"] == [0, 1]


def test_pack_segments_keeps_real_pause_separate():
    """Gap larger than max_gap_ms is a real pause — must NOT be bridged."""
    segments = [
        {"start": 0.0, "end": 1.0, "text": "Hello"},
        {"start": 3.0, "end": 4.0, "text": "world"},  # 2s gap
    ]
    packed = dub_helpers.pack_segments(segments, max_gap_ms=900)

    assert len(packed) == 2
    assert "packed_from" not in packed[0]


def test_pack_segments_respects_max_combined_duration():
    segments = [
        {"start": 0.0, "end": 8.0, "text": "Long segment one"},
        {"start": 8.1, "end": 15.0, "text": "Long segment two"},
    ]
    packed = dub_helpers.pack_segments(segments, max_combined_ms=12_000, max_gap_ms=900)

    # Combined would be 15s > 12s cap — must stay separate.
    assert len(packed) == 2


def test_pack_segments_respects_max_chars():
    segments = [
        {"start": 0.0, "end": 1.0, "text": "a" * 200},
        {"start": 1.1, "end": 2.0, "text": "b" * 100},
    ]
    packed = dub_helpers.pack_segments(segments, max_chars=240)

    # Combined text (200 + 1 + 100 = 301 chars) exceeds the 240 cap.
    assert len(packed) == 2


def test_pack_segments_never_merges_non_speech_markers():
    segments = [
        {"start": 0.0, "end": 1.0, "text": "Hello"},
        {"start": 1.1, "end": 2.0, "text": "[Music]"},
        {"start": 2.2, "end": 3.0, "text": "world"},
    ]
    packed = dub_helpers.pack_segments(segments)

    assert len(packed) == 3
    assert packed[1]["text"] == "[Music]"


def test_ends_sentence_detects_ascii_terminators_and_ellipsis():
    assert dub_helpers._ends_sentence("Hello.") is True
    assert dub_helpers._ends_sentence("Hello!") is True
    assert dub_helpers._ends_sentence("Hello?") is True
    assert dub_helpers._ends_sentence("Wait...") is True
    assert dub_helpers._ends_sentence("Wait…") is True
    assert dub_helpers._ends_sentence("Hello") is False


def test_ends_sentence_allows_trailing_closing_quote_or_paren():
    assert dub_helpers._ends_sentence('He said "hi."') is True
    assert dub_helpers._ends_sentence("He said “hi.”") is True
    assert dub_helpers._ends_sentence("(done.)") is True


def test_pack_segments_extends_past_cap_to_complete_sentence():
    """Cap would cut mid-sentence; grace budget allows finishing it."""
    segments = [
        {"start": 0.0, "end": 1.0, "text": "a" * 230},        # no terminal punctuation yet
        {"start": 1.1, "end": 2.0, "text": "b" * 20 + "."},   # completes the sentence
    ]
    packed = dub_helpers.pack_segments(segments, max_chars=240)

    # combined = 230 + 1 + 21 = 252 chars > 240 cap, but default grace_chars
    # (240 + 80 = 320) allows it, and the combined text ends with "." — merge.
    assert len(packed) == 1
    assert packed[0]["text"].endswith(".")


def test_pack_segments_still_cuts_when_grace_budget_insufficient():
    """Sentence would complete, but even the grace budget can't fit it —
    falls back to the pre-existing mid-sentence-cut behavior."""
    segments = [
        {"start": 0.0, "end": 1.0, "text": "a" * 230},
        {"start": 1.1, "end": 2.0, "text": "b" * 200 + "."},
    ]
    packed = dub_helpers.pack_segments(segments, max_chars=240)

    # combined = 230 + 1 + 201 = 432 chars, exceeds grace_chars (320) even
    # though it would complete the sentence — must stay split.
    assert len(packed) == 2


def test_pack_segments_no_grace_when_already_sentence_complete():
    """If the accumulated cue already ends at a sentence boundary before the
    cap trips, there's nothing to rescue — same outcome as the pre-existing
    max-duration cap test, just with terminal punctuation added."""
    segments = [
        {"start": 0.0, "end": 8.0, "text": "Long segment one."},
        {"start": 8.1, "end": 15.0, "text": "Long segment two."},
    ]
    packed = dub_helpers.pack_segments(segments, max_combined_ms=12_000, max_gap_ms=900)

    assert len(packed) == 2


def test_pack_segments_keeps_merging_across_sentence_boundaries_when_budget_allows():
    """Reaching a sentence boundary must not, by itself, stop the merge —
    only the caps (or a real gap) do. Multiple complete sentences can still
    share one packed cue when there's budget."""
    segments = [
        {"start": 0.0, "end": 1.0, "text": "One sentence."},
        {"start": 1.1, "end": 2.0, "text": "Another one."},
    ]
    packed = dub_helpers.pack_segments(segments)

    assert len(packed) == 1
    assert packed[0]["text"] == "One sentence. Another one."


def test_pack_segments_grace_never_bridges_real_gap():
    """A real pause (gap > max_gap_ms) is an absolute stop even when grace
    would otherwise complete the sentence."""
    segments = [
        {"start": 0.0, "end": 1.0, "text": "Hello there"},  # no terminal punctuation
        {"start": 3.0, "end": 4.0, "text": "world."},        # 2s gap; would complete sentence
    ]
    packed = dub_helpers.pack_segments(segments, max_gap_ms=900)

    assert len(packed) == 2


def test_is_permanently_skippable_cue_flags_bracketed_non_speech():
    assert dub_helpers.is_permanently_skippable_cue("[music]", "[nhạc]", 500) is True


def test_is_permanently_skippable_cue_flags_too_short_duration():
    assert dub_helpers.is_permanently_skippable_cue("Hi", "Chào", 100) is True


def test_is_permanently_skippable_cue_flags_empty_translation():
    assert dub_helpers.is_permanently_skippable_cue("Hello there", "", 1000) is True


def test_is_permanently_skippable_cue_false_for_normal_speech():
    assert dub_helpers.is_permanently_skippable_cue("Hello there", "Xin chào", 1000) is False


def test_is_permanently_skippable_cue_flags_bracket_with_trailing_punctuation():
    assert dub_helpers.is_permanently_skippable_cue("[Applause]", "[Vỗ tay].", 500) is True


def test_is_permanently_skippable_cue_flags_alternate_bracket_styles():
    assert dub_helpers.is_permanently_skippable_cue("[SFX]", "{Âm thanh}", 500) is True
    assert dub_helpers.is_permanently_skippable_cue("[SFX]", "【Âm thanh】", 500) is True
    assert dub_helpers.is_permanently_skippable_cue("[Music]", "♪ Nhạc nền ♪", 500) is True


def test_pack_segments_chains_three_or_more_captions():
    segments = [
        {"start": 0.0, "end": 1.0, "text": "One"},
        {"start": 1.1, "end": 2.0, "text": "two"},
        {"start": 2.1, "end": 3.0, "text": "three"},
    ]
    packed = dub_helpers.pack_segments(segments)

    assert len(packed) == 1
    assert packed[0]["text"] == "One two three"
    assert packed[0]["packed_from"] == [0, 1, 2]


def test_pack_segments_uses_original_idx_when_present():
    segments = [
        {"start": 0.0, "end": 1.0, "text": "Hello", "idx": 7},
        {"start": 1.1, "end": 2.0, "text": "world", "idx": 8},
    ]
    packed = dub_helpers.pack_segments(segments)

    assert packed[0]["packed_from"] == [7, 8]


def test_pack_segments_empty_list_returns_empty():
    assert dub_helpers.pack_segments([]) == []


def test_pack_segments_single_segment_unchanged():
    segments = [{"start": 0.0, "end": 1.0, "text": "Hello"}]
    packed = dub_helpers.pack_segments(segments)

    assert len(packed) == 1
    assert "packed_from" not in packed[0]


# ── check_and_stretch micro-IO (Latency Phase 5) ──────────────────────────


def test_check_and_stretch_skips_export_when_noop(monkeypatch, tmp_path):
    """When trimming is a no-op AND no stretch/pitch is needed AND the WAV is
    already at the target sample rate, it must not be rewritten to disk — a
    pure latency win, no behavior change.

    The tone MUST be generated at DUBBED_SAMPLE_RATE (24000): pydub's
    generators default to 44100Hz, which previously (before the sample-rate
    check was added to needs_ffmpeg) would have silently skipped resampling
    to the target rate entirely — this test's fixture would have hidden that
    exact bug if left at the pydub default."""
    from pydub import AudioSegment
    from pydub.generators import Sine

    wav_path = str(tmp_path / "test.wav")
    # Loud tone spanning the whole clip: trim_silence finds nothing to trim.
    tone = Sine(440, sample_rate=dub_helpers.DUBBED_SAMPLE_RATE).to_audio_segment(duration=500).apply_gain(10)
    tone.export(wav_path, format="wav")
    orig_dur_ms = len(tone)  # matches exactly -> no stretch needed either

    export_calls = []
    original_export = AudioSegment.export

    def spy_export(self, *a, **k):
        export_calls.append(1)
        return original_export(self, *a, **k)

    monkeypatch.setattr(AudioSegment, "export", spy_export)

    result = dub_helpers.check_and_stretch(wav_path, orig_dur_ms, "ffmpeg")

    assert result is not None
    assert export_calls == []


def test_check_and_stretch_exports_when_stretch_needed(monkeypatch, tmp_path):
    """When a stretch IS needed, the trimmed audio must still be written to
    disk before ffmpeg reads it (behavior preserved from before Phase 5)."""
    from pydub import AudioSegment
    from pydub.generators import Sine

    wav_path = str(tmp_path / "test2.wav")
    tone = Sine(440).to_audio_segment(duration=2000).apply_gain(10)
    tone.export(wav_path, format="wav")

    export_calls = []
    original_export = AudioSegment.export

    def spy_export(self, *a, **k):
        export_calls.append(1)
        return original_export(self, *a, **k)

    monkeypatch.setattr(AudioSegment, "export", spy_export)

    def fake_run(cmd, **kwargs):
        stretched = cmd[cmd.index("-y") + 1]
        tone.export(stretched, format="wav")

    monkeypatch.setattr(dub_helpers.subprocess, "run", fake_run)

    # orig_dur_ms much shorter than the 2000ms clip -> stretch required.
    result = dub_helpers.check_and_stretch(wav_path, 500, "ffmpeg")

    assert result is not None
    assert len(export_calls) >= 1


def test_check_and_stretch_forces_ffmpeg_on_sample_rate_mismatch(monkeypatch, tmp_path):
    """Regression guard: a cue that fits its slot perfectly (no stretch, no
    pitch shift) must STILL go through ffmpeg if its WAV isn't already at the
    target sample rate — this is what makes every cue resample through the
    SAME path (ffmpeg aresample), instead of some cues quietly keeping
    VieNeu's native 48kHz and later getting downsampled by a DIFFERENT,
    lower-quality resampler (pydub's audioop.ratecv) in the live-sync
    accumulator — a real, audible per-cue timbre inconsistency."""
    from pydub import AudioSegment
    from pydub.generators import Sine

    wav_path = str(tmp_path / "test3.wav")
    # Generated at a rate that does NOT match DUBBED_SAMPLE_RATE (24000) —
    # mirrors VieNeu's native 48kHz output for a cue that fits its slot.
    mismatched_rate = 48000
    assert mismatched_rate != dub_helpers.DUBBED_SAMPLE_RATE
    tone = Sine(440, sample_rate=mismatched_rate).to_audio_segment(duration=500).apply_gain(10)
    tone.export(wav_path, format="wav")
    orig_dur_ms = len(tone)  # matches exactly -> no stretch needed on its own

    ffmpeg_calls = []

    def fake_run_subprocess_tracked(cmd, active_subprocesses=None, **kwargs):
        ffmpeg_calls.append(cmd)
        stretched = cmd[cmd.index("-y") + 1]
        # Simulate ffmpeg's real resample-to-target-rate behavior.
        tone.set_frame_rate(dub_helpers.DUBBED_SAMPLE_RATE).export(stretched, format="wav")

    monkeypatch.setattr(dub_helpers, "run_subprocess_tracked", fake_run_subprocess_tracked)

    result = dub_helpers.check_and_stretch(wav_path, orig_dur_ms, "ffmpeg")

    assert result is not None
    assert len(ffmpeg_calls) == 1
    # The filter must be a plain resample (no atempo) since no stretch was needed.
    filter_arg = ffmpeg_calls[0][ffmpeg_calls[0].index("-filter:a") + 1]
    assert "aresample" in filter_arg
    assert "atempo" not in filter_arg


# ── compute_anti_drift_placement (shared batch/live-sync placement) ──────

def test_anti_drift_placement_snaps_to_start_on_gap():
    # last_end_ms=0, start_ms=1000 -> clear gap, vi fits inside slot -> snap.
    actual_start, reason = dub_helpers.compute_anti_drift_placement(
        start_ms=1000, orig_dur_ms=800, vi_dur_ms=600, en_onset_ms=0.0, last_end_ms=0,
    )
    assert actual_start == 1000
    assert reason == "snap"


def test_anti_drift_placement_onset_nudge_clamped_to_slack():
    # slack = orig_dur - vi_dur = 800-600 = 200; onset requested 500 -> clamped to 200.
    actual_start, reason = dub_helpers.compute_anti_drift_placement(
        start_ms=1000, orig_dur_ms=800, vi_dur_ms=600, en_onset_ms=500.0, last_end_ms=0,
    )
    assert actual_start == 1200  # 1000 + clamped 200
    assert reason == "onset_nudge"


def test_anti_drift_placement_shifts_forward_on_overlap():
    # last_end_ms=1500 > start_ms=1000 -> would overlap -> shift to last_end_ms.
    actual_start, reason = dub_helpers.compute_anti_drift_placement(
        start_ms=1000, orig_dur_ms=800, vi_dur_ms=600, en_onset_ms=0.0, last_end_ms=1500,
    )
    assert actual_start == 1500
    assert reason == "overlap_shift"


def test_anti_drift_placement_min_gap_applies_only_on_overlap_shift():
    # Gap case: min_gap_ms must NOT be added on top of a clean snap.
    actual_start, reason = dub_helpers.compute_anti_drift_placement(
        start_ms=1000, orig_dur_ms=800, vi_dur_ms=600, en_onset_ms=0.0, last_end_ms=0, min_gap_ms=80,
    )
    assert actual_start == 1000
    assert reason == "snap"

    # Overlap case: min_gap_ms is added past last_end_ms — this is the
    # "breathing room" live-sync needs that batch (min_gap_ms=0) doesn't.
    actual_start, reason = dub_helpers.compute_anti_drift_placement(
        start_ms=1000, orig_dur_ms=800, vi_dur_ms=600, en_onset_ms=0.0, last_end_ms=1500, min_gap_ms=80,
    )
    assert actual_start == 1580
    assert reason == "overlap_shift"


def test_anti_drift_placement_never_overlaps_across_a_sequence():
    """Property check: feeding a sequence of clips through in order, each
    clip's actual_start must be >= the previous clip's actual_end — this is
    the core guarantee both overlay_segments and TimelineAccumulator rely on."""
    clips = [
        # (start_ms, orig_dur_ms, vi_dur_ms, en_onset_ms)
        (0, 1000, 1400, 0.0),      # overflows into next
        (1000, 900, 500, 0.0),     # would have overlapped without the shift
        (2000, 800, 1200, 100.0),  # gap, but VI longer than slot
        (2900, 700, 400, 0.0),
    ]
    last_end_ms = 0
    for start_ms, orig_dur_ms, vi_dur_ms, en_onset_ms in clips:
        actual_start, _ = dub_helpers.compute_anti_drift_placement(
            start_ms, orig_dur_ms, vi_dur_ms, en_onset_ms, last_end_ms, min_gap_ms=50,
        )
        assert actual_start >= last_end_ms
        last_end_ms = actual_start + vi_dur_ms


# ── Shared-sessions parallel TTS tests (Latency Phase 1) ──────────────────

def test_is_shared_sessions_enabled(monkeypatch):
    monkeypatch.delenv("VIENEU_SHARED_SESSIONS", raising=False)
    assert dub_helpers.is_shared_sessions_enabled() is True

    monkeypatch.setenv("VIENEU_SHARED_SESSIONS", "0")
    assert dub_helpers.is_shared_sessions_enabled() is False

    monkeypatch.setenv("VIENEU_SHARED_SESSIONS", "false")
    assert dub_helpers.is_shared_sessions_enabled() is False

    monkeypatch.setenv("VIENEU_SHARED_SESSIONS", "1")
    assert dub_helpers.is_shared_sessions_enabled() is True


def test_vieneu_virtual_worker_count(monkeypatch):
    monkeypatch.delenv("VIENEU_VIRTUAL_WORKERS", raising=False)
    # No UI setting saved — exercise the auto-computed default/headroom path.
    monkeypatch.setattr(dub_helpers, "load_tts_worker_setting", lambda: None)
    # Mock CPU count to 8
    monkeypatch.setattr(dub_helpers.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(dub_helpers, "_load_perf_profile", lambda: None)

    # 1. Standard RAM headroom (> 4GB)
    monkeypatch.setattr(dub_helpers, "_memory_headroom_gb", lambda: 5.0)
    assert dub_helpers._vieneu_virtual_worker_count() == 6  # min(8-2, 6)

    # 2-3. 2-4GB headroom: NO demotion any more — measured 2026-10-12, extra
    # virtual workers barely add RAM (2 workers 3.8GB vs 10 workers 4.3GB)
    # while 6 workers ran 1.87x vs 1.47x for 4.
    monkeypatch.setattr(dub_helpers, "_memory_headroom_gb", lambda: 3.5)
    assert dub_helpers._vieneu_virtual_worker_count() == 6
    monkeypatch.setattr(dub_helpers, "_memory_headroom_gb", lambda: 2.5)
    assert dub_helpers._vieneu_virtual_worker_count() == 6

    # 4. RAM nearly exhausted (< 1GB) → 2
    monkeypatch.setattr(dub_helpers, "_memory_headroom_gb", lambda: 0.8)
    assert dub_helpers._vieneu_virtual_worker_count() == 2

    # 5. Env override wins
    monkeypatch.setenv("VIENEU_VIRTUAL_WORKERS", "10")
    assert dub_helpers._vieneu_virtual_worker_count() == 10


def test_vieneu_virtual_worker_count_honors_ui_setting(monkeypatch):
    """Regression guard: the UI's worker dropdown must actually take effect
    once shared-sessions is the default — previously _vieneu_virtual_worker_count
    never consulted load_tts_worker_setting() at all, so picking e.g. "2" in
    the UI silently did nothing while 6 workers ran anyway."""
    monkeypatch.delenv("VIENEU_VIRTUAL_WORKERS", raising=False)
    monkeypatch.setattr(dub_helpers.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(dub_helpers, "_memory_headroom_gb", lambda: 12.0)

    monkeypatch.setattr(dub_helpers, "load_tts_worker_setting", lambda: 3)
    assert dub_helpers._vieneu_virtual_worker_count() == 3

    # UI setting is still RAM-reclamped (not trusted outright like the env var).
    monkeypatch.setattr(dub_helpers, "load_tts_worker_setting", lambda: 999)
    assert dub_helpers._vieneu_virtual_worker_count() == 6  # cpu - 2 ceiling

    # Env var still wins over the UI setting.
    monkeypatch.setattr(dub_helpers, "load_tts_worker_setting", lambda: 3)
    monkeypatch.setenv("VIENEU_VIRTUAL_WORKERS", "5")
    assert dub_helpers._vieneu_virtual_worker_count() == 5


def test_make_shared_engine_clones():
    class DummyEngine:
        def __init__(self):
            self.sess_pre = "sess_pre"
            self.sess_dec = "sess_dec"
            self.sess_ac = "sess_ac"
            self.sess_codec_dec = "sess_codec_dec"
            self._sess_codec_enc = None
            self._codec_enc_path = "dummy_path"
            self._lock = "base_lock"

    base = DummyEngine()
    clones = dub_helpers._make_shared_engine_clones(base, 3)

    assert len(clones) == 3
    for c in clones:
        # Check sessions are shared (identity or equality)
        assert c.sess_pre is base.sess_pre
        assert c.sess_dec is base.sess_dec
        assert c.sess_ac is base.sess_ac
        assert c.sess_codec_dec is base.sess_codec_dec
        # Check lock is unique and unique from base
        assert c._lock is not base._lock
        # Check that lock is an RLock
        import threading
        assert isinstance(c._lock, type(threading.RLock()))

    # Check hasattr guard
    del base.sess_pre
    clones_fail = dub_helpers._make_shared_engine_clones(base, 3)
    assert clones_fail == []


def test_realign_segments_by_punctuation():
    segments = [
        {"start": 0.0, "end": 4.0, "text": "Hello, welcome to this course. Today we will"},
        {"start": 4.0, "end": 8.0, "text": "learn python programming. It is very fun. Next, we will"},
        {"start": 8.0, "end": 12.0, "text": "dive into some advanced topics like classes and objects."}
    ]
    translations = [
        "Xin chào, chào mừng đến khóa học. Hôm nay chúng ta sẽ",
        "học lập trình python. Nó rất là vui. Tiếp theo chúng ta sẽ",
        "tìm hiểu một số chủ đề nâng cao như lớp và đối tượng."
    ]

    new_segs, new_trans = dub_helpers.realign_segments_by_punctuation(
        segments, translations, min_chars=30, max_chars=100
    )

    # Validate that translations are realigned and split correctly
    assert len(new_segs) == 2
    assert len(new_trans) == 2

    # Segment 1 should end with "Nó rất là vui."
    assert new_trans[0] == "Xin chào, chào mừng đến khóa học. Hôm nay chúng ta sẽ học lập trình python. Nó rất là vui."
    # Segment 2 should start with "Tiếp theo chúng ta sẽ"
    assert new_trans[1] == "Tiếp theo chúng ta sẽ tìm hiểu một số chủ đề nâng cao như lớp và đối tượng."

    # Validate timestamps
    assert new_segs[0]["start"] == 0.0
    assert abs(new_segs[0]["end"] - 6.5) < 0.2  # Expected split is around 6.5s
    assert abs(new_segs[1]["start"] - 6.5) < 0.2
    assert new_segs[1]["end"] == 12.0

    # Validate English word-level alignment to prevent split words
    assert "very fun" in new_segs[0]["text"]
    assert "Next," in new_segs[1]["text"]


# ── realign_segments_by_punctuation: packed_from preservation ─────────────

def test_realign_segments_by_punctuation_no_packed_from_when_segments_prepack_omitted():
    segments = [
        {"start": 0.0, "end": 4.0, "text": "Hello, welcome to this course. Today we will"},
        {"start": 4.0, "end": 8.0, "text": "learn python programming. It is very fun. Next, we will"},
        {"start": 8.0, "end": 12.0, "text": "dive into some advanced topics like classes and objects."}
    ]
    translations = [
        "Xin chào, chào mừng đến khóa học. Hôm nay chúng ta sẽ",
        "học lập trình python. Nó rất là vui. Tiếp theo chúng ta sẽ",
        "tìm hiểu một số chủ đề nâng cao như lớp và đối tượng."
    ]
    new_segs, _ = dub_helpers.realign_segments_by_punctuation(
        segments, translations, min_chars=30, max_chars=100
    )
    assert all("packed_from" not in seg for seg in new_segs)


def test_realign_segments_by_punctuation_computes_packed_from_from_prepack_overlap():
    segments = [
        {"start": 0.0, "end": 2.0, "text": "Hello there"},
        {"start": 2.0, "end": 4.0, "text": "Welcome back"},
    ]
    translations = ["Xin chao cac ban.", "Chung ta bat dau nhe."]
    segments_prepack = [
        {"start": 0.0, "end": 1.0, "text": "Hello"},
        {"start": 1.0, "end": 2.0, "text": "there"},
        {"start": 2.0, "end": 3.0, "text": "Welcome"},
        {"start": 3.0, "end": 4.0, "text": "back"},
    ]
    new_segs, new_trans = dub_helpers.realign_segments_by_punctuation(
        segments, translations, min_chars=5, max_chars=100, segments_prepack=segments_prepack
    )
    assert len(new_segs) == 2
    assert new_segs[0]["packed_from"] == [0, 1]
    assert new_segs[1]["packed_from"] == [2, 3]


def test_realign_segments_by_punctuation_recomputes_packed_from_when_boundary_shifts():
    """The punctuation-driven split can land in the MIDDLE of what was
    originally a different prepack segment's time window — packed_from must
    reflect the actual time overlap against segments_prepack, not any prior
    packed_from the input segment happened to carry."""
    segments = [{"start": 0.0, "end": 3.0, "text": "Hello there friend Goodbye"}]
    translations = ["Xin chao ban hien. Tam biet."]
    segments_prepack = [
        {"start": 0.0, "end": 1.0, "text": "Hello"},
        {"start": 1.0, "end": 2.0, "text": "there friend"},
        {"start": 2.0, "end": 3.0, "text": "Goodbye"},
    ]
    new_segs, new_trans = dub_helpers.realign_segments_by_punctuation(
        segments, translations, min_chars=5, max_chars=100, segments_prepack=segments_prepack
    )
    assert len(new_segs) == 2
    assert new_trans[0] == "Xin chao ban hien."
    assert new_trans[1] == "Tam biet."
    # Split lands inside prepack segment 1's window (1.0-2.0) — both output
    # segments overlap it, so index 1 legitimately appears in BOTH lists.
    assert 1.0 < new_segs[0]["end"] < 2.0
    assert new_segs[0]["packed_from"] == [0, 1]
    assert new_segs[1]["packed_from"] == [1, 2]


def test_packed_from_by_time_overlap_direct():
    segments_prepack = [
        {"start": 0.0, "end": 1.0},
        {"start": 1.0, "end": 2.0},
        {"start": 2.0, "end": 3.0},
    ]
    assert dub_helpers._packed_from_by_time_overlap(0.5, 1.5, segments_prepack) == [0, 1]
    # No strict overlap (zero-width query sitting exactly on a boundary) —
    # falls back to nearest-by-midpoint rather than returning nothing.
    assert dub_helpers._packed_from_by_time_overlap(1.0, 1.0, segments_prepack[:2]) == [0]


def test_realign_ascii_ellipsis_splits_after_last_dot():
    """ASCII '...' is already handled correctly today because '.' is already
    a member of PUNCT_CHARS and the backward scan is character-by-character —
    this locks in that behavior rather than changing any code."""
    segments = [
        {"start": 0.0, "end": 2.0, "text": "This is a test"},
        {"start": 2.0, "end": 4.0, "text": "and more words"},
    ]
    translations = ["Day la mot cau hoi kho...", "Chung ta cung suy nghi nhe."]
    new_segs, new_trans = dub_helpers.realign_segments_by_punctuation(
        segments, translations, min_chars=5, max_chars=100
    )
    assert len(new_trans) == 2
    assert new_trans[0] == "Day la mot cau hoi kho..."
    assert new_trans[1] == "Chung ta cung suy nghi nhe."


# ── Target-band scoring (strong punctuation, target distance, tempo, tail) ─

def test_realign_prefers_strong_punctuation_over_closer_comma():
    """A period farther from the ~6s target should still beat a comma that's
    closer to it — strong-punctuation bonus outweighs the distance penalty."""
    text = ("a" * 49) + "," + ("b" * 9) + "." + ("c" * 40)
    assert len(text) == 100
    segments = [{"start": 0.0, "end": 12.0, "text": "filler english words here"}]
    translations = [text]
    new_segs, new_trans = dub_helpers.realign_segments_by_punctuation(
        segments, translations, min_chars=40, max_chars=200, max_ms=15000,
        target_ms=6000.0,
    )
    assert len(new_segs) == 2
    # Split lands at the period (char idx 59 → boundary 7.2s), not the comma
    # (char idx 49 → boundary 6.0s) even though the comma sits exactly on
    # the target.
    assert new_trans[0].endswith(".")
    assert abs(new_segs[0]["end"] - 7.2) < 0.15


def test_realign_rich_comma_island_stays_within_target_band():
    """A long island rich in commas should be cut into several cues that all
    end at punctuation and cluster around the target duration, instead of one
    (or a few) cues maxed out at the old 12s/240-char ceiling."""
    unit = "day la mot cau vi du, co dau phay o giua, va no ket thuc bang dau cham ro rang. "
    text_each = unit * 3
    segments = [
        {"start": 0.0, "end": 10.0, "text": "segment one english filler text"},
        {"start": 10.0, "end": 20.0, "text": "segment two english filler text"},
        {"start": 20.0, "end": 30.0, "text": "segment three english filler text"},
    ]
    translations = [text_each, text_each, text_each]
    new_segs, new_trans = dub_helpers.realign_segments_by_punctuation(
        segments, translations, min_chars=40, max_chars=200, max_ms=12000,
        target_ms=6000.0,
    )
    assert len(new_segs) >= 3
    for seg, trans in zip(new_segs, new_trans):
        dur = seg["end"] - seg["start"]
        assert dur <= 9.5, f"cue too long: {dur}s ({trans!r})"
        assert trans.rstrip()[-1] in ".!?…,;:"


def test_realign_avoids_orphan_tail_without_punctuation():
    """A split that's exactly on the target time is skipped when it would
    leave a short tail with NO further punctuation — an earlier split that's
    farther from the target but leaves a tail containing later punctuation
    is preferred instead."""
    text = ("a" * 50) + "," + ("b" * 5) + "," + ("c" * 3)
    assert len(text) == 60
    comma1_idx, comma2_idx = 50, 56
    target_s = 6.0
    # Choose island duration so comma2's boundary lands exactly ON target
    # (the naive winner by distance alone), while comma1's boundary sits a
    # bit earlier — isolates the tail-orphan penalty as the deciding factor.
    boundary_frac_2 = (comma2_idx + 1) / len(text)
    duration = target_s / boundary_frac_2
    segments = [{"start": 0.0, "end": duration, "text": "filler english text here now"}]
    translations = [text]
    new_segs, new_trans = dub_helpers.realign_segments_by_punctuation(
        segments, translations, min_chars=20, max_chars=200,
        max_ms=int(duration * 1000) + 1000, target_ms=target_s * 1000.0,
    )
    assert len(new_segs) == 2
    boundary_1 = duration * (comma1_idx + 1) / len(text)
    assert abs(new_segs[0]["end"] - boundary_1) < 0.1


def test_realign_prefers_earlier_split_under_tempo_pressure():
    """A farther split closer to the target duration is skipped when reaching
    it would sweep in a dense segment (short video time, long VI text) that
    pushes estimated speech time far past the slot — the earlier, lower-
    pressure split wins even though it's farther from the target and only
    has a weak (comma) boundary."""
    text1 = ("x" * 19) + ","                 # light: 3s of video, 20 chars
    text2 = ("y" * 79) + "." + "z"           # dense: 1s of video, 81 chars
    segments = [
        {"start": 0.0, "end": 3.0, "text": "light segment english words"},
        {"start": 3.0, "end": 4.0, "text": "dense segment english words"},
    ]
    translations = [text1, text2]
    new_segs, new_trans = dub_helpers.realign_segments_by_punctuation(
        segments, translations, min_chars=5, max_chars=200, max_ms=12000,
        target_ms=6000.0,
    )
    assert new_trans[0].rstrip().endswith(",")
    assert abs(new_segs[0]["end"] - 3.0) < 0.2


# ── borrow_punctuation_boundary_from_next (streaming lookahead-borrow) ─────

def test_borrow_punctuation_boundary_from_next_extends_into_following_text():
    seg = {"start": 0.0, "end": 2.0, "text": "no punctuation here"}
    next_seg = {"start": 2.0, "end": 4.0, "text": "next segment words continue"}
    text = "khong co dau cham nao ca"
    next_text = "vi du nay ket thuc roi. con lai la phan tiep theo"

    new_seg, new_text, new_next_seg, new_next_text = dub_helpers.borrow_punctuation_boundary_from_next(
        seg, text, next_seg, next_text, min_chars=5, max_chars=100
    )
    assert new_text == "khong co dau cham nao ca vi du nay ket thuc roi."
    assert new_next_text == "con lai la phan tiep theo"
    # No characters lost or duplicated across the pair.
    assert new_text + " " + new_next_text == text + " " + next_text
    assert new_seg["end"] == new_next_seg["start"]
    assert 0.0 < new_seg["end"] < 4.0


def test_borrow_punctuation_boundary_from_next_noop_when_already_terminated():
    seg = {"start": 0.0, "end": 2.0, "text": "no punctuation here"}
    next_seg = {"start": 2.0, "end": 4.0, "text": "next segment words continue"}
    next_text = "vi du nay ket thuc roi. con lai la phan tiep theo"
    result = dub_helpers.borrow_punctuation_boundary_from_next(
        seg, "da xong roi.", next_seg, next_text
    )
    assert result == (seg, "da xong roi.", next_seg, next_text)


def test_borrow_punctuation_boundary_from_next_noop_when_no_next_segment():
    seg = {"start": 0.0, "end": 2.0, "text": "no punctuation here"}
    text = "khong co dau cham nao ca"
    result = dub_helpers.borrow_punctuation_boundary_from_next(seg, text, None, None)
    assert result == (seg, text, None, None)


def test_borrow_punctuation_boundary_from_next_noop_on_rare_full_merge_collapse():
    """When both texts are short enough that _realign_island would collapse
    them into a single output segment, fall back to unchanged passthrough
    rather than erroring or silently dropping a segment."""
    short_seg = {"start": 0.0, "end": 0.5, "text": "hi"}
    short_next = {"start": 0.5, "end": 1.0, "text": "there"}
    result = dub_helpers.borrow_punctuation_boundary_from_next(
        short_seg, "hi", short_next, "there", min_chars=1, max_chars=100
    )
    assert result == (short_seg, "hi", short_next, "there")


# ── New config flags (PUNCT_REALIGN_*) ─────────────────────────────────────

def test_is_batch_punct_realign_enabled_default_on_and_toggle(monkeypatch):
    monkeypatch.delenv("PUNCT_REALIGN_BATCH", raising=False)
    assert dub_helpers.is_batch_punct_realign_enabled() is True
    monkeypatch.setenv("PUNCT_REALIGN_BATCH", "0")
    assert dub_helpers.is_batch_punct_realign_enabled() is False
    monkeypatch.setenv("PUNCT_REALIGN_BATCH", "1")
    assert dub_helpers.is_batch_punct_realign_enabled() is True


def test_is_live_sync_punct_realign_enabled_default_on_and_toggle(monkeypatch):
    monkeypatch.delenv("PUNCT_REALIGN_LIVE_SYNC", raising=False)
    assert dub_helpers.is_live_sync_punct_realign_enabled() is True
    monkeypatch.setenv("PUNCT_REALIGN_LIVE_SYNC", "0")
    assert dub_helpers.is_live_sync_punct_realign_enabled() is False
    monkeypatch.setenv("PUNCT_REALIGN_LIVE_SYNC", "1")
    assert dub_helpers.is_live_sync_punct_realign_enabled() is True


def test_is_streaming_punct_realign_enabled_default_on_and_toggle(monkeypatch):
    monkeypatch.delenv("PUNCT_REALIGN_STREAMING", raising=False)
    assert dub_helpers.is_streaming_punct_realign_enabled() is True
    monkeypatch.setenv("PUNCT_REALIGN_STREAMING", "0")
    assert dub_helpers.is_streaming_punct_realign_enabled() is False
    monkeypatch.setenv("PUNCT_REALIGN_STREAMING", "1")
    assert dub_helpers.is_streaming_punct_realign_enabled() is True


# ---------------------------------------------------------------------------
# parse_manual_transcript_md
# ---------------------------------------------------------------------------

def test_parse_manual_transcript_md_basic_alternating_cues(tmp_path):
    p = tmp_path / "transcript.md"
    p.write_text(
        "0:00\nFirst line spoken here.\n0:05\nSecond line continues.\n0:12\nThird and final line.\n",
        encoding="utf-8",
    )
    segments = dub_helpers.parse_manual_transcript_md(str(p))
    assert [s["text"] for s in segments] == [
        "First line spoken here.",
        "Second line continues.",
        "Third and final line.",
    ]
    assert segments[0]["start"] == 0.0
    assert segments[0]["end"] == 5.0
    assert segments[1]["start"] == 5.0
    assert segments[1]["end"] == 12.0
    # Last cue has no following timestamp — end is estimated, not 12.0.
    assert segments[2]["start"] == 12.0
    assert segments[2]["end"] > 12.0


def test_parse_manual_transcript_md_drops_stray_chapter_heading(tmp_path):
    """A second text line in a row with no intervening timestamp is a
    YouTube chapter title, not spoken content — it must be dropped, not
    merged into either neighboring cue."""
    p = tmp_path / "transcript.md"
    p.write_text(
        "0:00\nIntro line before the chapter.\nChapter Title Heading\n0:10\nLine after the chapter starts.\n",
        encoding="utf-8",
    )
    segments = dub_helpers.parse_manual_transcript_md(str(p))
    assert [s["text"] for s in segments] == [
        "Intro line before the chapter.",
        "Line after the chapter starts.",
    ]
    assert "Chapter Title Heading" not in [s["text"] for s in segments]
    assert segments[1]["start"] == 10.0


def test_parse_manual_transcript_md_supports_hours_minutes_seconds(tmp_path):
    p = tmp_path / "transcript.md"
    p.write_text("1:02:03\nLong video cue near the end.\n", encoding="utf-8")
    segments = dub_helpers.parse_manual_transcript_md(str(p))
    assert segments[0]["start"] == 3723.0  # 1*3600 + 2*60 + 3


def test_parse_manual_transcript_md_ignores_leading_title_before_first_timestamp(tmp_path):
    p = tmp_path / "transcript.md"
    p.write_text("Video Title Copied Along With Transcript\n0:00\nActual first spoken line.\n", encoding="utf-8")
    segments = dub_helpers.parse_manual_transcript_md(str(p))
    assert len(segments) == 1
    assert segments[0]["text"] == "Actual first spoken line."


def test_parse_manual_transcript_md_empty_file_returns_no_segments(tmp_path):
    p = tmp_path / "transcript.md"
    p.write_text("", encoding="utf-8")
    assert dub_helpers.parse_manual_transcript_md(str(p)) == []


def test_parse_manual_transcript_md_round_trips_through_write_source_vtt(tmp_path):
    """The whole point of matching parse_subtitle_file's shape: segments
    parsed here must survive write_source_vtt -> parse_subtitle_file."""
    src = tmp_path / "transcript.md"
    src.write_text("0:00\nHello world.\n0:03\nGoodbye now.\n", encoding="utf-8")
    segments = dub_helpers.parse_manual_transcript_md(str(src))

    vtt_path = tmp_path / "roundtrip.vtt"
    dub_helpers.write_source_vtt(segments, str(vtt_path))
    reparsed = dub_helpers.parse_subtitle_file(str(vtt_path))

    assert [s["text"] for s in reparsed] == ["Hello world.", "Goodbye now."]
    assert reparsed[0]["start"] == pytest.approx(0.0)
    assert reparsed[0]["end"] == pytest.approx(3.0)


