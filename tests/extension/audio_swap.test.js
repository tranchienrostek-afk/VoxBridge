const test = require('node:test');
const assert = require('node:assert/strict');
const { shouldSwapAudioNow } = require('../../extension/udemy-live-sync/sync-controller.js');

// Cue 0 speaks 10-14s, cue 1 speaks 15-19s. The loaded file has cue 0 only,
// the downloaded (pending) file has both.
const segments = [
  { start: 10, end: 14, voiced: true },
  { start: 15, end: 19, voiced: true },
  { start: 30, end: 31, voiced: false },
];
const base = {
  segments,
  audioPaused: false,
  waitedMs: 0,
  loadedHas: (i) => i === 0,
  pendingHas: (i) => i <= 1,
};

test('never swaps in the middle of a cue the playing file already voices', () => {
  assert.equal(shouldSwapAudioNow({ ...base, targetTime: 11 }), false);
});

test('swaps in a silence gap between cues (the cut is inaudible there)', () => {
  assert.equal(shouldSwapAudioNow({ ...base, targetTime: 5 }), true);
  assert.equal(shouldSwapAudioNow({ ...base, targetTime: 25 }), true);
});

test('does not start a swap right before a cue begins', () => {
  // 14.9s: 0.1s before cue 1 — a reload here would clip its first syllable.
  assert.equal(shouldSwapAudioNow({ ...base, loadedHas: () => true, targetTime: 14.9 }), false);
});

test('swaps immediately while audio is paused (viewer pause or readiness gate)', () => {
  assert.equal(shouldSwapAudioNow({ ...base, targetTime: 11, audioPaused: true }), true);
});

test('swaps when a cue about to play exists only in the new file', () => {
  // 13.6s: still inside cue 0, but cue 1 (only in the pending file) starts
  // within the lookahead — waiting would pause the video at the gate.
  assert.equal(shouldSwapAudioNow({ ...base, targetTime: 13.6 }), true);
});

test('unvoiced cues are silence, not speech', () => {
  assert.equal(shouldSwapAudioNow({ ...base, targetTime: 30.5 }), true);
});

test('gives up waiting for a gap after the max wait', () => {
  assert.equal(shouldSwapAudioNow({ ...base, loadedHas: () => true, targetTime: 11, waitedMs: 20000 }), true);
});
