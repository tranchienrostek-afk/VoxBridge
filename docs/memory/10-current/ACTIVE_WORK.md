# Active Work

## Workstream

Add Coursera as a supported dubbing source, end to end: backend media
resolution, dashboard frontend platform-awareness, and (this turn) the
browser Live Sync extension companion.

## Objective

A user should be able to paste any Coursera lecture URL into the dashboard
and either (a) get a downloaded + dubbed `.mp4`, exactly like Udemy/YouTube,
or (b) — once fully verified, see `NEXT.md` — use the Live Sync extension to
hear the Vietnamese narration synced live on Coursera's own page, without
downloading anything. Along the way, a real user-reported bug ("pasting a
Coursera URL shows the Udemy cookie panel and can attach a stale Udemy
cookie") was root-caused and fixed as part of (a).

## Change boundary

### Allowed

- `app/sources.py`, `app/coursera.py`, `app/downloader.py`, `app/cookies.py`
  — backend Coursera source support.
- `app/main.py`, `app/delivery_sidecar.py` — CORS origin regex only (added
  2026-09-18). A live-sync platform missing from these two is invisible to
  the extension: the browser blocks every response and the extension log
  shows only `Failed to fetch`. The two regexes must stay identical.
- `app/static/platforms.js`, `app/static/app.js`, `app/static/index.html`
  — frontend platform-detection consolidation (was the actual root cause
  of the reported bug, not just a Coursera-specific patch).
- `extension/udemy-live-sync/manifest.json`,
  `extension/udemy-live-sync/content.js` — extension's per-site
  `MATCHER_TABLE` + host permissions for Coursera, and (2026-09-18) the
  network-error backoff in `resolveCurrentLecture` — a cross-platform
  robustness fix found while diagnosing Coursera, not Coursera-specific.
- Matching test files: `tests/test_coursera.py`,
  `tests/test_cookie_registry.py`, `tests/test_static_ui.py`,
  `tests/test_live_sync.py`, `tests/static_js/platforms.test.js`,
  `tests/extension/live_sync_content_static.test.js`.
- `CLAUDE.md` — documenting non-obvious protocol details and traps found
  (Coursera's API-resolution protocol, the frontend detection-table
  redesign, the regex-boundary bug found in passing).

### Must preserve / do not break

- Every other source's existing behavior (udemy, youtube, facebook,
  instagram, linkedin, linkedin_learning, twitter, generic, local) — this
  workstream touches shared dispatch code (`platforms.js`,
  `MATCHER_TABLE`), so every change here is a regression risk for all
  other sources, not just Coursera. Full test suites (974 pytest, 85 node)
  must stay green after every edit.
- `app/cookie_registry.py`'s `PLATFORM_FOR_SOURCE` map must NOT gain a
  `coursera` entry (see `NEXT.md`'s "do not redo" section for why).
- The extension's generic video-finder (`collectVideos`/`findPrimaryVideo`
  in `sync-controller.js`) must stay site-agnostic — do not add
  Coursera-specific DOM-query logic there.

## Affected subsystems

- Backend source registry + resolver (`app/sources.py`, `app/coursera.py`,
  `app/downloader.py`).
- Cookie cross-source validation (`app/cookies.py`).
- Dashboard frontend platform dispatch (`app/static/platforms.js`,
  `app/static/app.js`, `app/static/index.html`).
- Browser extension per-site config (`extension/udemy-live-sync/`).

## Open hypotheses / unresolved questions

- **Unresolved, real risk:** does Coursera's lecture-page `<video>` sit
  inside an `<iframe>`? If yes, the extension's iframe-blind
  `collectVideos` will not find it despite otherwise-correct wiring. Not
  yet observed in a real browser this session (tool disconnected at the
  critical moment) — see `NEXT.md` item 1 for the exact manual check.
- **Resolved this session, worth remembering:** initially assumed adding
  Coursera to `platforms.js`'s `supportsPreview: true` was safe because the
  backend route doesn't reject the source at validation time — a real
  browser check falsified this (the actual audio-download implementation
  for preview never routes through the Coursera resolver, so it 500s every
  time). Fixed by reverting the flag to `false` with a comment explaining
  why, rather than building out full preview support as an unplanned
  side-quest.

## Evidence inspected

- Backend traced end-to-end via two parallel Explore-agent passes
  (frontend detection code, backend cookie/job-creation code) before any
  fix was written — confirmed the reported bug's actual root cause lived in
  the dashboard frontend, not the (already-correct) backend Coursera
  profile.
- Real Coursera lecture page's public API responses (materials.v2,
  lectureVideos.v1, subtitle VTT) fetched directly via Python
  `urllib`/browser `fetch` during initial Coursera-support work — confirmed
  anonymous access works for a free-to-audit course, MP4/MP3/VTT URLs
  resolve correctly. (See `CLAUDE.md`'s Coursera section for the full
  protocol writeup; not re-duplicated here.)
- Real-browser DOM/network inspection (Claude-in-Chrome) confirmed: (a) the
  cookie-panel bug fix works exactly as intended against a live dashboard
  page, including the stale-ref-clearing behavior; (b) the preview-panel
  regression was real (500 response body observed directly) before being
  fixed.
- `MATCHER_TABLE`/`getActiveProfile`/`lectureKey` extension logic verified
  by extracting the real `content.js` source verbatim into a Node VM
  sandbox with a mocked `window.location` matching the actual Coursera
  lecture URL used throughout this session — confirmed correct platform
  detection, ID format parity with the backend's `extract_coursera_id`,
  and correct non-active behavior on the course-intro (non-lecture) page.
- NOT yet inspected: Coursera's actual rendered DOM in a live browser (the
  one check that would resolve the open iframe question above).

## 2026-09-28 — One-click dubbing extension (ext v0.7.0)

Status: implemented + verified, uncommitted. Owner-facing summary and next
actions: `NEXT.md` → CURRENT FOCUS; mechanics: CLAUDE.md "One-click dubbing
from the extension".
