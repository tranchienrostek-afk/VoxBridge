"""
Stage-level timing instrumentation for the dubbing pipeline.

Collects wall-clock durations for each pipeline stage (extract, transcribe,
translate, TTS, merge, etc.) and persists them as ``timings.json`` inside the
job's work directory.  The file is then copied next to the final output (same
pattern as ``tts_quality_events.jsonl``) so it survives ``cleanup_run_dir``.

Usage inside ``dub_video``::

    timer = StageTimer()
    ...
    timer.mark("audio_extracted")
    ...
    timer.mark("transcribed")
    ...
    timer.add_synth_ms(idx, elapsed_ms)  # per-cue TTS timing
    ...
    timer.persist(work_dir)
"""
from __future__ import annotations

import json
import os
import statistics
import threading
import time
from typing import Any, Optional


class StageTimer:
    """Accumulate wall-clock stage durations throughout a pipeline run.

    Thread-safe: ``add_synth_ms`` can be called concurrently from the TTS
    worker pool without external locking.
    """

    def __init__(self) -> None:
        self._t0 = time.perf_counter()
        self._last_t = self._t0
        self._last_label = "start"
        # Ordered list of (from_label, to_label, elapsed_s) transitions.
        self._stages: list[tuple[str, str, float]] = []
        # Per-cue synthesis wall-clock (milliseconds), keyed by segment index.
        self._synth_ms: dict[int, float] = {}
        self._lock = threading.Lock()
        # Optional video source duration for ratio computation.
        self.video_duration_s: Optional[float] = None

    # ------------------------------------------------------------------
    # Recording
    # ------------------------------------------------------------------

    def mark(self, label: str) -> float:
        """Record a stage transition and return elapsed seconds since last mark.

        Also prints the familiar ``[TIMING]`` line to the console so existing
        log-grepping workflows keep working.
        """
        now = time.perf_counter()
        elapsed = now - self._last_t
        print(
            f"[TIMING] {self._last_label} -> {label}: {elapsed:.1f}s",
            flush=True,
        )
        self._stages.append((self._last_label, label, elapsed))
        self._last_t = now
        self._last_label = label
        return elapsed

    def add_synth_ms(self, idx: int, ms: float) -> None:
        """Record per-cue TTS synthesis time (thread-safe)."""
        with self._lock:
            self._synth_ms[idx] = ms

    def elapsed_total(self) -> float:
        """Wall-clock seconds since construction."""
        return time.perf_counter() - self._t0

    # ------------------------------------------------------------------
    # Serialisation
    # ------------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable summary of all collected timings."""
        total = self.elapsed_total()
        stages: dict[str, float] = {}
        for from_label, to_label, secs in self._stages:
            # Use the destination label as the stage key (e.g. "transcribed").
            stages[to_label] = stages.get(to_label, 0.0) + secs

        with self._lock:
            synth_values = sorted(self._synth_ms.items())

        synth_summary: dict[str, Any] = {}
        if synth_values:
            ms_list = [v for _, v in synth_values]
            synth_summary = {
                "count": len(ms_list),
                "total_ms": round(sum(ms_list), 1),
                "mean_ms": round(statistics.mean(ms_list), 1),
                "median_ms": round(statistics.median(ms_list), 1),
                "p95_ms": round(
                    _percentile(ms_list, 95), 1
                ),
                "per_cue": {str(k): round(v, 1) for k, v in synth_values},
            }

        result: dict[str, Any] = {
            "total_s": round(total, 2),
            "stages": {k: round(v, 2) for k, v in stages.items()},
            "transitions": [
                {"from": f, "to": t, "s": round(s, 2)}
                for f, t, s in self._stages
            ],
            "synth": synth_summary,
        }

        if self.video_duration_s is not None and self.video_duration_s > 0:
            result["video_duration_s"] = round(self.video_duration_s, 2)
            result["ratio_vs_video"] = round(total / self.video_duration_s, 3)

        return result

    def persist(self, work_dir: str) -> str:
        """Write ``timings.json`` into *work_dir* and return the path."""
        path = os.path.join(work_dir, "timings.json")
        data = self.to_dict()
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        print(
            f"[TIMING] persisted {path} "
            f"(total={data['total_s']:.1f}s"
            + (
                f", ratio={data['ratio_vs_video']:.2f}x"
                if "ratio_vs_video" in data
                else ""
            )
            + ")",
            flush=True,
        )
        return path


# ------------------------------------------------------------------
# Standalone helpers (used by main.py for outer-scope markers)
# ------------------------------------------------------------------


def load_timings(work_dir: str) -> Optional[dict]:
    """Load a previously persisted ``timings.json`` (or return *None*)."""
    path = os.path.join(work_dir, "timings.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def summarize_timings(work_dir: str) -> dict[str, Any]:
    """Return a compact summary suitable for ``job.metrics``."""
    data = load_timings(work_dir)
    if not data:
        return {}
    summary: dict[str, Any] = {
        "total_s": data.get("total_s"),
        "ratio_vs_video": data.get("ratio_vs_video"),
    }
    # Top-level stage breakdown (only non-zero stages).
    stages = data.get("stages", {})
    if stages:
        summary["stages"] = stages
    # Synth p50/p95 if present.
    synth = data.get("synth", {})
    if synth:
        summary["synth_count"] = synth.get("count")
        summary["synth_median_ms"] = synth.get("median_ms")
        summary["synth_p95_ms"] = synth.get("p95_ms")
    return {k: v for k, v in summary.items() if v is not None}


# ------------------------------------------------------------------
# Internal
# ------------------------------------------------------------------


def _percentile(sorted_values: list[float], pct: int) -> float:
    """Compute *pct*-th percentile (nearest-rank) without NumPy."""
    if not sorted_values:
        return 0.0
    vals = sorted(sorted_values)
    k = max(0, min(len(vals) - 1, int(len(vals) * pct / 100)))
    return vals[k]
