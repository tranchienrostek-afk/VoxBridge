# Speed rounds (fail-fast log)

Real measured rounds only — no projected/estimated numbers. Each round is a real run or
real isolated benchmark, capped at the ~13min fail-fast budget agreed for this investigation.

| Round | What changed | Machine/video | Result | Source |
|---|---|---|---|---|
| R1 — baseline | Pipelined branch, no ONNX-thread tuning, no packing | 336-cue / 679.9s video | 1834s total → **2.7x** ratio | E2E run, this session |
| R2 — hw sweep | `validation/benchmark_tts.py` full matrix: {thread,process} x {1,2 workers} x {1,2,4 onnx_threads}, 12 combos | This dev machine, 12 logical CPUs, 15.7GB RAM | thread beats process at every combo (best 0.72 vs 0.33 lines/s); workers=2 beats workers=1 by 40-60%; onnx_threads 1 and 2 tied (0.723 vs 0.724), onnx_threads=4 worse (0.553); **winner: pool=thread, workers=2, onnx_threads=2** | `validation/perf_profile.json` (real, gitignored) |
| R3 — ONNX_THREADS fix + separate video | `VIENEU_ONNX_THREADS` wired to `_vieneu_engine_threads()`, `download_lecture` subtitle-flag bug fixed (was killing full video downloads on videos with long subtitle-language lists) | 275.9s YouTube video, auto-translate, vieneu, 1 worker (no autoscale) | 258.3s total → **0.94x** ratio | E2E run, CLAUDE.md "Latency Overhaul" |
| R4 — packing (336→65 cues) | Same 336-cue video as R1, ONNX_THREADS fix applied + `pack_segments` merging close-adjacent captions | Same 336-cue / 679.9s video as R1 | 554s (**0.815x**) after ONNX_THREADS fix alone → 456s (**0.67x**) after packing cut cues 336→65 | E2E reruns, this session |

## Takeaway

Ratio improved monotonically across rounds: 2.7x → 0.94x → 0.815x → 0.67x. The two biggest single
levers were (a) the ONNX_THREADS/subtitle-flag fix in R3 and (b) segment packing in R4 — both are
real, already merged into `app/dub_helpers.py` / `app/main.py`, not pending work.

Worker count above this table's `workers=2` profile winner is still viable in shared-session mode
(virtual workers, not physical engines) — see `_vieneu_virtual_worker_count` in `app/dub_helpers.py`.
That path was validated separately with a real 6-virtual-worker E2E run (456s/0.67x above), and its
UI-exposed ceiling is dynamic RAM-headroom based (see `max_safe_vieneu_workers`), not fixed at 2.
