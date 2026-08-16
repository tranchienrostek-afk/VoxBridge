"""Single-voice performance-lite: derive per-cue dynamics from the ORIGINAL
audio (loudness + pitch) and turn them into a same-voice performance plan.

This is the single-narrator counterpart to ``app.voice_cast.build_performance_plan``
(which only runs for multi-voice ``drama`` casting). Every directive produced
here shares the SAME ``voice_name`` (or ``None`` in clone mode) — only
``temperature`` (via ``emotion``/``intensity``) and prosody strength vary, so
the narrator's climax/calm dynamics track the original speaker WITHOUT ever
changing who the voice sounds like.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

from app import prosody
from app.voice_models import TurnPerformancePlan, VoiceDirective


@dataclass(frozen=True)
class CueDynamics:
    """Per-cue dynamics signal derived from the original (English) audio."""

    idx: int
    rms_dbfs: float
    loudness_pct: float                 # percentile rank within this video, 0..1
    f0_median_hz: Optional[float]
    f0_slope: float                     # signed semitone delta vs the previous voiced cue
    rate_cps: float                     # source-text characters per second
    intensity: float                    # smoothed 0..1 — drives temperature/prosody strength
    label: str                          # "natural" | "expressive"


def _smooth(values: list[float], window: int = 5) -> list[float]:
    """Centered moving average — the anti-flicker guard so a single loud cue
    doesn't swing the performance label on its own (persona flicker)."""
    if not values:
        return []
    arr = np.asarray(values, dtype=np.float64)
    n = len(arr)
    half = window // 2
    out = np.empty(n, dtype=np.float64)
    for i in range(n):
        lo = max(0, i - half)
        hi = min(n, i + half + 1)
        out[i] = float(np.mean(arr[lo:hi]))
    return out.tolist()


def analyze_cue_dynamics(
    ctx: "prosody.ProsodyContext", segments: list[dict],
) -> list[CueDynamics]:
    """Analyze each segment's slice of the ORIGINAL audio for loudness/pitch.

    Cheap, pure-numpy DSP reusing ``ctx.en`` (already loaded — no second file
    read, RAM-safe). Returns one :class:`CueDynamics` per segment, in order.
    """
    if not segments:
        return []

    en = ctx.en
    sr = ctx.sr

    raw_rms: list[float] = []
    raw_f0: list[Optional[float]] = []
    raw_rate: list[float] = []
    for seg in segments:
        start_s = float(seg.get("start", 0.0))
        end_s = float(seg.get("end", start_s))
        try:
            sl = prosody.slice_segment(en, sr, start_s, end_s)
        except Exception:
            sl = np.zeros(0, dtype=np.float32)
        raw_rms.append(prosody.dbfs(sl))
        raw_f0.append(prosody.estimate_f0_median(sl, sr) if len(sl) >= 256 else None)
        dur = max(end_s - start_s, 1e-3)
        text = (seg.get("text") or "").strip()
        raw_rate.append(len(text) / dur)

    finite_rms = [v for v in raw_rms if v > prosody.SILENCE_DBFS]

    def _loud_pct(v: float) -> float:
        if not finite_rms:
            return 0.5
        rank = sum(1 for x in finite_rms if x <= v) / len(finite_rms)
        return float(np.clip(rank, 0.0, 1.0))

    f0_present = [f for f in raw_f0 if f is not None]
    f0_mean = float(np.mean(f0_present)) if f0_present else 0.0
    f0_std = float(np.std(f0_present)) if len(f0_present) > 1 else 0.0

    def _f0_z_norm(f0: Optional[float]) -> float:
        if f0 is None or f0_std < 1e-6:
            return 0.5  # neutral — no measurable pitch variation to score against
        z = float(np.clip((f0 - f0_mean) / f0_std, -2.0, 2.0))
        return float(np.clip((z + 2.0) / 4.0, 0.0, 1.0))

    loudness_pcts = [_loud_pct(v) for v in raw_rms]
    raw_intensity = [
        0.6 * loud_pct + 0.4 * _f0_z_norm(f0)
        for loud_pct, f0 in zip(loudness_pcts, raw_f0)
    ]
    smoothed_intensity = _smooth(raw_intensity)

    expressive_allowed = _dynamics_expressive_allowed()

    dynamics: list[CueDynamics] = []
    prev_f0: Optional[float] = None
    for i in range(len(segments)):
        f0 = raw_f0[i]
        slope = 0.0
        if f0 is not None and prev_f0 is not None and prev_f0 > 0:
            slope = float(12.0 * np.log2(f0 / prev_f0))
        if f0 is not None:
            prev_f0 = f0

        intensity = float(np.clip(smoothed_intensity[i], 0.0, 1.0))
        label = "expressive" if (intensity >= 0.7 and expressive_allowed) else "natural"

        dynamics.append(CueDynamics(
            idx=i,
            rms_dbfs=raw_rms[i],
            loudness_pct=loudness_pcts[i],
            f0_median_hz=f0,
            f0_slope=slope,
            rate_cps=raw_rate[i],
            intensity=intensity,
            label=label,
        ))
    return dynamics


def _dynamics_expressive_allowed() -> bool:
    from app.dub_helpers import tts_dynamics_expressive_enabled
    return tts_dynamics_expressive_enabled()


def build_single_voice_plan(
    dynamics: list["CueDynamics"], voice_name: Optional[str],
) -> TurnPerformancePlan:
    """Build a :class:`TurnPerformancePlan` where every directive shares the
    SAME ``voice_name`` — only ``emotion``/``intensity`` vary per cue.
    ``pitch_shift_semitones`` stays 0.0: dynamics must never touch pitch,
    which is where Vietnamese lexical tone lives.
    """
    directives: dict[int, VoiceDirective] = {}
    for d in dynamics:
        directives[d.idx] = VoiceDirective(
            turn_idx=d.idx,
            voice_name=voice_name,
            emotion=d.label,
            intensity=d.intensity,
            tone="neutral",
            speed_factor=1.0,
            pitch_shift_semitones=0.0,
        )
    return TurnPerformancePlan(directives=directives)
