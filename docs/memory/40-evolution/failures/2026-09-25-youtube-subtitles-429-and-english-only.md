# 2026-09-25 — YouTube "no subtitles" fallback actually caused by one-track 429 abort

## Symptom

User pasted a normal YouTube lecture URL that visibly has captions
(`https://www.youtube.com/watch?v=fZH97QHHYjY`). The app reported it could not
fetch subtitles and fell back to downloading the whole video + Whisper (slow),
despite the video clearly having a usable English caption track.

## Root cause

Two compounding bugs in `app/downloader.py::download_subtitles_only`:

1. **The video's original audio was not English.** Its English caption is an
   auto-*translation* (`en`), and YouTube's timedtext endpoint answers
   `HTTP 429: Too Many Requests` for auto-translated tracks while the true
   original (`en-orig`) downloads normally.
2. **yt-dlp treats the first failing subtitle as fatal to the entire command.**
   The old language filter `en.*` was also too broad: it regex-matches every
   `en-<lang>` auto-translation (29 tracks on `BqSxjmvXzzY`), each a separate
   request, which is itself enough to trigger 429. Even when the needed English
   file had already been written, a later track's 429 aborted the run.

## Evidence (reproduced directly with the bundled yt-dlp, same args as the app)

| Command | Result |
| --- | --- |
| `--sub-langs en` on fZH97QHHYjY | `HTTP Error 429` |
| `--sub-langs en-orig` on fZH97QHHYjY | downloaded 100% |
| `--sub-langs en.*` + `--ignore-errors` | both `en` and `en-orig` downloaded |
| `--sub-langs ".*-orig"` on fZH97QHHYjY | 21/21 tracks downloaded, zero 429 |
| `--sub-langs en` on BqSxjmvXzzY | exact-match only, did NOT match `en-US`/`en-orig` |

The last two rows establish that `--sub-langs` is **regex fullmatch** and that
`*-orig` tracks are the reliable, non-429-prone set on any language.

## Fix

- Added `--ignore-errors`, so one track's 429 can never kill the command;
  success is decided by `find_subtitle_file` looking at files actually on disk.
- Graded YouTube language ladder in `download_subtitles_only`:
  `en-orig,en` → `.*-orig` → `en.*` → `all,-live_chat`.
  This is the product requirement "muốn sub tiếng gì cũng được, chỉ cần có sub":
  prefer English, but accept the original track of **any** language, and only
  fall back to Whisper when nothing exists. `.*-orig` is placed before `en.*`
  because `-orig` tracks download reliably while `en.*` drags in the
  429-prone auto-translations.
- Because the source is no longer assumed English, changed the two remaining
  hard-coded `GoogleTranslator(source="en")` fallbacks
  (`app/ai_director.py`, `app/preview.py`) to `source="auto"`. The main
  auto/live-sync translate paths already used `auto`.

## Rule that prevents recurrence

**Never assume a YouTube caption track is English, and never let a single
per-track subtitle error abort the fetch.** Use exact/`-orig`-anchored language
patterns instead of `en.*`; keep `--ignore-errors` on subtitle fetches; decide
success from files on disk. If a source language is unknown downstream, use
`source="auto"` translation, not `source="en"`.

## Verification

- Real video repro through the app function returns
  `…[fZH97QHHYjY].en-orig.vtt` instead of `None`.
- `tests/test_downloader_progress.py` (24 passed) plus
  downloader/preview/coursera/facebook/linkedin/sources suites (94 passed).
