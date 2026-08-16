"""Persistent per-course batch state for whole-course auto-processing.

Mirrors the load-whole-file/mutate/save-whole-file pattern already used in
`app/live_sync.py` (`load_index`/`save_index`) — no extra file locking, since
in practice a single background loop writes per course while the dashboard
only reads, matching this codebase's existing "keep it simple" precedent.

Layout:
    output/course_batches/
        index.json                # {course_id: summary_dict} — for fast listing
        <course_id>.json          # full per-course state (settings + lectures)
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

_SUBDIR = "course_batches"
_STATUSES = {"pending", "running", "done", "error"}


def course_batches_root(output_dir: str) -> Path:
    return Path(output_dir).resolve() / _SUBDIR


def course_batch_path(output_dir: str, course_id: str) -> Path:
    return course_batches_root(output_dir) / f"{course_id}.json"


def index_path(output_dir: str) -> Path:
    return course_batches_root(output_dir) / "index.json"


def load_course_batches_index(output_dir: str) -> dict:
    path = index_path(output_dir)
    if not path.is_file():
        return {}
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_course_batches_index(output_dir: str, index: dict) -> None:
    path = index_path(output_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(index, handle, ensure_ascii=False, indent=2, sort_keys=True)


def _current_lecture(state: dict) -> Optional[dict]:
    for lecture in state.get("lectures", []):
        if lecture.get("status") == "running":
            return lecture
    return None


def _summary_from_state(state: dict) -> dict:
    lectures = state.get("lectures", [])
    counts = {"pending": 0, "running": 0, "done": 0, "error": 0}
    for lecture in lectures:
        status = lecture.get("status", "pending")
        counts[status] = counts.get(status, 0) + 1
    # "pending" count shown to the user means "not done yet" (pending + running),
    # matching what the dashboard table already labels "Dang cho".
    current = _current_lecture(state)
    return {
        "course_id": state.get("course_id"),
        "course_url": state.get("course_url"),
        "course_slug": state.get("course_slug"),
        "total_videos": len(lectures),
        "done": counts.get("done", 0),
        "error": counts.get("error", 0),
        "pending": counts.get("pending", 0) + counts.get("running", 0),
        "status": state.get("status", "pending"),
        "updated_at": state.get("updated_at"),
        "current_lecture_id": current.get("lecture_id") if current else None,
        "current_lecture_title": current.get("title") if current else None,
        "current_message": current.get("current_message") if current else None,
    }


def update_course_batches_index(output_dir: str, state: dict) -> None:
    idx = load_course_batches_index(output_dir)
    idx[str(state["course_id"])] = _summary_from_state(state)
    save_course_batches_index(output_dir, idx)


def load_course_batch(output_dir: str, course_id: str) -> Optional[dict]:
    path = course_batch_path(output_dir, course_id)
    if not path.is_file():
        return None
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def save_course_batch(output_dir: str, state: dict) -> None:
    state["updated_at"] = datetime.now().isoformat()
    path = course_batch_path(output_dir, state["course_id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, indent=2, sort_keys=True)
    update_course_batches_index(output_dir, state)


def settings_fingerprint(settings: dict[str, Any]) -> str:
    payload = json.dumps(settings, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _recompute_course_status(state: dict) -> str:
    statuses = {lecture.get("status", "pending") for lecture in state.get("lectures", [])}
    if not statuses or statuses == {"pending"}:
        return "pending"
    if statuses <= {"done"}:
        return "done"
    if "running" in statuses or "pending" in statuses:
        return "running"
    return "done"  # all done/error, nothing left pending


def set_lecture_status(
    output_dir: str,
    course_id: str,
    lecture_id: str,
    status: str,
    *,
    sync_id: Optional[str] = None,
    error: Optional[str] = None,
    course_status: Optional[str] = None,
) -> dict:
    """Load, mutate one lecture's status, recompute course status, save, return new state.

    Any non-running status clears the live progress fields so cancelled,
    failed, or completed lectures stop appearing as current work.
    """
    if status not in _STATUSES:
        raise ValueError(f"Invalid lecture status: {status}")
    if course_status is not None and course_status not in _STATUSES:
        raise ValueError(f"Invalid course status: {course_status}")
    state = load_course_batch(output_dir, course_id)
    if state is None:
        raise ValueError(f"No course batch found for course_id={course_id}")

    for lecture in state["lectures"]:
        if lecture["lecture_id"] == lecture_id:
            lecture["status"] = status
            lecture["sync_id"] = sync_id
            lecture["error"] = error
            lecture["updated_at"] = datetime.now().isoformat()
            if status != "running":
                lecture["current_stage"] = None
                lecture["current_message"] = None
            break
    else:
        raise ValueError(f"Lecture {lecture_id} not found in course {course_id}")

    state["status"] = course_status or _recompute_course_status(state)
    save_course_batch(output_dir, state)
    return state


def mark_lecture_running(output_dir: str, course_id: str, lecture_id: str) -> dict:
    """Mark a lecture as actively being processed right now (before calling
    into the live-sync pipeline), so the dashboard can show "which video is
    running" instead of a flat, unchanging "pending"."""
    state = load_course_batch(output_dir, course_id)
    if state is None:
        raise ValueError(f"No course batch found for course_id={course_id}")

    for lecture in state["lectures"]:
        if lecture["lecture_id"] == lecture_id:
            lecture["status"] = "running"
            lecture["error"] = None
            lecture["current_stage"] = "starting"
            lecture["current_message"] = "Dang bat dau xu ly..."
            lecture["updated_at"] = datetime.now().isoformat()
            break
    else:
        raise ValueError(f"Lecture {lecture_id} not found in course {course_id}")

    state["status"] = _recompute_course_status(state)
    save_course_batch(output_dir, state)
    return state


def set_lecture_progress(
    output_dir: str,
    course_id: str,
    lecture_id: str,
    stage: str,
    message: str,
) -> Optional[dict]:
    """Persist a live progress update (stage + human-readable message) for the
    lecture currently being processed. Silently ignores unknown course/lecture
    ids (defensive — progress callbacks must never crash the batch loop)."""
    state = load_course_batch(output_dir, course_id)
    if state is None:
        return None

    for lecture in state["lectures"]:
        if lecture["lecture_id"] == lecture_id:
            if lecture.get("status") not in ("done", "error"):
                lecture["current_stage"] = stage
                lecture["current_message"] = message
                lecture["updated_at"] = datetime.now().isoformat()
                save_course_batch(output_dir, state)
            return state
    return None


def new_course_batch_state(
    course_id: str,
    course_url: str,
    course_slug: str,
    source_host: str,
    cookie_ref: Optional[str],
    settings: dict[str, Any],
    lectures: list[dict],
) -> dict:
    """Build a fresh course-batch state dict for a first-time `POST /api/courses`."""
    return {
        "schema_version": 1,
        "course_id": str(course_id),
        "course_url": course_url,
        "course_slug": course_slug,
        "source_host": source_host,
        "created_at": datetime.now().isoformat(),
        "updated_at": datetime.now().isoformat(),
        "cookie_ref": cookie_ref,
        "settings": settings,
        "settings_fingerprint": settings_fingerprint(settings),
        "status": "pending",
        "lectures": lectures,
    }


def merge_new_lectures(state: dict, discovered_lectures: list[dict]) -> dict:
    """Merge freshly-discovered curriculum lectures into an existing course
    batch state, preserving the status of lectures already tracked (resume
    semantics — a course that grew new lectures since last run should not
    reset progress on the ones already done)."""
    existing_ids = {lecture["lecture_id"] for lecture in state["lectures"]}
    for lecture in discovered_lectures:
        if lecture["lecture_id"] not in existing_ids:
            state["lectures"].append(lecture)
    state["lectures"].sort(key=lambda item: item.get("order", 0))
    state["status"] = _recompute_course_status(state)
    return state
