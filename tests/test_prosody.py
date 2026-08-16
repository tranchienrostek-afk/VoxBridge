"""Unit tests for the new F0 / spectral-profile DSP helpers in app.prosody."""

import numpy as np
import pytest

from app import prosody
from app.voice_models import VoiceDirective


def _sine(freq: float, duration_s: float, sr: int = 24000, amplitude: float = 0.5) -> np.ndarray:
    t = np.arange(int(sr * duration_s)) / sr
    return (amplitude * np.sin(2 * np.pi * freq * t)).astype(np.float64)


# ---- estimate_f0_median ----

def test_estimate_f0_median_detects_known_pitch():
    sr = 24000
    signal = _sine(150.0, 0.6, sr=sr)

    f0 = prosody.estimate_f0_median(signal, sr)

    assert f0 is not None
    assert abs(f0 - 150.0) < 10.0


def test_estimate_f0_median_detects_higher_pitch():
    sr = 24000
    signal = _sine(220.0, 0.6, sr=sr)

    f0 = prosody.estimate_f0_median(signal, sr)

    assert f0 is not None
    assert abs(f0 - 220.0) < 15.0


def test_estimate_f0_median_returns_none_for_silence():
    sr = 24000
    signal = np.zeros(int(sr * 0.5), dtype=np.float64)

    assert prosody.estimate_f0_median(signal, sr) is None


def test_estimate_f0_median_returns_none_for_empty():
    assert prosody.estimate_f0_median(np.array([], dtype=np.float64), 24000) is None


def test_estimate_f0_median_returns_none_for_white_noise():
    sr = 24000
    rng = np.random.default_rng(42)
    signal = rng.normal(0.0, 0.3, size=int(sr * 0.5))

    # White noise has no stable periodicity — should not be scored as voiced.
    assert prosody.estimate_f0_median(signal, sr) is None


# ---- spectral_profile_vector ----

def test_spectral_profile_vector_shape_and_finite():
    sr = 24000
    signal = _sine(200.0, 0.3, sr=sr)

    vec = prosody.spectral_profile_vector(signal, sr, n_bands=13)

    assert vec is not None
    assert vec.shape == (13,)
    assert np.all(np.isfinite(vec))


def test_spectral_profile_vector_returns_none_for_short_signal():
    sr = 24000
    signal = _sine(200.0, 0.005, sr=sr)  # well under 256 samples

    assert prosody.spectral_profile_vector(signal, sr) is None


def test_spectral_profile_vector_same_timbre_more_similar_than_different():
    """Two takes of the SAME tone should cosine-match closer than two
    clearly different tones — this is the property voice_consistency relies
    on to flag a timbre/voice change."""
    sr = 24000
    same_a = _sine(200.0, 0.3, sr=sr)
    same_b = _sine(200.0, 0.3, sr=sr, amplitude=0.45)  # slightly different level
    different = _sine(800.0, 0.3, sr=sr)

    vec_a = prosody.spectral_profile_vector(same_a, sr)
    vec_b = prosody.spectral_profile_vector(same_b, sr)
    vec_c = prosody.spectral_profile_vector(different, sr)

    def cosine(u, v):
        return float(np.dot(u, v) / (np.linalg.norm(u) * np.linalg.norm(v)))

    sim_same = cosine(vec_a, vec_b)
    sim_diff = cosine(vec_a, vec_c)

    assert sim_same > sim_diff


# ---- _intensity_scale / apply_segment_prosody intensity scaling (Phase 2) ----

def test_intensity_scale_formula():
    calm = VoiceDirective(turn_idx=0, voice_name="X", intensity=0.0)
    mid = VoiceDirective(turn_idx=0, voice_name="X", intensity=0.5)
    climax = VoiceDirective(turn_idx=0, voice_name="X", intensity=1.0)

    assert prosody._intensity_scale(calm) == pytest.approx(0.5)
    assert prosody._intensity_scale(mid) == pytest.approx(0.75)
    assert prosody._intensity_scale(climax) == pytest.approx(1.0)


def test_apply_segment_prosody_scales_strengths_by_intensity(monkeypatch, tmp_path):
    calls = {}

    monkeypatch.setattr(
        prosody, "transfer_energy_envelope",
        lambda path, env, strength: calls.__setitem__("energy_strength", strength),
    )
    monkeypatch.setattr(
        prosody, "apply_emphasis_peaks",
        lambda path, en_slice, sr, strength: calls.__setitem__("emphasis_strength", strength),
    )

    def fake_loudness(path, en_dbfs, ref_dbfs, loud_strength, max_gain_db):
        calls["max_gain_db"] = max_gain_db
        return 0.0

    monkeypatch.setattr(prosody, "match_loudness", fake_loudness)

    cfg = prosody.ProsodyConfig(energy_strength=0.55, emphasis_strength=0.5, max_gain_db=6.0)
    en = _sine(150.0, 1.0, sr=24000)
    ctx = prosody.ProsodyContext(en=en, sr=24000, ref_dbfs=-20.0, cfg=cfg)
    segment = {"start": 0.0, "end": 1.0}

    climax = VoiceDirective(turn_idx=0, voice_name="X", intensity=1.0)
    prosody.apply_segment_prosody(str(tmp_path / "climax.wav"), segment, ctx, climax)
    assert calls["energy_strength"] == pytest.approx(0.55)
    assert calls["emphasis_strength"] == pytest.approx(0.5)
    assert calls["max_gain_db"] == pytest.approx(6.0)

    calls.clear()
    calm = VoiceDirective(turn_idx=0, voice_name="X", intensity=0.0)
    prosody.apply_segment_prosody(str(tmp_path / "calm.wav"), segment, ctx, calm)
    assert calls["energy_strength"] == pytest.approx(0.55 * 0.5)
    assert calls["emphasis_strength"] == pytest.approx(0.5 * 0.5)
    assert calls["max_gain_db"] == pytest.approx(6.0 * 0.5)


def test_apply_segment_prosody_without_directive_uses_base_strengths(monkeypatch, tmp_path):
    calls = {}
    monkeypatch.setattr(
        prosody, "transfer_energy_envelope",
        lambda path, env, strength: calls.__setitem__("energy_strength", strength),
    )
    monkeypatch.setattr(
        prosody, "match_loudness",
        lambda path, en_dbfs, ref_dbfs, loud_strength, max_gain_db: calls.__setitem__("max_gain_db", max_gain_db) or 0.0,
    )

    cfg = prosody.ProsodyConfig(energy_strength=0.55, emphasis_strength=0.0, max_gain_db=6.0)
    en = _sine(150.0, 1.0, sr=24000)
    ctx = prosody.ProsodyContext(en=en, sr=24000, ref_dbfs=-20.0, cfg=cfg)
    segment = {"start": 0.0, "end": 1.0}

    prosody.apply_segment_prosody(str(tmp_path / "no_directive.wav"), segment, ctx, None)

    assert calls["energy_strength"] == pytest.approx(0.55)
    assert calls["max_gain_db"] == pytest.approx(6.0)
