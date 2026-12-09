"""API đăng video lồng tiếng lên YouTube bằng một nút bấm.

Luồng (chạy nền, frontend poll trạng thái):
  1. chọn nguồn: job video → ``_vi.mp4`` + ``.srt``; job live sync → video gốc
     (tải lại / cache) + track giọng Việt + manifest;
  2. dựng ``<stem>_youtube.mp4`` = video lồng tiếng + phụ đề Việt nhỏ ở đáy
     (tái dùng nếu đã dựng và mới hơn nguồn);
  3. upload qua công cụ của skill ``youtube-upload`` (đã đăng nhập sẵn kênh),
     lưu ``youtube_url`` vào job để không đăng trùng.
"""
from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Body, HTTPException

from app import jobs_store
from app import youtube_external
from app.youtube_publish import (
    WATCH_URL,
    YouTubePublishError,
    build_render_command_from_dubbed,
    build_render_command_from_live_sync,
    build_small_subtitle_ass,
    build_video_metadata,
    cues_from_manifest,
    cues_from_srt,
    read_render_meta,
    title_from_filename,
    write_render_meta,
)

router = APIRouter()

_publish_tasks: dict[str, dict] = {}
# Event loop chỉ giữ tham chiếu YẾU tới task: không giữ ở đây thì GC có thể hủy
# task đăng YouTube giữa chừng -> trạng thái kẹt "uploading" mãi (test chập chờn).
_running_publish: set[asyncio.Task] = set()
_RENDER_TIMEOUT_SECONDS = 4 * 3600


@dataclass(frozen=True)
class PublishSource:
    kind: str  # "dubbed" | "live_sync"
    render_name: str
    source_url: Optional[str]
    title: Optional[str] = None
    dubbed_video: Optional[str] = None
    srt_path: Optional[str] = None
    sync_id: Optional[str] = None


# ─── Chọn nguồn ────────────────────────────────────────────────────────────

def plan_publish_source(data: dict, output_dir: str) -> PublishSource:
    """Quyết định dựng bản đăng từ đâu. Ném ``YouTubePublishError`` nếu không thể."""
    if data.get("status") != "done":
        raise YouTubePublishError("Chỉ đăng được video đã lồng tiếng xong.")

    live = data.get("live_sync") or {}
    if data.get("output_mode") == "live_sync" and live.get("sync_id"):
        sync_id = str(live["sync_id"])
        return PublishSource(
            kind="live_sync",
            render_name=f"livesync_{sync_id}_youtube.mp4",
            source_url=live.get("source_url") or data.get("source_url") or data.get("url"),
            sync_id=sync_id,
        )

    output_file = data.get("output_file")
    if not output_file:
        raise YouTubePublishError("Job này không có video lồng tiếng để đăng.")
    dubbed = os.path.join(output_dir, os.path.basename(output_file))
    if not os.path.isfile(dubbed):
        raise YouTubePublishError("File video lồng tiếng không còn trên máy.")
    subtitle_file = data.get("subtitle_file")
    srt = os.path.join(output_dir, os.path.basename(subtitle_file)) if subtitle_file else None
    if not srt or not os.path.isfile(srt):
        raise YouTubePublishError("Job này không có file phụ đề tiếng Việt (.srt) để đốt vào video.")
    stem = os.path.splitext(os.path.basename(output_file))[0]
    return PublishSource(
        kind="dubbed",
        render_name=f"{stem}_youtube.mp4",
        source_url=data.get("source_url") or data.get("url"),
        title=title_from_filename(output_file),
        dubbed_video=dubbed,
        srt_path=srt,
    )


def _job_data(job_id: str) -> dict:
    from app.main import OUTPUT_DIR, jobs as live_jobs

    if job_id in live_jobs:
        data = live_jobs[job_id].to_dict()
        data["source_url"] = live_jobs[job_id].download_url
        return data
    snapshot = jobs_store.load_job_snapshot(OUTPUT_DIR, job_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="Job not found")
    # Cùng bước "sửa" mà tab Lịch sử dùng: job live sync bị cắt ngang khi server
    # tắt nhưng manifest đã đủ → coi là xong, như Lịch sử đang hiển thị.
    from app.routes_jobs_history import _repair_stale_live_sync_entry

    return _repair_stale_live_sync_entry(OUTPUT_DIR, dict(snapshot))


def _persist_youtube(job_id: str, video_id: str, url: str) -> None:
    from app.main import OUTPUT_DIR, jobs as live_jobs

    if job_id in live_jobs:
        job = live_jobs[job_id]
        job.youtube_video_id = video_id
        job.youtube_url = url
        jobs_store.save_job_snapshot(OUTPUT_DIR, job)
        return
    snapshot = jobs_store.load_job_snapshot(OUTPUT_DIR, job_id)
    if snapshot is None:
        return
    snapshot["youtube_video_id"] = video_id
    snapshot["youtube_url"] = url
    path = jobs_store.job_snapshot_path(OUTPUT_DIR, job_id)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(snapshot, handle, ensure_ascii=False, indent=2, sort_keys=True)
    jobs_store.update_jobs_index(OUTPUT_DIR, snapshot)


# ─── Dựng video ────────────────────────────────────────────────────────────

def _is_fresh(render_path: str, sources: list[str]) -> bool:
    if not os.path.isfile(render_path) or os.path.getsize(render_path) == 0:
        return False
    rendered_at = os.path.getmtime(render_path)
    return all(os.path.getmtime(src) <= rendered_at for src in sources if src and os.path.exists(src))


def _cookies_for(job_id: str, source: str) -> tuple[Optional[str], Optional[str]]:
    from app.cookie_registry import PLATFORM_AUTH_COOKIES, find_usable_cookies
    from app.main import COOKIES_DIR, jobs as live_jobs

    job = live_jobs.get(job_id)
    if job is not None and job.cookies_file and os.path.isfile(job.cookies_file):
        return job.cookies_file, job.user_agent
    if source in PLATFORM_AUTH_COOKIES:
        usable = find_usable_cookies(COOKIES_DIR, source)
        if usable:
            return usable.get("path"), usable.get("user_agent")
    return None, None


async def _obtain_source_video(job_id: str, url: str, source: str, update) -> str:
    from app import cache as video_cache
    from app.downloader import download_lecture
    from app.main import DOWNLOADS_DIR, FFMPEG_EXE

    cached = video_cache.get_cached_video(url, DOWNLOADS_DIR)
    if cached:
        return cached

    # Không hiện nguyên dòng log yt-dlp: có thể chứa URL media có chữ ký.
    async def _progress(_stage: str, percent: int, _message: str, _meta=None) -> None:
        pct = min(33, max(2, int(percent * 33 / 40)))  # download_lecture báo 5–40%
        update("downloading", pct, "Đang tải video gốc...")

    cookies_file, user_agent = _cookies_for(job_id, source)
    path = await download_lecture(
        url=url,
        output_dir=os.path.join(DOWNLOADS_DIR, f"youtube_{job_id}"),
        ffmpeg_path=FFMPEG_EXE,
        cookies_file=cookies_file,
        user_agent=user_agent,
        source=source,
        progress_callback=_progress,
    )
    if not path or not os.path.isfile(path):
        raise YouTubePublishError("Không tải được video gốc để ghép giọng Việt (kiểm tra cookies/đăng nhập).")
    video_cache.save_video_cache(url, path, DOWNLOADS_DIR)
    return path


async def _run_ffmpeg(cmd: list[str], cwd: str) -> None:
    proc = await asyncio.create_subprocess_exec(
        *cmd, cwd=cwd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=_RENDER_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        proc.kill()
        raise YouTubePublishError("Dựng video quá lâu, đã huỷ.")
    if proc.returncode != 0:
        tail = (stderr or b"").decode(errors="ignore")[-600:]
        raise YouTubePublishError(f"ffmpeg dựng video lỗi: {tail}")


async def render_publish_video(job_id: str, plan: PublishSource, source: str, update) -> tuple[str, str]:
    """Trả về (đường dẫn video đăng, tiêu đề)."""
    from app import live_sync as live_sync_store
    from app.main import FFMPEG_EXE, OUTPUT_DIR
    from app.subtitle_renderer import probe_video_size

    render_path = os.path.join(OUTPUT_DIR, plan.render_name)
    meta_path = render_path + ".json"

    if plan.kind == "dubbed":
        inputs = [plan.dubbed_video, plan.srt_path]
        title = plan.title or ""
        if _is_fresh(render_path, inputs):
            return render_path, title
        cues = cues_from_srt(plan.srt_path)
        video_for_size = plan.dubbed_video
    else:
        manifest = live_sync_store.load_manifest(OUTPUT_DIR, plan.sync_id)
        if not manifest or not live_sync_store.manifest_is_complete(manifest):
            raise YouTubePublishError("Bản lồng tiếng live sync chưa hoàn tất hoặc đã bị xoá.")
        art_dir = live_sync_store.artifact_dir(OUTPUT_DIR, plan.sync_id)
        vi_audio = str(art_dir / str(manifest.get("audio_filename") or ""))
        if not manifest.get("audio_filename") or not os.path.isfile(vi_audio):
            raise YouTubePublishError("Không còn file giọng Việt của bản live sync.")
        meta = read_render_meta(meta_path) or {}
        if _is_fresh(render_path, [vi_audio, str(art_dir / "manifest.json")]) and meta.get("title"):
            return render_path, meta["title"]
        cues = cues_from_manifest(manifest)
        update("downloading", 2, "Đang lấy video gốc...")
        video_for_size = await _obtain_source_video(job_id, plan.source_url or "", source, update)
        title = title_from_filename(video_for_size)

    if not cues:
        raise YouTubePublishError("Không có câu phụ đề tiếng Việt nào để đốt vào video.")

    update("rendering", 35, "Đang dựng video: lồng tiếng + phụ đề nhỏ...")
    width, height = probe_video_size(FFMPEG_EXE, video_for_size)
    work_dir = os.path.join(OUTPUT_DIR, "youtube_work")
    os.makedirs(work_dir, exist_ok=True)
    ass_name = f"{job_id}.ass"
    with open(os.path.join(work_dir, ass_name), "w", encoding="utf-8-sig") as fh:
        fh.write(build_small_subtitle_ass(cues, width, height))

    tmp_path = render_path + ".tmp.mp4"
    if plan.kind == "dubbed":
        cmd = build_render_command_from_dubbed(FFMPEG_EXE, plan.dubbed_video, ass_name, tmp_path)
    else:
        cmd = build_render_command_from_live_sync(FFMPEG_EXE, video_for_size, vi_audio, ass_name, tmp_path)
    try:
        await _run_ffmpeg(cmd, cwd=work_dir)
        os.replace(tmp_path, render_path)
    finally:
        for leftover in (tmp_path, os.path.join(work_dir, ass_name)):
            if os.path.exists(leftover):
                os.remove(leftover)
    write_render_meta(meta_path, {"title": title, "job_id": job_id, "kind": plan.kind})
    return render_path, title


# ─── Tác vụ nền ────────────────────────────────────────────────────────────

async def _run_publish(job_id: str, data: dict, privacy: Optional[str]) -> None:
    def update(stage: str, progress: int, message: str) -> None:
        _publish_tasks[job_id] = {
            "status": "running", "stage": stage, "progress": progress, "message": message,
        }

    try:
        plan = plan_publish_source(data, _output_dir())
        source = (data.get("settings") or {}).get("source") or _live_source(job_id)
        render_path, title = await render_publish_video(job_id, plan, source, update)

        update("uploading", 60, "Đang upload lên YouTube...")
        metadata = build_video_metadata(title, source_url=plan.source_url, privacy=privacy)

        def _on_progress(sent: int, total: int) -> None:
            pct = sent * 100 // max(1, total)
            update("uploading", 60 + int(39 * pct / 100), f"Đang upload lên YouTube... {pct}%")

        video_id = await asyncio.to_thread(
            youtube_external.upload_with_tool, render_path, metadata, _on_progress,
        )
        url = WATCH_URL.format(video_id=video_id)
        _persist_youtube(job_id, video_id, url)
        _publish_tasks[job_id] = {
            "status": "done", "progress": 100, "video_id": video_id, "url": url,
            "privacy": metadata["status"]["privacyStatus"],
            "message": "Đã đăng lên YouTube.",
        }
    except YouTubePublishError as exc:
        _publish_tasks[job_id] = {"status": "error", "error": str(exc)}
    except Exception as exc:  # không để task nền chết im lặng
        print(f"[YOUTUBE] publish {job_id} lỗi: {exc!r}", flush=True)
        _publish_tasks[job_id] = {"status": "error", "error": f"Lỗi đăng YouTube: {exc}"}


def _output_dir() -> str:
    from app.main import OUTPUT_DIR

    return OUTPUT_DIR


def _live_source(job_id: str) -> str:
    from app.main import jobs as live_jobs

    job = live_jobs.get(job_id)
    return getattr(job, "source", None) or "udemy"


# ─── Endpoint ──────────────────────────────────────────────────────────────

def uploader_status(force_check: bool = False) -> dict:
    if not youtube_external.is_configured():
        return {"configured": False, "connected": False}
    check = youtube_external.check_connection(force=force_check)
    return {
        "configured": True,
        "connected": bool(check.get("connected")),
        "channel": check.get("channel"),
        "reason": check.get("reason"),
    }


@router.get("/api/youtube/status")
async def youtube_status(refresh: bool = False):
    return await asyncio.to_thread(uploader_status, refresh)


def _refuse(job_id: str, status_code: int, detail: str, reason: Optional[str] = None) -> HTTPException:
    # Lưu lời từ chối như một lượt đăng lỗi: popup poll GET mỗi 2s, nếu chỉ trả
    # trong POST thì lần poll sau nhận "idle" và xoá mất thông báo lỗi.
    # reason="token_dead" → giao diện hiện nút "🔑 Đăng nhập lại YouTube".
    print(f"[YOUTUBE] từ chối đăng {job_id}: {detail}", flush=True)
    _publish_tasks[job_id] = {"status": "error", "error": detail, "reason": reason}
    return HTTPException(status_code=status_code, detail=detail)


def _clear_token_dead_refusals() -> None:
    for job_id, task in list(_publish_tasks.items()):
        if task.get("reason") == "token_dead":
            _publish_tasks.pop(job_id, None)


def _login_response(status: dict) -> dict:
    if status.get("state") == "done":
        _clear_token_dead_refusals()
    return status


@router.post("/api/youtube/login")
async def start_youtube_login():
    try:
        status = await asyncio.to_thread(youtube_external.start_login)
    except YouTubePublishError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    print("[YOUTUBE] mở trình duyệt đăng nhập lại YouTube", flush=True)
    return _login_response(status)


@router.get("/api/youtube/login")
async def youtube_login_status():
    status = await asyncio.to_thread(youtube_external.login_status)
    if status.get("state") != "running" and status.get("message"):
        print(f"[YOUTUBE] đăng nhập: {status['message']}", flush=True)
    return _login_response(status)


@router.post("/api/jobs/{job_id}/youtube")
async def publish_to_youtube(job_id: str, payload: dict[str, Any] = Body(default_factory=dict)):
    data = _job_data(job_id)
    if data.get("youtube_url"):
        return {"status": "done", "url": data["youtube_url"], "video_id": data.get("youtube_video_id")}
    existing = _publish_tasks.get(job_id)
    if existing and existing.get("status") == "running":
        return existing

    auth = await asyncio.to_thread(uploader_status)
    if not auth["configured"]:
        raise _refuse(
            job_id, 400,
            "Không tìm thấy công cụ upload YouTube (skill youtube-upload). "
            "Đặt YOUTUBE_UPLOAD_PYTHON/YOUTUBE_UPLOAD_TOOL trong .env.",
        )
    if not auth["connected"]:
        raise _refuse(
            job_id, 409,
            "Phiên đăng nhập YouTube đã hết hạn — cần đăng nhập lại: bấm nút 🔑 bên dưới rồi đăng lại.",
            reason="token_dead",
        )
    try:
        plan_publish_source(data, _output_dir())
    except YouTubePublishError as exc:
        raise _refuse(job_id, 400, str(exc))

    privacy = payload.get("privacy") if isinstance(payload, dict) else None
    _publish_tasks[job_id] = {"status": "running", "stage": "queued", "progress": 0, "message": "Đang chuẩn bị..."}
    task = asyncio.create_task(_run_publish(job_id, data, privacy))
    _running_publish.add(task)
    task.add_done_callback(_running_publish.discard)
    return _publish_tasks[job_id]


def _render_path_for(data: dict) -> Optional[str]:
    try:
        plan = plan_publish_source(data, _output_dir())
    except YouTubePublishError:
        return None
    return os.path.join(_output_dir(), plan.render_name)


def _with_local_files(job_id: str, status: dict) -> dict:
    # local_files: bản dựng _youtube.mp4 còn trên máy → giao diện hiện nút "🗑 Xoá file".
    if status.get("status") != "done":
        return status
    render = _render_path_for(_job_data(job_id))
    return {**status, "local_files": bool(render and os.path.isfile(render))}


@router.get("/api/jobs/{job_id}/youtube")
async def publish_status(job_id: str):
    task = _publish_tasks.get(job_id)
    if task:
        return _with_local_files(job_id, task)
    data = _job_data(job_id)
    if data.get("youtube_url"):
        return _with_local_files(job_id, {
            "status": "done", "url": data["youtube_url"], "video_id": data.get("youtube_video_id"),
        })
    return {"status": "idle"}


@router.post("/api/jobs/{job_id}/youtube/cleanup")
async def cleanup_published_files(job_id: str):
    """Sau khi đã lên YouTube: xoá bản dựng, video gốc tải về, cache TTS, mp3 trung gian.

    GIỮ bản lồng tiếng (manifest + mp3 cuối của live sync, _vi.mp4 của job video)
    để extension / "Xem lại" vẫn dùng được.
    """
    from app import batch_youtube
    from app.main import DOWNLOADS_DIR

    data = _job_data(job_id)
    if not data.get("youtube_url"):
        raise HTTPException(status_code=409, detail="Video chưa lên YouTube — giữ file để còn đăng.")
    try:
        plan = plan_publish_source(data, _output_dir())
    except YouTubePublishError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    render_path = os.path.join(_output_dir(), plan.render_name)
    if plan.kind == "live_sync":
        freed = await asyncio.to_thread(
            batch_youtube.cleanup_after_publish,
            _output_dir(), DOWNLOADS_DIR, plan.sync_id, plan.source_url or "", render_path,
        )
    else:
        freed = sum(
            batch_youtube._remove(Path(p)) for p in (render_path, render_path + ".json")
        )
    print(f"[YOUTUBE] dọn file sau khi đăng {job_id}: {freed / 1e6:.1f} MB", flush=True)
    return {"freed_bytes": freed, "message": f"Đã xoá {freed / 1e6:.1f} MB trên máy."}
