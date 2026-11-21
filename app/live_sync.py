"""Persistent live-sync artifacts for browser-companion narration."""
from __future__ import annotations

import bisect
import hashlib
import json
import logging
import math
import os
import re
import shutil
import subprocess
import threading
import time as _time
import traceback
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, urlparse, urlunparse

import numpy as np
from pydub import AudioSegment

from app.downloader import is_youtube_url, is_facebook_url, extract_facebook_video_id
from app.dub_helpers import compute_anti_drift_placement


SYNC_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


@dataclass(frozen=True)
class LiveSyncKey:
    lecture_id: str
    settings_hash: str
    sync_id: str
    source_prefix: str = "ud"


def extract_video_id(url: str, source: Optional[str] = None) -> tuple[Optional[str], str]:
    """Return (video_id, source_prefix) for a lecture/video URL."""
    from app.sources import resolve_profile
    profile = resolve_profile(url, source)
    if profile.name == "generic":
        return None, "web"
    return profile.extract_id(url), profile.prefix


def extract_lecture_id(url: str) -> Optional[str]:
    """Deprecated alias for extract_video_id(url)[0]; kept for compatibility."""
    return extract_video_id(url)[0]


def source_host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def normalize_lecture_url(url: str) -> str:
    """Normalize a lecture/video URL for local lookup."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return (url or "").strip()
    host = (parsed.hostname or "").lower()
    if not parsed.scheme or not host:
        return (parsed.path or url or "").strip().rstrip("/")
    path = (parsed.path or "").rstrip("/")
    
    from app.sources import resolve_profile
    profile = resolve_profile(url)

    if profile.name == "linkedin_learning":
        # Bo duoi -<ma-so bai giang> khoi segment cuoi cua path de dang URL
        # co/khong co ma-so tro ve cung mot ban (xem app/sources.py).
        from app.sources import _strip_linkedin_lecture_suffix
        segments = path.split("/")
        if segments:
            segments[-1] = _strip_linkedin_lecture_suffix(segments[-1])
            path = "/".join(segments)

    query = ""
    if profile.name in ("youtube", "facebook"):
        video_id = parse_qs(parsed.query).get("v")
        if video_id:
            query = f"v={video_id[0]}"
    elif profile.name == "generic":
        params = parse_qs(parsed.query)
        tracking_params = {
            "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
            "fbclid", "gclid", "rcm", "igsh", "share_id", "share_type", "share_item"
        }
        filtered = {}
        for k, v in params.items():
            if k.lower() not in tracking_params and v:
                filtered[k] = v[0]
        if filtered:
            import urllib.parse
            query_parts = []
            for k, v in sorted(filtered.items()):
                k_enc = urllib.parse.quote(k, safe="-_.~!*'()")
                v_enc = urllib.parse.quote(v, safe="-_.~!*'()")
                query_parts.append(f"{k_enc}={v_enc}")
            query = "&".join(query_parts)
            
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
    # Atomic write (unique tmp per writer + os.replace), never a direct
    # open("w") on the final path: during progressive streaming this file is
    # rewritten several times PER SEGMENT from worker callbacks, and two
    # interleaved truncate-then-write passes used to leave a torn file
    # (valid JSON + trailing garbage) that load_manifest rejected — the
    # video's dub silently vanished from the extension's resolver.
    tmp_path = target_dir / f"manifest.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with tmp_path.open("w", encoding="utf-8") as handle:
            json.dump(public_manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)
        os.replace(tmp_path, manifest_path)
    except OSError:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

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


def _read_manifest_json(manifest_path: Path) -> Optional[dict[str, Any]]:
    if not manifest_path.is_file():
        return None
    try:
        with manifest_path.open("r", encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return None
    try:
        manifest = json.loads(text)
    except json.JSONDecodeError:
        # Salvage a torn file from the pre-atomic-write era: interleaved
        # truncate-then-write passes left a complete JSON document followed
        # by trailing garbage. The first document is intact — use it instead
        # of silently dropping the whole dub from the resolver. A file
        # truncated MID-document stays unrecoverable and still returns None.
        try:
            manifest, _ = json.JSONDecoder().raw_decode(text)
        except json.JSONDecodeError:
            return None
    return manifest if isinstance(manifest, dict) else None


def load_manifest(output_dir: str | os.PathLike, sync_id: str) -> Optional[dict[str, Any]]:
    target_dir = artifact_dir(output_dir, sync_id)
    if target_dir is None:
        return None
    manifest_path = target_dir / "manifest.json"
    manifest = _read_manifest_json(manifest_path)
    if manifest is None:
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
    manifest = load_manifest(output_dir, sync_id)
    # Manifest không có câu nào được dịch là bản câm của một lần dịch hỏng —
    # dùng lại nó sẽ "xong" ngay mà không có tiếng. Coi như chưa có cache.
    if manifest and not manifest_has_translations(manifest):
        return None
    return manifest


def manifest_has_translations(manifest: dict[str, Any]) -> bool:
    segments = manifest.get("segments") or []
    if not segments:
        return True
    return any(str(seg.get("translation") or "").strip() for seg in segments)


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

    # Cung NEN TANG la du: youtu.be, m.youtube.com, youtube.com va www.youtube.com
    # la cung mot video. Van so host cho cac nen tang rieng theo to chuc
    # (Udemy Business: moi tenant mot subdomain, id bai giang chi duy nhat trong tenant).
    from app.sources import resolve_profile
    wanted_profile = resolve_profile(url).name
    manifest_profile = resolve_profile(source_url).name if source_url else ""
    if wanted_profile == "youtube" and manifest_profile in ("youtube", ""):
        return True
    wanted_host = source_host(url)
    manifest_host = source_host(source_url)
    return not manifest_host or not wanted_host or manifest_host == wanted_host


def _manifest_mtime(manifest: dict[str, Any]) -> float:
    manifest_path = manifest.get("manifest_path")
    try:
        return Path(str(manifest_path)).stat().st_mtime if manifest_path else 0.0
    except OSError:
        return 0.0


def _scan_manifests_for_url(
    output_dir: str | os.PathLike,
    url: str,
) -> list[tuple[float, dict[str, Any]]]:
    """All artifact-dir manifests matching *url*, as (mtime, manifest) pairs."""
    root = live_sync_root(output_dir)
    if not root.is_dir():
        return []

    matches: list[tuple[float, dict[str, Any]]] = []
    for child in root.iterdir():
        if not child.is_dir():
            continue
        summary = _url_summary(child)
        if summary is None or not _manifest_matches_url(summary, url):
            continue
        manifest = load_manifest(output_dir, child.name)
        if manifest and _manifest_matches_url(manifest, url):
            matches.append((_manifest_mtime(manifest), manifest))
    return matches


# Per-artifact-dir URL fields, keyed by the manifest file's (mtime_ns, size).
# The extension resolves every few seconds and a full parse of ~500 manifests
# (some hundreds of KB) took ~5s — longer than its 3s sidecar timeout, so every
# resolve was aborted and retried on the TTS-busy main server. Only manifests
# whose URL fields match are fully loaded (and validated) now.
_URL_SUMMARY_CACHE: dict[str, tuple[tuple[int, int], Optional[dict[str, str]]]] = {}


def _url_summary(child: Path) -> Optional[dict[str, str]]:
    try:
        stat = (child / "manifest.json").stat()
    except OSError:
        return None
    stamp = (stat.st_mtime_ns, stat.st_size)
    key = str(child)
    cached = _URL_SUMMARY_CACHE.get(key)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    # Raw JSON only: validity (audio file present, safe paths) is checked by
    # load_manifest for the few dirs that match, so it is never cached stale.
    manifest = _read_manifest_json(child / "manifest.json")
    summary = None if manifest is None else {
        "source_url": str(manifest.get("source_url") or ""),
        "lecture_id": str(manifest.get("lecture_id") or ""),
    }
    _URL_SUMMARY_CACHE[key] = (stamp, summary)
    return summary


def manifest_is_complete(manifest: dict[str, Any]) -> bool:
    """Complete only when ready cues are also present in the served audio.

    Older manifests without progressive flags remain complete by default.
    """
    if any(
        segment.get("voiced") and segment.get("in_audio") is False
        for segment in (manifest.get("segments") or [])
    ):
        return False
    total = manifest.get("segments_total")
    ready = manifest.get("segments_ready")
    if total is None or ready is None:
        return True
    try:
        return float(ready) >= float(total)
    except (TypeError, ValueError):
        return True


def resolve_manifest_for_url(
    output_dir: str | os.PathLike,
    url: str,
    is_active: Optional[Callable[[str], bool]] = None,
) -> Optional[dict[str, Any]]:
    """Find the best saved live-sync manifest for a Udemy lecture or YouTube video URL.

    Gathers every matching artifact (index keys + directory scan) and ranks:
    1. a job actively streaming right now (*is_active(sync_id)* true),
    2. complete manifests,
    3. incomplete leftovers (cancelled/crashed jobs — "zombies"),
    newest first within each tier. Without ranking, a cancelled rebuild's
    zombie manifest (ready stuck below total forever) kept winning via the
    index and pause-gated the extension indefinitely, even when a complete
    older build for the same video sat right next to it.
    """
    candidates: list[tuple[float, dict[str, Any]]] = []
    seen: set[str] = set()

    for sync_id in _candidate_sync_ids_from_index(output_dir, url):
        manifest = load_manifest(output_dir, sync_id)
        if manifest and _manifest_matches_url(manifest, url):
            sid = str(manifest.get("sync_id") or sync_id)
            if sid not in seen:
                seen.add(sid)
                candidates.append((_manifest_mtime(manifest), manifest))

    for mtime, manifest in _scan_manifests_for_url(output_dir, url):
        sid = str(manifest.get("sync_id") or "")
        if sid and sid not in seen:
            seen.add(sid)
            candidates.append((mtime, manifest))

    if not candidates:
        return None

    def rank(item: tuple[float, dict[str, Any]]) -> tuple[int, float]:
        mtime, manifest = item
        sid = str(manifest.get("sync_id") or "")
        if is_active is not None and sid and is_active(sid):
            tier = 0
        elif manifest_is_complete(manifest):
            tier = 1
        else:
            tier = 2
        return (tier, -mtime)

    candidates.sort(key=rank)
    return candidates[0][1]


def resolve_manifests_for_urls(
    output_dir: str | os.PathLike,
    urls: list[str],
    is_active: Optional[Callable[[str], bool]] = None,
) -> dict[str, dict[str, Any]]:
    """Batched resolve_manifest_for_url: scans the live-sync artifact tree
    ONCE and resolves every url in *urls* from that single pass.

    resolve_manifest_for_url is O(M) per call (M = number of saved
    manifests) because it walks the whole artifact directory. Calling it
    once per stale job-history entry (routes_jobs_history.py used to) turned
    a single /api/jobs/history request into O(N*M) directory scans, each
    doing a real stat/resolve syscall per manifest — with enough stale
    entries and manifests this alone stalled the request for well over a
    minute (measured via py-spy, MainThread stuck inside load_manifest,
    2026-08-12). Same index + scan + rank logic as resolve_manifest_for_url,
    just shared across every url instead of repeated per url.
    """
    seen: set[str] = set()
    all_manifests: list[tuple[float, dict[str, Any]]] = []

    def _add(manifest: Optional[dict[str, Any]], fallback_id: str) -> None:
        if not manifest:
            return
        sid = str(manifest.get("sync_id") or fallback_id)
        if sid in seen:
            return
        seen.add(sid)
        all_manifests.append((_manifest_mtime(manifest), manifest))

    for url in urls:
        for sync_id in _candidate_sync_ids_from_index(output_dir, url):
            _add(load_manifest(output_dir, sync_id), sync_id)

    root = live_sync_root(output_dir)
    if root.is_dir():
        for child in root.iterdir():
            if not child.is_dir():
                continue
            summary = _url_summary(child)
            if summary is not None and any(url and _manifest_matches_url(summary, url) for url in urls):
                _add(load_manifest(output_dir, child.name), child.name)

    def rank(item: tuple[float, dict[str, Any]]) -> tuple[int, float]:
        mtime, manifest = item
        sid = str(manifest.get("sync_id") or "")
        if is_active is not None and sid and is_active(sid):
            tier = 0
        elif manifest_is_complete(manifest):
            tier = 1
        else:
            tier = 2
        return (tier, -mtime)

    result: dict[str, dict[str, Any]] = {}
    for url in urls:
        if not url:
            continue
        candidates = [item for item in all_manifests if _manifest_matches_url(item[1], url)]
        if not candidates:
            continue
        candidates.sort(key=rank)
        result[url] = candidates[0][1]
    return result


def public_manifest_payload(manifest: dict[str, Any], sync_id: Optional[str] = None) -> dict[str, Any]:
    """Manifest shaped for the browser extension: filesystem paths stripped,
    audio/manifest URLs attached. Shared by the main server AND the delivery
    sidecar so the two can never drift apart."""
    public_manifest = {
        key: value
        for key, value in manifest.items()
        if key not in {"audio_path", "manifest_path"}
    }
    resolved_sync_id = sync_id or str(public_manifest.get("sync_id") or "")
    public_manifest["audio_url"] = f"/api/live-sync/{resolved_sync_id}/audio"
    public_manifest["manifest_url"] = f"/api/live-sync/{resolved_sync_id}/manifest"
    return public_manifest


# ── Active-stream marks (cross-process is_active for the delivery sidecar) ──
# The main process registers its TTS scheduler in memory; the sidecar process
# can't see that, so the main process also stamps sync_ids into this file
# while their job is streaming. Timestamps let the sidecar ignore stale marks
# left behind by a crashed/killed server.

_ACTIVE_STREAMS_FILENAME = "active_streams.json"
ACTIVE_STREAM_MAX_AGE_S = 300.0


def _active_streams_path(output_dir: str | os.PathLike) -> Path:
    return live_sync_root(output_dir) / _ACTIVE_STREAMS_FILENAME


def _load_active_streams_raw(output_dir: str | os.PathLike) -> dict[str, float]:
    path = _active_streams_path(output_dir)
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        return {str(k): float(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return {}


def _save_active_streams(output_dir: str | os.PathLike, data: dict[str, float]) -> None:
    path = _active_streams_path(output_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(data, handle)
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def mark_stream_active(output_dir: str | os.PathLike, sync_id: str) -> None:
    """Best-effort: never raises — an active-mark failure must not fail a job."""
    try:
        data = _load_active_streams_raw(output_dir)
        data[str(sync_id)] = _time.time()
        _save_active_streams(output_dir, data)
    except Exception:
        pass


def mark_stream_inactive(output_dir: str | os.PathLike, sync_id: str) -> None:
    try:
        data = _load_active_streams_raw(output_dir)
        if data.pop(str(sync_id), None) is not None:
            _save_active_streams(output_dir, data)
    except Exception:
        pass


def load_active_stream_ids(
    output_dir: str | os.PathLike,
    max_age_s: float = ACTIVE_STREAM_MAX_AGE_S,
) -> set[str]:
    now = _time.time()
    return {
        sync_id
        for sync_id, stamped in _load_active_streams_raw(output_dir).items()
        if now - stamped <= max_age_s
    }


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


_EXPORT_EVENT_LOCK = threading.Lock()


def record_export_event(output_path: str | os.PathLike, phase: str, *, error=None, **details) -> None:
    """Keep export evidence beside the audio, including after job cleanup/restart."""
    out = Path(output_path)
    event = {"time": _time.time(), "phase": phase, "filename": out.name,
             "pid": os.getpid(), "thread_id": threading.get_ident(), **details}
    try:
        event["disk_free_bytes"] = shutil.disk_usage(out.parent).free
    except OSError:
        event["disk_free_bytes"] = None
    try:
        import psutil
        event["ram_available_bytes"] = psutil.virtual_memory().available
        event["process_rss_bytes"] = psutil.Process().memory_info().rss
    except Exception:
        pass
    if error is not None:
        event.update(error_type=type(error).__name__, message=str(error)[-32768:],
                     errno=getattr(error, "errno", None), winerror=getattr(error, "winerror", None),
                     stderr=str(getattr(error, "stderr", "") or "")[-32768:],
                     traceback="".join(traceback.format_exception(type(error), error, error.__traceback__))[-65536:])
    try:
        with _EXPORT_EVENT_LOCK:
            out.parent.mkdir(parents=True, exist_ok=True)
            with (out.parent / "export_events.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event, ensure_ascii=True) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
    except Exception:
        # A full/unwritable artifact disk must not mask the original failure.
        logging.getLogger(__name__).warning("Cannot persist export event: %s", event, exc_info=True)


def _validate_exported_audio(path: Path, expected_duration_ms: int) -> None:
    probe = getattr(AudioSegment, "ffprobe", "ffprobe")
    result = subprocess.run(
        [probe, "-v", "error", "-select_streams", "a:0", "-show_entries",
         "format=duration:stream=codec_type", "-of", "json", str(path)],
        capture_output=True, text=True, timeout=30, check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    metadata = json.loads(result.stdout)
    actual = float(metadata["format"]["duration"])
    if not metadata.get("streams") or not math.isfinite(actual) or abs(actual * 1000 - expected_duration_ms) > 150:
        raise RuntimeError(f"Audio duration mismatch: expected {expected_duration_ms}ms, got {actual}s")


def _atomic_export_audio(
    segment: AudioSegment, out: Path, fmt: str, parameters: Optional[list[str]] = None,
    expected_duration_ms: Optional[int] = None,
) -> None:
    """Export *segment* to *out* via a uniquely-named temp file + atomic replace.

    Unique per call, not just per output path: several callers can race to
    export the SAME audio.mp3 around the same time (much more likely now that
    shared-session TTS finishes several cues close together). A shared ".tmp"
    name meant concurrent callers could each `export()` on top of one
    another's temp file, so a later caller's `replace()` could hit
    FileNotFoundError against a temp file an earlier caller had already
    consumed. Each call writes its own temp file; only the final `replace()`
    onto the shared destination is contended, which IS safe under concurrent
    access (last writer wins, no exception) — Path.replace() (unlike
    Path.rename()) atomically overwrites an existing destination on BOTH
    POSIX and Windows.
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    temp_out = out.with_suffix(out.suffix + f".{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp")
    record_export_event(out, "encode_start", duration_ms=len(segment), pcm_bytes=len(segment.raw_data))
    try:
        segment.export(temp_out, format=fmt, parameters=parameters)
    except Exception as exc:
        record_export_event(out, "export_error", stage="encode", error=exc)
        raise
    record_export_event(out, "encode_complete", bytes_written=temp_out.stat().st_size)
    if expected_duration_ms is not None:
        record_export_event(out, "validation_start", expected_duration_ms=expected_duration_ms)
        try:
            _validate_exported_audio(temp_out, expected_duration_ms)
        except Exception as exc:
            record_export_event(out, "export_error", stage="validation", error=exc)
            raise
        record_export_event(out, "validation_complete", expected_duration_ms=expected_duration_ms)

    # PermissionError (WinError 5 "Access is denied") happens when another
    # handle has *out* open — the dominant real case is /api/live-sync/.../
    # audio's FileResponse (Starlette) streaming this exact file to a
    # browser: Windows doesn't grant FILE_SHARE_DELETE by default, so a
    # client mid-download blocks Path.replace() until the response finishes
    # or the connection drops. A slow/normal download can hold the handle
    # for several seconds, so the retry budget must cover that, not just a
    # brief lock — 5 attempts x 0.2s (1s total) measured too short in
    # production once faster exports made this race easy to hit. Backoff
    # ramps up to 1s/attempt, capped, for up to ~12s total before giving up.
    max_attempts = 15
    for attempt in range(max_attempts):
        try:
            temp_out.replace(out)
            record_export_event(out, "replace_complete", attempt=attempt + 1)
            return
        except PermissionError as e:
            record_export_event(out, "replace_retry", attempt=attempt + 1, error=e)
            if attempt == max_attempts - 1:
                record_export_event(out, "export_error", stage="replace", error=e)
                try:
                    temp_out.unlink(missing_ok=True)
                except Exception:
                    pass
                raise e
            _time.sleep(min(0.2 * (attempt + 1), 1.0))
        except Exception as e:
            record_export_event(out, "export_error", stage="replace", error=e)
            try:
                temp_out.unlink(missing_ok=True)
            except Exception:
                pass
            raise e


def _progressive_encode_params(fmt: str, final: bool) -> Optional[list[str]]:
    """Faster LAME mode for progressive (non-final) mp3 exports.

    Measured 2026-09-28: a 50-min timeline encoded in 16.5s at the default
    quality vs 7.6s at compression_level 7 (same CBR size); under live TTS
    load the default took ~55s, i.e. the viewer waited that long after their
    cue was placed. The final export keeps the default and replaces every
    progressive file. LIVE_SYNC_PROGRESSIVE_MP3_Q="" disables this.
    """
    level = os.environ.get("LIVE_SYNC_PROGRESSIVE_MP3_Q", "7").strip()
    if final or fmt != "mp3" or not level:
        return None
    return ["-compression_level", level]


def _apply_fade(samples: np.ndarray, fade_samples: int) -> np.ndarray:
    """Linear fade-in/out at the edges of *samples* (declick + soften seams).

    No-op if the clip is too short to fit two fades of this length.
    """
    if fade_samples <= 0 or len(samples) < 2:
        return samples
    n = min(fade_samples, len(samples) // 2)
    if n <= 0:
        return samples
    samples = samples.copy()
    samples[:n] *= np.linspace(0.0, 1.0, n)
    samples[-n:] *= np.linspace(1.0, 0.0, n)
    return samples


class TimelineAccumulator:
    """Persistent in-memory audio buffer for progressive live-sync export.

    Decodes and places each TTS clip exactly ONCE (when it first becomes
    available) into a pre-allocated numpy buffer, instead of the old
    approach of decoding + overlaying every completed clip from scratch on
    every periodic export call. The old approach scaled O(n) work per call /
    O(n^2) over a whole run: pydub's AudioSegment is immutable, so
    `timeline.overlay(clip)` allocates a full copy of the (growing) timeline
    on every single clip placement. Measured on the real 336-cue video: export
    cost went from ~0.13s at 8 placed clips to ~17.9s at 320 — a real,
    non-linear cliff around n~160-200 (RAM pressure from repeated full-buffer
    copies), not a hypothesis.

    Clips are PLACED as soon as they decode, in whatever order workers
    finish — including far ahead of the contiguous frontier, which is what
    `/prioritize` produces for a viewer who starts/seeks mid-video (before
    2026-09-28 such a clip waited until every earlier index was placed, so a
    mid-video viewer heard nothing until the frontier from 0 reached them).
    Each clip's position is compute_anti_drift_placement against the end of
    its nearest PLACED predecessor. When a missing predecessor arrives later
    and changes that end, the successors are re-placed (subtract + re-add)
    until one lands where it already was — so once every cue is in, the
    buffer is identical to strict index-order placement. Source cues from
    auto-generated captions routinely TOUCH with zero gap
    (`end[i] == start[i+1]`), and TTS Vietnamese commonly runs longer than
    its English slot — without the anti-overlap shift an overrunning clip is
    mixed additively on top of the next cue ("two people talking over each
    other"). Samples are kept only for clips beyond the contiguous frontier
    (`_next_idx`): below it every predecessor is final, so nothing can move.

    Also applies a small loudness EMA (keeps adjacent cues within a bounded
    dB of a running average) and a short edge fade — live-sync passes no
    prosody_ctx/performance_plan, so none of prosody.py's per-cue loudness
    matching runs here; this is a lightweight substitute scoped to what an
    accumulator can do without the original English audio.

    Thread-safe for concurrent `add_new_clips` + `export_to` calls from
    multiple TTS workers finishing around the same time.
    """

    def __init__(self, segments: list[dict[str, Any]], frame_rate: int = 24000):
        self._frame_rate = frame_rate
        # Placed OR sealed (done with nothing to place) — never decoded again.
        self._placed: set[int] = set()
        # Contiguous frontier: every index below it is placed or sealed.
        self._next_idx = 0
        self._placed_windows: dict[int, tuple[int, int]] = {}
        # Sorted placed indices, for nearest-predecessor/successor lookup.
        self._placed_order: list[int] = []
        # Only for placed indices >= _next_idx (may still be re-placed):
        # (source start_ms, orig_dur_ms, onset_ms, samples as added).
        self._movable: dict[int, tuple[int, int, float, np.ndarray]] = {}
        # idx -> ms shifted forward past its source start (overlap_shift only).
        self._shift_ms: dict[int, int] = {}
        # str(output path) -> indices that export actually contains.
        self._exported_contents: dict[str, frozenset] = {}
        self._loudness_ema_db: Optional[float] = None
        self._buffer_lock = threading.Lock()
        self._export_lock = threading.Lock()
        total_ms = max(1, _segment_end_ms(segments))
        n_samples = int(total_ms * frame_rate / 1000)
        self._buffer = np.zeros(n_samples, dtype=np.int32)

        # LIVE_SYNC_MIN_GAP_MS: small breathing pause inserted only when a
        # clip has to be shifted forward to avoid overlapping the previous
        # one — a dry narration track (no background bed to mask the seam)
        # reads as breathless at gap=0. Batch's overlay_segments passes 0
        # (its output mixes over the original audio bed, which masks seams).
        self._min_gap_ms = int(os.environ.get("LIVE_SYNC_MIN_GAP_MS", "80"))
        self._loudness_norm_enabled = os.environ.get("LIVE_SYNC_LOUDNESS_NORM", "1").strip() != "0"
        fade_ms = int(os.environ.get("LIVE_SYNC_FADE_MS", "15"))
        self._fade_samples = int(fade_ms * frame_rate / 1000)

    def _ensure_capacity(self, end_sample: int) -> None:
        if end_sample > len(self._buffer):
            self._buffer = np.concatenate(
                [self._buffer, np.zeros(end_sample - len(self._buffer), dtype=np.int32)]
            )

    def _normalize_loudness(self, samples: np.ndarray) -> np.ndarray:
        """Nudge *samples* toward an EMA of previously-placed cues' loudness,
        clamped to +/-3dB, then peak-limit. First cue sets the baseline with
        no adjustment. Skipped entirely if LIVE_SYNC_LOUDNESS_NORM=0."""
        if not self._loudness_norm_enabled or len(samples) == 0:
            return samples
        rms = float(np.sqrt(np.mean(samples ** 2)))
        if rms <= 0:
            return samples
        db = 20.0 * math.log10(rms / 32767.0)
        if self._loudness_ema_db is None:
            gain_db = 0.0
        else:
            gain_db = max(-3.0, min(3.0, self._loudness_ema_db - db))
        if gain_db != 0.0:
            samples = samples * (10.0 ** (gain_db / 20.0))
        new_db = db + gain_db
        self._loudness_ema_db = (
            new_db if self._loudness_ema_db is None
            else 0.3 * new_db + 0.7 * self._loudness_ema_db
        )
        peak = float(np.max(np.abs(samples))) if len(samples) else 0.0
        ceiling = 32767.0 * 0.99
        if peak > ceiling:
            samples = samples * (ceiling / peak)
        return samples

    def add_new_clips(
        self,
        results: list,
        completed_indices: Optional[set] = None,
        force_seal: bool = False,
    ) -> int:
        """Decode any newly-available clip and place it on the timeline right
        away (anti-overlap via compute_anti_drift_placement against its
        nearest placed predecessor, re-placing successors when that changes
        — see the class docstring). Returns count newly PLACED this call.

        *completed_indices*, when given, marks segment indices that are done
        — successful OR permanently failed — so the contiguous frontier can
        move past a failed cue instead of stalling forever waiting for it.
        Without it (back-compat), a segment counts as done only once its own
        result is non-None — a caller that never supplies this for a
        truly-failed cue stalls the frontier (and so the release of
        re-placement buffers), so production callers MUST track and pass it
        (see on_segment_done in main.py).

        Sealing (skip-forever) is only allowed for an index whose result in
        THIS call is falsy — i.e. a genuinely failed cue. An index that HAS
        a truthy result but couldn't be decoded yet (file still being
        written, transient read error) is never sealed by a periodic call;
        the frontier stops there and the next call retries the decode.
        This is what makes the accumulator immune to a caller passing a
        stale results snapshot alongside a fresher completed set — the
        root cause of the mass ready-but-silent-segments incident (58/143
        cues sealed silent on the fSq8TIY5T2A run, 2026-07-07).
        *force_seal* (the guaranteed final save only) overrides this so a
        permanently-undecodable file can't stall isFullyStreamed() forever —
        but it logs loudly, because it means real TTS audio was lost.
        """
        with self._buffer_lock:
            placed_count = 0
            for idx, result in enumerate(results):
                if idx in self._placed or not result:
                    continue
                decoded = self._decode_clip(result)
                if decoded is None:
                    continue
                start_ms, orig_dur_ms, onset_ms, samples = decoded
                samples = self._normalize_loudness(samples)
                samples = _apply_fade(samples, self._fade_samples)
                self._insert(idx, (start_ms, orig_dur_ms, onset_ms, samples.astype(np.int32)))
                placed_count += 1
            self._advance_frontier(results, completed_indices, force_seal)
        return placed_count

    def _decode_clip(self, result) -> Optional[tuple[int, int, float, np.ndarray]]:
        try:
            start_ms = max(0, int(result[0]))
            path = str(result[2])
        except (IndexError, TypeError, ValueError):
            return None
        if not path or not os.path.exists(path):
            return None
        try:
            clip = AudioSegment.from_file(path)
        except Exception:
            return None
        if clip.frame_rate != self._frame_rate:
            clip = clip.set_frame_rate(self._frame_rate)
        if clip.channels != 1:
            clip = clip.set_channels(1)
        samples = np.array(clip.get_array_of_samples(), dtype=np.float64)
        try:
            orig_dur_ms = int(result[1])
        except (IndexError, TypeError, ValueError):
            orig_dur_ms = int(len(samples) * 1000 / self._frame_rate)
        try:
            onset_ms = float(result[3]) if len(result) > 3 and result[3] is not None else 0.0
        except (TypeError, ValueError):
            onset_ms = 0.0
        return start_ms, orig_dur_ms, onset_ms, samples

    # "Previous end" for a clip with no placed predecessor. Sentinel, not 0:
    # with min_gap_ms > 0, "start_ms >= last_end_ms + min_gap_ms" would
    # otherwise force the very FIRST cue to shift forward by min_gap_ms even
    # though nothing precedes it. A large negative value guarantees any real
    # start_ms takes the snap/gap branch.
    _NO_PREDECESSOR_END_MS = -10**9

    def _predecessor_end_ms(self, pos: int) -> int:
        """End of the placed clip just before position *pos* in _placed_order."""
        if pos <= 0:
            return self._NO_PREDECESSOR_END_MS
        return self._placed_windows[self._placed_order[pos - 1]][1]

    def _mix(self, start_ms: int, samples: np.ndarray, sign: int) -> None:
        start_sample = int(start_ms * self._frame_rate / 1000)
        end_sample = start_sample + len(samples)
        if sign > 0:
            self._ensure_capacity(end_sample)
            self._buffer[start_sample:end_sample] += samples
        else:
            self._buffer[start_sample:end_sample] -= samples

    def _place_at(self, idx: int, pos: int, meta: tuple[int, int, float, np.ndarray]) -> bool:
        """(Re)compute idx's position from its predecessor; True if it moved."""
        start_ms, orig_dur_ms, onset_ms, samples = meta
        vi_dur_ms = int(len(samples) * 1000 / self._frame_rate)
        actual_start, reason = compute_anti_drift_placement(
            start_ms, orig_dur_ms, vi_dur_ms, onset_ms, self._predecessor_end_ms(pos),
            min_gap_ms=self._min_gap_ms,
        )
        old = self._placed_windows.get(idx)
        if old is not None and old[0] == actual_start:
            return False
        if old is not None:
            self._mix(old[0], samples, sign=-1)
        self._mix(actual_start, samples, sign=+1)
        self._placed_windows[idx] = (actual_start, actual_start + vi_dur_ms)
        if reason == "overlap_shift":
            self._shift_ms[idx] = max(0, actual_start - start_ms)
        else:
            self._shift_ms.pop(idx, None)
        return True

    def _insert(self, idx: int, meta: tuple[int, int, float, np.ndarray]) -> None:
        pos = bisect.bisect_left(self._placed_order, idx)
        self._placed_order.insert(pos, idx)
        self._placed.add(idx)
        self._movable[idx] = meta
        self._place_at(idx, pos, meta)
        # Ripple: a successor depends only on its predecessor's end, so the
        # first successor that does not move ends the cascade.
        for succ_pos in range(pos + 1, len(self._placed_order)):
            succ = self._placed_order[succ_pos]
            succ_meta = self._movable.get(succ)
            if succ_meta is None:
                # Below the frontier — impossible for a successor of a newly
                # inserted index; stop rather than guess its samples.
                break
            if not self._place_at(succ, succ_pos, succ_meta):
                break

    def _advance_frontier(self, results: list, completed_indices: Optional[set], force_seal: bool) -> None:
        n = len(results)
        while True:
            idx = self._next_idx
            if idx in self._placed_windows:
                self._movable.pop(idx, None)  # every predecessor is final now
                self._next_idx += 1
                continue
            is_done = (
                (completed_indices is not None and idx in completed_indices)
                or (completed_indices is None and idx < n and results[idx] is not None)
            )
            if not is_done:
                return
            has_result = idx < n and bool(results[idx])
            if has_result and not force_seal:
                # Truthy result but no decoded clip: the WAV wasn't readable
                # (yet). Don't seal — the next call retries the decode.
                # Sealing here would permanently silence real TTS audio.
                return
            if has_result:
                print(
                    f"[ERROR] live-sync: seal segment {idx} dù có kết quả TTS "
                    f"(file không decode được ở final pass) — audio bị mất",
                    flush=True,
                )
            self._placed.add(idx)
            self._next_idx += 1

    @property
    def placed_windows(self) -> dict[int, tuple[int, int]]:
        return dict(self._placed_windows)

    @property
    def stats(self) -> dict:
        return {
            "overlap_shifts": len(self._shift_ms),
            "total_shift_ms": sum(self._shift_ms.values()),
            "placed_count": len(self._placed_windows),
            "next_idx": self._next_idx,
        }

    @property
    def duration_ms(self) -> int:
        return int(len(self._buffer) * 1000 / self._frame_rate)

    # Short silent tail after the last placed clip so the audio element has a
    # little room past the frontier; also the minimum length of a placeholder.
    _FRONTIER_TAIL_MS = 1000

    def _frontier_samples(self) -> int:
        # Furthest placed END, not the contiguous frontier: a clip placed
        # ahead of it (viewer started mid-video) must be IN the served
        # file. Measured 2026-09-28: mp3 export costs ~3s per hour.
        furthest_ms = max((end for _, end in self._placed_windows.values()), default=0)
        frontier_ms = furthest_ms + self._FRONTIER_TAIL_MS
        return min(len(self._buffer), int(frontier_ms * self._frame_rate / 1000))

    def export_to(self, output_path: str | os.PathLike, force: bool = False) -> Optional[int]:
        """Encode the current buffer to *output_path*.

        Single-flight by default (force=False): if an export is already in
        progress, returns None immediately without blocking — the NEXT
        periodic call will pick up any clips placed meanwhile, so nothing is
        lost, and concurrent callers never stack up expensive encodes. Pass
        force=True for a guaranteed synchronous export (the final save).
        """
        acquired = self._export_lock.acquire(blocking=force)
        if not acquired:
            return None
        out = Path(output_path)
        stage = "snapshot"
        record_export_event(out, "snapshot_start", final=force, buffer_bytes=self._buffer.nbytes)
        try:
            with self._buffer_lock:
                # Progressive exports stop at the furthest placed clip (see
                # _frontier_samples): re-encoding the whole (silent) video
                # length on every export cost ~100s for a 3.5h video before
                # the first word was audible. The final export (force) writes
                # the full length. Return value stays the FULL duration so
                # the manifest's duration_seconds does not shrink.
                buffer = self._buffer if force else self._buffer[: self._frontier_samples()]
                clipped = np.empty(buffer.shape, dtype=np.int16)
                np.clip(buffer, -32768, 32767, out=clipped)
                # What THIS file contains, captured with the buffer copy. Read
                # after the encode instead, it also listed clips other workers
                # placed during the (tens of seconds, under TTS load) encode —
                # the manifest then claimed in_audio for sound the served file
                # did not have (seen live 2026-09-28: cue 468 "in" a 961s file).
                contents = frozenset(self._placed_windows)
            stage = "pcm"
            record_export_event(out, "snapshot_complete", final=force, pcm_bytes=clipped.nbytes,
                                exported_cues=len(contents))
            segment = AudioSegment(
                data=clipped.tobytes(), sample_width=2,
                frame_rate=self._frame_rate, channels=1,
            )
            stage = "encode_or_replace"
            fmt = out.suffix.lower().lstrip(".") or "mp3"
            _atomic_export_audio(segment, out, fmt, parameters=_progressive_encode_params(fmt, force),
                                 expected_duration_ms=len(segment) if force else None)
            self._exported_contents[str(out)] = contents
            record_export_event(out, "export_complete", final=force, exported_cues=len(contents))
            return self.duration_ms
        except Exception as exc:
            record_export_event(out, "export_error", stage=stage, final=force, error=exc)
            raise
        finally:
            self._export_lock.release()

    def exported_indices_for(self, output_path: str | os.PathLike) -> frozenset:
        """Segment indices contained in the file export_to wrote at *output_path*
        (empty if that export never completed)."""
        return self._exported_contents.get(str(Path(output_path)), frozenset())


def export_timeline_audio(
    segments: list[dict[str, Any]],
    results: list,
    output_path: str | os.PathLike,
    frame_rate: int = 24000,
    accumulator: Optional[TimelineAccumulator] = None,
    force: bool = False,
    completed_indices: Optional[set] = None,
) -> Optional[int]:
    """Overlay per-segment TTS files on a full timeline and export one audio file.

    When *accumulator* is given, only newly-available clips are decoded and
    placed into its persistent buffer (O(new clips) per call, not O(all
    clips so far)) — see TimelineAccumulator. Without one, falls back to the
    original full-rerender-from-scratch behavior (used by tests and any
    caller that doesn't maintain a persistent accumulator across calls) and
    always returns the exported duration.

    *force* only matters with an accumulator: False (default) is single-flight
    best-effort (safe to call from several racing periodic callbacks — a busy
    export is skipped, not queued); True blocks for a guaranteed synchronous
    export (used by the final save). A skipped export returns **None** —
    callers MUST NOT record the output path/version as written in that case
    (masking the skip behind ``accumulator.duration_ms`` used to let
    _build_manifest record a phantom audio file that was never written,
    which then forced inconsistent-snapshot exports from on_segment_start).
    ``force=True`` rejects missing/undecodable voiced cues, retaining them for
    retry rather than silently sealing away their audio.

    *completed_indices*, when given, is forwarded to the accumulator so a
    permanently-failed cue doesn't stall the sequential placement walk — see
    TimelineAccumulator.add_new_clips.
    """
    if accumulator is not None:
        accumulator.add_new_clips(
            results, completed_indices=completed_indices
        )
        if force:
            missing = {i for i, result in enumerate(results) if result} - set(accumulator.placed_windows)
            if missing:
                error = RuntimeError(f"Missing voiced cues in final audio: {sorted(missing)}")
                record_export_event(output_path, "export_error", stage="coverage", final=True,
                                    missing_indices=sorted(missing), error=error)
                raise error
        return accumulator.export_to(output_path, force=force)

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
    fmt = out.suffix.lower().lstrip(".") or "mp3"
    _atomic_export_audio(timeline, out, fmt)
    return len(timeline)
