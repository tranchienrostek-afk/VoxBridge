const test = require('node:test');
const assert = require('node:assert/strict');
const {
  createSyncController,
  findActiveSubtitle,
  findActiveSubtitleCue,
  findPrimaryVideo,
} = require('../../extension/udemy-live-sync/sync-controller.js');

function fakeMedia() {
  const listeners = {};
  return {
    currentTime: 0,
    playbackRate: 1,
    paused: true,
    ended: false,
    volume: 1,
    muted: false,
    clientWidth: 640,
    clientHeight: 360,
    addEventListener(name, fn) {
      listeners[name] = listeners[name] || [];
      listeners[name].push(fn);
    },
    removeEventListener(name, fn) {
      listeners[name] = (listeners[name] || []).filter((x) => x !== fn);
    },
    dispatch(name) {
      (listeners[name] || []).forEach((fn) => fn());
    },
    playCalls: 0,
    pauseCalls: 0,
    play() {
      this.paused = false;
      this.playCalls += 1;
      return Promise.resolve();
    },
    pause() {
      this.paused = true;
      this.pauseCalls += 1;
    },
  };
}

test('findPrimaryVideo chooses the largest visible video', () => {
  const small = fakeMedia();
  small.clientWidth = 100;
  const large = fakeMedia();
  large.clientWidth = 800;

  assert.equal(findPrimaryVideo([small, large]), large);
});

test('findPrimaryVideo can use bounding rect when client size is zero', () => {
  const video = fakeMedia();
  video.clientWidth = 0;
  video.clientHeight = 0;
  video.getBoundingClientRect = () => ({ width: 800, height: 450 });

  assert.equal(findPrimaryVideo([video]), video);
});

test('controller syncs play pause seek rate and drift', async () => {
  const video = fakeMedia();
  const audio = fakeMedia();
  const controller = createSyncController({ video, audio, driftThreshold: 0.3 });

  video.currentTime = 12;
  video.paused = false;
  await controller.handlePlay();
  assert.equal(audio.currentTime, 12);
  assert.equal(audio.playCalls, 1);

  video.playbackRate = 1.5;
  controller.handleRateChange();
  assert.equal(audio.playbackRate, 1.5);

  video.currentTime = 20;
  controller.handleSeek();
  assert.equal(audio.currentTime, 20);

  audio.currentTime = 25;
  controller.correctDrift();
  assert.equal(audio.currentTime, 20);

  controller.handlePause();
  assert.equal(audio.pauseCalls, 1);
});

test('controller resumes local narration after a large seek while video is playing', async () => {
  const video = fakeMedia();
  const audio = fakeMedia();
  const controller = createSyncController({ video, audio });

  video.paused = false;
  audio.paused = true;
  video.currentTime = 300;

  await controller.handleSeek();

  assert.equal(audio.currentTime, 300);
  assert.equal(audio.paused, false);
  assert.equal(audio.playCalls, 1);
});

test('controller restarts narration during drift correction if video kept playing', async () => {
  const video = fakeMedia();
  const audio = fakeMedia();
  const controller = createSyncController({ video, audio, driftThreshold: 0.3 });

  video.paused = false;
  video.currentTime = 300;
  audio.paused = true;
  audio.currentTime = 12;

  await controller.correctDrift();

  assert.equal(audio.currentTime, 300);
  assert.equal(audio.paused, false);
  assert.equal(audio.playCalls, 1);
});

test('controller ducks original volume while narration segment is active', () => {
  const video = fakeMedia();
  const audio = fakeMedia();
  const controller = createSyncController({
    video,
    audio,
    segments: [{ start: 10, end: 12 }],
    ambient: { enabled: true, speakingVolume: 0.15, gapVolume: 0.45 },
  });

  video.currentTime = 10.5;
  controller.updateOriginalVolume();
  assert.equal(video.volume, 0.15);

  video.currentTime = 13;
  controller.updateOriginalVolume();
  assert.equal(video.volume, 0.45);
});

test('findActiveSubtitle returns translated text for the current video time', () => {
  const segments = [
    { start: 0, end: 2, translation: 'Xin chao' },
    { start: 2.5, end: 5, translation: 'Day la phu de tieng Viet' },
  ];

  assert.equal(findActiveSubtitle(segments, 1.5), 'Xin chao');
  assert.equal(findActiveSubtitle(segments, 2.2), '');
  assert.equal(findActiveSubtitle(segments, 3), 'Day la phu de tieng Viet');
});

test('findActiveSubtitle can use source text when translation is missing', () => {
  const segments = [{ start: 1, end: 3, text: 'Original text only' }];

  assert.equal(findActiveSubtitle(segments, 2), 'Original text only');
});

test('findActiveSubtitleCue returns subtitle index and tolerates tiny boundary drift', () => {
  const segments = [
    { start: 0, end: 2, translation: 'Xin chao' },
    { start: 2.5, end: 5, translation: 'Day la phu de tieng Viet' },
  ];

  assert.deepEqual(findActiveSubtitleCue(segments, 2.03, 0.1), {
    text: 'Xin chao',
    index: 0,
  });
  assert.deepEqual(findActiveSubtitleCue(segments, 2.42, 0.1), {
    text: 'Day la phu de tieng Viet',
    index: 1,
  });
  assert.deepEqual(findActiveSubtitleCue(segments, 2.25, 0.1), {
    text: '',
    index: -1,
  });
});
