# Next Actions

The next fresh agent should be able to continue directly from this file plus
`STATE.md`.

> Updated 2026-09-28 (end of the one-click + latency session). Earlier:
> 2026-09-18 section kept below.

## CURRENT FOCUS — one-click dubbing extension (ext v0.7.0, uncommitted)

Done and verified: popup one-click flow (`POST /api/quick-dub`,
`GET /api/quick-dub/status`), live sync on ANY site via the background
fetch proxy (`local-fetch.js`, port-restricted), bilingual + styled
subtitles, voice gender, translation-total-failure guard, zombie-manifest
guard, Azure key rotated, `AI_DEPLOYMENT=gpt-5.4`. Reference product brief:
`Tính năng.md`. Deferred by user choice: subtitle summary, subtitle editing,
page-text TTS.

Latency (user: "lâu, chưa nghe được"): guard chunked + parallel
(concurrency 12), VieNeu warm at startup + job start, first export as soon
as the file can hold a real cue, frontier-truncated progressive exports.
Click→first audio measured on a prewarmed server: 148s (2h, 1106 cues),
178s (2h13m, 1274 cues); was ~270s for 1h. Details: CLAUDE.md "One-click
dubbing from the extension".

### Next exact actions

1. User re-tests from the popup on a fresh video and reports the real wait;
   read the panel debug log on that tab
   (`document.querySelector('.udemy-live-sync-debug').innerText`) for the
   actual first-audio time and playhead — server-side numbers are a proxy.
   Also test once on a site NOT in the CORS regex (e.g. ted.com).
2. (b) DONE 2026-09-28 — mid-video audibility (CLAUDE.md "Mid-video
   audibility"). (a) guard latency: user chose (a1) — default
   `AI_TRANSLATE_CONCURRENCY` raised 12 → 24 after an A/B on the same 1274
   cues (guard 74–85s → 52–55s, zero 429s in 4 runs). NOT done, only if the
   user still finds it slow: (a2) head-first guard — guard the head packed
   cues, realign the tail with UNGUARDED text (realign is per gap-island, so
   head+tail == whole when split at an island boundary), start TTS, guard
   the tail on realigned cues in the background and gate tail TTS on it;
   it changes what the guard sees for the tail and what the translation
   cache may store (save only once the tail guard finished).
3. COMMITTED 2026-09-28 as 3156f69 (+ follow-up test/docs commit) with the
   user's approval: all app/extension/tests/docs code in one commit, because
   main.py imports the LinkedIn/resume/artifact modules and downloader.py
   imports coursera.py (a one-click-only commit would not import). Left
   uncommitted on purpose: browser profiles, logs/, scratch/,
   validation/reports/, tts_quality_events.jsonl, the two product brief .md
   files. Historical note for the old item: commit only when the user asks, with an explicit file list (tree has many
   unrelated dirty files): `app/{quick_dub,main,cache,live_sync,ai_director}.py`,
   `extension/udemy-live-sync/{popup.html,popup.js,popup.css,quick-dub.js,
   local-fetch.js,viewer-prefs.js,background.js,content.js,sync-controller.js,
   manifest.json,panel.css,icons/}`, `tests/test_{quick_dub,
   translation_failure_guard,guard_parallel,vieneu_prewarm}.py`,
   `tests/test_live_sync.py`, `tests/extension/{quick_dub,local_fetch,
   viewer_prefs,live_sync_controller,live_sync_content_static}.test.js`,
   `CLAUDE.md`, `docs/memory/10-current/*`. `scratch/popup_preview.py`
   renders popup screenshots with stubbed `chrome.*` (Playwright).
4. Optional: `quick_dub.ai_is_available()` only checks config presence.

### Do not accidentally redo

- Tool calls the user REJECTED have still landed on disk twice this
  session (a `content.js` patch, a `NEXT.md` rewrite) — after any rejected
  edit, re-read the file before re-applying. Exactly one `onQuickDubStarted`
  must exist (asserted in `tests/extension/quick_dub.test.js`).

## Previous session (2026-09-18) — carried forward

## What just changed (2026-09-18 session)

User reported: the extension never attaches on a Coursera lecture, and
Coursera "feels slow". Investigation found three separate defects:

1. **`coursera.org` missing from the CORS origin regex** in `app/main.py`
   AND `app/delivery_sidecar.py` — the confirmed root cause of
   `resolver:error ... "Failed to fetch"`. Fixed; now guarded by
   `test_cors_origin_regex_covers_every_extension_platform` in
   `tests/test_live_sync.py`, which checks every extension platform against
   both regexes and asserts they stay identical.
2. **`supportsLiveSync: false`** for Coursera in `app/static/platforms.js`,
   justified by a comment that had gone stale (it claimed the extension
   manifest lacked `coursera.org`; it has listed it since v0.6.0). Flipped
   to `true`. **This only affects auto-selection of the output mode** — see
   `STATE.md` risk #7 for the correction of a wrong claim made about this.
3. **No backoff for network errors in `resolveCurrentLecture`**
   (`extension/udemy-live-sync/content.js`) — only 404 had one, so the 2s
   idle-watch loop re-fetched forever (>1000 `resolver:error` lines in one
   minute in the user's log). Now 5s → 30s exponential with a cap, reset as
   soon as the server answers at all (including 404).

Measured, not assumed: `app/coursera.py::resolve_lecture()` costs ~0.8-1.0s
(2 API calls) on a real lecture, which also confirmed that lecture has an
official English VTT **and** a separate MP3 audio source — so a Coursera job
skips the Whisper stage entirely. Coursera-specific I/O is therefore NOT a
meaningful part of render time. The "slow" complaint remains only partly
answered (see Verification still required).

## Next exact actions

1. **User-side end-to-end check (blocking; an agent cannot do this without a
   working Claude-in-Chrome connection).** Restart the server so the new
   CORS config is loaded — **this is mandatory and easy to forget**, the dev
   server has no `--reload` and CORS is read at import time (`STATE.md` risk
   #4). Then reload the unpacked extension at `chrome://extensions` AND
   press F5 on the Coursera tab (a content script whose extension was
   reloaded without a page refresh goes "orphaned" — see the
   `contextDead` handling in `content.js`). Then:
   - Create a Live Sync job for a Coursera lecture from the dashboard (it
     should now auto-select Live Sync output mode).
   - Open the lecture tab and confirm the panel connects and plays synced
     Vietnamese audio.
   Expected failure mode if something is still wrong: status text
   "Chua co ban dich audio/sub cho video nay" means resolve reached the
   server and got a 404 (CORS is fixed, the manifest just isn't there yet);
   "Khong tra cuu duoc live sync cho video nay" plus `resolver:error` means
   the fetch is still being blocked or the server is down.
2. **Answer the "Coursera is slow" complaint with real numbers.** Run one
   Coursera live-sync job and collect the `[TIMING] <stage>: <elapsed>s`
   lines the server prints, plus `timings.json` from the run dir. Compare
   `ratio_vs_video` against the ~0.94x baseline recorded in `CLAUDE.md`
   (measured on YouTube). Current working hypothesis, NOT yet verified: the
   perceived slowness was mostly the absence of progressive playback (the
   extension never connected, so the user waited for the whole job instead
   of hearing segments as they rendered), and the remainder is the shared
   TTS stage, identical for every source. Do not tune worker counts before
   this measurement exists.
3. **Carried over from the previous session, still open:** re-confirm the
   `supportsPreview: false` preview-panel behavior for Coursera in a real
   browser. Paste a Coursera URL, confirm `POST /api/preview/init` is never
   fired and the "🎧 Nghe thử giọng" panel simply stays hidden. Code + test
   coverage are solid; only the live re-check was cut short last session.
4. Once 1-3 pass, commit. Use an explicit file list, **not** `git add -A` —
   the repo has ~50 dirty files spanning several unrelated workstreams.
   Files for the Coursera workstream (previous session + this one):
   `app/coursera.py` (new), `app/sources.py`, `app/downloader.py`,
   `app/cookies.py`, `app/main.py`, `app/delivery_sidecar.py`,
   `app/static/platforms.js` (new), `app/static/app.js`,
   `app/static/index.html`, `extension/udemy-live-sync/manifest.json`,
   `extension/udemy-live-sync/content.js`, `tests/test_coursera.py` (new),
   `tests/test_cookie_registry.py`, `tests/test_static_ui.py`,
   `tests/test_live_sync.py`, `tests/static_js/platforms.test.js` (new),
   `tests/extension/live_sync_content_static.test.js`, `CLAUDE.md`,
   `docs/memory/`.

## Blockers / decisions still needed

- Item 1 needs the user's own hands (or a working Claude-in-Chrome
  connection). Nothing else is blocked on it — the code changes are
  complete and fully covered by the test suites.
- Whether `collectVideos` needs iframe traversal: **no longer an open
  question for Coursera** (`STATE.md` risk #1 resolved). Do not add
  iframe-crawling complexity speculatively.

## Verification still required

- End-to-end Live Sync on Coursera in a real browser (item 1) — the single
  most important unverified claim in this workstream. What IS verified: the
  extension finds the video (from the user's own debug log), the CORS regex
  now accepts `https://www.coursera.org` (unit test), Coursera's API
  resolves with English subtitles + MP3 audio (measured live).
- A timed Coursera render (item 2) — the "slow" complaint has been
  *narrowed* (Coursera-specific I/O ruled out by measurement) but not
  *answered*.
- Preview-panel live re-check (item 3).

## Do not accidentally redo

- Do NOT re-derive "why does the extension show `Failed to fetch` on
  Coursera" — it was the CORS origin regex, fixed, with a test that now
  covers every platform in both `app/main.py` and `app/delivery_sidecar.py`.
  If the same symptom appears for a NEW platform, check those two regexes
  FIRST; it is the least obvious of the four places a platform must be
  registered (see `STATE.md` invariants).
- Do NOT "fix" `supportsPreview: false` for Coursera — it is a scar with a
  documented reason (`app/preview.py` bypasses `app/coursera.py`), asserted
  by `test_preview_panel_wiring_and_coursera_opt_out`. Two separate
  assertions in `tests/test_static_ui.py` match the string
  `coursera_block.group(1) == "..."`; they are NOT interchangeable — one is
  `supportsLiveSync` (now `true`), the other `supportsPreview` (stays
  `false`).
- Do NOT write site-specific video-detection code for Coursera in
  `sync-controller.js` — proven unnecessary.
- Do NOT assume Coursera is slow because it is Coursera. Measured: ~1s per
  `resolve_lecture()`, no Whisper stage at all, dedicated MP3 audio source.
