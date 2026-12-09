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

### Coursera (2026-09-17)

Coursera is the first source where **yt-dlp cannot work at all**, even with
valid cookies — worth knowing before debugging a "no formats found" report.
The lecture page (`/learn/<course>/lecture/<itemId>/<lesson-slug>`) is a SPA
that embeds no media URL in its HTML, and for a visitor who has not enrolled
it returns a plain **HTTP 404**, not a login redirect. yt-dlp has no Coursera
extractor either, so the generic one sees an error page and nothing else.

`app/coursera.py` resolves the media itself, in two API calls, then hands a
direct URL to the existing yt-dlp path (`app/downloader.py`, the three
`if profile.name == "coursera"` branches next to the `local` ones). This
reuses the proven progress-parsing and cancellation machinery rather than
duplicating a downloader:

1. `/api/onDemandCourseMaterials.v2/?q=slug&slug=<course>&includes=items` →
   `courseId` **and** the lecture's human title (used for the output filename;
   the CloudFront URL's own stem is a meaningless hash).
2. `/api/onDemandLectureVideos.v1/<courseId>~<itemId>` → `sources.byResolution`
   (240p–1080p direct MP4 on CloudFront), a separate `sources.audio` MP3, HLS
   and MPEG-DASH playlists, and `subtitlesVtt`.

Verified behaviours worth not re-discovering:

- **No cookies needed** for a free-to-audit course: both API calls and the MP4
  itself return 200/206 to an anonymous request. `cookies_required=False` in
  the profile, but `cookies_file` is still threaded through for paid courses
  that may gate the API. **Not enrolled ≠ blocked**: the API answered fine for
  an account that had not enrolled, even though the lecture *page* 404s.
- **Official human-written subtitles** (14 languages on the course tested, `en`
  included, but no `vi`) come back as WebVTT that `parse_subtitle_file()`
  already reads. Because the pipeline only falls back to Whisper when
  `download_subtitles_only()` returns `None`, wiring this in **skips the whole
  Whisper stage** for Coursera. Every failure path in the Coursera subtitle
  branch therefore returns `None` on purpose — degrade to Whisper, never fail
  the job.
- The subtitle URLs are **relative** (`/api/subtitleAssetProxy.v1/...`) and must
  have the base prepended; forgetting this fails silently into Whisper.
- Profile formats are `"b"`, not `"best"`: we already picked a single direct
  URL, and `"best"` makes yt-dlp print a "pre-merged format" warning per run.
- `safe_filename_stem()` strips `%` as well as the Windows-illegal set, because
  the stem is interpolated into yt-dlp's `-o` template where `%` is a control
  character.
- `sources.audio` is a real audio-only MP3, so the audio-first branch does not
  have to pull a 360p video just to extract speech.
- **Transient API failures used to look like "no subtitles" (2026-10-12).** A
  live-sync job for a lecture WITH 20+ official VTT tracks paused at
  `awaiting_subtitle_choice` after 10s; the same URL worked minutes later. The
  `CourseraError` was swallowed with no log, so the cause is unknowable. Now
  `_get_bytes` retries connection errors / timeouts / 429 / 5xx (3 attempts,
  1.5s + 4s backoff; 4xx like 404 fail at once), also wraps raw `OSError`
  (timeouts during `read()` used to escape and kill the job), and
  `download_subtitles_only` prints `[COURSERA] ...` with the reason whenever it
  returns `None`. Look for that line before assuming a lecture has no subs.

The backend needed no change to accept Coursera: `POST /api/jobs` auto-detects
via `resolve_profile(raw_url)` and sets `source = profile.name`. Whole-course
batch download is **not** supported (`app/course_curriculum.py` is Udemy-API
specific); multi-lecture Coursera work goes through the URL-list / module
translate batch instead (see "Translate by URL list / Coursera module").

**Live Sync on Coursera (2026-09-18)** — the sentence that used to sit here
("the extension does not list `coursera.org` in its manifest, so Coursera is
video-output only") went stale the moment the extension gained a `coursera`
profile, and the stale claim had been copied into `app/static/platforms.js` as
`supportsLiveSync: false`. To the user this looked like one extension bug (the
overlay never attaches on a Coursera lecture) but was two independent gaps:

- **`coursera.org` was missing from the CORS regex** in BOTH `app/main.py` and
  `app/delivery_sidecar.py`. The content script ran fine and called the right
  endpoint, but the browser blocked every response — `resolver:error ...
  "Failed to fetch"`, and `sidecar:probe alive:false` even with a healthy
  sidecar, because `/healthz` is blocked by the same rule. Any NEW live-sync
  platform must go into both regexes; they are asserted to stay identical by
  `test_cors_origin_regex_covers_every_extension_platform`.
- **`supportsLiveSync: false`** meant the dashboard would never create a
  live-sync job, so even with CORS fixed `resolve` would answer 404 forever.

The resolver also had **no backoff for network errors** (only for 404), so the
2s idle-watch loop re-fetched forever — over 1000 `resolver:error` lines in one
minute. It now backs off 5s → 30s and resets as soon as the server answers.

Coursera is actually the *best*-suited source for live sync: official English
VTT + a separate MP3 audio source mean a job skips the Whisper stage entirely.
Measured cost is ~0.8-1.0s per `resolve_lecture()` call (2 API calls), so
Coursera-specific I/O is not a meaningful part of render time — that is the
shared TTS stage, same as every other source.

`supportsPreview` stays **false** for Coursera on purpose — see the comment in
`platforms.js`; `app/preview.py` still calls yt-dlp on the raw lecture URL
without going through `app/coursera.py`.

### DeepLearning.AI (2026-10-17, uncommitted)

`learn.deeplearning.ai/courses/<course>/lesson/<id>/<slug>` works like Coursera:
`app/deeplearning_ai.py` resolves the media, then hands a direct URL to the
existing yt-dlp path. There are `profile.name == "deeplearning_ai"` branches
next to the Coursera ones in `app/downloader.py`.

- **No cookies needed.** The Next.js `__NEXT_DATA__` in the anonymous HTML
  carries tRPC `getLessonVideo`. All three of its files return 206 without a
  login:
  - an HLS master (1080/720/360, audio muxed in; we pick ≤720p);
  - `mp4360pUrl`, used for audio-only;
  - the official English VTT.
- **Trap:** `video.subtitle` is a JSON **string**, not an object. `tracks[]`
  carries the same URL.
- **The official VTT means Whisper is skipped.** Any failure in the subtitle
  branch returns `None`, so the job degrades to Whisper instead of failing.
- **Id and wiring.** The id is `<course>_<lessonId>`, prefix `dl`.
  `deeplearning.ai` is in BOTH CORS regexes and in `COOKIE_DOMAIN_FOR_SOURCE`.
  It also has a `platforms.js` entry (liveSync on, preview off) and an
  extension v0.11.0 matcher.
- **Measured on lesson sqkza:** resolve 0.76s, 68 cues, 720p video in 7.6s.
  The one-click quick-dub was live-sync ready in 3m41s (41 cues, `tts_done`
  172s). `/api/live-sync/resolve` matches the lesson URL with or without a
  query string.
- **Course outline for the "Khóa học" batch card (2026-10-19).**
  `GET /api/course-outline?url=` serves Coursera AND DLAI in the same shape;
  `/api/coursera/outline` is kept as an alias. DLAI reads `getCourseBySlug`
  (`lessons` + `listing` = modules) from the anonymous lesson OR course page
  (`deeplearning_ai.parse_course_outline`). It keeps only `video`/`video_notebook`
  lessons that are not `locked`.
  - A lesson URL with NO slug returns 404, but a wrong slug returns 200. The real
    slug is `encodeURIComponent(name.lower(), spaces → "-")`
    (`lesson_slug`). The course page only links some lessons (16 of 50).
  - `already_done` matches by lesson id as well (`_done_keys`), so a history
    URL with `:` instead of `%3A`, or with another slug, still counts.
  - Measured: evaluating-ai-agents gave 15 videos and agentic-ai gave
    5 modules / 31 videos, about 0.8s each.
- **On-page live sync needs a logged-in browser.** An anonymous (headless) page
  shows a "Log In to Continue" modal and renders NO `<video>`. The player is
  Vidstack (`vds-video-layout`), so Playwright cannot test the extension there.
  The media API is still anonymous, so the server side is unaffected. Whether a
  logged-in page exposes a `<video>` is not verified yet.

### Frontend platform detection was the real bug (2026-09-17)

Adding the backend profile alone was not enough: pasting a Coursera URL into
the dashboard showed the "🔐 Phiên đăng nhập FPT Udemy" cookie panel and could
attach a stale Udemy `cookie_ref` to the job. The dashboard (`app/static/`)
had **no** notion of platforms — it re-derived "what platform is this URL" in
three independent places (`autoSelectOutputModeForUrl`, a `platformForLink`
if/else chain, `isValidLink`), each with its own implicit default, and the
main URL-input handler's fallback `else` branch unconditionally un-hid the
Udemy panel for *any* URL that wasn't Instagram/LinkedIn — including YouTube,
Facebook, Coursera, and typos. `index.html`'s Udemy panel also had no
`hidden` class, so it was the page's default-visible panel before any URL was
even typed, and `checkCookieStatus()` (an unconditional Udemy CDP probe) ran
on every page load regardless of what was in the URL field.

Fix: `app/static/platforms.js` is now the **single source of truth** — one
`PLATFORMS` table (name, URL test, cookie header id, `/api/cookies/latest`
key, status copy, `supportsLiveSync`/`supportsPreview`/`supportsCourseBatch`/
`clipboardAutofill` flags) resolved by one `detectPlatform(url)`, with an
explicit `GENERIC` (URL doesn't match anything) and `EMPTY` (blank/still
typing) fallback — **neither of which shows any cookie panel or is treated as
"a different platform"** for the stale-ref-clearing guard. `app.js`'s
`syncCookiePanelForUrl()` is the only place that toggles cookie headers now;
adding a platform is one table row, not a new `if/else` arm to remember in
three places. UMD-wrapped like `extension/udemy-live-sync/sync-controller.js`
so `node --test tests/static_js/platforms.test.js` can `require()` it
directly — this is the only *real* (non text-assertion) safety net for the
detection logic, since there's no browser test runner for `app.js` itself.

Two bugs were found and fixed while building this table, worth not
rediscovering:
- **Passive cross-platform cookie leak (backend)**: `cookie_file_matches_source()`
  (`app/cookies.py`) returns `True` for any source absent from
  `COOKIE_DOMAIN_FOR_SOURCE` — correct for YouTube (genuinely cookie-less,
  no reuse registry), but it meant a leftover Udemy `cookie_ref` on the
  dashboard would be silently accepted as "valid" for a Coursera job too.
  Fixed by adding `"coursera": "coursera.org"` to that map (Coursera still
  doesn't require cookies; if one **is** attached, it must actually be a
  Coursera cookie).
- **Pre-existing regex boundary bug, not something we introduced**: the old
  per-platform regexes were `(^|\.)domain\.com\/` — this requires either the
  very start of the whole URL string, or a `.` immediately before the domain
  (a subdomain). A bare host with no subdomain right after `://` — e.g.
  `https://youtu.be/xyz` or `https://fb.watch/xyz` — has a `/` there, not a
  `.`, so it silently failed to match and such links fell through to
  "unrecognized". `platforms.js` fixed the boundary to `(^|[./])` so `.`
  *or* `/` (right after the protocol separator) counts. Caught by
  `tests/static_js/platforms.test.js` before it shipped, not in production.

### Coursera reading items → Vietnamese narration mp3 (2026-10-16, uncommitted)

Coursera `/learn/<course>/supplement/<itemId>/<slug>` links are **readings**:
CML text from `onDemandSupplements.v1/<courseId>~<itemId>?includes=asset`,
with no video. A scan found that all 16/16 supplements of one course were
text, table, code and img only, with **no audio**. So the requested "find the
mp3" step can rarely find anything. The text is already in the API, which
means no ASR and no timing are needed.

Flow:
1. Pasting such a URL into the main URL box shows `#readingPanel`
   (`app/static/reading-dub.js`, UMD, tested in
   `tests/static_js/reading_dub.test.js`).
2. "Lấy chữ" → `POST /api/reading/export` (`app/routes_reading.py`) returns
   English `[n]` lines, one per paragraph, heading, list item or table row.
   - Table rows are read as "Col: value."
   - `<code>` blocks are skipped.
   - Embedded assets are resolved via `assets.v1`. Audio and video assets get
     download links.
3. The user pastes or uploads the translation → `POST /api/reading/{id}/dub`.
   - `[n]` lines must match the export, and more than 20% missing blocks the
     dub.
   - A translation with no `[n]` is accepted as one paragraph per line (e.g.
     from an external ASR tool).
4. `app/reading_dub.py` reads the cues in sequence with the dashboard's
   VieNeu voice, in chunks of 240 characters or less, with pauses of 180ms
   within a line, 500ms between lines and 800ms after a heading. The output is
   `OUTPUT_DIR/<title>_<itemId>_vi.mp3`.
5. State is saved in `OUTPUT_DIR/readings/<id>.json`.

Other behavior:
- `POST /api/jobs` rejects reading URLs with a pointer to the panel.
- Measured: a real fetch takes 1.0s (71 lines). 3 cues rendered to 13.4s of
  audio in 10.5s, and Whisper confirmed `vi` with the text in order.
- Not wired: cookies for paid courses (anonymous only).
- Not verified: the audio-asset branch, since no real example exists yet.

**Any text web page (2026-10-16, uncommitted).** A link that matches no video
platform (`resolve_profile(url).name == "generic"`) gets the same panel, titled
"📄 Trang web chữ". The page's own text becomes the English `[n]` lines: no
video, subs or mp3 needed. `app/web_article.py` does this; tests are in
`tests/test_web_article.py`.
- Extraction: bs4 `html.parser` (`beautifulsoup4` was added to
  requirements). It picks the `<article>`/`<main>` with the most `<p>` text,
  preferring a nested one that keeps ≥80% of it, which drops the newsletter in
  `<main>`. It drops nav/footer/form/`<pre>`.
  - `<br>` splits paragraphs, using a private-use mark. Source newlines are
    NOT breaks; the test caught this.
  - Table cells with `<ul>`/`•` are joined with "; ".
- The page title (often outside `<article>`) is read first, once.
- Embedded `<video>`/`<audio>`/YouTube iframes/media links are listed as
  `media`, the same as Coursera.
- Fetch rejects non-global IPs, including after a redirect (SSRF: the server
  runs on the user's machine).
- `reading_id = rd-sha1("web~<url without #fragment>")`; the mp3 is
  `<title>_<sha1(url)[:8]>_vi.mp3`.
- Measured on anthropic.com/engineering/demystifying-evals-for-ai-agents: 133
  lines in 0.6s, server-rendered, no JS needed. 3 cues gave a 13.6s mp3, and
  Whisper confirmed `vi` p=1.0, in order.
- Not handled: pages that need JS or a login to show text. The export returns
  a 502 that says so.

**Articulate Storyline labs (2026-10-22, uncommitted).** IBM Skills Network labs
(`cf-courses-data...appdomain.cloud/.../index.html`) are Storyline 360 players.
The HTML is empty, so the plain extractor only got the title plus "Internet
connection lost". `fetch_article_sync` now detects Storyline (`<!-- Created
using Storyline` / bootstrapper) and calls `app/storyline.py`. That reads
`html5/data/js/data.js` (skipping `isMessageScene`) and then one `<slideId>.js`
per slide.
- Each file is `globalProvideData('<kind>', '<JSON in a single-quoted JS
  string>')`: JS-unescape first, then `json.loads`.
- Text comes from `textLib[].vartext.blocks[].spans` (one block = one
  paragraph). Wingdings/Symbol spans are icons and are dropped.
- Layers after 0 appear on click (descriptions, Correct!/Try again). A missing
  slide file is a 403/404 from S3 and is skipped; any other fetch error fails
  the export.
- Lines: a `Slide N: <title>` heading, then the paragraphs. The export also
  returns `export_markdown` (by slide, same `[n]` numbers as the .txt), and the
  panel shows "💾 Tải bản theo slide (.md)" only when it is present.
- Measured on the real lab: 18 slides → 189 lines, 0 media. The export takes
  about 20s, almost all of it S3 latency (2–5s per file from this machine).

**IBM Learning Sessions podcasts (2026-10-22, uncommitted).**
`learning-sessions.skills.network/view?shareId=<id>` is an empty SPA. The
data comes from an anonymous JSON API,
`podcasts.skills.network/api/learning-sessions/sessions/share/<id>`.
`app/learning_sessions.py` handles it, and `fetch_article_sync` checks it
BEFORE fetching the page.
- Lines are `Speaker: text`, one per `phases[].segments[]`
  (`script.translations.en.text`).
- The `media` entry is the whole-podcast mp3 (`assets.translations.en.mp3Url`).
  It is a presigned S3 link valid for about 7h, so never persist it.
- ~21 languages are available, but no `vi`.
- Measured on nuo0alqc: 23 turns, 4:43 mp3, and the export took about 28s
  (slow API from this machine).

**"⚡ Đọc ngay" — streaming reading (2026-10-16, uncommitted).** The user asked
for "dịch được 10/200 câu là đọc được luôn như video". The old flow waited for
the WHOLE translation, then rendered every cue with `gather`, in no order,
before any audio existed. That was measured live: 270 cues at about 4–5
cues/min while the server was busy, so roughly 1h before the first sound.

`POST /api/reading/{id}/live {voice, force?}` runs `app/reading_live.py::LiveReading`:
- **Translation.** Batches are `FIRST_BATCH=8`, then 25 each; 3 run
  concurrently. AI goes first, using a reading prompt with no word budget.
  Google covers only the lines the AI missed. A line that fails both is skipped,
  and if all lines fail the job errors.
- **TTS.** Cues are rendered in order from a `cursor`. Each one becomes
  `readings/<id>_live/lDDDD_PP.mp3`, served by `GET .../cue/<name>` (name is
  regex-checked).
- **Seeking.** `POST .../seek {line}` moves the cursor, so both translation and
  TTS start from that line.
- **Finishing.** At the end the cues are concatenated (`reading_dub.assemble_track`)
  into the usual `_vi.mp3`. The snapshot and the auto-translation are persisted.
  The dashboard fills the Bước 2 box with the translation, so the user can edit
  it and re-dub.
- **Replay.** A finished run with the same voice is replayed, not redone
  (`force` re-runs it).

Player (`reading-dub.js`):
- The pure function `nextCuePosition(plan, line, pos)` returns the next cue,
  `'wait'` (line not translated yet) or `'end'`. `plan[i]` is `null` (not
  translated) or a chunk count.
- Failed cues are skipped. Clicking a line jumps there and POSTs `/seek`. Polling
  runs every 1.5s.

Tests are in `tests/test_reading_live.py`. Test trap: `TestClient` without
`with` kills background tasks between requests, so the API test captures the
`create_task` coroutine and runs it itself.

Measured on :8899 (2026-10-17, the 133-line Anthropic article, prewarmed
server):
- **First audio: 30.1s → 17.4s.** At 30.1s, 12 TTS workers started at once and
  shared the CPU, so cue 0 finished late. Now only worker 0 runs until the first
  cue is ready (`_tts_worker(index)`).
- **The rest is translation.** gpt-5.4 takes 4.5–6.4s per call, whether the
  batch is 1, 3 or 8 lines, so a smaller first batch does not help. Google was
  slower, at 7.5s for one line.
- **Throughput is below realtime.** VieNeu runs at about 0.85x realtime on this
  machine: 69s of audio per 83s, and 39 min of audio took about 45 min. A long
  reading therefore WILL stall.
  - After an underrun, the player waits for `RESUME_BUFFER=3` contiguous ready
    cues (`readyAhead`) before resuming, instead of stuttering cue by cue.
  - A user jump resumes immediately.
- **No stop button yet.** A run only ends when it finishes or the server
  restarts.

## One-click dubbing from the extension (2026-09-27, ext v0.7.0)

Toolbar popup (`extension/udemy-live-sync/popup.*`) = one big "Lồng tiếng"
button + voice Nữ/Nam, dub/original volume, bilingual subtitles, subtitle
styling. It calls `POST /api/quick-dub` (preset in `app/quick_dub.py`: live
sync for every web source except `local`, `ai_auto` if configured else
Google auto — **never** manual translation, which would hang a one-click
user at `awaiting_translation`; dedups a running job per URL) and polls
`GET /api/quick-dub/status?url=`. Also Alt+Shift+D and right-click menus.

- **Live sync on ANY site** works because every content-script request to
  the local server goes through the background service worker
  (`local-fetch.js`, chrome.runtime port, body streamed as base64 chunks).
  A content-script `fetch` is CORS-checked against the *page* origin, so on
  sites outside the CORS regex it fails with "Failed to fetch".
  `content.js` shadows `fetch` with this proxy. The proxy is
  **port-restricted** (configured port + sidecar port−1) because the panel
  lives in the page DOM and page script can rewrite its Port input — never
  widen it to "any 127.0.0.1".
- **Translation total failure now fails the job** (`TranslationUnavailableError`
  in `acquire_guarded_translations`). Before this, an expired AI key +
  Google `TooManyRequests` produced 0 voiced cues but the job said `done`,
  **and the empty translations were cached**, so that video stayed silent
  forever. Now blank translations are never cached, all-blank caches are
  ignored, and `live_sync.get_cached_manifest` rejects manifests with no
  translated segment.
- **Time-to-first-audio (2026-09-28).** A 1h/559-cue video took ~4.5 min
  before the first Vietnamese word. Root cause was NOT translation (already
  batched 50 × 4 parallel) but the pre-TTS guard in `ai_director`:
  `judge_and_refine` sent ALL cues in ONE gpt-5.4 call and `_retranslate`
  (repair + speakability) did the same — ~173s. Now both chunk
  (`_JUDGE_BATCH=60`, `_TRANSLATE_BATCH=50`) and run in parallel
  (`AI_TRANSLATE_CONCURRENCY`, default 24 since 2026-09-28 — A/B on the
  same 1274 cues, both orders: guard 74–85s at 12 vs 52–55s at 24, zero
  429s/retries; lower it in `.env` if Azure throttles). Measured on the same 519 cues: translate 46.6→19.7s, guard
  ~173→39.6s, total ~59s. VieNeu engine warm-up (~60s) now starts at job
  start (`_kick_vieneu_warmup`) and at server startup
  (`VIENEU_PREWARM_ON_STARTUP`, default on, never under pytest/process
  pool) instead of serially after the guard. A full "translate the head
  first" restructure of `run_live_sync_job` was considered and rejected:
  realign/`TimelineAccumulator`/`skippable_indices` all need the final cue
  list up front.
  Also fixed on the way: progressive exports re-encoded the FULL video
  length every time (3.5h → 50MB mp3, ~100s just for the silent
  placeholder) — `TimelineAccumulator.export_to` now stops at the placed
  frontier unless `force` (final save); the extension controller never
  `play()`s when target ≥ `audio.duration` (an ended media element rewinds
  to 0 on play()). First audio export fires on every completion until the
  file holds a real cue (`not exported_indices`), not by version number.
  Half-built manifests of dead jobs are no longer cache hits
  (`_usable_live_sync_cache`).
  **Measured click→first audio after all fixes** (server prewarmed): 2h
  video 148s / 1106 cues, 2h13m video 178s / 1274 cues (was ~270s for 1h).
  Remaining cost scales with length: the guard (~73–97s at 1100–1300 cues,
  more rounds at concurrency 12) and cue 0 finishing late among 4 parallel
  TTS workers (~30s).
- **Mid-video audibility (2026-09-28, fixed).** `/prioritize` used to only
  reorder TTS; `TimelineAccumulator` placed strictly in index order, so a
  viewer who started/seeked mid-video (or YouTube resumed them there) heard
  nothing until the frontier from 0 arrived (~30 min on a 1h video). Now a
  clip is placed the moment it decodes, against its nearest PLACED
  predecessor; a late predecessor re-places the successors (subtract +
  re-add, ripple stops at the first clip that doesn't move) — so the final
  buffer is identical to index-order placement (property test with shuffled
  arrival). Samples are kept only above the contiguous frontier. Progressive
  exports now run to the FURTHEST placed end, and a cue `/prioritize`
  bumped (`TTSScheduler.bumped`) exports immediately instead of waiting 8
  cues / 25s. Two traps found live: (1) `exported_indices` was read from
  `placed_windows` AFTER the encode, so clips placed by other workers during
  the (tens of seconds) encode were marked `in_audio` for a file without
  them → subtitles with no voice; now captured at buffer-copy time
  (`exported_indices_for(path)`). (2) Under TTS load a 50-min mp3 encode took
  ~55s; progressive exports use LAME `compression_level 7` (16.5s → 7.6s,
  same size; final export keeps the default, env
  `LIVE_SYNC_PROGRESSIVE_MP3_Q`). **Measured:** 1h video, jump to 50:00 as
  TTS starts → voiced in the served file 85s later while the in-order
  frontier was at 0:42.
- **Stutter only before 100% (2026-09-28, ext v0.7.1).** User: the voice
  is smooth once dubbing finishes but "hơi giật" while still rendering.
  Cause was the extension, not the audio: the streaming poll (every 5s)
  called `reloadAudioSource()` whenever `segments_ready` grew — almost every
  poll during TTS, even when `audio_filename` had not changed — and each
  reload re-downloaded the whole blob, did `src=…; load()` (cuts the voice
  until the next 750ms controller tick) and restored `currentTime` captured
  BEFORE the multi-second download (rewinds the voice, then drift
  correction jumps it forward). Now: fetch only when the manifest names a
  new file (`hasUnloadedAudio`), download it while the old one keeps
  playing, and swap at a silent moment decided by the pure
  `shouldSwapAudioNow` (`sync-controller.js`: audio paused, no voiced cue
  within 0.35s, a cue within 2s exists only in the new file, or 15s max
  wait), positioned from the video clock at swap time, then
  `controller.correctDrift()` so the controller still owns play/pause. The
  readiness gate checks the cues of the LOADED file (`state.loadedAudio`),
  since the newest manifest's `in_audio` may describe a file not swapped
  in yet. Verify in the panel debug log: `audio:prefetch` / `audio:swapped`
  once per server export, not every poll.
- AI deployment is `AI_DEPLOYMENT=gpt-5.4` in `.env` (ai_client falls back
  to gpt-4o-mini silently if a deployment is missing — check
  `_state["deployment"]` after a call when verifying a model switch).
- **Store/monetization plan (2026-09-28, planned, NOT implemented)**: Chrome+Edge store, hybrid (local engine + cloud account/credit/AI-translate proxy), public sources only, payOS, billed per video minute (15s rounding, 5-min trial) — full plan: `C:\Users\Admin\.claude\plans\l-n-k-ho-ch-c-desktop-folder-udemy-ng-inherited-pudding.md` (source brief: `Đóng gói lên extension.md`).

## Publish to YouTube (2026-10-03, uncommitted)

`POST /api/jobs/{id}/youtube`, poll `GET` same path (`app/routes_youtube.py`).
Works for every `done` job, video AND live sync. The button lives in THREE
places — the first version put it only on the dashboard result card and the
user reported "chưa có nút này", because they dub from the extension popup
and live-sync jobs had no "Xem lại" in Lịch sử, so that card was unreachable:
1. **Extension popup** (ext v0.7.2): `describeYoutube` in `quick-dub.js`
   (pure, tested) + `renderYoutube`/`onYoutubeClick` in `popup.js`; shown
   when the open tab's job is `done`, becomes "▶ Xem trên YouTube" after.
   `GET /api/quick-dub/status` now falls back to the newest `done` job in the
   on-disk history (`quick_dub.latest_done_snapshot_for_url`) — the in-memory
   `jobs` dict is empty after every server restart, which made the popup treat
   already-dubbed videos as "nothing yet".
2. **Lịch sử rows**: "📺 Đăng YouTube" (opens the result card, then uploads)
   or "▶ YouTube" link (`youtube_url` is now in the jobs index summary);
   live-sync jobs now get "▶️ Xem lại" too.
3. Dashboard result card (`youtubeUploadBtn`, `startYoutubeUpload`).
`_job_data` applies the same `_repair_stale_live_sync_entry` as Lịch sử, so a
live-sync job interrupted by a restart but with a complete manifest (14 such
snapshots on 2026-10-03) is publishable, not "chưa lồng tiếng xong".

- **What gets uploaded** is a dedicated render `<stem>_youtube.mp4`
  (live sync: `livesync_<sync_id>_youtube.mp4`) in `OUTPUT_DIR` = dubbed audio
  + small Vietnamese-only subtitle burned bottom-center (font = 3.6% of frame
  height, 26px@720p). Never `_present`/`_combined`/`_subbed` (user rule: no
  slides, no quiz; `_subbed` may carry big/animated/bilingual user styles).
  Video job: burn `.srt` into `_vi.mp4`, audio copied. Live sync job (no video
  file exists): re-download source via `download_lecture` (video cache first),
  mix the manifest's VI mp3 with `SIDECHAIN_FILTER`, burn cues from manifest
  `translation`. Re-render only when the render is older than its sources.
  ffmpeg runs with `cwd` = the .ass dir so the `ass=` path needs no escaping.
- **Upload is delegated to the skill `youtube-upload` tool**
  (`D:\desktop_folder\_math\tools\yt_upload_one.py` + its venv python, token
  check `~/.claude/skills/youtube-upload/scripts/yt_check.py`), run as a
  subprocess by `app/youtube_external.py` — the app never reads `_math/secrets`.
  Env overrides: `YOUTUBE_UPLOAD_PYTHON/TOOL/CHECK`. The check runs BEFORE
  every upload because the tool opens a browser and hangs if the token is dead.
  A self-written OAuth backend was built then removed at the user's request
  ("Có skill up video youtube rồi") — don't re-add it. Docker has no access to
  that tool, so the button reports "không tìm thấy công cụ" there.
- **"🔑 Đăng nhập lại YouTube" (2026-10-16, ext v0.10.3)** — NOT a re-added
  OAuth backend. Behaviour:
  - `POST /api/youtube/login` runs the skill tool's own login line
    (`pipeline.youtube.get_service()` with cwd = tool repo root) as a
    non-blocking subprocess. Only one runs at a time, and it is killed after
    5 min.
  - `GET` reports `running`/`done`/`error` (`youtube_external.start_login` /
    `login_status`) and re-checks the token once the process exits.
  - The button shows in the popup and on the dashboard only when a publish was
    refused with `reason: "token_dead"`. Every pre-start refusal is now stored in
    `_publish_tasks` (`_refuse`), because the popup's 2s poll used to turn a 409
    into `idle` and the click looked like a silent background upload.
  - Caveat: a token that is revoked but not yet expired makes `get_service()`
    return without opening a browser. The status then says "Đăng nhập chưa
    thành công".
- Defaults: `private`, category 27, `defaultAudioLanguage=vi`, title
  `[Lồng tiếng Việt] <title>` (≤100 chars, `<`/`>` stripped). `youtube_url` is
  persisted on the Job + snapshot → a second click never re-uploads.
- Measured: 6-min Coursera live-sync job → download + render 112s; Whisper on
  the render's first 12s = `vi` p=1.0, text matches the burned cue.

## Translate by URL list / Coursera module (2026-10-09, uncommitted)

Dashboard tab "Khóa học" → card **"Dịch theo danh sách video / module"**
(`app/static/translate-list.js`, UMD, tested by
`tests/static_js/translate_list.test.js`). Paste many links (any web source,
max 60) or pick lectures from a Coursera outline → ONE combined `[n]` file
(download .txt or copy) → user translates once → import ONE file (paste or
.txt) → every video is dubbed sequentially as live sync, unattended.

- **Not a new pipeline.** It is the LinkedIn whole-course translate batch
  generalized: same state store (`output/linkedin_translate_batches/`, ids
  `list-<sha1>`), same import/coverage check (>20% missing lines in any video
  blocks the whole batch), same orchestrator. The only LinkedIn-hard-coded
  bits were the curriculum step and the child job's `source`; each lecture
  now carries its own `source` (old lectures without it = LinkedIn).
  Shared builder: `routes_linkedin_translate.build_batch_lectures` /
  `batch_settings`. New routes in `app/routes_translate_list.py`:
  `POST /api/translate-batch/export-urls`, `GET /api/coursera/outline`, and
  generic aliases `/api/translate-batch/{id}/import|resume|cancel` (same
  handlers as the `/api/linkedin-learning/...` ones).
- Coursera outline = `onDemandCourseMaterials.v2` with
  `includes=modules,lessons,items` (`coursera.parse_course_outline`, pure).
  Only `typeName == "lecture"` items; items the API returns without details
  (locked quizzes) are skipped. `already_done` = in job history OR `done` in
  any batch — batch child jobs are synthetic and never reach Lịch sử, so
  history alone made finished videos look undone.
- Cookies per video: a `cookie_ref` is only used if it matches the video's
  domain (`cookie_file_matches_source`); sources needing login fall back to
  `find_usable_cookies`; Coursera audit/YouTube run anonymous.
- `find_imported_lecture_translation` now applies to every source (was
  LinkedIn only) and matches YouTube by video id (`lecture_match_key`) —
  `sanitize_url_for_display` drops the query, which would make every
  `watch?v=` URL the same video.
- Re-exporting the same list keeps videos already `done` (same URL + same
  segment count), so reloading the page and exporting again is safe.
- Trap hit while building: a button in the card had no click handler; the
  JS test now asserts every `*Btn` in the card is wired.
- Measured: Module 2 "Physician Payment" remaining 5 Coursera videos → export
  105 lines in seconds (official VTT, no Whisper).
- **"🤖 Dịch bằng ChatGPT" (ext v0.8.0, 2026-10-09, NOT yet run against the
  real chatgpt.com UI)**: the button opens `https://chatgpt.com/#dub-batch=<id>`;
  content script `chatgpt-bridge.js` (+ pure `chatgpt-bridge-core.js`, tested
  in `tests/extension/chatgpt_bridge.test.js`) shows a panel, and only the
  user's "Bắt đầu" click runs it (a link alone must never auto-send). It pulls
  `GET /api/translate-batch/{id}/chatgpt-chunks` (`app/chatgpt_bridge.py`:
  ~100 lines/8000 chars per self-contained prompt; videos already `done` are
  returned as `prefill_text`, not re-sent), types each prompt into the
  composer, waits for the reply, re-asks only missing `[n]` lines (≤2 times),
  saves progress in `chrome.storage.local`, then POSTs the normal import.
  Needs `state["export_lines"]`, saved by every export since this change —
  older batches get 409 "Xuất lại". **First real run (2026-10-10, ChatGPT Plus):**
  composer + send worked, but the 2026-10 UI has NO `data-message-author-role` —
  a reply is a `[data-chatgpt-selection-message-id]` block outside
  `[data-user-message-bubble]`, and that id only appears once the reply is
  COMPLETE; while streaming there is only `[data-talvt-turn-state="in_progress"]`
  (→ `"complete"`), no stop-button testid. Old turns are virtualized, so new
  replies are detected by message-id set, not by count. ~34s per 43-line chunk.
  ALL ChatGPT DOM selectors live in
  `SELECTORS` at the top of `chatgpt-dom.js` (shared DOM driver since ext
  v0.9.0); when ChatGPT changes its UI, fix them there. Headless Playwright
  gets a Cloudflare challenge on chatgpt.com, so it can only be verified in the
  user's real logged-in Chrome.
- **Sketchnote + lecture video (Bước 3, ext v0.9.0, 2026-10-10; ChatGPT part
  NOT yet run against the real UI)**. One sketchnote image per batch video →
  a NEW lecture video that keeps the dubbed Vietnamese voice exactly and shows
  the image with a camera flying to each idea while the teacher talks about it.
  - "🎨 Vẽ sketchnote bằng ChatGPT" opens `https://chatgpt.com/#dub-sketch=<id>`.
    `chatgpt-sketchnote.js` asks for ONE image per lecture, using the prompt
    from `app/sketchnote.py::build_prompt` (VI translation, or the EN source
    lines). For each lecture it opens a new chat, waits for the image to stop
    changing, and POSTs it as a data URL. Again, only the user's "Bắt đầu"
    click starts it.
    - If the image is cross-origin, `background.js` `chatgpt-fetch-image`
      downloads it instead. It only does this for senders on chatgpt.com and
      for hosts allowed by `isChatgptImageUrl` (chatgpt.com, *.oaiusercontent.com).
    - Each lecture gets at most 2 attempts. Two consecutive failures stop the
      run (they usually mean the ChatGPT image quota is exhausted).
  - Images are saved as PNG in `OUTPUT_DIR/sketchnote_lectures/<batch>/`. The
    dashboard grid also allows a manual 📤 upload per lecture and a 📋 copy of
    the prompt.
  - "🎬 Tạo video bài giảng" → `POST .../lecture-video-brief` writes
    `brief.json` and returns a prompt for the user to paste into Claude Code.
    Claude then follows the project skill
    `.claude/skills/sketchnote-lecture-video`:
    `cues` → `grid` → write a plan → `preview` → `render` → `combine`, all via
    `python -m app.sketchnote_video`.
    - The camera math is pure (`app/sketchnote_plan.py`). `normalize_plan`
      fixes any hand-written plan instead of failing.
    - The renderer uses Pillow `resize(box=float)` (subpixel, no zoompan
      jitter) with 6 processes, piping frames to x264 `veryfast`. Then it does
      a concat copy and muxes the original mp3 with `apad -t`.
    - Measured: a 4-min lecture renders in ≈2 min at 1080p; video length =
      voice length.
  - Trap: ffmpeg concat lists on Windows need paths relative to the list file
    with `/` (an absolute `C:/...` gets the list dir prepended).
  - Trap: the stage must have integer size, or Pillow rejects a box 0.4 px
    past the edge.

## Batch YouTube publish + cleanup (2026-10-10, uncommitted)

`POST /api/translate-batch/{id}/youtube {"privacy":"private","follow":true}` (`app/routes_batch_youtube.py`
+ pure `app/batch_youtube.py`). It exists because batch child jobs are synthetic and never reach
Lịch sử, so the per-job YouTube button cannot reach them.

How it works:
- One global lock, one video at a time: render (`routes_youtube.render_publish_video`, live-sync
  kind), upload, then record.
- Records go to the lecture's `youtube_url` AND to `output/youtube_published.json` (dedup across
  batches, keyed by `lecture_match_key`).
- After each upload it deletes the render, `downloads/youtube_<sync_id>`, the cached source video and
  `downloads/_cache/tts/<video_id>`. The TTS cue cache has NO eviction of its own; it reached 6.6 GB
  before this.
- The request is persisted in the batch state as `youtube_publish`, with the pinned `channel`.
  - On server startup the publish queue auto-resumes.
  - A channel mismatch refuses the upload.
  - A quota/429 error waits 1h and retries.

Limits and gaps:
- Measured: 99 uploads in one day, then HTTP 429. That is the daily limit, NOT the ~6/day API
  guess.
- Dubbing (the translate-batch orchestrator) still does NOT auto-resume after a restart:
  `POST /api/translate-batch/<id>/resume`.

## Highlight presentation video from chosen sections (ext v0.10.0, 2026-10-10, uncommitted)

The extension adds two floating buttons on a FINISHED live-sync dub (`highlight-panel.js` + pure
`highlight-core.js`, wired through a read-only `globalThis.UdemyLiveSyncBridge` exposed at the end
of `content.js`):

- **"⭐ Đánh dấu đoạn này"** saves the current time to `chrome.storage` (`highlight:stars:<sync_id>`).
- **"🎬 Video trình bày"** opens a fixed overlay. It lists the ~45s sections from
  `GET /api/live-sync/{id}/sections` (`app/highlight_video.build_sections`: cut at sentence end,
  20–75s, long pause = boundary, short tail merged). Starred sections are pre-ticked, and clicking a
  time seeks.
- Style:
  - **slides**: `app/routes_highlight.py` cuts the EXACT dub mp3 to the chosen ranges (atrim + fade,
    0.8s silence between ranges), then `presentation.generate_slide_plan`, Playwright PNGs, and a
    mux → `OUTPUT_DIR/highlight_<sync_id>_<key>.mp4`, served by `/api/downloads`.
  - **claude**: writes `highlights/<sync>/<key>/brief.json` (+ `cues.json`, `voice.mp3`) and returns
    a prompt for the project skill `.claude/skills/highlight-presentation-video`.
- The popup also has the button. It messages the tab with `highlight:open`.
- `background.js PANEL_FILES` must include both new scripts, or generic sites lack the feature.

Implementation notes:
- One heavy render runs at a time (`asyncio.Lock`), because Playwright plus ffmpeg plus TTS caused an
  OOM.
- Intermediate files (frames, `slides.mp4`, tmp) are deleted even on failure.
- The key includes the audio file name and mtime, so a re-dub never serves a stale video.

Measured: a 6-section lecture, 3 sections chosen (2 adjacent → merged) → a 144.6s video in 313s while
TTS was running. Duration matched exactly, and the Vietnamese slides highlighted the spoken bullet.

## Dashboard and extension UI: "Giấy & mực" (2026-11-29, ext v0.12.0, uncommitted)

Every page was redone in one design language: ink on warm paper, chalk on a blackboard for
the dark theme, blue ink as primary, highlighter yellow for "running now".

- **Dashboard files.** `app/static/index.html` plus 13 stylesheets in `app/static/css/`
  (`tokens.css` holds every colour; each file is at most 800 lines) and self-hosted fonts in
  `app/static/fonts/`. `style.css` is gone. Two new scripts: `job-form-ui.js` (the three-way
  "Cách dịch" choice, which only drives the hidden `aiAutoCheck` / `autoTranslateCheck`) and
  `batch-view-ui.js` (sub-tabs and batch filter of "Khóa học").
- **What must not change.** `app.js` builds the job `FormData` by hand from element ids, so
  ids and form fields are a contract: `python -m validation.ui.dom_contract`. Parts are hidden
  with the `.hidden` class (dashboard) or the `hidden` attribute (extension popup); a rule
  that sets `display` on them must not win. The first popup restyle broke exactly this: every
  hidden button showed.
- **Tables.** A table row becomes a card when the table area is narrower than 860 px. This is
  a container query on `.table-scroll`, not a window breakpoint: with the sidebar present, a
  1100 px window leaves the history table 714 px while it needs 841 px, and its row buttons
  were pushed off screen.
- **Extension.** The popup carries a copy of the tokens and 4 font files in
  `extension/udemy-live-sync/fonts/`. `panel.css` uses the dark tokens as `--ls-*` variables
  scoped to the extension's own elements, with the system font (no font is injected into host
  pages). Panel wording is Vietnamese now; debug-log event names are unchanged.
- **Checking a UI change without the server.** `python -m validation.ui.smoke --static
  app/static --baseline <old build>` serves `/api/*` from recorded fixtures and compares the
  fields sent to `POST /api/jobs`; `validation.ui.capture` and `validation.ui.extension_shots`
  take the screenshots. With the server up: `validation.ui.smoke --live http://127.0.0.1:8899`
  (read-only). Fixtures in `temp_runs/ui/fixtures/` contain the owner's job URLs: never commit.
- **Old UI.** Served at `/static/classic/index.html`. `python scratch/ui-redesign/cutover.py
  rollback` restores the old dashboard byte for byte and the old extension files (`rollback
  dashboard` / `rollback extension` for one of them). `apply` and `rollback` refuse to run
  when a file they would overwrite was edited after the last `apply`; `--force` overrides.
  Delete `app/static/classic/` and `scratch/ui-redesign/` once the owner accepts the new UI.
- **Two bugs the independent review found, now covered by `validation.ui.smoke`.** A Coursera
  reading link typed earlier took the start button away from a local file (a `:has()` rule
  that did not look at the source mode). A batch detail answer that arrived after "Đóng"
  reopened the pane; `loadLinkedInTranslateCourseDetail` now drops an answer when the
  selection changed while it waited.
- **Verified on 2026-11-29:** 68 read-only browser checks against the running server. **Not
  verified:** the extension inside a real Chrome (only rendered in a harness). Not restyled:
  the Coursera coach note, which is text inside Coursera's own page.

More: `docs/memory/20-knowledge/modules/dashboard-ui.md`.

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
- **AI Auto used to silently cancel clone (fixed 2026-10-07).** The AI Director prompt shows `"clone_voice": false` as its example, the AI echoes it plus a preset voice, and both apply sites (`main.py` ai_auto branch, `dubbing.py` `ai_director_cb`) applied cfg verbatim → a user-ticked clone job was voiced by "Đức Trí". `ai_director.apply_user_voice_locks` now forces `clone_voice=True` + `tts_engine=vieneu` whenever the user asked for clone. Tell-tale in the log: with clone working, "Bắt đầu TTS … song song" must NOT appear before audio extraction; expect `[VOICE] … clone voice requires source audio` then `Đã clone giọng từ âm gốc`.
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
- **YouTube subtitle fetch: English-only assumption + one-track-429 abort (fixed
  2026-09-25).** A user reported a YouTube video that clearly had captions yet the
  app said "không lấy được phụ đề" and fell back to downloading the video for
  Whisper. Root cause was two compounding issues in
  `app/downloader.py::download_subtitles_only`:
  1. On that video the source audio was non-English, so the **English track was an
     auto-translated one (`en`), and YouTube's timedtext endpoint returns `HTTP 429`
     for auto-translated tracks** while the real original track (`en-orig`) downloads
     fine. Reproduced: same video/args, `--sub-langs en` → 429, `--sub-langs en-orig`
     → 100%.
  2. yt-dlp treats the first failing subtitle as **fatal to the whole command**, so a
     429 on one track aborts the fetch before/alongside tracks that would have
     succeeded — and the old filter `en.*` made it worse by matching every
     `en-<lang>` auto-translation (BqSxjmvXzzY: 29 tracks, one request each → easy
     429).
  Fix: add `--ignore-errors` (a 429 on one track no longer kills the command;
  `find_subtitle_file` still decides success from files actually on disk) and a graded
  YouTube language ladder — `en-orig,en` → `.*-orig` → `en.*` → `all,-live_chat`.
  `--sub-langs` values are **regex fullmatch** (verified: `en` matches only `en`, not
  `en-US`/`en-orig`), so `.*-orig` catches the original track of *any* language and
  those download 100% (21/21 on a test video), while translated tracks (no `-orig`) are
  the 429-prone ones. This implements the product requirement **"muốn sub tiếng gì cũng
  được, chỉ cần có sub"** — never drop to Whisper just because English is missing.
  Because the source is no longer assumed English, the two remaining hard-coded
  `GoogleTranslator(source="en")` fallbacks (`app/ai_director.py`,
  `app/preview.py`) were switched to `source="auto"` (the main auto/live-sync paths in
  `app/main.py`/`app/dubbing.py` already used `auto`).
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
- **live_sync presentations (2026-08-17)** — live_sync jobs now DO support
  `create_presentation`, but render NO video file: `run_live_sync_job` spawns
  `generate_slide_plan()` as a background task (never blocks TTS, never fails
  the job) and every `_build_manifest()` save embeds the result as a
  `"presentation_plan"` field on the manifest (`app/main.py`, helpers
  `_spawn_presentation_task`/`_merge_presentation_plan_into_manifest` near
  `_public_live_sync_manifest`). A tail-safety task writes the plan to disk
  even if TTS finishes first; cache-hit jobs backfill the plan from the cached
  manifest's own segments — **cache keys (`_live_sync_settings`/
  `build_settings_key`) were deliberately NOT changed** (would orphan every
  saved artifact). The extension (v0.6.0) renders the plan as a floating DOM
  panel (`renderSlidesPanel` in `content.js`, pure `findActiveSlide` in
  `sync-controller.js`) docked beside the site video, driven by the SAME
  `subtitleClock(video)` tick as subtitles — no second video, never resizes
  the host player. Toggle: "Hiện bài trình bày" checkbox (enabled only once a
  plan exists). External high-quality plans (skill `sub-to-presentation`) can
  replace the AI plan via `POST /api/live-sync/{sync_id}/presentation-plan`
  (plan v1 JSON, validated/repaired against manifest segments,
  `generated_by: "external"`) — only import after the job finishes, an
  in-flight job's periodic saves can overwrite it.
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
- **External presentation import (2026-08-16)**: `POST /api/jobs/{id}/presentation`
  (`app/routes_presentation.py`) accepts a multipart MP4 (+ optional `plan` JSON),
  saves it as `<stem>_present.mp4`/`<stem>_present.json`, validates via ffprobe
  (ffmpeg-stderr fallback), **deletes any stale `<stem>_combined.mp4`** (it no longer
  matches the new presentation) and persists `presentation_file` on the live job or
  snapshot. Frontend: "📥 Nhập bài trình bày" button on the result card
  (`importPresentationBtn` in `app.js`) — works for both live and history jobs.
  High-quality decks are produced by the **global skill `sub-to-presentation`**
  (`~/.claude/skills/sub-to-presentation/`): agent designs an HTML deck from subtitle
  cues (layout gallery + design system), `scripts/render_deck.py` renders it via
  Playwright+ffmpeg to a compatible 1280×720/25fps `_present.mp4`. This is the
  intended replacement for the ugly text-only slides that the low-tier OpenAI
  `generate_slide_plan` path produces — the built-in path remains as the automatic
  fallback.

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

Both sides look for a bundled binary first, then fall back to PATH. The root `ffmpeg.exe` (~64 MB) is **gitignored** (not in the repo — a clean checkout/worktree has none, so `tests/test_preview.py` fails there with "ffmpeg could not be found"; copy it in or put ffmpeg on PATH); the Docker image installs ffmpeg via apt instead. `app/main.py` probes `ffmpeg.exe` → `ffmpeg` → PATH.

## Delivery sidecar + safe restarts (2026-10-17)

- **The sidecar can die silently.** After several hard restarts of :8899, the
  delivery sidecar on :8898 was gone: no process, no trace, because its stderr
  went to DEVNULL. The extension then fell back to :8899, which lags up to 7s
  under TTS. **Cause found (2026-10-19):** `logs/delivery_sidecar.log` and the
  main server log both end in `forrtl: error (200): program aborting due to
  window-CLOSE event`. The Intel Fortran runtime (numpy/MKL) kills the process
  when the console window hosting it is closed, and the sidecar shares that
  console. Start the server detached (no console window) to avoid it.
- **"Dub ready but can't hear it" on a mid-video start (2026-10-19).** This
  was the Learning quiz, not live sync. It was on by default and paused video
  AND dub every ~3 min. Opening at `&t=209s` fired the 180s question batch at
  once. It is now opt-in. Old per-lecture saves with `enabled:true` but no
  `optIn` are ignored, because they only recorded the old default.
- **The fix, in `app/main.py`:**
  - stderr now goes to `logs/delivery_sidecar.log`;
  - `_spawn_delivery_sidecar` adopts a sidecar that already answers
    `/healthz` with role `live-sync-delivery-sidecar` (an orphan of a killed
    server), instead of spawning one that would die on the busy port;
  - `_sidecar_watchdog` probes every 30s and respawns, at most 10 times.
- **"❌ Không kết nối được" in the extension** comes from `background.js`
  `startQuickDub`. It means the `fetch` to `/api/quick-dub` threw, i.e. the main
  server did not accept the connection, usually during a restart. It is NOT a
  live-sync or resolver failure. Check the server log for `POST /api/quick-dub`
  at that time.
- **Check before restarting the server.** The `jobs` dict is memory-only. A
  restart killed an owner's `awaiting_translation` job ("❌ Job not found").
  `GET /api/jobs/active` lists every non-terminal job, including those waiting
  for a translation, plus running Đọc ngay readings. Restart only when it
  reports `idle: true`.

## Security Configuration (CORS Relaxation)

- **`LIVE_SYNC_ANY_ORIGIN=1`**: When enabled, this flag relaxes the server's CORS config to wildcard (`*`), allowing any origin (including arbitrary malicious websites) to invoke API jobs or trigger downloads on the local server. Since the server does not enforce other auth tokens, **keep this flag disabled (`0`) in production / untrusted network environments** to avoid CSRF-via-CORS attacks. Only enable it locally for custom extension testing on generic websites.


<!-- MEMORY-FLOW-OS:BEGIN -->
## Memory Flow OS — project continuity anchor

Conversation context is temporary; repository memory + Git are durable memory.
Start/resume from `docs/memory/00-control/MAP.md`, then `docs/memory/10-current/`, then follow only task-relevant branches.
For substantial work use: **LOCATE → RECONSTRUCT → CHANGE → VERIFY → RECORD → CONTINUE**.
Before rebuilding anything that seems missing, inspect current code, Git history, branches/tags, deleted paths, decisions, checkpoints, roadmaps, and diagrams.
Before substantive commits, close memory in `STATE.md` + `NEXT.md` and record ADR/checkpoint/evolution changes when warranted.
Do not depend on the human to remind you. Use the `memory-flow` skill automatically for startup/resume, architecture changes, commits, recovery, compaction, checkpoints, and long-horizon work.
<!-- MEMORY-FLOW-OS:END -->
