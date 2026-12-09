"""API video trình bày từ các đoạn đã chọn (extension: ⭐ đánh dấu + 🎬 tạo video).

GET  /api/live-sync/{sync_id}/sections            → các đoạn ~45s để tick chọn
POST /api/live-sync/{sync_id}/highlight            {"sections": [..], "style": "slides"|"claude"}
GET  /api/live-sync/{sync_id}/highlight/{key}      → trạng thái + link tải / prompt
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Any

from fastapi import APIRouter, Body, HTTPException

from app import highlight_video as hv
from app import live_sync

router = APIRouter()

_SYNC_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,160}$")
_KEY_RE = re.compile(r"^[0-9a-f]{10}$")
_MAX_SECTIONS = 400
_MAX_JOBS_KEPT = 200
_jobs: dict[str, dict] = {}
_tasks: dict[str, asyncio.Task] = {}
_render_lock: asyncio.Lock | None = None  # Playwright + ffmpeg + TTS cùng lúc dễ cạn RAM


def _lock() -> asyncio.Lock:
    global _render_lock
    if _render_lock is None:
        _render_lock = asyncio.Lock()
    return _render_lock


def _output_dir() -> str:
    from app.main import OUTPUT_DIR

    return OUTPUT_DIR


def _load(sync_id: str) -> tuple[dict, str]:
    if not _SYNC_ID_RE.match(sync_id or ""):
        raise HTTPException(status_code=400, detail="sync_id không hợp lệ")
    output_dir = _output_dir()
    manifest = live_sync.load_manifest(output_dir, sync_id)
    if not manifest:
        raise HTTPException(status_code=404, detail="Không tìm thấy bản lồng tiếng này")
    if not live_sync.manifest_is_complete(manifest):
        raise HTTPException(status_code=409, detail="Bài này chưa lồng tiếng xong — đợi xong rồi tạo video trình bày.")
    art = live_sync.artifact_dir(output_dir, sync_id)
    audio = str(art / str(manifest.get("audio_filename") or "")) if art else ""
    if not manifest.get("audio_filename") or not os.path.isfile(audio):
        raise HTTPException(status_code=409, detail="Không còn file giọng Việt của bài này.")
    return manifest, audio


@router.get("/api/live-sync/{sync_id}/sections")
async def list_sections(sync_id: str):
    manifest, _ = _load(sync_id)
    sections = hv.build_sections(manifest.get("segments") or [])
    return {"sync_id": sync_id, "duration": manifest.get("duration_seconds"), "sections": sections}


def _key_id(sync_id: str, key: str) -> str:
    return f"{sync_id}/{key}"


async def _render_slides(job: dict, cues: list[dict], voice: str, duration: float, folder: str, final: str) -> None:
    from app import presentation as pres

    ffmpeg = hv.resolve_ffmpeg()
    job.update(stage="plan", message="AI đang chia slide cho các đoạn đã chọn...")
    translations = [c["translation"] for c in cues]
    plan = await pres.generate_slide_plan(cues, translations, round(duration * 1000))
    if not plan.get("slides"):
        raise RuntimeError("Không tạo được slide nào.")
    with open(os.path.join(folder, "plan.json"), "w", encoding="utf-8") as fh:
        json.dump(plan, fh, ensure_ascii=False, indent=2)

    timeline = pres.build_timeline(plan, cues, duration)
    frames = os.path.join(folder, "frames")
    job.update(stage="render", message="Đang vẽ slide...")
    png_by_key = await asyncio.to_thread(pres.render_variants_to_pngs, plan, {k for k, _ in timeline}, frames)
    if not png_by_key:
        raise RuntimeError("Thiếu Playwright/Chromium để vẽ slide (python -m playwright install chromium).")
    concat = os.path.join(frames, "timeline.ffconcat")
    pres.write_concat_file(timeline, png_by_key, concat)
    silent = os.path.join(folder, "slides.mp4")
    job.update(stage="encode", message="Đang ghép slide thành video...")
    ok = await asyncio.to_thread(pres.assemble_presentation_video, ffmpeg, concat, frames, duration, silent)
    if not ok:
        raise RuntimeError("ffmpeg ghép slide thất bại.")
    job.update(stage="mux", message="Đang ghép giọng Việt...")
    tmp = final + ".tmp.mp4"
    await asyncio.to_thread(hv.run, hv.build_mux_command(ffmpeg, silent, voice, tmp, duration))
    os.replace(tmp, final)


def _rmtree(path: str) -> None:
    import shutil

    shutil.rmtree(path, ignore_errors=True)


async def _run(job: dict, sync_id: str, key: str, manifest: dict, audio: str,
               ranges: list[tuple[float, float]], style: str) -> None:
    if _lock().locked():
        job.update(stage="queued", message="Đang chờ video trình bày khác dựng xong...")
    async with _lock():
        await _run_locked(job, sync_id, key, manifest, audio, ranges, style)


async def _run_locked(job: dict, sync_id: str, key: str, manifest: dict, audio: str,
                      ranges: list[tuple[float, float]], style: str) -> None:
    output_dir = _output_dir()
    folder = str(hv.work_dir(output_dir, sync_id, key))
    os.makedirs(folder, exist_ok=True)
    final = os.path.join(output_dir, hv.final_name(sync_id, key))
    try:
        job.update(stage="voice", message="Đang cắt giọng Việt của các đoạn đã chọn...")
        voice = os.path.join(folder, "voice.mp3")
        await asyncio.to_thread(hv.run, hv.build_audio_cut_command(hv.resolve_ffmpeg(), audio, ranges, voice))
        cues = hv.remap_segments(manifest.get("segments") or [], ranges)
        duration = hv.total_duration(ranges)
        with open(os.path.join(folder, "cues.json"), "w", encoding="utf-8") as fh:
            json.dump({"cues": [{"start_ms": round(c["start"] * 1000), "end_ms": round(c["end"] * 1000),
                                 "text": c["translation"]} for c in cues]}, fh, ensure_ascii=False, indent=2)

        if style == "claude":
            brief_path = os.path.join(folder, "brief.json")
            brief = {"sync_id": sync_id, "key": key, "cues": os.path.join(folder, "cues.json"),
                     "voice": voice, "duration": round(duration, 3),
                     "deck_video": os.path.join(folder, "deck.mp4"), "video": final,
                     "ranges": [[a, b] for a, b in ranges]}
            with open(brief_path, "w", encoding="utf-8") as fh:
                json.dump(brief, fh, ensure_ascii=False, indent=2)
            job.update(status="awaiting_claude", stage=None, brief_path=brief_path,
                       prompt=hv.claude_prompt(brief_path),
                       message="Đã chuẩn bị xong. Dán prompt vào Claude Code để dựng bản đẹp.")
            return

        await _render_slides(job, cues, voice, duration, folder, final)
        job.update(status="done", stage=None, video_file=os.path.basename(final),
                   message=f"Xong: video {duration / 60:.1f} phút từ {len(ranges)} đoạn.")
    except Exception as exc:  # không để task nền chết im lặng
        print(f"[HIGHLIGHT] {sync_id}/{key} lỗi: {exc!r}", flush=True)
        job.update(status="error", stage=None, message=f"Lỗi tạo video trình bày: {exc}")
    finally:
        # Dọn file trung gian lớn (khung PNG, video slide không tiếng, file tạm) — kể cả khi lỗi.
        await asyncio.to_thread(_cleanup_intermediates, folder, final)


def _cleanup_intermediates(folder: str, final: str) -> None:
    _rmtree(os.path.join(folder, "frames"))
    for path in (os.path.join(folder, "slides.mp4"), final + ".tmp.mp4"):
        try:
            os.remove(path)
        except OSError:
            pass


def _audio_stamp(audio: str) -> str:
    try:
        return f"{os.path.basename(audio)}:{int(os.path.getmtime(audio))}"
    except OSError:
        return os.path.basename(audio)


def _forget_finished_jobs() -> None:
    """Giữ bảng trạng thái trong RAM có giới hạn: bỏ các job đã xong cũ nhất."""
    finished = [k for k, t in _tasks.items() if t.done()]
    for k in finished[: max(0, len(_jobs) - _MAX_JOBS_KEPT)]:
        _tasks.pop(k, None)
        _jobs.pop(k, None)


@router.post("/api/live-sync/{sync_id}/highlight")
async def create_highlight(sync_id: str, payload: dict[str, Any] = Body(default_factory=dict)):
    manifest, audio = _load(sync_id)
    payload = payload if isinstance(payload, dict) else {}
    style = str(payload.get("style") or "slides")
    if style not in hv.STYLES:
        raise HTTPException(status_code=422, detail="Kiểu video không hợp lệ")
    raw = payload.get("sections")
    if not isinstance(raw, list) or not raw or len(raw) > _MAX_SECTIONS:
        raise HTTPException(status_code=422, detail="Chọn ít nhất một đoạn")
    try:
        indices = [int(i) for i in raw]
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(status_code=422, detail="Danh sách đoạn không hợp lệ")
    sections = hv.build_sections(manifest.get("segments") or [])
    ranges = hv.selected_ranges(sections, indices)
    if not ranges:
        raise HTTPException(status_code=422, detail="Các đoạn đã chọn không còn khớp với bài này")

    key = hv.selection_key(sync_id, ranges, style, _audio_stamp(audio))
    job_id = _key_id(sync_id, key)
    final = os.path.join(_output_dir(), hv.final_name(sync_id, key))
    if style == "slides" and os.path.isfile(final):
        _jobs[job_id] = {"status": "done", "key": key, "video_file": os.path.basename(final),
                         "message": "Video này đã tạo trước đó."}
        return _jobs[job_id]
    running = _tasks.get(job_id)
    if running and not running.done():
        return _jobs[job_id]
    _forget_finished_jobs()
    _jobs[job_id] = {"status": "running", "key": key, "style": style, "stage": "queued",
                     "sections": len(set(indices)), "duration": round(hv.total_duration(ranges), 1),
                     "message": "Đang chuẩn bị..."}
    _tasks[job_id] = asyncio.create_task(_run(_jobs[job_id], sync_id, key, manifest, audio, ranges, style))
    return _jobs[job_id]


@router.get("/api/live-sync/{sync_id}/highlight/{key}")
async def highlight_status(sync_id: str, key: str):
    if not _SYNC_ID_RE.match(sync_id or "") or not _KEY_RE.match(key or ""):
        raise HTTPException(status_code=400, detail="Tham số không hợp lệ")
    job = _jobs.get(_key_id(sync_id, key))
    final = os.path.join(_output_dir(), hv.final_name(sync_id, key))
    if os.path.isfile(final) and (job is None or job.get("status") != "running"):
        return {**(job or {}), "status": "done", "key": key, "video_file": os.path.basename(final)}
    if job is None:
        raise HTTPException(status_code=404, detail="Không có yêu cầu này")
    return job
