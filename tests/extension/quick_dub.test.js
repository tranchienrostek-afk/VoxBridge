const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const quickDub = require('../../extension/udemy-live-sync/quick-dub.js');

const EXT_DIR = path.join(__dirname, '../../extension/udemy-live-sync');
const background = fs.readFileSync(path.join(EXT_DIR, 'background.js'), 'utf8');
const manifest = JSON.parse(fs.readFileSync(path.join(EXT_DIR, 'manifest.json'), 'utf8'));

test('only http(s) pages outside the local server are dubbable', () => {
  assert.equal(quickDub.isDubbableUrl('https://www.youtube.com/watch?v=abc'), true);
  assert.equal(quickDub.isDubbableUrl('https://example.org/video'), true);
  assert.equal(quickDub.isDubbableUrl('chrome://extensions'), false);
  assert.equal(quickDub.isDubbableUrl('http://127.0.0.1:8899/'), false);
  assert.equal(quickDub.isDubbableUrl('not a url'), false);
});

test('cookies are only sent for login-gated platforms', () => {
  assert.equal(quickDub.needsCookies('https://fpt.udemy.com/course/x/learn/lecture/1'), true);
  assert.equal(quickDub.needsCookies('https://www.linkedin.com/learning/a/b'), true);
  assert.equal(quickDub.needsCookies('https://www.youtube.com/watch?v=abc'), false);
  assert.equal(quickDub.needsCookies('https://notudemy.com/x'), false);
});

test('server base falls back to default port on bad input', () => {
  assert.equal(quickDub.serverBase(8899), 'http://127.0.0.1:8899');
  assert.equal(quickDub.serverBase('9000'), 'http://127.0.0.1:9000');
  assert.equal(quickDub.serverBase('abc'), 'http://127.0.0.1:8899');
  assert.equal(quickDub.serverBase(70000), 'http://127.0.0.1:8899');
});

test('badge shows progress, done and error states', () => {
  assert.equal(quickDub.badgeForJob({ status: 'dubbing', progress: 42.4 }).text, '42%');
  assert.equal(quickDub.badgeForJob({ status: 'merging', progress: 100 }).text, '99%');
  assert.equal(quickDub.badgeForJob({ status: 'done' }).text, 'Xong');
  assert.equal(quickDub.badgeForJob({ status: 'error' }).text, '!');
});

test('result url encodes the output filename', () => {
  assert.equal(
    quickDub.resultUrl('http://127.0.0.1:8899', { output_file: 'bài 1_vi.mp4' }),
    'http://127.0.0.1:8899/api/downloads/b%C3%A0i%201_vi.mp4',
  );
  assert.equal(quickDub.resultUrl('http://127.0.0.1:8899', {}), '');
});

test('error detail reads both FastAPI error shapes', () => {
  assert.equal(quickDub.errorDetail({ detail: 'Không có cookies' }, 400), 'Không có cookies');
  assert.equal(quickDub.errorDetail({ detail: [{ msg: 'field required' }] }, 422), 'field required');
  assert.equal(quickDub.errorDetail(null, 500), 'Server trả lỗi 500.');
});

test('popup button, shortcut and context menu all start a quick dub', () => {
  assert.match(background, /importScripts\('quick-dub\.js', 'local-fetch\.js', 'viewer-prefs\.js'\)/);
  assert.match(background, /message\.type === 'quick-dub:start'[\s\S]*?startQuickDub\(message\.tabId, message\.url, \{ fromPopup: true \}\)/);
  assert.match(background, /command !== START_COMMAND/);
  assert.match(background, /\/api\/quick-dub/);
  assert.match(background, /voice_gender: prefs\.voiceGender/);
});

test('live sync on an unknown site injects the panel with its helper scripts first', () => {
  assert.match(background, /PANEL_FILES = \['sync-controller\.js', 'local-fetch\.js', 'viewer-prefs\.js', 'content\.js'\]/);
  assert.match(background, /if \(await ensurePanel\(tabId\)\)/);
  assert.deepEqual(
    manifest.content_scripts[0].js,
    ['sync-controller.js', 'local-fetch.js', 'viewer-prefs.js', 'content.js'],
  );
});

test('popup html loads its helpers before popup.js', () => {
  const popup = fs.readFileSync(path.join(EXT_DIR, 'popup.html'), 'utf8');
  const order = ['viewer-prefs.js', 'quick-dub.js', 'popup.js'].map((f) => popup.indexOf(`src="${f}"`));
  assert.ok(order.every((i) => i > 0), 'missing popup script');
  assert.deepEqual([...order].sort((a, b) => a - b), order);
  assert.equal(manifest.action.default_popup, 'popup.html');
});

test('manifest grants what the quick dub flow needs', () => {
  for (const perm of ['notifications', 'alarms', 'contextMenus', 'cookies', 'storage']) {
    assert.ok(manifest.permissions.includes(perm), `missing permission ${perm}`);
  }
  assert.ok(manifest.commands && manifest.commands['quick-dub-start'], 'missing keyboard shortcut');
  assert.ok(manifest.icons && manifest.icons['128'], 'missing icon');
});

test('popup wording follows the job state', () => {
  assert.equal(quickDub.describeJob(null).buttonLabel, 'Lồng tiếng');
  const busy = quickDub.describeJob({ status: 'translating', progress: 57.6, output_mode: 'live_sync', eta_label: '2 phút' });
  assert.equal(busy.busy, true);
  assert.equal(busy.progress, 58);
  assert.equal(busy.eta, '2 phút');
  assert.match(busy.text, /Đang dịch sang tiếng Việt/);
  assert.match(busy.text, /khoảng 1 phút/);
  const speaking = quickDub.describeJob({ status: 'translating', progress: 62, output_mode: 'live_sync' });
  assert.match(speaking.text, /Đã có tiếng Việt ở phần đầu/);
  assert.equal(speaking.busy, true);
  const done = quickDub.describeJob({ status: 'done', output_mode: 'live_sync' });
  assert.equal(done.tone, 'done');
  assert.equal(done.buttonLabel, 'Phát lại tiếng Việt');
  const failed = quickDub.describeJob({ status: 'error', error: 'Không tải được video' });
  assert.equal(failed.tone, 'error');
  assert.match(failed.text, /Không tải được video/);
  assert.equal(failed.buttonLabel, 'Thử lại');
});

const contentJs = fs.readFileSync(path.join(EXT_DIR, 'content.js'), 'utf8');

test('content script routes local-server requests through the background', () => {
  assert.match(contentJs, /const fetch = localFetchApi && globalThis\.chrome && chrome\.runtime\s*\?\s*localFetchApi\.createLocalFetch\(chrome\.runtime, nativeFetch\)/);
  // Khai bao phai dung truoc moi loi goi fetch() trong file.
  const declaredAt = contentJs.indexOf('const fetch = ');
  const firstCall = contentJs.search(/[^.\w]fetch\(/);
  assert.ok(declaredAt > 0 && declaredAt < firstCall, 'fetch shadow must come before any fetch() call');
});

test('content script renders bilingual lines and follows popup prefs live', () => {
  assert.match(contentJs, /renderSubtitleLines\(overlay, cueSegment, activeText\)/);
  assert.doesNotMatch(contentJs, /overlay\.textContent = activeText/);
  assert.match(contentJs, /changes\[VIEWER_PREFS_KEY\][\s\S]*?applyViewerPrefs\(changes\[VIEWER_PREFS_KEY\]\.newValue\)/);
  assert.match(contentJs, /audio\.volume = state\.viewerPrefs\.dubVolume/);
});

test('content script answers the background ping and quick-dub start exactly once', () => {
  assert.equal((contentJs.match(/function onQuickDubStarted\(/g) || []).length, 1);
  assert.match(contentJs, /message\.type === 'live-sync:ping'\) sendResponse\(\{ ok: true \}\)/);
});

test('subtitle css reads popup variables despite !important rules', () => {
  const css = fs.readFileSync(path.join(EXT_DIR, 'panel.css'), 'utf8');
  for (const v of ['--lsv-bg', '--lsv-color', '--lsv-font', '--lsv-weight']) {
    assert.ok(css.includes(`var(${v}`), `panel.css missing ${v}`);
  }
});

test('proxy allowlist is the main port plus the sidecar port', () => {
  assert.deepEqual(quickDub.allowedServerPorts(8899), [8899, 8898]);
  assert.deepEqual(quickDub.allowedServerPorts('junk'), [8899, 8898]);
  assert.match(background, /LF\.serveLocalFetchPort\(port, fetch, isDubbingServerUrl\)/);
});
