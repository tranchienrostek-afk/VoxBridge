# Review

## Dual-Model Review

Initial Claude review found no critical issue, but warned that the single-voice path still mixed global `set_preset_voice()` with job-scoped `voice_name`. Fixed by removing global preset mutation from single-voice web/CLI paths and using `warm_vieneu_pool()` only for warm-up.

Initial Codex review found a critical clone precedence bug: when both clone voice and preset voice were selected, `voice_name` could override cloned `_T_CODES`. Fixed by:
- Making `_job_scoped_voice_name(..., clone_voice=True)` return `None`.
- Making web background TTS return `None` for clone jobs so `dub_video()` performs clone after source audio exists.
- Guarding CLI `voice_name` passing with `not clone_voice`.

Final re-review:
- Codex: no critical; warned that performance-plan fallback voice should still be available if a directive is missing.
- Claude: no critical; warned about multi-voice warm-up latency and invalid CLI preset logging.

Warnings addressed:
- `_job_scoped_voice_name` now allows voice fallback even when `performance_plan` exists; per-segment directives still win inside `synthesize_tts`.
- Web background TTS warms VieNeu pool for all non-clone VieNeu jobs.
- CLI validates preset names before logging job-scoped preset voice; invalid preset falls back with a warning.

## Verification

- `python -m pytest tests/test_dub_helpers.py -q` -> 14 passed.
- `python -m py_compile app/dub_helpers.py app/dubbing.py app/main.py dub_video.py` -> passed.
- `python -m pytest tests -q` -> 222 passed, 2 warnings.
- Env probe with `VIENEU_WORKERS=2`, `VIENEU_STRETCH_WORKERS=1` -> `2 1`.

Note: `python -m pytest -q` at repo root timed out earlier because pytest also discovers root-level experimental scripts such as `test_audio.py`; the maintained app suite under `tests/` passes.
