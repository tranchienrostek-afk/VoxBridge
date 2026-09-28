---
memory_flow: 1
status: active
last_verified_commit: bf41bec2540aed9884b5dc001d456ebb1c7ab6f8
---
# Current State

> Reconstructed 2026-09-17 from `CLAUDE.md`, live code, and this session's
> work (Coursera source + frontend platform-detection fix + extension
> support). `CLAUDE.md` remains the authoritative, more detailed reference —
> this file is the fast-routing summary for a fresh agent.

## System in one paragraph

A local-first tool (FastAPI web app in `app/` + standalone Windows CLI
scripts at repo root) that downloads a single lecture/video from a supported
source, transcribes it (Whisper, or official subtitles when a source
provides them), translates English→Vietnamese (manual Claude-assisted or
Google Translate auto), synthesizes Vietnamese speech (VieNeu-TTS primary,
edge_tts fallback) timed to each segment, and mixes it over the original
audio with sidechain ducking. A companion browser extension
(`extension/udemy-live-sync/`) can instead play the dubbed narration
synced live alongside the source site's own player, without producing a
video file. `app/dub_helpers.py` is shared pipeline logic; `app/main.py` is
the FastAPI job orchestrator + static dashboard (`app/static/`) server.

## Capabilities that must remain

- CLI scripts (`udemy_downloader.py`, `dub_video.py`) work standalone,
  bundling `ffmpeg.exe`, independent of the web app.
- Web app job lifecycle (`queued → downloading → transcribing →
  awaiting_translation → translating → dubbing → merging → done|error`) and
  its manual-translation pause/resume (`POST /api/jobs/{id}/translation`).
- Multi-source support via `app/sources.py`'s `REGISTRY` (`resolve_profile`)
  — each source is one `SourceProfile` entry; adding a source must not
  require touching call sites, only the registry + a resolver if the
  source needs special media resolution (see Coursera below).
- `app/static/platforms.js` — the frontend's single source of truth for
  "what platform is this URL" (mirrors `app/sources.py`'s registry shape on
  the client side). Every dashboard behavior that varies by platform
  (cookie panel, live-sync auto-select, preview/audition, course-batch
  guard, clipboard autofill) must route through `detectPlatform(url)` from
  this file — never a new ad-hoc regex/if-chain.
- `extension/udemy-live-sync/content.js`'s `MATCHER_TABLE` — the extension's
  own per-site registry (name/prefix/hosts/extractId/normalizeUrl), used to
  build the sync/storage key and gate "is this a lecture page with a video
  to sync". Its video-finder (`sync-controller.js`'s `collectVideos`/
  `findPrimaryVideo`) is intentionally **generic** (traverses shadow DOM,
  picks the largest playing `<video>`) — do not add site-specific
  video-detection code; add a `MATCHER_TABLE` entry instead.
- 1010 pytest tests (`tests/`) + node:test suites (`tests/static_js/`,
  `tests/extension/`) must stay green; both are cheap to run and are the
  primary regression guard (there is no CI configured).

## Current architecture / major subsystems

- `app/sources.py` — backend source registry (`SourceProfile`, `REGISTRY`,
  `resolve_profile`). Sources present: udemy, youtube, facebook, twitter,
  instagram, linkedin, linkedin_learning, coursera, local, generic.
- `app/coursera.py` — Coursera-specific media resolver (added this session,
  see `CLAUDE.md`'s "Coursera (2026-09-17)" section for full protocol
  detail). Coursera is the first source where yt-dlp cannot work at all
  (no extractor, and the lecture page is a JS SPA with no media URL in its
  HTML) — this resolver hits Coursera's own internal API directly and hands
  yt-dlp a resolved CloudFront MP4/MP3 URL instead.
- `app/downloader.py` — per-source download orchestration; the three
  `if profile.name == "coursera"` branches sit next to the pre-existing
  `local` branches in `download_lecture`/`download_audio_only`/
  `download_subtitles_only`.
- `app/cookies.py` — `COOKIE_DOMAIN_FOR_SOURCE` map gates which cookie file
  is accepted for which source (`cookie_file_matches_source`); a source
  absent from this map accepts any cookie file (correct for genuinely
  cookie-less sources with no reuse registry, e.g. youtube — **not**
  automatically safe for a new source, see the passive-leak fix below).
- `app/static/app.js` + `app/static/platforms.js` — dashboard frontend.
  `platforms.js` (new this session) replaced ~8 duplicated regex predicates
  and 3 independent if/else chains that each had their own implicit
  "unknown → treat as Udemy" default. `app.js`'s `syncCookiePanelForUrl()` is
  now the single dispatcher reading that table.
- `extension/udemy-live-sync/` — browser extension companion.
  `sync-controller.js` (UMD, node-testable) holds pure/generic logic;
  `content.js` holds the per-site `MATCHER_TABLE` + DOM wiring;
  `manifest.json` declares `host_permissions`/`content_scripts.matches`.
- **One-click dubbing (2026-09-27, ext v0.7.0, uncommitted)** — toolbar
  popup (`popup.html/js/css`) with ONE big "Lồng tiếng" button + voice
  Nữ/Nam, dub/original volume, bilingual subtitles, subtitle styling
  (size/color/bg opacity/font/weight/reset). Flow: popup →
  `background.js` (`quick-dub:start`) → `POST /api/quick-dub`
  (`app/quick_dub.py` preset: live_sync for every web source except
  `local`, `ai_auto` if `ai_client.is_available()` else Google
  `auto_translate` — never manual-pause; VieNeu; `use_cache`; voice via
  `pick_voice(gender)`; dedup of a running job by URL) → background
  injects the panel on sites outside `content_scripts` (`ensurePanel`)
  → content script resolves as usual. Popup polls
  `GET /api/quick-dub/status?url=`. Also Alt+Shift+D (`quick-dub-start`)
  and context menus.
  - `local-fetch.js`: content-script → background port proxy for every
    request to the local server (page-origin CORS blocks direct fetch on
    unknown sites). `content.js` shadows `fetch` with it. Body streamed as
    base64 chunks; Response resolves on headers (keeps `fetchFirstByte`
    semantics).
  - `viewer-prefs.js`: shared prefs in `chrome.storage.local`
    (`quickDub:prefs`); content script applies on `storage.onChanged`;
    subtitle styling via CSS vars `--lsv-*` in `panel.css`.

## Important invariants

- **One-click dubbing (ext v0.7.0)** — see CLAUDE.md section "One-click
  dubbing from the extension": popup → `POST /api/quick-dub`
  (`app/quick_dub.py`) → live sync on any site via the background fetch
  proxy (`local-fetch.js`, port-restricted). Quick-dub must never select
  manual translation. Never widen the proxy allowlist beyond the configured
  port + sidecar.
- **A translation total failure must fail the job**, never produce a
  cached silent "done" (`TranslationUnavailableError`, blank translations
  not cached, silent manifests not cache hits).
- **Local-fetch proxy must stay port-restricted.** The panel lives in the
  page's own DOM, so page script can rewrite the `[data-port]` input;
  `background.js::isDubbingServerUrl` only allows the configured main port
  and main−1 (sidecar). Never widen `serveLocalFetchPort`'s allowlist to
  "any 127.0.0.1".
- **Quick-dub must never select manual translation** (job would hang in
  `awaiting_translation` for a one-click user).
- **A source's cookie requirement and its registry membership are
  independent decisions.** `cookies_required=False` in `SourceProfile` does
  NOT imply the source should be absent from `COOKIE_DOMAIN_FOR_SOURCE` —
  absence there means "accept any cookie file for this source", which is a
  real cross-contamination risk if a stale ref from another platform is
  still selected in the dashboard. Coursera is `cookies_required=False`
  *and* has a `COOKIE_DOMAIN_FOR_SOURCE` entry (`coursera.org`) — both are
  correct simultaneously, don't "simplify" one into implying the other.
- **Frontend platform detection lives in exactly one place** —
  `app/static/platforms.js`'s `PLATFORMS` table + `detectPlatform()`. A
  URL that matches nothing is `GENERIC`; an empty/in-progress URL is
  `EMPTY`. Neither is ever treated as "a known platform" and neither ever
  shows a cookie panel. Do not reintroduce a second detection path.
- **A live-sync platform must be added in FOUR places, and missing any one
  of them produces a symptom that looks like a different bug.** (1) the
  extension's `manifest.json` (`host_permissions` + `content_scripts.matches`),
  (2) `content.js`'s `MATCHER_TABLE`, (3) `app/static/platforms.js`'s
  `supportsLiveSync`, and (4) **the CORS origin regex in BOTH `app/main.py`
  and `app/delivery_sidecar.py`**. Missing (4) is the nastiest: the content
  script runs, finds the video and calls the correct endpoint, but the
  browser silently blocks every response, so the log shows only
  `resolver:error ... "Failed to fetch"` and a false `sidecar:probe
  alive:false` (the sidecar's `/healthz` is blocked by the same rule, so a
  perfectly healthy sidecar reads as dead). Guarded by
  `test_cors_origin_regex_covers_every_extension_platform`, which also
  asserts the two regexes stay byte-identical.
- **A feature flag in that table (`supportsPreview`, `supportsLiveSync`,
  etc.) must reflect a verified working backend path, not just "the source
  isn't blocked at the API layer".** This was violated once this session
  (see risks below) and fixed — the lesson generalizes: flipping a
  capability flag on is a claim that needs its own verification, separate
  from "the URL resolves to this source without error".
- **The extension's `collectVideos` deliberately does not traverse
  iframes**, only shadow DOM. If a new site's player is iframe-embedded,
  the generic finder will silently find nothing on that site even though
  `MATCHER_TABLE`/manifest are configured correctly. This is unverified for
  Coursera specifically (see risks).
- Full test suites are cheap (~2min pytest, <1s node) — run both after any
  change touching `app/sources.py`, `app/static/*.js`,
  `extension/udemy-live-sync/*.js`, or cookie-matching logic.
- **Subtitle source language is NOT assumed English (2026-09-25).**
  `app/downloader.py::download_subtitles_only` prefers YouTube `en-orig,en`,
  but falls back to `.*-orig` (original track of any language) and finally
  `all,-live_chat`, with `--ignore-errors` so one track's `HTTP 429` cannot
  abort the fetch. Product rule: "muốn sub tiếng gì cũng được, chỉ cần có
  sub" — only fall back to Whisper when no caption track exists at all. Any
  remaining translation path must therefore use `GoogleTranslator(source="auto")`,
  never `source="en"`. See
  `40-evolution/failures/2026-09-25-youtube-subtitles-429-and-english-only.md`.

## Current risks / known inconsistencies

1. **RESOLVED 2026-09-18 — the generic video-finder DOES find Coursera's
   `<video>`; the iframe worry was unfounded.** Evidence came from a real
   extension debug log the user pasted, not from a browser inspection:
   `content.js`'s idle-watch tick calls `resolveCurrentLecture('idle-watch')`
   ONLY inside `if (!state.connected && findVideo())`, and the log is full of
   `resolver:start ... reason:"idle-watch"` on a Coursera lecture page — so
   `findVideo()` (= generic `findPrimaryVideo(collectVideos(document))`) was
   returning a video every tick. No iframe traversal is needed for Coursera.
   Technique worth reusing: a debug log can answer a DOM question indirectly
   if you find a code path that is gated on the thing you want to prove.
2. **`supportsLiveSync` was flipped to `true` for Coursera on 2026-09-18,
   which DEVIATES from the previous session's explicit "do not flip until
   the end-to-end manual test passes" instruction.** Recorded honestly
   because the reasoning matters: risk #1 (the actual reason for that
   instruction) is now answered by evidence, the stale comment justifying
   `false` was factually wrong (it claimed the manifest lacked
   `coursera.org`, which it has had since v0.6.0), and the flag turned out
   to be much lower-stakes than the previous session believed — see the
   correction in risk #7. The truly end-to-end run (open Coursera lecture →
   panel connects → synced Vietnamese audio plays) is STILL unverified.
3. **`app/static/platforms.js`'s Coursera entry has `supportsPreview:
   false` — this is a scar, not a default.** It was briefly `true`, verified
   as broken via a real browser check (`POST /api/preview/init` 500s
   because `app/preview.py::download_preview_audio` calls yt-dlp directly
   on the raw Coursera URL, never routing through `app/coursera.py`'s
   resolver). Do not re-enable without first wiring
   `download_preview_audio` (or a Coursera-specific preview path) to the
   resolver.
4. **Dev server on port 8899 has no `--reload`** — code changes require a
   manual restart to take effect; this has caused at least one false "the
   fix isn't working" moment this session before the restart happened.
5. `PowerShell`/`Bash` background-shell memory pressure reaping (session
   infra behavior, not app behavior) killed a manually-started verification
   server mid-session; not a bug in this repo, just a fact to expect when
   running long-lived dev servers in this environment.
7. **Correction to a claim made earlier in the 2026-09-18 session:**
   `supportsLiveSync: false` was described to the user as meaning "the
   dashboard can never create a live-sync job for Coursera". That was wrong
   and was corrected. Verified by reading the code: `supportsLiveSync` is
   referenced in exactly ONE place in `app/static/app.js`
   (`autoSelectOutputModeForUrl`), and nothing else disables or hides the
   live-sync radio per platform — so the flag only controls whether Live
   Sync is auto-selected. The user could always have picked it by hand. The
   previous session's NEXT.md had stated this correctly; it was not checked
   before asserting otherwise. **Lesson: when project memory already states
   a fact about the code, verify against the code before contradicting it —
   do not assume the newer reading wins.**
8. **The only confirmed root cause of "extension never connects on
   Coursera" is the missing CORS origin.** The `supportsLiveSync` flip is a
   UX improvement (auto-select), not a second blocker.
9. This `docs/memory/` tree was fully `[UNINITIALIZED]` before this write —
   treat everything in `20-knowledge/`, `30-decisions/`, `40-evolution/` as
   empty/unpopulated unless a later session added to it; `CLAUDE.md` is
   still the deeper, more complete reference for pipeline mechanics,
   VieNeu/TTS tuning history, and the presentation-video feature.

## Verification baseline

- **2026-09-28 (mid-video audibility, committed 3156f69):** `pytest tests -q` →
  **1015 passed** (main tree); clean worktree of 3156f69 → 1015 passed + 1
  env-only failure (`test_preview.py`: ffmpeg.exe is gitignored, absent in a
  clean checkout); node suites → 118 passed (a CRLF-checkout failure in
  `live_sync_content_static.test.js` fixed by normalizing line endings).
  Full 1h live-sync run to completion with the new accumulator: 572/572
  ready, 570 voiced, 570 in_audio, 0 voiced-but-silent, file 3590s; the
  only window overlap involves an unvoiced cue (source timing). Real server: 1h video
  (zjkBMFhNj_g), prioritize 50:00 right as TTS starts → voice present in
  the served mp3 at 50:10 after 85s (checked by downloading the file and
  measuring RMS, not just the manifest flag); in-order frontier at 0:42.
  New invariants: accumulator final buffer == index-order placement for any
  arrival order; `in_audio` comes from what the exported file contains
  (captured at buffer copy); progressive exports reach the furthest placed
  clip.
- **2026-09-28 (latency session, latest):** `pytest tests -q` → **1010
  passed**; node extension/static suites → **118 passed**. Real server
  (prewarmed, gpt-5.4, concurrency 12): click→first audio 148s (2h, 1106
  cues) and 178s (2h13m, 1274 cues), was ~270s (1h). Not verified: the
  user's own popup re-test after these fixes; mid-video/seek-ahead
  audibility (known gap — accumulator places strictly in index order).
  New invariants: progressive exports stop at the placed frontier (only the
  final `force` export is full length) and the extension controller must
  never `play()` past `audio.duration`; half-built manifests with no live
  job are not cache hits; AI guard calls stay chunked + parallel.
- **2026-09-28 (one-click + key rotation):** `pytest tests -q` → 995
  passed; extension/static node suites → 117 passed. Real run on the
  restarted server (gpt-5.4, new Azure key): YouTube BqSxjmvXzzY quick-dub
  → 48/48 cues translated/voiced/in_audio in 144s (0.52x of 275s); in real
  Chrome the panel auto-connected through the proxy, bilingual subtitles
  rendered (EN small above, VI below), panel volume slider round-trips
  through `chrome.storage` and ducks the video (25% speaking / 45% gaps).
  NOT yet verified live: popup click on a site outside the CORS regex
  (Claude-in-Chrome cannot click the toolbar popup).
- Server currently runs as a Claude background task logging to
  `logs/server_quickdub.log` (`start.bat` launched from the agent did not
  survive). If the session ended, restart with `start.bat`.
- **2026-09-27 (one-click session):** `pytest tests -q` → **988 passed**;
  `node --test tests/extension/{quick_dub,local_fetch,viewer_prefs,
  live_sync_controller,live_sync_content_static}.test.js
  tests/static_js/platforms.test.js` → **117 passed**. Real Chrome
  (restarted server + reloaded ext): YouTube quick-dub job → panel
  auto-connected through the background proxy, audio played, subtitle CSS
  vars applied. **Blocked E2E**: AI key → `AuthenticationError`, Google
  Translate → `TooManyRequests`, so every translation was empty and the job
  still ended `done` with 0 voiced cues. Popup click on a non-CORS site and
  bilingual rendering with real translations NOT yet verified live.
- Last verified commit: `bf41bec2540aed9884b5dc001d456ebb1c7ab6f8` (HEAD;
  **all Coursera + platforms.js + extension work described here is
  uncommitted** — `git status` shows ~50 dirty files as of this write,
  spanning this session's changes plus pre-existing unrelated work).
- Relevant tests/runtime checks, all green as of this write:
  - `python -m pytest tests -q` → **975 passed** (2026-09-18, 4m05s)
    (`C:/Users/Admin/AppData/Local/Programs/Python/Python311/python.exe`,
    **not** the bare `python`/`pytest` on PATH — see `CLAUDE.md`/
    `tests/test_platforms.py` conventions if that trips a fresh agent up).
  - `node --test tests/static_js/platforms.test.js
    tests/extension/live_sync_content_static.test.js
    tests/extension/live_sync_controller.test.js` → **86 passed**
    (2026-09-18).
  - Real-browser check performed (Claude-in-Chrome, dashboard only, not the
    extension): pasting a Coursera URL with a stale Udemy `cookie_ref`
    present correctly hides all cookie panels and clears the stale ref;
    confirmed via direct DOM/network inspection, not just the test suite.
  - NOT verified in a real browser: the extension's Coursera support
    (item 1 in risks above) and the dashboard preview-panel fix's live
    re-confirmation (dev server was killed by memory pressure before a
    second real-browser pass could complete — the *code* fix and its unit
    tests are solid, only the final live re-check is outstanding).

- **2026-09-28 handoff note (one-click session closing):** a parallel session is
  actively changing `app/ai_director.py` (guard-latency option (a)) and owns
  `NEXT.md` updates — (b) mid-video audibility is recorded there as DONE.
  Re-read `NEXT.md` → CURRENT FOCUS before continuing; do not assume this
  file's older baselines reflect that work.
