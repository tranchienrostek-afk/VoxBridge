const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const contentJs = fs.readFileSync(
  path.join(__dirname, '../../extension/udemy-live-sync/content.js'),
  'utf8',
);
const panelCss = fs.readFileSync(
  path.join(__dirname, '../../extension/udemy-live-sync/panel.css'),
  'utf8',
);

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
  const returnTrueBeforeLoop = /if \(isFullyStreamed\(manifest\)\) return true;[\s\S]*for \(const segment/;
  assert.match(body, returnTrueBeforeLoop, 'isFullyStreamed check must run before the per-segment ready check');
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
