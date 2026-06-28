# Review

## Findings

Critical: The old voice mixing was not caused by multiple workers themselves. It was caused by single-voice calls sending `codes=None` into VieNeu; old worker code only used pinned `_T_CODES`/`_W_CODES` in the legacy two-argument path, so the normal five-argument path allowed `ref_codes=None` into `engine.infer`, which can sample a different speaker per sentence. Commit `9ab66d9` fixed this by converting `codes is None` to the worker's pinned preset codes in both process and thread workers.

Critical: The current slowness is caused by the worker cap/default of 1 from commit `6baf9a6`. Local `start.bat` does not set `VIENEU_WORKERS`, and `_vieneu_worker_count()` returns 1, so `synthesize_tts_parallel()` creates only one true VieNeu engine. The observed log rate, about 7-10 seconds per segment, matches serialized inference.

Warning: `docker-compose.yml` still sets `VIENEU_WORKERS=4`, so Docker runs and local `start.bat` runs can behave differently. Docker was not running during this investigation, so the current container log could not be verified.

Warning: `set_preset_voice()` still uses module-global thread-pool voice state. It is fine for a single active job when set before fan-out, but concurrent jobs with different selected voices can still contaminate each other.

## Recommended Solution

Immediate operational fix:
- Keep the `9ab66d9` voice anchoring fix.
- Run local web app with `VIENEU_WORKERS=2` first, then 3 only if RAM/pagefile is stable.
- Increase Windows paging file before raising workers.
- Verify startup log: `[INFO] VieNeu pool ready: kind=thread workers=2 voice=<selected voice>`.

Low-risk code hardening:
- Reduce ffmpeg stretch concurrency from `max(4, workers)` to a smaller configurable value such as `min/max around 1-2` to avoid ONNX engines plus multiple ffmpeg spawns exhausting virtual memory.
- Add explicit effective worker logging to the web UI or job log.

Medium-term clean fix:
- Make selected single voice job-scoped: resolve selected preset codes once per job and pass them explicitly to each TTS submit instead of relying on mutable global `_T_CODES`.
- Split TTS generation and ffmpeg stretching into separate phases or make stretch concurrency configurable, reducing peak memory.

## External Analysis

Dual-model CCG analysis was run with `codeagent-wrapper.exe` after sandboxed attempts failed due network/socket restrictions. Both Codex and Claude analyzers agreed on the same core diagnosis: voice mixing and single-worker slowdown are independent; the voice issue is already fixed by pinned codes, while the speed regression comes from serializing VieNeu to one worker.
