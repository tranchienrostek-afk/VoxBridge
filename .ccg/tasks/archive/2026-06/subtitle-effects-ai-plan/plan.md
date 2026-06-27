# Subtitle Effects AI Plan

## 1. Decision

Build a native ASS/libass subtitle renderer on top of the existing FFmpeg pipeline first. Keep MCP video tools as an optional future adapter, not as the production dependency for the first release.

Why:

- The bundled local `ffmpeg.exe` already supports `--enable-libass`, and `ffmpeg -filters` confirms both `ass` and `subtitles` filters are available.
- ASS is the right format for attractive subtitle typography and light animation: fade, movement, scale, blur, shadow, outline, karaoke timing, and transform tags.
- The current app already calls FFmpeg directly from Python. Native rendering keeps the app local, deterministic, and easier to test.
- MCP servers are useful for agent-assisted workflows, broader VFX, QA, and experimentation, but they add another runtime/service surface if placed directly in the job pipeline.

The design rule is: AI creates a validated `SubtitleEffectPlan` JSON; Python renders it through allowlisted ASS presets; FFmpeg burns the generated `.ass` into video only when the user asks for it.

## 2. Product Shape

Add a compact "Phu de dep" section to the existing dashboard.

User-facing modes:

- `off`: no subtitle render beyond current behavior if we decide to preserve `.srt`.
- `file_only`: export `.srt` and `.ass`; final video remains clean and can still be copied with `-c:v copy`.
- `burn_in`: export files and render styled subtitles into the final MP4. This re-encodes video.

Core controls:

- Output mode: off, file only, burn into video.
- Effects toggle: static subtitle styling versus animated effects.
- AI subtitle director toggle: AI chooses mood/effect/intensity from subtitle content.
- Font size slider.
- Color swatches: primary text, emphasis color, outline, shadow/background.
- Style preset: clean, cinematic, education, coding, dramatic, karaoke, whisper, shout.
- Effect preset: none, fade, soft pop, emphasis pulse, typewriter, karaoke sweep, tiny slide, glow pulse.
- Position: bottom center, top center, middle for special title-like captions.
- Intensity: subtle, medium, vivid. Default should be subtle.

Important UX copy:

- Burn-in subtitles are permanent in the rendered MP4.
- Burn-in is slower because the video must be re-encoded.
- AI effects are constrained for readability.

## 3. Visual Design Rules

Subtitle effects should feel like film typography, not random stickers.

Default readability:

- Bottom center.
- Max two visual lines.
- Strong outline/shadow for contrast.
- Conservative movement.
- No animation on very short cues.
- No large movement for dense education/coding content.

Effect mapping:

- `none`: clean static subtitle.
- `fade`: `\fad(in,out)`.
- `soft_pop`: scale from 96-104% into 100% using `\t`.
- `emphasis_pulse`: one word or whole line briefly changes color/outline/scale.
- `typewriter`: reveal text progressively by splitting a cue into short ASS events; use only for low-density intros, not every sentence.
- `karaoke_sweep`: `\kf` per word/syllable when word timing exists; approximate only as a later phase if only cue-level timing exists.
- `tiny_slide`: small y-offset movement with `\move`, capped to a few pixels.
- `glow_pulse`: small `\blur`/`\bord` transform, capped hard.

Content-aware defaults:

- Education/coding: clear, stable, low motion; emphasize key terms with color.
- Drama: cinematic fade/pop, warmer color choices, rare emphasis pulses.
- Excited/shout/panic: slightly stronger scale/outline, but short.
- Whisper/intimacy: smaller motion, softer color, slower fade.
- Documentary: calm fades, elegant outline/shadow.

## 4. Data Model

Create `app/subtitle_models.py`.

Core types:

- `SubtitleMode`: `off | file_only | burn_in`.
- `SubtitleEffectPreset`: `none | fade | soft_pop | emphasis_pulse | typewriter | karaoke_sweep | tiny_slide | glow_pulse`.
- `SubtitlePosition`: `bottom | top | middle`.
- `SubtitleStylePreset`: `clean | cinematic | education | coding | dramatic | karaoke | whisper | shout`.
- `SubtitleRenderOptions`: user-facing config from form fields.
- `SubtitleCueEffect`: per-cue effect assignment with `idx`, `preset`, `intensity`, `mood`, `rhythm`, `highlight_terms`, `reason`, `confidence`.
- `SubtitleEffectPlan`: validated global style plus cue-level overrides.

Validation:

- Clamp font size, margins, alpha, blur, scale, and intensity.
- Allow only hex colors, convert to ASS `&HAABBGGRR`.
- Reject raw ASS tags from user or AI.
- Reject unknown presets.
- Cap AI per-cue overrides to a percentage of all cues, for example 20%.
- Downgrade all motion effects on cues shorter than 900 ms.

Reuse:

- `DialogueTurn` from `app/cinematic_models.py` should remain the semantic unit.
- Add subtitle-specific metadata outside `DialogueTurn` first to avoid bloating the cinematic model. Later, selected effect metadata can be linked by `turn.idx`.

## 5. Renderer Module

Create `app/subtitle_renderer.py`.

Responsibilities:

- Probe video resolution with `ffprobe`.
- Build `PlayResX` / `PlayResY` for ASS.
- Write `.ass` with `[Script Info]`, `[V4+ Styles]`, and `[Events]`.
- Escape ASS reserved characters in subtitle text.
- Generate bilingual lines, likely Vietnamese primary and English secondary depending user setting.
- Map effect presets to allowlisted ASS override tags.
- Build FFmpeg command for burn-in without letting user/AI control shell arguments.
- Degrade safely to file export if `ass`/`subtitles` filter is unavailable.

Key functions:

- `probe_video_size(ffprobe_exe, video_path) -> tuple[int, int]`.
- `build_subtitle_plan(segments, translations, options, ai_plan=None) -> SubtitleEffectPlan`.
- `write_ass(path, segments, translations, plan, width, height) -> None`.
- `build_burn_in_command(ffmpeg_exe, input_video, ass_path, output_video, quality) -> list[str]`.
- `render_subtitles(ffmpeg_exe, input_video, ass_path, output_video) -> bool`.
- `check_subtitle_capabilities(ffmpeg_exe) -> dict`.

Windows path rule:

- Generate ASS files under the run directory with simple ASCII filenames.
- Escape FFmpeg filter paths carefully; tests should cover paths with spaces.

## 6. AI Subtitle Director

Create `app/subtitle_director.py` or add a small section to `app/ai_director.py`. Prefer a new module if the prompt/schema grows beyond a few functions.

Function:

```python
async def decide_subtitle_effects(
    turns: list[DialogueTurn],
    translations: list[str],
    content_mode: str,
    render_options: SubtitleRenderOptions,
    metrics: dict,
) -> SubtitleEffectPlan:
    ...
```

AI input:

- EN source text.
- VI translation.
- Start/end/duration.
- Content mode.
- Existing emotion/intensity if available.
- Segment density and average cue duration.
- User-selected base style and intensity.

AI output schema:

- `global_mood`: calm, educational, energetic, dramatic, technical, comedic.
- `rhythm`: steady, punchy, slow, fast.
- `base_style`: font size, color family, outline strength, shadow strength.
- `per_cue`: limited list of cue effects with `idx`, `effect`, `intensity`, `highlight_terms`, and short reason.

AI policy:

- AI suggests, backend decides.
- AI cannot make subtitles unreadable.
- AI cannot turn every line into an effect line.
- AI failure means manual/default style is used.
- Cache AI plans by transcript hash, translation hash, content mode, and render options.

## 7. Pipeline Integration

Modify `app/main.py`:

- Add form fields for subtitle options.
- Parse/validate them into `SubtitleRenderOptions`.
- Store options on `Job`.
- Return subtitle artifacts in `Job.to_dict()`:
  - `subtitle_file` for `.srt`.
  - `subtitle_ass_file` for `.ass`.
  - `subtitle_effect_plan_file` for JSON.
  - `styled_video_file` if burn-in output is separate.

Modify `app/dubbing.py`:

- Add optional `subtitle_options`.
- Keep current merge path unchanged when subtitle mode is absent/off.
- Continue writing bilingual `.srt` after successful output.
- If `file_only`, write `.ass` next to `.srt` and return artifact metadata.
- If `burn_in`, merge audio to a temp MP4 first, write `.ass`, then run a second FFmpeg pass with `ass=<file>` into final output.
- Emit progress stage around 94-99%: `rendering_subtitles`.
- On burn-in failure, fail open when possible: keep the audio-dubbed video and expose `.ass` for download.

Parallelization:

- In AI Auto jobs, run subtitle AI planning after translations exist and in parallel with TTS/render steps where safe.
- Do not block video download for subtitle planning.

## 8. Artifacts

Persist under the run/job area:

- `subtitles_bilingual.srt`.
- `subtitles_styled.ass`.
- `subtitle_effect_plan.json`.
- `subtitle_render_report.json`.

Report fields:

- mode.
- renderer backend.
- ffmpeg subtitle capability.
- video resolution.
- number of cues.
- number of animated cues.
- downgrade reasons.
- render duration seconds.
- fallback reason if burn-in failed.

## 9. MCP Research Assessment

Findings:

- `kevinwatt/ffmpeg-mcp-lite` is a small MCP server around FFmpeg. It supports burn-in SRT/ASS/VTT subtitles and exposes style/font-size options such as outline, shadow, background, and glow.
- `KyaniteLabs/mcp-video` is much broader: it wraps FFmpeg with typed tools for subtitles, overlays, filters, fades, effects, transitions, quality checks, release checkpoints, and more than one hundred MCP tools.
- Glama lists multiple FFmpeg/video-oriented MCP servers, but none looks like a dedicated "beautiful subtitle effect engine" that should replace native ASS rendering in this app.

Recommendation:

- Phase 1-5: native ASS/FFmpeg renderer.
- Phase 6: optional `SubtitleRenderBackend` interface:
  - `NativeAssRenderer`.
  - `McpVideoRenderer`, experimental and disabled by default.
- Use MCP for advanced whole-video VFX, QA checkpoints, or agent workflows; do not make it mandatory for normal dubbing jobs.

## 10. Implementation Phases

### Phase 1: Models And Validation

Files:

- Create `app/subtitle_models.py`.
- Create `tests/test_subtitle_models.py`.

Deliverables:

- Dataclasses/enums.
- Hex-to-ASS color conversion.
- Clamp/normalize logic.
- Defaults for education/coding/drama.

Tests:

- Invalid mode falls back safely.
- Invalid color falls back safely.
- AI plan with unknown effect is rejected.
- Too many per-cue effects are capped.

### Phase 2: ASS Writer

Files:

- Create `app/subtitle_renderer.py`.
- Create `tests/test_subtitle_renderer.py`.

Deliverables:

- ASS file generation.
- Bilingual cue rendering.
- Allowlisted effect preset tags.
- ASS escaping.
- Video size probing abstraction.

Tests:

- Generated ASS contains script info, styles, events.
- Vietnamese text is preserved as UTF-8.
- Reserved characters are escaped.
- Each preset produces only allowed tags.
- Short cues downgrade motion.

### Phase 3: Burn-In Integration

Files:

- Modify `app/dubbing.py`.
- Add focused tests, likely `tests/test_subtitle_pipeline.py`.

Deliverables:

- `subtitle_options` argument.
- File-only `.ass` output.
- Burn-in second FFmpeg pass.
- Fail-open fallback.
- Render progress messages.

Tests:

- Current behavior unchanged without options.
- File-only writes `.ass` but does not alter final MP4 path.
- Burn-in builds expected command.
- Capability failure degrades to file-only.

### Phase 4: API And UI

Files:

- Modify `app/main.py`.
- Modify `app/static/index.html`.
- Modify `app/static/app.js`.
- Modify `app/static/style.css`.
- Update `tests/test_static_ui.py` and API tests.

Deliverables:

- Subtitle controls in dashboard.
- Form fields sent to `/api/jobs`.
- Job state exposes subtitle artifacts.
- Result card downloads `.srt` and `.ass`.
- Progress UI handles `rendering_subtitles`.

Tests:

- HTML contains controls.
- JS appends expected form fields.
- API validates modes/colors.
- Job dict includes subtitle artifact fields.

### Phase 5: AI Subtitle Director

Files:

- Create `app/subtitle_director.py` or extend `app/ai_director.py`.
- Add `tests/test_subtitle_director.py`.

Deliverables:

- JSON prompt/schema.
- Validation/clamping.
- Cacheable plan object.
- Integration with AI Auto.
- Artifact persistence.

Tests:

- Valid model output normalizes to a safe plan.
- Malformed model output returns default plan.
- Raw ASS/FFmpeg-like text is rejected.
- Per-cue override cap works.

### Phase 6: Optional MCP Backend

Files:

- Create `app/subtitle_backends.py`.
- Add experimental config flag.

Deliverables:

- Renderer protocol.
- Native backend default.
- MCP backend only if explicitly configured.
- Feature detection and clear fallback.

Tests:

- Default never requires MCP.
- Missing MCP does not break jobs.
- MCP command/tool calls are allowlisted.

## 11. Risks

- Burn-in subtitles re-encode video and can be slower.
- ASS path escaping on Windows can be annoying; keep filenames simple and test path quoting.
- Fonts may render poorly if Windows cannot resolve a Unicode font; bundle or document a font such as Noto Sans later.
- Karaoke effects need word/syllable timing; cue-level timing is not enough for high-quality karaoke.
- Too much motion hurts learning videos and coding tutorials.
- AI can over-style; clamp and sparsify.
- Raw FFmpeg/ASS injection must be blocked.
- Hardcoded subtitles cannot be disabled in the player.

## 12. Verification Strategy

Fast tests:

- Dataclass validation and conversion.
- ASS string generation.
- Command builder correctness.
- UI field presence.
- API parsing.
- AI validation with monkeypatched `ai_client`.

Smoke tests:

- Generate a tiny synthetic MP4 and burn one `.ass` cue if FFmpeg is available.
- Use `ffprobe` to verify output duration and video stream.

Manual acceptance:

- One education/coding video: subtitles should stay stable and readable.
- One dramatic/energetic clip: AI should use effects sparingly.
- Toggle off should preserve existing output behavior.
- File-only should provide downloadable `.ass`.
- Burn-in should produce styled MP4 and warn about slower processing.

## 13. First Slice

The strongest first shippable slice:

1. Add subtitle models and validation.
2. Add ASS generation with manual controls.
3. Add file-only `.ass` export.
4. Add burn-in behind an explicit opt-in.
5. Add UI controls.
6. Add AI planner only after manual renderer is proven.

This gives visible value quickly while keeping the risky AI/VFX layer behind guardrails.

