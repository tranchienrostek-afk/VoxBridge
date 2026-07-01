# Live Sync TTS Performance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. User requested no CCG and no multi-review for this work.

**Goal:** Restore Udemy Live Sync generation speed for 6 minute lectures while avoiding the previous Windows WinError 1455 memory failure.

**Architecture:** Keep the current compliant Live Sync flow, but make TTS faster by reusing completed artifacts, reducing segment count before synthesis, and enabling guarded VieNeu parallelism only when memory headroom is sufficient. Add metrics so future slowdowns point to the exact phase instead of feeling mysterious.

**Tech Stack:** FastAPI, pydub, VieNeu TTS, yt-dlp subtitle fallback, pytest, Windows batch startup.

---

## Evidence Summary

Observed user run for lecture `55907505`:

- Subtitle fetch: `23:04:25` to `23:04:31` - about 6 seconds.
- Manual translation wait: `23:04:31` to `23:05:23` - about 52 seconds.
- TTS start: `23:05:38`.
- TTS 10/62: `23:07:05` - 87 seconds from TTS start.
- TTS 20/62: `23:09:09` - 211 seconds from TTS start.
- TTS 30/62: `23:11:46` - 368 seconds from TTS start.
- Projected TTS at 30/62 rate: about 761 seconds, or 12m41s for TTS alone.

Local evidence:

- `start.bat` currently sets `VIENEU_WORKERS=1`.
- Commit `6baf9a6` explicitly reduced default VieNeu workers to 1 to avoid `WinError 1455`.
- Current machine memory while TTS is active: about 16 GB RAM total, about 1 GB free physical memory, about 7 GB free virtual memory.
- Lecture `55907505` subtitle produces 62 segments, 376 seconds total, average 6.07 seconds per segment.
- Current `merge_short_segments()` does not reduce this lecture: raw 62, split 62, merged 62.
- A conservative fast pack simulation reduces this lecture from 62 segments to 42 segments.

---

## Files

- Modify: `app/main.py`
  - Add Live Sync metrics.
  - Check manual-translation cache before TTS.
  - Use packed Live Sync segments.
- Modify: `app/live_sync.py`
  - Add `pack_segments_for_live_sync()`.
  - Add cache helpers if needed for manual translation reuse.
- Modify: `app/dub_helpers.py`
  - Add guarded auto worker selection independent of cinematic mode.
  - Support `VIENEU_WORKERS=auto`.
- Modify: `start.bat`
  - Add clear speed profile env defaults and echo.
- Modify: `app/static/index.html`, `app/static/app.js`, `app/static/style.css`
  - Surface speed/cache/worker status if needed.
- Test: `tests/test_live_sync.py`
- Test: `tests/test_main_live_sync.py`
- Test: `tests/test_dub_helpers.py`
- Test: `tests/test_static_ui.py`

---

## Task 1: Add Live Sync Timing Metrics

**Files:**
- Modify: `app/main.py`
- Test: `tests/test_main_live_sync.py`

- [ ] **Step 1: Write failing test**

Add to `tests/test_main_live_sync.py`:

```python
def test_live_sync_phase_metric_records_elapsed_seconds():
    job = main.Job("job1", "https://fpt.udemy.com/course/a/learn/lecture/1", source="udemy")

    started = main._record_phase_start(job, "tts")
    main._record_phase_done(job, "tts", started - 2.0)

    assert job.metrics["live_sync_perf"]["tts_seconds"] >= 2.0
```

- [ ] **Step 2: Run test to verify it fails**

Run:

```bash
python -m pytest tests/test_main_live_sync.py::test_live_sync_phase_metric_records_elapsed_seconds -q
```

Expected: FAIL because `_record_phase_start` does not exist.

- [ ] **Step 3: Implement metrics helpers**

Add near Live Sync helpers in `app/main.py`:

```python
def _record_phase_start(job: Job, phase: str) -> float:
    job.metrics.setdefault("live_sync_perf", {})
    job.metrics["live_sync_perf"][f"{phase}_started_at"] = time.time()
    return job.metrics["live_sync_perf"][f"{phase}_started_at"]


def _record_phase_done(job: Job, phase: str, started_at: float) -> None:
    elapsed = max(0.0, time.time() - float(started_at))
    job.metrics.setdefault("live_sync_perf", {})
    job.metrics["live_sync_perf"][f"{phase}_seconds"] = round(elapsed, 3)
```

Use in `run_live_sync_job()` around:

- subtitle fetch
- translation wait/acquire
- VieNeu warm
- TTS synthesis
- timeline export

- [ ] **Step 4: Run test to verify it passes**

Run:

```bash
python -m pytest tests/test_main_live_sync.py::test_live_sync_phase_metric_records_elapsed_seconds -q
```

Expected: PASS.

---

## Task 2: Reuse Cache After Manual Translation

**Files:**
- Modify: `app/main.py`
- Test: `tests/test_main_live_sync.py`

- [ ] **Step 1: Write failing test**

Add to `tests/test_main_live_sync.py`:

```python
@pytest.mark.asyncio
async def test_live_sync_manual_translation_reuses_cached_manifest_after_hash(monkeypatch, tmp_path):
    job = main.Job(
        "job1",
        "https://fpt.udemy.com/course/a/learn/lecture/55907505",
        cookies_file=str(tmp_path / "cookies.txt"),
        source="udemy",
        output_mode="live_sync",
    )
    job.transcript_vi = ["xin chao"]
    run_dir = str(tmp_path / "run")
    (tmp_path / "run").mkdir()

    async def fake_download_subtitles_only(**_kwargs):
        sub = tmp_path / "a.en.vtt"
        sub.write_text("WEBVTT\n\n1\n00:00.000 --> 00:01.000\nHello\n", encoding="utf-8")
        return str(sub)

    async def fake_tts(*_args, **_kwargs):
        raise AssertionError("TTS should not run on cache hit")

    cached_manifest = {
        "sync_id": "ud_55907505_cached",
        "lecture_id": "55907505",
        "audio_filename": "audio.mp3",
        "duration_seconds": 1.0,
        "segments": [],
    }

    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    monkeypatch.setattr("app.downloader.download_subtitles_only", fake_download_subtitles_only)
    monkeypatch.setattr("app.dubbing.synthesize_tts_parallel", fake_tts)
    monkeypatch.setattr("app.live_sync.get_cached_manifest", lambda *_args, **_kwargs: cached_manifest)

    async def progress_cb(*_args, **_kwargs):
        pass

    job._resume_event.set()
    await main.run_live_sync_job(job, run_dir, progress_cb)

    assert job.status == "done"
    assert job.live_sync_id == "ud_55907505_cached"
    assert job.live_sync_cache_hit is True
```

- [ ] **Step 2: Run test to verify it fails**

Run:

```bash
python -m pytest tests/test_main_live_sync.py::test_live_sync_manual_translation_reuses_cached_manifest_after_hash -q
```

Expected: FAIL because manual mode does not check cache after translation hash is known.

- [ ] **Step 3: Implement post-manual cache check**

In `run_live_sync_job()`, after manual `translation_hash` and `settings = _live_sync_settings(...)`, add:

```python
if not job.force_rebuild_live_sync:
    cached = _live_sync.get_cached_manifest(OUTPUT_DIR, job.download_url, settings)
    if cached:
        _set_live_sync_result(job, cached, cache_hit=True)
        job.update("done", 100, f"Live sync da san sang tu cache: {cached['sync_id']}")
        return
```

- [ ] **Step 4: Run test to verify it passes**

Run:

```bash
python -m pytest tests/test_main_live_sync.py::test_live_sync_manual_translation_reuses_cached_manifest_after_hash -q
```

Expected: PASS.

---

## Task 3: Pack Live Sync Segments Before Translation/TTS

**Files:**
- Modify: `app/live_sync.py`
- Modify: `app/main.py`
- Test: `tests/test_live_sync.py`

- [ ] **Step 1: Write failing test**

Add to `tests/test_live_sync.py`:

```python
def test_pack_segments_for_live_sync_reduces_adjacent_short_captions():
    segments = [
        {"start": 0.0, "end": 5.0, "text": "Alpha beta gamma delta epsilon zeta."},
        {"start": 5.1, "end": 10.8, "text": "Eta theta iota kappa lambda mu."},
        {"start": 11.9, "end": 18.0, "text": "Nu xi omicron pi rho sigma."},
    ]

    packed = live_sync.pack_segments_for_live_sync(segments)

    assert len(packed) == 2
    assert packed[0]["start"] == 0.0
    assert packed[0]["end"] == 10.8
    assert "Eta theta" in packed[0]["text"]
```

- [ ] **Step 2: Run test to verify it fails**

Run:

```bash
python -m pytest tests/test_live_sync.py::test_pack_segments_for_live_sync_reduces_adjacent_short_captions -q
```

Expected: FAIL because function does not exist.

- [ ] **Step 3: Implement segment packer**

Add to `app/live_sync.py`:

```python
def pack_segments_for_live_sync(
    segments: list[dict],
    *,
    max_combined_seconds: float = 12.0,
    max_gap_seconds: float = 0.9,
    max_chars: int = 240,
) -> list[dict]:
    packed: list[dict] = []
    for seg in segments:
        text = str(seg.get("text", "")).strip()
        if not text:
            continue
        current = {
            "start": float(seg.get("start", 0.0)),
            "end": float(seg.get("end", 0.0)),
            "text": text,
        }
        if packed:
            prev = packed[-1]
            gap = current["start"] - prev["end"]
            combined_duration = current["end"] - prev["start"]
            combined_text = f"{prev['text'].rstrip()} {text.lstrip()}".strip()
            if (
                gap <= max_gap_seconds
                and combined_duration <= max_combined_seconds
                and len(combined_text) <= max_chars
            ):
                prev["end"] = current["end"]
                prev["text"] = combined_text
                continue
        packed.append(current)
    return packed
```

In `run_live_sync_job()`, after `split_long_segments()` and `merge_short_segments()`, add:

```python
segments = _live_sync.pack_segments_for_live_sync(segments)
```

- [ ] **Step 4: Run tests**

Run:

```bash
python -m pytest tests/test_live_sync.py tests/test_main_live_sync.py -q
```

Expected: PASS.

---

## Task 4: Add Guarded VieNeu Auto/Fast Worker Selection

**Files:**
- Modify: `app/dub_helpers.py`
- Modify: `start.bat`
- Test: `tests/test_dub_helpers.py`

- [ ] **Step 1: Write failing tests**

Add to `tests/test_dub_helpers.py`:

```python
def test_worker_count_auto_can_use_two_workers_with_memory_headroom(monkeypatch):
    monkeypatch.setenv("VIENEU_WORKERS", "auto")
    monkeypatch.delenv("VIENEU_AUTOSCALE", raising=False)
    monkeypatch.setattr(dub_helpers, "_total_memory_gb", lambda: 16.0)
    monkeypatch.setattr(dub_helpers, "_memory_headroom_gb", lambda: 9.0)
    monkeypatch.setattr(dub_helpers.os, "cpu_count", lambda: 8)

    assert dub_helpers._vieneu_worker_count() == 2


def test_worker_count_auto_stays_safe_when_memory_low(monkeypatch):
    monkeypatch.setenv("VIENEU_WORKERS", "auto")
    monkeypatch.setattr(dub_helpers, "_total_memory_gb", lambda: 16.0)
    monkeypatch.setattr(dub_helpers, "_memory_headroom_gb", lambda: 4.0)
    monkeypatch.setattr(dub_helpers.os, "cpu_count", lambda: 8)

    assert dub_helpers._vieneu_worker_count() == 1
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
python -m pytest tests/test_dub_helpers.py::test_worker_count_auto_can_use_two_workers_with_memory_headroom tests/test_dub_helpers.py::test_worker_count_auto_stays_safe_when_memory_low -q
```

Expected: FAIL because `VIENEU_WORKERS=auto` is not supported.

- [ ] **Step 3: Implement auto worker selection**

Modify `_vieneu_worker_count()` in `app/dub_helpers.py`:

```python
env = os.environ.get("VIENEU_WORKERS", "").strip().lower()
if env and env != "auto":
    try:
        n = int(env)
        if n > 0:
            return n
    except ValueError:
        pass

cpu = os.cpu_count() or 4
autoscale = env == "auto" or _env_flag("VIENEU_AUTOSCALE")
if autoscale:
    mem_gb = _total_memory_gb()
    headroom_gb = _memory_headroom_gb()
    if mem_gb is None or mem_gb < 16:
        return 1
    if headroom_gb is not None and headroom_gb < 8:
        return 1
    mem_cap = 3 if mem_gb >= 24 else 2
    return max(1, min(cpu // 2, mem_cap))
return 1
```

Modify `start.bat` default:

```bat
if not defined VIENEU_WORKERS set "VIENEU_WORKERS=auto"
if not defined VIENEU_STRETCH_WORKERS set "VIENEU_STRETCH_WORKERS=1"
```

Keep `VIENEU_STRETCH_WORKERS=1` by default to reduce ffmpeg memory spikes.

- [ ] **Step 4: Run tests**

Run:

```bash
python -m pytest tests/test_dub_helpers.py -q
```

Expected: PASS.

---

## Task 5: Surface Worker and Segment Counts in UI Logs

**Files:**
- Modify: `app/main.py`
- Modify: `app/static/app.js`
- Test: `tests/test_static_ui.py`

- [ ] **Step 1: Add backend metrics**

In `run_live_sync_job()` before TTS:

```python
from app.dub_helpers import _memory_status_gb, _vieneu_stretch_worker_count, _vieneu_worker_count
workers = _vieneu_worker_count()
job.metrics.setdefault("live_sync_perf", {}).update({
    "segment_count": len(segments),
    "vieneu_workers": workers,
    "vieneu_stretch_workers": _vieneu_stretch_worker_count(workers),
    "memory_status_gb": _memory_status_gb(),
})
job.update(
    "translating",
    55,
    f"Dang tong hop audio tieng Viet cho live sync ({len(segments)} segments, {workers} VieNeu worker)...",
)
```

- [ ] **Step 2: Add static UI test**

Add to `tests/test_static_ui.py`:

```python
def test_frontend_can_display_live_sync_perf_metrics():
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "live_sync_perf" in script
```

- [ ] **Step 3: Run test to verify it fails**

Run:

```bash
python -m pytest tests/test_static_ui.py::test_frontend_can_display_live_sync_perf_metrics -q
```

Expected: FAIL until frontend reads the metric.

- [ ] **Step 4: Implement minimal frontend display**

In `showResult(data)` in `app/static/app.js`, when `isLiveSync`, add:

```javascript
const perf = data.metrics && data.metrics.live_sync_perf ? data.metrics.live_sync_perf : null;
if (perf && liveSyncIdText) {
    const suffix = perf.tts_seconds ? ` - TTS ${Math.round(perf.tts_seconds)}s` : '';
    liveSyncIdText.textContent = `${syncId}${suffix}`;
}
```

- [ ] **Step 5: Run static test**

Run:

```bash
python -m pytest tests/test_static_ui.py -q
```

Expected: PASS.

---

## Verification

Run:

```bash
python -m pytest tests/test_live_sync.py tests/test_main_live_sync.py tests/test_dub_helpers.py tests/test_static_ui.py tests/test_downloader_progress.py -q
node --test tests/extension/live_sync_controller.test.js
node --check app/static/app.js
python -m py_compile app/main.py app/live_sync.py app/dub_helpers.py app/downloader.py
```

Expected:

- Python tests pass.
- Extension controller tests pass.
- JS syntax check passes.
- Python compile passes.

---

## Operational Notes

- Current machine has low free physical memory during TTS. Before testing fast mode, close unused Python servers and heavy browser tabs.
- Safe fast test command in a fresh terminal:

```bat
set VIENEU_WORKERS=2
set VIENEU_STRETCH_WORKERS=1
start.bat
```

- Safer auto mode after implementation:

```bat
set VIENEU_WORKERS=auto
set VIENEU_STRETCH_WORKERS=1
start.bat
```

- Expected speed target for lecture `55907505` after Tasks 2-4:
  - First run: about 7-10 minutes if 2 workers are allowed; about 10-13 minutes if only packing is active.
  - Repeat run with same manual translation: seconds, because manifest/audio cache should hit before TTS.
