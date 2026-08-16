#!/usr/bin/env python3
"""CLI to summarize a job's persisted timings.json for latency analysis.

Usage:
  python validation/report_timings.py --run-dir output/test_job_.../
  python validation/report_timings.py --run-dir <dir> --json   # raw dump
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.timings import load_timings


def parse_args():
    parser = argparse.ArgumentParser(description="Summarize a job's timings.json.")
    parser.add_argument("--run-dir", required=True, help="Job work directory containing timings.json.")
    parser.add_argument("--json", action="store_true", help="Print the raw timings.json instead of a table.")
    return parser.parse_args()


def _fmt_pct(seconds: float, total: float) -> str:
    if total <= 0:
        return "  -  "
    return f"{seconds / total * 100:5.1f}%"


def print_report(data: dict) -> None:
    total = data.get("total_s", 0.0)
    print("=" * 60)
    print(f" Total wall-clock: {total:.1f}s")
    if "video_duration_s" in data:
        print(f" Video duration:   {data['video_duration_s']:.1f}s")
        print(f" Ratio vs video:   {data.get('ratio_vs_video', 0):.2f}x  <-- headline number")
    print("=" * 60)

    stages = data.get("stages", {})
    if stages:
        print("\nStage breakdown:")
        print(f"  {'stage':<24}{'seconds':>10}{'% total':>10}")
        for label, secs in sorted(stages.items(), key=lambda kv: -kv[1]):
            print(f"  {label:<24}{secs:>10.1f}{_fmt_pct(secs, total):>10}")

    synth = data.get("synth", {})
    if synth:
        print("\nPer-cue TTS synth:")
        print(f"  count={synth.get('count')}  total={synth.get('total_ms', 0)/1000:.1f}s "
              f"mean={synth.get('mean_ms')}ms  median={synth.get('median_ms')}ms  "
              f"p95={synth.get('p95_ms')}ms")

    print()


def main() -> None:
    args = parse_args()
    data = load_timings(args.run_dir)
    if not data:
        print(f"[ERROR] No timings.json found in {args.run_dir}", file=sys.stderr)
        sys.exit(1)

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return

    print_report(data)


if __name__ == "__main__":
    main()
