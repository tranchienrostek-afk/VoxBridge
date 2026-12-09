import json
import os
import time
from pathlib import Path

from app import cache
from app import tts_cache_gc as gc

DAY = 86400


def _make(root: Path, name: str, size: int, age_days: float, now: float) -> Path:
    folder = root / "_cache" / "tts" / name
    folder.mkdir(parents=True)
    wav = folder / "a.wav"
    wav.write_bytes(b"x" * size)
    ts = now - age_days * DAY
    os.utime(wav, (ts, ts))
    os.utime(folder, (ts, ts))
    return folder


def test_plan_evicts_idle_dirs_but_never_kept_ones(tmp_path):
    now = time.time()
    _make(tmp_path, "old", 10, 5, now)
    _make(tmp_path, "fresh", 10, 0.5, now)
    _make(tmp_path, "kept_old", 10, 9, now)
    doomed = gc.plan_eviction(gc.scan(str(tmp_path)), {"kept_old"}, now, 3 * DAY, 0)
    assert [d.path.name for d in doomed] == ["old"]


def test_plan_enforces_size_cap_least_recently_used_first(tmp_path):
    now = time.time()
    _make(tmp_path, "a", 100, 2.0, now)   # cũ nhất trong các thư mục chưa quá tuổi
    _make(tmp_path, "b", 100, 1.0, now)
    _make(tmp_path, "c", 100, 0.1, now)
    doomed = gc.plan_eviction(gc.scan(str(tmp_path)), set(), now, 3 * DAY, 150)
    assert [d.path.name for d in doomed] == ["a", "b"]   # 300 → 100 ≤ 150


def test_zero_limits_disable_both_rules(tmp_path):
    now = time.time()
    _make(tmp_path, "old", 100, 30, now)
    assert gc.plan_eviction(gc.scan(str(tmp_path)), set(), now, 0, 0) == []


def test_sweep_keeps_batch_pending_and_active_job_videos(tmp_path, monkeypatch):
    monkeypatch.setenv("TTS_CACHE_MAX_IDLE_DAYS", "3")
    monkeypatch.setenv("TTS_CACHE_MAX_GB", "0")
    now = time.time()
    pending_url = "https://www.youtube.com/watch?v=PENDING0001"
    active_url = "https://www.youtube.com/watch?v=ACTIVE00001"
    done_url = "https://www.youtube.com/watch?v=DONE0000001"
    for url in (pending_url, active_url, done_url):
        _make(tmp_path, cache._video_id(url), 10, 10, now)
    batches = tmp_path / "out" / "linkedin_translate_batches"
    batches.mkdir(parents=True)
    (batches / "list-x.json").write_text(json.dumps({"lectures": [
        {"url": pending_url, "status": "pending"},
        {"url": done_url, "status": "done"},
    ]}), encoding="utf-8")

    result = gc.sweep(str(tmp_path), str(tmp_path / "out"), [active_url], now=now)

    left = sorted(p.name for p in (tmp_path / "_cache" / "tts").iterdir())
    assert left == sorted([cache._video_id(pending_url), cache._video_id(active_url)])
    assert (result.removed, result.freed_bytes, result.kept_bytes) == (1, 10, 20)


def test_cache_hit_refreshes_last_used(tmp_path):
    src = tmp_path / "src.wav"
    import numpy as np
    import soundfile as sf
    sf.write(src, np.zeros(2400, dtype="float32"), 24000)
    saved = cache.save_tts_cue_cache(str(tmp_path), "yt_x", "xin chào", "v", "vieneu", str(src))
    old = time.time() - 10 * DAY
    os.utime(saved, (old, old))

    assert cache.get_cached_tts_cue(str(tmp_path), "yt_x", "xin chào", "v", "vieneu") == saved
    assert time.time() - os.path.getmtime(saved) < 60
