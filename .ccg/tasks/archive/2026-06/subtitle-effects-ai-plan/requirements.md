# Subtitle Effects AI Planning Requirements

## User Goal

Build a detailed plan for a beautiful subtitle-effects feature in the existing video dubbing app.

The feature should allow users to:

- Turn video subtitles on or off.
- Choose whether subtitles are only exported as files or burned into the final video.
- Configure subtitle size, color, outline, shadow, background, position, font, and animation/effect.
- Enable AI analysis so the app reads subtitle/transcript content and chooses effects with suitable intensity, mood, rhythm, and timing.
- Keep subtitles readable and attractive instead of turning the video into noisy decoration.
- Research whether there are MCP tools or repos specialized in strong video effects that could be used.

## Repository Context

- Backend is a FastAPI app in `app/main.py`.
- The main video pipeline lives in `app/dubbing.py`.
- Current pipeline extracts/parses subtitles or transcribes audio, translates, synthesizes Vietnamese TTS, overlays audio, merges final video, and writes a bilingual `.srt`.
- `app/ai_director.py` already has a fail-open AI pattern: the AI proposes config, backend validates/clamps, and default config is used if AI fails.
- `app/cinematic_models.py` already has `DialogueTurn`, `EmotionBeat`, `LipSyncClass`, and `intensity`, which can be reused for subtitle effect planning.
- Frontend is static HTML/CSS/JS under `app/static/`.
- No `.ccg/spec/` directory exists.

## Constraints

- Current video/audio behavior should remain unchanged unless subtitle effects are explicitly enabled.
- AI must not produce raw shell commands, raw FFmpeg filtergraphs, raw ASS override blocks, or filesystem paths.
- Burn-in subtitles require video re-encoding and must be opt-in.
- Exported `.srt` should remain available for normal player subtitles.
- The implementation should be testable without rendering full videos for every test.

