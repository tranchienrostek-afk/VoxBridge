# Review Notes

## Dual-Model Analysis

Two external architect analyses were attempted as required by CCG.

- Claude architect completed successfully.
- Codex architect initially crashed in the wrapper, then succeeded on retry with a shorter prompt.

Both models agreed on the main design:

- Do not change global voice state per segment.
- Build `VoiceCast` and `TurnPerformancePlan` artifacts.
- Use AI for semantic character/performance inference.
- Use deterministic backend validation and voice assignment.
- Refactor TTS so each segment task receives its own immutable voice directive.
- Keep default/single-voice behavior unchanged.

## Local Evidence

- `list_preset_voices()` returns 10 VieNeu voices.
- `set_preset_voice()` and `set_clone_voice()` mutate module-global thread-pool state.
- `synthesize_tts_parallel()` schedules many segments concurrently.
- Therefore per-segment calls to `set_preset_voice()` would be unsafe.

## Scope Check

This task produced a plan only. No application implementation code was changed.

