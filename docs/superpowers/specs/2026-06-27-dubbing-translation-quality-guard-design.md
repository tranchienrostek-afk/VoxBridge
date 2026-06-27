# Dubbing Translation Quality Guard Design

## Goal

Improve real dubbing/narration quality before audio synthesis by preventing bad translation text from entering TTS. The first milestone focuses on speakable Vietnamese: no unchanged English-as-Vietnamese, no accidental English leakage in general/drama modes, and shorter translations that fit the source timing slot.

## Non-Goals

- Do not replace the TTS engine.
- Do not rebuild prosody, voice casting, or benchmark reporting in this milestone.
- Do not make human MOS/MUSHRA/ABX evaluation part of the runtime pipeline.
- Do not block valid technical English terms in `coding` mode.

## Current Context

The strongest path today is `ai_auto`: it translates by budget, runs `judge_and_refine`, then lets `dub_video` run a fit-refine loop on TTS segments that exceed tempo caps. Other paths can still feed Google/manual translations directly into TTS with less quality protection.

The prior validation review found concrete bad output: `text_vi` matching `text_en`, mixed English/Vietnamese cues, and `PASS` reports that did not prove clear speech. The fastest real-quality improvement is to stop this bad text before synthesis.

## Proposed Design

Add a small translation-quality layer, likely in `app/ai_director.py`, with pure functions that can be tested without audio or network:

- `translation_budget(segment, target_rate)`: centralize the word budget used for speakable Vietnamese.
- `find_translation_quality_issues(segments, translations, content_mode)`: return per-index findings for:
  - missing translation for speech text,
  - Vietnamese text identical or nearly identical to English,
  - English leakage in `default` and `drama`,
  - over-budget text that is likely to force rushed TTS.
- `repair_translation_issues(...)`: use the existing `_retranslate` path to repair only flagged indices when AI is available.
- `guard_and_refine_translations(...)`: orchestration wrapper that runs deterministic checks, optional AI repair, then existing `judge_and_refine`.

The guard should be fail-open for availability: if AI repair is unavailable, it returns the original translations plus findings. It should not crash rendering. The checks themselves remain deterministic and available to QC/reporting later.

## Content Modes

In `default` and `drama`, accidental English words should be flagged unless they are short proper names or common media markers. In `coding`, common technical terms are allowed, including examples like `API`, `React`, `Docker`, `Git`, `commit`, `branch`, `class`, `function`, `server`, `frontend`, and `backend`.

The `drama` mode should be accepted as a valid AI Director content mode so that relationship-aware and natural-dialogue guidance can actually be selected.

## Pipeline Integration

For `ai_auto`, replace the direct `judge_and_refine(segs, trans, content_for_trans)` call with the new guard wrapper. This preserves existing behavior while adding deterministic pre-checks.

For regular auto-translate/manual paths, use the deterministic guard where translations already exist before TTS. AI repair can be limited to AI-enabled flows in this milestone to avoid unexpected latency. Manual translations should surface findings in artifacts or logs, not silently rewrite user-provided text unless explicitly routed through the repair wrapper.

The existing fit-refine loop remains the second line of defense after TTS measures real duration. This milestone does not remove fit-refine.

## Data Flow

1. Segments and translations are produced by AI, Google, or manual input.
2. Translation guard computes deterministic findings.
3. If AI repair is enabled, only flagged indices are sent to `_retranslate` with current VI text, budget, and issue reason.
4. Repaired translations replace only the flagged indices that returned valid non-empty Vietnamese.
5. Existing `judge_and_refine` runs for naturalness and meaning.
6. TTS synthesis and fit-refine run as today.

## Error Handling

- Empty input returns unchanged translations and no findings.
- Length mismatch is not corrected in this layer; existing pipeline invariants should continue to raise.
- AI repair exceptions are caught and logged; original translations continue.
- Deterministic findings should be serializable dictionaries so future validation reports can display them.

## Testing Strategy

Use TDD. Add unit tests before implementation, primarily in a new `tests/test_translation_quality.py`.

Required behaviors:

- `text_vi == text_en` is flagged.
- Mixed English is flagged in `default`.
- Technical English terms are allowed in `coding`.
- Over-budget Vietnamese is flagged using the new budget helper.
- Repair sends only flagged indices to the AI repair function.
- Good translations are preserved.
- `drama` is accepted by AI Director config validation.
- The guard wrapper falls open when AI is unavailable.

Existing tests for fit-refine, voice casting, and quality metrics should continue to pass.

## Acceptance Criteria

- Bad Caillou-style cues such as identical EN/VI text would be caught before TTS.
- Coding tutorials can still keep legitimate technical English terms.
- AI auto still performs naturalness refinement, now after deterministic guard checks.
- The change is covered by focused unit tests and does not require audio fixtures.
- No broad refactor of TTS, prosody, or voice casting is included in this milestone.

