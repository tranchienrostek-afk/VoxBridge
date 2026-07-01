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

    assert dub_helpers._vieneu_worker_count() == 3


def test_worker_count_cinematic_requires_explicit_autoscale(monkeypatch):
    monkeypatch.delenv("VIENEU_WORKERS", raising=False)
    monkeypatch.delenv("VIENEU_AUTOSCALE", raising=False)
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    monkeypatch.setattr(dub_helpers.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(dub_helpers, "_total_memory_gb", lambda: 32.0)
    monkeypatch.setattr(dub_helpers, "_memory_headroom_gb", lambda: 12.0)

    assert dub_helpers._vieneu_worker_count() == 1


def test_worker_count_autoscale_requires_memory_headroom(monkeypatch):
    monkeypatch.delenv("VIENEU_WORKERS", raising=False)
    monkeypatch.setenv("VIENEU_AUTOSCALE", "1")
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    monkeypatch.setattr(dub_helpers.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(dub_helpers, "_total_memory_gb", lambda: 32.0)
    monkeypatch.setattr(dub_helpers, "_memory_headroom_gb", lambda: 3.0)

    assert dub_helpers._vieneu_worker_count() == 1


def test_worker_count_cinematic_stays_safe_on_low_memory(monkeypatch):
    monkeypatch.delenv("VIENEU_WORKERS", raising=False)
    monkeypatch.setenv("VIENEU_AUTOSCALE", "1")
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    monkeypatch.setattr(dub_helpers.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(dub_helpers, "_total_memory_gb", lambda: 8.0)
    monkeypatch.setattr(dub_helpers, "_memory_headroom_gb", lambda: 12.0)

    assert dub_helpers._vieneu_worker_count() == 1


def test_worker_count_env_override_still_wins(monkeypatch):
    monkeypatch.setenv("VIENEU_WORKERS", "2")
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")

    assert dub_helpers._vieneu_worker_count() == 2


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
        lambda temp_path, orig_dur, ffmpeg_exe, max_tempo, rate, segment, ctx, voice_directive=None: (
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


@pytest.mark.asyncio
async def test_synthesize_tts_parallel_auto_translate_populates_translations_out(monkeypatch):
    """translations_out list phải được điền VI text khi auto_translate=True."""
    from app import dubbing

    def mock_translate(translator, text):
        return f"VI:{text}"

    monkeypatch.setattr(dubbing, "translate_text_google", mock_translate)

    async def mock_synth_and_fit(idx, seg, vi_text, ffmpeg_exe, work_dir,
                                  stretch_sem, engine, prosody_ctx, max_tempo,
                                  voice_directive=None, voice_name=None):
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
async def test_synthesize_tts_parallel_non_auto_does_not_touch_translations_out(monkeypatch):
    """translations_out không bị thay đổi khi auto_translate=False."""
    from app import dubbing

    async def mock_synth_and_fit(idx, seg, vi_text, ffmpeg_exe, work_dir,
                                  stretch_sem, engine, prosody_ctx, max_tempo,
                                  voice_directive=None, voice_name=None):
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
                                  voice_directive=None, voice_name=None):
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
                                  voice_directive=None, voice_name=None):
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
