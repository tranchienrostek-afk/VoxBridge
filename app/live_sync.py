"""Persistent live-sync artifacts for browser-companion narration."""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse, urlunparse

from pydub import AudioSegment

from app.downloader import is_youtube_url


SYNC_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


@dataclass(frozen=True)
class LiveSyncKey:
    lecture_id: str
    settings_hash: str
    sync_id: str
    source_prefix: str = "ud"


def extract_video_id(url: str, source: Optional[str] = None) -> tuple[Optional[str], str]:
    """Return (video_id, source_prefix) for a lecture/video URL.

    ``source_prefix`` is ``"yt"`` for YouTube, ``"ud"`` for Udemy. ``source``
    can be passed explicitly ("youtube"/"udemy"); otherwise it is auto-detected
    from the URL's host.
    """
    is_yt = source == "youtube" or (source is None and is_youtube_url(url))
    if is_yt:
        match = re.search(r"[?&]v=([A-Za-z0-9_-]{6,})", url) or re.search(
            r"youtu\.be/([A-Za-z0-9_-]{6,})", url
        )
        return (match.group(1) if match else None), "yt"
    match = re.search(r"/lecture/(\d+)", url)
    return (match.group(1) if match else None), "ud"


def extract_lecture_id(url: str) -> Optional[str]:
    """Deprecated alias for extract_video_id(url)[0]; kept for compatibility."""
    return extract_video_id(url)[0]


def source_host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def normalize_lecture_url(url: str) -> str:
    """Normalize a lecture/video URL for local lookup.

    Udemy: the lecture id lives in the path, so query/fragment are dropped
    entirely (unchanged from before). YouTube: the video id lives in the
    ``v`` query param, so it must be kept (everything else, e.g. ``list=``,
    ``t=`` playlist/timestamp params, is dropped) or every watch page would
    normalize to the same value regardless of which video it is.
    """
    try:
        parsed = urlparse(url)
    except ValueError:
        return (url or "").strip()
    host = (parsed.hostname or "").lower()
    if not parsed.scheme or not host:
        return (parsed.path or url or "").strip().rstrip("/")
    path = (parsed.path or "").rstrip("/")
    query = ""
    if is_youtube_url(url):
        video_id = parse_qs(parsed.query).get("v")
        if video_id:
            query = f"v={video_id[0]}"
    return urlunparse((parsed.scheme.lower(), host, path, "", query, ""))


def _url_index_key(url: str) -> str:
    return f"url:{normalize_lecture_url(url)}"


def _lecture_index_key(host: str, lecture_id: str) -> str:
    return f"lecture:{host}:{lecture_id}"


def _legacy_lecture_index_key(lecture_id: str) -> str:
    return f"lecture:{lecture_id}"


def _stable_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def build_settings_key(
    url: str,
    settings: dict[str, Any],
    source: Optional[str] = None,
) -> LiveSyncKey:
    """Build a deterministic artifact key for a lecture/video and audio settings."""
    video_id, prefix = extract_video_id(url, source=source)
    if not video_id:
        video_id = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        host = ""

    # NOTE: the "lecture_id" payload key name is preserved as-is (even though
    # it now also holds YouTube video ids) so existing Udemy settings_hash
    # values stay identical after this change.
    payload = {
        "host": host,
        "lecture_id": video_id,
        "settings": settings,
    }
    settings_hash = hashlib.sha256(_stable_json(payload).encode("utf-8")).hexdigest()[:16]
    return LiveSyncKey(
        lecture_id=video_id,
        settings_hash=settings_hash,
        sync_id=f"{prefix}_{video_id}_{settings_hash}",
        source_prefix=prefix,
    )


def live_sync_root(output_dir: str | os.PathLike) -> Path:
    return Path(output_dir).resolve() / "live_sync"


def artifact_dir(output_dir: str | os.PathLike, sync_id: str) -> Optional[Path]:
    if not SYNC_ID_RE.fullmatch(sync_id or ""):
        return None
    root = live_sync_root(output_dir)
    path = (root / sync_id).resolve()
    try:
        path.relative_to(root)
    except ValueError:
        return None
    return path


def index_path(output_dir: str | os.PathLike) -> Path:
    return live_sync_root(output_dir) / "index.json"


def load_index(output_dir: str | os.PathLike) -> dict:
    path = index_path(output_dir)
    if not path.is_file():
        return {}
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_index(output_dir: str | os.PathLike, index: dict) -> None:
    path = index_path(output_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(index, handle, ensure_ascii=False, indent=2, sort_keys=True)


def save_manifest(output_dir: str | os.PathLike, manifest: dict[str, Any]) -> Path:
    sync_id = str(manifest["sync_id"])
    target_dir = artifact_dir(output_dir, sync_id)
    if target_dir is None:
        raise ValueError("Invalid live-sync id")
    target_dir.mkdir(parents=True, exist_ok=True)

    manifest_path = target_dir / "manifest.json"
    public_manifest = dict(manifest)
    public_manifest.pop("audio_path", None)
    with manifest_path.open("w", encoding="utf-8") as handle:
        json.dump(public_manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)

    if manifest.get("lecture_id") and manifest.get("settings_hash"):
        idx = load_index(output_dir)
        idx[f"{manifest['lecture_id']}:{manifest['settings_hash']}"] = sync_id
        source_url = str(manifest.get("source_url") or "")
        lecture_id = str(manifest["lecture_id"])
        if source_url:
            host = source_host(source_url)
            idx[_url_index_key(source_url)] = sync_id
            if host:
                idx[_lecture_index_key(host, lecture_id)] = sync_id
            idx[_legacy_lecture_index_key(lecture_id)] = sync_id
        save_index(output_dir, idx)

    return manifest_path


def load_manifest(output_dir: str | os.PathLike, sync_id: str) -> Optional[dict[str, Any]]:
    target_dir = artifact_dir(output_dir, sync_id)
    if target_dir is None:
        return None
    manifest_path = target_dir / "manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        with manifest_path.open("r", encoding="utf-8") as handle:
            manifest = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(manifest, dict):
        return None

    audio_filename = str(manifest.get("audio_filename") or "")
    if not audio_filename or Path(audio_filename).name != audio_filename:
        return None
    audio_path = (target_dir / audio_filename).resolve()
    try:
        audio_path.relative_to(target_dir)
    except ValueError:
        return None
    if not audio_path.is_file():
        return None

    manifest["audio_path"] = str(audio_path)
    manifest["manifest_path"] = str(manifest_path.resolve())
    return manifest


def get_cached_manifest(
    output_dir: str | os.PathLike,
    url: str,
    settings: dict[str, Any],
    source: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    key = build_settings_key(url, settings, source=source)
    idx = load_index(output_dir)
    sync_id = idx.get(f"{key.lecture_id}:{key.settings_hash}", key.sync_id)
    return load_manifest(output_dir, sync_id)


def _candidate_sync_ids_from_index(
    output_dir: str | os.PathLike,
    url: str,
) -> list[str]:
    idx = load_index(output_dir)
    lecture_id, _ = extract_video_id(url)
    host = source_host(url)
    keys = [_url_index_key(url)]
    if lecture_id:
        if host:
            keys.append(_lecture_index_key(host, lecture_id))
        keys.append(_legacy_lecture_index_key(lecture_id))

    seen: set[str] = set()
    sync_ids: list[str] = []
    for key in keys:
        sync_id = idx.get(key)
        if isinstance(sync_id, str) and sync_id not in seen:
            seen.add(sync_id)
            sync_ids.append(sync_id)
    return sync_ids


def _manifest_matches_url(manifest: dict[str, Any], url: str) -> bool:
    source_url = str(manifest.get("source_url") or "")
    if source_url and normalize_lecture_url(source_url) == normalize_lecture_url(url):
        return True

    wanted_lecture, _ = extract_video_id(url)
    if not wanted_lecture:
        return False
    manifest_lecture = str(manifest.get("lecture_id") or "")
    if manifest_lecture != wanted_lecture:
        return False

    wanted_host = source_host(url)
    manifest_host = source_host(source_url)
    return not manifest_host or not wanted_host or manifest_host == wanted_host


def _scan_manifests_for_url(
    output_dir: str | os.PathLike,
    url: str,
) -> Optional[dict[str, Any]]:
    root = live_sync_root(output_dir)
    if not root.is_dir():
        return None

    matches: list[tuple[float, dict[str, Any]]] = []
    for child in root.iterdir():
        if not child.is_dir():
            continue
        manifest = load_manifest(output_dir, child.name)
        if manifest and _manifest_matches_url(manifest, url):
            manifest_path = manifest.get("manifest_path")
            try:
                modified = Path(str(manifest_path)).stat().st_mtime if manifest_path else 0.0
            except OSError:
                modified = 0.0
            matches.append((modified, manifest))

    if not matches:
        return None
    matches.sort(key=lambda item: item[0], reverse=True)
    return matches[0][1]


def resolve_manifest_for_url(
    output_dir: str | os.PathLike,
    url: str,
) -> Optional[dict[str, Any]]:
    """Find the best saved live-sync manifest for a Udemy lecture or YouTube video URL."""
    for sync_id in _candidate_sync_ids_from_index(output_dir, url):
        manifest = load_manifest(output_dir, sync_id)
        if manifest and _manifest_matches_url(manifest, url):
            return manifest
    return _scan_manifests_for_url(output_dir, url)


def file_sha256(path: str | os.PathLike) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _segment_end_ms(segments: list[dict[str, Any]]) -> int:
    end_seconds = 0.0
    for seg in segments:
        try:
            end_seconds = max(end_seconds, float(seg.get("end", 0.0)))
        except (TypeError, ValueError):
            continue
    return int(end_seconds * 1000)


def export_timeline_audio(
    segments: list[dict[str, Any]],
    results: list,
    output_path: str | os.PathLike,
    frame_rate: int = 24000,
) -> int:
    """Overlay per-segment TTS files on a full timeline and export one audio file."""
    max_end_ms = _segment_end_ms(segments)
    clips: list[tuple[int, AudioSegment]] = []

    for result in results:
        if not result:
            continue
        try:
            start_ms = max(0, int(result[0]))
            path = str(result[2])
        except (IndexError, TypeError, ValueError):
            continue
        if not path or not os.path.exists(path):
            continue
        clip = AudioSegment.from_file(path)
        clips.append((start_ms, clip))
        max_end_ms = max(max_end_ms, start_ms + len(clip))

    duration_ms = max(1, max_end_ms)
    timeline = AudioSegment.silent(duration=duration_ms, frame_rate=frame_rate)
    for start_ms, clip in clips:
        timeline = timeline.overlay(clip, position=start_ms)

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fmt = out.suffix.lower().lstrip(".") or "mp3"
    timeline.export(out, format=fmt)
    return len(timeline)
