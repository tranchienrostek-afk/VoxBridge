"""Persistent state for LinkedIn Learning whole-course manual-translation
batches: export a combined [n]-numbered transcript across every lecture,
accept one pasted combined Vietnamese translation, then dub every lecture
unattended.

Deliberately a SEPARATE namespace/module from `app/course_batches.py`
(Udemy's whole-course auto-translate batch) rather than reusing it — that
module's own state schema is source-agnostic, but the routes built on top of
it (`app/routes_courses.py`'s resume/cancel) hard-code `app.course_batch`
(always `source="udemy"`, always `ai_auto=True`). Sharing the same namespace
would let a LinkedIn course_id get resumed through the Udemy dashboard and
silently run the wrong pipeline. See app/course_batches.py for the pattern
this mirrors (load-whole-file/mutate/save-whole-file, no extra locking).

Layout:
    output/linkedin_translate_batches/
        index.json                # {course_id: summary_dict} — for fast listing
        <course_id>.json          # full per-course state (settings + lectures)
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

_SUBDIR = "linkedin_translate_batches"
_LECTURE_STATUSES = {"pending", "running", "done", "error"}


def translate_batches_root(output_dir: str) -> Path:
    return Path(output_dir).resolve() / _SUBDIR


def translate_batch_path(output_dir: str, course_id: str) -> Path:
    return translate_batches_root(output_dir) / f"{course_id}.json"


def index_path(output_dir: str) -> Path:
    return translate_batches_root(output_dir) / "index.json"


def load_translate_batches_index(output_dir: str) -> dict:
    path = index_path(output_dir)
    if not path.is_file():
        return {}
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_translate_batches_index(output_dir: str, index: dict) -> None:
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
    current = _current_lecture(state)
    return {
        "course_id": state.get("course_id"),
        "course_url": state.get("course_url"),
        "course_title": state.get("course_title"),
        "total_videos": len(lectures),
        "total_segments": state.get("total_segments", 0),
        "done": counts.get("done", 0),
        "error": counts.get("error", 0),
        "pending": counts.get("pending", 0) + counts.get("running", 0),
        "translation_status": state.get("translation_status", "awaiting_paste"),
        "status": state.get("status", "pending"),
        "updated_at": state.get("updated_at"),
        "current_lecture_id": current.get("lecture_id") if current else None,
        "current_lecture_title": current.get("title") if current else None,
        "current_message": current.get("current_message") if current else None,
    }


def update_translate_batches_index(output_dir: str, state: dict) -> None:
    idx = load_translate_batches_index(output_dir)
    idx[str(state["course_id"])] = _summary_from_state(state)
    save_translate_batches_index(output_dir, idx)


def load_translate_batch(output_dir: str, course_id: str) -> Optional[dict]:
    path = translate_batch_path(output_dir, course_id)
    if not path.is_file():
        return None
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def save_translate_batch(output_dir: str, state: dict) -> None:
    state["updated_at"] = datetime.now().isoformat()
    path = translate_batch_path(output_dir, state["course_id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, indent=2, sort_keys=True)
    update_translate_batches_index(output_dir, state)


def _recompute_course_status(state: dict) -> str:
    statuses = {lecture.get("status", "pending") for lecture in state.get("lectures", [])}
    if not statuses or statuses == {"pending"}:
        return "pending"
    if statuses <= {"done"}:
        return "done"
    if "running" in statuses or "pending" in statuses:
        return "running"
    return "done"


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
    if status not in _LECTURE_STATUSES:
        raise ValueError(f"Invalid lecture status: {status}")
    if course_status is not None and course_status not in _LECTURE_STATUSES:
        raise ValueError(f"Invalid course status: {course_status}")
    state = load_translate_batch(output_dir, course_id)
    if state is None:
        raise ValueError(f"No translate batch found for course_id={course_id}")

    for lecture in state["lectures"]:
        if lecture["lecture_id"] == lecture_id:
            lecture["status"] = status
            lecture["sync_id"] = sync_id
            lecture["error"] = error
            lecture["updated_at"] = datetime.now().isoformat()
            if status != "running":
                lecture["current_stage"] = None
                lecture["current_message"] = None
                lecture["current_progress"] = None
            break
    else:
        raise ValueError(f"Lecture {lecture_id} not found in course {course_id}")

    state["status"] = course_status or _recompute_course_status(state)
    save_translate_batch(output_dir, state)
    return state


def mark_lecture_running(output_dir: str, course_id: str, lecture_id: str) -> dict:
    state = load_translate_batch(output_dir, course_id)
    if state is None:
        raise ValueError(f"No translate batch found for course_id={course_id}")

    for lecture in state["lectures"]:
        if lecture["lecture_id"] == lecture_id:
            lecture["status"] = "running"
            lecture["error"] = None
            lecture["current_stage"] = "starting"
            lecture["current_message"] = "Dang bat dau xu ly..."
            lecture["current_progress"] = 0.0
            lecture["updated_at"] = datetime.now().isoformat()
            break
    else:
        raise ValueError(f"Lecture {lecture_id} not found in course {course_id}")

    state["status"] = _recompute_course_status(state)
    save_translate_batch(output_dir, state)
    return state


def set_lecture_progress(
    output_dir: str,
    course_id: str,
    lecture_id: str,
    stage: str,
    message: str,
    progress: Optional[float] = None,
) -> Optional[dict]:
    """Persist a live progress update. Silently ignores unknown course/lecture
    ids — progress callbacks must never crash the batch loop.

    `progress` (0-100, the job's own pct) lets the dashboard draw a per-video
    bar; None keeps the previous value."""
    state = load_translate_batch(output_dir, course_id)
    if state is None:
        return None

    for lecture in state["lectures"]:
        if lecture["lecture_id"] == lecture_id:
            if lecture.get("status") not in ("done", "error"):
                lecture["current_stage"] = stage
                lecture["current_message"] = message
                if isinstance(progress, (int, float)):
                    lecture["current_progress"] = max(0.0, min(100.0, float(progress)))
                lecture["updated_at"] = datetime.now().isoformat()
                save_translate_batch(output_dir, state)
            return state
    return None


def set_lecture_translation(
    output_dir: str,
    course_id: str,
    lecture_id: str,
    translation_text: str,
) -> dict:
    """Persist the locally-renumbered ``[n] text`` translation for one
    lecture — survives a server restart between import and the batch loop
    actually reaching that lecture (unlike the AI-auto Udemy batch, this
    translation is human-supplied and otherwise unrecoverable)."""
    state = load_translate_batch(output_dir, course_id)
    if state is None:
        raise ValueError(f"No translate batch found for course_id={course_id}")

    for lecture in state["lectures"]:
        if lecture["lecture_id"] == lecture_id:
            lecture["translation_text"] = translation_text
            break
    else:
        raise ValueError(f"Lecture {lecture_id} not found in course {course_id}")

    save_translate_batch(output_dir, state)
    return state


def lecture_match_key(url: str) -> str:
    """Khóa so khớp "cùng một video": id video của nguồn khi nguồn có bộ tách
    id (YouTube/Facebook giữ id trong query `?v=` — bỏ query sẽ làm mọi video
    trùng nhau), nếu không thì scheme+host+path (bỏ query tracking)."""
    from app.progress import sanitize_url_for_display
    from app.sources import resolve_profile

    try:
        profile = resolve_profile(url)
        video_id = profile.extract_id(url) if profile.name not in ("generic", "local") else None
    except Exception:
        video_id = None
    if video_id:
        return f"{profile.name}:{video_id}"
    return sanitize_url_for_display(url)


def find_imported_lecture_translation(output_dir: str, url: str) -> Optional[dict]:
    """Find an already-imported per-lecture translation for ``url`` from ANY
    whole-course translate batch, matching on scheme+host+path (query
    strings/fragments ignored via the same `sanitize_url_for_display`
    normalization `Job.url` already goes through) so a lesson URL that
    differs only by tracking query params (e.g. ``?resume=false&u=...``)
    still matches.

    Lets a live-sync job created OUTSIDE the batch orchestrator — the user
    resubmitting the main dub form for a lecture, or the browser extension
    creating a job as it navigates to that lecture's page — reuse a
    translation already supplied via the whole-course batch import instead
    of pausing to ask the user to paste "just this one video"'s translation
    again. Returns the lecture dict (with ``translation_text`` set) or
    ``None`` if no course/lecture matches or that lecture has no imported
    translation yet.
    """
    target = lecture_match_key(url or "")
    if not target:
        return None

    idx = load_translate_batches_index(output_dir)
    for course_id in idx:
        state = load_translate_batch(output_dir, course_id)
        if state is None:
            continue
        for lecture in state.get("lectures", []):
            if not lecture.get("translation_text"):
                continue
            if lecture_match_key(lecture.get("url") or "") == target:
                return lecture
    return None


def new_translate_batch_state(
    course_id: str,
    course_url: str,
    course_title: str,
    cookie_ref: Optional[str],
    settings: dict[str, Any],
    lectures: list[dict],
    total_segments: int,
) -> dict:
    """Build a fresh translate-batch state dict for a first-time export."""
    return {
        "schema_version": 1,
        "course_id": str(course_id),
        "course_url": course_url,
        "course_title": course_title,
        "source_host": "linkedin.com",
        "created_at": datetime.now().isoformat(),
        "updated_at": datetime.now().isoformat(),
        "cookie_ref": cookie_ref,
        "settings": settings,
        "translation_status": "awaiting_paste",
        "total_segments": total_segments,
        "status": "pending",
        "lectures": lectures,
    }
