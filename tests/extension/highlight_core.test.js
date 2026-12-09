const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const Core = require('../../extension/udemy-live-sync/highlight-core.js');

const EXT = path.join(__dirname, '../../extension/udemy-live-sync');
const sections = [
  { index: 0, start: 0, end: 40 },
  { index: 1, start: 40.5, end: 90 },
  { index: 2, start: 91, end: 140 },
];

test('sectionForTime matches server rule (gap -> previous section)', () => {
  assert.equal(Core.sectionForTime(sections, 45), 1);
  assert.equal(Core.sectionForTime(sections, 40.2), 0);
  assert.equal(Core.sectionForTime(sections, 500), 2);
  assert.equal(Core.sectionForTime(sections, -3), null);
});

test('addStar dedups near-identical times, sorts, and never mutates input', () => {
  const start = [10];
  const next = Core.addStar(start, 60.04);
  assert.deepEqual(start, [10]);
  assert.deepEqual(next, [10, 60]);
  assert.deepEqual(Core.addStar(next, 60.5), [10, 60.5]);
  assert.deepEqual(Core.addStar(next, NaN), next);
});

test('starredSections and toggle produce sorted unique indices', () => {
  assert.deepEqual(Core.starredSections(sections, [100, 5, 7, 45]), [0, 1, 2]);
  assert.deepEqual(Core.toggle([2, 0], 1), [0, 1, 2]);
  assert.deepEqual(Core.toggle([0, 1], 1), [0]);
});

test('summarize labels count and total length', () => {
  assert.equal(Core.summarize(sections, []).label, 'Chưa chọn đoạn nào');
  const info = Core.summarize(sections, [0, 2]);
  assert.equal(info.count, 2);
  assert.equal(info.label, '2 đoạn · 1:29');
});

test('isDubComplete and describeJob', () => {
  assert.equal(Core.isDubComplete(null), false);
  assert.equal(Core.isDubComplete({ sync_id: 'x', segments_total: 5, segments_ready: 4 }), false);
  assert.equal(Core.isDubComplete({ sync_id: 'x', segments_total: 5, segments_ready: 5 }), true);
  assert.equal(Core.isDubComplete({ sync_id: 'x' }), true);
  assert.equal(Core.describeJob({ status: 'running', message: 'a' }).busy, true);
  assert.equal(Core.describeJob({ status: 'done' }).done, true);
  assert.equal(Core.describeJob({ status: 'awaiting_claude', prompt: 'p' }).prompt, 'p');
  assert.match(Core.describeJob({ status: 'error', message: 'x' }).text, /^❌/);
});

test('formatTime handles hours', () => {
  assert.equal(Core.formatTime(65), '1:05');
  assert.equal(Core.formatTime(3725), '1:02:05');
});

test('panel never uses innerHTML for server text and core loads before panel', () => {
  const panel = fs.readFileSync(path.join(EXT, 'highlight-panel.js'), 'utf8');
  assert.ok(!panel.includes('innerHTML'), 'preview text comes from the server; use textContent only');
  const manifest = JSON.parse(fs.readFileSync(path.join(EXT, 'manifest.json'), 'utf8'));
  const js = manifest.content_scripts[0].js;
  assert.ok(js.indexOf('content.js') < js.indexOf('highlight-core.js'));
  assert.ok(js.indexOf('highlight-core.js') < js.indexOf('highlight-panel.js'));
  const content = fs.readFileSync(path.join(EXT, 'content.js'), 'utf8');
  assert.ok(content.includes('globalThis.UdemyLiveSyncBridge'));
});

test('addStarsFrom keeps stars clicked while saved ones were loading', () => {
  assert.deepEqual(Core.addStarsFrom([10, 30], [50]), [10, 30, 50]);
  assert.deepEqual(Core.addStarsFrom(null, [5]), [5]);
  assert.deepEqual(Core.addStarsFrom(['x', 7], []), [7]);
});

test('panel resets per-lecture state synchronously and tears down when orphaned', () => {
  const panel = fs.readFileSync(path.join(EXT, 'highlight-panel.js'), 'utf8');
  assert.match(panel, /function switchLecture[\s\S]*?ui\.selected = \[\];[\s\S]*?ui\.stars = \[\];/);
  assert.match(panel, /if \(!contextAlive\(\)\) \{\s*teardown\(\);/);
  assert.match(panel, /if \(ui\.syncId !== sid\) return;/);
});
