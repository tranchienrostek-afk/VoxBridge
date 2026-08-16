"""API xuất video ghép: trái = video đã lồng tiếng, phải = video bài trình bày.

Export chạy nền qua `asyncio.create_subprocess_exec` (không cần executor —
endpoint này nằm ngoài vòng đời job, không tranh chấp event loop với pipeline
dubbing). Idempotent: nếu file ghép đã tồn tại trên đĩa, trả về ngay.
"""
from __future__ import annotations

import asyncio
import json
import os

from fastapi import APIRouter, HTTPException

from app import jobs_store

router = APIRouter()

_export_tasks: dict[str, dict] = {}


def _combined_filename(output_file: str) -> str:
    stem = output_file.rsplit(".", 1)[0]
    return f"{stem}_combined.mp4"


def _job_data(job_id: str) -> dict:
    from app.main import OUTPUT_DIR, jobs as _live_jobs

    if job_id in _live_jobs:
        return _live_jobs[job_id].to_dict()
    snapshot = jobs_store.load_job_snapshot(OUTPUT_DIR, job_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return snapshot


def _resolve_job_files(job_id: str) -> tuple[str, str, str]:
    """Trả về (output_file, presentation_file, combined_filename)."""
    data = _job_data(job_id)
    output_file = data.get("output_file")
    presentation_file = data.get("presentation_file")
    if not output_file:
        raise HTTPException(status_code=400, detail="Job chưa có video đầu ra.")
    if not presentation_file:
        raise HTTPException(status_code=400, detail="Job này không có video bài trình bày.")
    return output_file, presentation_file, _combined_filename(output_file)


def _persist_combined_file(job_id: str, combined_filename: str) -> None:
    from app.main import OUTPUT_DIR, jobs as _live_jobs

    if job_id in _live_jobs:
        _live_jobs[job_id].combined_filename = combined_filename
        jobs_store.save_job_snapshot(OUTPUT_DIR, _live_jobs[job_id])
        return

    snapshot = jobs_store.load_job_snapshot(OUTPUT_DIR, job_id)
    if snapshot is None:
        return
    snapshot["combined_file"] = combined_filename
    path = jobs_store.job_snapshot_path(OUTPUT_DIR, job_id)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(snapshot, handle, ensure_ascii=False, indent=2, sort_keys=True)
    jobs_store.update_jobs_index(OUTPUT_DIR, snapshot)


async def _run_export(
    job_id: str, output_path: str, presentation_path: str, combined_path: str, ffmpeg_exe: str,
) -> None:
    tmp_path = combined_path + ".tmp.mp4"
    cmd = [
        ffmpeg_exe, "-y",
        "-i", output_path,
        "-i", presentation_path,
        "-filter_complex",
        "[0:v]scale=-2:720[left];[1:v]scale=-2:720[right];[left][right]hstack=inputs=2:shortest=1[v]",
        "-map", "[v]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        tmp_path,
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        if proc.returncode != 0 or not os.path.exists(tmp_path) or os.path.getsize(tmp_path) == 0:
            err_tail = (stderr or b"").decode(errors="ignore")[-800:]
            _export_tasks[job_id] = {"status": "error", "error": f"ffmpeg lỗi: {err_tail}"}
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            return
        os.replace(tmp_path, combined_path)
        combined_filename = os.path.basename(combined_path)
        _persist_combined_file(job_id, combined_filename)
        _export_tasks[job_id] = {"status": "done", "combined_file": combined_filename}
    except Exception as exc:
        _export_tasks[job_id] = {"status": "error", "error": f"Lỗi xuất video ghép: {exc}"}
        try:
            os.remove(tmp_path)
        except OSError:
            pass


@router.post("/api/jobs/{job_id}/export-combined")
async def export_combined_video(job_id: str):
    from app.main import FFMPEG_EXE, OUTPUT_DIR

    output_file, presentation_file, combined_filename = _resolve_job_files(job_id)
    combined_path = os.path.join(OUTPUT_DIR, combined_filename)
    if os.path.exists(combined_path) and os.path.getsize(combined_path) > 0:
        return {"status": "done", "combined_file": combined_filename}

    existing = _export_tasks.get(job_id)
    if existing and existing.get("status") == "running":
        return {"status": "running"}

    output_path = os.path.join(OUTPUT_DIR, output_file)
    presentation_path = os.path.join(OUTPUT_DIR, presentation_file)
    if not os.path.exists(output_path) or not os.path.exists(presentation_path):
        raise HTTPException(status_code=404, detail="Video gốc hoặc video bài trình bày không còn tồn tại.")

    _export_tasks[job_id] = {"status": "running"}
    asyncio.create_task(_run_export(job_id, output_path, presentation_path, combined_path, FFMPEG_EXE))
    return {"status": "running"}


@router.get("/api/jobs/{job_id}/export-combined")
async def export_combined_status(job_id: str):
    from app.main import OUTPUT_DIR

    _output_file, _presentation_file, combined_filename = _resolve_job_files(job_id)
    combined_path = os.path.join(OUTPUT_DIR, combined_filename)
    if os.path.exists(combined_path) and os.path.getsize(combined_path) > 0:
        return {"status": "done", "combined_file": combined_filename}

    task = _export_tasks.get(job_id)
    if task:
        return task
    return {"status": "idle"}
