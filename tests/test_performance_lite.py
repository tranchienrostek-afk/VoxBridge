"""Unit tests for app.performance_lite (Phase 2: single-voice dynamics)."""

import numpy as np
import pytest

from app import performance_lite, prosody
from app.performance_lite import CueDynamics, analyze_cue_dynamics, build_single_voice_plan


def _tone(freq: float, duration_s: float, sr: int, amplitude: float) -> np.ndarray:
    t = np.arange(int(sr * duration_s)) / sr
    return (amplitude * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def _make_ctx(chunks: list[np.ndarray], sr: int = 24000) -> prosody.ProsodyContext:
    audio = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
    return prosody.ProsodyContext(en=audio, sr=sr, ref_dbfs=-20.0, cfg=prosody.ProsodyConfig.from_env())


def _segments(n: int, dur_s: float = 0.4, gap_s: float = 0.1, text: str = "hello there") -> list[dict]:
    segs = []
    t = 0.0
    for i in range(n):
        segs.append({"start": t, "end": t + dur_s, "text": text})
        t += dur_s + gap_s
    return segs


# ---- _smooth ----

def test_smooth_returns_empty_for_empty():
    assert performance_lite._smooth([]) == []


def test_smooth_suppresses_single_spike():
    values = [0.2, 0.2, 0.2, 0.9, 0.2, 0.2, 0.2]
    smoothed = performance_lite._smooth(values, window=5)

    spike_idx = 3
    assert smoothed[spike_idx] < 0.9
    assert smoothed[spike_idx] > 0.2


# ---- analyze_cue_dynamics ----

def test_analyze_cue_dynamics_empty_segments_returns_empty():
    ctx = _make_ctx([_tone(150.0, 1.0, 24000, 0.3)])
    assert analyze_cue_dynamics(ctx, []) == []


def test_analyze_cue_dynamics_returns_one_per_segment_in_order():
    sr = 24000
    chunks = []
    for amp in (0.05, 0.1, 0.2, 0.3, 0.4):
        chunks.append(_tone(150.0, 0.4, sr, amp))
        chunks.append(np.zeros(int(sr * 0.1), dtype=np.float32))
    ctx = _make_ctx(chunks, sr)
    segments = _segments(5)

    dynamics = analyze_cue_dynamics(ctx, segments)

    assert len(dynamics) == 5
    assert [d.idx for d in dynamics] == [0, 1, 2, 3, 4]
    assert all(isinstance(d, CueDynamics) for d in dynamics)
    assert all(0.0 <= d.intensity <= 1.0 for d in dynamics)


def test_analyze_cue_dynamics_trends_up_with_loudness(monkeypatch):
    monkeypatch.delenv("TTS_DYNAMICS_EXPRESSIVE", raising=False)
    sr = 24000
    amps = [0.02, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6]
    chunks = []
    for amp in amps:
        chunks.append(_tone(150.0, 0.4, sr, amp))
        chunks.append(np.zeros(int(sr * 0.1), dtype=np.float32))
    ctx = _make_ctx(chunks, sr)
    segments = _segments(len(amps))

    dynamics = analyze_cue_dynamics(ctx, segments)

    first_half = np.mean([d.intensity for d in dynamics[:3]])
    second_half = np.mean([d.intensity for d in dynamics[-3:]])
    assert second_half > first_half


def test_analyze_cue_dynamics_label_natural_by_default_even_when_loud(monkeypatch):
    monkeypatch.delenv("TTS_DYNAMICS_EXPRESSIVE", raising=False)
    sr = 24000
    chunks = []
    for _ in range(6):
        chunks.append(_tone(150.0, 0.4, sr, 0.9))  # uniformly very loud
        chunks.append(np.zeros(int(sr * 0.1), dtype=np.float32))
    ctx = _make_ctx(chunks, sr)
    segments = _segments(6)

    dynamics = analyze_cue_dynamics(ctx, segments)

    # Even at high intensity, "expressive" must stay opt-in.
    assert all(d.label == "natural" for d in dynamics)


def test_analyze_cue_dynamics_label_expressive_when_flag_set_and_loud(monkeypatch):
    monkeypatch.setenv("TTS_DYNAMICS_EXPRESSIVE", "1")
    sr = 24000
    chunks = []
    for _ in range(6):
        chunks.append(_tone(150.0, 0.4, sr, 0.9))
        chunks.append(np.zeros(int(sr * 0.1), dtype=np.float32))
    ctx = _make_ctx(chunks, sr)
    segments = _segments(6)

    dynamics = analyze_cue_dynamics(ctx, segments)

    assert any(d.label == "expressive" for d in dynamics)


def test_analyze_cue_dynamics_handles_silence_without_crashing():
    sr = 24000
    ctx = _make_ctx([np.zeros(int(sr * 2.0), dtype=np.float32)], sr)
    segments = _segments(3)

    dynamics = analyze_cue_dynamics(ctx, segments)

    assert len(dynamics) == 3
    assert all(d.f0_median_hz is None for d in dynamics)
    assert all(0.0 <= d.intensity <= 1.0 for d in dynamics)


# ---- build_single_voice_plan ----

def _fake_dynamics(n: int) -> list[CueDynamics]:
    return [
        CueDynamics(
            idx=i, rms_dbfs=-20.0, loudness_pct=0.5, f0_median_hz=150.0,
            f0_slope=0.0, rate_cps=10.0, intensity=0.3 + 0.1 * i, label="natural",
        )
        for i in range(n)
    ]


def test_build_single_voice_plan_shares_single_voice_name():
    dynamics = _fake_dynamics(4)
    plan = build_single_voice_plan(dynamics, "Gia Bảo")

    assert len(plan.directives) == 4
    assert all(d.voice_name == "Gia Bảo" for d in plan.directives.values())


def test_build_single_voice_plan_never_shifts_pitch():
    dynamics = _fake_dynamics(3)
    plan = build_single_voice_plan(dynamics, "Ngọc Linh")

    assert all(d.pitch_shift_semitones == 0.0 for d in plan.directives.values())


def test_build_single_voice_plan_clone_mode_keeps_voice_name_none():
    dynamics = _fake_dynamics(2)
    plan = build_single_voice_plan(dynamics, None)

    assert all(d.voice_name is None for d in plan.directives.values())


def test_build_single_voice_plan_carries_intensity_and_label():
    dynamics = _fake_dynamics(2)
    plan = build_single_voice_plan(dynamics, "Gia Bảo")

    d0 = plan.directive_for(0)
    assert d0.intensity == pytest.approx(0.3)
    assert d0.emotion == "natural"
