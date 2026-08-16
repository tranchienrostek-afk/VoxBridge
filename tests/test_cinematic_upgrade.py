import os
import numpy as np
import pytest
from unittest.mock import MagicMock, patch
from app.dub_helpers import score_take_audio, is_cinematic_quality_enabled
from app.prosody import precompute_segment_gains, ProsodyContext, ProsodyConfig
from app.dubbing import _should_retake_weak_cues

def test_score_take_audio_clipping_and_errors(tmp_path):
    wav_path = tmp_path / "test_take.wav"
    
    # 1. Create a mock WAV file with soundfile
    import soundfile as sf
    sr = 22050
    # Clean sine wave
    t = np.arange(int(sr * 0.5)) / sr
    clean_data = 0.5 * np.sin(2 * np.pi * 440 * t)
    sf.write(str(wav_path), clean_data.astype(np.float32), sr, subtype="PCM_16")
    
    # Mock context
    ctx = MagicMock()
    ctx.sr = sr
    en_slice = clean_data
    
    fit = {"applied_tempo": 1.0}
    
    # Test clean audio score
    score_clean = score_take_audio(fit, str(wav_path), en_slice, ctx)
    assert 0.0 <= score_clean <= 1.0
    
    # 2. Test clipping audio score
    clipped_data = clean_data.copy()
    clipped_data[100:200] = 1.0 # Simulate clipping
    clipped_data[300:400] = -1.0
    sf.write(str(wav_path), clipped_data.astype(np.float32), sr, subtype="PCM_16")
    
    score_clipped = score_take_audio(fit, str(wav_path), en_slice, ctx)
    assert score_clipped < score_clean

    # 3. Test duration error score
    # Overwrite wav file back to clean_data to isolate the duration variable
    sf.write(str(wav_path), clean_data.astype(np.float32), sr, subtype="PCM_16")
    short_en_slice = clean_data[:int(sr * 0.2)] # Much shorter original duration
    score_dur_error = score_take_audio(fit, str(wav_path), short_en_slice, ctx)
    assert score_dur_error < score_clean


def test_precompute_segment_gains(monkeypatch):
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    
    cfg = ProsodyConfig(enabled=True, do_loudness=True, do_energy=False, align_onset=False)
    ctx = ProsodyContext(
        en=np.zeros(24000 * 5, dtype=np.float32),
        sr=24000,
        ref_dbfs=-20.0,
        cfg=cfg
    )
    
    # Mock slice_segment and dbfs
    with patch("app.prosody.slice_segment") as mock_slice, \
         patch("app.prosody.dbfs") as mock_dbfs, \
         patch("app.dub_helpers.is_cinematic_quality_enabled", return_value=True):
        
        mock_slice.return_value = np.zeros(24000, dtype=np.float32)
        # Mock segments: segment 0 has -15dBFS, segment 1 has -25dBFS
        mock_dbfs.side_effect = [-15.0, -25.0]
        
        segments = [
            {"start": 0.0, "end": 1.0},
            {"start": 1.0, "end": 2.0}
        ]
        
        precompute_segment_gains(ctx, segments)
        
        assert hasattr(ctx, "segment_gains")
        assert len(ctx.segment_gains) == 2
        # Check that gains are precomputed
        assert 0 in ctx.segment_gains
        assert 1 in ctx.segment_gains


def test_should_retake_weak_cues_cinematic_default(monkeypatch):
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    monkeypatch.setenv("SINGLE_VOICE_LOCK", "1")
    monkeypatch.delenv("TTS_RETAKE", raising=False)
    monkeypatch.delenv("MULTITAKE", raising=False)
    
    assert _should_retake_weak_cues() is True

    # Override with TTS_RETAKE=0
    monkeypatch.setenv("TTS_RETAKE", "0")
    assert _should_retake_weak_cues() is False


@pytest.mark.asyncio
async def test_retake_weak_cues_with_prosody_ctx_real_audio(monkeypatch, tmp_path):
    from app import dubbing
    from app.prosody import ProsodyContext, ProsodyConfig
    import soundfile as sf
    
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    monkeypatch.delenv("MULTITAKE", raising=False)
    monkeypatch.delenv("TTS_RETAKE", raising=False)
    monkeypatch.delenv("SINGLE_VOICE_LOCK", raising=False)
    
    sr = 24000
    t = np.arange(int(sr * 1.0)) / sr
    sine_wave = 0.5 * np.sin(2 * np.pi * 440 * t)
    
    orig_wav_path = tmp_path / "temp_original_audio.wav"
    sf.write(str(orig_wav_path), sine_wave.astype(np.float32), sr, subtype="PCM_16")
    
    take0_path = tmp_path / "take0.wav"
    # Take 0 is bad: clipped
    clipped_wave = sine_wave.copy()
    clipped_wave[100:200] = 1.0
    sf.write(str(take0_path), clipped_wave.astype(np.float32), sr, subtype="PCM_16")
    
    take1_path = tmp_path / "take1_conv.wav"
    # Take 1 is good: clean
    sf.write(str(take1_path), sine_wave.astype(np.float32), sr, subtype="PCM_16")
    
    cfg = ProsodyConfig(enabled=True, do_loudness=True, do_energy=True, align_onset=False)
    prosody_ctx = ProsodyContext(
        en=sine_wave,
        sr=sr,
        ref_dbfs=-20.0,
        cfg=cfg
    )
    
    # Results (fit0 is weak to trigger retake)
    fit0 = {"applied_tempo": 1.4, "exceeded_cap": True}
    fit1 = {"applied_tempo": 1.0, "exceeded_cap": False}
    
    results = [
        (0, 1000, str(take0_path), 0.0, fit0)
    ]
    
    segments = [
        {"start": 0.0, "end": 1.0, "text": "test"}
    ]
    
    translations = ["test"]
    
    # Mock synthesize_and_fit to return take 1
    async def fake_synthesize_and_fit(i, seg, vi_text, *args, take_id=0, **kwargs):
        return (0, 1000, str(take1_path), 0.0, fit1)
        
    monkeypatch.setattr(dubbing, "synthesize_and_fit", fake_synthesize_and_fit)
    
    # Run retake_weak_cues
    out = await dubbing._retake_weak_cues(
        results,
        segments,
        translations,
        ffmpeg_exe="ffmpeg",
        work_dir=str(tmp_path),
        engine="vieneu",
        prosody_ctx=prosody_ctx,
        max_tempo=1.5,
        score_threshold=0.99, # Force retake since threshold is high
    )
    
    # Verify that take1 replaced take0
    assert out[0][2] == str(take1_path)
