# Cinematic English-to-Vietnamese Dubbing Design

**Status:** Draft for user approval before implementation planning  
**Date:** 2026-06-27  
**Goal:** Design the most natural English-to-Vietnamese dubbing system for TV drama and film-grade dialogue, compare it with the current repo, and define precise improvements to evolve the current system.

## 0. Objective Traceability

| User requirement | Evidence in this spec |
| --- | --- |
| Propose the strongest solution for English-to-Vietnamese TV-drama dubbing | Sections 1, 2, and 3 define the cinematic target, success gates, and full production architecture. |
| Think beyond ordinary translation quality | Sections 3.2-3.8 move quality from segment translation to scene, character, performance, lip-sync, mix, and QC. |
| Compare with the current solution | Section 4 separates current strengths from TV-drama blockers. |
| Improve the current solution precisely | Section 5 maps improvements to current modules and new modules. |
| Keep the solution grounded in the existing repo | Sections 1.1, 4, 5, and 6 keep the current rendering engine and define an incremental first slice. |
| Treat this as film-industry grade, not course-video grade | Sections 2, 3.7, 3.8, and 7 define release gates, cinematic mix, review workflow, and risks. |

## 1. North Star

The target is not "translate video audio." The target is a Vietnamese drama dub that feels performed, cast, mixed, and reviewed like a professional localization release.

For film and TV, quality is judged at the level of scene, character, relationship, performance, lip timing, and final mix. The current repo already has a strong segment-level rendering engine. The correct strategy is to keep that engine and add a cinematic planning, adaptation, casting, timing, mix, and QC layer around it.

## 1.1 Strategic Options Considered

Three paths were considered:

1. **Improve the current segment pipeline only.**  
   This is fastest: better prompts, better TTS parameters, and stricter fit-refine rules. It would improve lecture and YouTube output, but it cannot solve character identity, pronoun continuity, overlapping drama dialogue, lip-sync by shot, or film mix. It is not enough for TV drama.

2. **Replace everything with end-to-end speech-to-speech dubbing.**  
   This can be expressive, but it is harder to control, audit, adapt culturally, and review line by line. For premium Vietnamese drama, black-box speech translation is risky because the product needs stable character voices, Vietnamese relationship language, legal review, editability, and human approval.

3. **Keep the current renderer and add a cinematic production layer.**  
   This is the recommended path. The repo already has useful primitives: subtitle/ASR ingest, duration-budgeted translation, VieNeu/edge_tts synthesis, prosody matching, fit-refine, overlay, and merge. The missing value is upstream and downstream: scene/character planning before TTS, and mix/QC/review after TTS.

Recommendation: choose option 3. It gives the most leverage because it preserves working code while changing the quality unit from anonymous segment to character performance inside a scene.

## 2. Success Criteria

A release-quality episode must satisfy these gates:

- No missing spoken line.
- Character voices remain stable unless a cast decision changes them.
- Vietnamese pronouns and relationship tone remain consistent across scenes and episodes.
- Close-up dialogue starts within roughly 80-120 ms of the intended visual speech onset.
- Loose on-screen dialogue stays within roughly 200 ms.
- Off-screen dialogue may be looser, but must preserve dramatic rhythm.
- Close-up lines should not exceed about 1.18x tempo stretch without explicit approval.
- No final line should exceed about 1.35x tempo stretch for release.
- Intentional overlaps are preserved; accidental overlaps are flagged.
- Hero-scene dialogue is human-reviewed.
- Final mix passes loudness, clipping, intelligibility, and music/effects balance checks.

## 3. Ideal Cinematic Architecture

### 3.1 Ingest And Asset Audit

Inputs:

- Source video.
- English subtitle or script if available.
- Source audio.
- M&E stem if available.
- Character list, glossary, episode/season memory, prior approved translations.

Outputs:

- Source transcript aligned to time.
- Audio asset inventory.
- Scene/shot candidates.
- Availability report for subtitles, M&E, dialogue isolation quality, and visual lip-sync confidence.

The current repo already has video download, subtitle detection, subtitle parsing, and Whisper/faster-whisper fallback. For drama, this stage must become an audit, not only extraction.

### 3.2 Episode Plan

Create an `EpisodePlan` artifact:

- `Scene`: dramatic unit, location, time, mood.
- `Shot`: camera/visual unit, close-up/wide/off-screen classification.
- `Character`: persistent identity across the episode.
- `DialogueTurn`: one spoken turn with speaker, text, timing, overlaps, shot visibility, emotion, and lip-sync class.
- `EmotionBeat`: anger, fear, sarcasm, intimacy, whisper, sob, shout, panic, calm, comedic timing.

This is the central upgrade. The current system treats lines as anonymous segments. Drama must treat each line as a character performance inside a scene.

### 3.3 Character Voice Casting

Create a `VoiceCast`:

- One Vietnamese voice identity per character.
- Stable voice selection across episode and season.
- Per-character register: age, gender presentation, social status, roughness, warmth, speed, intensity range.
- Fallback policy when a voice engine fails.

The current global `voice` / `clone_voice` path is acceptable for lectures but breaks drama. A five-character scene cannot sound like one narrator.

### 3.4 Dialogue Adaptation

Use a two-pass text pipeline:

1. Meaning draft: preserve intent, facts, names, plot.
2. Dubbing adaptation: rewrite for natural Vietnamese speech, character relationship, mouth timing, emotional beat, and duration budget.

The adaptation engine must operate by scene, not isolated segment. It needs access to:

- Previous and next lines.
- Speaker and listener.
- Relationship memory.
- Pronoun policy.
- Glossary and name pronunciation.
- Lip-sync class.
- Target duration and allowed looseness.

This stage should generate 2-4 candidates for difficult lines. Candidate scoring should prefer natural performance and meaning preservation before tempo stretching.

### 3.5 Timing And Lip-Sync Planning

Each `DialogueTurn` gets a timing policy:

- `tight_closeup`: strict onset/offset, low tempo stretch, prioritize rewrite.
- `normal_onscreen`: moderate sync tolerance.
- `offscreen`: protect dramatic rhythm over mouth match.
- `background_or_overlap`: preserve lane and intelligibility, allow lower prominence.
- `narration`: current segment fit behavior is mostly fine.

The system should use rephrasing first, then TTS speed control, then limited audio stretch. Heavy time stretching should be a QC warning, not a normal path.

### 3.6 Expressive Synthesis And Take Selection

The synthesis interface should accept:

- Text.
- Character voice.
- Emotion direction.
- Intensity.
- Speaking pace.
- Pause plan.
- Target duration.
- Lip-sync class.

For each important line, generate multiple takes. Score them by:

- Duration fit.
- Naturalness.
- Emotional match.
- Voice consistency.
- Audio defects.
- Sync offset.

The current VieNeu/edge_tts path can remain as adapters, but the public interface should become `SpeechSynthesizer.synthesize_take(turn, voice, direction)`.

### 3.7 Cinematic Mix

Preferred mix path:

- Use M&E stem when available.
- Build a Vietnamese dialogue stem.
- Match room tone and reverb to scene space.
- Preserve music/effects instead of simply ducking the full original audio.
- Normalize final loudness and true peak.

Fallback path:

- Use source separation when M&E is not available.
- Use the current sidechain ducking only as an emergency fallback.

### 3.8 QC And Review Workflow

Persist and review every important artifact:

- Transcript.
- EpisodePlan.
- VoiceCast.
- Adaptation candidates.
- Selected take.
- Timing metrics.
- Mix metrics.
- Reviewer decisions.

QC must produce blocking/warning/info findings:

- Missing line.
- Unassigned speaker.
- Voice inconsistency.
- Pronoun inconsistency.
- Translation adequacy issue.
- Unnatural Vietnamese line.
- Tempo overflow.
- Lip offset.
- Accidental overlap.
- Clipping.
- Loudness violation.
- Low dialogue intelligibility.

## 4. Current Repo Comparison

### 4.1 What Already Works Well

- `app/dub_helpers.py` has practical segmenting, subtitle parsing, VieNeu/edge_tts TTS, silence trimming, time stretch, overlay, bilingual SRT, and sidechain filter.
- `app/dubbing.py` has async orchestration, parallel TTS, pre-synthesized result support, and a fit-refine loop.
- `app/ai_director.py` has AI config selection, duration-budgeted translation, text-level judge/refine, and tighter retranslation for overflow lines.
- `app/prosody.py` makes the right linguistic decision: transfer energy/loudness/onset, but do not copy English F0 because Vietnamese tones carry lexical meaning.
- `app/main.py` already overlaps subtitle analysis, video download, and TTS warmup in AI Auto mode.
- `tests/test_fit_refine.py` protects important fit-refine behavior.

### 4.2 What Blocks TV-Drama Quality

- No speaker diarization.
- No persistent character identity.
- No per-character voice cast.
- No scene or shot model.
- No close-up/off-screen lip-sync classification.
- No line-level emotion or acting direction.
- No relationship memory for Vietnamese pronouns and register.
- No scene-level adaptation; translation is still mostly segment/batch based.
- No proper overlapping dialogue lanes.
- Global `MAX_TEMPO = 1.5` is too blunt for close-up drama.
- Static `SIDECHAIN_FILTER` is not a professional final mix strategy.
- Jobs and artifacts are not durable enough for episode-scale production.
- QC is partial: current text judge and tempo overflow are useful, but not enough for release.

## 5. Precise Improvement Plan

### Phase 1: Cinematic Metadata Foundation

Add:

- `app/cinematic_models.py`
- `app/artifacts.py`

Implement:

- `EpisodePlan`, `Scene`, `Shot`, `Character`, `DialogueTurn`, `EmotionBeat`, `LipSyncClass`, `Take`, `QcMetric`.
- JSON artifact persistence under each run directory.
- A converter from current `segments` into `DialogueTurn` with unknown speaker and default lip-sync class.

Modify:

- `app/dubbing.py` to optionally accept `EpisodePlan`.
- `app/main.py` to expose artifact paths and preserve them after failures.

Value:

- Creates the skeleton needed for every later improvement without replacing the current renderer.

### Phase 2: Drama Adaptation Mode

Modify:

- `app/ai_director.py`
- Prompt templates in `app/dub_helpers.py`

Implement:

- Add `cinematic` or `drama` content mode.
- Scene-level adaptation prompt.
- Character relationship and pronoun memory.
- Candidate generation for hard lines.
- Candidate scoring using meaning, naturalness, duration, and lip class.

Value:

- Biggest quality jump per unit of code, because Vietnamese dialogue naturalness is the core bottleneck.

### Phase 3: Speaker And Voice Cast

Add:

- `app/diarization.py`
- `app/voice_cast.py`

Modify:

- `app/dubbing.py`
- `app/dub_helpers.py`

Implement:

- Speaker ID per dialogue turn.
- Manual correction hook for speaker-to-character mapping.
- VoiceCast artifact.
- Per-turn voice selection.
- Refactor global `set_preset_voice` / `set_clone_voice` toward per-character synthesis config where the engine allows it.

Value:

- Moves output from narrator-like dubbing to actual cast performance.

### Phase 4: Performance Direction And Take Selection

Add:

- `app/performance.py`

Modify:

- `app/prosody.py`
- `app/dub_helpers.py`
- `app/dubbing.py`

Implement:

- Emotion/intensity tags per line.
- Pause plan per line.
- Multiple generated takes for important lines.
- Take scoring and selected-take artifact.
- Keep energy/loudness/onset transfer; still avoid raw F0 transfer.

Value:

- Makes the dub sound acted rather than read.

### Phase 5: Lip-Sync And Overlap Engine

Add:

- `app/alignment.py`

Modify:

- `app/dub_helpers.py`
- `app/dubbing.py`

Implement:

- `LipSyncPolicy` per line.
- Replace one global tempo policy with class-specific caps.
- Score onset/offset drift.
- Rewrite-before-stretch loop for close-up lines.
- Multi-lane overlay for intentional overlapping dialogue.

Value:

- Protects visual believability and dramatic rhythm.

### Phase 6: Film Mix And QC

Add:

- `app/mix.py`
- `app/qc.py`

Modify:

- Final merge path in `app/dubbing.py`
- UI/API job output in `app/main.py`

Implement:

- Dialogue stem export.
- M&E stem input when available.
- Source separation hook when no M&E exists.
- Room tone and reverb matching hooks.
- Loudness/true-peak/clipping checks.
- QC report artifact.
- Blocking release gates.

Value:

- Turns the pipeline from a demo dub into a delivery workflow.

## 6. First Implementation Slice

The first slice should be small enough to ship safely but aligned with the full goal:

1. Add cinematic data models.
2. Persist artifacts.
3. Convert current segments into `DialogueTurn`.
4. Add `drama` content mode.
5. Add QC metrics for missing lines, tempo overflow, and voice assignment.
6. Keep current rendering behavior unchanged unless the new mode is enabled.

This produces immediate value and gives later phases a stable schema.

## 7. Risk Register

- Voice cloning rights: actor voice cloning needs explicit permission and auditability.
- Vietnamese tone damage: aggressive pitch manipulation or tempo compression can reduce intelligibility.
- Cultural adaptation risk: literal translation can preserve words while destroying scene intent.
- Pronoun drift: Vietnamese relationship terms can break continuity if not tracked.
- Source quality ceiling: no system can fully recover a bad mix without clean stems or strong separation.
- Cost and latency: multi-take generation and QC increase compute.
- Human workflow: fully automatic release is risky for premium drama; hero scenes need review.

## 8. References

- Netflix dubbing creative guidelines for films and series: https://partnerhelp.netflixstudios.com/hc/en-us/articles/11220839130771-Dubbing-Creative-Guidelines-Films-Series-English
- Netflix sound mix specifications and best practices: https://partnerhelp.netflixstudios.com/hc/en-us/articles/360001794307-Netflix-Sound-Mix-Specifications-Best-Practices-v1-6
- EBU R128 loudness normalization: https://tech.ebu.ch/publications/r128
- ITU-R BS.1770 loudness and true-peak recommendation: https://www.itu.int/rec/R-REC-BS.1770
- pyannote.audio speaker diarization toolkit: https://github.com/pyannote/pyannote-audio
- PySceneDetect scene detection: https://www.scenedetect.com/
- Meta Seamless expressive speech translation research: https://ai.meta.com/research/publications/seamless-multilingual-expressive-and-streaming-speech-translation/

## 9. Approval Gate

This design is ready for user review. Implementation planning should start only after the user approves this direction or chooses a narrower first slice.

## 10. Implementation Approval Checklist

Approve this design for implementation planning only if these decisions are acceptable:

- Strategic direction: keep the current renderer and add the cinematic production layer, instead of replacing the whole pipeline.
- First slice: start with metadata models, artifact persistence, `drama` mode, segment-to-`DialogueTurn` conversion, and basic QC metrics.
- Compatibility: current lecture/course dubbing behavior remains unchanged unless cinematic/drama mode is enabled.
- Deferred scope: diarization, per-character voice casting, multi-take synthesis, lip-sync lanes, and film mix are planned as later phases after the metadata foundation exists.
- Quality posture: premium drama output requires review/QC gates; the system should not claim fully automatic release-grade dubbing for hero scenes.

Once these are approved, the next artifact should be an implementation plan for Phase 1 with tests first.
