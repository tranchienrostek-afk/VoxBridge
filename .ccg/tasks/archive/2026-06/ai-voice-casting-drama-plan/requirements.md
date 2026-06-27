# AI Voice Casting Drama Dubbing Requirements

## User Goal

Build a plan for a premium TV-drama dubbing feature.

When the app receives Vietnamese subtitles/translations, AI should scan the whole subtitle set and infer:

- Which character or speaker says each line.
- Likely gender.
- Likely age range.
- Emotional state.
- Intensity.
- Tone/register.
- Voice/performance direction.

Then the system should select voice parameters for each line from the available local voice library, so a dubbed video can switch voices across multiple characters naturally.

This feature applies when the user selects a TV-drama / film dubbing mode.

## Current Repo Facts

- `app/main.py` currently stores `tts_engine`, `clone_voice`, `voice`, `content_mode`, and `ai_auto` as global job-level fields.
- `app/dubbing.py` runs TTS in parallel per segment, but passes one global engine/prosody/max tempo.
- `app/dub_helpers.py` currently has `synthesize_tts(text, outfile, engine)` without per-call voice.
- `set_preset_voice(name)` and `set_clone_voice(ref)` mutate module-global voice state for the VieNeu thread pool.
- That global state is unsafe for per-line multi-voice synthesis because multiple segment TTS tasks run concurrently.
- `app/cinematic_models.py` already has `Character`, `DialogueTurn`, `EmotionBeat`, `LipSyncClass`, `EpisodePlan`, and `intensity`.
- The existing cinematic design already names speaker diarization and per-character voice cast as the next phase.
- Current VieNeu voice catalog contains 10 presets:
  - Ngoc Lan: female, gentle.
  - Gia Bao: male, smooth.
  - Thai Son: male, strong.
  - Duc Tri: male, clear.
  - My Duyen: female, smooth.
  - Truc Ly: female, youthful.
  - Xuan Vinh: male, cheerful.
  - Trong Huu: male, knowledgeable.
  - Binh An: male, calm.
  - Ngoc Linh: female, bright, default.

## Constraints

- Existing lecture/default dubbing behavior should remain unchanged.
- Multi-voice must be opt-in and primarily visible for `content_mode=drama`.
- AI output must be JSON and validated/clamped server-side.
- AI must not choose arbitrary runtime code, filesystem paths, raw audio filters, or unsupported voice names.
- If speaker inference or voice casting fails, the job should continue with a safe fallback voice.
- The system must avoid race conditions while synthesizing multiple voices in parallel.

