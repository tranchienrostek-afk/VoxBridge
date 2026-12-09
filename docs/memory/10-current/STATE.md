---
memory_flow: 1
status: active
last_verified_commit: bf41bec2540aed9884b5dc001d456ebb1c7ab6f8
---
# Current State

> **2026-12-03 — Owner report: "extension không thể đẩy bản lồng tiếng" for YouTube `ViFC4lhO55c`. Diagnosis only; no code changed in this session.**
> - Server side is healthy. Job `0574dd5e` (01/12) is done. Its manifest `yt_ViFC4lhO55c_a4d922fd352357aa` has 546/546 translated and 545 in audio (`audio_000026.mp3`, 13 MB, 3295.7 s). `/api/live-sync/resolve` returns 200 on both :8899 and :8898, also for `&t=`, `&list=`, `youtu.be` and `m.youtube.com`. Audio range GET returns 206.
> - Ruled out: quick-dub mixing it up with the other running job `ca66cb0b` (a Light Cone podcast, `awaiting_translation`, created 15:44). `find_running_job` compares the full raw URL.
> - Extension v0.12.0 from disk, in a Playwright Chrome (`.claude/tmp/yt_ext_probe.py`, run with Python311): the panel reads "Đã kết nối · 546/546", and the VI audio and subtitle follow the video for about 30 s. Then YouTube shows "Something went wrong" (it blocks the bot). Side bug seen at that point: the dub audio kept playing and looped from 0 while the video sat at readyState 0 and paused. Not fixed.
> - YouTube publish for `0574dd5e` has status `idle`, i.e. it was never attempted since the 15:28 server restart.
> - 161 node tests in `tests/extension/` pass. The owner's real Chrome could not be inspected because the claude-in-chrome extension was not connected.

> **2026-11-29 — UI/UX of every page redone ("Giấy & mực"); installed in the working tree, uncommitted; passed the read-only checks on the running server.**
> - Dashboard `app/static/`: new `index.html`, 13 stylesheets under `css/`, self-hosted fonts, new `job-form-ui.js` and `batch-view-ui.js`. Every old element id and job-form field is kept; existing scripts changed only by exact-count text edits. The old dashboard stays at `/static/classic/index.html`.
> - Extension v0.12.0: popup restyled with the same tokens, in-page panel / quiz / slides / highlight picker / ChatGPT helper panels restyled, panel wording in Vietnamese. The owner must reload the extension to see it.
> - Verified: 60 pytest (5 follow every linked file through the app, 7 test the install/rollback script), 237 node tests, 68 browser checks with fixtures and the same 68 against the running server (read-only; the owner started it at 21:57), 102 dashboard and 28 extension screenshots read, contrast of 58 + 35 colour pairs.
> - An independent review (other model) found two behaviour bugs and three gaps in the rollback script; all fixed and each bug now has a browser check that failed before the fix.
> - NOT verified: the extension inside a real Chrome, other browsers.
> - Structure, invariants, check commands, rollback: `../20-knowledge/modules/dashboard-ui.md`. Decision trail: `.audit/ui-redesign.tsv`.

> **2026-11-21 — Diagnosis of "extension slow / missing on new tabs"; no code changed yet.**
> - Measured: the dashboard polls `GET /api/live-sync/artifacts` every 5 s and each call parses all 759 manifests (115 MB) on the main event loop (22–30 s per call). Main requests then take 2–10+ s. The sidecar on :8898 stays fast (resolve 0.08–0.32 s).
> - Read in code: the extension's `connect()` awaits a no-timeout cookie POST to the main port before it loads manifest and audio, so playback waits on the stalled main server.
> - Full findings, evidence and the approved six-stage plan: `../20-knowledge/roadmaps/extension-presence-instant-attach.md`. Stage status: `NEXT.md`.
> - Diagnostic recipe that found it: `py-spy dump --pid <main pid>` (py-spy is installed under Python311\Scripts) and read the `MainThread` stack.

> **2026-11-17 — Session with no project code change: installed the Claude Code plugin `pstack@pstack-claude` v0.9.138 (user scope, outside this repo).**
> - Only `~/.claude` changed (marketplace `pstack-claude` + plugin cache). No file under `app/`, `extension/` or `tests/` was edited in this session; the newest code changes (`app/main.py`, `app/live_sync.py`, 2026-11-13) are the ones already recorded in the 2026-11-13 entry below.
> - Verified: `claude plugin list` shows it enabled; its SessionStart hook ran locally with exit 0 and only prints a routing note (prefer `pstack:poteto-mode` for multi-file/design/unknown-cause work). Takes effect in the next session.

> **2026-11-13 — YouTube `3TwbE7gv6qo`: restored incomplete Live Sync audio.**
> - Job `cfc1f817` said done (474/474 ready), but `audio_000025.mp3` held only 431 voiced cues, lasted 2655.360s, and left 43 `voiced:true,in_audio:false` cues. The extension correctly blocked playback in those windows forever. The original final-export exception is unavailable; do not infer file locking or disk exhaustion.
> - Rebuilt all 474 cues from the existing raw default/VieNeu cache, without translation or TTS, via `scratch/repair_youtube_live_sync.py`. Manifest now serves `audio_recovered_20261113.mp3` (2897.856s); original MP3 and manifest backup in `temp_runs/repair_3TwbE7gv6qo/manifest.before.json` retained.
> - Chromium played/seeks at 0.5, 2634.5, 2656, 2800, 2895.9s with no media errors. `scratch/verify_youtube_readiness.cjs` reproduces all 43 blocked windows before repair and validates 474 ready windows plus controller auto-resume afterward. Both running servers serve the repaired manifest; this repair needs only F5 on YouTube.
> - Uncommitted prevention changes: final export failure now raises instead of reporting done/cleaning fitted WAVs (`app/main.py`); `manifest_is_complete` rejects voiced cues explicitly absent from served audio (`app/live_sync.py`), so incomplete artifacts cannot become successful cache hits. These guards were deployed in the follow-up below. External Codex/Claude analysis was denied by automatic approval review; local verification performed instead, dual-model review remains outstanding.
> - **Follow-up 2026-11-13 17:45, now deployed:** owner requested durable tracing and one validated final audio. Finalization shows `merging` at 95%; verifies all truthy TTS results have placed clips, retries unreadable clips instead of force-sealing them away, validates encoded duration with ffprobe BEFORE atomic publication, and refuses a final attempt that did not create a new file. Completion/cache guards above are live after restarting BOTH main (PID 24108) and sidecar (PID 18284) while `/api/jobs/active` was idle. Services run hidden with stdout/stderr in `logs/*20261113_174508*`.
> - `export_events.jsonl` beside exported audio records snapshot/encode/validation/replace/finalize events, traceback, stderr, errno/winerror, disk free, RAM available, process RSS and final attempt/job id. Diagnostic writes are best-effort with stderr fallback. `np.clip(..., out=int16_buffer)` avoids the full int32 clipping temporary. The old perf snapshot records RAM up to 98%; this is evidence of pressure, NOT proof of the original exception.
> - Verification after follow-up: 128 related Python tests + 95 JS tests pass. New fault tests cover FFmpeg failure, memory allocation failure/released lock, unwritable journal, missing voiced clip/retry, truncated encoded audio/non-publication, all 5 failed final-attempt logs. Re-assembling the real 474 cached fitted WAVs via the new final checks produces an MP3 byte-identical to the recovered audio (`scratch/verify_final_export_cached.py`); post-restart Chromium seeks still pass. No fresh TTS/translation job was invoked. Required external CCG review remains outstanding after automatic approval rejection.

> **2026-11-06 (later) — ElevenLabs re-dub of the same FB reel (new script, nothing else changed).**
> - **Owner request and voice.** The owner wanted a better voice. Cloning Ronaldo's voice was declined (a real person, no consent), and the owner chose another male voice: "Cuong Nguyen - Calm Narrator" (Eleven v4).
> - **New file: `validation/redub_elevenlabs.py`.** It is standalone and not wired into the pipeline or the UI. Modes:
>   - `list`, `sample` and `full` call the API (needs `ELEVENLABS_API_KEY`, not set);
>   - `--mp3-dir` assembles from `el_NNN.mp3` files made on the ElevenLabs web UI instead.
> - **How `full` assembles.** It groups manifest cues (gap ≤0.45s, ≤11s) from 64 down to 43. Each cue can use the silence up to the next one. It fits with `check_and_stretch`, places with `overlay_segments`, then renders with `build_render_command_from_live_sync`, using the small ASS raised to 20% of frame height.
> - **Output:** `output/livesync_fb_1108772172052484_91570c49d39be280_elevenlabs.mp4` (4:59.8). The source mp3s are in `output/elevenlabs_web/`.
> - **Verified:** Whisper base gives `vi` with matching text at 1:40–2:00. The frame check is OK. Tempo averages 1.13, max 1.39.
> - **Web-UI capture trap:** for a MediaSource `blob:` src, neither fetch nor anchor download works. Capture it via a `SourceBuffer.appendBuffer` hook. Details are in NEXT.md.

> **2026-11-06 — Rendered an mp4 for FB reel `fb_1108772172052484_91570c49d39be280` (no code changed, no upload).**
> - The owner asked to "ghép vào video đầu ra". The job was live sync only (job `2e7babf2`, 64/64 cues).
> - **How it ran.** A scratch script called `routes_youtube.render_publish_video(job, plan, "facebook", update)` directly, with no upload and no running server needed.
>   - Output: `output/livesync_fb_1108772172052484_91570c49d39be280_youtube.mp4` (+ `.json` meta).
>   - Size 134 MB. Length 4:59.8, against a manifest duration of 295.7s.
>   - h264 1276x718 + aac mono.
>   - Took 151s in total: anonymous FB download about 54s, render about 97s.
> - **Verified.** Whisper base on 0:15–0:30 detected `vi`, with text matching the cues. A frame at 0:20 shows the small Vietnamese subtitle burned bottom-center.
> - **Known cosmetic issue.** The reel has its own burned-in English captions at the same bottom position, so the two overlap. A future option is a top-position or raised subtitle for sources with hard captions.
> - The source video is now in the video cache for `https://www.facebook.com/reel/1108772172052484`.
> - Uncommitted code from earlier sessions (see the entries below) is unchanged.

> **2026-11-04 (later) — TTS cue cache auto-eviction (uncommitted).**
> - New module `app/tts_cache_gc.py`.
> - Eviction rules:
>   - delete a `downloads/_cache/tts/<video_id>` dir that is idle longer than `TTS_CACHE_MAX_IDLE_DAYS` (default 3);
>   - then evict LRU dirs until the total is ≤ `TTS_CACHE_MAX_GB` (default 5);
>   - setting either value to 0 turns that rule off.
> - Never evicted: video ids of non-terminal jobs in `jobs`, and of pending/running lectures in any `linkedin_translate_batches/*.json`.
> - `cache.get_cached_tts_cue` now `utime`s a hit, so a re-dub served entirely from cache counts as in use.
> - Wiring: `main.py` startup runs `_tts_cache_gc_loop` (not under pytest). First run is 10 min after startup, then every 6h, in a thread. It logs `[CACHE] Dọn cache giọng: ...`.
> - Tests: `tests/test_tts_cache_gc.py` (5) plus cache/batch_youtube/prewarm, 40 passed.
> - Not live yet: needs a server restart.
> - C: usage found so far: Docker `docker_data.vhdx` 53.4 GB, pagefile 10.8 GB, hiberfil 6.3 GB, Claude Desktop VM `rootfs.vhdx` 7.5 GB, HF cache 15 → about 5.6 GB after the snapshot cleanup, Playwright 3.5 GB. A full C: scan is still running in the background.

> **2026-11-04 — Batch-import button: processing panel in place (uncommitted), plus C: cleanup.**
> - **Problem.** Clicking "📥 Nhập & bắt đầu lồng tiếng cả lô" (`#translateListImportBtn`) only printed one line. It then opened the shared "Tiến độ dịch theo lô" detail panel at the bottom of the page, which LinkedIn batches also use, so batches got mixed together.
> - **Fix.**
>   - `app/static/translate-list.js` now draws `#translateListRun` right under the button.
>   - Panel states, set as `data-state`: checking → starting → running → done / partial / blocked / stalled / error.
>   - What it shows: an overall % ring, the current video with an equaliser and bar, a list of every video, and Dừng lô / Tiếp tục.
>   - When a translation is too short (422), each video gets a coverage bar.
>   - It polls `GET /api/linkedin-learning/translate-batch/{id}` every 2.5s.
>   - The importer no longer calls `loadLinkedInTranslateCourseDetail`.
>   - Pure helpers `summarizeRun` and `coverageRows` are exported.
>   - CSS is `.tl-run*` in `style.css`. The rule `#translateListCard .hidden` is needed because the global `.hidden` is one class and later `display:flex` rules override it.
> - **Backend.** `set_lecture_progress(..., progress=None)` now stores `current_progress` (0–100, clamped). It is cleared when the lecture leaves running.
> - **Verified.**
>   - JS tests: 203/203 pass. Related pytest: 87 pass.
>   - Playwright screenshots on :8899 with mocked API: checking, running, done and blocked, in dark and light. One bug was found and fixed: the indeterminate ring was overridden by the inline dashoffset.
> - **Not done.**
>   - Server NOT restarted, so the per-video % shows 0 until a restart.
>   - At check time 6 `list-*` batches were `status: running` while `/api/jobs/active` was idle. Whether they are really running or stale is unknown.
> - **C: cleanup.** Free space went from 10 MB to 22 GB, with owner approval:
>   - old TTS cue cache: 9.5 GB → 170 MB;
>   - 22 duplicate VieNeu HF snapshots: about 9.4 GB; only `refs/main` (61b85e3) is kept;
>   - Temp files older than 7 days.
>   - Docker (54 GB) is still deferred.

> **2026-10-24 (night) — `/api/translate-text` now uses `gpt-5.4-mini` (owner's request), uncommitted.** Env `TEXT_TRANSLATE_DEPLOYMENT` (default `gpt-5.4-mini`). `ai_client.chat_text(..., model=)` forces ONE deployment for that call: no silent gpt-4o-mini fallback and it never rewrites the server-wide `_state["deployment"]` (stays `gpt-5.4`). Verified the deployment exists (`gpt-5.4-mini-2026-03-17`). Warm latency mini ≈ 1.0–2.1s vs gpt-5.4 ≈ 1.0–1.3s on a short line (n=3 each, noisy) — mini is NOT measurably faster here. The first AI call after a restart was 9s/18s/63s (APITimeoutError retries while VieNeu loads), so a startup task (`_warm_up_translator`) now translates "Hello" in the background; after that restart (20:38, `logs/server_10242038.log`, settled 150s) the first user-style call took 1.7s, 0 timeouts, 0 fallbacks. pytest 6 (+ai tests 17) passed.
>
> **2026-10-24 (evening) — Same translator now also covers Coursera quiz pages (`/learn/<c>/assignment-submission/<id>/.../attempt`), uncommitted.** `coach-translate.js` is profile-based (`coach` | `quiz`): quiz blocks = `[data-testid="cml-viewer"] p, li` (5 questions + 20 options on the practice quiz), translation inserted AFTER `.rc-Option` (never inside the `<label>`, so it cannot toggle an answer). The page carries a 1x1 hidden div with text addressed to AI assistants; blocks with offset ≤2px are skipped (`isVisibleBlock`). Backend: system prompt now says translate only, never answer, never add markdown; `strip_added_markup()` removes `**`/`##` the AI invented (seen live: "hở##"). The extension only reads/translates; it never selects or submits. Tests: pytest 6, JS 6 passed. Server restarted idle 20:24 (`logs/server_10242024.log`). Measured after restart: first call 18s (cold), then 1.2s.
>
> **2026-10-24 (later) — Coach translation BUILT, not live (uncommitted).** Owner: types Vietnamese, Coach answers English, wants Vietnamese under each reply, fast. New `app/routes_text_translate.py` (`POST /api/translate-text`, one AI call per paragraph in parallel, LRU cache, Google fallback) + extension `coach-translate.js` (reads `[role=log] .coach-response` blocks, translates each paragraph once stable 350ms, never touches the input box) + manifest entry on coursera.org. Measured: AI warm ~1.1s per short line, cold first call 8.85s (script sends a warm-up "Hello"); Google gave TooManyRequests on the first call. Tests: pytest `tests/test_text_translate.py` 5 passed, JS `coach_translate.test.js` + live_sync_content_static 55 passed. NOT verified: the real browser path (extension not yet reloaded by the owner). **Server restarted 19:53 while idle (`logs/server_10241953.log`, sidecar kept) and the route is live:** settled server = 1.3–1.7s for a fresh short paragraph, 5.9s for the first one, ~2.0s for 3 paragraphs in one call. Right after the restart (VieNeu loading + dashboard polling) even `/api/jobs/active` took 4–8s, event-loop lag warnings, and `/api/translate-text` hit `APITimeoutError` retries and hung 60–90s — wait ~1–2 min after a restart before judging Coach latency.

> **2026-10-24 — Owner asked: can the extension translate a Coursera Coach page (`/learn/<course>/coach/<id>/<slug>`) realtime? Answer: not today. No code changed.**
> - `app/` has no handling for `/coach/` links (grep for "coach" = 0 hits). An anonymous request to the URL returns HTTP 200, but the body was not inspected, so it may be an empty SPA shell.
> - Unverified: whether the page has fixed content or is a per-user AI chat session that needs a login. Two possible goals are open: (A) on-screen translated text per message, (B) Vietnamese voice per message by reusing "Đọc ngay".

> **2026-10-22 ~18:10 — IBM Learning Sessions podcast links supported (uncommitted).** The owner asked for the mp3 of `learning-sessions.skills.network/view?shareId=nuo0alqc`. The anonymous API returns the transcript plus a presigned mp3 (4:43). Delivered by hand to `output/ibm_learning_session_nuo0alqc/` (`podcast_en.mp3`, `transcript_en.txt`). It is now wired: `app/learning_sessions.py`, a branch in `web_article.fetch_article_sync`, and `tests/test_learning_sessions.py` (6). pytest is green. Server restarted while idle (pid 10620, `logs/server_10221806.log`). On :8899 the real link exported 24 lines plus the mp3 media link (~28s).

> **2026-10-22 ~17:35 — Storyline labs supported in "Trang web chữ" (uncommitted).** This was option A from the earlier entry, which the owner asked for as "tải 2 file". New `app/storyline.py` (+ `tests/test_storyline.py`, 11 tests). `web_article` now has a Storyline branch and `WebArticleHTTPError(status)`. The export adds `export_markdown`, and the panel has the button `readingDownloadMdBtn` (rd5). pytest 1258 passed, JS reading_dub 11/11. Server restarted while idle (pid 7132, `logs/server_10221733.log`, sidecar adopted). The real IBM link on :8899 returned 200: 189 lines, .txt + .md, ~20s.

> **2026-10-22 — Owner asked: can the extension translate an IBM Skills Network lab (`cf-courses-data.s3...appdomain.cloud/.../Choose_Architecture/index.html`)? Answer: not today. No code changed.**
> - The page is an Articulate Storyline 360 player (v3.65). Text lives in `html5/data/js/data.js` + one `<slideId>.js` per slide (`window.globalProvideData('slide', '<json>')`). It has 12 content slides and NO mp3/mp4 (checked per slide).
> - Live sync needs a `<video>`, so it does not apply. `web_article.fetch_article_sync` returns only 2 lines (title + "Internet connection lost...").
> - Verified: all slide text (`text`/`altText`/`title`) is readable by evaluating each slide js with a `globalProvideData` shim (scratch script, not in repo).

> **2026-10-19 ~14:50 — "Dub ready but can't hear it" on YouTube rmvDxxNubIg (uncommitted).** The server side was complete: manifest 236/236 cues, mp3 served on :8899 and :8898, and resolve matches `&t=209s`. The blocker was the extension's Learning quiz. It was on by default and pauses video + dub for 3–4 questions every ~3 min, with no skip. A mid-video start (`t=209s`) fired the 180s batch at once.
> - Fix in `content.js`: the quiz is now opt-in (no `checked`). Saves write `learning:{enabled, optIn:true}`, and restore turns it on only when `optIn && enabled`, so old auto-saved `enabled:true` values are ignored.
> - Verified with a real browser (Playwright `--headless=new` + the unpacked extension, `.claude/tmp/yt_ext_probe.py`). Before: paused at 214s behind the quiz overlay. After: plays through, VI audio at 243.3s vs video at 243.6s. JS extension tests 150/150.
> - Also found: the server and the sidecar died at 14:22 with `forrtl: error (200) ... window-CLOSE event`, i.e. their console window was closed. Restarted at 14:24 (py.exe, console, pid 2808). Recorded in CLAUDE.md.

> **2026-10-19 ~11:20 — DeepLearning.AI in the "Khóa học" batch card (uncommitted).** The card "Dịch theo danh sách video / module" now loads a DLAI course outline (modules → video lessons), the same way as Coursera, via the new `GET /api/course-outline` (Coursera + DLAI; `/api/coursera/outline` kept). pytest 1247 passed, JS translate_list + platforms 17 passed. Live on :8899 (restarted while idle): evaluating-ai-agents → 15 videos, all correctly flagged done; agentic-ai → 5 modules / 31 videos, 0 done.

> **2026-10-17 ~01:15 — Session distilled.** CLAUDE.md now has the Đọc ngay measurements, the DLAI anonymous-view limitation, a section "Delivery sidecar + safe restarts", and a re-entry line. New memory: feedback_stream_long_outputs and project_web_reading_and_dlai. No code changed since the last test run (pytest 1231, JS 188). Server_run16 is up with a healthy sidecar. The open items are listed in NEXT.md.

> **2026-10-17 ~01:00 — The agent's restart (~00:47) killed the owner's awaiting_translation job (DLAI gz8ys) → "Job not found".**
> - The cause is the agent's restart, not DLAI code. gz8ys resolves in 0.66s and has 148 official cues.
> - Added `GET /api/jobs/active` (`app/main.py::list_active_jobs`, declared before `/api/jobs/{job_id}`). It lists every non-terminal in-memory job plus running Đọc ngay readings, and reports `idle`.
> - Tests: `tests/test_active_jobs.py` (2) plus the job API tests, 23 passed.
> - Not live yet: server_run16 predates it. Do NOT restart until the owner says the server is free.
> - Feedback memory: `feedback_check_all_jobs_before_restart.md`.
> - Session distillation table: presented to the owner, awaiting approval (16 items; see NEXT).

> **2026-10-17 ~00:50 — Owner reported "Extension không kết nối được" on DeepLearning.AI.**
> - Logs show the extension DID connect later:
>   - quick-dub returned 200;
>   - resolve, manifest and audio returned 200 for `dl_..._94f956aa`;
>   - the owner's job dc55886c → `dl_..._7fcbca28` is done.
> - The message comes from `background.js` when the `fetch` to `/api/quick-dub` throws. It most likely hit one of the agent's 3 server restarts. That is an inference: the click time is unknown.
> - Real bug found: the delivery sidecar on :8898 was dead, with no process and no trace, because its stderr went to DEVNULL. Requests fell back to :8899, which lags up to 7s under TTS.
> - Fix in `app/main.py`:
>   - `_sidecar_alive()` probes `/healthz` for the sidecar's role;
>   - spawn adopts a sidecar that is already alive;
>   - stderr goes to `logs/delivery_sidecar.log`;
>   - `_sidecar_watchdog` checks every 30s and respawns, at most 10 times.
> - Tests: `tests/test_sidecar_watchdog.py`. server_run16 is up with a healthy sidecar.

> **2026-10-17 ~00:25 — Real runs on :8899 (server_run15, restarted 3x by the agent after the owner's dub finished).**
> - The owner's full Anthropic dub (old flow) finished: 270 cues, a 39:27 mp3, about 45 min of work. VieNeu throughput on this machine is about 0.85x realtime.
> - Đọc ngay (`/live`):
>   - First audio at 30.1s before the fix, 17.4s after it. The fix runs only TTS worker 0 until the first cue is ready.
>   - AI translation takes 4.5–6.4s per batch, whatever the size (1/3/8 lines). Google was 7.5s for one line.
>   - Generation runs at about 0.85x playback. The player now waits for 3 contiguous ready cues (`RESUME_BUFFER`, `readyAhead`) after an underrun.
> - DeepLearning.AI quick-dub, lesson sqkza (3:53):
>   - official VTT, no Whisper; 41 cues; live sync ready in 3m41s (`tts_done` 172s);
>   - `/api/live-sync/resolve` finds `dl_evaluating-ai-agents_sqkza_*` with and without a query string.
>   - Anonymous headless Chromium sees a "Log In to Continue" modal and no `<video>` (Vidstack `vds-video-layout`). A logged-in page was NOT checked, because claude-in-chrome was not connected.

> **2026-10-17 ~00:30 — DeepLearning.AI is a new video source (uncommitted).**
> - `app/deeplearning_ai.py` parses `__NEXT_DATA__` from the anonymous lesson HTML. It reads tRPC `getLessonVideo`: an HLS master, `mp4360pUrl`, and the official VTT. The `subtitle` field is a JSON *string*.
> - Wiring:
>   - profile `deeplearning_ai`/`dl` in `app/sources.py`;
>   - 3 downloader branches next to the Coursera ones (video = HLS ≤720p, audio = MP4 360p, subs = VTT);
>   - `deeplearning.ai` added to the cookie domain map and to BOTH CORS regexes;
>   - `platforms.js` entry (liveSync on, preview off);
>   - extension v0.11.0: manifest host + content.js matcher.
> - Verified against the real lesson sqkza:
>   - resolve 0.76s;
>   - 68 official cues;
>   - audio wav in 6.9s;
>   - 720p mp4 (3:53, h264 + aac) in 7.6s;
>   - pytest 1231 passed, JS 186 passed.
> - NOT yet verified: a full job on the server, and extension live sync on the real page.

> **2026-10-16 ~23:50 — "⚡ Đọc ngay" (streaming reading) built, not yet run for real.**
> - `app/reading_live.py` (LiveReading) does auto-translate in batches of 8, then 25, then per-cue TTS in cursor order. Each cue is written to `readings/<id>_live/lDDDD_PP.mp3`, and the full `_vi.mp3` is assembled at the end.
> - Routes: `POST /api/reading/{id}/live`, `/seek`, and `GET /cue/<name>` (`app/routes_reading.py`).
> - Player: `reading-dub.js` (`nextCuePosition`), with click-to-jump.
> - Verified:
>   - pytest: 1219 passed. JS: 38 passed.
>   - Headless player against a mocked API: in-order playback, failed and empty cues skipped, jump works, 0 JS errors.
> - NOT verified: a real AI + VieNeu run on :8899. That server still runs the pre-live code (started 23:23).

> **2026-10-16 ~12:36 — YouTube re-login + publish verified end-to-end by the owner.**
> - Job b400c480 (`yt_MN9dGgmLyso_a6a151ec2a01b7f7`) was uploaded private as https://www.youtube.com/watch?v=VucWw3ahnu8.
> - The render is kept at `output/livesync_yt_MN9dGgmLyso_a6a151ec2a01b7f7_youtube.mp4` (271 MB).
> - Retention:
>   - per-job publish KEEPS `*_youtube.mp4` and reuses it unless its sources are newer;
>   - batch publish DELETES the render, the source and the TTS cache after each upload;
>   - the render path is not stored on the job (deterministic name).
> - Watch whether the token dies again around 10-23. That would suggest the OAuth app is in Testing mode (7-day refresh). This is unverified.

> **2026-10-16 — Lịch sử tab hid the "📺 Đăng YouTube" button (fixed; static-only, no restart).**
> - Cause: 208 "Bản lồng tiếng dở dang" cards sit above the history table, and the search matched only `job.url`, which has `?v=` stripped.
> - Fix:
>   - the broken-sync list now sits in a collapsed `<details id="brokenSyncDetails">` ("Xem N bản dở dang"), and the card stays on top as before;
>   - `historyMatches` also searches `source_url`, `message` (which holds the sync id) and `id`.
> - Verified: `test_static_ui.py` 35 passed. A headless Playwright check (`temp_runs/_diag_k6RMl/history_check.py`) finds b400c480's YouTube button when searching the video id and the sync id (screenshot taken).

> **2026-10-16 — "📺 Đăng lên YouTube" looked like a silent background run (fixed, uncommitted).**
> - Real cause: the YouTube token is dead (`/api/youtube/status` → `token_dead`).
>   - POST `/api/jobs/{id}/youtube` answered 409 in 2.5s and created no task.
>   - The popup's 2s status poll got `idle` back and wiped the error note, so nothing was ever running.
> - Fix: `_refuse()` in `app/routes_youtube.py` stores every pre-start refusal (no tool, token dead, no source) in `_publish_tasks` as `status: error`, and prints `[YOUTUBE] từ chối đăng …`.
>   - New test `test_refused_publish_stays_visible_to_status_polls`. 37/37 YouTube tests pass.
> - Server :8899 restarted 10-16 ~12:10 (detached; logs `logs/server_run11*.log`). Verified live: POST 409, then GET returns the error.
> - Added a "🔑 Đăng nhập lại YouTube" button (popup + dashboard; ext v0.10.3) backed by `POST/GET /api/youtube/login`. Details are in CLAUDE.md "Publish to YouTube".
>   - Tests: 1181 py, 146 ext, 33 static JS pass. Server restarted (logs `server_run12*`). GET login → idle, refusal carries `reason: token_dead`, dashboard serves the button.
>   - NOT yet run end-to-end: the real browser login, which the owner must do.

> **2026-10-16 (later) — live sync on Coursera k6RMl: "no voice until the page is reloaded". Ext v0.10.2 (uncommitted).**
> - Server side was ruled out.
>   - Final `audio_*.mp3` had 27/27 cues and played at -16.9 dB mean.
>   - The main server and the sidecar served it byte-identical.
>   - A rerun of the same lecture captured every manifest/audio version, and no cue marked `in_audio` was silent in its file.
> - Root mechanism: the 10-12 sparse-save change (coalesced `_coalesced_start_save`, `export_audio=False`, up to 3s late) can publish `segments_ready == total` while the served file still holds only some cues.
>   - The rerun caught ready 27/27 with `audio_000002` holding 4 cues.
>   - Before 10-12, every manifest save that advanced `ready` also exported audio, so this state never existed.
> - The extension equated "ready >= total" with "audio complete" in `connect()` (so it never started the streaming poll) and in `isTimeReady()` (so it let playback run). The rest of the lecture stayed silent until a reload.
> - Fix: `isAudioComplete(manifest)` = `isFullyStreamed && !hasPendingAudioExport` in `content.js`, used by both places. The poll already had this check.
>   - Server sparse saving is deliberately kept: the user wants low CPU/RAM.
>   - Manifest bumped to 0.10.2. Version pins updated in `tests/extension/live_sync_content_static.test.js`, plus a new regression test.
>   - Verified: 144/144 extension JS tests. NOT verified in a real browser (Claude-in-Chrome was not connected).
> - Not fixed: the version counter restarts at `audio_000000` on a rerun of the same sync_id, so a filename can collide with one the extension still holds from a previous run (`hasUnloadedAudio` compares names only).

> **2026-10-16 — Coursera `/supplement/` probe. No code changed; the dirty tree is still from 10-12..10-14.**
> - The user asked for the audio of `.../fundamentals-of-ai-agents-using-rag-and-langchain/supplement/e134Q/specialization-overview`.
> - That item is `typeName: supplement` (asset `cml`).
>   - Its text comes from `onDemandSupplements.v1/<courseId>~<itemId>?includes=asset`.
>   - The text holds only heading/text/list/a tags. There is NO video/audio asset, so there is nothing to download.
>   - `parse_coursera_lecture` only matches `/lecture/`, which is correct here.
> - Instead, the next lecture `k6RMl` "Course Introduction" (3:04) was resolved with `resolve_lecture_sync` and downloaded anonymously.
>   - Files saved to the session scratchpad: audio + `en` VTT (35 cues).
>   - Coursera's `sources.audio` for it is actually **AAC in an MP4 container** (named as audio/"mp3"). Treat it as `.m4a`.
>   - The lecture also ships an official `vi` VTT (26 languages).
> - Waiting on the user's choice: they send VI subs for that lecture, or pick another of the module's 4 lectures.
> - **Then built "Coursera reading → VI narration mp3"** (user chose mp3 output; see the CLAUDE.md section).
>   - New: `app/coursera_reading.py`, `app/reading_dub.py`, `app/routes_reading.py`, `app/static/reading-dub.js`, `#readingPanel` in index.html, `tests/test_coursera_reading.py` (25), `tests/static_js/reading_dub.test.js` (5).
>   - Also: `parse_coursera_supplement` in sources.py, and a `create_job` guard.
>   - Full suite: 1175 passed; JS 33 passed. A real fetch plus a real VieNeu render worked outside the server (`scratch/e2e_reading.py`).
>   - **Server :8899 NOT restarted.** 6 translate-list batches were dubbing, so the panel and routes are not live yet and the UI is unverified in a browser.
>   - **13:02: the server is DOWN.** Nothing listens on :8899.
>     - `logs/server_run12.*` began about 12:29 (not started by this agent) and its last line came at 12:51, with no exit trace. Before that came an event-loop lag warning.
>     - Cause unknown: possibly killed or reaped.
>     - Not restarted, per the "don't restart unasked after a reap" rule. The 6 batches are stopped.

> **2026-10-14 — playback stutter + speed work (uncommitted):**
> - **Extension v0.10.1**, fix for "stutters while watching, the mp3 alone does not" (`sync-controller.js`):
>   - drift of 0.3–1.0s is corrected with a ±4% playbackRate nudge instead of a seek;
>   - a hard seek happens only above 1.0s (`hardSeekThreshold`);
>   - `handlePlay` reseeks only when the audio has actually drifted;
>   - `content.js` debugLog DOM writes are throttled to 1/s.
>   - Verified only by 162 JS tests, NOT on a real video. The user must reload the extension.
>   - Open alternative hypothesis: the ducking volume steps 0.15↔0.45 at every cue boundary (not touched). Asked the user for a 30s A/B with fixed or muted original audio.
> - **Server speed changes** (2026-10-12):
>   - virtual TTS workers are no longer demoted by RAM headroom unless < 1GB (measured: 2→10 workers adds only ~0.5GB);
>   - `config/tts_settings.json` workers=6;
>   - live-sync manifest saves and progressive mp3 exports run in the background (coalesced, adaptive interval, urgent re-export for prioritized cues), no longer awaited inside TTS workers.
>   - Perf panel data is now served via the delivery sidecar `GET /api/perf/{job_id}`, from snapshots the sampler thread writes every 2s to `output/perf/`, because the main port lags 4–10s during TTS.
>   - The server the user restarted at 10:47 on 10-14 runs this code. Full suite: 1137 passed.
> - Measured hardware limit: the i5-1235U drops to ~70% of nominal clock under multi-core load, so throughput is ~1.5–1.9× realtime. The user was asked to set Power mode = Best performance (not yet confirmed).

> **2026-10-12 evening — dubbing-speed work (uncommitted, server NOT restarted yet):**
> - Goal (user): double the speed of "translation available → TTS done".
> - Measured baseline:
>   - 10/09 single batch: wall ≈ 1.09× video length.
>   - 10/10 (6 concurrent batches + YouTube publish): 0.93×, ~5.8 s/cue.
>   - Benchmark 07/05, TTS only, 6 workers × 2 ONNX threads: ~1.1 s/cue.
>   - Live test job 7f4d02c4 (Coursera JPGKf, 35 min, 337 cues, 4 workers): 4.4–6.0 s/cue, ≈1.0× realtime.
> - Added `[TIMING-LS]` markers in `run_live_sync_job` (`app/main.py`): pool_ready, tts_done, io export/start-save totals, final_saved.
> - New 📊 performance panel: `app/perf_monitor.py` (sampler thread, tracker via the CURRENT_JOB ContextVar, ETA, warnings).
>   - Hooks are in `dubbing.synthesize_tts_parallel`.
>   - Routes: `GET /api/jobs/{id}/perf` and `/api/system/perf`.
>   - `Job._live_eta_seconds` replaces the %-based ETA while TTS runs.
>   - UI: `app/static/perf-monitor.js` (UMD) plus the markup and CSS in the processing card.
> - **Key finding, 18:08:** during live TTS the server used only 0.5–1.9 of 12 cores (whole machine 8–30% CPU), and other apps used ~0%.
>   - So the bottleneck is INTERNAL, not CPU contention.
>   - Hypothesis under test: `sys.setswitchinterval(0.001)` at startup (`LIVE_SYNC_GIL_SWITCH`) causes GIL thrash in the autoregressive ONNX loop.
>   - Per-clone engine locks were checked; they do NOT serialize.
>   - Bench script: `scratch/bench_tts_cpu.py --manifest <JPGKf manifest> --switch 0.001|default`.
>   - Speed within job 7f4d02c4 varied 6.0 → 4.4 → 3.1 s/cue.
> - User request pending: an "⚡ x2" button that diagnoses, then offers fixes. Design decision: diagnosis first, act only on confirm, re-measure afterwards.
>   - Offered fixes: lower the priority of competing apps (non-destructive) or close them, pause in-app jobs, and tune worker config. Never kill system processes.
> - Tests run: `tests/test_perf_monitor.py` (22) and `tests/static_js/perf_monitor.test.js` (8) pass. The full suite has NOT been run yet (it was deferred so it would not disturb the measured job).

> **2026-10-11 snapshot:** the AI-in-Healthcare dub run is in progress. It runs on the detached
> server: translate (done) → dub (about 173/293) → private YouTube (99) → per-video cleanup.
> New subsystems this run, all uncommitted:
> - batch YouTube publish (`app/batch_youtube.py`);
> - highlight video (`app/highlight_video.py`, ext v0.10.0);
> - ChatGPT DOM fix (`chatgpt-dom.js`).
>
> Tests: 1107 Python, 159 JS green. Open items are at the top of NEXT.md.

> Reconstructed 2026-09-17 from `CLAUDE.md`, live code, and this session's
> work (Coursera source + frontend platform-detection fix + extension
> support). `CLAUDE.md` remains the authoritative, more detailed reference —
> this file is the fast-routing summary for a fresh agent.

## 2026-10-16 — Text web pages join the reading→mp3 flow
- `app/web_article.py` turns a generic http(s) link into ReadingLines. `/api/reading/export` accepts it. The panel is titled "📄 Trang web chữ" (`reading-dub.js` `readingKind`).
- Verified:
  - Pytest: 1205 passed. Static JS: 35 passed.
  - Real Anthropic article: 133 lines.
  - UI checked headless: the panel shows, export fills 133 lines, and a YouTube link hides the panel.
  - A 3-line dub gave a 13.6s mp3, and Whisper detected `vi`.
  - Internal IPs are refused.

## 2026-10-12 — Coursera subtitle fetch: retry on transient failures (uncommitted)
- Symptom: a live-sync job for `internet-history/lecture/Qj1T3` (which has 20 official VTT tracks, en included) paused at `awaiting_subtitle_choice` 10s after starting, at 16:16. The same URL fetched its subs normally at 16:25 and 16:28. The cause of the one-off failure is unknown, because `CourseraError` was swallowed without a log.
- Fixes:
  - `app/coursera.py::_get_bytes` retries connection errors, timeouts, 429 and 5xx (`_MAX_ATTEMPTS=3`, backoff 1.5s then 4s). It also wraps raw `OSError`.
  - `app/downloader.py` prints `[COURSERA] <reason>` whenever the Coursera subtitle branch returns None.
  - `CLAUDE.md` Coursera section has a new bullet.
- Verified: 7 new tests went RED then GREEN. 72 related tests pass (coursera, downloader_*, translate_list_batch). A live fetch returns `.en.vtt` with 260 cues. Full suite NOT run, because the user's dub job (c7644584) was TTS-ing.
- NOT live: the server on :8899 (started 15:18) still runs the old code. It was not restarted, to avoid killing the user's running dub.

## 2026-10-11 — First "Claude deck" highlight video (verified)
- The brief `output/highlights/cs_internet-history_BMfdW_2b90ff806920a3ce/b25e654734/` was handled with the project skill `highlight-presentation-video`: a 25-slide deck, 91 timeline entries, 6 diagrams, 3 compare slides, 3 stat slides.
- Output: `output/highlight_cs_internet-history_BMfdW_2b90ff806920a3ce_b25e654734.mp4`.
  - Duration 710.76s vs brief 710.736s.
  - Served with HTTP 206 on :8899.
- The render of 571 frames took 3–5.5 min.
- Trap: the session scratchpad is blocked by the `guard_project_root.py` hook. Keep working files in the brief dir (the skill allows only that anyway).
- Trap: with 4 bullet cards that each have a `<small>` line, the template's `.pageno` touches the last card. A deck-local rule fixes it: `.items{gap:13px} .item{padding:15px 24px}`.
- No repo code changed.

## 2026-10-10 — Highlight presentation video (ext v0.10.0, uncommitted)
- ⭐ marks and a 🎬 dialog on finished dubs. Chosen sections become one video with the exact dub voice (slides auto, or a Claude Code deck).
- Server-side verified with a real lecture. The browser UI is not yet verified (it needs an extension reload).

## 2026-10-10 — ChatGPT bridge + sketchnote lecture video (uncommitted, ext v0.9.0)

Everything below is uncommitted on `main` and is waiting for the user's go-ahead.

**What exists, all in the batch card on the dashboard:**
- **"🤖 Dịch bằng ChatGPT"**
  - The extension drives chatgpt.com in chunks and runs the normal import.
  - Code: `app/chatgpt_bridge.py`, `chatgpt-bridge*.js`.
- **Step 3 "Sketchnote & video bài giảng"**
  - Gets one sketchnote per video from ChatGPT (`chatgpt-sketchnote.js`), or the user uploads it manually.
  - "🎬" writes `brief.json` and gives a prompt for Claude Code.
  - Claude follows `.claude/skills/sketchnote-lecture-video`, using `python -m app.sketchnote_video` and the pure camera math in `app/sketchnote_plan.py`.
  - Output: one MP4 per lecture that uses the exact dubbed mp3.
- All ChatGPT DOM selectors are in `extension/udemy-live-sync/chatgpt-dom.js`.

**Verified:**
- Python 1080 green, JS 150 green.
- Real render of Module 2 lecture 1: 4-min voice, 1080p, about 2 min to render, video length = voice length.
- Code review findings fixed.
- Demo video published as a private artifact: https://claude.ai/artifact/1aA5hped9PM7nX8sqw5NLb. Its sketch image is a placeholder.

**Batch bridge, real chatgpt.com (2026-10-10, ChatGPT Plus via Claude-in-Chrome):**
- **Verified:**
  - composer fill and send;
  - reply detection after the DOM fix: batch 1 chunks 1–10 each received 36–43 of 36–43 lines, about 34s per chunk;
  - JS extension tests: 130 green.
- **Not verified yet:**
  - the final import POST and the dubbing that follows;
  - the `in_progress` grace patch, which is on disk but not loaded in Chrome;
  - the sketchnote flow on the real UI.
- **Run state, 07:12:**
  - Batch 1 has been imported. Its dubbing started and lecture 1 was progressing (20 of 46 cues).
  - Then Claude Code reaped the agent's uvicorn because RAM was low. The server is DOWN until the user runs `start.bat` or allows a restart.
  - Batch 2 is still translating in ChatGPT, at chunk 3 of 14.
  - See NEXT.md for the resume steps.
- **07:17:** server restarted detached (pid 2584, `logs/server_run2.log`). Batch 1 was resumed.
- **Latest snapshot (2026-10-10 afternoon):** 173 of 293 dubbed, 6 running, 114 pending. 99 uploaded; YouTube 429 daily limit, hourly retry. Temp cleanup freed 0.95 GB. C: has 16 GB free; the project uses about 3.6 GB. Docker cleanup is deferred until dubbing ends. Nothing is committed.
- YouTube HTTP 429 daily limit hit at 99 uploads; quota-wait patch active (hourly retry).
- **12:10:** 99 uploads. All 6 batches imported. Server restarted with persisted publish requests; startup auto-resume verified live.
- **Batch YouTube publish + cleanup:**
  - New: `app/batch_youtube.py` and `app/routes_batch_youtube.py`. 10 unit tests green.
  - Not yet run live; it needs a server restart to load the router.
  - Garbage sweep freed 6.38 GB (TTS cache).
  - Live since about 07:45 on server pid 23860. By about 08:05, 4 private uploads had gone through, each followed by a 42–84 MB cleanup.
  - 7 uploads by about 08:25, more than the guessed ~6/day quota. Batches 1, 2, 3 and 5 have been imported; batch 6 was imported at about 08:11; batch 4 (ML, 56 chunks) has been translating since about 08:40 with the reloaded extension, so the grace patch is live.
  - The memory-flow stop hook keeps firing because the running server rewrites files under `output/` and `downloads/`; that is runtime data, not code changes.

**Data on disk:**
- Coursera intro-to-healthcare: Module 2 Physician Payment (5/5) and Module 3 (13/13) are dubbed. Module 2 "Lessons for AI and Data" and "Wrap Up" (`list-7b93432fada1`) are not dubbed yet.
- LinkedIn AI courses: see NEXT.md.

**Server:** the agent started one on 8899. It dies with the session; the user restarts it with `start.bat`.

## 2026-10-09 — Batch translate by URL list / Coursera module (uncommitted)

Dashboard "Khóa học" tab has a "Dịch theo danh sách video / module" card:
many links (≤60, any web source) or lectures picked from a Coursera outline →
one combined `[n]` export file → one imported translation → sequential
unattended live-sync dubbing. Implemented by generalizing the LinkedIn
whole-course translate batch (per-lecture `source`), not a new pipeline.
Routes: `app/routes_translate_list.py`; UI: `app/static/translate-list.js`.
Verified: 12 new py tests + 4 js tests, full py suite 1055 passed; real UI
run (headless Playwright) exported Module 2 "Physician Payment" (5 videos,
105 lines) and imported a Claude translation; batch `list-420b8a435cfd`
running on the local server (started by the agent — dies with the session;
user restarts with start.bat). The `_done_urls` batch-awareness fix is on
disk but needs a server restart to take effect. Details: CLAUDE.md
"Translate by URL list / Coursera module"; next steps: NEXT.md top entry.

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

- **2026-09-28 (ext v0.7.1, stutter-before-100% fix, UNCOMMITTED on top of
  41777a0):** node suites (incl. new `tests/extension/audio_swap.test.js`) →
  **128 passed**; `pytest tests -q` → **1016 passed**. Root cause (from code,
  not yet reproduced in a browser): the streaming poll re-downloaded and
  reloaded the unchanged audio on every `segments_ready` growth (~every 5s)
  and restored a pre-download `currentTime` (cut + rewind). New invariants:
  reload only when `audio_filename` changes; swap via `shouldSwapAudioNow`
  at a silent moment, positioned from the video clock, play/pause still
  owned by the controller (`correctDrift()` after swap); readiness gate uses
  the LOADED file's cues (`state.loadedAudio`). NOT verified: real-Chrome
  listening test while a dub is rendering.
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

- 2026-10-15: YouTube qy8Gr27yLMk live sync "done but silent". Server artifacts verified fine (311 cues, voiced audio at 21:54). Found `/api/live-sync/resolve` took ~5s (full JSON parse of all 531 manifests per call) > extension's 3s sidecar timeout → every resolve aborted on sidecar and retried on main (12s cap, at risk when TTS lags the event loop). Fix: `live_sync._url_summary` caches source_url/lecture_id per dir by manifest (mtime_ns,size); only matching manifests are fully loaded. Resolve 5s → 0.2s over HTTP. Tests: `tests/test_live_sync.py -k rescan`. Browser side NOT yet re-verified (Claude-in-Chrome was disconnected).
