const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

// Normalize line endings: a Windows checkout (core.autocrlf=true) turns every
// "\n" into "\r\n", which breaks the "\n  }" body-isolation regexes and the
// fixed-length slice windows below (seen on a clean worktree of 3156f69).
const readSource = (relPath) =>
  fs.readFileSync(path.join(__dirname, relPath), 'utf8').replace(/\r\n/g, '\n');
const contentJs = readSource('../../extension/udemy-live-sync/content.js');
const panelCss = readSource('../../extension/udemy-live-sync/panel.css');

test('content script exposes a visible subtitle test control and body fallback', () => {
  assert.match(contentJs, /data-test-subtitle/);
  assert.match(contentJs, /data-subtitle-status/);
  assert.match(contentJs, /subtitlePreviewUntil/);
  assert.match(contentJs, /findActiveSubtitleCue/);
  assert.match(contentJs, /document\.body/);
  assert.match(contentJs, /forceSubtitlePreview/);
});

test('subtitle renderer can recover the Udemy video before giving up', () => {
  assert.match(contentJs, /activeSubtitleVideo/);
  assert.match(contentJs, /const video = activeSubtitleVideo\(\)/);
  assert.match(contentJs, /state\.video = video/);
});

test('subtitle renderer follows the synced local audio clock first', () => {
  assert.match(contentJs, /function subtitleClock/);
  assert.match(contentJs, /state\.audio/);
  assert.match(contentJs, /state\.audio\.currentTime/);
  assert.match(contentJs, /source: 'audio'/);
  assert.match(contentJs, /const clock = subtitleClock\(video\)/);
  assert.match(contentJs, /const subtitleTime = clock\.timeSeconds/);
});

test('content script exposes detailed live diagnostics for subtitle state', () => {
  assert.match(contentJs, /data-debug-log/);
  assert.match(contentJs, /function stateSnapshot/);
  assert.match(contentJs, /function debugLog/);
  assert.match(contentJs, /connect:start/);
  assert.match(contentJs, /manifest:received/);
  assert.match(contentJs, /render:waiting-manifest/);
  assert.match(contentJs, /stopSubtitleRendering/);
  assert.match(contentJs, /disconnect/);
});

test('content script auto reconnects when manifest state is missing but sync id is known', () => {
  assert.match(contentJs, /function scheduleAutoReconnect/);
  assert.match(contentJs, /function autoReconnectIfReady/);
  assert.match(contentJs, /auto-reconnect:scheduled/);
  assert.match(contentJs, /auto-reconnect:run/);
  assert.match(contentJs, /scheduleAutoReconnect\('render:waiting-manifest'\)/);
  assert.match(contentJs, /connect\(\{ source: 'auto-reconnect' \}\)/);
  assert.match(contentJs, /syncInputPresent/);
});

test('content script resolves live sync data from the current Udemy lecture URL', () => {
  assert.match(contentJs, /function currentLectureUrl/);
  assert.match(contentJs, /function resolveCurrentLecture/);
  assert.match(contentJs, /api\/live-sync\/resolve/);
  assert.match(contentJs, /encodeURIComponent\(currentLectureUrl\(\)\)/);
  assert.match(contentJs, /syncInput\.value = manifest\.sync_id/);
  assert.match(contentJs, /connect\(\{ source: 'resolver' \}\)/);
});

test('content script watches Udemy SPA lecture changes and stops stale audio', () => {
  assert.match(contentJs, /function watchLectureChange/);
  assert.match(contentJs, /lecture:changed/);
  assert.match(contentJs, /disconnect\('lecture-change', false\)/);
  assert.match(contentJs, /resolveCurrentLecture\('lecture-change'\)/);
  assert.match(contentJs, /Chua co ban dich audio\/sub cho video nay/);
});

test('lecture change clears the previous sync id before re-resolving', () => {
  // Bug: chuyên từ bài A sang bài B (YouTube SPA). resolve chỉ xoá syncInput
  // khi 404; gặp lỗi mạng/timeout (server bận TTS) thì ID bài A còn nguyên và
  // auto-reconnect phát lại bản lồng tiếng bài A trên trang bài B. watchLectureChange
  // phải tự xoá syncInput ngay khi đổi bài, TRƯỚC khi disconnect/resolve.
  const fnMatch = contentJs.match(/function watchLectureChange\(\) \{[\s\S]*?\n  \}/);
  assert.ok(fnMatch, 'watchLectureChange function body not found');
  const body = fnMatch[0];
  assert.match(body, /syncInput\.value = '';/);
  assert.match(body, /if \(previousLectureUrl\) \{[\s\S]*?syncInput\.value = '';[\s\S]*?disconnect\('lecture-change', false\);[\s\S]*?\}/);
});

test('content script resolves live sync data on YouTube watch pages', () => {
  assert.match(contentJs, /location\.hostname\.endsWith\('youtube\.com'\)/);
  assert.match(contentJs, /location\.pathname !== '\/watch'/);
  assert.match(contentJs, /new URLSearchParams\(location\.search\)\.get\('v'\)/);
});

test('content script builds a per-video storage key for YouTube', () => {
  assert.match(contentJs, /const videoId = new URLSearchParams\(location\.search\)\.get\('v'\)/);
});

test('extension manifest matches YouTube pages as well as Udemy', () => {
  const manifest = JSON.parse(
    fs.readFileSync(path.join(__dirname, '../../extension/udemy-live-sync/manifest.json'), 'utf8'),
  );
  assert.ok(manifest.host_permissions.includes('https://*.youtube.com/*'));
  assert.ok(manifest.content_scripts[0].matches.includes('https://*.youtube.com/*'));
});

test('content script resolves live sync data on Facebook pages', () => {
  assert.match(contentJs, /location\.hostname\.endsWith\('facebook\.com'\)/);
  assert.ok(contentJs.includes('location.pathname.match(/\\/(reel|videos)\\/(\\d+)/)'));
});

test('content script builds a per-video storage key for Facebook', () => {
  assert.match(contentJs, /fb:/);
});

test('extension manifest matches Facebook pages', () => {
  const manifest = JSON.parse(
    fs.readFileSync(path.join(__dirname, '../../extension/udemy-live-sync/manifest.json'), 'utf8'),
  );
  assert.ok(manifest.host_permissions.includes('https://*.facebook.com/*'));
  assert.ok(manifest.content_scripts[0].matches.includes('https://*.facebook.com/*'));
  assert.equal(manifest.version, '0.11.2');
});

test('content script gates playback readiness and requests prioritize on unready seek', () => {
  assert.match(contentJs, /function isTimeReady/);
  assert.match(contentJs, /segment\.ready/);
  assert.match(contentJs, /function requestPrioritize/);
  assert.match(contentJs, /\/prioritize/);
  assert.match(contentJs, /time_seconds: timeSeconds/);
  assert.match(contentJs, /function onPlaybackUnready/);
  assert.match(contentJs, /isTimeReady,/);
  assert.match(contentJs, /onUnready: onPlaybackUnready/);
});

test('content script never gates readiness on manifests that predate progressive delivery or already finished', () => {
  // Regression: a manifest saved before segments_total/segments_ready/ready
  // existed (or one that has since fully finished) must never be treated as
  // unready just because its segments lack a `ready` key — isTimeReady has
  // to short-circuit via isFullyStreamed before inspecting per-segment flags.
  const fnMatch = contentJs.match(/function isTimeReady\(timeSeconds\) \{[\s\S]*?\n  \}/);
  assert.ok(fnMatch, 'isTimeReady function body not found');
  const body = fnMatch[0];
  assert.match(body, /isFullyStreamed\(manifest\)/);
  // hasUnloadedAudio is false for such manifests (no newer file pending), so
  // this still returns before any per-segment flag is read.
  const returnTrueBeforeLoop = /if \(isAudioComplete\(manifest\) && !hasUnloadedAudio\(manifest\)\) return true;[\s\S]*for \(const \[index, segment\]/;
  assert.match(body, returnTrueBeforeLoop, 'isAudioComplete check must run before the per-segment ready check');
});

test('"complete" means every voiced cue is in the served audio, not just ready >= total', () => {
  // Regression (k6RMl, 2026-10-16): the server writes ready=27/27 while the
  // served file still holds 4 cues (the final export is not written yet). A
  // connect in that window used the ready count alone: no streaming poll was
  // started and isTimeReady let playback run — the rest of the lecture stayed
  // silent until the page was reloaded.
  const helper = contentJs.match(/function isAudioComplete\(manifest\) \{[\s\S]*?\n  \}/);
  assert.ok(helper, 'isAudioComplete function body not found');
  assert.match(helper[0], /isFullyStreamed\(manifest\) && !hasPendingAudioExport\(manifest\)/);

  const connect = contentJs.match(/async function connect\(options = \{\}\) \{[\s\S]*?\n  \}/);
  assert.ok(connect, 'connect function body not found');
  assert.match(connect[0], /if \(!isAudioComplete\(manifest\)\) \{\s*startStreamingPoll\(\);/);
  assert.doesNotMatch(connect[0], /if \(!isFullyStreamed\(manifest\)\)/);
});

test('isTimeReady waits for voiced cues whose audio is not in the served file yet', () => {
  // Regression for the streaming-frontier gap: manifests flip `ready` the
  // moment TTS finishes, but the audio file is only re-exported every
  // EXPORT_EVERY_N cues / 25s — gating on `ready` alone let playback run
  // into cues whose sound wasn't in the downloaded blob (subs without
  // voice). The gate must also block on voiced && in_audio === false,
  // while manifests without the new fields keep the old behavior.
  const fnMatch = contentJs.match(/function isTimeReady\(timeSeconds\) \{[\s\S]*?\n  \}/);
  assert.ok(fnMatch, 'isTimeReady function body not found');
  const body = fnMatch[0];
  assert.match(body, /segment\.voiced && segment\.in_audio === false/);
});

test('streaming poll reloads on in_audio growth and only stops once every voiced cue is exported', () => {
  const fnMatch = contentJs.match(/function startStreamingPoll\(\) \{[\s\S]*?\n  \}/);
  assert.ok(fnMatch, 'startStreamingPoll function body not found');
  const body = fnMatch[0];
  assert.match(body, /countInAudio/);
  assert.match(body, /nextInAudio > priorInAudio/);
  assert.match(body, /isFullyStreamed\(fresh\) && !hasPendingAudioExport\(fresh\)/);
});

test('streaming poll re-resolves the lecture when a manifest stops being written (zombie job)', () => {
  // A cancelled/crashed job never writes its manifest again — created_at
  // freezes. The poll must detect that and re-resolve so the server ranking
  // can hand back a live job or a complete build instead of pause-gating
  // the video forever on a manifest stuck below segments_total.
  const fnMatch = contentJs.match(/function startStreamingPoll\(\) \{[\s\S]*?\n  \}/);
  assert.ok(fnMatch, 'startStreamingPoll function body not found');
  const body = fnMatch[0];
  assert.match(body, /fresh\.created_at === priorCreatedAt/);
  assert.match(body, /resolveCurrentLecture\('stale-manifest'\)/);
});

test('delivery reads (resolve/manifest/audio) route through the sidecar with main-port fallback', () => {
  // The main server's event loop stalls for seconds-to-a-minute per request
  // while TTS saturates its process — delivery reads must prefer the
  // read-only sidecar process and gracefully fall back to the main port
  // when the sidecar is absent (older server / disabled / port taken).
  assert.match(contentJs, /function sidecarBaseUrl/);
  assert.match(contentJs, /function deliveryFetch/);
  assert.match(contentJs, /\/healthz/);
  const deliveryCalls = contentJs.match(/deliveryFetch\(/g) || [];
  assert.ok(deliveryCalls.length >= 4, `expected resolve+connect+poll+audio to use deliveryFetch, found ${deliveryCalls.length}`);
  // Fallback path must still exist inside deliveryFetch.
  const fnMatch = contentJs.match(/async function deliveryFetch\(path, init\) \{[\s\S]*?\n  \}/);
  assert.ok(fnMatch, 'deliveryFetch body not found');
  assert.match(fnMatch[0], /localBaseUrl\(\)/);
});

test('extension manifest version bumped for sidecar routing', () => {
  const manifest = JSON.parse(
    fs.readFileSync(path.join(__dirname, '../../extension/udemy-live-sync/manifest.json'), 'utf8'),
  );
  assert.equal(manifest.version, '0.11.2');
});

test('resolver 404 backoff is short enough to pick up a just-started job', () => {
  assert.match(contentJs, /lectureResolve404Until = Date\.now\(\) \+ 5000/);
  assert.doesNotMatch(contentJs, /lectureResolve404Until = Date\.now\(\) \+ 15000/);
  assert.doesNotMatch(contentJs, /lectureResolve404Until = Date\.now\(\) \+ 60000/);
});

test('delivery reads carry a first-byte timeout so a stalled main server cannot wedge the resolver', () => {
  // Regression: deliveryFetch had NO timeout — a resolve routed at the
  // TTS-stalled main server hung for up to a minute while holding
  // state.resolvingLecture, so every other resolve trigger skip-busy'd and
  // the extension looked dead exactly while a job was rendering.
  assert.match(contentJs, /async function fetchFirstByte/);
  assert.match(contentJs, /DELIVERY_SIDECAR_TIMEOUT_MS = 3000/);
  assert.match(contentJs, /DELIVERY_MAIN_TIMEOUT_MS = 12000/);
  const fnMatch = contentJs.match(/async function deliveryFetch\(path, init\) \{[\s\S]*?\n  \}/);
  assert.ok(fnMatch, 'deliveryFetch body not found');
  assert.match(fnMatch[0], /fetchFirstByte/);
  assert.doesNotMatch(fnMatch[0], /await fetch\(/);
});

test('a dead sidecar probe result expires quickly so the sidecar is re-adopted after server restarts', () => {
  assert.match(contentJs, /SIDECAR_PROBE_ALIVE_TTL_MS = 30000/);
  assert.match(contentJs, /SIDECAR_PROBE_DEAD_TTL_MS = 5000/);
});

test('reloadAudioSource never decides play/pause itself (that belongs to the controller)', () => {
  // Regression: reloadAudioSource used to read audio.paused to decide whether
  // to call audio.play() — but the readiness guard itself sets audio.paused,
  // so that check always read "not playing" and playback never auto-resumed
  // after an unready segment finished. Resuming must be owned solely by the
  // controller's correctDrift() tick now.
  const fnMatch = contentJs.match(/function reloadAudioSource\(\) \{[\s\S]*?\n  \}/);
  assert.ok(fnMatch, 'reloadAudioSource function body not found');
  const body = fnMatch[0];
  assert.doesNotMatch(body, /wasPlaying/);
  assert.doesNotMatch(body, /\.play\(\)/);
});

test('content script polls the manifest and reloads audio while streaming is incomplete', () => {
  assert.match(contentJs, /function isFullyStreamed/);
  assert.match(contentJs, /function startStreamingPoll/);
  assert.match(contentJs, /function stopStreamingPoll/);
  assert.match(contentJs, /function reloadAudioSource/);
  assert.match(contentJs, /segments_ready/);
  assert.match(contentJs, /segments_total/);
  assert.match(contentJs, /stopStreamingPoll\(\);/);
});

test('content script renders a three-state segment readiness timeline', () => {
  assert.match(contentJs, /data-readiness/);
  assert.match(contentJs, /data-readiness-bar/);
  assert.match(contentJs, /function renderReadinessTimeline/);
  assert.match(contentJs, /function segmentReadinessState/);
  assert.match(contentJs, /segments_processing/);
  assert.match(contentJs, /state-ready/);
  assert.match(contentJs, /state-processing/);
  assert.match(contentJs, /state-pending/);

  assert.match(panelCss, /\.udemy-live-sync-readiness/);
  assert.match(panelCss, /\.udemy-live-sync-readiness-segment\.state-ready/);
  assert.match(panelCss, /\.udemy-live-sync-readiness-segment\.state-processing/);
  assert.match(panelCss, /\.udemy-live-sync-readiness-segment\.state-pending/);
});

test('content script runs learning quiz prompts during playback', () => {
  assert.match(contentJs, /data-learning-enabled/);
  assert.match(contentJs, /data-learning-status/);
  assert.match(contentJs, /data-quiz-overlay/);
  assert.match(contentJs, /function loadQuizPlan/);
  assert.match(contentJs, /\/quiz-plan/);
  assert.match(contentJs, /function maybeShowQuizQuestion/);
  assert.match(contentJs, /video\.pause\(\)/);
  assert.match(contentJs, /function submitQuizAnswer/);
  assert.match(contentJs, /\/quiz\/answer/);
  assert.match(contentJs, /rewind_to_seconds/);
  assert.match(contentJs, /video\.currentTime = Number\(result\.rewind_to_seconds\)/);
  assert.match(contentJs, /function completeQuizIfNeeded/);
  assert.match(contentJs, /\/quiz\/complete/);

  assert.match(panelCss, /\.udemy-live-sync-quiz-overlay/);
  assert.match(panelCss, /\.udemy-live-sync-quiz-card/);
  assert.match(panelCss, /\.udemy-live-sync-quiz-choice/);
});

test('learning quiz is opt-in: off by default and old auto-saved "on" is ignored', () => {
  // Quiz pauses video + dub every ~3 min; default-on made a ready dub look broken.
  assert.match(contentJs, /<input type="checkbox" data-learning-enabled>/);
  assert.doesNotMatch(contentJs, /data-learning-enabled checked/);
  assert.match(contentJs, /learning: \{ enabled: learningInput\.checked, optIn: true \}/);
  assert.match(contentJs, /learningInput\.checked = data\.learning\.optIn === true && data\.learning\.enabled === true;/);
});

test('content script panel can be dragged, minimized, and persisted', () => {
  assert.match(contentJs, /PANEL_STATE_KEY/);
  assert.match(contentJs, /data-panel-drag-handle/);
  assert.match(contentJs, /data-panel-body/);
  assert.match(contentJs, /data-minimize/);
  assert.match(contentJs, /function initPanelDrag/);
  assert.match(contentJs, /pointerdown/);
  assert.match(contentJs, /pointermove/);
  assert.match(contentJs, /function setPanelCollapsed/);
  assert.match(contentJs, /function savePanelUiState/);
});

test('extension manifest matches Tier-1 and generic domains', () => {
  const manifest = JSON.parse(
    fs.readFileSync(path.join(__dirname, '../../extension/udemy-live-sync/manifest.json'), 'utf8'),
  );
  const expected = [
    'https://*.x.com/*',
    'https://*.twitter.com/*',
    'https://*.instagram.com/*',
    'https://*.linkedin.com/*',
    'https://*.coursera.org/*',
    'https://*.deeplearning.ai/*',
  ];
  expected.forEach((domain) => {
    assert.ok(manifest.host_permissions.includes(domain), `Manifest host_permissions missing: ${domain}`);
    assert.ok(manifest.content_scripts[0].matches.includes(domain), `Manifest content matches missing: ${domain}`);
  });
});

test('content script MATCHER_TABLE supports all 8 profiles', () => {
  assert.match(contentJs, /name:\s*'youtube'/);
  assert.match(contentJs, /name:\s*'udemy'/);
  assert.match(contentJs, /name:\s*'facebook'/);
  assert.match(contentJs, /name:\s*'twitter'/);
  assert.match(contentJs, /name:\s*'instagram'/);
  assert.match(contentJs, /name:\s*'linkedin'/);
  assert.match(contentJs, /name:\s*'coursera'/);
  assert.match(contentJs, /name:\s*'generic'/);
});

test('coursera matcher only activates on lecture pages and builds id matching app/sources.py', () => {
  // Trang gioi thieu khoa hoc (/learn/<course>, khong co /lecture/<id>) khong
  // co video de dong bo — chi active dung dang URL bai giang, giong udemy/linkedin.
  const start = contentJs.indexOf("name: 'coursera'");
  const end = contentJs.indexOf("name: 'generic'");
  assert.ok(start > -1 && end > start, 'coursera matcher block not found');
  const courseraBlock = contentJs.slice(start, end);

  assert.match(courseraBlock, /prefix:\s*'cs'/);
  assert.match(courseraBlock, /coursera\.org/);
  // extractId phai ghep course_slug + item_id giong extract_coursera_id phia server.
  assert.match(courseraBlock, /\$\{match\[1\]\}_\$\{match\[2\]\}/);
  // normalizeUrl phai tra ve rong khi khong phai dang /learn/<course>/lecture/<id>.
  assert.match(courseraBlock, /return '';/);
});

test('content script builds a per-video storage key for Coursera', () => {
  assert.match(contentJs, /cs:/);
});


test('youtube matcher recognizes Shorts pages (/shorts/<id>), not just /watch', () => {
  // Regression: extractId/normalizeUrl only checked ?v= and /watch, so
  // currentLectureUrl() returned '' on every Shorts page — the resolver
  // never even attempted to contact the server (looked like "can't find
  // subs" but the extension never asked), 2026-08-12.
  const start = contentJs.indexOf("name: 'youtube'");
  const end = contentJs.indexOf("name: 'udemy'");
  assert.ok(start > -1 && end > start, 'youtube matcher block not found');
  const youtubeBlock = contentJs.slice(start, end);
  assert.match(youtubeBlock, /\/shorts\//);
  // normalizeUrl must fold a Shorts id back into the canonical /watch?v=
  // form the server already keys everything on.
  assert.match(youtubeBlock, /\/watch\/\?v=\$\{encodeURIComponent\(shortsMatch\[1\]\)\}/);
});

test('linkedin matcher supports LinkedIn Learning lesson pages', () => {
  const start = contentJs.indexOf("name: 'linkedin'");
  const end = contentJs.indexOf("name: 'generic'");
  assert.ok(start > -1 && end > start, 'linkedin matcher block not found');
  const linkedinBlock = contentJs.slice(start, end);
  // extractId + normalizeUrl phai nhan dien duong dan /learning/<course>/<lesson>
  assert.ok(
    linkedinBlock.includes('/learning/'),
    'linkedin matcher must handle LinkedIn Learning /learning/ paths',
  );
  // normalizeUrl phai bo query (autoSkip/resume/u...) de khop normalize_lecture_url phia server
  assert.match(linkedinBlock, /loc\.origin.*loc\.pathname/);
});

test('findVideo pierces shadow DOM via collectVideos (LinkedIn Learning player)', () => {
  // Player LinkedIn Learning boc <video> trong web component; querySelectorAll
  // thuong khong xuyen shadow root nen phai dung api.collectVideos(document).
  assert.match(contentJs, /api\.collectVideos\(document\)/);
});

test('connect retries when video not ready yet regardless of source (lazy LinkedIn player)', () => {
  const noVideoIdx = contentJs.indexOf("debugLog('connect:no-video'");
  assert.ok(noVideoIdx > -1, 'no-video branch not found');
  // Ngay sau nhanh no-video phai luon len lich reconnect, khong con gate
  // "if (source === 'auto-reconnect')" — player LinkedIn mount video tre.
  const afterNoVideo = contentJs.slice(noVideoIdx, noVideoIdx + 500);
  assert.match(afterNoVideo, /scheduleAutoReconnect\(`connect:no-video/);
  assert.doesNotMatch(afterNoVideo, /if \(source === 'auto-reconnect'\)/);
});

test('linkedin matcher strips numeric lecture id suffix (URL-variant unification)', () => {
  const start = contentJs.indexOf("name: 'linkedin'");
  const end = contentJs.indexOf("name: 'generic'");
  const linkedinBlock = contentJs.slice(start, end);
  // Phai co regex bo duoi -<>=6 chu so de dang /lesson va /lesson-33802895
  // tro ve cung id/URL, khop voi app/sources.py phia server.
  assert.ok(
    linkedinBlock.includes(String.raw`-\d{6,}`),
    'linkedin matcher must strip a trailing -<6+ digit> lecture id',
  );
  // Ap dung o CA extractId lan normalizeUrl (id va URL gui di deu thong nhat)
  const occurrences = linkedinBlock.split(String.raw`-\d{6,}`).length - 1;
  assert.ok(occurrences >= 2, 'strip must apply in both extractId and normalizeUrl');
});

// ─────────────────────────────────────────────────────────────────────────
// Panel bài trình bày (presentation_plan trong manifest live-sync)
// ─────────────────────────────────────────────────────────────────────────

test('content script wires the floating slides panel', () => {
  assert.match(contentJs, /udemy-live-sync-slides-panel/);
  assert.match(contentJs, /data-show-slides/);
  assert.match(contentJs, /presentation_plan/);
  assert.match(contentJs, /findActiveSlide/);
  assert.match(contentJs, /renderSlidesPanel/);
  assert.match(contentJs, /positionSlidesPanel/);
  assert.match(contentJs, /updateSlidesToggleAvailability/);
});

test('slides panel reuses the subtitle clock instead of its own timer', () => {
  // Panel vẽ trong renderSubtitle tick, dùng chính clock.timeSeconds của
  // subtitleClock(video) — không tạo đồng hồ/interval riêng.
  assert.match(contentJs, /renderSlidesPanel\(video, clock\.timeSeconds \* 1000\)/);
  const slidesIntervalOwn = contentJs.match(/setInterval\([^)]*renderSlidesPanel/);
  assert.equal(slidesIntervalOwn, null, 'slides panel must not own a separate interval');
});

test('slides panel survives fullscreen via the same subtitleHost reparenting', () => {
  const fn = contentJs.match(/function ensureSlidesPanel\(video\) \{[\s\S]*?\n  \}/);
  assert.ok(fn, 'ensureSlidesPanel not found');
  assert.match(fn[0], /subtitleHost\(video\)/);
});

test('slides panel late-plan grace fetch exists and is cleaned up on disconnect', () => {
  assert.match(contentJs, /schedulePresentationPlanGraceFetch/);
  const disconnectFn = contentJs.match(/function disconnect\(reason[\s\S]*?\n  \}/);
  assert.ok(disconnectFn, 'disconnect not found');
  assert.match(disconnectFn[0], /presentationGraceTimer/);
  assert.match(disconnectFn[0], /slidesPanel/);
});

test('panel.css layers the slides panel under subtitles and quiz', () => {
  assert.match(panelCss, /\.udemy-live-sync-slides-panel/);
  assert.match(panelCss, /2147483644/);
  assert.match(panelCss, /\.udemy-live-sync-slides-bullet\.active/);
});

test('content script stops retrying once the extension context is invalidated', () => {
  // Hoi quy that (log 09:49): sau khi Reload extension ma khong F5 tab, content
  // script cu thanh "mo coi" — fetch van 200 (resolve/manifest OK) nhung moi
  // chrome.* nem "Extension context invalidated". Truoc day connect:error ->
  // disconnect -> idle-watch resolve lai sau 2s -> lap vo tan, moi vong tao
  // them 1 blob URL. Phai dung han va bao nguoi dung tai lai trang.
  assert.match(contentJs, /function isContextInvalidated/);
  assert.match(contentJs, /function markContextDead/);
  assert.match(contentJs, /contextDead: false/);
  assert.match(contentJs, /Extension context invalidated/);

  // Vong lap idle-watch va watchLectureChange deu phai bi chan.
  const guards = contentJs.match(/if \(state\.contextDead\) return;/g) || [];
  assert.ok(guards.length >= 3, `can it nhat 3 guard contextDead, thay ${guards.length}`);

  // Nhanh loi cua connect phai thoat SOM, khong roi xuong scheduleAutoReconnect.
  const catchBlock = contentJs.match(/debugLog\('connect:error'[\s\S]*?\n    \} finally \{/);
  assert.ok(catchBlock, 'khong tim thay nhanh catch cua connect');
  const idxMark = catchBlock[0].indexOf('markContextDead()');
  const idxRetry = catchBlock[0].indexOf('scheduleAutoReconnect');
  assert.ok(idxMark > -1 && idxMark < idxRetry, 'markContextDead phai chan truoc khi thu lai');
});

test('lecture resolver backs off on network errors, not just on 404', () => {
  // Hoi quy that (log 11:33, tab Coursera): origin coursera.org chua nam trong
  // CORS cua server nen moi fetch reject "Failed to fetch". Backoff cu chi ap
  // cho 404, nen vong idle-watch 2s ban lai vo han — hon 1000 dong log trong
  // mot phut. Loi mang phai co backoff rieng, tang dan va co tran.
  assert.match(contentJs, /lectureResolveErrorUntil: 0,/);
  assert.match(contentJs, /lectureResolveErrorStreak: 0,/);
  assert.match(contentJs, /resolver:skip-error-backoff/);

  const resolver = contentJs.match(
    /async function resolveCurrentLecture\([\s\S]*?\n  \}/,
  );
  assert.ok(resolver, 'khong tim thay resolveCurrentLecture');
  const body = resolver[0];

  // Guard phai dung TRUOC khi bat dau fetch.
  const idxGuard = body.indexOf('state.lectureResolveErrorUntil)');
  const idxFetch = body.indexOf('deliveryFetch(');
  assert.ok(idxGuard > -1 && idxGuard < idxFetch, 'guard backoff phai chan truoc fetch');

  // Tang dan va co tran 30s.
  assert.match(body, /Math\.min\(5000 \* Math\.pow\(2, state\.lectureResolveErrorStreak - 1\), 30000\)/);

  // Reset ngay khi server tra loi lai — ca nhanh 404 lan nhanh thanh cong.
  const resets = body.match(/state\.lectureResolveErrorStreak = 0;/g) || [];
  assert.ok(resets.length >= 2, `can reset streak o ca 2 nhanh, thay ${resets.length}`);
});

test('streaming poll fetches audio only when the server has a NEW file, not on every ready tick', () => {
  // Stutter before 100%: every ~5s poll saw segments_ready grow and re-downloaded
  // + restarted the (unchanged) audio file mid-word.
  const pollMatch = contentJs.match(/function startStreamingPoll\(\) \{[\s\S]*?\n  \}/);
  assert.ok(pollMatch, 'startStreamingPoll function body not found');
  assert.match(pollMatch[0], /if \(hasUnloadedAudio\(fresh\)\) \{\n\s*reloadAudioSource\(\);/);
  const reloadMatch = contentJs.match(/async function reloadAudioSource\(\) \{[\s\S]*?\n  \}/);
  assert.ok(reloadMatch, 'reloadAudioSource function body not found');
  assert.match(reloadMatch[0], /state\.loadedAudio\.filename === filename\) return;/);
});

test('audio swap waits for a silent moment, resumes at the video clock, and leaves play/pause to the controller', () => {
  const swapMatch = contentJs.match(/function tryAudioSwap\(\) \{[\s\S]*?\n  \}/);
  assert.ok(swapMatch, 'tryAudioSwap function body not found');
  const body = swapMatch[0];
  assert.match(body, /api\.shouldSwapAudioNow\(/);
  assert.match(body, /audio\.currentTime = state\.controller\.targetTime\(\);/);
  assert.match(body, /state\.controller\.correctDrift\(\);/);
  assert.doesNotMatch(body, /\.play\(\)/);
  assert.doesNotMatch(body, /resumeAt/);
});

test('readiness gate uses the cues of the audio file actually loaded, not the newest manifest', () => {
  const fnMatch = contentJs.match(/function isTimeReady\(timeSeconds\) \{[\s\S]*?\n  \}/);
  assert.ok(fnMatch, 'isTimeReady function body not found');
  assert.match(fnMatch[0], /segment\.voiced && !loadedAudioHas\(index, segment\)/);
  assert.match(contentJs, /state\.loadedAudio = \{ filename: manifest\.audio_filename \|\| '', inAudio: inAudioSet\(manifest\) \};/);
});

test('deeplearning_ai matcher only activates on lesson pages and builds id matching app/deeplearning_ai.py', () => {
  const contentJs = fs.readFileSync(path.join(__dirname, '../../extension/udemy-live-sync/content.js'), 'utf8');
  const start = contentJs.indexOf("name: 'deeplearning_ai'");
  const end = contentJs.indexOf("name: 'generic'");
  assert.ok(start > -1 && end > start, 'deeplearning_ai matcher block not found');
  const block = contentJs.slice(start, end);
  assert.match(block, /prefix:\s*'dl'/);
  assert.match(block, /hosts:\s*\['deeplearning\.ai'\]/);
  assert.match(block, /\$\{match\[1\]\}_\$\{match\[2\]\}/);
  assert.match(block, /if \(!match\) return '';/);
});
