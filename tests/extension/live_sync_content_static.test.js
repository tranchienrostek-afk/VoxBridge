const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const contentJs = fs.readFileSync(
  path.join(__dirname, '../../extension/udemy-live-sync/content.js'),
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
