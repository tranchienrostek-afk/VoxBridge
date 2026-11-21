# Roadmap: extension always present, existing dub attached at once

Started 2026-11-21. Owner-approved plan (Vietnamese original):
`C:\Users\Admin\.claude\plans\i-u-tra-v-l-p-toasty-moore.md`.

## Goal

Open any video page and the Live Sync panel is there. An existing dub (finished
or still rendering) attaches in about 2 s. Pressing play plays the dub. No F5,
no extension reload.

## Diagnosis (2026-11-21)

Labels: MEASURED = timed or sampled that day. CODE = read in source.
INFERRED = reasoning, not verified.

1. **The dashboard freezes the main server.** MEASURED.
   - `app/static/app.js:3653` polls `GET /api/live-sync/artifacts` every 5 s
     (`COURSE_POLL_MS`, `:193`), also while the tab is hidden.
   - The route (`app/routes_live_sync_artifacts.py:143-172`) is `async def` and
     parses all 759 manifests (115 MB) on the event loop. One call took 22–30 s.
   - `py-spy dump --pid <main>`: 5 of 5 samples over 10 s were inside that route.
   - Trivial main requests (`/api/jobs/active`) then took 2–10+ s.
   - `output/perf/*.json` `loop_lag_ms` shows many 3–9 s values, two above 50 s.
2. **The extension's connect path waits on the main server.** CODE.
   - `connect()` awaits `syncCookiesWithLocalServer()` (`content.js:2193`): a
     POST to the main port with no timeout, on every connect, on every site.
   - While it waits, `state.connecting` makes resolve and auto-reconnect skip.
   - INFERRED: connect time therefore equals main-server stall time.
3. **The popup polls main too** (`popup.js:245-251`, every 2 s, no timeout). CODE.
4. **The sidecar (:8898) is fast.** MEASURED with curl: resolve 0.08–0.32 s,
   manifest 0.05 s, 3.5 MB audio 0.07 s. Audio sizes: median 1.2 MB, p90 6.2 MB,
   max 48 MB. The path through the extension proxy is not measured yet.
5. **Reloading the extension orphans every open tab.** CODE. No re-injection in
   `background.js`; the old panel blocks a new one (`content.js:3-6`).
6. **The panel does not heal.** CODE. `×` removes it for the page's life
   (`content.js:2469`); the ping still answers ok, so nothing re-injects.
7. **Sites outside the manifest list never auto-show.** CODE.
8. **URL variants that 404 although a dub exists.** MEASURED: `youtu.be/ID`,
   `m.youtube.com`, `youtube.com` without `www`, `/embed/ID`, `/live/ID`, bare
   `coursera.org`. Cause: host equality in `_manifest_matches_url`
   (`app/live_sync.py:348-350`); no embed/live in `extract_youtube_id`.
9. **Slow retry.** CODE. One failure costs 5–30 s; no retry on tab focus or play.
10. **Stale connect.** CODE. `connect()` captures sync id and video before the
    cookie await; a video change meanwhile can attach video A's dub to video B.

Not reproduced: why the panel is missing on a listed site in a fresh tab. No
browser was reachable from the session. Candidates, most likely first: `×`
pressed earlier on the same SPA page; orphan after reload; the page wiping the
node; a reload that caught a half-edited file; site access "on click"; the
global collapsed/position state (`content.js:618-624`).

Other facts found: `output/live_sync/index.json` holds 16 of 759 entries
(`save_index` is not atomic); 193 artifact folders have no audio; RAM was 1.2 GB
free with the main process at 5.3 GB private.

## Stages

Rule: the playback path must not touch the main server. Each stage ends in a
check that can fail. Tests first.

| Stage | Work | Check |
|---|---|---|
| 0 | `validation/measure_time_to_dub.py` (Playwright + loaded extension, YouTube URL fulfilled by a local page). ms timestamps and a `boot` line in `debugLog`; ping reply carries panel state and recent log lines. | Script prints p50/p90 with the dashboard open and closed. |
| 1 | Extension off the main server: new `connect-gate.js` (attempt epoch, one retry scheduler, retry-now on visibility/focus/pageshow/play); `connect()` takes the manifest from resolve, prefetches audio at resolve, drops the awaited cookie sync and the `/healthz` probe; cookie sync moves to `background.js` (only where needed, throttled, 5 s timeout); popup status gets a timeout. | Time-to-dub p90 under 2 s (provisional) while main is still stalling. |
| 2 | Unfreeze main: mtime+size summary cache and a `def` route in `routes_live_sync_artifacts.py`; `pollWhileVisible` in `app.js`; artifacts list only on the History tab, every 60 s. | `/api/jobs/active` under 0.2 s for 20 calls with the dashboard open. |
| 3 | Presence: generation marker and takeover, `×` collapses, re-attach when detached, re-inject open tabs on install/startup, `local-fetch.js` fails fast when the context is dead. Manifest 0.12.0. | `validation/presence_check.py`: three tabs survive an extension reload without F5. |
| 4 | Resolve correctness: match by platform + id, embed/live ids, same normalizer on both sides, a "preparing" answer before the first manifest, atomic `save_index`. | The six URL variants resolve. |
| 5 | Generic sites auto-show. Waits for the owner's choice: (A) a tiny script on all URLs, or (B) per-origin optional permission. | — |

Cut on purpose: a full connection state machine, a toolbar badge, a popup
diagnostics screen, an in-flight-path middleware.

Constraints: restart :8899 only when `GET /api/jobs/active` is idle. The owner
reloads the extension. Keep the service-worker proxy; do not point `audio.src`
at `127.0.0.1` (Chrome Local Network Access gates page-level loopback requests).

## Progress

See `../../10-current/NEXT.md` for the live status of each stage.
