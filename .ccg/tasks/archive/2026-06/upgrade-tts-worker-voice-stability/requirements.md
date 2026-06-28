# Requirements

Implement the TTS upgrade requested after diagnosing the worker/voice issue:

- Restore local TTS speed without reintroducing the old VieNeu voice mixing bug.
- Keep selected single VieNeu voice stable when multiple workers synthesize in parallel.
- Reduce ffmpeg stretch concurrency during TTS to lower Windows virtual-memory pressure.
- Preserve clone-voice priority over preset voice.
- Add regression tests for the new behavior.

Constraints:
- Do not revert unrelated dirty worktree changes.
- Preserve existing web and CLI entrypoints.
- Follow the prior root-cause analysis: the old voice mix was caused by `ref_codes=None`, not by parallelism itself.
