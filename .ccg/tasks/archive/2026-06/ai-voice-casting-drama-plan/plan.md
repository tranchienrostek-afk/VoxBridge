# AI Voice Casting Drama Dubbing Plan

## 1. Decision

Build the feature as a cinematic production layer:

1. Build or enrich an `EpisodePlan`.
2. Infer character/speaker identity and performance direction from the whole subtitle set.
3. Build a deterministic `VoiceCast`.
4. Build a per-line `TurnPerformancePlan`.
5. Refactor TTS so each synthesis task receives an immutable voice directive.

Do not implement per-line voice by calling `set_preset_voice()` before each segment. Current TTS runs many segments in parallel; changing a module-global voice while tasks are queued would create real race conditions and wrong voices.

The target architecture is: AI decides semantic intent, backend validates and assigns allowed voices, TTS receives a per-turn directive, and the pipeline fails open to the current single-voice behavior when uncertain.

## 2. Product Behavior

Add a "Long tieng da nhan vat" / "TV-drama multi-voice" option.

It should only be offered when:

- `content_mode == drama`.
- `tts_engine == vieneu`.
- `clone_voice` is off, at least in the first implementation phase.

Modes:

- `off`: current global voice behavior.
- `auto`: AI infers characters and voice cast automatically.
- `review`: AI infers characters and proposes cast, user can override before TTS continues.

User controls:

- Enable multi-voice drama dubbing.
- Choose strictness: conservative, balanced, expressive.
- Choose fallback voice.
- Allow or disallow reusing the same voice for multiple characters.
- Optional per-character override after AI plan is generated.
- Optional "continue automatically if confidence is high".

Progress stages:

- `analyzing_characters`: AI scans subtitles/translations.
- `casting_voices`: system maps characters to preset voices.
- `awaiting_cast_review`: only in review mode.
- `translating` / `dubbing`: current stages continue.

Artifacts:

- `episode_plan.json`.
- `character_inference.json`.
- `voice_cast.json`.
- `turn_performance_plan.json`.
- `voice_cast_qc.json`.

## 3. Data Models

Create `app/voice_models.py`.

Core models:

- `VoiceProfile`
  - `name`.
  - `gender`.
  - `age_tags`.
  - `tone_tags`.
  - `energy_tags`.
  - `description`.
  - `is_default`.

- `CharacterInference`
  - `character_id`.
  - `name`.
  - `aliases`.
  - `gender`.
  - `age_range`.
  - `register`.
  - `personality_tags`.
  - `confidence`.
  - `evidence_turn_indices`.

- `TurnInference`
  - `turn_idx`.
  - `character_id`.
  - `gender`.
  - `age_range`.
  - `emotion`.
  - `intensity`.
  - `tone`.
  - `register`.
  - `confidence`.
  - `evidence`.

- `VoiceCastEntry`
  - `character_id`.
  - `voice_name`.
  - `match_score`.
  - `match_reasons`.
  - `fallback_used`.
  - `user_overridden`.

- `VoiceCast`
  - `entries`.
  - `summary`.
  - `source`: `ai|manual|mixed`.

- `VoiceDirective`
  - `turn_idx`.
  - `voice_name`.
  - `emotion`.
  - `intensity`.
  - `tone`.
  - `speed_factor`.
  - `energy_strength`.
  - `pitch_shift_semitones`.
  - `confidence`.

- `TurnPerformancePlan`
  - `directives: dict[int, VoiceDirective]`.
  - `characters`.
  - `voice_cast`.
  - helper `directive_for(idx)`.

Keep `Character` and `DialogueTurn` in `app/cinematic_models.py` stable. Enrich them through artifacts rather than forcing all voice-specific fields into the existing schema immediately.

## 4. Voice Profile Catalog

The current VieNeu metadata is too sparse for high-quality casting. Add a normalized catalog layer in `app/voice_cast.py`.

Initial mapping:

- Ngoc Lan: female, gentle, warm, adult, low-medium energy.
- Gia Bao: male, smooth, calm, adult, medium energy.
- Thai Son: male, strong, firm, adult, high energy.
- Duc Tri: male, clear, neutral, adult, medium energy.
- My Duyen: female, smooth, warm, adult, medium energy.
- Truc Ly: female, youthful, bright, young, medium-high energy.
- Xuan Vinh: male, cheerful, playful, young/adult, high energy.
- Trong Huu: male, knowledgeable, mature, formal, low-medium energy.
- Binh An: male, calm, composed, adult/mature, low energy.
- Ngoc Linh: female, bright, default, young/adult, medium energy.

The catalog should be deterministic and versioned. AI may use the catalog as context, but it does not get to invent unsupported voice names.

## 5. Speaker And Character Inference

### Subtitle-Only Baseline

Create `app/diarization.py` for text-only hints:

- Detect line prefixes like `-`, speaker labels, bracketed names, and alternating dialogue.
- Use time gaps to infer possible scene/turn boundaries.
- Assign temporary labels such as `speaker_A`, `speaker_B`.
- Mark confidence as low or medium, never high unless speaker labels are explicit.

Create `app/casting_director.py` for AI inference:

- Input:
  - full or batched `EpisodePlan`;
  - Vietnamese translations;
  - optional English source text;
  - timing/duration;
  - text-only speaker hints;
  - voice catalog.

- Output JSON:
  - characters;
  - per-turn speaker assignment;
  - gender/age/register;
  - emotion/intensity/tone;
  - evidence and confidence.

Batching:

- Use overlapping batches of roughly 40-60 lines.
- First batch proposes characters.
- Later batches receive the known cast list and should reuse existing `character_id` unless a new character is strongly indicated.
- A merge pass deduplicates characters across batches.

Validation:

- Unknown `character_id` becomes `unknown`.
- Unknown emotion becomes `neutral`.
- Intensity/confidence clamp to `0.0-1.0`.
- Age/gender/tone values must be allowlisted.
- If the AI returns unusable JSON, keep current single-voice behavior.

### Optional Audio/Video Enhancement

Later optional enhancement:

- Use speaker diarization from source audio if a library such as pyannote or NeMo is available.
- Use audio clusters to improve speaker consistency.
- Use average pitch/energy per cluster as hints for gender/age/intensity.
- Fail open to subtitle-only inference if audio diarization is unavailable.

This should not be a hard dependency for the first implementation because local Windows/offline setups are fragile for diarization stacks.

## 6. Voice Casting Algorithm

Create `app/voice_cast.py`.

Process:

1. Normalize available VieNeu voices into `VoiceProfile`.
2. Score each character against each voice.
3. Prefer gender match first.
4. Then age/register/tone match.
5. Then emotion/intensity range.
6. Avoid assigning the same voice to two characters who appear close together if alternatives exist.
7. If characters exceed voice count, allow reuse with mild pitch/tone variation and choose characters that rarely overlap.

Scoring inputs:

- Character gender and age.
- Character register/personality.
- Turn intensity distribution.
- Scene adjacency: who speaks near whom.
- User overrides.

Output:

- `VoiceCast`.
- `TurnPerformancePlan`.

Fallback:

- If no confident character/voice match, use the user fallback voice or default VieNeu voice.
- If `tts_engine=edge_tts`, disable multi-voice and explain in UI that edge_tts currently has one fixed voice in this app.

## 7. Safe TTS Refactor

Current risk:

- `set_preset_voice()` mutates `_T_CODES/_T_TOK`.
- `synthesize_tts_parallel()` schedules many segment tasks concurrently.
- Calling `set_preset_voice()` per segment would race.

Recommended refactor:

- Add a per-call `VoiceDirective` argument:
  - `synthesize_tts(text, outfile, engine="vieneu", voice_directive=None)`.
  - `synthesize_and_fit(..., voice_directive=None)`.
  - `synthesize_tts_parallel(..., performance_plan=None)`.

- Resolve voice codes per task:
  - Add `resolve_voice_codes(voice_name)` that loads immutable `(codes, token)` from `_load_preset_voice()`.
  - Cache by voice name.
  - Do not write `_T_CODES/_T_TOK` for multi-voice tasks.

- Change pool submit payload:
  - old: `(outfile, text)`;
  - new: `(outfile, text, codes, token)`.

- Worker uses task-local voice:
  - `_engine_synth(engine, codes, token, outfile, text)`.

- Cache filenames must include voice identity:
  - old: `temp_vi_{idx}.wav`;
  - new for multi-voice: `temp_vi_{idx}_{voice_slug}.wav`.

- Keep old global voice path for non-drama/default mode to reduce blast radius.

Process pool note:

- If current process-pool initializer locks one voice per process, multi-voice should force the thread-pool path or use a per-task payload path proven safe by tests.
- In the first implementation, explicitly force/require thread pool for multi-voice.

Clone voice:

- Disable global clone voice in first multi-voice slice.
- Later, per-character clone can be added only after source speaker diarization and per-character reference extraction are stable.

## 8. Pipeline Integration

Modify `app/main.py`:

- Add form fields:
  - `multi_voice_cast`.
  - `voice_cast_mode`.
  - `voice_cast_strictness`.
  - `voice_fallback`.
  - optional `voice_cast_overrides`.

- Job fields:
  - `multi_voice_cast`.
  - `voice_cast_mode`.
  - `voice_cast_artifact`.
  - `performance_plan_artifact`.

Modify `run_job()`:

- After segments and translations are available:
  - if drama + multi-voice:
    - build `EpisodePlan`;
    - run text diarization hints;
    - run `casting_director`;
    - build deterministic `VoiceCast`;
    - persist artifacts;
    - pass `TurnPerformancePlan` into `dub_video()`.

Modify `app/dubbing.py`:

- Add `performance_plan` optional argument to `dub_video()`.
- Pass it into `synthesize_tts_parallel()`.
- Preserve behavior when absent.

Manual/review mode:

- If `voice_cast_mode=review`, pause after `voice_cast.json` and expose a correction endpoint:
  - `POST /api/jobs/{job_id}/voice-cast`.
- This mirrors the existing manual translation pause pattern.

## 9. UI Design

In `app/static/index.html`:

- Add a drama-only panel:
  - title: "Long tieng da nhan vat".
  - toggle: "AI phan vai va chon giong tung nhan vat".
  - mode: auto / review before TTS.
  - strictness: safe / balanced / expressive.
  - fallback voice dropdown.

In `app/static/app.js`:

- Show the panel only when `content_mode=drama`.
- Disable `clone_voice` and global voice dropdown when multi-voice is on.
- Append form fields to `/api/jobs`.
- Handle new `awaiting_cast_review` state.
- Render a cast table:
  - character label/name;
  - gender/age;
  - assigned voice;
  - confidence;
  - override dropdown.

In `app/static/style.css`:

- Keep it compact and operational.
- Use a dense table/list, not a marketing card.
- Keep mobile layout single-column.

## 10. Tests

### Model Tests

Create `tests/test_voice_models.py`:

- JSON round-trip for `VoiceCast` and `TurnPerformancePlan`.
- Clamp intensity/confidence.
- Reject invalid voice names.
- Default directive returns fallback voice.

### Voice Cast Tests

Create `tests/test_voice_cast.py`:

- Female young character maps to a female/youthful voice when available.
- Mature formal male maps to a mature/formal male voice.
- Two characters speaking adjacent lines should not receive the same voice if alternatives exist.
- More characters than voices degrades by reuse with warnings.

### AI Director Tests

Create `tests/test_casting_director.py`:

- Mock `ai_client.chat_json`.
- Valid JSON becomes normalized inference.
- Invalid JSON returns empty/default plan.
- Unknown character id is dropped or mapped to unknown.
- Unknown emotion/tone is clamped to neutral.

### TTS Race Tests

Create or extend `tests/test_dub_helpers.py`:

- Monkeypatch worker to record received voice names/codes.
- Run concurrent synthesis tasks with different `VoiceDirective`.
- Assert no call to `set_preset_voice()` occurs in multi-voice path.
- Assert temp filenames differ by voice slug.

### Pipeline Tests

Extend `tests/test_cinematic.py` or create `tests/test_multi_voice_pipeline.py`:

- Drama + multi-voice generates `episode_plan`, `voice_cast`, and `turn_performance_plan`.
- Non-drama/default mode does not invoke casting.
- `edge_tts` disables multi-voice safely.

### UI/API Tests

Update static/API tests:

- HTML contains drama multi-voice controls.
- JS submits `multi_voice_cast` only when enabled.
- `/api/jobs` validates multi-voice form fields.
- Job dict exposes cast artifact fields.

## 11. Guardrails

- Multi-voice only in drama mode for first release.
- VieNeu only for first release.
- Clone voice disabled for multi-voice first release.
- AI may infer but cannot invent voice names.
- Backend validates every AI field.
- Confidence below threshold falls back to safe voice.
- UI should expose uncertainty rather than pretending character inference is perfect.
- Do not block the whole job because one line cannot be assigned.
- Persist all artifacts for review/debug.
- Add QC warnings for:
  - unknown speaker;
  - low confidence character assignment;
  - reused voice in adjacent dialogue;
  - unsupported engine;
  - fallback voice used.

## 12. First Shippable Slice

The best first slice is not full audio diarization. It should be:

1. `voice_models.py`.
2. deterministic `voice_cast.py` catalog and scorer.
3. AI subtitle/translation character inference in `casting_director.py`.
4. safe per-call voice directive refactor for VieNeu thread pool.
5. drama-only UI toggle.
6. artifact persistence and QC warnings.

This gives the user the visible "many characters, many voices" effect while keeping the risky parts controlled.

