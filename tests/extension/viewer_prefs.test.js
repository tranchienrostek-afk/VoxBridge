const test = require('node:test');
const assert = require('node:assert/strict');

const prefs = require('../../extension/udemy-live-sync/viewer-prefs.js');

test('missing or broken prefs fall back to defaults', () => {
  assert.deepEqual(prefs.normalizePrefs(null), JSON.parse(JSON.stringify(prefs.DEFAULT_PREFS)));
  const fixed = prefs.normalizePrefs({
    voiceGender: 'robot',
    dubVolume: 7,
    originalVolume: 'abc',
    subtitle: { size: 5, color: 'red', bgOpacity: -1, font: 'comic', weight: 'heavy' },
  });
  assert.equal(fixed.voiceGender, 'female');
  assert.equal(fixed.dubVolume, 1);
  assert.equal(fixed.originalVolume, 0.15);
  assert.deepEqual(fixed.subtitle, { size: 18, color: '#ffffff', bgOpacity: 0, font: 'inter', weight: 'bold' });
});

test('valid choices are kept', () => {
  const p = prefs.normalizePrefs({
    voiceGender: 'male',
    dubVolume: 0.8,
    originalVolume: 0.3,
    bilingual: false,
    subtitle: { size: 36, color: '#FFDD00', bgOpacity: 0.2, font: 'serif', weight: 'light' },
  });
  assert.equal(p.voiceGender, 'male');
  assert.equal(p.bilingual, false);
  assert.deepEqual(p.subtitle, { size: 36, color: '#ffdd00', bgOpacity: 0.2, font: 'serif', weight: 'light' });
});

test('reset subtitle keeps voice and volume choices', () => {
  const p = prefs.withSubtitleDefaults({ voiceGender: 'male', dubVolume: 0.5, subtitle: { size: 40 } });
  assert.equal(p.voiceGender, 'male');
  assert.equal(p.dubVolume, 0.5);
  assert.equal(p.subtitle.size, 28);
});

test('css vars carry color, background opacity, font and weight', () => {
  const vars = prefs.subtitleCssVars({ subtitle: { color: '#00ffff', bgOpacity: 0.4, font: 'arial', weight: 'medium' } });
  assert.equal(vars['--lsv-color'], '#00ffff');
  assert.equal(vars['--lsv-bg'], 'rgba(0, 0, 0, 0.4)');
  assert.match(vars['--lsv-font'], /^Arial/);
  assert.equal(vars['--lsv-weight'], '600');
});

test('bilingual shows original above Vietnamese only when they differ', () => {
  const seg = { text: 'Hello world', translation: 'Xin chào thế giới' };
  assert.deepEqual(prefs.subtitleLines(seg, 'Xin chào thế giới', true), ['Hello world', 'Xin chào thế giới']);
  assert.deepEqual(prefs.subtitleLines(seg, 'Xin chào thế giới', false), ['Xin chào thế giới']);
  assert.deepEqual(prefs.subtitleLines({ text: 'Same' }, 'Same', true), ['Same']);
  assert.deepEqual(prefs.subtitleLines(null, 'Preview', true), ['Preview']);
  assert.deepEqual(prefs.subtitleLines(seg, '', true), []);
});
