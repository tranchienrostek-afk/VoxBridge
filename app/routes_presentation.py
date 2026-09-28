"""API xuất video ghép: trái = video đã lồng tiếng, phải = video bài trình bày.

Export chạy nền qua `asyncio.create_subprocess_exec` (không cần executor —
endpoint này nằm ngoài vòng đời job, không tranh chấp event loop với pipeline
dubbing). Idempotent: nếu file ghép đã tồn tại trên đĩa, trả về ngay.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
from typing import Optional

from fastapi import APIRouter, Body, File, HTTPException, UploadFile

from app import jobs_store
from app.presentation import probe_video_duration_seconds, validate_and_repair_plan

router = APIRouter()

_export_tasks: dict[str, dict] = {}

# Thế hệ (generation) bài trình bày theo job: import bài mới sẽ bump số này,
# export đang chạy dở kiểm tra lại trước khi ghi kết quả — tránh việc export
# cũ "hồi sinh" file ghép đã bị vô hiệu bởi bài trình bày mới.
_export_generation: dict[str, int] = {}

_UPLOAD_CHUNK_BYTES = 1024 * 1024


def _current_generation(job_id: str) -> int:
    return _export_generation.get(job_id, 0)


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
    generation: int = 0,
) -> None:
    tmp_path = f"{combined_path}.tmp.g{generation}.mp4"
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
            if _current_generation(job_id) == generation:
                _export_tasks[job_id] = {"status": "error", "error": f"ffmpeg lỗi: {err_tail}"}
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            return
        if _current_generation(job_id) != generation:
            # Bài trình bày đã bị thay trong lúc export — kết quả này lỗi thời, bỏ.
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
        if _current_generation(job_id) == generation:
            _export_tasks[job_id] = {"status": "error", "error": f"Lỗi xuất video ghép: {exc}"}
        try:
            os.remove(tmp_path)
        except OSError:
            pass


def _presentation_filename(output_file: str) -> str:
    stem = output_file.rsplit(".", 1)[0]
    return f"{stem}_present.mp4"


def _probe_uploaded_video(ffmpeg_exe: str, path: str) -> float:
    """Trả thời lượng giây (>0) nếu file là video hợp lệ, 0.0 nếu không.
    Ưu tiên ffprobe; thiếu ffprobe thì đọc metadata từ stderr của ffmpeg."""
    duration = probe_video_duration_seconds(ffmpeg_exe, path, 0.0)
    if duration > 0:
        return duration
    try:
        result = subprocess.run(
            [ffmpeg_exe, "-hide_banner", "-i", path],
            capture_output=True, text=True, timeout=15,
        )
        match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", result.stderr or "")
        if match:
            hours, minutes, seconds = int(match.group(1)), int(match.group(2)), float(match.group(3))
            return hours * 3600 + minutes * 60 + seconds
    except Exception:
        pass
    return 0.0


async def _replace_with_retry(tmp_path: str, final_path: str, attempts: int = 5, delay_s: float = 0.25) -> None:
    """os.replace với retry ngắn — Windows có thể khóa file đích khi nó đang
    được stream (FileResponse cho presentationPlayer) hoặc đang là input của
    một ffmpeg export chạy dở (WinError 32 sharing violation)."""
    for attempt in range(attempts):
        try:
            os.replace(tmp_path, final_path)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            await asyncio.sleep(delay_s)


def _persist_presentation_file(job_id: str, presentation_filename: str) -> None:
    """Gắn bài trình bày vào job (live hoặc snapshot) và reset video ghép cũ."""
    from app.main import OUTPUT_DIR, jobs as _live_jobs

    if job_id in _live_jobs:
        job = _live_jobs[job_id]
        job.presentation_filename = presentation_filename
        job.combined_filename = None
        jobs_store.save_job_snapshot(OUTPUT_DIR, job)
        return

    snapshot = jobs_store.load_job_snapshot(OUTPUT_DIR, job_id)
    if snapshot is None:
        return
    snapshot["presentation_file"] = presentation_filename
    snapshot["combined_file"] = None
    path = jobs_store.job_snapshot_path(OUTPUT_DIR, job_id)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(snapshot, handle, ensure_ascii=False, indent=2, sort_keys=True)
    jobs_store.update_jobs_index(OUTPUT_DIR, snapshot)


@router.post("/api/jobs/{job_id}/presentation")
async def import_presentation(
    job_id: str,
    file: UploadFile = File(...),
    plan: Optional[UploadFile] = File(None),
):
    """Nhập bài trình bày dựng ngoài (vd. skill sub-to-presentation) vào job:
    lưu thành `<stem>_present.mp4` (+ `<stem>_present.json` nếu có plan),
    vô hiệu video ghép cũ vì nó không còn khớp bài trình bày mới."""
    from app.main import FFMPEG_EXE, OUTPUT_DIR

    data = _job_data(job_id)
    output_file = data.get("output_file")
    if not output_file:
        raise HTTPException(status_code=400, detail="Job chưa có video đầu ra để gắn bài trình bày.")

    if not (file.filename or "").lower().endswith(".mp4"):
        raise HTTPException(status_code=400, detail="Chỉ hỗ trợ file bài trình bày .mp4.")

    plan_data = None
    if plan is not None and plan.filename:
        raw_plan = await plan.read()
        try:
            plan_data = json.loads(raw_plan.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise HTTPException(status_code=400, detail="File plan không phải JSON hợp lệ.")

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    presentation_filename = _presentation_filename(output_file)
    final_path = os.path.join(OUTPUT_DIR, presentation_filename)
    tmp_path = final_path + ".tmp.upload"

    try:
        size = 0
        with open(tmp_path, "wb") as handle:
            while True:
                chunk = await file.read(_UPLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                size += len(chunk)
                handle.write(chunk)
        if size == 0:
            raise HTTPException(status_code=400, detail="File tải lên rỗng.")

        loop = asyncio.get_running_loop()
        duration_s = await loop.run_in_executor(None, _probe_uploaded_video, FFMPEG_EXE, tmp_path)
        if duration_s <= 0:
            raise HTTPException(
                status_code=400,
                detail="File không phải video MP4 hợp lệ (không đọc được thời lượng).",
            )

        await _replace_with_retry(tmp_path, final_path)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Không lưu được file bài trình bày: {exc}")
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass

    if plan_data is not None:
        plan_path = os.path.join(OUTPUT_DIR, f"{output_file.rsplit('.', 1)[0]}_present.json")
        with open(plan_path, "w", encoding="utf-8") as handle:
            json.dump(plan_data, handle, ensure_ascii=False, indent=2)

    # Bài trình bày thay đổi -> video ghép cũ lỗi thời: bump generation (chặn
    # export đang chạy dở ghi kết quả cũ), xóa file + reset trạng thái export.
    _export_generation[job_id] = _current_generation(job_id) + 1
    combined_path = os.path.join(OUTPUT_DIR, _combined_filename(output_file))
    combined_invalidated = False
    if os.path.exists(combined_path):
        try:
            os.remove(combined_path)
            combined_invalidated = True
        except OSError:
            pass
    _export_tasks.pop(job_id, None)

    _persist_presentation_file(job_id, presentation_filename)
    return {
        "presentation_file": presentation_filename,
        "duration_s": round(duration_s, 3),
        "combined_invalidated": combined_invalidated,
    }


@router.post("/api/live-sync/{sync_id}/presentation-plan")
async def import_live_sync_presentation_plan(sync_id: str, plan: dict = Body(...)):
    """Nạp slide plan dựng ngoài (vd. agent mạnh qua skill sub-to-presentation)
    vào manifest live-sync — THAY THẾ plan AI có sẵn nếu có. Plan được
    validate/repair theo đúng segments của manifest (clamp cue index, lấp
    khoảng thiếu). Lưu ý: nếu job của sync_id này còn đang render, các lần
    lưu tiến độ có thể ghi đè plan — chỉ nên import sau khi job xong.

    Schema plan (v1): {"slides": [{"title": "...", "bullets":
    [{"text": "...", "cue_from": N, "cue_to": N}]}]} — cue index là chỉ số
    segment trong manifest của sync_id.
    """
    from app import live_sync as _live_sync
    from app.main import OUTPUT_DIR

    manifest = _live_sync.load_manifest(OUTPUT_DIR, sync_id)
    if manifest is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy manifest live-sync này.")

    raw_segments = manifest.get("segments") or []
    segments = [
        {
            "start": float(s.get("orig_start", s.get("start", 0.0)) or 0.0),
            "end": float(s.get("orig_end", s.get("end", 0.0)) or 0.0),
            "text": str(s.get("text", "")),
        }
        for s in raw_segments
    ]
    translations = [str(s.get("translation", "")) for s in raw_segments]
    video_duration_ms = round(float(manifest.get("duration_seconds") or 0.0) * 1000)

    repaired = validate_and_repair_plan(plan, segments, translations, video_duration_ms)
    if repaired is None:
        raise HTTPException(
            status_code=400,
            detail="Plan không hợp lệ — cần slides[].bullets[] với text + cue_from/cue_to là chỉ số segment.",
        )
    repaired["generated_by"] = "external"

    def _save() -> None:
        manifest.pop("audio_path", None)
        manifest.pop("manifest_path", None)
        manifest["presentation_plan"] = repaired
        _live_sync.save_manifest(OUTPUT_DIR, manifest)

    await asyncio.get_running_loop().run_in_executor(None, _save)
    return {
        "sync_id": sync_id,
        "slides": len(repaired["slides"]),
        "generated_by": "external",
    }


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
    asyncio.create_task(_run_export(
        job_id, output_path, presentation_path, combined_path, FFMPEG_EXE,
        generation=_current_generation(job_id),
    ))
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
