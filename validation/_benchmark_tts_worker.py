"""Subprocess worker for benchmark_tts.py: warms the real VieNeu pool (config
comes from env vars set by the parent), THEN times only the synthesis of
SAMPLE_LINES — engine load (~80s+ per engine, a one-time fixed cost paid
once per job, not per cue) is deliberately excluded from the measured
throughput, or it would dominate and make every combo look the same.

Prints one JSON line to stdout: {"elapsed_s": <pure synth time>}.
"""
import asyncio
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from validation.benchmark_tts import SAMPLE_LINES
from app.dub_helpers import synthesize_tts, warm_vieneu_pool


async def main(out_dir: str) -> None:
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, warm_vieneu_pool)

    t0 = time.perf_counter()
    tasks = [
        synthesize_tts(text=line, outfile=os.path.join(out_dir, f"bench_{i}.wav"), engine="vieneu")
        for i, line in enumerate(SAMPLE_LINES)
    ]
    results = await asyncio.gather(*tasks)
    elapsed = time.perf_counter() - t0

    if not all(results):
        print("one or more synth calls failed", file=sys.stderr)
        sys.exit(1)

    print(json.dumps({"elapsed_s": elapsed}))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
