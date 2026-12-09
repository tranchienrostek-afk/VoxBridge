const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const api = require('../../extension/udemy-live-sync/coach-translate.js');

test('pickStable skips blocks still changing', () => {
  const entries = [{ key: 'a', text: 'Hello', lastChangedAt: 1000, requested: false }];
  assert.equal(api.pickStable(entries, 1100, 350).length, 0);
  assert.equal(api.pickStable(entries, 1400, 350).length, 1);
});

test('pickStable skips requested and empty blocks', () => {
  const entries = [
    { key: 'a', text: 'Hi', lastChangedAt: 0, requested: true },
    { key: 'b', text: '   ', lastChangedAt: 0, requested: false },
  ];
  assert.equal(api.pickStable(entries, 5000, 350).length, 0);
});

test('isCoachPage matches only coach lecture urls', () => {
  assert.equal(api.isCoachPage('/learn/it-systems-design-and-analysis/coach/yY5nJ/some-slug'), true);
  assert.equal(api.isCoachPage('/learn/it-systems-design-and-analysis/lecture/abc/x'), false);
  assert.equal(api.isCoachPage(''), false);
});

test('profileNameFor picks coach, quiz, or nothing', () => {
  assert.equal(api.profileNameFor('/learn/x/coach/yY5nJ/slug'), 'coach');
  assert.equal(api.profileNameFor('/learn/x/assignment-submission/0N979/practice-quiz/attempt'), 'quiz');
  assert.equal(api.profileNameFor('/learn/x/lecture/abc/slug'), null);
});

test('quiz profile inserts the translation outside the option label', () => {
  const src = fs.readFileSync(
    path.join(__dirname, '../../extension/udemy-live-sync/coach-translate.js'), 'utf8');
  assert.match(src, /quiz:[\s\S]*closest\('\.rc-Option'\)/);
  assert.match(src, /isVisibleBlock/);
});

test('manifest injects coach-translate with its dependencies on coursera', () => {
  const manifest = JSON.parse(fs.readFileSync(
    path.join(__dirname, '../../extension/udemy-live-sync/manifest.json'), 'utf8'));
  const entry = manifest.content_scripts.find((s) => s.js.includes('coach-translate.js'));
  assert.ok(entry, 'coach-translate.js is registered');
  assert.ok(entry.matches.some((m) => m.includes('coursera.org')));
  assert.ok(entry.js.indexOf('local-fetch.js') < entry.js.indexOf('coach-translate.js'));
  assert.ok(entry.js.indexOf('quick-dub.js') < entry.js.indexOf('coach-translate.js'));
});
