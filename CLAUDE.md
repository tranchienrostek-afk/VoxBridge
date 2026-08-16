# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A tool that downloads a single Udemy (Business/`fpt.udemy.com`) lecture and auto-dubs it from English into Vietnamese with AI (Whisper transcription → manual Claude translation or Google Translate fallback → VieNeu-TTS with edge_tts fallback), then mixes the Vietnamese voice over the original audio with sidechain ducking. UI text, logs, and code comments are in Vietnamese.

There are **two parallel front-ends over the same pipeline**:

1. **Root-level CLI scripts** (Windows-first, standalone) — `udemy_downloader.py`, `dub_video.py`, driven by the `.bat` files. Synchronous, run in the current working directory, bundle `ffmpeg.exe`.
2. **`app/` FastAPI web service** (Dockerized) — `app/downloader.py` + `app/dubbing.py` are async refactors of the two root scripts, wrapped by `app/main.py` with a job queue, SSE progress streaming, and a static web UI (`app/static/`).

**Shared helpers**: `app/dub_helpers.py` contains logic used by both front-ends (TTS, segmentation, overlay, translation I/O) to avoid code drift.

The root scripts are excluded from the Docker image (see `.dockerignore`). Changes to pipeline behavior usually need to be made in **`app/dub_helpers.py`** (shared logic) or in **both** the root script and its `app/` counterpart if the logic is front-end-specific.

## Commands

### Web app (primary, Docker)
```bash
docker-compose up --build        # serves on http://localhost:8899 (container port 8000)
```
Run locally without Docker:
```bash
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```
`WHISPER_MODEL` env var selects the Whisper model (default `small`). Mounted volumes: `downloads/`, `output/`, `cookies/`, `vieneu-cache` (HuggingFace model cache).

### CLI scripts (Windows)
```bash
python udemy_downloader.py "<udemy-lecture-url>"   # or: download.bat
python dub_video.py                                 # or: dub_video.bat
python dub_video.py --auto                          # skip manual translation, use Google Translate
python dub_video.py --resume                        # resume from existing transcript_en.txt
```
`dub_video.py` auto-selects the only non-`_vi.mp4` file in the cwd (prompts if several) and writes `<name>_vi.mp4`.

### Debug helpers (root, ad-hoc)
- `check_formats.py` — runs `yt-dlp -F` to list available formats for a hard-coded lecture URL.
- `debug_transcription.py`, `test_audio.py` — silence-detection / transcription experiments. These import `speech_recognition`, which is **not** in `requirements.txt`; the production pipeline uses Whisper, not `speech_recognition`.

There is no test suite, linter, or build step configured.

## Authentication / cookies (the tricky part)

Udemy Business requires an authenticated session. The two front-ends obtain it differently:

- **CLI (`udemy_downloader.py`)** connects to a browser's **Chrome DevTools Protocol on `127.0.0.1:9222`** (`get_session_info`), pulls live cookies + User-Agent over a WebSocket, and writes a temporary Netscape `cookies.txt` for yt-dlp (deleted in a `finally`). This requires a browser already running with remote debugging enabled and a Udemy tab open.
- **Web app** takes a **user-uploaded `cookies.txt`** (saved to `cookies/cookies_<jobid>.txt`), falls back to any existing `*.txt` in `cookies/`. `app/downloader.py` also supports yt-dlp `--cookies-from-browser <name>` via `browser_name`, though the web UI only wires up file upload.

## Pipeline architecture

Shared download + dub flow, mirrored between root scripts and `app/`:

1. **URL rewrite** (`rewrite_url`): `/course/<name>/learn/lecture/<id>` → `/course/<name>/learn/v4/t/lecture/<id>`. This forces yt-dlp to fetch the single lecture instead of parsing the whole 89+ video course.
2. **Download** via `yt-dlp` with format `hls-2564/720p/best`, `--no-playlist`, `--concurrent-fragments 8`, and `--ffmpeg-location` pointing at the bundled ffmpeg.
3. **Extract audio** with ffmpeg → 24 kHz mono PCM WAV (upgraded from 16 kHz for VieNeu TTS quality).
4. **Transcribe** with `whisper.load_model(...)` (`small` by default), `language="en"`, `word_timestamps=True`, producing word-level timestamps.
5. **Segment building** (`build_segments_from_words` in `dub_helpers.py`): splits words into natural segments at pauses >350ms, sentence punctuation, or max ~10s, instead of using Whisper's erratic default chunking.
6. **Translation** — two modes:
   - **Manual (default)**: Pipeline pauses, exports `transcript_en.txt` + `PROMPT_DICH.txt`. User copies into Claude for high-quality translation, pastes back into `transcript_vi.txt` (CLI) or the web translation panel. Missing lines fall back to Google Translate individually.
   - **Auto (`--auto` CLI / checkbox web)**: All segments translated via `deep_translator.GoogleTranslator(en→vi)` with retries + staggered delays.
7. **TTS** (`synthesize_tts` in `dub_helpers.py`): **VieNeu-TTS v3 Turbo** (ONNX CPU, 48 kHz) as primary engine; **edge_tts `vi-VN-HoaiMyNeural`** as fallback on any VieNeu error. VieNeu submit concurrency is bounded by `VIENEU_WORKERS`; stretch concurrency is bounded by `VIENEU_STRETCH_WORKERS`.
8. **Fit to timing** — `trim_silence` removes TTS padding, then ffmpeg `atempo` time-stretches to fit the original segment duration, **capped at 1.5x**.
9. **Overlay (anti-drift)** (`overlay_segments` in `dub_helpers.py`):
   - **Snap to original start** when there's a gap (speaker pause) — prevents cascade drift.
   - **Shift forward minimally** only when segments would overlap.
   - Preserves natural pauses between segments.
10. **Merge** — ffmpeg **sidechain compress**: original audio at `volume=0.45` auto-ducks when Vietnamese track is active (`sidechaincompress threshold=0.05, ratio=8, attack=15ms, release=300ms`), then `amix` with the Vietnamese track. `-c:v copy` (video stream untouched).

### VieNeu worker / voice stability memory

- The old "multiple workers mix voices" symptom was not caused by parallelism itself. In single-voice preset mode, passing `codes=None` let VieNeu sample a speaker per sentence; each job must pass an explicit `voice_name` or resolved preset codes into every TTS submit.
- Do not rely on mutable global `set_preset_voice()` for normal preset jobs. Keep global `_T_CODES` / `_W_CODES` as clone/fallback state only; preset web and CLI jobs should resolve voice codes per job.
- Clone voice takes priority over preset voice. Clone jobs need source audio first, so web background pre-synthesis should be skipped when clone voice is requested.
- Local Windows defaults live in `start.bat`: `VIENEU_WORKERS=2` and `VIENEU_STRETCH_WORKERS=2`. Docker can run with a higher VieNeu worker count, but keep stretch concurrency conservative while ONNX engines are resident.
- For this area, prefer focused verification first: `python -m pytest tests/test_dub_helpers.py -q`, then `python -m pytest tests -q`. Repo-root `pytest` can discover ad-hoc root scripts and hang or fail for reasons unrelated to the app tests.

### Render speed tuning (2026-07-01)

- `_vieneu_worker_count()` (`app/dub_helpers.py`) has its own RAM-based safety ceiling:
  explicit `VIENEU_WORKERS` always wins outright; otherwise `VIENEU_AUTOSCALE=1` caps at
  2 workers below 24 GB total RAM and only unlocks 3 at ≥24 GB. This ceiling came from a
  real `WinError 1455` (paging file too small) incident — don't casually override it with
  `VIENEU_WORKERS=3` on a machine under 24 GB; if you do, treat it as a monitored one-off
  test (watch Task Manager RAM + look for the `[WARN] VieNeu: hết virtual memory...`
  graceful-degrade log line), not a default.
- `_vieneu_stretch_worker_count()` is a **separate** semaphore for the ffmpeg `atempo`
  time-fit step. Unlike TTS engines it's subprocess-based (no resident ~1.1GB ONNX model
  per worker), so it's safe to run at its hard cap of 2 regardless of TTS worker count —
  `start.bat` sets `VIENEU_STRETCH_WORKERS=2` for this reason.
- There are two contradictory comments in `app/dub_helpers.py` about which pool backend
  (`VIENEU_POOL`) is the default: one block (near `_vieneu_worker_count`) claims a newer
  12-core benchmark found process pool wins because thread pool plateaus ~2.75x on GIL
  contention; another block (right at the `os.environ.get("VIENEU_POOL", "thread")` line)
  says thread pool is the default — and that's what the code actually does. The newer
  process-pool analysis was apparently never applied. Worth a monitored experiment
  (`VIENEU_POOL=process`, same worker count) on multi-core machines, but process pool uses
  more RAM (separate address space per worker) than thread pool for the same worker count.
- The web pipeline (`app/dubbing.py::dub_video`, `app/main.py::run_job`) now prints
  `[TIMING] <stage>: <elapsed>s` markers (audio_extracted, transcribed, translated,
  tts_done, overlay_done, merged, plus a download-stage marker before each `dub_video()`
  call site) to the server console — mirrors the pattern the CLI script `dub_video.py`
  already had, but the web app never had it before. Use this to diagnose where render time
  actually goes before tuning worker counts further; don't guess.
- GPU acceleration for Whisper is not worth chasing on low-end laptop GPUs (e.g. a 2GB
  MX550) — `torch.cuda.is_available()` may be `False` even with an NVIDIA GPU present if
  CUDA isn't wired up for the installed torch build, and entry-level 2GB VRAM GPUs don't
  meaningfully beat well-tuned CPU int8 inference for this workload anyway.

### Latency Overhaul (2026-07-04)

Target: bring total render time from 1.5-2x video duration down toward ≤1.0x, without
sacrificing quality. Phases below map to a plan that started from a 10-finding audit;
see git history around this date for the full commit sequence.

- **Persisted timing (`app/timings.py`)**: `StageTimer` accumulates wall-clock stage
  durations (`mark()`), per-cue TTS synth time (`add_synth_ms()`), and persists
  `work_dir/timings.json` (`persist()`) before `cleanup_run_dir` wipes the run dir.
  `dub_video()` now takes an optional `timer:` param so `main.py`'s `run_job` can pass
  in ONE shared timer that also records `download_done`/`translate_guard_done`/
  `whisper_done` marks made outside `dub_video` — otherwise those outer-scope marks
  would be silently lost when `dub_video`'s own `_timer.persist()` overwrites the file.
  `validation/report_timings.py --run-dir <dir>` prints a stage-percentage table +
  the headline `ratio_vs_video` number.
- **TTS/download overlap**: the AI-auto+segments branch (`main.py`, `if segments:`
  inside the `ai_auto` block) now starts TTS as a background task the moment
  translations are ready, instead of `gather()`-ing download+translate+warm together
  and only starting TTS after ALL three finish. `auto_translate` mode
  (`dubbing.py::synthesize_tts_parallel`) was fixed from a fake-streaming bug — it
  used to translate the ENTIRE segment list serially (~60s) before firing any TTS;
  each segment now has its own translate-then-synth task so segment 0's TTS starts as
  soon as segment 0 is translated. Both pre-synthesized-before-download paths
  (this one and the pre-existing pipelined branch) accept the same trade-off: no
  `prosody_ctx` for pre-synthesized cues, since prosody needs the original audio which
  isn't extracted yet at that point (video hasn't finished downloading).
- **Segment packing** (`app/dub_helpers.py::pack_segments` / `maybe_pack_segments`):
  merges adjacent same-flow captions (gap ≤900ms, combined ≤12s, ≤240 chars) into
  fewer, longer TTS cues — fewer cues means less TTS work AND fewer prosody seams
  (quality-positive, not just a latency win). Default ON via `SEGMENT_PACKING` env
  (`0` disables). Wired into every BATCH `dub_video` segment-prep path. **Deliberately
  NOT wired into the live-sync path** (`run_live_sync_job` in `main.py`) — live-sync
  shows a per-segment subtitle line in near-real-time and packed cues would show as
  one longer merged caption; `packed_from` mapping exists for a consumer to re-split
  for display, but the live-sync overlay doesn't do that yet.
- **Micro-IO**: `check_and_stretch` (`dub_helpers.py`) now skips its pydub `.export()`
  disk write when trim moved the boundary by ≤10ms AND no stretch/pitch pass is
  needed — that's smaller than the trim's own padding (25-80ms) so it's inaudible, and
  saves a redundant WAV re-encode on the common "nothing to fix" case.
- **`VIENEU_POOL` comment fixed**: the code default has always been `"thread"`
  (`os.environ.get("VIENEU_POOL", "thread")`), but a nearby comment claimed a 12-core
  benchmark found process pool should be the default — that claim was never actually
  applied to the code. Comment now says so explicitly instead of the two blocks
  contradicting each other. Still unresolved which is *actually* faster on any given
  machine — that's what `validation/benchmark_tts.py` is for.
- **Hardware calibration — REAL sweep run (2026-07-04, this dev machine, 15.7GB RAM /
  below the 24GB 3-worker threshold)**: `python validation/benchmark_tts.py` ran the
  full `{thread,process} x {1,2 workers} x {1,2,4 onnx_threads}` matrix (12 combos,
  no RAM-guard trips). Results, decisively:
  - **Thread pool beats process pool at EVERY combo** — best thread combo 0.72-0.72
    lines/s vs best process combo 0.33 lines/s (~2.2x slower). This **resolves** the
    long-standing contradiction: the code's actual default (`"thread"`) was already
    correct; the old comment claiming process pool should win was simply never true
    on real hardware, at least not on a machine this size.
  - **workers=2 beats workers=1 by ~40-60%** (0.72-0.72 vs 0.45-0.53 lines/s) — worth
    enabling via `VIENEU_AUTOSCALE=1` where RAM allows.
  - **onnx_threads=1 and 2 are statistically tied** (0.723 vs 0.724 — noise, not
    signal); **onnx_threads=4 is clearly worse** once workers=2 (0.553, vs 0.72 for
    threads 1-2) — too many ONNX threads fighting the worker-level parallelism.
  - Winner written to `validation/perf_profile.json` (**gitignored** — machine-specific,
    do not commit): `pool=thread, workers=2, onnx_threads=2`.
  - `_vieneu_engine_threads()` reads `VIENEU_ONNX_THREADS` env, falling back to the
    profile's `onnx_threads`, defaulting to 1.
  - `_vieneu_worker_count()`'s `VIENEU_AUTOSCALE=1` path now also consults the
    profile's `workers` value (preferred over the generic `cpu // 2` guess when
    present), but — same as the RAM-heuristic path — the result is **always**
    re-clamped by `_ram_capped_workers()` against CURRENT RAM headroom. A profile
    is a real measurement, not a promise: it does NOT bypass the RAM ceiling, and it
    does NOT activate without explicit `VIENEU_AUTOSCALE=1` (a bare profile file on
    disk must never silently change behavior for callers who never opted into
    autoscaling — cinematic mode in particular has its own reasons to require an
    explicit opt-in; see the single-voice-invariant notes below).
  - **Test-isolation trap hit while wiring this**: several existing
    `_vieneu_worker_count()` tests assumed a pure RAM-heuristic (no perf_profile
    involved) and broke the moment a REAL `perf_profile.json` existed on disk from
    actually running the benchmark — same shape of bug as the `cookies_*_shared.txt`
    test-isolation issue found earlier this project. Fixed by having every such test
    explicitly mock `_load_perf_profile` to return `None` (or an explicit fake dict for
    the two new tests that exercise the profile-aware path on purpose).
- **Found and fixed while benchmarking**: `download_lecture` (`app/downloader.py`) used
  to pass `--write-subs --write-auto-subs --sub-langs all,-live_chat` to yt-dlp, even
  though subtitles are already fetched separately by `download_subtitles_only()` and
  nothing reads the ones this call would write. On videos with many available subtitle
  languages this reliably hit YouTube's rate limit (`HTTP 429`) partway through the
  language list, and yt-dlp treated that as fatal for the WHOLE command — killing the
  video download too, even though the video track had nothing to do with it. Flags
  removed; this was silently failing full-video downloads (the pipelined/audio-first
  branches) on any video with a long subtitle-language list.
- **Real E2E result (2026-07-04)**: ran the full pipeline against a real 275.9s YouTube
  video (`https://www.youtube.com/watch?v=BqSxjmvXzzY`, auto-translate, `vieneu`, only
  **1** VieNeu worker — no `VIENEU_AUTOSCALE`/`VIENEU_WORKERS` set). Result:
  **258.3s total, ratio 0.94x** — under the ≤1.0x target, achieved even at the minimum
  worker count. `timings.json` breakdown: `translate_guard_done` 106.1s,
  `download_tts_done` 144.8s (download had already finished inside that window, so this
  is effectively the TTS wall-clock), `overlay_done`+`merged` 7.2s combined. 31 cues,
  sum of per-cue `synth_ms` was 269.1s against 144.8s wall-clock for that stage — real
  concurrency benefit even with a single ONNX engine, because the `workers*2` scheduler
  oversubscription (`synthesize_tts_parallel`) lets one cue's ffmpeg stretch/trim run
  while another cue waits on the single engine. More workers (RAM permitting) should
  push this further toward the 0.7x stretch goal — that's what Phase 4's real hardware
  sweep (still unrun) would calibrate. Output verified with the bundled `ffmpeg.exe`:
  correct duration, valid H264 video + AAC mono dubbed-audio stream.

### Punctuation-realign target-band scoring (2026-07-09)

`_realign_island` (`app/dub_helpers.py`, used by `realign_segments_by_punctuation`
for both batch and live-sync) used to pick the split point by scanning **backward
from the 12s/240-char ceiling** and taking the **farthest** punctuation mark inside
that budget — every cue was pushed to the max allowed length. That's the direct
cause of a naturalness complaint: long cues drift out of sync with the video mid-cue
(the VI voice keeps talking after the on-screen speaker has moved on), while cutting
cues short instead used to mean falling back to a mid-sentence whitespace cut (the
"xước/giật" — choppy, cut-off-mid-thought — artifact), because the old `min_chars=80`
floor blocked short candidate sentences even when the translation had a comma or
period nearby. Both symptoms were a property of the old *greedy-longest* algorithm,
not an inherent trade-off — `overlay_segments`' snap-to-start logic already resets
drift at every cue boundary, so shorter cues that still end at real punctuation give
BOTH better sync (more frequent resets) AND no mid-thought cuts.

Fix: candidates are now every punctuation mark in the window, scored (not just
scanned) around a **target duration** (`target_ms`, default 6000ms, env
`PUNCT_REALIGN_TARGET_MS`):
- Strong terminal punctuation (`.!?…`) outscores weak (`,;:`) by a fixed bonus —
  a farther period will still beat a nearer comma.
- Distance-from-target penalty, normalized by the target itself.
- Tempo-pressure penalty: estimates VI speech time as `chars / VI_TTS_CHARS_PER_SEC`
  (default 16 chars/s, env-overridable) against the candidate's slot duration: since
  timing is derived from linear interpolation within each ORIGINAL segment, this
  penalty is flat for any single-segment-density stretch and only actually
  discriminates between candidates when the cue would span segments of differing
  density (e.g. a short/dense original segment followed by a longer/sparser one) —
  it stops the cue from swallowing a dense segment that would force `check_and_stretch`
  past its 1.5x atempo cap.
- Orphan-tail penalty: skip a split if what's left afterward is short (< 12 chars)
  AND has no further punctuation of its own — that tail would otherwise get a raw
  whitespace cut on the next pass.
- The old hard `min_chars` floor is now a soft penalty, not a wall — dense comma
  placement close together is allowed to produce short-but-punctuation-terminated
  cues instead of being forced past them toward the ceiling.
- `[REALIGN] cues: N → M, dur median/p90: X/Ys` is printed after every
  `realign_segments_by_punctuation()` call (both batch call sites in `main.py` and
  the live-sync one) for before/after comparison on real runs.

Not yet done (documented as a possible Tier 2 in the design conversation, only
pursue if Tier 1 measured band-width isn't enough): synthesizing one TTS call across
several anchor cues and then cutting the resulting WAV at detected silence gaps to
align with the internal punctuation boundaries — keeps prosody continuity across a
long spoken sentence while still anchoring each clause to the timeline separately.
- Jobs live in an **in-memory `jobs` dict** (lost on restart); `run_job` is launched with `asyncio.create_task`.
- A `Job` carries `status` through `queued → downloading → transcribing → awaiting_translation → translating → dubbing → merging → rendering_subtitles → rendering_presentation → done|error` plus a `progress` 0–100 and a `logs` list.
- **`awaiting_translation`**: when not using auto-translate, the job pauses here. The web UI shows a translation panel with the English transcript for copy, a prompt hint, and a textarea to paste the Vietnamese translation. `POST /api/jobs/{id}/translation` resumes the job.
- **Progress percentage is split by stage** across the pipeline (download 5–40%, transcribe 42–55%, translate/TTS 56–85%, overlay 86–90%, merge 92–100%).
- SSE endpoint `/api/jobs/{id}/stream` replays `logs` and emits a `complete` event on terminal states. `Job._event` (an `asyncio.Event`) wakes the stream on each update.
- `to_dict()` exposes the output as `output_file` = the **basename** (`video_filename`), which the frontend passes to `/api/downloads/{filename}` (served from `OUTPUT_DIR`).

### Presentation video (2026-08-16)

Optional feature: tick "🖼 Tạo video bài trình bày" (`create_presentation` form
field) when creating a dub job to also generate a synced slide-deck video
alongside the dubbed `_vi.mp4`.

- **`app/presentation.py`** — the whole feature lives here. `generate_slide_plan()`
  asks `ai_client.chat_json` (chunked at `AI_CHUNK_MAX_CUES` cues per call) to
  group cues into "slides" (title + 2–5 bullets, 15–45s each); `validate_and_repair_plan()`
  clamps/repairs the AI's cue-index output and auto-fills any uncovered cue
  range with `build_fallback_plan()` (pure rule-based grouping — also the
  entire fallback when AI is unavailable). `build_timeline()` turns a plan
  into `(variant_key, duration_s)` entries that exactly cover
  `[0, video_duration_s]`, one variant per (slide, active-bullet) combo, with
  short gaps (<1s) keeping the previous highlight to avoid flicker.
  `render_variants_to_pngs()` (Playwright, optional import — missing
  package/Chromium just skips the feature with a Vietnamese log line, the job
  never fails) screenshots one PNG per variant with content-hash dedup, then
  `assemble_presentation_video()` runs the bundled ffmpeg over a concat-demuxer
  file to produce `<stem>_present.mp4` (1280×720, CFR 25fps) directly in
  `OUTPUT_DIR`, alongside a `<stem>_present.json` plan file.
- **Pipeline hook**: `app/dubbing.py::dub_video()` calls `generate_presentation()`
  right after the subtitle-artifacts block (both segments and final
  translations are guaranteed in scope there in every branch, unlike in
  `app/main.py`), before the `done` emit — mirrors the existing
  `subtitle_styled_video_file` precedent. `create_presentation` is a `dub_video`
  kwarg wired through all 4 call sites in `main.py`'s `run_job`.
- **live_sync jobs never get a presentation video** — `create_presentation` is
  forced `False` at job-creation time when `output_mode == "live_sync"`, and
  the live_sync branch returns before `dub_video` is ever called anyway
  (belt-and-suspenders).
- **Player UX**: result card gets a "Hiện bài trình bày" toggle — when on, the
  main dubbed `<video>` and a second muted `<video id="presentationPlayer">`
  go side-by-side (`.video-preview.presentation-active`), JS-synced
  (`createPresentationSync` in `app.js`, adapted from
  `extension/udemy-live-sync/sync-controller.js`'s drift-correction loop:
  0.3s threshold, 750ms poll). "Xuất video ghép" hits
  `POST /api/jobs/{id}/export-combined` (`app/routes_presentation.py`) which
  hstacks the two videos via ffmpeg into `<stem>_combined.mp4`; idempotent
  (returns immediately if the file already exists) and poll-based on the
  frontend since a long lecture's re-encode can take minutes.
- Playwright is a new dependency (`requirements.txt`, `Dockerfile` runs
  `playwright install --with-deps chromium`); on Windows dev machines run
  `python -m playwright install chromium` once after `pip install -r requirements.txt`.

## Dependencies

- **VieNeu-TTS**: requires **eSpeak NG** for phonemization. Docker image installs `espeak-ng` via apt. On Windows, install the `.msi` from [eSpeak NG releases](https://github.com/espeak-ng/espeak-ng/releases). Windows pip install: `pip install vieneu --extra-index-url https://pnnbao97.github.io/llama-cpp-python-v0.3.16/cpu/`.

## Product memory: dubbing naturalness research

Long-term direction: treat the system as an AI dubbing director, not only as
`translate -> TTS -> overlay`. The useful architecture is:

```text
AI Director -> Dub Controller -> MultiTake TTS -> Naturalness Critic -> Performance Memory
```

The quality target is Vietnamese speech that is semantically correct, rhythmic,
emotionally plausible, tone-safe, and fast enough for long videos.

### Naturalness score idea

Use a measurable score instead of judging only by ear:

```text
NaturalnessScore =
  0.18 * rhythm_sync
+ 0.14 * pause_match
+ 0.14 * isochrony
+ 0.12 * sync_cost
+ 0.12 * audio_mos
+ 0.10 * emotion_match
+ 0.10 * voice_consistency
+ 0.06 * tone_health
+ 0.04 * mix_intelligibility
```

Practical thresholds:

- `>= 0.82`: release-ready for normal educational content.
- `0.70 - 0.82`: usable but repair important cues.
- `< 0.70`: not release-ready; retry translation, TTS, timing, or voice choice.

The first implementation should be `Naturalness Critic Lite`, using only current
artifacts: cue timeline, original audio stem, Vietnamese audio stem, required
tempo, applied tempo, sync shift, clipping/loudness, and existing translation
metrics. Add heavier models such as NISQA, DNSMOS, WhisperX, pyannote, speaker
embeddings, PESQ/STOI later.

### Performance fingerprint / memory

Save a compact record per cue/take so future runs learn which choices work:

```json
{
  "cue_fingerprint": {
    "duration_ms": 1800,
    "word_count_en": 8,
    "word_count_vi": 7,
    "content_mode": "drama",
    "emotion": "calm",
    "pause_ratio_en": 0.18,
    "energy_shape": "rising",
    "tempo_pressure": 1.22
  },
  "action": {
    "voice": "Ngoc Linh",
    "translation_style": "spoken_short",
    "take_index": 2,
    "prosody_strength": 0.55,
    "max_tempo": 1.35
  },
  "reward": {
    "naturalness_score": 0.84,
    "rhythm_sync": 0.81,
    "pause_match": 0.88,
    "tone_health": 0.93,
    "wer": 0.07
  }
}
```

Think of the Naturalness Critic as the ear, and Performance Memory as the
professional memory that remembers which voice/style/timing choices worked.

### Key implementation traps

- MultiTake needs unique output names such as
  `temp_vi_{idx}_{voice_slug}_{take_id}_{variant_hash}.wav`; the current
  `temp_vi_{idx}_{voice_slug}.wav` pattern can accidentally reuse the first
  take for the same cue and voice.
- Score or preserve selected take metadata before `overlay_segments` deletes
  per-segment WAV files.
- Score raw and fitted audio separately because `check_and_stretch` modifies
  the WAV in place.
- `synthesize_tts` should eventually return `engine_used` and failure/fallback
  metadata. If VieNeu fails and edge_tts is used, the chosen voice has drifted
  and voice consistency should be penalized.
- Persist `naturalness.json`, `take_manifest.json`, and performance fingerprints
  outside the temporary run directory before `app/main.py` cleans successful
  `run_dir` artifacts.

### ToneGuard

Vietnamese tone safety deserves a first-class gate. Current casting can reuse
the same base voice by applying pitch shifts such as `-1.2`, `+1.2`, `-2.0`,
`+2.0` semitones, and `check_and_stretch` applies pitch shift through ffmpeg
`asetrate`. This may make characters sound distinct, but it can damage lexical
tones. A rough gate:

```text
tone_health =
  1.0
- 0.18 * min(abs(pitch_shift_semitones) / 1.2, 1.0)
- 0.22 * max(0, applied_tempo - 1.20) / 0.30
- 0.18 * max(0, required_tempo - 1.35) / 0.35
- 0.12 * int(engine_used == "edge_tts" and requested_voice != "HoaiMy")
- 0.10 * int(prosody_energy_strength > 0.75)
```

Controller repair actions should prefer `DISABLE_PITCH_SHIFT`, `RECAST_VOICE`,
or `RETRANSLATE_SHORTER` before accepting tone damage. For Vietnamese, "smooth
but wrong tone" is worse than a small sync drift.

### Dub controller repair policy

State machine:

```text
DRAFT_TRANSLATION -> TTS_TAKE -> SCORE_TAKE -> REPAIR_DECISION -> SELECT_OR_RETRY -> PLACE_ON_TIMELINE
```

Useful actions:

```text
KEEP_TAKE
RETRANSLATE_SHORTER
RETRANSLATE_MORE_SPOKEN
SYNTH_NEW_TAKE
LOWER_EMOTION_INTENSITY
DISABLE_PITCH_SHIFT
SHIFT_TIMELINE
SPLIT_CUE
MERGE_CUE
```

Reward should balance quality and speed:

```text
reward =
  naturalness_score
+ semantic_score
+ voice_consistency
- tempo_pressure_cost
- sync_shift_cost
- tone_damage_cost
- retry_time_cost
```

Suggested implementation order:

1. Add Naturalness Critic Lite and report-only scoring.
2. Persist take manifests and performance fingerprints before cleanup.
3. Add MultiTake TTS for only low-score cues.
4. Add controller repair decisions with a strict retry budget.
5. Add heavier external quality models only after the lightweight loop works.

## ffmpeg resolution

Both sides look for a bundled binary first, then fall back to PATH. The root `ffmpeg.exe` (~64 MB) is committed for Windows; the Docker image installs ffmpeg via apt instead. `app/main.py` probes `ffmpeg.exe` → `ffmpeg` → PATH.

## Security Configuration (CORS Relaxation)

- **`LIVE_SYNC_ANY_ORIGIN=1`**: When enabled, this flag relaxes the server's CORS config to wildcard (`*`), allowing any origin (including arbitrary malicious websites) to invoke API jobs or trigger downloads on the local server. Since the server does not enforce other auth tokens, **keep this flag disabled (`0`) in production / untrusted network environments** to avoid CSRF-via-CORS attacks. Only enable it locally for custom extension testing on generic websites.

