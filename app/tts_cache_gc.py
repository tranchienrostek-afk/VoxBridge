"""Tự dọn cache giọng TTS (downloads/_cache/tts/<video_id>/<hash>.wav).

Cache này giúp lồng tiếng lại một video không phải đọc lại từng câu, nhưng
trước đây KHÔNG có cơ chế xoá nào: tự phình 6.6 GB → 9.5 GB trong ~1 tháng và
làm đầy ổ C (2026-11-04). Hai luật, chạy định kỳ trên server:

1. Thư mục của video không được đọc/ghi trong ``TTS_CACHE_MAX_IDLE_DAYS`` ngày
   (mặc định 3) thì xoá.
2. Nếu tổng vẫn vượt ``TTS_CACHE_MAX_GB`` (mặc định 5) thì xoá tiếp các thư mục
   lâu không dùng nhất cho tới khi xuống dưới trần.

Không bao giờ xoá cache của video đang có job chạy hoặc đang chờ trong một lô
dịch (pending/running). "Được dùng" tính theo mtime mới nhất của file trong thư
mục — ``cache.get_cached_tts_cue`` chạm (utime) file mỗi lần dùng lại, nên một
video lồng lại hoàn toàn từ cache vẫn được tính là đang dùng.
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

DEFAULT_MAX_IDLE_DAYS = 3.0
DEFAULT_MAX_GB = 5.0
_ACTIVE_BATCH_STATUSES = ("pending", "running")


@dataclass(frozen=True)
class CacheDir:
    path: Path
    last_used: float
    size: int


@dataclass(frozen=True)
class SweepResult:
    removed: int
    freed_bytes: int
    kept_bytes: int


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


def max_idle_seconds() -> float:
    """0 hoặc âm = tắt luật theo tuổi."""
    return _env_float("TTS_CACHE_MAX_IDLE_DAYS", DEFAULT_MAX_IDLE_DAYS) * 86400


def max_bytes() -> float:
    """0 hoặc âm = tắt luật theo dung lượng."""
    return _env_float("TTS_CACHE_MAX_GB", DEFAULT_MAX_GB) * 1e9


def tts_root(downloads_dir: str) -> Path:
    return Path(downloads_dir) / "_cache" / "tts"


def scan(downloads_dir: str) -> list[CacheDir]:
    """Mỗi thư mục video: lần dùng gần nhất (mtime mới nhất) + dung lượng."""
    root = tts_root(downloads_dir)
    if not root.is_dir():
        return []
    out = []
    for folder in root.iterdir():
        if not folder.is_dir():
            continue
        newest, size = folder.stat().st_mtime, 0
        try:
            for entry in os.scandir(folder):
                if entry.is_file(follow_symlinks=False):
                    st = entry.stat()
                    size += st.st_size
                    newest = max(newest, st.st_mtime)
        except OSError:
            continue
        out.append(CacheDir(folder, newest, size))
    return out


def plan_eviction(dirs: Iterable[CacheDir], keep_ids: Iterable[str], now: float,
                  idle_seconds: float, cap_bytes: float) -> list[CacheDir]:
    """Thư mục cần xoá: quá tuổi, rồi LRU tới khi tổng ≤ trần. Không đụng keep_ids."""
    keep = set(keep_ids)
    candidates = sorted((d for d in dirs if d.path.name not in keep), key=lambda d: d.last_used)
    total = sum(d.size for d in dirs)
    doomed: list[CacheDir] = []
    for d in candidates:
        too_old = idle_seconds > 0 and now - d.last_used >= idle_seconds
        over_cap = cap_bytes > 0 and total > cap_bytes
        if not (too_old or over_cap):
            continue
        doomed.append(d)
        total -= d.size
    return doomed


def batch_keep_ids(output_dir: str) -> set[str]:
    """video_id của mọi bài đang chờ/đang chạy trong các lô dịch (cả LinkedIn lẫn danh sách)."""
    from app import cache

    keep: set[str] = set()
    for path in glob.glob(os.path.join(output_dir, "linkedin_translate_batches", "*.json")):
        try:
            with open(path, encoding="utf-8") as fh:
                state = json.load(fh)
        except (OSError, ValueError):
            continue
        for lecture in state.get("lectures") or []:
            url = lecture.get("url")
            if url and lecture.get("status", "pending") in _ACTIVE_BATCH_STATUSES:
                try:
                    keep.add(cache._video_id(url))
                except Exception:
                    continue
    return keep


def video_ids_for(urls: Iterable[str]) -> set[str]:
    from app import cache

    ids = set()
    for url in urls:
        try:
            ids.add(cache._video_id(url))
        except Exception:
            continue
    return ids


def sweep(downloads_dir: str, output_dir: str, active_urls: Iterable[str] = (),
          now: Optional[float] = None) -> SweepResult:
    dirs = scan(downloads_dir)
    keep = batch_keep_ids(output_dir) | video_ids_for(active_urls)
    doomed = plan_eviction(dirs, keep, time.time() if now is None else now,
                           max_idle_seconds(), max_bytes())
    freed, removed = 0, 0
    for d in doomed:
        try:
            shutil.rmtree(d.path)
        except OSError as exc:  # file đang bị khoá (Windows) → để lần sau
            print(f"[CACHE] Bỏ qua {d.path.name}: {exc}", flush=True)
            continue
        freed += d.size
        removed += 1
    kept = sum(d.size for d in dirs) - freed
    return SweepResult(removed, freed, kept)
