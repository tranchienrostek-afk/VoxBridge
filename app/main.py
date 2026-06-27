"""
FastAPI backend for Udemy Video Dubber.
Provides REST API + SSE for real-time progress streaming.
"""
import asyncio
import builtins
import sys

# Global safe print helper to bypass Windows console encoding (cp1252) crashes
_original_print = builtins.print
def safe_print(*args, **kwargs):
    try:
        _original_print(*args, **kwargs)
    except UnicodeEncodeError:
        new_args = []
        for arg in args:
            if isinstance(arg, str):
                new_args.append(arg.encode('ascii', 'replace').decode('ascii'))
            else:
                new_args.append(arg)
        try:
            _original_print(*new_args, **kwargs)
        except Exception:
            pass

builtins.print = safe_print

import json
import os
import time
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sse_starlette.sse import EventSourceResponse

from app.cookies import (
    CookieExportError,
    check_cdp_status,
    export_udemy_cookies,
    is_udemy_url,
    launch_udemy_debug_browser,
    netscape_file_has_access_token,
)
from app.downloader import download_lecture, is_youtube_url
from app.dubbing import dub_video
from app.dub_helpers import (
    export_transcript_en,
    load_transcript_vi,
    parse_numbered_lines,
    translate_text_google,
    write_prompt_dich,
)
from app.run_context import create_run_dir, cleanup_run_dir
from app.progress import estimate_eta_seconds, format_duration_vi, sanitize_url_for_display


BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOWNLOADS_DIR = os.path.join(BASE_DIR, "downloads")
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
COOKIES_DIR = os.path.join(BASE_DIR, "cookies")
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

FFMPEG_EXE = os.path.join(BASE_DIR, "ffmpeg.exe")
if not os.path.exists(FFMPEG_EXE):
    FFMPEG_EXE = os.path.join(BASE_DIR, "ffmpeg")
if not os.path.exists(FFMPEG_EXE):
    FFMPEG_EXE = "ffmpeg"

WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "small")
MAX_COOKIE_UPLOAD_BYTES = 2 * 1024 * 1024

for directory in [DOWNLOADS_DIR, OUTPUT_DIR, COOKIES_DIR]:
    os.makedirs(directory, exist_ok=True)

app = FastAPI(title="Udemy Video Dubber", version="2.0.0")

jobs: dict = {}
cookie_refs: dict = {}


class Job:
    def __init__(
        self,
        job_id: str,
        url: str,
        cookies_file: Optional[str] = None,
        browser_name: Optional[str] = None,
        user_agent: Optional[str] = None,
        source: str = "udemy",
        auto_translate: bool = False,
        tts_engine: str = "vieneu",
        emphasis_strength: float = 0.5,
        clone_voice: bool = False,
        voice: Optional[str] = None,
        content_mode: str = "default",
        ai_auto: bool = False,
    ):
        self.id = job_id
        self.download_url = url
        self.url = sanitize_url_for_display(url)
        self.source = source
        self.cookies_file = cookies_file
        self.browser_name = browser_name
        self.user_agent = user_agent
        self.auto_translate = auto_translate
        self.tts_engine = tts_engine
        self.emphasis_strength = emphasis_strength
        self.clone_voice = clone_voice
        self.voice: Optional[str] = voice
        self.content_mode: str = content_mode
        self.ai_auto: bool = ai_auto
        self.subtitle_filename: Optional[str] = None
        self.status = "queued"
        self.progress = 0
        self.message = "Dang cho xu ly..."
        self.created_at = datetime.now().isoformat()
        self.started_at = time.time()
        self.eta_seconds: Optional[int] = None
        self.metrics: dict = {}
        self.output_file: Optional[str] = None
        self.video_filename: Optional[str] = None
        self.error: Optional[str] = None
        self.logs: list[dict] = []
        self._event = asyncio.Event()

        # ─── Manual translation workflow ───
        self.transcript_en: Optional[list[dict]] = None  # [{idx, text}, ...]
        self.transcript_vi: Optional[list[str]] = None
        self.video_path: Optional[str] = None
        self.output_path: Optional[str] = None
        self._resume_event = asyncio.Event()

    @property
    def elapsed_seconds(self) -> int:
        return max(0, int(time.time() - self.started_at))

    def update(self, stage: str, percent: int, message: str, meta: Optional[dict] = None):
        self.status = stage
        self.progress = max(0, min(100, int(percent)))
        self.message = message
        if meta:
            self.metrics.update(meta)

        if stage == "done":
            self.eta_seconds = 0
        elif stage == "error":
            self.eta_seconds = None
        elif meta and meta.get("eta_seconds") is not None:
            self.eta_seconds = int(meta["eta_seconds"])
        else:
            self.eta_seconds = estimate_eta_seconds(self.progress, self.elapsed_seconds)

        timestamp = datetime.now().strftime("%H:%M:%S")
        self.logs.append(
            {
                "time": timestamp,
                "stage": stage,
                "percent": self.progress,
                "message": message,
                "meta": meta or {},
            }
        )
        self._event.set()
        self._event.clear()

    def to_dict(self):
        d = {
            "id": self.id,
            "url": self.url,
            "ai_auto": self.ai_auto,
            "status": self.status,
            "progress": self.progress,
            "message": self.message,
            "created_at": self.created_at,
            "elapsed_seconds": self.elapsed_seconds,
            "eta_seconds": self.eta_seconds,
            "eta_label": format_duration_vi(self.eta_seconds),
            "metrics": self.metrics,
            "output_file": self.video_filename,
            "subtitle_file": self.subtitle_filename,
            "error": self.error,
            "logs": self.logs,
        }
        # Expose transcript when awaiting translation.
        if self.status == "awaiting_translation" and self.transcript_en:
            d["transcript_en"] = self.transcript_en
        return d

    async def wait_for_update(self, timeout: float = 30.0):
        try:
            await asyncio.wait_for(self._event.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            pass


async def translate_segments_concurrently(segments: list, job: Job, base_percent: int, range_percent: int) -> list[str]:
    from deep_translator import GoogleTranslator
    from app.dub_helpers import translate_text_google, apply_tech_glossary

    translator = GoogleTranslator(source='en', target='vi')
    sem = asyncio.Semaphore(15)
    translated_count = 0
    total = len(segments)

    if total == 0:
        return []

    async def translate_one(idx, text):
        nonlocal translated_count
        async with sem:
            t = await asyncio.get_running_loop().run_in_executor(
                None, translate_text_google, translator, text
            )
            if job.content_mode == "coding":
                t = apply_tech_glossary(t)
            translated_count += 1
            if translated_count % 10 == 0 or translated_count == total:
                pct = int(base_percent + (translated_count / total) * range_percent)
                job.update("translating", pct, f"Google Translate: {translated_count}/{total}")
            return idx, t

    tasks = [translate_one(i, seg["text"]) for i, seg in enumerate(segments)]
    results = await asyncio.gather(*tasks)
    results.sort(key=lambda x: x[0])
    return [t for _, t in results]


async def run_job(job: Job):
    """Execute the full download + dub pipeline."""
    try:
        async def progress_cb(stage, pct, msg, meta=None):
            job.update(stage, pct, msg, meta)
            
            if stage == "awaiting_translation" and meta and "segments" in meta:
                job.transcript_en = meta["segments"]

        job.update("downloading", 2, "Bat dau tai video...")

        # Create a unique run directory for all intermediate files of this job.
        run_dir = create_run_dir(BASE_DIR)

        # Udemy needs an authenticated cookies.txt; YouTube needs nothing.
        if job.source == "udemy":
            if not job.cookies_file or not os.path.exists(job.cookies_file):
                job.update("error", 0, "Can cookies.txt de tai video tu Udemy.")
                job.error = "Missing cookies file"
                return

            if not netscape_file_has_access_token(job.cookies_file):
                job.update(
                    "error",
                    0,
                    "cookies.txt thieu access_token (chua dang nhap). Bam 'Mo Edge helper', "
                    "dang nhap fpt.udemy.com trong cua so do, roi bam 'Tao cookies.txt' lai.",
                )
                job.error = "Cookies missing access_token (not logged in)"
                return

        job_download_dir = os.path.join(DOWNLOADS_DIR, job.id)
        os.makedirs(job_download_dir, exist_ok=True)

        # Scan for existing downloads of the same video/lecture to rescue/resume
        import glob
        import re
        video_id = None
        if is_youtube_url(job.download_url):
            from urllib.parse import urlparse, parse_qs
            parsed = urlparse(job.download_url)
            v_list = parse_qs(parsed.query).get("v")
            if v_list:
                video_id = v_list[0]
        else:
            match = re.search(r"/lecture/(\d+)", job.download_url)
            if match:
                video_id = match.group(1)

        if video_id:
            matching_dirs = []
            for other_dir in os.listdir(DOWNLOADS_DIR):
                other_path = os.path.join(DOWNLOADS_DIR, other_dir)
                if not os.path.isdir(other_path) or other_dir == job.id:
                    continue
                if any(f"[{video_id}]" in f and f.endswith(".en.vtt") for f in os.listdir(other_path)):
                    matching_dirs.append(other_path)
            
            if matching_dirs:
                matching_dirs.sort(key=lambda p: len(os.listdir(p)), reverse=True)
                best_path = matching_dirs[0]
                print(f"[RESCUE] Best matching data found in {best_path}. Copying to {job_download_dir}...", flush=True)
                import shutil
                for item in os.listdir(best_path):
                    s = os.path.join(best_path, item)
                    d = os.path.join(job_download_dir, item)
                    if os.path.isfile(s) and not os.path.exists(d) and (f"[{video_id}]" in item or video_id in item):
                        try:
                            shutil.copy2(s, d)
                        except Exception as e:
                            print(f"[RESCUE ERROR] Failed to copy {s} -> {d}: {e}", flush=True)

        # Try to download subtitles first to bypass Whisper in parallel
        job.update("downloading", 2, "Đang kiểm tra phụ đề/metadata tiếng Anh...")
        from app.downloader import download_subtitles_only
        sub_file = await download_subtitles_only(
            url=job.download_url,
            cookies_file=job.cookies_file,
            user_agent=job.user_agent,
            source=job.source,
            output_dir=job_download_dir,
            ffmpeg_path=FFMPEG_EXE,
        )

        segments = []
        if sub_file:
            from app.dub_helpers import parse_subtitle_file
            segments = parse_subtitle_file(sub_file)

        if job.ai_auto:
            # ─── AI Auto v2: suy luận AI chạy SONG SONG với tải video ───
            from app import ai_director as _ai_director
            from app.dub_helpers import (
                list_preset_voices as _list_voices,
                translate_text_google as _trans_google,
                apply_tech_glossary as _apply_glossary,
                force_thread_pool as _force_thread_pool,
                warm_vieneu_pool as _warm_vieneu_pool,
            )

            # content_mode được chốt trong _reason; refine_cb (fit loop) đọc qua holder.
            _cfg_holder = {"content_mode": job.content_mode}

            async def _refine_cb(items: list) -> dict:
                return await _ai_director.retranslate_tighter(items, _cfg_holder["content_mode"])

            async def _reason(segs: list) -> tuple:
                """Text-only: chọn cấu hình → dịch theo ngân sách → giám khảo tự nhiên.

                Không cần audio ⇒ ở đường có phụ đề, hàm này chạy gối lên thời
                gian tải video (toàn bộ độ trễ LLM được giấu sau tải).
                """
                voices = _list_voices()
                metrics = _ai_director.compute_metrics(segs)
                job.update("translating", 56, f"🤖 AI Director phân tích {len(segs)} câu...")
                cfg = await _ai_director.decide_config(segs, voices, metrics)
                content_for_trans = cfg.get("content_mode", job.content_mode)
                _cfg_holder["content_mode"] = content_for_trans
                if cfg.get("reasoning"):
                    job.update("translating", 57, f"🤖 AI chọn: {cfg['reasoning']}")
                trans = await _ai_director.translate_segments_ai(segs, content_for_trans)
                if trans is None:
                    job.update("translating", 58, "AI dịch không khả dụng → Google Translate...")
                    from deep_translator import GoogleTranslator
                    loop = asyncio.get_running_loop()
                    _g = GoogleTranslator(source="en", target="vi")
                    trans = []
                    for seg in segs:
                        try:
                            t = await loop.run_in_executor(None, _trans_google, _g, seg.get("text", ""))
                            if content_for_trans == "coding":
                                t = _apply_glossary(t)
                        except Exception:
                            t = ""
                        trans.append(t or "")
                else:
                    job.update("translating", 60, "⚖️ AI giám khảo độ tự nhiên bản dịch...")
                    trans = await _ai_director.judge_and_refine(segs, trans, content_for_trans)
                return trans, cfg

            if sub_file and segments:
                # ── Có phụ đề: pipeline suy luận ‖ tải ‖ pre-warm TTS ──
                job.transcript_en = segments
                job.update("downloading", 5, "🤖 AI Auto: tải video + phân tích song song...")

                async def _bg_download_ai():
                    return await download_lecture(
                        url=job.download_url, cookies_file=job.cookies_file,
                        user_agent=job.user_agent, source=job.source,
                        output_dir=job_download_dir, ffmpeg_path=FFMPEG_EXE,
                        progress_callback=progress_cb,
                    )

                async def _bg_warm():
                    # Pool VieNeu là singleton có lock ⇒ warm sớm an toàn; giấu ~80s
                    # build sau thời gian tải, dub_video warm lại thành no-op.
                    if job.tts_engine != "vieneu":
                        return
                    loop = asyncio.get_running_loop()
                    try:
                        await loop.run_in_executor(None, _force_thread_pool)
                        await loop.run_in_executor(None, _warm_vieneu_pool)
                    except Exception as _e:
                        print(f"[WARN] pre-warm VieNeu lỗi: {_e}", flush=True)

                download_task = asyncio.create_task(_bg_download_ai())
                reason_task = asyncio.create_task(_reason(segments))
                warm_task = asyncio.create_task(_bg_warm())
                video_path, (translations, cfg), _ = await asyncio.gather(
                    download_task, reason_task, warm_task
                )
                job.transcript_vi = translations

                if not video_path:
                    job.update("error", 40, "Tải video thất bại.")
                    job.error = "Download failed"
                    return

                basename = os.path.splitext(os.path.basename(video_path))[0]
                output_filename = f"{basename}_vi.mp4"
                output_path = os.path.join(OUTPUT_DIR, output_filename)
                job.video_path = video_path
                job.output_path = output_path

                # Áp cấu hình AI (fail-open: field thiếu → giữ giá trị job).
                ai_voice = cfg.get("voice") if cfg.get("voice") is not None else job.voice
                ai_engine = cfg.get("tts_engine") or job.tts_engine
                ai_clone = bool(cfg.get("clone_voice", job.clone_voice))
                ai_emph = float(cfg["emphasis_strength"]) if "emphasis_strength" in cfg else job.emphasis_strength
                ai_content = cfg.get("content_mode", job.content_mode)

                success = await dub_video(
                    video_path=video_path, output_path=output_path,
                    ffmpeg_exe=FFMPEG_EXE, whisper_model=WHISPER_MODEL,
                    progress_callback=progress_cb,
                    translations=translations,
                    tts_engine=ai_engine, work_dir=run_dir,
                    emphasis_strength=ai_emph, clone_voice=ai_clone,
                    voice=ai_voice, content_mode=ai_content,
                    prosody_overrides=cfg.get("prosody"),
                    max_tempo=cfg.get("max_tempo"),
                    refine_cb=_refine_cb,
                )
            else:
                # ── Không có phụ đề: cần audio→Whisper nên không overlap được ──
                job.update("downloading", 5, "🤖 AI Auto: thiếu phụ đề → tải trước rồi suy luận sau nhận diện...")
                video_path = await download_lecture(
                    url=job.download_url, cookies_file=job.cookies_file,
                    user_agent=job.user_agent, source=job.source,
                    output_dir=job_download_dir, ffmpeg_path=FFMPEG_EXE,
                    progress_callback=progress_cb,
                )
                if not video_path:
                    job.update("error", 40, "Tải video thất bại.")
                    job.error = "Download failed"
                    return

                basename = os.path.splitext(os.path.basename(video_path))[0]
                output_filename = f"{basename}_vi.mp4"
                output_path = os.path.join(OUTPUT_DIR, output_filename)
                job.video_path = video_path
                job.output_path = output_path

                success = await dub_video(
                    video_path=video_path, output_path=output_path,
                    ffmpeg_exe=FFMPEG_EXE, whisper_model=WHISPER_MODEL,
                    progress_callback=progress_cb,
                    translations=None,
                    tts_engine=job.tts_engine, work_dir=run_dir,
                    emphasis_strength=job.emphasis_strength,
                    clone_voice=job.clone_voice, voice=job.voice,
                    content_mode=job.content_mode,
                    ai_director_cb=_reason,
                    refine_cb=_refine_cb,
                )

        elif sub_file and segments:
            # ─── Parallel/Pipelined Architecture ───
            job.transcript_en = segments

            # Start video download in the background
            async def bg_download_cb(stage, pct, msg, meta=None):
                if meta:
                    job.metrics.update(meta)
                print(f"[BG DOWNLOAD {job.id}] {stage} | {pct}% | {msg}", flush=True)
            
            async def bg_download():
                return await download_lecture(
                    url=job.download_url,
                    cookies_file=job.cookies_file,
                    user_agent=job.user_agent,
                    source=job.source,
                    output_dir=job_download_dir,
                    ffmpeg_path=FFMPEG_EXE,
                    progress_callback=bg_download_cb,
                )
            download_task = asyncio.create_task(bg_download())

            # Get translations
            # Lưới an toàn: job AI auto KHÔNG BAO GIỜ dừng chờ dịch tay. Nhánh này
            # về lý thuyết không bị job ai_auto chạm tới (vì `if job.ai_auto:` đứng
            # đầu), nhưng phòng khi control flow đổi → tự dịch thay vì treo job.
            if job.auto_translate or job.ai_auto:
                translations = await translate_segments_concurrently(segments, job, 45, 10)
                job.transcript_vi = translations
            else:
                # Manual translation: await user submission
                formatted_segments = [{"idx": i + 1, "text": s["text"]} for i, s in enumerate(segments)]
                job.transcript_en = formatted_segments
                job.update(
                    "awaiting_translation",
                    55,
                    "Chờ bản dịch tiếng Việt...",
                    {
                        "segment_total": len(segments),
                        "segments": formatted_segments,
                    },
                )
                await job._resume_event.wait()
                translations = job.transcript_vi

            # Start TTS synthesis in parallel in the background
            from app.dubbing import synthesize_tts_parallel
            from app.dub_helpers import set_preset_voice as _set_preset_voice, force_thread_pool as _force_thread_pool
            async def bg_tts():
                if job.voice and job.tts_engine == "vieneu":
                    _force_thread_pool()
                    await asyncio.get_running_loop().run_in_executor(None, _set_preset_voice, job.voice)
                return await synthesize_tts_parallel(
                    segments=segments,
                    translations=translations,
                    ffmpeg_exe=FFMPEG_EXE,
                    work_dir=run_dir,
                    progress_callback=progress_cb,
                    engine=job.tts_engine,
                )
            tts_task = asyncio.create_task(bg_tts())

            # Wait for both download and TTS to finish
            job.update("downloading", job.progress, "Đang tải video và tổng hợp giọng nói song song...")
            video_path, tts_results = await asyncio.gather(download_task, tts_task)

            if not video_path:
                job.update("error", 40, "Tải video ngầm thất bại.")
                job.error = "Download failed"
                return

            basename = os.path.splitext(os.path.basename(video_path))[0]
            output_filename = f"{basename}_vi.mp4"
            output_path = os.path.join(OUTPUT_DIR, output_filename)
            job.video_path = video_path
            job.output_path = output_path

            # Merge final result
            success = await dub_video(
                video_path=video_path,
                output_path=output_path,
                ffmpeg_exe=FFMPEG_EXE,
                whisper_model=WHISPER_MODEL,
                progress_callback=progress_cb,
                translations=translations,
                pre_synthesized_results=tts_results,
                tts_engine=job.tts_engine,
                work_dir=run_dir,
                emphasis_strength=job.emphasis_strength,
                clone_voice=job.clone_voice,
                voice=job.voice,
                content_mode=job.content_mode,
            )

        else:
            # ─── Fallback: Traditional Sequential Flow ───
            job.update("downloading", 5, "Không có sẵn phụ đề. Đang tải video (tuần tự)...")
            video_path = await download_lecture(
                url=job.download_url,
                cookies_file=job.cookies_file,
                user_agent=job.user_agent,
                source=job.source,
                output_dir=job_download_dir,
                ffmpeg_path=FFMPEG_EXE,
                progress_callback=progress_cb,
            )

            if not video_path:
                job.update("error", 40, "Tải video thất bại. Kiểm tra lại link và cookies.")
                job.error = "Download failed"
                return

            basename = os.path.splitext(os.path.basename(video_path))[0]
            output_filename = f"{basename}_vi.mp4"
            output_path = os.path.join(OUTPUT_DIR, output_filename)
            job.video_path = video_path
            job.output_path = output_path

            async def wait_translation_cb():
                # Lưới an toàn: job AI auto không treo chờ dịch tay (xem ghi chú ở
                # nhánh song song bên trên).
                if job.auto_translate or job.ai_auto:
                    segments_meta = job.transcript_en or []
                    translations = await translate_segments_concurrently(segments_meta, job, 55, 10)
                    job.transcript_vi = translations
                    return translations
                else:
                    await job._resume_event.wait()
                    return job.transcript_vi

            success = await dub_video(
                video_path=video_path,
                output_path=output_path,
                ffmpeg_exe=FFMPEG_EXE,
                whisper_model=WHISPER_MODEL,
                progress_callback=progress_cb,
                translations=None,
                wait_translation_cb=wait_translation_cb,
                tts_engine=job.tts_engine,
                work_dir=run_dir,
                emphasis_strength=job.emphasis_strength,
                clone_voice=job.clone_voice,
                voice=job.voice,
                content_mode=job.content_mode,
            )


        if success and os.path.exists(output_path):
            job.output_file = output_path
            job.video_filename = output_filename
            srt_path = output_path.rsplit(".", 1)[0] + ".srt"
            if os.path.exists(srt_path):
                job.subtitle_filename = os.path.basename(srt_path)
            job.update("done", 100, f"Hoan thanh! Video: {output_filename}")
            cleanup_run_dir(run_dir)
        else:
            # Preserve the specific error dub_video already emitted, if any.
            if job.status != "error":
                job.update("error", 95, "Dubbing that bai.")
            job.error = job.error or (job.message if job.status == "error" else None) or "Dubbing pipeline failed"
            print(f"[WARN] Giữ lại run directory để debug: {run_dir}", flush=True)

    except Exception as e:
        tb = traceback.format_exc()
        print(f"[JOB ERROR] {job.id}: {tb}", flush=True)
        error_msg = str(e) or repr(e)
        job.update("error", 0, f"Loi he thong: {error_msg}")
        job.error = error_msg


@app.get("/api/voices")
async def get_voices():
    """Trả danh sách giọng preset VieNeu cho UI chọn giọng."""
    from app.dub_helpers import list_preset_voices
    return {"voices": list_preset_voices()}


@app.get("/api/cookies/status")
async def get_cookie_status():
    """Check whether a local browser debug session can provide Udemy cookies."""
    return check_cdp_status().to_public_dict()


@app.post("/api/cookies/export")
async def export_cookies():
    """Create a server-side cookies.txt from the local Udemy browser tab."""
    try:
        result = export_udemy_cookies(COOKIES_DIR)
    except CookieExportError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Khong the tao cookies.txt: {str(e)}")

    cookie_refs[result.cookie_ref] = {
        "path": result.filepath,
        "user_agent": result.user_agent,
        "created_at": time.time(),
    }
    return result.to_public_dict()


@app.post("/api/cookies/launch-browser")
async def launch_cookie_browser():
    """Open a local Edge/Chrome helper window with CDP enabled for cookie export."""
    try:
        result = launch_udemy_debug_browser()
    except CookieExportError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Khong the mo browser helper: {str(e)}")

    return result.to_public_dict()


@app.post("/api/jobs")
async def create_job(
    url: str = Form(...),
    cookie_ref: Optional[str] = Form(None),
    cookies: Optional[UploadFile] = File(None),
    auto_translate: Optional[str] = Form(None),
    tts_engine: Optional[str] = Form(None),
    emphasis_strength: Optional[str] = Form(None),
    clone_voice: Optional[str] = Form(None),
    voice: Optional[str] = Form(None),
    content_mode: Optional[str] = Form(None),
    ai_auto: Optional[str] = Form(None),
):
    """Create a new dubbing job."""
    if not url or not url.strip():
        raise HTTPException(status_code=400, detail="URL is required")
    raw_url = url.strip()

    if is_youtube_url(raw_url):
        source = "youtube"
    elif is_udemy_url(raw_url):
        source = "udemy"
    else:
        raise HTTPException(
            status_code=400,
            detail="URL phai thuoc udemy.com/fpt.udemy.com hoac youtube.com.",
        )

    job_id = str(uuid.uuid4())[:8]
    cookies_file = None
    user_agent = None

    if cookies and cookies.filename:
        cookies_file = os.path.join(COOKIES_DIR, f"cookies_{job_id}.txt")
        content = await cookies.read(MAX_COOKIE_UPLOAD_BYTES + 1)
        if len(content) > MAX_COOKIE_UPLOAD_BYTES:
            raise HTTPException(status_code=400, detail="cookies.txt upload is too large.")
        with open(cookies_file, "wb") as handle:
            handle.write(content)
        try:
            os.chmod(cookies_file, 0o600)
        except OSError:
            pass
    elif cookie_ref:
        cookie_info = cookie_refs.get(cookie_ref)
        if not cookie_info or not os.path.exists(cookie_info["path"]):
            raise HTTPException(
                status_code=400,
                detail="Cookie ref khong hop le hoac da het han. Hay tao lai cookies.txt.",
            )
        cookies_file = cookie_info["path"]
        user_agent = cookie_info.get("user_agent")
    elif source == "udemy":
        # YouTube does not need cookies; Udemy does.
        raise HTTPException(
            status_code=400,
            detail="Can tao cookies.txt tren dashboard hoac upload file cookies.txt.",
        )

    # auto_translate comes as "on" from checkbox, or None if unchecked.
    is_auto = auto_translate in ("on", "true", "1", True)

    engine = tts_engine if tts_engine in ("vieneu", "edge_tts") else "vieneu"

    try:
        emph = float(emphasis_strength) if emphasis_strength is not None else 0.5
        emph = max(0.0, min(1.0, emph))
    except (ValueError, TypeError):
        emph = 0.5
    is_clone = clone_voice in ("on", "true", "1", True)

    # Validate voice against available presets (fail-open: unknown → None → default).
    from app.dub_helpers import list_preset_voices
    _valid_voices = {v["name"] for v in list_preset_voices()}
    chosen_voice = voice if (voice and voice in _valid_voices) else None

    _valid_modes = {"default", "education", "coding", "documentary"}
    chosen_mode = content_mode if (content_mode and content_mode in _valid_modes) else "default"

    is_ai_auto = ai_auto in ("on", "true", "1", True)

    job = Job(
        job_id, raw_url, cookies_file, user_agent=user_agent, source=source,
        auto_translate=is_auto, tts_engine=engine,
        emphasis_strength=emph, clone_voice=is_clone,
        voice=chosen_voice, content_mode=chosen_mode,
        ai_auto=is_ai_auto,
    )
    jobs[job_id] = job

    asyncio.create_task(run_job(job))
    return job.to_dict()


@app.post("/api/jobs/{job_id}/translation")
async def submit_translation(job_id: str, request: Request):
    """Submit Vietnamese translation to resume a paused job."""
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job not found")

    job = jobs[job_id]
    if job.status != "awaiting_translation":
        raise HTTPException(status_code=400, detail=f"Job is not awaiting translation (status: {job.status})")

    body = await request.json()
    translation_text = body.get("translation", "")

    if not translation_text.strip():
        raise HTTPException(status_code=400, detail="Translation text is empty")

    # Parse [n] lines.
    parsed = parse_numbered_lines(translation_text)
    segment_count = len(job.transcript_en or [])

    if not parsed:
        raise HTTPException(status_code=400, detail="Không tìm thấy dòng nào có dạng [n] text")

    # Build translations list, fallback Google for missing lines.
    translations = []
    segments_en = job.transcript_en or []
    from deep_translator import GoogleTranslator
    translator = GoogleTranslator(source='en', target='vi')

    for i in range(1, segment_count + 1):
        if i in parsed and parsed[i]:
            translations.append(parsed[i])
        elif i - 1 < len(segments_en):
            # Fallback Google for missing line.
            try:
                val = translate_text_google(translator, segments_en[i - 1]["text"])
                translations.append(val or "")
            except Exception:
                translations.append("")
        else:
            translations.append("")

    job.transcript_vi = translations
    job.update("translating", 56, f"Đã nhận {len(parsed)}/{segment_count} câu dịch. Tiếp tục lồng tiếng...")

    # Resume the pipeline.
    job._resume_event.set()

    return {"status": "ok", "matched": len(parsed), "total": segment_count}


@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str):
    """Get job status."""
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job not found")
    return jobs[job_id].to_dict()


@app.get("/api/jobs/{job_id}/stream")
async def stream_job(job_id: str):
    """SSE endpoint for real-time progress."""
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job not found")

    job = jobs[job_id]

    async def event_generator():
        last_log_idx = 0
        while True:
            current_logs = job.logs[last_log_idx:]
            if current_logs:
                for log_entry in current_logs:
                    yield {
                        "event": "progress",
                        "data": json.dumps({**job.to_dict(), "log": log_entry}),
                    }
                last_log_idx = len(job.logs)

            if job.status in ("done", "error"):
                yield {
                    "event": "complete",
                    "data": json.dumps(job.to_dict()),
                }
                break

            await job.wait_for_update(timeout=15.0)
            if last_log_idx == len(job.logs):
                yield {
                    "event": "progress",
                    "data": json.dumps({**job.to_dict(), "heartbeat": True}),
                }

    return EventSourceResponse(event_generator())


@app.get("/api/downloads/{filename}")
async def download_file(filename: str):
    """Serve completed video file."""
    output_root = Path(OUTPUT_DIR).resolve()
    filepath = (output_root / filename).resolve()
    try:
        filepath.relative_to(output_root)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid download path")

    if not filepath.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    ext = filepath.suffix.lower()
    if ext == ".srt":
        media_type = "application/x-subrip"
    elif ext == ".vtt":
        media_type = "text/vtt"
    else:
        media_type = "video/mp4"
    return FileResponse(str(filepath), media_type=media_type, filename=filepath.name)


@app.get("/")
async def root():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
