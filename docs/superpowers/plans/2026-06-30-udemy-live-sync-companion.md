# Udemy Live Sync Companion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a live-sync mode that prepares persistent Vietnamese narration audio for a Udemy lecture and a local Chrome/Edge extension that plays it in sync with the Udemy video tab.

**Architecture:** Add a focused `app/live_sync.py` module for artifact keys, manifest persistence, safe path resolution, and full-timeline audio export. Integrate it into `app/main.py` as an `output_mode=live_sync` job branch that uses subtitle-only acquisition, existing translation/TTS helpers, and new `/api/live-sync/{sync_id}/...` endpoints. Add an unpacked Manifest V3 extension with a testable sync controller, content-script panel, ambient ducking controls, and local FastAPI manifest/audio fetching.

**Tech Stack:** FastAPI, pytest, pydub/ffmpeg, vanilla JavaScript, Chrome Extension Manifest V3, Node `node:test`.

---

### Task 1: Live-Sync Artifact Module

**Files:**
- Create: `app/live_sync.py`
- Create: `tests/test_live_sync.py`

- [ ] **Step 1: Write failing tests**

```python
from pathlib import Path

from pydub import AudioSegment

from app import live_sync


def test_build_settings_key_is_stable_for_same_lecture_and_settings():
    url = "https://fpt.udemy.com/course/x/learn/lecture/55907463?token=secret"
    settings = {
        "tts_engine": "vieneu",
        "voice": "Ngoc Linh",
        "content_mode": "education",
        "translation_mode": "auto",
    }

    key1 = live_sync.build_settings_key(url, settings)
    key2 = live_sync.build_settings_key(url, dict(reversed(settings.items())))

    assert key1.lecture_id == "55907463"
    assert key1.sync_id.startswith("ud_55907463_")
    assert key1.sync_id == key2.sync_id


def test_manifest_roundtrip_reuses_existing_audio(tmp_path):
    audio_path = tmp_path / "output" / "live_sync" / "ud_1_abc" / "audio.mp3"
    audio_path.parent.mkdir(parents=True)
    audio_path.write_bytes(b"audio-bytes")

    manifest = {
        "sync_id": "ud_1_abc",
        "lecture_id": "1",
        "audio_filename": "audio.mp3",
        "settings_hash": "abc",
        "segments": [],
    }
    live_sync.save_manifest(str(tmp_path / "output"), manifest)

    loaded = live_sync.load_manifest(str(tmp_path / "output"), "ud_1_abc")

    assert loaded["sync_id"] == "ud_1_abc"
    assert loaded["audio_path"] == str(audio_path.resolve())


def test_resolve_artifact_rejects_path_traversal(tmp_path):
    assert live_sync.load_manifest(str(tmp_path), "../secret") is None


def test_export_timeline_audio_places_clips_at_segment_times(tmp_path):
    clip_a = tmp_path / "a.wav"
    clip_b = tmp_path / "b.wav"
    AudioSegment.silent(duration=250, frame_rate=24000).export(clip_a, format="wav")
    AudioSegment.silent(duration=300, frame_rate=24000).export(clip_b, format="wav")

    out = tmp_path / "timeline.wav"
    segments = [
        {"start": 0.5, "end": 0.75, "text": "A"},
        {"start": 1.2, "end": 1.5, "text": "B"},
    ]
    results = [
        (500, 250, str(clip_a), 0, True),
        (1200, 300, str(clip_b), 0, True),
    ]

    duration_ms = live_sync.export_timeline_audio(segments, results, str(out))

    assert out.exists()
    assert duration_ms >= 1500
    assert len(AudioSegment.from_file(out)) >= 1500
```

- [ ] **Step 2: Run tests to verify RED**

Run: `pytest tests/test_live_sync.py -q`

Expected: FAIL because `app.live_sync` does not exist.

- [ ] **Step 3: Implement `app/live_sync.py`**

Create dataclass `LiveSyncKey`, artifact helpers, JSON manifest persistence, index persistence, safe manifest loading, and `export_timeline_audio(...)`.

- [ ] **Step 4: Run tests to verify GREEN**

Run: `pytest tests/test_live_sync.py -q`

Expected: PASS.

### Task 2: Backend Job Mode And Endpoints

**Files:**
- Modify: `app/main.py`
- Create: `tests/test_main_live_sync.py`

- [ ] **Step 1: Write failing endpoint/job tests**

```python
from fastapi.testclient import TestClient

from app import main


client = TestClient(main.app)


def test_create_live_sync_job_requires_udemy(monkeypatch):
    response = client.post(
        "/api/jobs",
        data={
            "url": "https://www.youtube.com/watch?v=abc",
            "output_mode": "live_sync",
        },
    )

    assert response.status_code == 400
    assert "udemy" in response.json()["detail"].lower()


def test_create_live_sync_job_uses_cookie_ref(monkeypatch, tmp_path):
    async def noop_run_job(_job):
        return None

    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    main.cookie_refs.clear()
    main.cookie_refs["live-ref"] = {"path": str(cookie_file), "user_agent": "UA"}
    monkeypatch.setattr(main, "run_job", noop_run_job)

    response = client.post(
        "/api/jobs",
        data={
            "url": "https://fpt.udemy.com/course/a/learn/lecture/55907463",
            "cookie_ref": "live-ref",
            "output_mode": "live_sync",
            "auto_translate": "on",
        },
    )

    assert response.status_code == 200
    job = main.jobs[response.json()["id"]]
    assert job.output_mode == "live_sync"
    assert job.cookies_file == str(cookie_file)


def test_live_sync_manifest_endpoint_serves_safe_manifest(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    sync_dir = output_dir / "live_sync" / "ud_1_abc"
    sync_dir.mkdir(parents=True)
    (sync_dir / "audio.mp3").write_bytes(b"audio")
    (sync_dir / "manifest.json").write_text(
        '{"sync_id":"ud_1_abc","lecture_id":"1","audio_filename":"audio.mp3","segments":[]}',
        encoding="utf-8",
    )
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))

    response = client.get("/api/live-sync/ud_1_abc/manifest")

    assert response.status_code == 200
    assert response.json()["sync_id"] == "ud_1_abc"
    assert "audio_url" in response.json()


def test_live_sync_audio_endpoint_rejects_unknown_id(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path))

    response = client.get("/api/live-sync/../secret/audio")

    assert response.status_code in (404, 422)
```

- [ ] **Step 2: Run tests to verify RED**

Run: `pytest tests/test_main_live_sync.py -q`

Expected: FAIL because `output_mode` and live-sync endpoints do not exist.

- [ ] **Step 3: Implement backend integration**

Add `output_mode` and live-sync fields to `Job`, parse `output_mode` and `force_rebuild_live_sync` in `create_job`, branch early in `run_job` to `run_live_sync_job(job)`, and add `/api/live-sync/{sync_id}/manifest` plus `/api/live-sync/{sync_id}/audio`.

- [ ] **Step 4: Run tests to verify GREEN**

Run: `pytest tests/test_main_live_sync.py tests/test_main_cookie_api.py -q`

Expected: PASS.

### Task 3: Extension Sync Controller

**Files:**
- Create: `extension/udemy-live-sync/sync-controller.js`
- Create: `tests/extension/live_sync_controller.test.js`

- [ ] **Step 1: Write failing Node tests**

```javascript
const test = require('node:test');
const assert = require('node:assert/strict');
const { createSyncController, findPrimaryVideo } = require('../../extension/udemy-live-sync/sync-controller.js');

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
    addEventListener(name, fn) { listeners[name] = listeners[name] || []; listeners[name].push(fn); },
    removeEventListener(name, fn) { listeners[name] = (listeners[name] || []).filter((x) => x !== fn); },
    dispatch(name) { (listeners[name] || []).forEach((fn) => fn()); },
    playCalls: 0,
    pauseCalls: 0,
    play() { this.paused = false; this.playCalls += 1; return Promise.resolve(); },
    pause() { this.paused = true; this.pauseCalls += 1; },
  };
}

test('findPrimaryVideo chooses the largest visible video', () => {
  const small = fakeMedia();
  small.clientWidth = 100;
  const large = fakeMedia();
  large.clientWidth = 800;
  assert.equal(findPrimaryVideo([small, large]), large);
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
```

- [ ] **Step 2: Run tests to verify RED**

Run: `node --test tests/extension/live_sync_controller.test.js`

Expected: FAIL because the controller file does not exist.

- [ ] **Step 3: Implement controller**

Implement `findPrimaryVideo`, `createSyncController`, play/pause/seek/rate/drift handlers, offset handling, and ambient ducking.

- [ ] **Step 4: Run tests to verify GREEN**

Run: `node --test tests/extension/live_sync_controller.test.js`

Expected: PASS.

### Task 4: Extension Companion UI

**Files:**
- Create: `extension/udemy-live-sync/manifest.json`
- Create: `extension/udemy-live-sync/content.js`
- Create: `extension/udemy-live-sync/panel.css`
- Modify: `extension/udemy-live-sync/sync-controller.js`

- [ ] **Step 1: Add Manifest V3 files**

Create an unpacked extension manifest with `content_scripts` matching `https://*.udemy.com/*`, host permissions for Udemy and `http://127.0.0.1/*`, and content script order `sync-controller.js`, then `content.js`.

- [ ] **Step 2: Add content panel**

Inject a compact panel with sync ID input, server port input, connect/disconnect, offset +/- buttons, original-audio mode controls, status text, and local storage for per-lecture sync IDs.

- [ ] **Step 3: Verify manifest and JS syntax**

Run: `node --check extension/udemy-live-sync/sync-controller.js` and `node --check extension/udemy-live-sync/content.js`

Expected: both exit 0.

### Task 5: Dashboard UI Integration

**Files:**
- Modify: `app/static/index.html`
- Modify: `app/static/app.js`
- Modify: `app/static/style.css`

- [ ] **Step 1: Add output-mode controls**

Add a compact select/radio group with default `video` and option `live_sync`.

- [ ] **Step 2: Submit output mode**

Append `output_mode=live_sync` and optional `force_rebuild_live_sync=on` to `/api/jobs` FormData.

- [ ] **Step 3: Render live-sync result**

If `data.output_mode === "live_sync"`, hide the MP4 preview, show `sync_id`, audio preview link, manifest link, Open Udemy link, and extension folder path guidance.

- [ ] **Step 4: Run focused backend/static checks**

Run: `python -m pytest tests/test_live_sync.py tests/test_main_live_sync.py tests/test_main_cookie_api.py -q`

Expected: PASS.

### Task 6: Final Verification

**Files:**
- All files changed above

- [ ] **Step 1: Run focused Python tests**

Run: `python -m pytest tests/test_live_sync.py tests/test_main_live_sync.py tests/test_main_cookie_api.py tests/test_downloader_progress.py -q`

Expected: PASS.

- [ ] **Step 2: Run extension tests**

Run: `node --test tests/extension/live_sync_controller.test.js`

Expected: PASS.

- [ ] **Step 3: Run syntax checks**

Run: `node --check extension/udemy-live-sync/content.js`

Expected: exit 0.

- [ ] **Step 4: Review diff scope**

Run: `git diff --stat` and `git diff -- app/live_sync.py app/main.py extension/udemy-live-sync`

Expected: changes match live-sync backend/UI/extension only, plus the plan file and tests.
