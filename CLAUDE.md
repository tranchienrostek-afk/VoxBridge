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
7. **TTS** (`synthesize_tts` in `dub_helpers.py`): **VieNeu-TTS v3 Turbo** (ONNX CPU, 48 kHz) as primary engine; **edge_tts `vi-VN-HoaiMyNeural`** as fallback on any VieNeu error. `asyncio.Semaphore(8)` bounds concurrency.
8. **Fit to timing** — `trim_silence` removes TTS padding, then ffmpeg `atempo` time-stretches to fit the original segment duration, **capped at 1.5x**.
9. **Overlay (anti-drift)** (`overlay_segments` in `dub_helpers.py`):
   - **Snap to original start** when there's a gap (speaker pause) — prevents cascade drift.
   - **Shift forward minimally** only when segments would overlap.
   - Preserves natural pauses between segments.
10. **Merge** — ffmpeg **sidechain compress**: original audio at `volume=0.45` auto-ducks when Vietnamese track is active (`sidechaincompress threshold=0.05, ratio=8, attack=15ms, release=300ms`), then `amix` with the Vietnamese track. `-c:v copy` (video stream untouched).

### Web service specifics (`app/main.py`)
- Jobs live in an **in-memory `jobs` dict** (lost on restart); `run_job` is launched with `asyncio.create_task`.
- A `Job` carries `status` through `queued → downloading → transcribing → awaiting_translation → translating → dubbing → merging → done|error` plus a `progress` 0–100 and a `logs` list.
- **`awaiting_translation`**: when not using auto-translate, the job pauses here. The web UI shows a translation panel with the English transcript for copy, a prompt hint, and a textarea to paste the Vietnamese translation. `POST /api/jobs/{id}/translation` resumes the job.
- **Progress percentage is split by stage** across the pipeline (download 5–40%, transcribe 42–55%, translate/TTS 56–85%, overlay 86–90%, merge 92–100%).
- SSE endpoint `/api/jobs/{id}/stream` replays `logs` and emits a `complete` event on terminal states. `Job._event` (an `asyncio.Event`) wakes the stream on each update.
- `to_dict()` exposes the output as `output_file` = the **basename** (`video_filename`), which the frontend passes to `/api/downloads/{filename}` (served from `OUTPUT_DIR`).

## Dependencies

- **VieNeu-TTS**: requires **eSpeak NG** for phonemization. Docker image installs `espeak-ng` via apt. On Windows, install the `.msi` from [eSpeak NG releases](https://github.com/espeak-ng/espeak-ng/releases). Windows pip install: `pip install vieneu --extra-index-url https://pnnbao97.github.io/llama-cpp-python-v0.3.16/cpu/`.

## ffmpeg resolution

Both sides look for a bundled binary first, then fall back to PATH. The root `ffmpeg.exe` (~64 MB) is committed for Windows; the Docker image installs ffmpeg via apt instead. `app/main.py` probes `ffmpeg.exe` → `ffmpeg` → PATH.
