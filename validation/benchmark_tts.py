#!/usr/bin/env python3
"""Hardware calibration benchmark for VieNeu TTS (Latency Phase 4).

Sweeps {VIENEU_POOL: thread|process} x {workers: 1|2|(3 if RAM>=24GB)} x
{onnx_threads: 1|2|4}, measuring lines/second for each combo by synthesizing
a small fixed set of sample lines through the real pool. Self-stops the
sweep once RAM headroom drops below 3GB (the same WinError-1455 guard the
rest of the pipeline honors) rather than risking a paging-file crash.

Writes the winning combo to validation/perf_profile.json, which
_vieneu_engine_threads() (app/dub_helpers.py) reads as a fallback when
VIENEU_ONNX_THREADS isn't set explicitly.

Each combo runs in its OWN subprocess — the VieNeu pool is a
lazily-built, cached-forever module singleton, so measuring multiple
combos in one process would mean later combos are measuring a pool that
was already warm/pinned for an earlier combo's config, not a fresh build.

Usage:
  python validation/benchmark_tts.py            # real run (loads real ONNX models, several minutes)
  python validation/benchmark_tts.py --dry       # mocked engine, fast — for testing this script itself
"""
import argparse
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

SAMPLE_LINES = [
    "Xin chào các bạn, hôm nay chúng ta sẽ học một chủ đề mới.",
    "Đầu tiên, hãy cùng xem qua các khái niệm cơ bản.",
    "Sau đó chúng ta sẽ đi vào ví dụ thực tế.",
    "Đây là một bước rất quan trọng trong quá trình xử lý.",
    "Hãy chú ý đến chi tiết này vì nó sẽ được dùng lại sau.",
]

_WORKER_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_benchmark_tts_worker.py")

RAM_HEADROOM_GUARD_GB = 3.0


def _memory_headroom_gb() -> float:
    from app.dub_helpers import _memory_headroom_gb as _real
    val = _real()
    return val if val is not None else 999.0


def _total_memory_gb() -> float:
    from app.dub_helpers import _total_memory_gb as _real
    val = _real()
    return val if val is not None else 8.0


def _build_matrix() -> list[dict]:
    total_gb = _total_memory_gb()
    matrix = []

    # 1. Shared sessions combos (always thread pool, virtual workers 2, 4, 6, 8)
    for workers in (2, 4, 6, 8):
        for onnx_threads in (1, 2, 4):
            matrix.append({
                "pool": "thread",
                "workers": workers,
                "onnx_threads": onnx_threads,
                "shared": 1
            })

    # 2. Independent sessions combos (VIENEU_SHARED_SESSIONS=0)
    worker_options = [1, 2] + ([3] if total_gb >= 24 else [])
    for pool in ("thread", "process"):
        for workers in worker_options:
            for onnx_threads in (1, 2, 4):
                matrix.append({
                    "pool": pool,
                    "workers": workers,
                    "onnx_threads": onnx_threads,
                    "shared": 0
                })
    return matrix


def _run_combo_dry(combo: dict) -> dict:
    """Synthetic timing for --dry mode: no real ONNX, just exercises the
    sweep/guard/write logic so this script itself is testable quickly."""
    # Deliberately arbitrary but deterministic "faster with more workers,
    # thread pool a bit faster than process at low worker counts" shape —
    # only meant to give the winner-selection logic something to chew on.
    base = 2.5
    speedup = combo["workers"] * (1.1 if combo["pool"] == "thread" else 0.9)
    if combo.get("shared"):
        speedup *= 1.25
    lines_per_sec = round((len(SAMPLE_LINES) / base) * speedup / combo["onnx_threads"] ** 0.3, 3)
    return {**combo, "lines_per_sec": lines_per_sec, "elapsed_s": round(len(SAMPLE_LINES) / lines_per_sec, 2), "ok": True}


def _run_combo_real(combo: dict, tmp_dir: str) -> dict:
    env = os.environ.copy()
    env["VIENEU_POOL"] = combo["pool"]
    env["VIENEU_SHARED_SESSIONS"] = str(combo.get("shared", 0))
    if combo.get("shared"):
        env["VIENEU_VIRTUAL_WORKERS"] = str(combo["workers"])
        env["VIENEU_WORKERS"] = str(combo["workers"])
    else:
        env["VIENEU_WORKERS"] = str(combo["workers"])
    env["VIENEU_ONNX_THREADS"] = str(combo["onnx_threads"])
    env["VIENEU_AUTOSCALE"] = "0"

    # If shared sessions are used, we load only 1 engine instead of N engines,
    # which is significantly faster to load (~80s total). Keep safety margin.
    if combo.get("shared"):
        timeout_s = 180 + combo["workers"] * 10
    else:
        timeout_s = 120 + combo["workers"] * 150
    try:
        proc = subprocess.run(
            [sys.executable, _WORKER_SCRIPT, tmp_dir],
            env=env, capture_output=True, text=True, timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        return {**combo, "ok": False, "error": "timeout"}

    if proc.returncode != 0:
        return {**combo, "ok": False, "error": proc.stderr[-500:] if proc.stderr else "non-zero exit"}

    # Worker prints {"elapsed_s": <pure synth time, engine load excluded>} as its
    # last stdout line — parse that instead of subprocess wall-clock, or the
    # one-time ~80s+/engine load cost would swamp the 5-line synth signal.
    try:
        last_line = proc.stdout.strip().splitlines()[-1]
        elapsed = json.loads(last_line)["elapsed_s"]
    except (IndexError, ValueError, KeyError):
        return {**combo, "ok": False, "error": f"could not parse worker output: {proc.stdout[-300:]!r}"}

    lines_per_sec = round(len(SAMPLE_LINES) / elapsed, 3) if elapsed > 0 else 0.0
    return {**combo, "lines_per_sec": lines_per_sec, "elapsed_s": round(elapsed, 2), "ok": True}


def run_sweep(dry: bool, tmp_dir: str) -> list[dict]:
    matrix = _build_matrix()
    results = []
    for combo in matrix:
        # Dry mode never touches real VieNeu/ONNX memory — the RAM guard
        # only matters (and only reflects reality) for real subprocess runs.
        if not dry:
            headroom = _memory_headroom_gb()
            if headroom < RAM_HEADROOM_GUARD_GB:
                print(f"[GUARD] RAM headroom {headroom:.1f}GB < {RAM_HEADROOM_GUARD_GB}GB — stopping sweep early.")
                break
        print(f"[RUN] {combo} ...", end=" ", flush=True)
        result = _run_combo_dry(combo) if dry else _run_combo_real(combo, tmp_dir)
        results.append(result)
        if result.get("ok"):
            print(f"{result['lines_per_sec']} lines/s")
        else:
            print(f"FAILED: {result.get('error')}")
    return results


def pick_winner(results: list[dict]) -> dict | None:
    ok_results = [r for r in results if r.get("ok")]
    if not ok_results:
        return None
    return max(ok_results, key=lambda r: r["lines_per_sec"])


def write_perf_profile(winner: dict, all_results: list[dict]) -> str:
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "perf_profile.json")
    data = {
        "pool": winner["pool"],
        "workers": winner["workers"],
        "onnx_threads": winner["onnx_threads"],
        "shared": winner.get("shared", 0),
        "lines_per_sec": winner["lines_per_sec"],
        "all_results": all_results,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry", action="store_true", help="Mocked engine — fast, for testing this script.")
    args = parser.parse_args()

    import tempfile
    with tempfile.TemporaryDirectory() as tmp_dir:
        results = run_sweep(args.dry, tmp_dir)

    winner = pick_winner(results)
    if not winner:
        print("[ERROR] No combo completed successfully — nothing to write.", file=sys.stderr)
        sys.exit(1)

    path = write_perf_profile(winner, results)
    print("=" * 60)
    print(f"Winner: pool={winner['pool']} workers={winner['workers']} "
          f"onnx_threads={winner['onnx_threads']} shared={winner.get('shared', 0)} -> {winner['lines_per_sec']} lines/s")
    print(f"Written to {path}")


if __name__ == "__main__":
    main()
