"""Persistent snapshots for single-video jobs (not course batches).

Mirrors the load-whole-file/mutate/save-whole-file pattern in
`app/course_batches.py` (which mirrors `app/live_sync.py`) — no extra file
locking, one writer (the job's own progress callback) per job file.

This does NOT make a single job resumable mid-flight (no such checkpoint
exists in the pipeline — see CLAUDE.md). It only means a job's last-known
state survives a server restart, so the dashboard can show "bi gian doan"
instead of the job just vanishing, and offer a one-click "lam lai" (redo)
that resubmits the same URL/settings with `use_cache=True` so the existing
video/segment/translation caches skip already-completed stages.

Layout:
    output/jobs/
        index.json         # {job_id: summary_dict} — for fast listing
        <job_id>.json       # full snapshot (status, progress, settings to redo)
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

_SUBDIR = "jobs"


def jobs_root(output_dir: str) -> Path:
    return Path(output_dir).resolve() / _SUBDIR


def job_snapshot_path(output_dir: str, job_id: str) -> Path:
    return jobs_root(output_dir) / f"{job_id}.json"


def index_path(output_dir: str) -> Path:
    return jobs_root(output_dir) / "index.json"


def load_jobs_index(output_dir: str) -> dict:
    path = index_path(output_dir)
    if not path.is_file():
        return {}
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_jobs_index(output_dir: str, index: dict) -> None:
    path = index_path(output_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(index, handle, ensure_ascii=False, indent=2, sort_keys=True)


def _summary_from_snapshot(snapshot: dict) -> dict:
    return {
        "id": snapshot.get("id"),
        "url": snapshot.get("url"),
        "source_url": snapshot.get("source_url"),
        "output_mode": snapshot.get("output_mode"),
        "status": snapshot.get("status"),
        "progress": snapshot.get("progress"),
        "message": snapshot.get("message"),
        "created_at": snapshot.get("created_at"),
        "updated_at": snapshot.get("updated_at"),
        "error": snapshot.get("error"),
        "output_file": snapshot.get("output_file"),
        "youtube_url": snapshot.get("youtube_url"),
    }


def update_jobs_index(output_dir: str, snapshot: dict) -> None:
    idx = load_jobs_index(output_dir)
    idx[str(snapshot["id"])] = _summary_from_snapshot(snapshot)
    save_jobs_index(output_dir, idx)


def delete_job_snapshot(output_dir: str, job_id: str) -> None:
    """Remove a job's persisted snapshot file and its index entry."""
    path = job_snapshot_path(output_dir, job_id)
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    idx = load_jobs_index(output_dir)
    if idx.pop(str(job_id), None) is not None:
        save_jobs_index(output_dir, idx)


def load_job_snapshot(output_dir: str, job_id: str) -> Optional[dict]:
    path = job_snapshot_path(output_dir, job_id)
    if not path.is_file():
        return None
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def build_snapshot(job: Any) -> dict:
    """Build a persistable snapshot dict from a live `Job` instance.

    Only what's needed to (a) show status in a "recent jobs" list, and
    (b) resubmit the same job (URL + settings) after a server restart via
    `use_cache=True` — never cookies/tokens.
    """
    job_dict = job.to_dict()
    return {
        "id": job_dict["id"],
        "url": job_dict["url"],
        "source_url": getattr(job, "download_url", None) or job_dict["url"],
        "output_mode": job_dict["output_mode"],
        "status": job_dict["status"],
        "progress": job_dict["progress"],
        "message": job_dict["message"],
        "created_at": job_dict["created_at"],
        "updated_at": datetime.now().isoformat(),
        "error": job_dict.get("error"),
        "output_file": job_dict.get("output_file"),
        "subtitle_file": job_dict.get("subtitle_file"),
        "subtitle_ass_file": job_dict.get("subtitle_ass_file"),
        "subtitle_styled_video_file": job_dict.get("subtitle_styled_video_file"),
        "presentation_file": job_dict.get("presentation_file"),
        "combined_file": job_dict.get("combined_file"),
        "youtube_video_id": job_dict.get("youtube_video_id"),
        "youtube_url": job_dict.get("youtube_url"),
        "run_dir": getattr(job, "run_dir", None),
        "live_sync": job_dict.get("live_sync"),
        "settings": {
            "source": job.source,
            "tts_engine": job.tts_engine,
            "voice": job.voice,
            "content_mode": job.content_mode,
            "ai_auto": job.ai_auto,
            "auto_translate": job.auto_translate,
            "output_mode": job.output_mode,
            "create_presentation": getattr(job, "create_presentation", False),
        },
    }


def save_job_snapshot(output_dir: str, job: Any) -> dict:
    """Persist the current state of a live `Job` instance to disk."""
    snapshot = build_snapshot(job)
    path = job_snapshot_path(output_dir, snapshot["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(snapshot, handle, ensure_ascii=False, indent=2, sort_keys=True)
    update_jobs_index(output_dir, snapshot)
    return snapshot
