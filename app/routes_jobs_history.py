"""API endpoint for the "recent single-video jobs" dashboard list.

See `app/jobs_store.py` for the underlying persistence (mirrors the
`app/course_batches.py` pattern). This module is intentionally read-only:
"redoing" an interrupted job is just the frontend resubmitting the saved
URL + settings to the existing `POST /api/jobs` endpoint with
`use_cache=on` — no new job-creation logic needed here.
"""
from __future__ import annotations

from fastapi import APIRouter

from app import jobs_store

router = APIRouter()


def _live_sync_manifest_is_complete(manifest: dict) -> bool:
    try:
        total = int(manifest.get("segments_total") or 0)
        ready = int(manifest.get("segments_ready") or 0)
    except (TypeError, ValueError):
        total = 0
        ready = 0
    if total > 0:
        return ready >= total
    segments = manifest.get("segments") or []
    return bool(segments) and all(bool(seg.get("ready")) for seg in segments if isinstance(seg, dict))


def _repair_stale_live_sync_entry(output_dir: str, entry: dict) -> dict:
    if entry.get("is_live"):
        return entry
    if entry.get("output_mode") != "live_sync":
        return entry
    if entry.get("status") in ("done", "error"):
        return entry

    from app import live_sync as _live_sync

    url = str(entry.get("url") or "").strip()
    if not url:
        return entry
    manifest = _live_sync.resolve_manifest_for_url(output_dir, url)
    if not manifest or not _live_sync_manifest_is_complete(manifest):
        return entry

    sync_id = str(manifest.get("sync_id") or "")
    entry["status"] = "done"
    entry["progress"] = 100
    entry["message"] = f"Live sync da san sang: {sync_id}" if sync_id else "Live sync da san sang"
    if sync_id:
        entry["live_sync"] = {
            "sync_id": sync_id,
            "audio_url": f"/api/live-sync/{sync_id}/audio",
            "manifest_url": f"/api/live-sync/{sync_id}/manifest",
            "cache_hit": False,
            "source_url": url,
        }
    return entry


@router.get("/api/jobs/history")
async def list_recent_jobs():
    from app.main import OUTPUT_DIR, jobs as _live_jobs

    idx = jobs_store.load_jobs_index(OUTPUT_DIR)
    items = []
    for job_id, summary in idx.items():
        entry = dict(summary)
        entry["is_live"] = job_id in _live_jobs
        entry = _repair_stale_live_sync_entry(OUTPUT_DIR, entry)
        items.append(entry)
    items.sort(key=lambda item: item.get("updated_at") or "", reverse=True)
    return {"jobs": items}


@router.get("/api/jobs/history/{job_id}")
async def get_recent_job(job_id: str):
    from app.main import OUTPUT_DIR, jobs as _live_jobs
    from fastapi import HTTPException

    snapshot = jobs_store.load_job_snapshot(OUTPUT_DIR, job_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="Job not found")
    snapshot = dict(snapshot)
    snapshot["is_live"] = job_id in _live_jobs
    snapshot = _repair_stale_live_sync_entry(OUTPUT_DIR, snapshot)
    return snapshot
