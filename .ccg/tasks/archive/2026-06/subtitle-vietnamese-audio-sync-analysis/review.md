# Review

## Finding

Critical: subtitle timing and Vietnamese narration can use different segment timelines.

In `app/main.py`, existing subtitles are parsed once and used for translation/TTS. In the non-AI-auto path, `synthesize_tts_parallel(segments, translations)` runs on those raw parsed cues, and `dub_video(... pre_synthesized_results=tts_results ...)` is called later.

Inside `app/dubbing.py`, `dub_video()` re-parses subtitles independently, then applies `split_long_segments()` and `merge_short_segments()`. The merged segment list is used for SRT/ASS generation, while `pre_synthesized_results` still carries audio placement from the earlier raw list.

Real artifact evidence:
- Raw Rosie VTT parse: 65 cues.
- Normalized list inside dubbing: 45 cues.
- Raw cue 2 starts at 0.399s: spoken line "it was a special day..."
- Normalized cue 2 starts at 3.959s: next English cue.
- Output SRT cue 2 starts at 3.959s but contains the Vietnamese translation for raw cue 2.

Therefore the subtitle for that spoken text is about 3.56s late relative to the voice if the voice was synthesized from raw cue 2. The divergence grows after more `[Music]` and short cues are merged.

## Secondary Notes

- `write_bilingual_srt()` and `write_ass()` both align text by list index only; they do not receive the actual overlay placement timeline.
- `overlay_segments()` can nudge audio by onset/overlap, but that mostly makes audio later than the segment start. It is not the primary explanation for subtitles being late relative to voice in this artifact.
- `merge_short_segments()` also merges non-speech cues such as `[Music]` into speech cues, which can corrupt translation semantics.
- Dual external analyzer calls were attempted with codex and claude backends. Initial calls failed due sandbox socket restrictions; escalated retries still exited without analysis output from the wrapper.

## Recommended Solution Design

1. Create one canonical segment plan per job and reuse it everywhere:
   - parse subtitle / whisper
   - normalize with split/merge
   - filter or mark non-speech cues
   - cache this exact normalized list
   - translate this exact list
   - synthesize TTS from this exact list
   - overlay audio from this exact list
   - render SRT/ASS from this exact list

2. Do not let `dub_video()` re-parse and re-normalize when the caller already has segments/translations/pre-synthesized audio. It should accept the canonical segments or a full cue plan.

3. For perfect subtitle-to-voice sync, emit a final cue timeline from overlay:
   - `idx`
   - `text_en`
   - `text_vi`
   - `segment_start_ms`
   - `actual_audio_start_ms`
   - `actual_audio_end_ms`
   - `wav_duration_ms`
   - `shift_reason`

   SRT/ASS should use `actual_audio_start_ms` and `actual_audio_end_ms` for Vietnamese captions when the target is matching dubbed narration.

4. Treat bracket-only non-speech cues separately:
   - do not merge `[Music]`, `[Laughter]`, or similar annotations into speech text
   - either skip TTS and render as ambient subtitle, or keep them as independent non-speech subtitle cues

5. Add invariant checks before rendering:
   - `len(segments) == len(translations)`
   - `len(tts_results) == len(segments)` when pre-synthesized
   - if a normalized segment count differs from cached/raw count, invalidate translations/cache and regenerate from the normalized plan

6. Add a regression test using a VTT with `[Music]` followed by speech:
   - raw parse has separate non-speech and speech cues
   - canonical plan is used for translation/TTS/subtitle
   - generated SRT cue for the first spoken Vietnamese line starts near the synthesized audio start, not one cue later.
