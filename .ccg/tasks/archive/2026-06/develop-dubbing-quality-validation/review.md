# Review: develop-dubbing-quality-validation

## Scope
- Diff reviewed: `307ecd9..HEAD`
- Files: `app/ai_director.py`, `app/main.py`, `tests/test_translation_quality.py`, `tests/test_fit_refine.py`

## Initial Dual-Model Review
- Codex reviewer: Critical on incomplete fail-open around `judge_and_refine`; warnings on cache bypassing guard, false-positive English leakage, coding mode leakage disabled too broadly, short translation lists, missing tests.
- Claude reviewer: Critical on default/drama/documentary false positives for allowed terms and proper nouns; major on Google fallback bypassing guard and malformed issue index handling.

## Fixes Applied
- Guard now runs on AI auto cache hits, AI translations, and Google fallback before TTS/cache save.
- `guard_and_refine_translations` and `judge_and_refine` fail open on judge/retranslation errors.
- English leakage is source-aware: default allows common API/server/cloud terms, coding still flags non-technical English, and source proper names are allowed.
- Repair ignores malformed issue indexes and can fill missing translations when the list is shorter than segments.
- Added regression tests for all fixed review findings.

## Re-Review
- Claude re-review: No Critical findings. One warning on leading source proper names was fixed in `1859a40`.
- Codex re-review after fixes could not complete due wrapper/backend crash after multiple attempts.
- Gemini fallback reviewer could not run because the installed Gemini CLI returned `UNSUPPORTED_CLIENT`.

## Verification
- `python -m pytest tests\test_translation_quality.py tests\test_fit_refine.py tests\test_multi_voice_pipeline.py tests\test_voice_cast.py tests\test_quality_metrics.py -q`
- Result after final fixes: `56 passed, 2 warnings`.

## Residual Notes
- Cached translations now pay guard/judge latency on cache hit by design, to prevent stale bad translations from reaching TTS.
- `test_ai_auto_path_uses_translation_guard` is source-level and somewhat brittle; acceptable for now because the AI auto branch is nested inside runtime-heavy FastAPI job flow.
