"""Đăng cả lô dịch (URL list / Coursera) lên YouTube rồi dọn file lớn của từng video.

Video trong lô là job live sync "tổng hợp" — không vào Lịch sử, nên nút YouTube
của job không dùng được. Ở đây: mỗi bài đã lồng tiếng xong → dựng bản đăng
(``routes_youtube.render_publish_video``) → upload → ghi ``youtube_url`` vào bài
và vào sổ ``youtube_published.json`` (chống đăng trùng giữa các lô) → xoá ngay
bản dựng, video gốc tải về, cache TTS và các mp3 trung gian. Chỉ giữ manifest +
mp3 giọng cuối (vài MB) để còn làm video sketchnote / live sync.
"""
from __future__ import annotations

import json
import os
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

REGISTRY_NAME = "youtube_published.json"
QUOTA_MARKERS = ("quotaexceeded", "uploadlimitexceeded", "dailylimitexceeded", "ratelimitexceeded", "quota")
MAX_CONSECUTIVE_ERRORS = 3
TTS_CACHE_IDLE_SECONDS = 24 * 3600


# ─── Sổ đã đăng ────────────────────────────────────────────────────────────

def registry_path(output_dir: str) -> Path:
    return Path(output_dir) / REGISTRY_NAME


def load_registry(output_dir: str) -> dict:
    try:
        with registry_path(output_dir).open(encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def record_published(output_dir: str, key: str, entry: dict) -> dict:
    registry = {**load_registry(output_dir), key: entry}
    path = registry_path(output_dir)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(registry, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return registry


# ─── Chọn bài cần đăng (thuần) ─────────────────────────────────────────────

def lectures_to_publish(state: dict, registry: dict, key_of) -> list[dict]:
    """Bài đã lồng tiếng xong, có sync_id, chưa đăng (theo bài hoặc theo sổ)."""
    todo = []
    for lecture in state.get("lectures") or []:
        if lecture.get("status") != "done" or not lecture.get("sync_id"):
            continue
        if lecture.get("youtube_url") or key_of(lecture.get("url") or "") in registry:
            continue
        todo.append(lecture)
    return sorted(todo, key=lambda lec: lec.get("order") or 0)


def is_batch_settled(state: dict) -> bool:
    """Không còn bài nào đang/sắp lồng tiếng → không cần chờ thêm bài mới."""
    return not any((lec.get("status") in ("pending", "running")) for lec in state.get("lectures") or [])


def needs_publish_resume(state: dict, registry: dict, key_of) -> bool:
    """Lô từng được bấm đăng (``youtube_publish`` lưu trong state) và còn việc:
    còn bài chưa đăng, hoặc (follow) còn bài đang/sắp lồng tiếng."""
    request = state.get("youtube_publish") or {}
    if not request:
        return False
    if lectures_to_publish(state, registry, key_of):
        return True
    return bool(request.get("follow")) and not is_batch_settled(state)


def is_quota_error(message: str) -> bool:
    text = (message or "").lower().replace(" ", "")
    return any(marker in text for marker in QUOTA_MARKERS)


def publish_title(state: dict, lecture: dict) -> str:
    course = (state.get("course_title") or "").split("·")
    course_hint = course[-1].strip() if len(course) > 1 else ""
    title = (lecture.get("title") or "").strip() or "Bài giảng"
    return f"{title} | {course_hint}" if course_hint else title


def publish_description(state: dict, lecture: dict) -> str:
    lines = ["Video được lồng tiếng Việt tự động, kèm phụ đề tiếng Việt."]
    if state.get("course_title"):
        lines.append(f"Khoá: {state['course_title']}")
    if lecture.get("url"):
        lines.append(f"Nguồn gốc: {lecture['url']}")
    return "\n".join(lines)


# ─── Dọn dẹp ───────────────────────────────────────────────────────────────

def _size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    if path.is_dir():
        return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    return 0


def _remove(path: Path) -> int:
    """Xoá file/thư mục, trả số byte giải phóng. Không ném lỗi (file đang mở trên Windows)."""
    freed = _size(path)
    try:
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()
        else:
            return 0
    except OSError as exc:
        print(f"[CLEANUP] không xoá được {path.name}: {exc}", flush=True)
        return 0
    return freed


def stale_audio_exports(art_dir: Path, keep_name: str) -> list[Path]:
    """Các mp3 xuất dần (audio_000001.mp3, …) trừ file manifest đang trỏ tới."""
    if not art_dir or not art_dir.is_dir() or not keep_name:
        return []
    return sorted(p for p in art_dir.glob("audio_*.mp3") if p.name != keep_name)


def prune_live_sync_artifact(output_dir: str, sync_id: str) -> int:
    from app import live_sync

    manifest = live_sync.load_manifest(output_dir, sync_id)
    art_dir = live_sync.artifact_dir(output_dir, sync_id)
    if not manifest or not art_dir or not live_sync.manifest_is_complete(manifest):
        return 0
    keep = str(manifest.get("audio_filename") or "")
    return sum(_remove(p) for p in stale_audio_exports(art_dir, keep))


def _drop_video_cache_entry(downloads_dir: str, url: str) -> int:
    """Xoá video gốc đã cache cho URL (nếu nằm trong downloads/) + mục trong index."""
    from app import cache

    freed = 0
    try:
        vid = cache._video_id(url)
    except Exception:
        return 0
    with cache._LOCK:
        idx = cache._load_idx(downloads_dir)
        entry = idx.get(vid) or {}
        video = entry.get("video")
        root = Path(downloads_dir).resolve()
        if video and Path(video).resolve().is_relative_to(root):
            freed += _remove(Path(video))
            parent = Path(video).parent
            # Chỉ xoá thư mục chứa khi nó đã rỗng — không bao giờ xoá thư mục dùng chung.
            if parent.resolve() != root and parent.is_dir() and not any(parent.iterdir()):
                _remove(parent)
        if "video" in entry:
            idx[vid] = {k: v for k, v in entry.items() if k != "video"}
            cache._save_idx(downloads_dir, idx)
    return freed


def tts_cache_dir(downloads_dir: str, url: str) -> Optional[Path]:
    from app import cache

    try:
        return Path(downloads_dir) / "_cache" / "tts" / cache._video_id(url)
    except Exception:
        return None


def cleanup_after_publish(output_dir: str, downloads_dir: str, sync_id: str, url: str, render_path: str) -> int:
    freed = 0
    for path in (Path(render_path), Path(render_path + ".json")):
        freed += _remove(path)
    freed += _remove(Path(downloads_dir) / f"youtube_{sync_id}")
    freed += _drop_video_cache_entry(downloads_dir, url)
    tts_dir = tts_cache_dir(downloads_dir, url)
    if tts_dir is not None:
        freed += _remove(tts_dir)
    freed += prune_live_sync_artifact(output_dir, sync_id)
    return freed


def idle_tts_cache_dirs(downloads_dir: str, keep_ids: Iterable[str], now: Optional[float] = None,
                        idle_seconds: int = TTS_CACHE_IDLE_SECONDS) -> list[Path]:
    """Thư mục cache TTS không ghi gì trong ``idle_seconds`` và không thuộc video đang chờ lồng."""
    root = Path(downloads_dir) / "_cache" / "tts"
    if not root.is_dir():
        return []
    now = time.time() if now is None else now
    keep = set(keep_ids)
    stale = []
    for folder in root.iterdir():
        if not folder.is_dir() or folder.name in keep:
            continue
        newest = max((p.stat().st_mtime for p in folder.iterdir()), default=folder.stat().st_mtime)
        if now - newest >= idle_seconds:
            stale.append(folder)
    return sorted(stale)


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")
