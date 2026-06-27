# Strict Quality Assessment

## Verdict

The current `PASS` should not be treated as proof that the dubbing/narration quality is release-ready. It only proves a narrow subset of technical gates on one report, and even those gates have blind spots that can produce deceptively good results.

## Critical

- `check_success_gates()` can still return `PASS` when sync/missing/tempo metrics carry `status: unavailable` but also expose default zero counts. Local proof returned `PASS` for unavailable sync/missing/tempo with zero counts.
- The concrete JSON report says `release_decision: PASS`, but `dialogue_intelligibility.average_ratio` is `0.0`, `vietnamese_louder_percentage` is `0.0`, and `re_asr_wer` is empty. A strict voiceover review cannot accept this as evidence of clear speech.
- The HTML report shows cue text where `text_vi` is identical to `text_en` or mixed English/Vietnamese, for example early lines around the Caillou summer-break narration. That is a content-quality failure not caught by release gates.
- The A/B benchmark against VideoLingo has identical numbers for both sides, including `0.00x` intelligibility and `N/A` WER, so it does not yet prove an independent comparison.

## Warning

- Sync offset currently measures placement relative to the planned/original subtitle timing, not actual lip motion or mouth closure in video frames. It is useful operational telemetry, not real lip-sync quality.
- Existing criteria correctly mention MOS/MUSHRA/ABX and human listening, but the current release gate has no human-listening evidence.
- `qc.py` is explicitly a Phase 1 slice: missing lines, tempo overflow, and voice assignment. Voice consistency, pronoun continuity, lip offset, overlap, clipping, and loudness are noted as later phases or handled elsewhere.
- Only one validation sample appears in `validation/reports`, and it is an easy animated children's episode. This does not cover live-action, dense multi-speaker scenes, emotional narration, or technical Udemy-style material.

## Strengths

- The project has the right instinct: EBU R128 loudness, true peak, clipping, sync offset, tempo overflow, missing lines, consistency, intelligibility, and optional Re-ASR WER are the right families of checks.
- `dubbing.py` snapshots original segment starts before mutating placement, which avoids the old self-comparison sync bug.
- `QUALITY_KEEP_STEMS=1` and drama default keep the audio stems needed for deeper measurement.
- `tests/test_quality_metrics.py` passes and covers several important regressions, though it misses the unavailable-with-zero-count case.

## Priority

1. Require every core metric to have `status == "ok"` before it can pass; `unavailable` must force `INSUFFICIENT_DATA` even when counts are zero.
2. Add gates for English leakage, identical `text_vi == text_en`, and mixed-language output.
3. Make Re-ASR WER/CER mandatory for release validation samples and save reference/hypothesis text.
4. Regenerate the current Caillou report from a full run-dir with schema/version/provenance and preserved stems.
5. Rebuild the VideoLingo benchmark with truly independent outputs.
6. Add a small human-listening panel using MOS/MUSHRA or ABX before claiming production quality.

## Verification

- Ran `python -m pytest tests\test_quality_metrics.py`: 17 passed, 1 warning.
- Ran a local proof script showing `check_success_gates()` returns `PASS` for unavailable sync/missing/tempo metrics when default counts are zero.
- Attempted `fast-context`; unavailable because Windsurf API key was missing.
- Ran CCG dual-model analysis via `codeagent-wrapper.exe` after sandbox escalation; both analyses converged that current `PASS` is insufficient evidence.

