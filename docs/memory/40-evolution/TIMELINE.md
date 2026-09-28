# System Evolution Timeline

Record milestones that explain how the system became what it is. This is not a session log.

For each milestone capture: date, commit/tag, capabilities gained, architecture meaning, what was preserved, and related roadmap/checkpoint/ADR.

## 2026-09-25 — Subtitles are no longer assumed English-only (YouTube)

- **Commit:** uncommitted working tree (see `app/downloader.py`,
  `app/ai_director.py`, `app/preview.py`, `tests/test_downloader_progress.py`).
- **Capability gained:** when a YouTube video has no English captions, the app
  now fetches the original caption track of **any** language instead of
  downloading the video for Whisper. Fixes a real user report where the app
  said "không lấy được phụ đề" for a video that had English (`en-orig`).
- **Architecture meaning:** `download_subtitles_only` now uses a graded
  language ladder (`en-orig,en` → `.*-orig` → `en.*` → `all,-live_chat`) plus
  `--ignore-errors`, and downstream translation treats the source as
  language-agnostic (`GoogleTranslator(source="auto")`).
- **Preserved:** English (`en-orig,en`) remains the preferred source when
  present, so quality for English lectures is unchanged; the "no subtitle →
  Whisper" contract is preserved as the true last resort.
- **Related:** `40-evolution/failures/2026-09-25-youtube-subtitles-429-and-english-only.md`;
  `CLAUDE.md` ("YouTube subtitle fetch" note).

