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
    from app.sources import resolve_profile
    profile = resolve_profile(url)
    vid = profile.extract_id(url)
    if vid:
        return f"{profile.prefix}_{vid}"
    if profile.name == "facebook":
        return "fb_" + hashlib.md5(url.encode()).hexdigest()[:10]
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
            # Cache toàn câu rỗng (từ một lần dịch hỏng trước bản vá) = không có cache.
            if t and any(str(x or "").strip() for x in t):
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


# ── Subtitles ──────────────────────────────────────────────────────────────────

def get_cached_subtitle(url: str, downloads_dir: str) -> Optional[str]:
    """Return cached subtitle file path (.vtt) for this URL if still on disk, else None."""
    try:
        vid = _video_id(url)
        with _LOCK:
            idx = _load_idx(downloads_dir)
        p = idx.get(vid, {}).get("subtitle")
        if p and os.path.isfile(p) and os.path.getsize(p) > 0:
            return p
    except Exception:
        pass
    return None


def save_subtitle_cache(url: str, subtitle_path: str, downloads_dir: str) -> None:
    """Record a subtitle file path (.vtt) in the cache."""
    try:
        vid = _video_id(url)
        sub_dir = os.path.join(_cache_dir(downloads_dir), "subtitles")
        os.makedirs(sub_dir, exist_ok=True)
        # Copy the subtitle file to cache directory to make it persistent
        cached_sub_path = os.path.join(sub_dir, f"{vid}.vtt")
        import shutil
        shutil.copy2(subtitle_path, cached_sub_path)
        # Without this, the copied file is never discoverable: get_cached_subtitle()
        # only ever looks at idx[vid]["subtitle"], never the filesystem directly.
        _update_idx(downloads_dir, vid, "subtitle", os.path.abspath(cached_sub_path))
    except Exception:
        pass


# ── TTS Cues Cache ─────────────────────────────────────────────────────────────

def _tts_cue_hash(text_vi: str, voice_slug: Optional[str], engine: str) -> str:
    """Return a stable MD5 hash representing this segment's TTS inputs."""
    payload = f"{text_vi.strip()}_{voice_slug or 'default'}_{engine}"
    return hashlib.md5(payload.encode("utf-8")).hexdigest()


def get_cached_tts_cue(
    downloads_dir: str,
    video_id: Optional[str],
    text_vi: str,
    voice_slug: Optional[str],
    engine: str,
) -> Optional[str]:
    """Retrieve path to a cached raw TTS WAV file if it exists and is valid."""
    if not video_id:
        return None
    if os.environ.get("TTS_CUE_CACHE", "1").strip() in ("0", "false", "no", "off"):
        return None

    h = _tts_cue_hash(text_vi, voice_slug, engine)
    path = os.path.join(downloads_dir, _SUBDIR, "tts", video_id, f"{h}.wav")
    if os.path.isfile(path) and os.path.getsize(path) > 0:
        try:
            import soundfile as sf
            info = sf.info(path)
            if info.duration > 0:
                # Đánh dấu "vừa dùng" để tts_cache_gc không xoá cache của một
                # video đang được lồng lại hoàn toàn từ cache (không ghi file mới).
                try:
                    os.utime(path, None)
                except OSError:
                    pass
                return path
        except Exception as e:
            print(f"[WARN] Cached cue {path} is invalid ({e}). Deleting.", flush=True)
            try:
                os.remove(path)
            except Exception:
                pass
    return None


def save_tts_cue_cache(
    downloads_dir: str,
    video_id: Optional[str],
    text_vi: str,
    voice_slug: Optional[str],
    engine: str,
    wav_path: str,
) -> Optional[str]:
    """Copy a generated wav_path to the persistent TTS cache directory."""
    if not video_id:
        return None
    if os.environ.get("TTS_CUE_CACHE", "1").strip() in ("0", "false", "no", "off"):
        return None
    if not os.path.isfile(wav_path) or os.path.getsize(wav_path) == 0:
        return None

    h = _tts_cue_hash(text_vi, voice_slug, engine)
    cache_dir = os.path.join(downloads_dir, _SUBDIR, "tts", video_id)
    os.makedirs(cache_dir, exist_ok=True)
    dst_path = os.path.join(cache_dir, f"{h}.wav")

    # Atomic copy: write to temp and rename
    tmp_dst = dst_path + ".tmp"
    import shutil
    try:
        shutil.copyfile(wav_path, tmp_dst)
        os.replace(tmp_dst, dst_path)
        return dst_path
    except Exception as e:
        print(f"[WARN] Failed to cache TTS cue atomically: {e}", flush=True)
        if os.path.exists(tmp_dst):
            try:
                os.remove(tmp_dst)
            except Exception:
                pass
    return None

