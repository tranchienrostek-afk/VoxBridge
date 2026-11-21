const test = require('node:test');
const assert = require('node:assert/strict');
const {
  createSyncController,
  findActiveSubtitle,
  findActiveSubtitleCue,
  findPrimaryVideo,
  collectVideos,
} = require('../../extension/udemy-live-sync/sync-controller.js');

// Minimal DOM node whose querySelectorAll(sel) returns pre-seeded matches.
// `videos` are returned for the 'video' selector; `hosts` (elements that own a
// shadowRoot) are returned for the '*' selector so shadow traversal can recurse.
function fakeRoot({ videos = [], hosts = [] } = {}) {
  return {
    querySelectorAll(sel) {
      if (sel === 'video') return videos;
      if (sel === '*') return [...videos, ...hosts];
      return [];
    },
  };
}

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

test('findPrimaryVideo chooses playing video when multiple are present', () => {
  const v1 = fakeMedia(); // paused: true (default)
  v1.clientWidth = 800;   // large

  const v2 = fakeMedia();
  v2.paused = false;
  v2.readyState = 3;
  v2.clientWidth = 600;   // smaller but playing

  assert.equal(findPrimaryVideo([v1, v2]), v2);
});

test('findPrimaryVideo falls back to largest when all are paused', () => {
  const v1 = fakeMedia();
  v1.clientWidth = 800;

  const v2 = fakeMedia();
  v2.clientWidth = 600;

  assert.equal(findPrimaryVideo([v1, v2]), v1);
});

test('findPrimaryVideo ignores video with 0 area even if playing', () => {
  const v1 = fakeMedia();
  v1.clientWidth = 0;
  v1.clientHeight = 0;
  v1.paused = false;
  v1.readyState = 4;

  assert.equal(findPrimaryVideo([v1]), null);
});

test('findPrimaryVideo selects single paused video (Udemy regression prevention)', () => {
  const v = fakeMedia();
  v.paused = true;
  v.clientWidth = 640;
  v.clientHeight = 360;

  assert.equal(findPrimaryVideo([v]), v);
});

test('collectVideos finds a top-level video', () => {
  const v = fakeMedia();
  const root = fakeRoot({ videos: [v] });
  assert.deepEqual(collectVideos(root), [v]);
});

test('collectVideos pierces an open shadow root (LinkedIn Learning player)', () => {
  const shadowVideo = fakeMedia();
  const host = { shadowRoot: fakeRoot({ videos: [shadowVideo] }) };
  const root = fakeRoot({ videos: [], hosts: [host] });
  assert.deepEqual(collectVideos(root), [shadowVideo]);
});

test('collectVideos pierces nested shadow roots', () => {
  const deepVideo = fakeMedia();
  const innerHost = { shadowRoot: fakeRoot({ videos: [deepVideo] }) };
  const outerHost = { shadowRoot: fakeRoot({ videos: [], hosts: [innerHost] }) };
  const root = fakeRoot({ videos: [], hosts: [outerHost] });
  assert.deepEqual(collectVideos(root), [deepVideo]);
});

test('collectVideos dedups a video reachable twice and survives hosts without shadowRoot', () => {
  const v = fakeMedia();
  const plainHost = {}; // no shadowRoot — must not throw
  const root = fakeRoot({ videos: [v], hosts: [plainHost] });
  assert.deepEqual(collectVideos(root), [v]);
});

test('collectVideos result feeds findPrimaryVideo for a shadow-DOM player', () => {
  const shadowVideo = fakeMedia();
  shadowVideo.paused = false;
  shadowVideo.readyState = 2;
  const host = { shadowRoot: fakeRoot({ videos: [shadowVideo] }) };
  const root = fakeRoot({ videos: [], hosts: [host] });
  assert.equal(findPrimaryVideo(collectVideos(root)), shadowVideo);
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

test('controller pauses and never seeks audio when the target time is not ready', async () => {
  const video = fakeMedia();
  const audio = fakeMedia();
  const unreadyCalls = [];
  const controller = createSyncController({
    video,
    audio,
    isTimeReady: (t) => t < 100,
    onUnready: (t) => unreadyCalls.push(t),
  });

  video.currentTime = 500; // unready region
  video.paused = false;
  audio.currentTime = 0;

  await controller.handlePlay();

  assert.equal(audio.currentTime, 0); // never seeked
  assert.equal(audio.playCalls, 0); // never played
  assert.equal(unreadyCalls.length, 1);
  assert.equal(unreadyCalls[0], 500);
});

test('controller pauses the video itself (not just audio) when target is not ready', async () => {
  const video = fakeMedia();
  const audio = fakeMedia();
  const controller = createSyncController({
    video,
    audio,
    isTimeReady: () => false,
  });

  video.currentTime = 50;
  video.paused = false;
  await controller.handlePlay();

  assert.equal(video.paused, true); // video itself blocked, not just muted
  assert.equal(video.pauseCalls, 1);
  assert.equal(audio.playCalls, 0);
});

test('correctDrift auto-resumes the video (and cascading audio) once target becomes ready, but only if this controller paused it', async () => {
  const video = fakeMedia();
  const audio = fakeMedia();
  let ready = false;
  const controller = createSyncController({
    video,
    audio,
    isTimeReady: () => ready,
  });

  video.currentTime = 50;
  video.paused = false;
  await controller.handlePlay(); // blocked: readyForTarget() false -> controller pauses video
  assert.equal(video.paused, true);

  ready = true;
  await controller.correctDrift(); // periodic monitor tick notices readiness
  assert.equal(video.playCalls, 1); // controller resumed the video itself
  assert.equal(video.paused, false);

  // In production, video's native 'play' event (bound via attach()) fires
  // handlePlay() next, which re-syncs and resumes audio. Simulate that here
  // since this test doesn't call attach().
  await controller.handlePlay();
  assert.equal(audio.currentTime, 50);
  assert.equal(audio.playCalls, 1);
});

test('correctDrift never auto-plays a video the viewer paused themselves, even once target is ready', async () => {
  const video = fakeMedia();
  const audio = fakeMedia();
  const controller = createSyncController({
    video,
    audio,
    isTimeReady: () => true, // always ready — the viewer's own pause is the only reason it's stopped
  });

  video.currentTime = 50;
  video.paused = true; // viewer paused manually; controller never touched it

  await controller.correctDrift();

  assert.equal(video.playCalls, 0); // must not force-resume a manual pause
  assert.equal(audio.playCalls, 0);
});

test('controller drift correction pauses audio without seeking when target unready', async () => {
  const video = fakeMedia();
  const audio = fakeMedia();
  const controller = createSyncController({
    video,
    audio,
    isTimeReady: () => false,
    driftThreshold: 0.3,
  });

  video.currentTime = 300;
  video.paused = false;
  audio.paused = false;
  audio.currentTime = 12;

  await controller.correctDrift();

  assert.equal(audio.currentTime, 12); // untouched, no seek into unready territory
  assert.equal(audio.pauseCalls, 1);
});

test('controller with no isTimeReady behaves exactly as before (backward compatible)', async () => {
  const video = fakeMedia();
  const audio = fakeMedia();
  const controller = createSyncController({ video, audio });

  video.currentTime = 999999;
  video.paused = false;
  await controller.handlePlay();

  assert.equal(audio.currentTime, 999999);
  assert.equal(audio.playCalls, 1);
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

// ─────────────────────────────────────────────────────────────────────────
// findActiveSlide — chọn slide/bullet đang hoạt động cho panel bài trình bày
// ─────────────────────────────────────────────────────────────────────────

const SLIDES = [
  {
    title: 'Slide A', start_ms: 1000, end_ms: 10000,
    bullets: [
      { text: 'a1', cue_start_ms: 1000, cue_end_ms: 4000 },
      { text: 'a2', cue_start_ms: 6000, cue_end_ms: 9000 },
    ],
  },
  {
    title: 'Slide B', start_ms: 10000, end_ms: 20000,
    bullets: [
      { text: 'b1', cue_start_ms: 10000, cue_end_ms: 15000 },
    ],
  },
];

test('findActiveSlide returns null before the first slide starts', () => {
  const { findActiveSlide } = require('../../extension/udemy-live-sync/sync-controller.js');
  assert.equal(findActiveSlide(SLIDES, 0), null);
  assert.equal(findActiveSlide(SLIDES, 999), null);
});

test('findActiveSlide picks the bullet whose cue covers the time', () => {
  const { findActiveSlide } = require('../../extension/udemy-live-sync/sync-controller.js');
  assert.deepEqual(findActiveSlide(SLIDES, 2000), { slideIndex: 0, bulletIndex: 0 });
  assert.deepEqual(findActiveSlide(SLIDES, 7000), { slideIndex: 0, bulletIndex: 1 });
});

test('findActiveSlide is sticky in the gap between two bullets of one slide', () => {
  const { findActiveSlide } = require('../../extension/udemy-live-sync/sync-controller.js');
  // 4000-6000 là khoảng lặng giữa a1 và a2 → giữ a1, không nháy về null.
  assert.deepEqual(findActiveSlide(SLIDES, 5000), { slideIndex: 0, bulletIndex: 0 });
});

test('findActiveSlide switches slides exactly at the new slide start_ms', () => {
  const { findActiveSlide } = require('../../extension/udemy-live-sync/sync-controller.js');
  assert.deepEqual(findActiveSlide(SLIDES, 9999), { slideIndex: 0, bulletIndex: 1 });
  assert.deepEqual(findActiveSlide(SLIDES, 10000), { slideIndex: 1, bulletIndex: 0 });
});

test('findActiveSlide stays on the last slide/bullet after everything ends', () => {
  const { findActiveSlide } = require('../../extension/udemy-live-sync/sync-controller.js');
  assert.deepEqual(findActiveSlide(SLIDES, 99999), { slideIndex: 1, bulletIndex: 0 });
});

test('findActiveSlide handles empty/malformed input', () => {
  const { findActiveSlide } = require('../../extension/udemy-live-sync/sync-controller.js');
  assert.equal(findActiveSlide([], 1000), null);
  assert.equal(findActiveSlide(null, 1000), null);
  assert.equal(findActiveSlide(undefined, 1000), null);
  // Slide không có bullets → bulletIndex null, panel chỉ hiện title.
  assert.deepEqual(
    findActiveSlide([{ title: 'X', start_ms: 0, end_ms: 5000 }], 100),
    { slideIndex: 0, bulletIndex: null },
  );
});

test('controller never plays audio past the end of a still-growing track', async () => {
  // Server gio chi xuat audio den "bien" da doc toi trong luc dang doc; o khoang
  // lang sau bien, target > duration. HTMLMediaElement.play() tren media da
  // "ended" se tua ve 0 va phat lai tu dau — nguoi xem se nghe lai cau mo dau.
  const video = fakeMedia();
  const audio = fakeMedia();
  audio.duration = 30;
  const controller = createSyncController({ video, audio, driftThreshold: 0.3 });

  video.paused = false;
  video.currentTime = 45;
  await controller.handlePlay();
  assert.equal(audio.playCalls, 0);

  // Ban xuat moi dai hon da toi -> phat binh thuong.
  audio.duration = 120;
  await controller.handleSeek();
  assert.equal(audio.playCalls, 1);
});

test('small drift is corrected by nudging audio rate, not by seeking (no audible skip)', async () => {
  const video = fakeMedia();
  const audio = fakeMedia();
  const controller = createSyncController({ video, audio, driftThreshold: 0.3 });
  video.paused = false;
  video.currentTime = 100;
  audio.currentTime = 100.6; // audio 0.6s ahead
  await controller.correctDrift();
  assert.equal(audio.currentTime, 100.6, 'must not seek for a small drift');
  assert.ok(audio.playbackRate < 1, 'audio ahead -> slows down');

  audio.currentTime = 99.5; // 0.5s behind
  await controller.correctDrift();
  assert.equal(audio.currentTime, 99.5);
  assert.ok(audio.playbackRate > 1, 'audio behind -> speeds up');

  audio.currentTime = 100.1; // back within threshold
  await controller.correctDrift();
  assert.equal(audio.playbackRate, 1);
});

test('large drift still hard-seeks and resets the rate', async () => {
  const video = fakeMedia();
  const audio = fakeMedia();
  const controller = createSyncController({ video, audio, driftThreshold: 0.3 });
  video.paused = false;
  video.playbackRate = 1.25;
  video.currentTime = 50;
  audio.currentTime = 52.5;
  await controller.correctDrift();
  assert.equal(audio.currentTime, 50);
  assert.equal(audio.playbackRate, 1.25);
});

test("'playing' after a rebuffer does not reseek an audio that is already in sync", async () => {
  const video = fakeMedia();
  const audio = fakeMedia();
  const controller = createSyncController({ video, audio, driftThreshold: 0.3 });
  video.paused = false;
  video.currentTime = 40;
  audio.currentTime = 40.1;
  await controller.handlePlay();
  assert.equal(audio.currentTime, 40.1);
});


test('video buffering pauses narration instead of letting it run ahead', async () => {
  const video = fakeMedia();
  const audio = fakeMedia();
  const controller = createSyncController({ video, audio, driftThreshold: 0.3 });
  video.paused = false;
  video.currentTime = 100;
  video.readyState = 2; // HAVE_CURRENT_DATA: picture frozen on a frame
  audio.paused = false;
  audio.currentTime = 100.1;
  await controller.correctDrift();
  assert.equal(audio.paused, true, 'narration must stop while the picture is frozen');
  assert.equal(audio.currentTime, 100.1, 'must not seek while buffering');
});

test("resuming after a rebuffer does not rewind narration for a sub-second drift", async () => {
  const video = fakeMedia();
  const audio = fakeMedia();
  const controller = createSyncController({ video, audio, driftThreshold: 0.3 });
  video.paused = false;
  video.readyState = 4;
  video.currentTime = 100;
  audio.currentTime = 100.6; // 0.6s ahead after the stall
  await controller.handlePlay();
  assert.equal(audio.currentTime, 100.6, 'no backward seek under hardSeekThreshold');
});

test('sustained nudge keeps its direction until drift is nearly gone (no rate flapping)', async () => {
  const video = fakeMedia();
  const audio = fakeMedia();
  const controller = createSyncController({ video, audio, driftThreshold: 0.3 });
  video.paused = false;
  video.currentTime = 100;
  audio.currentTime = 100.6;
  await controller.correctDrift();
  assert.ok(audio.playbackRate < 1);

  audio.currentTime = 100.2; // inside the band, above half the threshold
  await controller.correctDrift();
  assert.ok(audio.playbackRate < 1, 'still correcting, must not snap back to 1');

  audio.currentTime = 100.1;
  await controller.correctDrift();
  assert.equal(audio.playbackRate, 1, 'correction ends once nearly in sync');
});
