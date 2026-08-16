#!/usr/bin/env python3
"""Fast-iteration harness against the REAL oB5zo5G7KRg video/translation.

Purpose: validate speed hypotheses in 3-6 minutes instead of paying the full
~30min E2E cost every round. Runs synthesize_tts_parallel on the first N cues
of the real video with the real manual translation, optionally simulating the
live-sync incremental export throttle (every 8 completions) so export cost
can be measured in isolation (--export legacy) or with the accumulator-based
fix (--export fixed, once implemented) or skipped entirely (--export off).

Usage:
  python validation/benchmark_pipeline.py --cues 60 --virtual-workers 6 --export off
  python validation/benchmark_pipeline.py --cues 80 --virtual-workers 6 --export legacy --timeout 300

Hard timeout: cancels and prints partial results rather than hanging past
--timeout seconds (fail-fast per the user's explicit "stop before 13 minutes,
don't wait 30" instruction).
"""
import argparse
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

VTT_PATH = os.path.join("downloads", "manual_oB5zo5G7KRg", "source_en.vtt")
TRANSLATION_PATH = os.path.join("tests", "transcript_vi.txt")


def load_segments_and_translations(n_cues):
    from app.dub_helpers import (
        merge_short_segments,
        parse_numbered_lines,
        parse_subtitle_file,
        split_long_segments,
    )

    segments = parse_subtitle_file(VTT_PATH)
    segments = split_long_segments(segments, max_ms=12_000)
    segments = merge_short_segments(segments)
    with open(TRANSLATION_PATH, encoding="utf-8") as f:
        parsed = parse_numbered_lines(f.read())
    translations = [parsed.get(i + 1, "") for i in range(len(segments))]
    return segments[:n_cues], translations[:n_cues]


def _sample_ram_mb():
    try:
        import psutil
        return psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024)
    except Exception:
        return None


async def _ram_sampler(samples, stop_event, interval=5.0):
    while not stop_event.is_set():
        samples.append((time.perf_counter(), _sample_ram_mb()))
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except asyncio.TimeoutError:
            pass


def _print_report(n, completion_times, export_calls, ram_samples, wall_s, timed_out):
    print("=" * 60)
    print(f"[REPORT] cues_completed={len(completion_times)}/{n} wall={wall_s:.1f}s timed_out={timed_out}")
    if not completion_times:
        print("[REPORT] no cues completed - nothing to analyze")
        return

    prev = 0.0
    per_cue = []
    for t in completion_times:
        per_cue.append(t - prev)
        prev = t
    half = max(1, len(per_cue) // 2)
    first_half = per_cue[:half]
    second_half = per_cue[half:]
    avg_first = sum(first_half) / len(first_half)
    avg_second = sum(second_half) / len(second_half) if second_half else avg_first
    degradation = (avg_second / avg_first - 1.0) * 100 if avg_first > 0 else 0.0

    print(f"[REPORT] s/cue first-half avg={avg_first:.2f}  second-half avg={avg_second:.2f}  degradation={degradation:+.0f}%")
    print(f"[REPORT] s/cue min={min(per_cue):.2f} max={max(per_cue):.2f}")
    if degradation > 25:
        print("[REPORT] WARNING: DEGRADES OVER TIME (>25%) - O(n) cost per completion still present")
    else:
        print("[REPORT] OK: throughput stays flat - no O(n)-per-completion degradation detected")

    if export_calls["count"]:
        avg_export = export_calls["total_s"] / export_calls["count"]
        print(f"[REPORT] export calls={export_calls['count']} avg={avg_export:.2f}s total={export_calls['total_s']:.1f}s")

    if ram_samples:
        rams = [r for _, r in ram_samples if r is not None]
        if rams:
            print(f"[REPORT] RSS RAM: start={rams[0]:.0f}MB peak={max(rams):.0f}MB end={rams[-1]:.0f}MB")

    projected_flat = avg_first * n
    print(f"[REPORT] if throughput held at first-half rate: {n} cues -> {projected_flat:.0f}s ({projected_flat/60:.1f} min)")


async def run(args) -> None:
    os.environ["VIENEU_VIRTUAL_WORKERS"] = str(args.virtual_workers)
    os.environ["VIENEU_STRETCH_WORKERS"] = str(args.stretch_workers)
    os.environ.setdefault("VIENEU_SHARED_SESSIONS", "1")

    from app.dub_helpers import warm_vieneu_pool
    from app.dubbing import synthesize_tts_parallel

    segments, translations = load_segments_and_translations(args.cues)
    n = len(segments)
    print(f"[SETUP] {n} cues loaded, virtual_workers={args.virtual_workers} "
          f"stretch_workers={args.stretch_workers} export={args.export} timeout={args.timeout}s")

    loop = asyncio.get_running_loop()
    t_warm0 = time.perf_counter()
    await loop.run_in_executor(None, warm_vieneu_pool)
    print(f"[SETUP] pool warm in {time.perf_counter() - t_warm0:.1f}s")

    work_dir = os.path.join("scratch", f"bench_{args.export}_{args.virtual_workers}w")
    os.makedirs(work_dir, exist_ok=True)
    for f in os.listdir(work_dir):
        try:
            os.remove(os.path.join(work_dir, f))
        except OSError:
            pass

    completion_times: list[float] = []
    export_calls = {"count": 0, "total_s": 0.0}
    live_results: list = [None] * n
    audio_out = os.path.join(work_dir, "audio.mp3")
    t0 = time.perf_counter()

    accumulator = None
    if args.export == "fixed":
        from app import live_sync as _live_sync
        accumulator = _live_sync.TimelineAccumulator(segments)

    async def on_segment_done(idx, res):
        live_results[idx] = res
        completion_times.append(time.perf_counter() - t0)
        if args.export == "off":
            return
        if len(completion_times) % 8 != 0:
            return
        from app import live_sync as _live_sync
        te0 = time.perf_counter()
        if args.export == "legacy":
            await loop.run_in_executor(
                None, _live_sync.export_timeline_audio, segments, live_results, audio_out,
            )
        elif args.export == "fixed":
            await loop.run_in_executor(
                None,
                lambda: _live_sync.export_timeline_audio(
                    segments, live_results, audio_out, accumulator=accumulator, force=True,
                ),
            )
        export_calls["count"] += 1
        export_calls["total_s"] += time.perf_counter() - te0

    ram_samples: list[tuple[float, float | None]] = []
    stop_event = asyncio.Event()
    sampler_task = asyncio.create_task(_ram_sampler(ram_samples, stop_event))

    timed_out = False
    try:
        coro = synthesize_tts_parallel(
            segments=segments,
            translations=translations,
            ffmpeg_exe="ffmpeg.exe",
            work_dir=work_dir,
            on_segment_done=on_segment_done,
            video_id=None,
        )
        await asyncio.wait_for(coro, timeout=args.timeout)
    except asyncio.TimeoutError:
        timed_out = True
        print(f"[HARD TIMEOUT] {args.timeout}s exceeded - cancelling, reporting partial results")
    finally:
        stop_event.set()
        try:
            await asyncio.wait_for(sampler_task, timeout=5)
        except Exception:
            pass

    wall_s = time.perf_counter() - t0
    _print_report(n, completion_times, export_calls, ram_samples, wall_s, timed_out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cues", type=int, default=60, help="Number of leading cues from the real video to synthesize")
    parser.add_argument("--virtual-workers", type=int, default=6, dest="virtual_workers")
    parser.add_argument("--stretch-workers", type=int, default=2, dest="stretch_workers")
    parser.add_argument("--export", choices=["off", "legacy", "fixed"], default="off",
                         help="off=no export simulation, legacy=current full-rerender export every 8 cues, fixed=accumulator-based (Phase B)")
    parser.add_argument("--timeout", type=int, default=300, help="Hard wall-clock cap in seconds; cancels and reports partial results past this")
    args = parser.parse_args()

    if not os.path.exists(VTT_PATH):
        print(f"[ERROR] {VTT_PATH} not found - run the subtitle-fetch step first", file=sys.stderr)
        sys.exit(1)
    if not os.path.exists(TRANSLATION_PATH):
        print(f"[ERROR] {TRANSLATION_PATH} not found", file=sys.stderr)
        sys.exit(1)

    asyncio.run(run(args))


if __name__ == "__main__":
    main()
