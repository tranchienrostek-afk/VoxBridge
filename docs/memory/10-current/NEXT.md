# Next Actions

- **2026-12-03 — Waiting for the owner: what failed on YouTube `ViFC4lhO55c`?** The server and the extension from disk both deliver the dub (see the STATE entry for this date).
  - Asked the owner two things. Does "đẩy" mean the in-page live-sync dub, or the "📺 Đăng YouTube" publish? Which message did they see, or the last lines of "Nhật ký kỹ thuật"?
  - Suggested to the owner: reload the extension in `chrome://extensions`, then F5.
  - Possible follow-up bug: when the site video errors (readyState 0, paused), the controller keeps the dub audio playing. Reproduce it with `.claude/tmp/yt_ext_probe.py` (YouTube blocks the headless browser after about 40 s).

- **2026-11-29 — UI redesign: needs the owner's eyes, and the extension in a real Chrome.** Details: `../20-knowledge/modules/dashboard-ui.md`.
  - Dashboard: passed `python -m validation.ui.smoke --live http://127.0.0.1:8899` (68 of 68, read-only). Not exercised on the live server: starting a real job, the hand-off panels, a YouTube upload (those were checked with fixtures only).
  - Owner: open `http://localhost:8899/`, and reload the extension (now v0.12.0) in `chrome://extensions`, then open a video page. Old dashboard: `/static/classic/index.html`.
  - If something is wrong: `python scratch/ui-redesign/cutover.py rollback` (both), or `rollback dashboard` / `rollback extension`.
  - After acceptance: delete `app/static/classic/` and `scratch/ui-redesign/`, then commit. Never commit `temp_runs/ui/fixtures/` (private job URLs).
  - Left as they were: the Coursera coach note, emoji marks in some dashboard status lines.

- **2026-11-21 — CURRENT FOCUS: extension always present + existing dub attached at once.** Roadmap and diagnosis: `../20-knowledge/roadmaps/extension-presence-instant-attach.md`. Owner approved the plan on 2026-11-21.
  - Stage 0 (measure): DONE. `validation/measure_time_to_dub.py` loads the extension in Playwright and reads `data-ls-timeline` on the panel; `--cookie-hold-ms` uses a local stub for the main port. Results in `temp_runs/time_to_dub/`. Baseline floor 855 ms p50; late video (1 s) 2715 ms p50.
  - Stage 1 (extension off the main server): PARTLY. Done in `content.js`: cookie sync no longer awaited in `connect()`, manifest from resolve reused (no second fetch). With cookie held 8 s: 1116 ms p50. NOT done: move cookie sync to `background.js` (+ delete `get_cookies` handler), epoch counter against stale connect, single retry scheduler, retry-now on visibility/play, popup status timeout, video MutationObserver, drop `/healthz` probe. Open: why resolve via the extension takes ~0.4 s vs 0.1-0.3 s direct.
  - Stage 2 (unfreeze main; dashboard polls): CODE DONE, NOT LIVE. Cache in `routes_live_sync_artifacts.py`, `app/static/poll-visible.js`, polls visible-only, broken list 60 s on History tab. 147 pytest + 48 JS pass. Needs a :8899 restart (only when `/api/jobs/active` idle) to take effect; the live route was never exercised.
  - Stage 3 (presence): DONE in code, not tried in the owner's browser. `content.js` takes over from an orphaned script (generation marker), × only collapses, panel re-attaches, ping reports panel state; `background.js` re-injects open tabs on install/startup. 209 JS tests pass. Not yet written: `validation/presence_check.py`.
  - Stage 4 (URL variants, "preparing" answer): not started.
  - Stage 5 (generic sites): waits for the owner to choose all-URLs script vs per-origin permission.
  - Restart :8899 only when `GET /api/jobs/active` is idle. At 15:36 a job (`3170851d`) was `awaiting_translation`.
  - Until Stage 2 ships: closing the dashboard tab should stop the main-server stalls (inferred from the py-spy samples, not tried).

- **2026-11-17:** No project work pending from this session (installed user-level plugin pstack only). If pstack's routing hook conflicts with this repo's memory-flow workflow, turn it off via the `setup-pstack` skill (`session hook: off`) or `claude plugin uninstall pstack@pstack-claude`. The 2026-11-13 item below stays the top project action.

- **2026-11-13 — YouTube playback restored; finalization/tracing deployed at 17:45.** Owner: F5 `https://www.youtube.com/watch?v=3TwbE7gv6qo` to load recovered 474/474-cue audio. BOTH main and sidecar were restarted after confirming idle. Finalization verifies cue coverage and encoded duration before publishing the single total audio; failures retain WAVs and trace to `export_events.jsonl` beside audio. 128 Python + 95 JS tests pass; actual 474-cue final re-export passes and is byte-identical to the recovered audio; post-restart Chromium seek checks pass. Original final-export exception remains unknown (old perf shows RAM peak 98%, not proof). Remaining CCG external analysis/review was denied by automatic approval review for possible source export; do not retry externally without authorization accepted by that review.

- **2026-11-06:** The mp4 for FB reel `fb_1108772172052484_91570c49d39be280` is rendered at `output/livesync_..._youtube.mp4`. The VI subtitle overlaps the reel's burned-in English captions. If the owner wants it, add a subtitle position option (top/raised) to `build_small_subtitle_ass`. Not uploaded to YouTube.
- **2026-11-06 ElevenLabs re-dub: DONE through the web UI, with no API key.**
  - **Output:** `output/livesync_fb_1108772172052484_91570c49d39be280_elevenlabs.mp4` (4:59.8, 137 MB). Uses the voice "Cuong Nguyen - Calm Narrator", model Eleven v4. The VI subtitle sits at 20% of frame height, above the reel's English captions.
  - **How it was made.** The owner's logged-in ElevenLabs tab in Chrome was driven by page JS:
    - tiptap leaf + `execCommand insertText` → click "Generate/Regenerate speech" → capture the audio;
    - two capture paths: a `data:audio` src downloads directly; a MediaSource `blob:` src cannot be fetched or downloaded, so the audio comes from a patched `SourceBuffer.appendBuffer` + `endOfStream` hook;
    - the first naive anchor download of `blob:` srcs silently dropped about 25% of files;
    - downloads `el_NNN.mp3` are copied to `output/elevenlabs_web/`;
    - `validation/redub_elevenlabs.py full --mp3-dir output/elevenlabs_web --voice-id x` assembles.
  - **Fit:** each cue may use the silence up to the next cue (−150ms). Tempo went from avg ~1.27 (many at the 1.5 cap) to avg 1.13, max 1.39.
  - **Credits:** about 5.2k of the free plan's 10k were used (some cues were regenerated).
  - **Verified:** Whisper `vi` matches the text at 1:40–2:00, and a frame confirms subtitle placement.
  - **Not uploaded.**
  - **[Unverified]** The free ElevenLabs plan may restrict commercial use / require attribution. Check before publishing.

## 2026-11-04 (later) — TTS cache GC + C: audit
- **Restart :8899 when idle.** This makes `_tts_cache_gc_loop` live. About 10 min after the restart, check the server log for `[CACHE]`; if nothing was evicted, it prints nothing.
- **C: audit.**
  - Finish the breakdown and give the owner one table.
  - Ask per item before deleting anything outside the project.
  - Candidates:
    - Docker prune + vhdx compact (53 GB);
    - `powercfg /h off` (6.3 GB hiberfil, needs admin);
    - pagefile size (10.8 GB, system setting);
    - Claude Desktop VM bundle (7.5 GB, the owner decides).

## 2026-11-04 — Batch processing panel + disk
- **Restart :8899 (only when idle).**
  - This makes per-video `current_progress` live. Check `/api/jobs/active` first.
  - Also decide whether the 6 `list-*` batches that say "running" are real or stale. Stale ones show "đang chạy" forever, both in the new panel and in the old card.
  - After the restart, resume each real batch with `POST /api/translate-batch/<id>/resume`.
- **Check in a real browser.** The owner should click "📥 Nhập & bắt đầu lồng tiếng cả lô". The panel must appear in place, update every 2.5s, and never open the shared detail panel at the bottom.
- **Disk.** C: is at 94%.
  - Proposed, NOT approved yet: Docker Desktop prune (no volumes) plus a vhdx compaction, which needs admin.
  - Proposed: give `downloads/_cache/tts` its own eviction, e.g. drop a video's cues 3 days after it is done. It has no eviction and regrew 6.6 → 9.5 GB in about a month.

## 2026-10-24 (later) — Coach translation: needs restart + real-browser check
- Restart :8899 ONLY when `GET /api/jobs/active` is `idle:true`, then reload the extension in chrome://extensions and F5 the Coach page.
- Verify in the real page: each Coach paragraph gets a green-bar Vietnamese line under it within ~1-2s of it stopping; user's own messages untouched; text survives Coursera re-render (re-drawn from cache).
- Open: Coach streaming granularity unobserved; `.coach-response`/`[role=log]` selectors come from one inspection and may change.

## 2026-10-24 — (superseded by the entry above) Coursera Coach page translation: AWAITING owner choice
- Ask outcome: owner wants A (on-screen translated text) or B (Vietnamese voice). Then, with the owner's go-ahead, open the link in their logged-in Chrome and inspect how the conversation renders (fixed content vs per-user chat) before designing anything.
- Nothing was implemented. Do not assume Coach content is reachable anonymously; unverified.

## 2026-10-22 ~17:35 — Storyline export is live (supersedes "AWAITING owner choice" below)
- The owner tries it: paste the IBM lab link → "📥 Lấy chữ tiếng Anh" (about 20s) → "💾 Tải file .txt" / "💾 Tải bản theo slide (.md)". The agent has NOT clicked this in a real browser; only the API + served HTML/JS were verified.
- Not done: diagram images/screenshots, and in-player translation (option B).

## 2026-10-22 — Storyline (IBM Skills Network lab) → Vietnamese: AWAITING owner choice
- Proposed option A: add a Storyline extractor to the "Trang web chữ" reading flow. Detect `<!-- Created using Storyline` / `html5/data/js/data.js`, then read scenes → slides → `<id>.js` and drop shape names like "Straight Arrow Connector N", "Oval 1", "*.svg", "Untitled Slide" and duplicate accessibility text. Output `[n]` lines → existing translate + mp3. Fetch must keep the SSRF guard.
- Option B: in-page translation inside the Storyline player. Harder, and whether it can work is unverified (text may render as SVG).
- Nothing was implemented. Wait for the owner's answer.

## 2026-10-19 ~14:50 — Learning quiz now opt-in (extension, uncommitted)
- Owner: reload the extension in chrome://extensions, then F5 the YouTube tab. The dub for rmvDxxNubIg should then play with no quiz.
- Not verified in a real browser: that an OLD per-lecture save (`learning.enabled:true` without `optIn`) stays off. This is covered only by the static test.
- Open, not done: when the quiz is enabled, it still asks about parts the viewer seeked past and has no "Bỏ qua" button. The owner chose "default off" instead of fixing that for now.
- Ops: start :8899 detached, with no console window. Closing the console kills both server and sidecar (`window-CLOSE`).

## 2026-10-19 ~11:20 — DLAI course outline in the batch card
- The owner should try it on the dashboard: Khóa học → "📑 Lấy mục lục" with a DLAI link → tick → Thêm → Xuất. Not clicked through in a real browser by the agent (API + served JS/HTML verified only).
- Locked DLAI lessons are skipped (anonymous access only). Paid courses with a login are not wired.
- Server restarted at 11:16 (server_10191116.log). No translate batch was running, so nothing to resume.

## 2026-10-17 ~01:10 — session distillation WRITTEN (approved by owner)
- CLAUDE.md: Đọc ngay measurements, DLAI anonymous-view note, the new section "Delivery sidecar + safe restarts", and a re-entry line.
- Memory: new feedback_stream_long_outputs and project_web_reading_and_dlai (with a còn-mở list); merged into tooling quirks, autonomous_finish and test env.

## 2026-10-17 ~00:55 — agent restart killed the owner's job (gz8ys)
- Job (DeepLearning.AI gz8ys, live sync, manual translation) was at awaiting_translation on server_run15. The agent's restart about 00:47 lost it, and the dashboard showed "Job not found". The owner must press Bắt đầu again.
- New endpoint GET /api/jobs/active (app/main.py, tests/test_active_jobs.py) is NOT live until the next restart. Restart only when the owner says the server is free.
- gz8ys itself is fine: resolve 0.66s, 148 official cues.

## 2026-10-17 ~00:50 — owner retries the DeepLearning.AI lesson
- The owner reloads the tab with F5 and checks that the panel plays the VI voice. If it fails, read the panel debug log for `sidecar:probe` and `resolver:*`.
- If the sidecar dies again, read `logs/delivery_sidecar.log` for the real cause.

## 2026-10-17 ~00:30 — owner checks
- The owner reloads extension v0.11.0, opens the DeepLearning.AI lesson while logged in, and presses "Lồng tiếng". Confirm the panel finds the `<video>` (unverified).
- Missing: a stop/cancel button for Đọc ngay. The agent had to restart the server to end a test run.
- Optional: a faster-than-realtime option for long readings (edge_tts voice), since VieNeu runs at about 0.85x.

## 2026-10-17 ~00:30 — DeepLearning.AI source + Đọc ngay: restart :8899, then run both for real
- Wait until `GET /api/reading/rd-f33f780f5029` on :8899 is no longer `dubbing`. This is the owner's full-article dub, at 262/270.
- Then restart :8899 with the detached recipe. RAM is tight, so no second VieNeu server.
- Real checks, which are still owed to the owner:
  1. `POST /api/quick-dub {url: https://learn.deeplearning.ai/courses/evaluating-ai-agents/lesson/sqkza/introduction}`. The live-sync job should take official VTT and skip Whisper. Measure the time to first audio.
  2. `POST /api/reading/rd-f33f780f5029/live {}`. Measure `live.first_audio_s`.
- The owner must reload the extension, which is now v0.11.0 with the `deeplearning.ai` host and the `deeplearning_ai` profile.

## 2026-10-16 ~23:50 — "⚡ Đọc ngay" streaming reading (uncommitted; real run PENDING)
- The owner is running a full (old-flow) dub of reading `rd-f33f780f5029`, the Anthropic article, on :8899. It was at about 130/270 cues, roughly 4–5 cues/min.
  - Do NOT restart the server until `GET /api/reading/rd-f33f780f5029` shows `status != dubbing`.
  - A background waiter was polling for this.
- Then restart :8899 with the detached recipe (see reference_agent_tooling_quirks_windows), so it loads `app/reading_live.py`.
  - RAM is tight: about 1 GB free while :8899 holds about 5 GB with 6 VieNeu workers. Do not start a second VieNeu server.
- After the restart, run the real test: `POST /api/reading/rd-f33f780f5029/live {"voice":""}`.
  - Measure `live.first_audio_s` and the cue rate.
  - Play it in the dashboard (headless check: `scratch/check_reading_live_player.py` uses mocks).
  - Then report to the owner. The report is still owed.

## 2026-10-16 — Text web page → English [n] → VI mp3 (uncommitted, verified on a temp server :8901)
- Restart the main server (:8899) when it is idle, so it loads `app/web_article.py`. Until then the dashboard still runs the old code.
- Optional: an end-to-end run of the full 133-line Anthropic article (translate → dub). Only 3 lines were dubbed in the test.
- Possible next steps: a Playwright fallback for JS-only pages; a pointer from `POST /api/jobs` (generic URL, no video) to the reading panel.

## 2026-10-16 — YouTube publish: RESOLVED (VucWw3ahnu8 uploaded via the 🔑 button)
- If the token dies again within ~7 days, tell the owner to set the Google OAuth consent screen to "In production".
- Otherwise, nothing is pending. The items below are kept for history.

## 2026-10-16 — YouTube publish blocked by dead token
- The owner reloads the extension (0.10.3), clicks "📺 Đăng lên YouTube", then "🔑 Đăng nhập lại YouTube", and picks the right channel's Gmail.
  - Fallback command: `! cd D:\desktop_folder\_math; .\.venv\Scripts\python.exe -c "from pipeline.youtube import get_service; get_service()"`.
- If the status says "Đăng nhập chưa thành công" without a browser opening, the token is revoked but unexpired. Then delete `D:\desktop_folder\_math\secrets\youtube_token_forcessl.json`, with the owner's OK, and retry.
- Then check `GET /api/youtube/status?refresh=true` → `connected: true`, and retry the button.
- Watch progress via `GET /api/jobs/<id>/youtube` (stage queued → rendering 35% → uploading 60–99% → done) or `logs/server_run11.out.log`.

## 2026-10-16 — ext v0.10.2 silent-after-connect fix (see STATE)
- The user reloads the extension (`chrome://extensions` must show 0.10.2) and reopens the k6RMl lecture.
- If it is still silent, read the panel debug log for `connect:*`, `audio:prefetch` and `audio:swapped`.
- Optional hardening: make `hasUnloadedAudio` robust to version-counter restarts on rerun (compare a per-run token or mtime, not just the filename).
- Diagnostic scripts are in `temp_runs/_diag_k6RMl/` (`watch_ls.py` snapshots every version, `check_snap.py` verifies that `in_audio` cues are voiced). Reuse them for similar reports.

## 2026-10-16 — Coursera audio + user-supplied VI subs
- The user's supplement link has no media (see STATE). Audio + EN VTT of the adjacent lecture `k6RMl` "Course Introduction" were downloaded.
- Next, when the user replies:
  - If they send VI subs: align them to the EN VTT timing and dub.
  - If they pick another lecture: resolve it the same way.
- The module's other lectures are `eilta`, `Z08Gl` and `8aHf2`.
- The server was found down at 13:02 (see STATE). With the user's OK:
  - restart with the detached recipe;
  - `POST /api/translate-batch/<id>/resume` for the 6 `list-*` batches that were running (027ac1b14119, 1071ce71e993, 1ac189627b00, 65654d0ebebd, aac1b560114a, d34764263495);
  - then verify the reading panel.
- Reading→mp3 feature: when the 6 running batches finish, do these in order:
  1. Restart :8899 with the detached recipe.
  2. `POST .../resume` each batch.
  3. Verify `#readingPanel` in a real browser with the e134Q link: export, then paste a translation, then play the mp3.
- Open questions:
  - English terms in the VI text (e.g. "Python") may be misread by VieNeu.
  - Cookies are not wired for paid-course readings.

## 2026-10-14 — extension stutter
- Await the user's A/B with ext v0.10.1, original audio fixed or muted.
  - Stutter gone: ramp the ducking volume (write `video.volume` only when the speaking state flips, then fade).
  - Still there: read the panel debug log and count seeks per minute.
- Next speed items: the ⚡ x2 button (RAM/power-oriented diagnosis; act only on user confirm) and the `output/live_sync/index.json` truncation check (416 bytes vs 476 dirs; `save_index` is non-atomic).

## 2026-10-12 — Dubbing speed ×2 + 📊 performance panel
1. When job 7f4d02c4 is done:
   - read its `[TIMING-LS] 7f4d02c4` lines in `logs/server_run6.out.log` (TTS time vs export/manifest IO);
   - run the full suite: `py -3.11 -m pytest tests -q`, plus `node --test tests/static_js/perf_monitor.test.js`.
2. Restart :8899 with the detached recipe, then verify the panel in a real browser during a running job (screenshot).
3. FIRST run `scratch/bench_tts_cpu.py` with `--switch 0.001` and with `--switch default`, while the server is idle.
   - If default is much faster with higher CPU, gate the GIL switch interval so it does not apply during TTS.
   - Then build the ⚡ x2 button (see STATE).
4. Speed levers, in order — measure each one; do not guess:
   - 6×2 workers (RAM headroom: free < 3 GB demotes the worker count);
   - keep YouTube render/publish from overlapping with TTS;
   - the per-cue `on_segment_start` manifest save and the progressive exports inside the TTS worker loop;
   - overlap the next batch video's prep with the current one's TTS.

## 2026-10-12 — Coursera subtitle retry fix: pending activation
- Restart the :8899 server once job c7644584 (Bob Metcalfe live sync) is done, so the `_get_bytes` retry fix goes live. Use the detached Start-Process recipe in memory `reference_agent_tooling_quirks_windows`.
- Run the full suite when the machine is idle: `py -3.11 -m pytest tests -q`.
- If a Coursera job still hits "Không tải được phụ đề tự động", read the `[COURSERA]` line in the server log before changing anything.

## OPEN ITEMS (session distilled 2026-10-11) — do these first
1. **Dub run:** about 120 of 293 AI-in-Healthcare videos are still to dub, and uploads are paused by the YouTube daily limit (99 on day 1).
   - After any server restart, `POST /api/translate-batch/<id>/resume` for the 6 batches listed below. Publish resumes by itself.
   - Gap worth fixing: make dubbing auto-resume at startup the same way publishing does.
2. **Docker prune:** user-approved but deferred, because starting the WSL VM risks OOM. When dubbing ends: start Docker Desktop, run `docker system prune -a` (no `--volumes`), then compact the vhdx.
3. **Highlight ⭐/🎬 UI:** not verified in a browser. The user must reload the extension to v0.10.0 first.
   - The "Claude deck" path itself is verified end-to-end as of 2026-10-11 (internet-history brief → 25-slide video, see STATE).
   - Optional improvement: have the skill note the `.items` spacing fix for 4-card slides, so later decks avoid the pageno overlap.
4. **Commit:** nothing is committed (very large dirty tree). Commit only when the user asks.
- Memory for this run: `project_ai_healthcare_dub_run`, `feedback_confirm_outward_destination`, `feedback_cleanup_scope`, plus the corrected `reference_agent_tooling_quirks_windows` (detached server launch).

## 2026-10-10 — Highlight presentation video (ext v0.10.0, uncommitted)
- The user asked for an extension button to build a presentation video for the parts THEY choose of a dubbed lecture.
- Decisions (AskUserQuestion): the style is chosen at creation (slides auto | Claude Code deck), selection is both (tick list + ⭐ while watching), output is one compact video.
- Done:
  - server `app/highlight_video.py` and `app/routes_highlight.py`;
  - extension `highlight-core.js`, `highlight-panel.js`, the bridge in `content.js`, and a popup button;
  - skill `.claude/skills/highlight-presentation-video`.
- Tests: 159 JS, 27 Python (highlight + batch_youtube).
- Real run on `cs_intro-to-healthcare_Cv5fe_781cf403d7f849d2` produced `output/highlight_..._31a2b8bb1d.mp4` (144.6s, slides OK).
- Code review: 0 critical/high; 4 medium + 4 low fixed.
- Server restarted (pid 6088, `logs/server_run5*.log`) with the routes live, and dubbing resumed.
- NOT verified: the in-browser UI. The user must reload the extension to v0.10.0, then open a dubbed lecture and check that ⭐/🎬 appear.

## 2026-10-10 — Standing task: translate (ChatGPT web) + dub the whole Coursera "AI in Healthcare" specialization
- **User instruction:** dub ALL courses of the Coursera specialization they enrolled in. Translation MUST go through ChatGPT on the web; the agent copies the answers back, then dubs.
- **Session:** `cookies/cookies_generic_shared.txt` (CAUTH, 2026-10-09). The user is enrolled in 15 courses plus specialization `ai-healthcare` (id 68fXxAJgEeqJHxKP6A-i8w, Stanford, 5 courses). Outlines are in `scratch/outline_*.json`.
- **Counts:**
  - 309 videos in total, 34 already dubbed (intro-to-healthcare Module 2 + Module 3).
  - The Capstone has 0 videos via the API.
  - Evaluations M6/M8 return 0 videos (possibly locked items).
- **6 batches exported (2026-10-10, no missing subtitles; ids also in `scratch/ai_healthcare_batches.json`):**

  | Batch | Content | Videos | Lines | ChatGPT chunks |
  |---|---|---|---|---|
  | `list-d34764263495` | intro-to-healthcare remainder | 36 | 737 | 19 |
  | `list-65654d0ebebd` | Clinical Data M1–M4 | 58 | 570 | 14 |
  | `list-1071ce71e993` | Clinical Data M5–M8 | 38 | 537 | 13 |
  | `list-aac1b560114a` | ML for Healthcare | 54 | 2092 | 56 |
  | `list-1ac189627b00` | Evaluations M1–M3 | 44 | 655 | 15 |
  | `list-027ac1b14119` | Evaluations M4–M8 | 45 | 756 | 16 |

  The older batch `list-7b93432fada1` overlaps the first one; ignore it.
- **RUNNING (2026-10-10 ~07:00):** the user connected Claude-in-Chrome and logged into ChatGPT Plus. The agent drives tab `chatgpt.com/#dub-batch=<id>` and clicks "▶ Bắt đầu".
  - Batch 1 (`list-d34764263495`) was at 10/19 chunks with full line counts at 07:05.
  - The next batches have not been started yet. Run them in table order, one batch per tab run.
  - The first real run found a DOM mismatch (no `data-message-author-role` in the 2026-10 UI). It was fixed in `chatgpt-dom.js`:
    - message-id based reply detection;
    - `data-talvt-turn-state` used as the "generating" signal.
  - The `in_progress` grace patch (no "không trả lời" error while a long reply streams) is on disk but NOT loaded yet. The user must reload the extension at `chrome://extensions`, because the agent cannot open chrome:// pages.
  - The ML batch has about 100-line chunks, so it needs that reload first.
  - **07:12 status:**
    - Batch 1 was imported at about 07:10, and its dubbing started: lecture 1 had 20 of 46 cues done.
    - Then Claude Code killed the agent's server, because system RAM was low (4.3 GB free of 15.7 GB).
    - Batch 2 (`list-65654d0ebebd`) was still translating in ChatGPT, at chunk 3 of 14.
    - Its final import will fail while the server is down. The answers are kept in `chrome.storage`; after a restart, click "Nhập ngay phần đã dịch" or Tiếp tục.
    - After a restart, `POST /api/translate-batch/list-d34764263495/resume`.
  - **07:17:**
    - With the user's permission, the server was restarted as a DETACHED process (`Start-Process`, pid 2584). It is not a Claude bg task, so it is not reaped and survives the session. Logs: `logs/server_run2.log`.
    - Batch 1 was resumed from cue 20 of 46.
    - Batch 2 was at chunk 9 of 14.
  - (Old note) The agent's bg-task server dies with the session.
- **12:10 status (2026-10-10):**
  - All 6 batches translated via ChatGPT and imported. 165 done, 6 running, 122 pending dubbing. 99 private uploads.
  - The user CONFIRMED the channel "GenZ Drama (UCMNrzm25YGz9Hc-jHIXIDIA)" via AskUserQuestion.
  - The server was restarted (pid 20656, `logs/server_run4*.log`) with the new code:
    - quota-wait;
    - channel pin (`youtube_publish.channel` in the batch state);
    - startup auto-resume of publish tasks. VERIFIED live: "chạy lại hàng đăng YouTube cho 6 lô".
  - Dubbing still needs a manual `POST /api/translate-batch/<id>/resume` after any restart; done for all 6.
  - Disk: C: has 19 GB free. The project is only 8.9 GB. The bulk is `C:/Users/Admin/AppData` (110 GB) plus `.cache` (16 GB), outside the project. Do NOT delete outside the project without asking the user. Scan output: `scratch/c_drive_scan.txt`, `scratch/appdata_scan.txt`.
- **Latest snapshot (2026-10-10 afternoon):** 173 of 293 dubbed, 6 running, 114 pending. 99 uploaded; YouTube 429 daily limit, hourly retry. Temp cleanup freed 0.95 GB. C: has 16 GB free; the project uses about 3.6 GB. Docker cleanup is deferred until dubbing ends. Nothing is committed.
- **Disk cleanup outside the project: the user APPROVED (AskUserQuestion, 2026-10-10) Docker prune, Temp, and old Playwright browsers.**
  - Playwright: NOT deleted. Every revision in `%LOCALAPPDATA%\ms-playwright` is referenced by an existing install (10 `.links`, C: and D: projects).
  - Temp: deleting files older than 7 days (about 0.97 GB, excluding `Temp\claude`).
  - Docker (`AppData\Local\Docker`, 49.4 GB): DEFERRED. Docker Desktop is not running and starting its WSL VM risks OOM while dubbing (about 1.8 GB RAM free).
    - When dubbing is finished: start Docker Desktop, then run `docker system prune -a` (NO `--volumes`) and compact the vhdx (Docker Desktop → Troubleshoot → Clean/Purge is NOT approved; use only prune plus `Optimize-VHD`/wsl compact).
- YouTube daily limit: HTTP 429 after 99 uploads on 2026-10-10. Publish tasks auto-wait and retry every hour.
- **2026-10-10 user request:** "Đẩy các video đó lên youtube ở chế độ private… đẩy xong nên làm sạch dữ liệu".
  - Built `app/batch_youtube.py` (pure helpers + cleanup) and `app/routes_batch_youtube.py`, registered in `main.py`.
    - Endpoint: `POST /api/translate-batch/{id}/youtube {"privacy":"private","follow":true}`, with `GET` on the same path.
    - The worker is sequential, one global lock, and waits for dubbing to finish when `follow` is set.
    - After each upload it writes `youtube_url` on the lecture and `output/youtube_published.json` (dedup across batches).
    - It then deletes the render, `downloads/youtube_<sync_id>`, the cached source video, and `downloads/_cache/tts/<video_id>`.
    - It stops on quota errors.
  - Tests: `tests/test_batch_youtube.py`, 10 green.
  - Upload channel = "GenZ Drama" (the only one the youtube-upload tool is logged into).
  - [Unverified] The YouTube API default quota is about 6 uploads per day.
  - **07:4x:** batch 2 imported. The server was restarted detached again (pid 23860, `logs/server_run3.log`), and batches 1+2 were resumed.
    - Publish for `list-420b8a435cfd` (Module 2, 5 videos, follow=false) is running. The first video reached `uploading`.
    - Full Python suite: 1090 green.
  - (Earlier) The router was not loaded until that restart.
  - **VERIFIED live:** the first upload is https://www.youtube.com/watch?v=nTpSpxCNzwk (private).
    - Registry entry written; the render and the cached source video were deleted (52 MB).
    - Publish tasks with follow=true are queued for ALL other batches: `e948c38a0fc0`, `d34764263495`, `65654d0ebebd`, `1071ce71e993`, `aac1b560114a`, `1ac189627b00`, `027ac1b14119`.
    - The tasks live in server memory; after a restart, POST them again (the registry prevents duplicates).
  - On disk but NOT loaded in the running server: on a quota error the publish task now waits 1h and retries, up to 2 weeks, instead of stopping (test green).
    - The running server still has the old behaviour (stop with status "quota").
    - At the next restart, re-POST every batch's `/youtube`.
  - Batch 3 (`list-1071ce71e993`) was translated and imported at about 07:55.
    - Batch 5 was imported at about 08:10. Batch 6 (`list-027ac1b14119`) ChatGPT run started at about 08:12.
    - 7 private uploads had gone through by about 08:25.
    - The "~6 uploads/day" quota guess was WRONG for this project (7 or more went through). The quota-wait code stays as a safety net.
    - Batch 6 was imported at about 08:11. The user reloaded the extension; the old tab then showed "Extension context invalidated", which is harmless (orphaned old script).
    - Batch 4 (`list-aac1b560114a`, 56 chunks) started at about 08:40 with the reloaded extension, so the grace patch is live.
    - (Earlier plan) Then come batch 6 (`list-027ac1b14119`) and batch 4 (ML), in that order. Batch 4 last, because its chunks are long; ask the user to reload the extension first.
  - (Earlier) Batch 3 ChatGPT translation was started at about 07:50. Batches 4–6 still need ChatGPT runs.
    - Then POST youtube for batches `list-420b8a435cfd`, `list-e948c38a0fc0` and `list-d34764263495` (follow), then the rest.
  - One-time sweep (`scratch/sweep.py --apply`): deleted 6.38 GB of TTS cue cache idle for more than 24h, keeping the caches of pending/running lectures. Disk C: is now 20 GB free. If the session ends, the user runs `start.bat`, then resume.
- After the imports: watch the batch progress (`GET /api/translate-batch/<id>`), resume after any server restart (`POST .../resume`), and report per-course completion.

## 2026-10-10 — Sketchnote + lecture video (uncommitted)
- **Built:**
  - dashboard Bước 3: `app/static/sketchnote-lecture.js`;
  - `app/sketchnote.py`, `app/routes_sketchnote.py`;
  - renderer: `app/sketchnote_video.py`, `app/sketchnote_plan.py`;
  - ext v0.9.0: `chatgpt-dom.js` (shared driver), `chatgpt-sketchnote.js`, plus a background image fetch;
  - project skill `.claude/skills/sketchnote-lecture-video`.
- **Verified:**
  - full py suite 1080 green; JS 150 green;
  - code-review fixes:
    - Pillow/numpy added to requirements;
    - image work moved off the event loop;
    - JSON-only upload (415);
    - no source titles in the Claude prompt;
    - decompression guard;
    - 16:9 `--size`;
  - fixed flaky `tests/test_youtube_publish.py`: TestClient without `with` dropped the background task; 10/10 green now. Also added a strong reference to the publish task in `routes_youtube`;
  - live server: upload, brief, render of Module 2 lecture 1 (4-min voice, 1080p, ~2 min), with a synthetic sketch image and a hand-written plan; the video endpoint serves it;
  - the dashboard section renders with no JS errors;
  - demo: `scratch/sketch_test/demo_module2_bai01.mp4`. The test files were removed from the real batch.
- **NOT verified:**
  - ChatGPT image generation in the real UI;
  - image DOM detection and the download path (same-origin vs `oaiusercontent`).
- **Next:** the user reloads the extension (v0.9.0) and runs "🎨 Vẽ sketchnote" on Module 2 (`list-420b8a435cfd`); then "🎬 Tạo video bài giảng" → paste the prompt into Claude Code.
- Demo for the user, who could not reach the server remotely: private artifact https://claude.ai/artifact/1aA5hped9PM7nX8sqw5NLb. Source: `scratch/artifact_demo/` (720p re-encode, 10.5MB).
- **Open request (2026-10-10):** list the "AI for healthcare" courses the user is ENROLLED in.
  - Blocked: Claude-in-Chrome is not connected, so platform enrollment pages (Coursera / LinkedIn "My Learning") cannot be read. Only local batches are known.
  - Offer: once the extension connects, read My Learning (read-only) and filter.
  - User narrowed the request to **Udemy** (fpt.udemy.com, "5–6 courses I enrolled in").
  - Saved session cookies are expired: the newest, `cookies/cookies_0990c06e9098.txt` from 2026-09-17, makes `api-2.0/users/me/subscribed-courses/` return the www.udemy.com homepage HTML instead of JSON.
  - No CDP on port 9222, and Claude-in-Chrome is not connected.
  - Local history only knows 3 Udemy courses: `the-complete-agentic-ai-engineering-course`, `python-bootcamp`, `certified-claude-architect-masterclass-2026`.
  - Resume once a live session exists: fresh cookies via the dashboard, or Chrome connected. Then call `subscribed-courses?page_size=100&fields[course]=title,url,headline,...` through `app.downloader.open_with_cookies`.

## 2026-10-09 — ChatGPT bridge for translate batches (uncommitted)
- Built: dashboard "🤖 Dịch bằng ChatGPT" → chatgpt.com panel (ext v0.8.0) → chunked prompts → auto import.
- Verified: unit tests (py 58 related, JS 142); live server: Module 2 batch → 0 chunks/105 prefilled; batch `list-7b93432fada1` (Lessons for AI and Data + Wrap Up, 21 lines) → 1 chunk.
- NOT verified: real chatgpt.com DOM (Cloudflare blocks headless). Next: user reloads extension, runs batch `list-7b93432fada1`, report failures → fix `SELECTORS`.

The next fresh agent should be able to continue directly from this file plus
`STATE.md`.

> Updated 2026-09-28 (end of the one-click + latency session). Earlier:
> 2026-09-18 section kept below.

## 2026-10-09 — Translate by URL list / Coursera module (uncommitted)

Built + tested (12 py + 4 js new tests; full py suite 1055 green); see
CLAUDE.md "Translate by URL list / Coursera module". Files:
app/routes_translate_list.py (new), app/static/translate-list.js (new),
app/coursera.py (outline), app/linkedin_translate_batch{,es}.py and
app/routes_linkedin_translate.py (source-aware), app/main.py,
app/static/{index.html,style.css,app.js}, tests/test_translate_list_batch.py,
tests/static_js/translate_list.test.js.
Real run: Coursera intro-to-healthcare Module 2 lesson "Physician Payment",
5 remaining videos, batch `list-420b8a435cfd`, translation by Claude
(scratch/module2_vi.txt).
RESULT: all 5 done (41/26/34/49/33 cues, 0 blank, audio length = video), outline now shows all 8 Physician Payment videos done. Review fixes applied (Facebook/YouTube id match key, 0-subtitle video -> auto translate, 409 on re-export while running), 15 new py tests green; server restarted by agent (logs/server_translate_list2.log) — user should run start.bat after this session.
Next: (1) user listens on Coursera and reports quality; (2) Module 2 still has
"Lessons for AI and Data" (IeXOj) + "Wrap Up" (E6uwh) undubbed;
(3) commit after user confirms; (4) pre-existing: the pytest suite writes
~30 junk error jobs into the REAL output/jobs index per run (808/1003 entries
are test junk) — fix test isolation + offer cleanup.

## 2026-10-03 — Publish to YouTube (uncommitted)

Built + tested (19 new tests; full suite 1035 py / 128 js green); see
CLAUDE.md "Publish to YouTube". Files: app/routes_youtube.py,
app/youtube_publish.py, app/youtube_external.py, tests/test_youtube_publish.py,
app/main.py, app/jobs_store.py, app/static/{app.js,index.html}.
Next: (1) one real private upload end-to-end once the owner approves;
(2) restart the user's server (start.bat) so 8899 serves the new routes.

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

0. (2026-09-28, UNCOMMITTED — files: extension/udemy-live-sync/{content.js,
   sync-controller.js,manifest.json}, tests/extension/{audio_swap,
   live_sync_content_static}.test.js, CLAUDE.md, docs/memory/10-current/*;
   commit only after the user confirms) ext v0.7.1 fixes the stutter heard only while a
   dub is still rendering (CLAUDE.md "Stutter only before 100%"). Needs the
   user's real-Chrome check: reload the extension (version shows 0.7.1),
   F5 the video tab, play while rendering; debug log should show one
   `audio:swapped` per server export, not one per 5s poll.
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
