"""
Checkpoint cache for the dubbing pipeline.

Stores: video MP4 path, segments list (Whisper/VTT), and translations (per
content_mode) — keyed by a stable video-ID derived from the URL.

Layout:
    downloads/_cache/
        index.json                       # { video_id: entry_dict }
        segments/<video_id>.json         # segment list with timing
        translations/<video_id>_<mode>.json  # translation string list

All public functions are thread-safe. All errors are swallowed (cache is
always optional — misses are treated like a cold cache, never like an error).
"""

import hashlib
import json
import os
import re
import threading
from typing import Optional

_SUBDIR = "_cache"
_LOCK = threading.Lock()


# ── Key derivation ─────────────────────────────────────────────────────────────

def _video_id(url: str) -> str:
    """Return a stable, short key for the video URL."""
    # YouTube: ?v=ID or youtu.be/ID
    m = re.search(r"[?&]v=([A-Za-z0-9_-]{6,})", url)
    if m:
        return f"yt_{m.group(1)}"
    m = re.search(r"youtu\.be/([A-Za-z0-9_-]{6,})", url)
    if m:
        return f"yt_{m.group(1)}"
    # Udemy lecture ID
    m = re.search(r"/lecture/(\d+)", url)
    if m:
        return f"ud_{m.group(1)}"
    return "h_" + hashlib.md5(url.encode()).hexdigest()[:10]


# ── Internal index helpers ─────────────────────────────────────────────────────

def _cache_dir(downloads_dir: str) -> str:
    d = os.path.join(downloads_dir, _SUBDIR)
    os.makedirs(d, exist_ok=True)
    return d


def _idx_path(downloads_dir: str) -> str:
    return os.path.join(_cache_dir(downloads_dir), "index.json")


def _load_idx(downloads_dir: str) -> dict:
    p = _idx_path(downloads_dir)
    if os.path.isfile(p):
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def _save_idx(downloads_dir: str, idx: dict) -> None:
    with open(_idx_path(downloads_dir), "w", encoding="utf-8") as f:
        json.dump(idx, f, ensure_ascii=False, indent=2)


def _update_idx(downloads_dir: str, vid: str, key: str, value: str) -> None:
    with _LOCK:
        idx = _load_idx(downloads_dir)
        idx.setdefault(vid, {})[key] = value
        _save_idx(downloads_dir, idx)


# ── Video ──────────────────────────────────────────────────────────────────────

def get_cached_video(url: str, downloads_dir: str) -> Optional[str]:
    """Return existing MP4 path for this URL if still on disk, else None."""
    try:
        vid = _video_id(url)
        with _LOCK:
            idx = _load_idx(downloads_dir)
        path = idx.get(vid, {}).get("video")
        if path and os.path.isfile(path) and os.path.getsize(path) > 10_000:
            return path
    except Exception:
        pass
    return None


def save_video_cache(url: str, video_path: str, downloads_dir: str) -> None:
    """Record a successfully downloaded video in the cache index."""
    try:
        vid = _video_id(url)
        _update_idx(downloads_dir, vid, "video", os.path.abspath(video_path))
    except Exception:
        pass


# ── Segments ───────────────────────────────────────────────────────────────────

def get_cached_segments(url: str, downloads_dir: str) -> Optional[list]:
    """Return cached segment list (with timing) for this URL, or None."""
    try:
        vid = _video_id(url)
        with _LOCK:
            idx = _load_idx(downloads_dir)
        p = idx.get(vid, {}).get("segments")
        if p and os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                segs = json.load(f)
            if segs:
                return segs
    except Exception:
        pass
    return None


def save_segments_cache(url: str, segments: list, downloads_dir: str) -> None:
    """Persist Whisper/VTT segment list to cache."""
    try:
        vid = _video_id(url)
        seg_dir = os.path.join(_cache_dir(downloads_dir), "segments")
        os.makedirs(seg_dir, exist_ok=True)
        seg_path = os.path.join(seg_dir, f"{vid}.json")
        with open(seg_path, "w", encoding="utf-8") as f:
            json.dump(segments, f, ensure_ascii=False)
        _update_idx(downloads_dir, vid, "segments", os.path.abspath(seg_path))
    except Exception:
        pass


# ── Translations ───────────────────────────────────────────────────────────────

def get_cached_translations(
    url: str, content_mode: str, downloads_dir: str
) -> Optional[list]:
    """Return cached translation string list for this URL + content_mode, or None."""
    try:
        vid = _video_id(url)
        key = f"trans_{content_mode}"
        with _LOCK:
            idx = _load_idx(downloads_dir)
        p = idx.get(vid, {}).get(key)
        if p and os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                t = json.load(f)
            if t:
                return t
    except Exception:
        pass
    return None


def save_translations_cache(
    url: str, content_mode: str, translations: list, downloads_dir: str
) -> None:
    """Persist translation list to cache, keyed by URL + content_mode."""
    try:
        vid = _video_id(url)
        t_dir = os.path.join(_cache_dir(downloads_dir), "translations")
        os.makedirs(t_dir, exist_ok=True)
        t_path = os.path.join(t_dir, f"{vid}_{content_mode}.json")
        with open(t_path, "w", encoding="utf-8") as f:
            json.dump(translations, f, ensure_ascii=False)
        key = f"trans_{content_mode}"
        _update_idx(downloads_dir, vid, key, os.path.abspath(t_path))
    except Exception:
        pass
