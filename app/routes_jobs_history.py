"""API endpoint for the "recent single-video jobs" dashboard list.

See `app/jobs_store.py` for the underlying persistence (mirrors the
`app/course_batches.py` pattern). This module is intentionally read-only:
"redoing" an interrupted job is just the frontend resubmitting the saved
URL + settings to the existing `POST /api/jobs` endpoint with
`use_cache=on` — no new job-creation logic needed here.
"""
from __future__ import annotations

import asyncio
import os
import shutil

from fastapi import APIRouter, HTTPException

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


def _needs_live_sync_repair(entry: dict) -> bool:
    return (
        not entry.get("is_live")
        and entry.get("output_mode") == "live_sync"
        and entry.get("status") not in ("done", "error")
    )


def _apply_live_sync_manifest(entry: dict, url: str, manifest: dict) -> dict:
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


def _repair_stale_live_sync_entry(output_dir: str, entry: dict) -> dict:
    if not _needs_live_sync_repair(entry):
        return entry

    from app import live_sync as _live_sync

    url = str(entry.get("url") or "").strip()
    if not url:
        return entry
    manifest = _live_sync.resolve_manifest_for_url(output_dir, url)
    return _apply_live_sync_manifest(entry, url, manifest) if manifest else entry


def _build_recent_jobs_list(output_dir: str, live_job_ids: set) -> list[dict]:
    from app import live_sync as _live_sync

    idx = jobs_store.load_jobs_index(output_dir)
    entries = []
    stale_urls = []
    for job_id, summary in idx.items():
        entry = dict(summary)
        entry["is_live"] = job_id in live_job_ids
        entries.append(entry)
        if _needs_live_sync_repair(entry):
            url = str(entry.get("url") or "").strip()
            if url:
                stale_urls.append(url)

    # One directory scan shared across every stale entry instead of one scan
    # PER entry — see resolve_manifests_for_urls' docstring for the incident
    # this fixes (a single request stalling the whole server for over a
    # minute, 2026-08-12).
    manifests_by_url = (
        _live_sync.resolve_manifests_for_urls(output_dir, stale_urls) if stale_urls else {}
    )

    items = []
    for entry in entries:
        if _needs_live_sync_repair(entry):
            url = str(entry.get("url") or "").strip()
            entry = _apply_live_sync_manifest(entry, url, manifests_by_url.get(url))
        items.append(entry)
    items.sort(key=lambda item: item.get("updated_at") or "", reverse=True)
    return items


@router.get("/api/jobs/history")
async def list_recent_jobs():
    from app.main import OUTPUT_DIR, jobs as _live_jobs

    # The repair scan does synchronous filesystem I/O (directory walk + path
    # resolution) — run it in the executor so it can't block every other
    # request on the server while it works (measured via py-spy: MainThread
    # stuck inside load_manifest -> pathlib.resolve, 2026-08-12).
    loop = asyncio.get_running_loop()
    items = await loop.run_in_executor(
        None, _build_recent_jobs_list, OUTPUT_DIR, set(_live_jobs.keys())
    )
    return {"jobs": items}


@router.get("/api/jobs/history/{job_id}")
async def get_recent_job(job_id: str):
    from app.main import OUTPUT_DIR, jobs as _live_jobs

    snapshot = jobs_store.load_job_snapshot(OUTPUT_DIR, job_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="Job not found")
    snapshot = dict(snapshot)
    snapshot["is_live"] = job_id in _live_jobs

    loop = asyncio.get_running_loop()
    snapshot = await loop.run_in_executor(
        None, _repair_stale_live_sync_entry, OUTPUT_DIR, snapshot
    )
    return snapshot


@router.post("/api/jobs/history/{job_id}/delete")
async def delete_recent_job(job_id: str):
    """Delete a job's history entry and every artifact it owns.

    Never touches `app/cache.py`'s shared per-source-URL cache — that cache
    can still be serving other jobs for the same URL.
    """
    from app.main import COOKIES_DIR, DOWNLOADS_DIR, OUTPUT_DIR, jobs as _live_jobs
    from app.run_context import cleanup_run_dir

    if job_id in _live_jobs:
        raise HTTPException(status_code=409, detail="Job dang chay, khong the xoa")

    snapshot = jobs_store.load_job_snapshot(OUTPUT_DIR, job_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="Job not found")

    for field in (
        "output_file", "subtitle_file", "subtitle_ass_file", "subtitle_styled_video_file",
        "presentation_file", "combined_file",
    ):
        filename = snapshot.get(field)
        if not filename:
            continue
        try:
            os.remove(os.path.join(OUTPUT_DIR, filename))
        except OSError:
            pass

    output_file = snapshot.get("output_file") or ""
    if output_file.endswith("_vi.mp4"):
        stem = output_file.rsplit(".", 1)[0]
        events_filename = stem + ".tts_quality_events.jsonl"
        try:
            os.remove(os.path.join(OUTPUT_DIR, events_filename))
        except OSError:
            pass
        present_plan_filename = stem + "_present.json"
        try:
            os.remove(os.path.join(OUTPUT_DIR, present_plan_filename))
        except OSError:
            pass

    job_download_dir = os.path.join(DOWNLOADS_DIR, job_id)
    shutil.rmtree(job_download_dir, ignore_errors=True)

    cookies_file = os.path.join(COOKIES_DIR, f"cookies_{job_id}.txt")
    try:
        os.remove(cookies_file)
    except OSError:
        pass

    run_dir = snapshot.get("run_dir")
    if run_dir and os.path.isdir(run_dir):
        cleanup_run_dir(run_dir)

    jobs_store.delete_job_snapshot(OUTPUT_DIR, job_id)
    return {"deleted": True}
