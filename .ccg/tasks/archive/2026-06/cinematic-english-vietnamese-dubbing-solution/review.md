# Multi-Model Analysis Summary

Both external model analyses agreed on the same direction:

- Keep the current repo as a useful rendering engine.
- Add a cinematic planning layer before synthesis: episode, scene, shot, character, dialogue turn, emotion beat, lip-sync class, voice cast.
- Add a professional adaptation layer: scene-level Vietnamese dialogue rewriting, character/register continuity, glossary, pronouns, and duration/syllable budgets.
- Add expressive per-character synthesis and take selection rather than one global voice/config per video.
- Add lip-sync and overlap policies by shot type instead of one global tempo cap and shift-forward overlay.
- Add film mix and delivery QC: M&E/stems when available, source separation fallback, room/reverb matching, loudness/true-peak gates, missing-line and sync metrics.

Current repo strengths identified:
- Practical segment pipeline and subtitle parsing.
- Parallel VieNeu TTS with edge_tts fallback.
- Duration-budgeted AI translation.
- Fit-refine loop for lines that exceed tempo cap.
- Prosody matching by energy/loudness/onset while avoiding English F0 transfer.
- AI auto flow that overlaps text-only reasoning, download, and TTS warmup.

Main blockers for TV-drama grade:
- No speaker diarization or character identity.
- No per-character voice casting.
- No line-level emotion/direction.
- No scene-aware adaptation or relationship/pronoun memory.
- No lip-sync model based on visible mouth/shot class.
- No lane-based overlapping dialogue handling.
- No M&E/stem/reverb/room-tone workflow.
- No persisted QC gates or production review workflow.

Suggested next phase:
- Present the solution to the user for approval.
- Design spec written to `docs/superpowers/specs/2026-06-27-cinematic-dubbing-design.md`.
- Design spec committed as `83ed25e docs: add cinematic dubbing design spec`.
- Strategy comparison added and committed as `3dc083e docs: clarify cinematic dubbing strategy`.
- Objective traceability audit added and committed as `59cd13f docs: trace cinematic dubbing requirements`.
- Implementation approval checklist added and committed as `b997bed docs: add cinematic dubbing approval checklist`.
- If approved, turn it into an implementation plan starting with a narrow Phase 1: cinematic metadata schema, artifact persistence, drama content mode, and QC metrics that can be added without replacing the rendering engine.
