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
import shutil
import subprocess
import time
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sse_starlette.sse import EventSourceResponse

from app.cookies import (
    CookieExportError,
    check_cdp_status,
    cookie_file_matches_source,
    export_udemy_cookies,
    is_udemy_url,
    launch_udemy_debug_browser,
    netscape_file_has_access_token,
    check_instagram_cdp_status,
    export_instagram_cookies,
    launch_instagram_debug_browser,
    netscape_file_has_instagram_session,
    write_netscape_cookies,
    is_instagram_url as is_instagram_cookie_url,
    check_linkedin_cdp_status,
    export_linkedin_cookies,
    launch_linkedin_debug_browser,
    netscape_file_has_linkedin_session,
)
from app.cookie_registry import (
    PLATFORM_AUTH_COOKIES,
    PLATFORM_FOR_SOURCE,
    evaluate_cookie_file,
    find_usable_cookies,
    get_latest,
    record_latest,
)
from app.downloader import download_lecture, is_youtube_url, is_facebook_url, extract_facebook_video_id
from app.dubbing import dub_video
from app.timings import StageTimer
from app.dub_helpers import (
    apply_manual_translation,
    export_transcript_en,
    load_transcript_vi,
    translate_text_google,
    write_prompt_dich,
)
from app.run_context import create_run_dir, cleanup_run_dir
from app.progress import estimate_eta_seconds, format_duration_vi, sanitize_url_for_display


BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOWNLOADS_DIR = os.path.join(BASE_DIR, "downloads")
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
COOKIES_DIR = os.path.join(BASE_DIR, "cookies")
UPLOADS_DIR = os.path.join(DOWNLOADS_DIR, "_uploads")
SUB_MANUAL_DIR = os.path.join(BASE_DIR, "sub_manual")
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

FFMPEG_EXE = os.path.join(BASE_DIR, "ffmpeg.exe")
if not os.path.exists(FFMPEG_EXE):
    FFMPEG_EXE = os.path.join(BASE_DIR, "ffmpeg")
if not os.path.exists(FFMPEG_EXE):
    FFMPEG_EXE = "ffmpeg"

WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "small")
MAX_COOKIE_UPLOAD_BYTES = 2 * 1024 * 1024
MAX_VIDEO_UPLOAD_BYTES = 8 * 1024 * 1024 * 1024  # 8GB - generous cap for a local personal tool
VIDEO_UPLOAD_CHUNK_BYTES = 4 * 1024 * 1024
MAX_MANUAL_SUBTITLE_UPLOAD_BYTES = 5 * 1024 * 1024  # plain-text transcript, generous headroom

# Mot noi duy nhat liet ke nguon duoc ho tro trong thong bao loi — truoc day
# 3 diem goi lap lai chuoi nay va deu QUEN Coursera khi nguon do duoc them.
SUPPORTED_SOURCES_DETAIL = (
    "URL phải thuộc udemy.com/fpt.udemy.com, youtube.com, facebook.com, "
    "instagram.com, linkedin.com/learning hoặc coursera.org."
)

for directory in [DOWNLOADS_DIR, OUTPUT_DIR, COOKIES_DIR, UPLOADS_DIR, SUB_MANUAL_DIR]:
    os.makedirs(directory, exist_ok=True)

# Prevent Windows from sleeping while the server is running (allows screen to turn off)
import platform
if platform.system() == "Windows":
    try:
        import ctypes
        # ES_CONTINUOUS = 0x80000000, ES_SYSTEM_REQUIRED = 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
        print("[INFO] Da kich hoat che do chong ngu (Anti-Sleep) cho Windows. Man hinh van co the tat.", flush=True)
    except Exception as e:
        print(f"[WARN] Khong the kich hoat che do chong ngu: {e}", flush=True)

app = FastAPI(title="Udemy Video Dubber", version="2.0.0")
import os
cors_origins = ["http://127.0.0.1", "http://localhost"]
cors_origin_regex = (
    r"(chrome-extension://.*|https://.*\.udemy\.com|https://(.*\.)?youtube\.com"
    r"|https://(.*\.)?facebook\.com|https://(.*\.)?x\.com|https://(.*\.)?twitter\.com"
    r"|https://(.*\.)?instagram\.com|https://(.*\.)?linkedin\.com"
    r"|https://(.*\.)?coursera\.org|https://(.*\.)?deeplearning\.ai)"
)

if os.getenv("LIVE_SYNC_ANY_ORIGIN") == "1":
    cors_origins = ["*"]
    cors_origin_regex = None

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=cors_origin_regex,
    allow_origins=cors_origins,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

jobs: dict = {}
cookie_refs: dict = {}
active_tasks: dict = {}

# ── Event-loop lag heartbeat ─────────────────────────────────────────────────
# The server and TTS share one process: when synthesis saturates the CPU/GIL,
# the asyncio loop can starve for tens of seconds and every HTTP request the
# extension makes (manifest poll, audio blob) hangs with it — measured 12-64s
# per request on a real uncached job (2026-07-08), which is why "progressive
# delivery" produced nothing in the browser. This heartbeat makes that
# starvation VISIBLE: `loop_lag_stats` is exposed so tests/scripts can gate on
# it, and sustained lag prints a [WARN] so future regressions can't hide.
loop_lag_stats: dict = {"last_ms": 0.0, "max_ms": 0.0, "warned_at": 0.0}
_LOOP_LAG_INTERVAL_S = 0.5
_LOOP_LAG_WARN_MS = 1000.0


async def _loop_lag_heartbeat() -> None:
    loop = asyncio.get_running_loop()
    while True:
        before = loop.time()
        await asyncio.sleep(_LOOP_LAG_INTERVAL_S)
        lag_ms = max(0.0, (loop.time() - before - _LOOP_LAG_INTERVAL_S) * 1000.0)
        loop_lag_stats["last_ms"] = lag_ms
        if lag_ms > loop_lag_stats["max_ms"]:
            loop_lag_stats["max_ms"] = lag_ms
        if lag_ms > _LOOP_LAG_WARN_MS:
            now = time.monotonic()
            # Throttle to one warning per 10s — under sustained starvation
            # every tick would otherwise warn.
            if now - loop_lag_stats["warned_at"] > 10.0:
                loop_lag_stats["warned_at"] = now
                print(
                    f"[WARN] event-loop lag {lag_ms / 1000.0:.1f}s — HTTP requests "
                    f"(extension manifest/audio polling) are stalling behind TTS work",
                    flush=True,
                )


def _boost_event_loop_thread_priority() -> None:
    """Raise the event-loop thread's OS priority (Windows only).

    TTS deliberately saturates every core (6 workers × ONNX intra-op threads
    at NORMAL priority) — that's what makes synthesis fast. But the HTTP
    event loop runs at the same priority in the same process, so during
    synthesis it gets scheduled so rarely that trivial requests took 12-64s
    (measured 2026-07-08) and the extension received nothing "live". The
    loop's work is tiny (parse request, hand file I/O to a worker thread);
    letting it PREEMPT the inference threads costs synthesis nothing
    measurable and keeps the server responsive. Disable with
    LIVE_SYNC_LOOP_PRIORITY=0.
    """
    if platform.system() != "Windows":
        return
    if os.environ.get("LIVE_SYNC_LOOP_PRIORITY", "1").strip() == "0":
        return
    try:
        import ctypes
        THREAD_PRIORITY_ABOVE_NORMAL = 1
        handle = ctypes.windll.kernel32.GetCurrentThread()
        if ctypes.windll.kernel32.SetThreadPriority(handle, THREAD_PRIORITY_ABOVE_NORMAL):
            print("[INFO] Event-loop thread priority: ABOVE_NORMAL (HTTP stays responsive during TTS)", flush=True)
        else:
            print("[WARN] SetThreadPriority failed for the event-loop thread", flush=True)
    except Exception as e:
        print(f"[WARN] Could not boost event-loop thread priority: {e}", flush=True)


_sidecar_process = None
LIVE_SYNC_SIDECAR_PORT = int(os.environ.get("LIVE_SYNC_SIDECAR_PORT", "8898"))


def _spawn_delivery_sidecar() -> None:
    """Start the read-only delivery sidecar as a child process.

    Even with the loop-priority boost, TTS still produces multi-second GIL
    stalls in this process (heartbeat measured 2.9-5.2s bursts on a real
    uncached job) — enough to make the extension's audio-blob downloads
    crawl. The sidecar serves resolve/manifest/audio from disk in its own
    process, fully immune to synthesis load; the extension prefers it and
    falls back to this server when it isn't running. Disable with
    LIVE_SYNC_SIDECAR=0.
    """
    global _sidecar_process
    if os.environ.get("LIVE_SYNC_SIDECAR", "1").strip() == "0":
        return
    if "PYTEST_CURRENT_TEST" in os.environ:
        return  # tests exercise the sidecar app directly, never as a child process
    if _sidecar_alive():
        # Sidecar cua lan chay truoc van song (server bi tat cung, con mo coi):
        # dung lai no — spawn them chi lam process moi chet vi trung cong.
        print(f"[INFO] Delivery sidecar da chay san o :{LIVE_SYNC_SIDECAR_PORT} — dung lai.", flush=True)
        return
    try:
        env = dict(os.environ)
        env["OUTPUT_DIR"] = os.path.abspath(OUTPUT_DIR)
        # stderr ra file: truoc day DEVNULL nen sidecar chet (2026-10-17) khong de lai dau vet.
        os.makedirs("logs", exist_ok=True)
        log = open(os.path.join("logs", "delivery_sidecar.log"), "ab")
        _sidecar_process = subprocess.Popen(
            [
                sys.executable, "-m", "uvicorn", "app.delivery_sidecar:app",
                "--host", "127.0.0.1", "--port", str(LIVE_SYNC_SIDECAR_PORT),
                "--log-level", "warning",
            ],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=log,
        )
        log.close()  # process con giu handle rieng
        print(
            f"[INFO] Delivery sidecar: http://127.0.0.1:{LIVE_SYNC_SIDECAR_PORT} "
            f"(manifest/audio cho extension, mien nhiem voi tai TTS)",
            flush=True,
        )
    except Exception as e:
        _sidecar_process = None
        print(f"[WARN] Khong khoi dong duoc delivery sidecar: {e} — extension se dung port chinh.", flush=True)


SIDECAR_WATCHDOG_S = 30
SIDECAR_MAX_RESPAWNS = 10


def _sidecar_alive(timeout: float = 1.0) -> bool:
    """Co sidecar CUA TA tra loi o cong sidecar khong (khong nham voi app khac)."""
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{LIVE_SYNC_SIDECAR_PORT}/healthz", timeout=timeout) as resp:
            return json.loads(resp.read() or b"{}").get("role") == "live-sync-delivery-sidecar"
    except Exception:
        return False


async def _sidecar_watchdog() -> None:
    """Sidecar chet thi extension roi ve cong chinh — van chay nhung bi TTS lam
    tre (lag 7s do that). Kiem tra dinh ky, chet thi bat lai (co tran so lan)."""
    respawns = 0
    loop = asyncio.get_running_loop()
    while respawns < SIDECAR_MAX_RESPAWNS:
        await asyncio.sleep(SIDECAR_WATCHDOG_S)
        if await loop.run_in_executor(None, _sidecar_alive):
            continue
        code = _sidecar_process.poll() if _sidecar_process is not None else None
        print(f"[WARN] Delivery sidecar khong tra loi (exit={code}) — bat lai, xem logs/delivery_sidecar.log", flush=True)
        respawns += 1
        await loop.run_in_executor(None, _spawn_delivery_sidecar)


TTS_CACHE_GC_FIRST_DELAY_S = 600       # đợi server ổn định (VieNeu đang nạp) rồi mới quét
TTS_CACHE_GC_INTERVAL_S = 6 * 3600


def _active_job_urls() -> list[str]:
    return [j.download_url for j in list(jobs.values())
            if j.status not in _TERMINAL_JOB_STATUSES and getattr(j, "download_url", None)]


async def _tts_cache_gc_loop() -> None:
    """Tự dọn downloads/_cache/tts (xem app/tts_cache_gc.py). Lỗi không bao giờ
    làm chết vòng lặp — lần sau quét lại."""
    from app import tts_cache_gc

    await asyncio.sleep(TTS_CACHE_GC_FIRST_DELAY_S)
    while True:
        try:
            result = await asyncio.to_thread(
                tts_cache_gc.sweep, DOWNLOADS_DIR, OUTPUT_DIR, _active_job_urls())
            if result.removed:
                print(f"[CACHE] Dọn cache giọng: xoá {result.removed} video, "
                      f"giải phóng {result.freed_bytes / 1e9:.2f} GB, còn {result.kept_bytes / 1e9:.2f} GB", flush=True)
        except Exception as exc:
            print(f"[WARN] Dọn cache giọng lỗi: {exc}", flush=True)
        await asyncio.sleep(TTS_CACHE_GC_INTERVAL_S)


@app.on_event("startup")
async def _start_loop_lag_heartbeat() -> None:
    # Runs ON the loop thread — exactly the thread whose priority we boost.
    _boost_event_loop_thread_priority()
    # Shorter GIL switch interval (default 5ms): executor threads doing
    # Python-level work (numpy copies, pydub, json dumps of large manifests)
    # yield the GIL sooner, shrinking the loop's worst-case wait per
    # bytecode-bound stretch. Negligible throughput cost for this workload.
    if os.environ.get("LIVE_SYNC_GIL_SWITCH", "1").strip() != "0":
        sys.setswitchinterval(0.001)
    asyncio.create_task(_loop_lag_heartbeat())
    if "pytest" not in sys.modules:
        from app import perf_monitor
        perf_monitor.start(OUTPUT_DIR, lambda: loop_lag_stats["last_ms"])
    _spawn_delivery_sidecar()
    if os.environ.get("LIVE_SYNC_SIDECAR", "1").strip() != "0" and "pytest" not in sys.modules:
        asyncio.create_task(_sidecar_watchdog())
    if "pytest" not in sys.modules:
        asyncio.create_task(_tts_cache_gc_loop())
    if _should_prewarm_vieneu():
        asyncio.get_running_loop().run_in_executor(None, _prewarm_vieneu_engine)


def _should_prewarm_vieneu(in_tests: Optional[bool] = None) -> bool:
    """Nạp sẵn engine VieNeu lúc khởi động (tắt: VIENEU_PREWARM_ON_STARTUP=0).

    Không bao giờ chạy trong pytest (sẽ nạp model ~1GB), và không chạy khi cấu
    hình process pool — prewarm phải gọi force_thread_pool() trước, sẽ lặng lẽ
    đè lựa chọn đó.
    """
    if in_tests is None:
        in_tests = "pytest" in sys.modules
    if in_tests:
        return False
    if os.environ.get("VIENEU_PREWARM_ON_STARTUP", "1").strip() == "0":
        return False
    return os.environ.get("VIENEU_POOL", "thread").strip().lower() != "process"


def _prewarm_vieneu_engine() -> None:
    try:
        from app.dub_helpers import force_thread_pool, warm_vieneu_pool

        force_thread_pool()
        warm_vieneu_pool()
        print("[INFO] VieNeu da nap san luc khoi dong — job dau tien khong phai cho nap model.", flush=True)
    except Exception as e:
        print(f"[WARN] Nap san VieNeu luc khoi dong that bai ({type(e).__name__}: {e}) — se nap khi co job.", flush=True)


def _usable_live_sync_cache(job: "Job", cached: dict) -> bool:
    """Manifest cache dùng lại được khi đã đủ mọi câu, hoặc khi một job KHÁC
    trong tiến trình này đang làm dở chính nó (tránh hai job ghi cùng thư mục).

    Bản dở dang không còn ai làm (server khởi động lại / job chết giữa chừng)
    thì phải làm lại — trước đây nó được coi là cache hit: job báo "xong" ngay
    mà phần sau video không có tiếng.
    """
    from app import live_sync as _ls

    if _ls.manifest_is_complete(cached):
        return True
    return any(
        other is not job
        and getattr(other, "output_mode", None) == "live_sync"
        and getattr(other, "download_url", None) == job.download_url
        and getattr(other, "status", None) not in ("done", "error")
        for other in jobs.values()
    )


def _kick_vieneu_warmup(job: "Job") -> None:
    """Bắt đầu nạp engine NGAY đầu job (song song lấy phụ đề + dịch).

    warm_vieneu_pool idempotent + thread-safe: lời gọi await sau đó (ngay
    trước TTS) sẽ trả về ngay hoặc chờ đúng bản đang nạp dở.
    """
    if job.tts_engine != "vieneu":
        return
    asyncio.get_running_loop().run_in_executor(None, _prewarm_vieneu_engine)


@app.on_event("shutdown")
async def _stop_delivery_sidecar() -> None:
    global _sidecar_process
    if _sidecar_process is not None:
        try:
            _sidecar_process.terminate()
        except Exception:
            pass
        _sidecar_process = None

from app.routes_courses import router as _courses_router  # noqa: E402
app.include_router(_courses_router)

from app.routes_jobs_history import router as _jobs_history_router  # noqa: E402
app.include_router(_jobs_history_router)

from app.routes_learning import router as _learning_router  # noqa: E402
app.include_router(_learning_router)

from app.routes_presentation import router as _presentation_router  # noqa: E402
app.include_router(_presentation_router)

from app.routes_linkedin_course import router as _linkedin_course_router  # noqa: E402
app.include_router(_linkedin_course_router)

from app.routes_linkedin_translate import router as _linkedin_translate_router  # noqa: E402
app.include_router(_linkedin_translate_router)
from app.routes_translate_list import router as _translate_list_router  # noqa: E402
app.include_router(_translate_list_router)

from app.routes_live_sync_artifacts import router as _live_sync_artifacts_router  # noqa: E402
app.include_router(_live_sync_artifacts_router)

from app.routes_youtube import router as _youtube_router  # noqa: E402
app.include_router(_youtube_router)

from app.routes_sketchnote import router as _sketchnote_router  # noqa: E402
app.include_router(_sketchnote_router)

from app.routes_batch_youtube import router as _batch_youtube_router  # noqa: E402
app.include_router(_batch_youtube_router)

from app.routes_highlight import router as _highlight_router  # noqa: E402
app.include_router(_highlight_router)

from app.routes_reading import router as _reading_router  # noqa: E402
app.include_router(_reading_router)

from app import routes_audiobook  # noqa: E402
app.include_router(routes_audiobook.router)

from app.routes_text_translate import router as _text_translate_router  # noqa: E402
app.include_router(_text_translate_router)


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
        subtitle_options=None,
        multi_voice_cast: bool = False,
        voice_cast_mode: str = "off",
        voice_cast_strictness: str = "balanced",
        voice_fallback: str = "Ngọc Linh",
        use_cache: bool = False,
        output_mode: str = "video",
        force_rebuild_live_sync: bool = False,
        create_quiz: bool = True,
        create_presentation: bool = False,
    ):
        self.id = job_id
        self.download_url = url
        self.url = sanitize_url_for_display(url)
        self.source = source
        self.output_mode = output_mode
        self.force_rebuild_live_sync = force_rebuild_live_sync
        self.create_quiz = create_quiz
        self.create_presentation = create_presentation
        self.presentation_filename: Optional[str] = None
        self.combined_filename: Optional[str] = None
        self.youtube_video_id: Optional[str] = None
        self.youtube_url: Optional[str] = None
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
        self.use_cache: bool = use_cache
        self.subtitle_options = subtitle_options
        self.subtitle_filename: Optional[str] = None
        self.subtitle_ass_filename: Optional[str] = None
        self.subtitle_styled_video_filename: Optional[str] = None
        self.status = "queued"
        self.progress = 0
        self.message = "Dang cho xu ly..."
        self.created_at = datetime.now().isoformat()
        self.started_at = time.time()
        self.eta_seconds: Optional[int] = None
        self.metrics: dict = {}
        self.output_file: Optional[str] = None
        self.video_filename: Optional[str] = None
        self.live_sync_id: Optional[str] = None
        self.segments_raw: Optional[list[dict]] = None
        # Pre-pack segments (before merge_short_segments' output is optionally
        # packed by pack_segments) — lets submit_translation() accept a
        # translation pasted against either the packed or the original
        # per-line numbering (see LIVE_SYNC_PACKING).
        self.segments_prepack: Optional[list[dict]] = None
        self.imported_quiz: Optional[dict] = None
        self.live_sync_audio_url: Optional[str] = None
        self.live_sync_manifest_url: Optional[str] = None
        self.live_sync_cache_hit: bool = False
        self.error: Optional[str] = None
        self.logs: list[dict] = []
        self._event = asyncio.Event()

        # ─── Multi-voice Casting workflow ───
        self.multi_voice_cast = multi_voice_cast
        self.voice_cast_mode = voice_cast_mode
        self.voice_cast_strictness = voice_cast_strictness
        self.voice_fallback = voice_fallback
        self.voice_cast_overrides: dict = {}
        self._resume_cast_event = asyncio.Event()
        self.run_dir: Optional[str] = None
        # Live handles to subprocesses spawned on behalf of this job (yt-dlp,
        # ffmpeg extract/merge/stretch). Populated from worker threads via
        # run_in_executor, read/killed from the main event-loop thread on
        # cancel (see _kill_job_subprocesses). A plain list is safe here:
        # append/remove/iterate are individually atomic under the GIL, and
        # the kill sweep iterates a shallow copy to avoid mutate-while-
        # iterate hazards against a concurrently appending worker thread.
        self.active_subprocesses: list = []

        # ─── Manual translation workflow ───
        self.transcript_en: Optional[list[dict]] = None  # [{idx, text}, ...]
        self.transcript_vi: Optional[list[str]] = None
        self.video_path: Optional[str] = None
        self.output_path: Optional[str] = None
        self._resume_event = asyncio.Event()

        # ─── Manual subtitle import (auto subtitle download failed) ───
        self.subtitle_choice: Optional[str] = None  # "download_video" | "manual_import"
        self.manual_subtitle_path: Optional[str] = None
        self._subtitle_choice_event = asyncio.Event()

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

    def _live_eta_seconds(self) -> Optional[int]:
        """Đang TTS → ETA theo tốc độ TTS thật (perf_monitor); ngoài ra giữ
        ETA cũ. ETA cũ ngoại suy từ % tiến độ — % đó gồm cả lúc chờ dán bản
        dịch nên báo "4-5 phút" khi thực tế còn ~25 phút."""
        if self.status in ("done", "error", "cancelled"):
            return self.eta_seconds
        from app import perf_monitor
        tts_eta = perf_monitor.tracker.job_eta_s(self.id)
        if tts_eta is not None:
            return int(round(tts_eta))
        return self.eta_seconds

    def to_dict(self):
        d = {
            "id": self.id,
            "url": self.url,
            "ai_auto": self.ai_auto,
            "output_mode": self.output_mode,
            "status": self.status,
            "progress": self.progress,
            "message": self.message,
            "created_at": self.created_at,
            "elapsed_seconds": self.elapsed_seconds,
            "eta_seconds": self._live_eta_seconds(),
            "eta_label": format_duration_vi(self._live_eta_seconds()),
            "metrics": self.metrics,
            "output_file": self.video_filename,
            "subtitle_file": self.subtitle_filename or self.metrics.get("srt_file"),
            "subtitle_ass_file": self.subtitle_ass_filename or self.metrics.get("ass_file"),
            "subtitle_styled_video_file": self.subtitle_styled_video_filename or self.metrics.get("styled_video_file"),
            "presentation_file": self.presentation_filename or self.metrics.get("presentation_file"),
            "combined_file": self.combined_filename or self.metrics.get("combined_file"),
            "youtube_video_id": self.youtube_video_id,
            "youtube_url": self.youtube_url,
            "error": self.error,
            "logs": self.logs,
            "multi_voice_cast": self.multi_voice_cast,
            "voice_cast_mode": self.voice_cast_mode,
            "voice_cast_strictness": self.voice_cast_strictness,
            "voice_fallback": self.voice_fallback,
        }
        if self.live_sync_id:
            d["live_sync"] = {
                "sync_id": self.live_sync_id,
                "audio_url": self.live_sync_audio_url,
                "manifest_url": self.live_sync_manifest_url,
                "cache_hit": self.live_sync_cache_hit,
                # self.url is sanitize_url_for_display()'d (query string and
                # fragment stripped, for the job-history list) — using it
                # here breaks the "open original video" link for any URL
                # that needs its query string to resolve (e.g. YouTube's
                # ?v=<id>). download_url is the untouched original.
                "source_url": self.download_url,
            }
        # Expose transcript when awaiting translation.
        if self.status == "awaiting_translation" and self.transcript_en:
            d["transcript_en"] = self.transcript_en
        # Load and expose voice cast artifact when relevant.
        if self.run_dir and (self.status == "awaiting_cast_review" or self.multi_voice_cast):
            from app.artifacts import load_artifact
            cast_data = load_artifact(self.run_dir, "voice_cast")
            if cast_data:
                chars_data = load_artifact(self.run_dir, "character_inference")
                if chars_data:
                    char_map = {c["character_id"]: c for c in chars_data}
                    for entry in cast_data.get("entries", []):
                        cid = entry.get("character_id")
                        if cid in char_map:
                            entry["name"] = char_map[cid].get("name", cid)
                            entry["gender"] = char_map[cid].get("gender", "unknown")
                            entry["age"] = char_map[cid].get("age_range", "unknown")
                            entry["age_range"] = char_map[cid].get("age_range", "unknown")
                d["voice_cast"] = cast_data
        return d

    async def wait_for_update(self, timeout: float = 30.0):
        try:
            await asyncio.wait_for(self._event.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            pass


async def translate_segments_concurrently(segments: list, job: Job, base_percent: int, range_percent: int, content_mode: Optional[str] = None) -> list[str]:
    from deep_translator import GoogleTranslator
    from app.dub_helpers import translate_text_google, apply_tech_glossary

    translator = GoogleTranslator(source='auto', target='vi')
    sem = asyncio.Semaphore(15)
    translated_count = 0
    total = len(segments)

    if total == 0:
        return []

    mode = content_mode or job.content_mode

    async def translate_one(idx, text):
        nonlocal translated_count
        async with sem:
            t = await asyncio.get_running_loop().run_in_executor(
                None, translate_text_google, translator, text
            )
            if mode == "coding":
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


async def run_casting_pipeline(job: Job, segments: list[dict], translations: list[str]):
    from app.cinematic_models import episode_plan_from_segments
    from app.diarization import infer_speakers_from_text
    from app.casting_director import run_casting_director
    from app.dub_helpers import list_preset_voices
    from app.voice_cast import solve_casting, build_performance_plan
    from app.artifacts import save_artifact, load_artifact
    from app.voice_models import TurnPerformancePlan

    job.update("analyzing_characters", job.progress, "🤖 AI đang phân tích nhân vật thoại...")
    
    # 1. Build EpisodePlan
    episode_plan = episode_plan_from_segments(segments)
    for i, trans in enumerate(translations):
        if i < len(episode_plan.turns):
            episode_plan.turns[i].translation = trans
            
    # 2. Run text diarization hints
    diarization_hints = infer_speakers_from_text(segments)
    
    # 3. Run AI casting director
    job.update("casting_voices", job.progress, "🤖 AI đang phân vai và chọn giọng...")
    voices = list_preset_voices()
    characters, turns = await run_casting_director(episode_plan, translations, voices, diarization_hints)
    
    # Save intermediate artifacts
    save_artifact(job.run_dir, "episode_plan", episode_plan)
    save_artifact(job.run_dir, "diarization_hints", diarization_hints)
    save_artifact(job.run_dir, "character_inference", characters)
    save_artifact(job.run_dir, "turn_inference", turns)
    
    # 4. Build deterministic VoiceCast
    voice_cast = solve_casting(
        characters=characters,
        turns=turns,
        fallback_voice_name=job.voice_fallback,
        overrides=job.voice_cast_overrides,
        strictness=job.voice_cast_strictness,
    )
    
    # 5. Build TurnPerformancePlan
    performance_plan = build_performance_plan(characters, turns, voice_cast)
    
    # Save artifacts
    save_artifact(job.run_dir, "voice_cast", voice_cast)
    save_artifact(job.run_dir, "turn_performance_plan", performance_plan)
    
    # 6. Pause if review mode
    if job.voice_cast_mode == "review":
        job.update(
            "awaiting_cast_review",
            job.progress,
            "Chờ xác nhận phân vai và chọn giọng...",
            {
                "voice_cast": voice_cast.to_dict(),
                "voices": voices
            }
        )
        await job._resume_cast_event.wait()
        job._resume_cast_event.clear()
        
        # Reload potentially updated performance plan after user review
        plan_raw = load_artifact(job.run_dir, "turn_performance_plan")
        if plan_raw:
            performance_plan = TurnPerformancePlan.from_dict(plan_raw)
            
    return performance_plan


async def _translate_google_fallback(segments: list, content_mode: str) -> list[str]:
    from deep_translator import GoogleTranslator
    from app.dub_helpers import translate_text_google as _trans_google, apply_tech_glossary as _apply_glossary
    loop = asyncio.get_running_loop()
    _g = GoogleTranslator(source="auto", target="vi")
    trans = []
    for seg in segments:
        try:
            t = await loop.run_in_executor(None, _trans_google, _g, seg.get("text", ""))
            if content_mode == "coding":
                t = _apply_glossary(t)
        except Exception:
            t = ""
        trans.append(t or "")
    return trans


class TranslationUnavailableError(RuntimeError):
    """Mọi đường dịch (cache/AI/Google) đều không trả về câu nào."""


TRANSLATION_UNAVAILABLE_MESSAGE = (
    "Không dịch được video này: AI và Google Translate đều không trả về bản dịch "
    "(key AI hết hạn/sai hoặc Google đang chặn vì gọi quá nhiều). Kiểm tra key AI rồi thử lại."
)


def _is_blank_translation(text) -> bool:
    return not str(text or "").strip()


async def acquire_guarded_translations(
    job: Job,
    segments: list[dict],
    content_mode: str,
    ai_mode: bool,
    run_dir: Optional[str] = None,
) -> list[str]:
    from app import cache as _vcache
    from app import ai_director as _ai_director
    from app.ai_director import find_translation_quality_issues
    
    # 1. Cache hit
    cached_t = _vcache.get_cached_translations(job.download_url, content_mode, DOWNLOADS_DIR) if job.use_cache else None
    if cached_t and len(cached_t) == len(segments):
        job.update("translating", job.progress or 57, f"♻️ Bản dịch cache: {len(cached_t)} câu")
        trans = cached_t
        run_judge = False
    else:
        run_judge = True
        if ai_mode:
            # 2. Miss + AI mode
            trans = await _ai_director.translate_segments_ai(segments, content_mode, run_dir=run_dir)
            if trans is None:
                job.update("translating", job.progress or 57, "AI dịch không khả dụng → Google Translate...")
                trans = await _translate_google_fallback(segments, content_mode)
        else:
            # 3. Miss + Google Translate
            job.update("translating", job.progress or 57, "Dịch tự động qua Google Translate...")
            trans = await translate_segments_concurrently(segments, job, job.progress or 57, 10, content_mode=content_mode)
            
    # 4. Always guard
    job.update("translating", job.progress or 63, "⚖️ AI kiểm bản dịch trước TTS...")
    trans = await _ai_director.guard_and_refine_translations(segments, trans, content_mode, run_judge=run_judge)
    
    # 5. P2: Làm "blocking" hiện ra (visibility)
    issues = find_translation_quality_issues(segments, trans, content_mode)
    blocking_count = sum(1 for issue in issues if issue.get("severity") == "blocking")
    if blocking_count > 0:
        job.update("translating", job.progress or 63, f"⚠️ {blocking_count} câu English lọt xuống TTS (AI repair không khả dụng)")
        job.metrics["translation_blocking_remaining"] = blocking_count
        
    # Dịch hỏng hoàn toàn → dừng job với lý do rõ ràng, thay vì đi tiếp ra
    # một video câm mà vẫn báo "xong" (sự cố 2026-09-27: key AI hết hạn +
    # Google TooManyRequests).
    if segments and all(_is_blank_translation(t) for t in trans):
        raise TranslationUnavailableError(TRANSLATION_UNAVAILABLE_MESSAGE)

    # 6. Save cache — chỉ khi đủ mọi câu: câu rỗng do lỗi tạm thời mà lưu lại
    # thì mọi lần chạy sau của video này đều dùng lại chỗ rỗng đó.
    if job.use_cache and not any(_is_blank_translation(t) for t in trans):
        _vcache.save_translations_cache(job.download_url, content_mode, trans, DOWNLOADS_DIR)

    return trans


def _live_sync_settings(job: Job, translation_hash: Optional[str] = None) -> dict:
    mode = "ai_auto" if job.ai_auto else ("auto" if job.auto_translate else "manual")
    settings = {
        "target_language": "vi",
        "tts_engine": job.tts_engine,
        "voice": job.voice or "",
        "content_mode": job.content_mode,
        "translation_mode": mode,
        "quiz_enabled": getattr(job, "create_quiz", True),
    }
    if translation_hash:
        settings["translation_hash"] = translation_hash
    return settings


def _set_live_sync_result(job: Job, manifest: dict, cache_hit: bool) -> None:
    sync_id = manifest["sync_id"]
    job.live_sync_id = sync_id
    job.live_sync_audio_url = f"/api/live-sync/{sync_id}/audio"
    job.live_sync_manifest_url = f"/api/live-sync/{sync_id}/manifest"
    job.live_sync_cache_hit = cache_hit
    job.metrics["live_sync"] = {
        "sync_id": sync_id,
        "audio_url": job.live_sync_audio_url,
        "manifest_url": job.live_sync_manifest_url,
        "cache_hit": cache_hit,
        "duration_seconds": manifest.get("duration_seconds"),
    }


def _public_live_sync_manifest(manifest: dict, sync_id: Optional[str] = None) -> dict:
    from app import live_sync as _live_sync
    return _live_sync.public_manifest_payload(manifest, sync_id)


# Giữ reference các task nền sinh slide plan cho live sync — thiếu reference
# thì task có thể bị GC giữa chừng trước khi kịp ghi plan vào manifest.
_presentation_bg_tasks: set = set()


def _spawn_presentation_task(coro) -> None:
    task = asyncio.create_task(coro)
    _presentation_bg_tasks.add(task)
    task.add_done_callback(_presentation_bg_tasks.discard)


def _merge_presentation_plan_into_manifest(output_dir: str, sync_id: str, plan: dict) -> None:
    """Ghi presentation_plan vào manifest live-sync trên đĩa nếu chưa có.
    Chạy đồng bộ — caller đưa vào executor. Không bao giờ raise ra ngoài."""
    from app import live_sync as _live_sync

    existing = _live_sync.load_manifest(output_dir, sync_id)
    if existing is None or existing.get("presentation_plan"):
        return
    existing.pop("audio_path", None)
    existing.pop("manifest_path", None)
    existing["presentation_plan"] = plan
    _live_sync.save_manifest(output_dir, existing)


async def _augment_manifest_with_presentation_plan(
    output_dir: str,
    sync_id: str,
    segments: list,
    translations: list,
    video_duration_ms: int,
) -> None:
    """Sinh slide plan rồi backfill vào manifest có sẵn (đường cache-hit).
    Không bao giờ raise — lỗi chỉ log và bỏ qua, không ảnh hưởng job."""
    from app.presentation import generate_slide_plan

    try:
        plan = await generate_slide_plan(segments, translations, video_duration_ms)
    except Exception as exc:
        print(f"[PRESENT] Loi sinh slide plan cho live sync (bo qua): {exc}", flush=True)
        return
    if not plan or not plan.get("slides"):
        return
    try:
        await asyncio.get_running_loop().run_in_executor(
            None, _merge_presentation_plan_into_manifest, output_dir, sync_id, plan,
        )
    except Exception as exc:
        print(f"[PRESENT] Khong ghi duoc presentation_plan (bo qua): {exc}", flush=True)


async def _augment_manifest_from_task(plan_task, output_dir: str, sync_id: str) -> None:
    """Tail-safety: đợi task sinh plan xong rồi ghi vào manifest trên đĩa —
    cần khi TTS xong TRƯỚC khi AI sinh plan kịp (video ngắn), lúc đó
    run_live_sync_job đã return và các lần save trong job không còn nữa."""
    try:
        plan = await plan_task
    except Exception:
        return
    if not plan:
        return
    try:
        await asyncio.get_running_loop().run_in_executor(
            None, _merge_presentation_plan_into_manifest, output_dir, sync_id, plan,
        )
    except Exception as exc:
        print(f"[PRESENT] Khong ghi duoc presentation_plan (bo qua): {exc}", flush=True)


async def _resolve_subtitle_gap(job: Job, progress_cb, job_download_dir: str) -> Optional[str]:
    """Pause the job and let the user choose how to proceed when automatic
    subtitle download comes back empty (e.g. YouTube rate-limiting the
    caption endpoint — see the 429/DRM/PO-Token investigation this feature
    grew out of).

    Returns a ``sub_file`` path built from a manually-imported transcript, or
    ``None`` to fall through to the caller's existing video-download +
    Whisper fallback path.
    """
    job.subtitle_choice = None
    job.manual_subtitle_path = None
    job._subtitle_choice_event.clear()
    await progress_cb(
        "awaiting_subtitle_choice",
        10,
        "Không tải được phụ đề tự động — chọn tải video (nhận diện giọng nói) hoặc import file phụ đề thủ công.",
    )
    await job._subtitle_choice_event.wait()

    if job.subtitle_choice == "manual_import" and job.manual_subtitle_path:
        from app.dub_helpers import parse_manual_transcript_md, write_source_vtt, generated_subtitle_path
        segments = parse_manual_transcript_md(job.manual_subtitle_path)
        if not segments:
            await progress_cb(
                "downloading", 10,
                "File phụ đề thủ công không đọc được nội dung — chuyển sang tải video.",
            )
            return None
        sub_file = generated_subtitle_path(job_download_dir, job.id, lang="manual")
        write_source_vtt(segments, sub_file)
        await progress_cb(
            "downloading", 12,
            f"Đã import {len(segments)} câu từ file phụ đề thủ công.",
        )
        return sub_file

    await progress_cb("downloading", 10, "Đang tải video để nhận diện giọng nói...")
    return None


async def run_live_sync_job(job: Job, run_dir: str, progress_cb) -> None:
    """Build or reuse a persistent narration track for the Udemy, YouTube, or Facebook browser companion."""
    from app import perf_monitor
    # Job con của lô dịch gọi thẳng hàm này (không qua run_job) — tự gắn id.
    perf_monitor.CURRENT_JOB.set(job.id)
    from app import live_sync as _live_sync
    from app.downloader import download_subtitles_only
    from app.dub_helpers import (
        force_thread_pool,
        is_live_sync_packing_enabled,
        is_permanently_skippable_cue,
        merge_short_segments,
        pack_segments,
        parse_subtitle_file,
        split_long_segments,
        warm_vieneu_pool,
    )
    from app.dubbing import _job_scoped_voice_name, synthesize_tts_parallel

    await progress_cb("downloading", 3, "Dang chuan bi live sync audio...")
    job_download_dir = os.path.join(DOWNLOADS_DIR, job.id)
    os.makedirs(job_download_dir, exist_ok=True)

    try:
        _kick_vieneu_warmup(job)
        settings = _live_sync_settings(job)
        if not job.force_rebuild_live_sync and (job.auto_translate or job.ai_auto):
            cached = _live_sync.get_cached_manifest(OUTPUT_DIR, job.download_url, settings, source=job.source)
            if cached and not _usable_live_sync_cache(job, cached):
                print(
                    f"[LIVE-SYNC] {job.id}: manifest {cached.get('sync_id')} dở dang và không còn job nào "
                    f"đang làm ({cached.get('segments_ready')}/{cached.get('segments_total')}) — làm lại.",
                    flush=True,
                )
                cached = None
            if cached:
                _set_live_sync_result(job, cached, cache_hit=True)
                # Backfill nền: manifest cache cũ chưa có slide plan mà user
                # muốn bài trình bày → sinh plan từ chính segments đã lưu
                # trong manifest, KHÔNG đổi cache key (tránh mồ côi artifact).
                if job.create_presentation and not cached.get("presentation_plan"):
                    cached_segments = [
                        {
                            "start": float(s.get("orig_start", s.get("start", 0.0)) or 0.0),
                            "end": float(s.get("orig_end", s.get("end", 0.0)) or 0.0),
                            "text": str(s.get("text", "")),
                        }
                        for s in (cached.get("segments") or [])
                    ]
                    cached_translations = [
                        str(s.get("translation", "")) for s in (cached.get("segments") or [])
                    ]
                    if cached_segments:
                        _spawn_presentation_task(_augment_manifest_with_presentation_plan(
                            OUTPUT_DIR, str(cached["sync_id"]), cached_segments,
                            cached_translations,
                            round(float(cached.get("duration_seconds") or 0.0) * 1000),
                        ))
                await progress_cb("done", 100, f"Live sync da san sang tu cache: {cached['sync_id']}")
                return

        # Check cached subtitle first
        from app import cache as _vcache
        sub_file = None
        if job.use_cache:
            sub_file = _vcache.get_cached_subtitle(job.download_url, DOWNLOADS_DIR)
            if sub_file:
                await progress_cb("downloading", 8, "♻️ Phụ đề cache: Đang sử dụng phụ đề lưu trong cache...")

        if not sub_file:
            await progress_cb("downloading", 8, "Dang tai phu de (uu tien tieng Anh, khong tai video)...")
            sub_file = await download_subtitles_only(
                url=job.download_url,
                cookies_file=job.cookies_file,
                user_agent=job.user_agent,
                source=job.source,
                output_dir=job_download_dir,
                ffmpeg_path=FFMPEG_EXE,
                active_subprocesses=job.active_subprocesses,
            )

        if not sub_file:
            sub_file = await _resolve_subtitle_gap(job, progress_cb, job_download_dir)

        if not sub_file:
            fallback_enabled = os.environ.get("LIVE_SYNC_WHISPER_FALLBACK", "").strip() != "0"
            if fallback_enabled:
                await progress_cb("downloading", 12, "Khong tim thay phu de — dang tai audio nhe de nhan dien giong noi...")
                from app.downloader import download_audio_only
                wav_path = await download_audio_only(
                    url=job.download_url,
                    cookies_file=job.cookies_file,
                    user_agent=job.user_agent,
                    source=job.source,
                    output_dir=job_download_dir,
                    ffmpeg_path=FFMPEG_EXE,
                    progress_callback=progress_cb,
                    active_subprocesses=job.active_subprocesses,
                )
                if not wav_path or not os.path.exists(wav_path):
                    detailed_message = ""
                    for entry in reversed(job.logs):
                        if entry.get("stage") == "error" and entry.get("message"):
                            detailed_message = str(entry["message"]).strip()
                            break
                    message = detailed_message or "Tai audio that bai de tu tao phu de."
                    await progress_cb("error", 20, message)
                    job.error = message
                    return

                # Measure duration via wave stdlib module
                import wave
                try:
                    with wave.open(wav_path, "rb") as wf:
                        frames = wf.getnframes()
                        rate = wf.getframerate()
                        duration_sec = frames / float(rate)
                except Exception:
                    duration_sec = 600.0 # fallback

                eta_min = int(round((duration_sec / 3.0) / 60.0))
                eta_min = max(1, eta_min)
                await progress_cb("downloading", 15, f"Dang nhan dien giong noi (thoi luong ~{int(duration_sec // 60)} phut) — du kien ~{eta_min} phut tren CPU...")

                from app.dub_helpers import transcribe_audio, build_segments_from_words, write_source_vtt, generated_subtitle_path, resolve_whisper_language
                import gc

                # Execute Whisper in executor
                whisper_model_name = os.environ.get("LIVE_SYNC_WHISPER_MODEL", os.environ.get("WHISPER_MODEL", "small")).strip()
                loop = asyncio.get_running_loop()
                
                # Language auto-detect
                lang_param = resolve_whisper_language(None)
                
                trans_res = await loop.run_in_executor(
                    None,
                    lambda: transcribe_audio(
                        wav_path,
                        model_name=whisper_model_name,
                        language=lang_param,
                        vad=True,
                        word_timestamps=True,
                    )
                )
                # Garbage collect Whisper models immediately to free up memory before VieNeu warm
                gc.collect()

                detected_lang = trans_res.get("language", "en")
                segments = build_segments_from_words(trans_res)
                
                # Write to WebVTT
                sub_file = generated_subtitle_path(job_download_dir, job.id, lang=detected_lang)
                write_source_vtt(segments, sub_file)

                # Persist to cache
                if job.use_cache:
                    _vcache.save_subtitle_cache(job.download_url, sub_file, DOWNLOADS_DIR)
                    _vcache.save_segments_cache(job.download_url, segments, DOWNLOADS_DIR)
            else:
                await progress_cb("error", 20, "Live sync can phu de co timestamp; bai nay chua lay duoc phu de.")
                job.error = "Missing subtitles for live sync"
                return

        segments = parse_subtitle_file(sub_file)
        segments_prepack: list[dict] = []
        if segments:
            segments = split_long_segments(segments, max_ms=12_000)
            segments = merge_short_segments(segments)
            segments_prepack = segments
            # Packing merges close-adjacent captions into fewer, longer TTS
            # cues — shrinks tempo pressure per cue (the main driver of
            # Vietnamese TTS overrunning its slot and colliding with the next
            # cue) and cuts per-cue fixed overhead. Tradeoff: a packed cue
            # displays as ONE longer caption instead of per-original-line —
            # accepted; `always_attach_packed_from=True` keeps a mapping back
            # to segments_prepack on EVERY segment (not just merged ones) so
            # submit_translation can accept a translation pasted against
            # either the packed or the original per-line numbering.
            if is_live_sync_packing_enabled():
                segments = pack_segments(segments, always_attach_packed_from=True)
        if not segments:
            await progress_cb("error", 20, "Khong doc duoc phu de de tao live sync.")
            job.error = "Subtitle parse failed"
            return

        job.transcript_en = segments
        job.segments_raw = segments
        job.segments_prepack = segments_prepack or segments
        subtitle_checksum = _live_sync.file_sha256(sub_file)

        if job.auto_translate or job.ai_auto:
            translations = await acquire_guarded_translations(
                job, segments, job.content_mode, ai_mode=job.ai_auto, run_dir=run_dir
            )
            job.transcript_vi = translations
        else:
            formatted_segments = [
                {
                    "idx": i + 1,
                    "text": s["text"],
                    **({"packed_from": s["packed_from"]} if s.get("packed_from") else {}),
                }
                for i, s in enumerate(segments)
            ]
            job.transcript_en = formatted_segments
            await progress_cb(
                "awaiting_translation",
                45,
                "Cho ban dich tieng Viet de tao live sync...",
                {
                    "segment_total": len(segments),
                    "segments": formatted_segments,
                },
            )

            # Neu bai nay da co ban dich duoc nhap qua tinh nang "Dich ca khoa
            # hoc" (vd: job nay duoc tao lai boi extension khi nguoi dung luot
            # sang bai, hoac nguoi dung bam nut tao live sync chinh cho URL nay
            # thu cong) -> tu dong ap dung ngay, KHONG bat nguoi dung dan lai
            # ban dich cho rieng 1 video nay nua.
            # Mọi nguồn, không chỉ LinkedIn: lô "dịch theo danh sách link"
            # (Coursera/YouTube/Udemy...) dùng chung kho bản dịch này.
            from app.linkedin_translate_batches import find_imported_lecture_translation
            lecture_match = find_imported_lecture_translation(OUTPUT_DIR, job.download_url)
            if lecture_match and lecture_match.get("segment_count") == len(segments):
                apply_manual_translation(job, lecture_match["translation_text"])

            # Chạy lại một bản dở dang: bản dịch của MỌI cue đã nằm sẵn trong
            # manifest cũ (thực tế gặp: 1977/1977 cue đã dịch, chỉ 228 kịp TTS).
            # Bắt người dùng dán lại 1977 dòng chỉ vì TTS dừng giữa chừng là vô
            # lý — nạp thẳng bản dịch cũ. Nếu số cue lệch (phụ đề đổi, đổi cờ
            # packing/realign) thì KHÔNG áp dụng: cứ dừng chờ dán tay như thường,
            # thà tốn công còn hơn ghép nhầm lời vào sai chỗ.
            resume_sync_id = getattr(job, "resume_from_sync_id", None)
            if resume_sync_id and not job._resume_event.is_set():
                from app.live_sync_resume import stored_translation_text
                text, old_count = stored_translation_text(OUTPUT_DIR, resume_sync_id)
                if text and old_count == len(segments):
                    print(f"[RESUME] {job.id}: dung lai {old_count} ban dich tu {resume_sync_id}", flush=True)
                    apply_manual_translation(job, text)
                else:
                    print(
                        f"[RESUME] {job.id}: KHONG dung lai duoc ban dich cu "
                        f"(cu={old_count} cue, moi={len(segments)} cue) — cho dan tay.",
                        flush=True,
                    )

            await job._resume_event.wait()
            await _complete_pending_translation(job)
            # Landmark right after resume: if a job ever freezes at the
            # paste step again, presence/absence of this line pinpoints
            # whether the runner coroutine actually woke up (2026-07-08:
            # two jobs died invisibly with their last log being the
            # submit_translation message — nothing distinguished "runner
            # never woke" from "runner died mid-prep").
            await progress_cb("translating", 56, "Đã nhận bản dịch — chuẩn bị pipeline TTS...")
            translations = job.transcript_vi or []
            import hashlib as _hashlib
            translation_hash = _hashlib.sha256(
                json.dumps(translations, ensure_ascii=True, sort_keys=True).encode("utf-8")
            ).hexdigest()[:16]
            settings = _live_sync_settings(job, translation_hash=translation_hash)

        # Chụp lại bản dịch ở đúng giai đoạn "packed" (TRƯỚC khi realign đổi
        # ranh giới câu) để lưu vào manifest riêng — đây là giai đoạn duy nhất
        # có thể so sánh tất định giữa hai lần chạy khác nhau của cùng video.
        # `realign_segments_by_punctuation` thay đổi SỐ CÂU một cách có chủ ý
        # (gộp/tách theo dấu câu), nên số câu SAU realign gần như không bao
        # giờ trùng giữa hai lần chạy dù phụ đề gốc giống hệt nhau — so sánh
        # nhầm giai đoạn này (thực tế: 1243 packed vs 1977 realigned, cùng
        # một video) là lý do resume tự động luôn thất bại trước bản vá này.
        packed_segment_count = len(segments)
        packed_translations = list(translations)
        # Đo "có bản dịch → TTS xong": mốc 0 ở đây, in [TIMING-LS] ở từng chặng
        # + tổng thời gian ghi manifest/xuất mp3 (chạy chen với TTS).
        ls_t0 = time.monotonic()
        ls_io = {"export_s": 0.0, "export_n": 0, "start_save_s": 0.0, "start_save_n": 0}

        def _ls_mark(stage: str) -> None:
            print(f"[TIMING-LS] {job.id} {stage}: {time.monotonic() - ls_t0:.1f}s", flush=True)

        from app.dub_helpers import is_live_sync_punct_realign_enabled, realign_segments_by_punctuation
        if is_live_sync_punct_realign_enabled():
            segments, translations = realign_segments_by_punctuation(
                segments, translations, segments_prepack=segments_prepack
            )
            job.transcript_vi = translations
            job.transcript_en = segments
            job.segments_raw = segments

        key = _live_sync.build_settings_key(job.download_url, settings, source=job.source)
        target_dir = _live_sync.artifact_dir(OUTPUT_DIR, key.sync_id)
        if target_dir is None:
            raise RuntimeError("Invalid live sync artifact id")
        # exported_indices: which segment indexes are actually CONTAINED in
        # the audio file the /audio endpoint currently serves — snapshotted
        # from the accumulator's placed set only on a verified export. The
        # per-segment "in_audio" manifest field derives from this so the
        # extension can distinguish "TTS done, audio arriving in the next
        # export" (wait) from "audio already playable" — gating on the bare
        # ready flag let playback run into cues whose sound wasn't in the
        # downloaded blob yet (subs visible, no voice at the streaming
        # frontier).
        audio_export_state = {
            "version": -1,
            "filename": "",
            "path": None,
            "exported_indices": frozenset(),
        }

        def _versioned_audio_filename(version: int) -> str:
            return f"audio_{version:06d}.mp3"

        # Persistent accumulator: decodes+places each TTS clip exactly once
        # instead of re-decoding and re-overlaying every completed clip from
        # scratch on every periodic export (the old behavior scaled O(n) per
        # call / O(n^2) over a run — measured export cost 0.13s at 8 placed
        # clips vs 17.9s at 320 on the real video, not linear).
        timeline_accumulator = _live_sync.TimelineAccumulator(segments)

        # Cues that will NEVER produce TTS audio (too short, empty, or a
        # bracketed non-speech marker like [Music]) — synthesize_and_fit
        # always returns None for these, so a ready-count that only counts
        # truthy results can never reach segments_total. That stalls
        # isFullyStreamed() in the extension forever, which can pause
        # playback indefinitely if the timeline ever lands inside one of
        # these cues' windows. Counted as "ready" everywhere below instead.
        #
        # This is only the DELIBERATE-skip half of the picture: a cue that
        # looks synthesizable up front but permanently fails every rung of
        # the TTS retry ladder (garbled/unsupported characters, etc. — see
        # the "cue_failed" event in dub_helpers.synthesize_and_fit) is NOT
        # in this set, since is_permanently_skippable_cue can't know that in
        # advance. That half is covered separately below via
        # completed_indices/completed_snapshot: once on_segment_done has
        # fired for an index (success, skip, or permanent failure alike),
        # its fate is sealed — nothing will ever retry it again this job —
        # so it should count as "ready" (stop blocking playback) regardless
        # of whether real audio exists there. "Ready" therefore means
        # "sealed", not "has real audio"; a permanently-failed cue just
        # plays a silent gap instead of pausing the video forever.
        skippable_indices = {
            i for i, seg in enumerate(segments)
            if is_permanently_skippable_cue(
                seg.get("text", ""),
                translations[i] if i < len(translations) else "",
                int(seg.get("end", 0.0) * 1000) - int(seg.get("start", 0.0) * 1000),
            )
        }

        if job.tts_engine == "vieneu":
            force_thread_pool()
            await asyncio.get_running_loop().run_in_executor(None, warm_vieneu_pool)
        _ls_mark(f"pool_ready ({len(segments)} cues)")

        voice_name = _job_scoped_voice_name(job.voice, job.tts_engine, None, False)

        processing_indices: set[int] = set()
        # Every idx that has passed through on_segment_done, success or not —
        # forwarded to TimelineAccumulator so a permanently-failed cue (res
        # stays None) doesn't stall the sequential anti-overlap placement
        # walk waiting forever for a clip that will never arrive.
        completed_indices: set[int] = set()
        last_duration_ms = {"value": 0}

        def _fallback_duration_ms() -> int:
            end_seconds = 0.0
            for seg in segments:
                try:
                    end_seconds = max(end_seconds, float(seg.get("end", 0.0)))
                except (TypeError, ValueError):
                    continue
            return max(1, int(end_seconds * 1000))

        # Slide plan cho bài trình bày nổi trên trang gốc (extension): sinh
        # NỀN song song với TTS, không chặn pipeline. Mọi lần _build_manifest
        # (kể cả lưu tiến độ) nhúng kết quả nếu đã xong; tail-safety task ghi
        # thẳng vào đĩa nếu plan xong SAU khi job đã return.
        presentation_plan_state: dict = {"value": None}
        slide_plan_task: Optional[asyncio.Task] = None
        if job.create_presentation:
            async def _slide_plan_safe():
                from app.presentation import generate_slide_plan
                try:
                    plan = await generate_slide_plan(segments, translations, _fallback_duration_ms())
                except Exception as exc:
                    print(f"[PRESENT] Loi sinh slide plan (bo qua): {exc}", flush=True)
                    return None
                return plan if plan and plan.get("slides") else None

            slide_plan_task = asyncio.create_task(_slide_plan_safe())
            _presentation_bg_tasks.add(slide_plan_task)
            slide_plan_task.add_done_callback(_presentation_bg_tasks.discard)
            _spawn_presentation_task(_augment_manifest_from_task(
                slide_plan_task, OUTPUT_DIR, key.sync_id,
            ))

        def _build_manifest(
            results_so_far: list,
            segments_ready: int,
            export_audio: bool = True,
            processing_snapshot: set[int] | None = None,
            force_export: bool = False,
            completed_snapshot: set[int] | None = None,
        ) -> dict:
            # completed_snapshot MUST be taken at the same instant as
            # results_so_far, not the live `completed_indices` set — a
            # delayed/queued executor call would otherwise see a
            # completed_indices that has grown past what results_so_far
            # (frozen earlier) actually contains, and TimelineAccumulator's
            # sequential walk would mark that index "done, nothing to
            # place" and permanently skip real audio that simply hadn't
            # made it into THIS snapshot yet (root cause of segments that
            # show ready=true in the manifest but are silent in the
            # exported track — see the two-silent-segment investigation).
            # Needed unconditionally (not just when exporting audio) since
            # it now also feeds the per-segment "ready" field below.
            completed_for_export = (
                completed_snapshot if completed_snapshot is not None else set(completed_indices)
            )
            # Slide plan xong lúc nào thì mọi lần lưu SAU đó đều mang nó theo
            # (kể cả lưu tiến độ giữa chừng) — extension nhận được qua chính
            # các lần poll manifest sẵn có, không cần route mới.
            # CỐ Ý đọc Task.done()/.result() từ executor thread: chỉ là đọc
            # thuộc tính của task không bao giờ raise (xem _slide_plan_safe);
            # đọc stale chỉ làm plan trễ đúng 1 lần lưu, tự lành ở lần sau.
            if (
                slide_plan_task is not None
                and slide_plan_task.done()
                and presentation_plan_state["value"] is None
            ):
                try:
                    presentation_plan_state["value"] = slide_plan_task.result()
                except Exception:
                    presentation_plan_state["value"] = None
            # STRICTLY honor export_audio=False — never "helpfully" export
            # because the recorded audio path looks missing. Forcing an
            # export from a manifest-only path (on_segment_start) was one
            # leg of the mass ready-but-silent bug: those calls reached the
            # accumulator with an inconsistent results/completed pair and
            # sealed completed-but-unexported cues silent forever. The
            # initial placeholder save exports audio_000000 up front, so a
            # real audio file always exists for the manifest to reference.
            if export_audio:
                next_version = int(audio_export_state["version"]) + 1
                next_audio_filename = _versioned_audio_filename(next_version)
                next_audio_path = target_dir / next_audio_filename
                _exp_t0 = time.monotonic()
                exported_ms = _live_sync.export_timeline_audio(
                    segments, results_so_far, str(next_audio_path),
                    accumulator=timeline_accumulator, force=force_export,
                    completed_indices=completed_for_export,
                )
                ls_io["export_s"] += time.monotonic() - _exp_t0
                ls_io["export_n"] += 1
                # None = single-flight skip: no file was written for
                # next_audio_path, so recording it would leave the manifest
                # pointing at a phantom file. The is_file() check also
                # covers an export that returned a duration without
                # actually producing the file (crash between temp write
                # and rename, mocked/lying exporter) — only advance
                # version/filename/path on a verified real write.
                if exported_ms is not None and next_audio_path.is_file():
                    last_duration_ms["value"] = exported_ms
                    audio_export_state["version"] = next_version
                    audio_export_state["filename"] = next_audio_filename
                    audio_export_state["path"] = next_audio_path
                    # Exactly what the newly-served file contains — captured by
                    # the accumulator at buffer-copy time, not "placed now".
                    audio_export_state["exported_indices"] = (
                        timeline_accumulator.exported_indices_for(next_audio_path)
                    )
            duration_ms = last_duration_ms["value"] or _fallback_duration_ms()
            processing_source = processing_snapshot if processing_snapshot is not None else set(processing_indices)
            active_processing = {
                i for i in processing_source
                if 0 <= i < len(segments) and not (i < len(results_so_far) and results_so_far[i])
            }
            # Caption/ducking timing follows the ACTUAL placed audio window
            # (post anti-drift shift), not the raw source-cue timestamp —
            # otherwise the extension's caption/pause gating drifts out of
            # sync with cues TimelineAccumulator had to shift forward.
            placed = timeline_accumulator.placed_windows
            return {
                "manifest_version": 1,
                "sync_id": key.sync_id,
                "lecture_id": key.lecture_id,
                "settings_hash": key.settings_hash,
                "source_url": _live_sync.normalize_lecture_url(job.download_url),
                "source_host": _live_sync.source_host(job.download_url),
                "normalized_lecture_url": _live_sync.normalize_lecture_url(job.download_url),
                "created_at": datetime.now().isoformat(),
                "audio_filename": audio_export_state["filename"] or _versioned_audio_filename(0),
                "duration_seconds": round(duration_ms / 1000, 3),
                "subtitle_checksum": subtitle_checksum,
                "segments": [
                    {
                        "start": (placed[i][0] / 1000.0) if i in placed else float(seg.get("start", 0.0)),
                        "end": (placed[i][1] / 1000.0) if i in placed else float(seg.get("end", 0.0)),
                        "orig_start": float(seg.get("start", 0.0)),
                        "orig_end": float(seg.get("end", 0.0)),
                        "text": str(seg.get("text", "")),
                        "translation": translations[i] if i < len(translations) else "",
                        "ready": (
                            (bool(results_so_far[i]) if i < len(results_so_far) else False)
                            or i in skippable_indices
                            or i in completed_for_export
                        ),
                        # voiced: real TTS audio exists for this cue (a ready
                        # cue with voiced=False is silent by design — skipped
                        # or permanently failed — and must not block playback).
                        # in_audio: that audio is contained in the audio file
                        # currently served by /audio. voiced && !in_audio ⇒
                        # the sound arrives with the next export — the
                        # extension waits instead of playing a silent window.
                        "voiced": bool(results_so_far[i]) if i < len(results_so_far) else False,
                        "in_audio": i in audio_export_state["exported_indices"],
                        "processing": i in active_processing,
                        # Only present for a genuinely MERGED cue (packed_from
                        # length > 1) — lets a future consumer re-split the one
                        # long caption back into its original per-line timing
                        # for display, without needing to re-derive it from
                        # segments_prepack itself.
                        **(
                            {
                                "packed_from": seg["packed_from"],
                                "sub_segments": [
                                    {
                                        "start": float(segments_prepack[j].get("start", 0.0)),
                                        "end": float(segments_prepack[j].get("end", 0.0)),
                                        "text": str(segments_prepack[j].get("text", "")),
                                    }
                                    for j in seg["packed_from"]
                                    if 0 <= j < len(segments_prepack)
                                ],
                            }
                            if seg.get("packed_from") and len(seg["packed_from"]) > 1
                            else {}
                        ),
                    }
                    for i, seg in enumerate(segments)
                ],
                "segments_ready": segments_ready,
                "segments_processing": sorted(active_processing),
                "segments_total": len(segments),
                # Bản dịch + số câu ở giai đoạn "packed" (trước realign) —
                # dùng riêng cho resume/redo, KHÔNG dùng để hiển thị/phát;
                # xem ghi chú ở nơi hai biến này được gán trước realign.
                "packed_segment_count": packed_segment_count,
                "packed_translations": packed_translations,
                "presentation_plan": presentation_plan_state["value"],
                "ambient": {
                    "enabled": True,
                    "speaking_volume": 0.15,
                    "gap_volume": 0.45,
                },
            }

        # Save an initial (mostly-silent) manifest right away — the extension
        # can start polling immediately instead of waiting for any TTS to
        # finish, and this is what makes "watch after ~5 min of a 2h video"
        # possible: the manifest exists long before job.status hits "done".
        loop = asyncio.get_running_loop()
        placeholder_results: list = [None] * len(segments)
        await loop.run_in_executor(
            None, lambda: _live_sync.save_manifest(OUTPUT_DIR, _build_manifest(placeholder_results, 0))
        )

        await progress_cb("translating", 55, "Dang tong hop audio tieng Viet cho live sync...")

        # Incremental re-export state: throttled to every N finished segments
        # OR every K seconds (whichever comes first), so re-exporting doesn't
        # get called on every single segment for very long videos.
        live_results: list = [None] * len(segments)
        export_state = {"time": time.monotonic(), "last_cost": 0.0}
        # Xuất mp3 tạm THƯA và KHÔNG chặn TTS (2026-10-12). Trước đây mỗi lần
        # xuất được await ngay trong worker TTS: job 35 phút đo được 57 lần
        # xuất x 9,6s + 337 lần ghi manifest x 3,3s đều nằm trên đường đi của
        # TTS. Nay: tối thiểu 25s một lần, giãn theo chi phí lần xuất trước
        # (file dài dần → xuất lâu dần), chạy nền đơn luồng (single-flight).
        # Người dùng chấp nhận: dừng giữa chừng thì mất bản đang làm dở.
        EXPORT_MIN_INTERVAL_S = float(os.environ.get("LIVE_SYNC_EXPORT_MIN_INTERVAL_S", "25"))
        EXPORT_COST_FACTOR = 4.0
        START_SAVE_MIN_INTERVAL_S = float(os.environ.get("LIVE_SYNC_START_SAVE_INTERVAL_S", "3"))
        bg_io: dict = {
            "export": None, "export_again": False,
            "start_save": None, "start_save_dirty": False, "start_save_last": 0.0,
        }

        def _consistent_snapshot():
            # snapshot + completed_snapshot MUST be taken from the LIVE
            # results list in the same instant (no await in between) so the
            # pair stays consistent: every idx in completed_snapshot already
            # has live_results[idx] assigned (a real result, or None for a
            # permanent failure). The old code paired the live completed set
            # with `exported_results` — a list frozen at the last SUCCESSFUL
            # export, which lags far behind while an export is in flight —
            # and whenever that inconsistent pair reached the accumulator it
            # sealed every completed-but-unexported cue permanently silent
            # (58/143 cues on the fSq8TIY5T2A run).
            snapshot = list(live_results)
            processing_snapshot = set(processing_indices)
            completed_snapshot = set(completed_indices)
            ready_count = sum(
                1 for i, r in enumerate(snapshot)
                if r or i in skippable_indices or i in completed_snapshot
            )
            return snapshot, processing_snapshot, completed_snapshot, ready_count

        async def _coalesced_start_save():
            # Gộp mọi lần "bắt đầu câu" trong START_SAVE_MIN_INTERVAL_S thành
            # MỘT lần ghi manifest (chỉ metadata "đang xử lý", không xuất audio).
            # Lặp khi có câu mới bắt đầu SAU lúc chụp snapshot, để trạng thái
            # mới nhất luôn tới được đĩa.
            try:
                while bg_io["start_save_dirty"]:
                    wait_s = START_SAVE_MIN_INTERVAL_S - (time.monotonic() - bg_io["start_save_last"])
                    if wait_s > 0:
                        await asyncio.sleep(wait_s)
                    bg_io["start_save_dirty"] = False
                    snapshot, processing_snapshot, completed_snapshot, ready_count = _consistent_snapshot()
                    bg_io["start_save_last"] = time.monotonic()
                    _ss_t0 = time.monotonic()
                    try:
                        await loop.run_in_executor(
                            None,
                            lambda: _live_sync.save_manifest(
                                OUTPUT_DIR,
                                _build_manifest(
                                    snapshot,
                                    ready_count,
                                    export_audio=False,
                                    processing_snapshot=processing_snapshot,
                                    completed_snapshot=completed_snapshot,
                                ),
                            ),
                        )
                    except Exception as e:
                        print(f"[WARN] on_segment_start: Failed to save manifest: {e}", flush=True)
                    ls_io["start_save_s"] += time.monotonic() - _ss_t0
                    ls_io["start_save_n"] += 1
            finally:
                bg_io["start_save"] = None

        async def on_segment_start(idx):
            processing_indices.add(idx)
            bg_io["start_save_dirty"] = True
            if bg_io["start_save"] is None:
                bg_io["start_save"] = asyncio.create_task(_coalesced_start_save())

        def _was_prioritized(idx) -> bool:
            from app.dubbing import get_scheduler

            scheduler = get_scheduler(key.sync_id)
            return scheduler is not None and idx in scheduler.bumped

        async def _background_export():
            # Lặp lại ngay khi trong lúc đang xuất có cue GẤP (người xem đang
            # chờ câu đó, hoặc file chưa có câu nào) — không đợi hết khoảng giãn.
            try:
                while True:
                    bg_io["export_again"] = False
                    await _export_once(*_consistent_snapshot())
                    if not bg_io["export_again"]:
                        break
            finally:
                bg_io["export"] = None

        async def _export_once(snapshot, processing_snapshot, completed_snapshot, ready_count):
            def _periodic_save():
                # Refresh the active-stream stamp alongside each periodic
                # save — the sidecar ignores stamps older than 5 minutes so a
                # crashed server's mark can't pin a dead job as "active".
                _live_sync.mark_stream_active(OUTPUT_DIR, key.sync_id)
                _live_sync.save_manifest(
                    OUTPUT_DIR,
                    _build_manifest(
                        snapshot,
                        ready_count,
                        processing_snapshot=processing_snapshot,
                        completed_snapshot=completed_snapshot,
                    ),
                )

            t0 = time.monotonic()
            try:
                await loop.run_in_executor(None, _periodic_save)
            except Exception as e:
                print(f"[WARN] on_segment_done: Failed to save manifest/audio: {e}", flush=True)
            finally:
                export_state["last_cost"] = time.monotonic() - t0

        async def on_segment_done(idx, res):
            processing_indices.discard(idx)
            live_results[idx] = res
            completed_indices.add(idx)
            # Gấp = (a) file đang phục vụ chưa chứa câu nào: xuất ở mỗi câu xong
            # cho tới khi có câu đầu tiên (đo: tiếng đầu vào file trễ ~65s nếu
            # chờ đủ 8 câu; worker song song xong câu 3 trước câu 0 nên không
            # dùng số phiên bản; file lúc này chỉ dài ~1s nên xuất gần như miễn
            # phí), hoặc (b) người xem đang dừng chờ đúng câu này (/prioritize
            # bump — thường do mở giữa video): accumulator đặt nó ngay, phải
            # công bố ngay thay vì chờ hết khoảng giãn.
            urgent = not audio_export_state["exported_indices"] or _was_prioritized(idx)
            if bg_io["export"] is not None:
                if urgent:
                    bg_io["export_again"] = True
                return  # đang xuất dở — câu gấp được xuất ngay sau lượt này
            now = time.monotonic()
            interval = max(EXPORT_MIN_INTERVAL_S, EXPORT_COST_FACTOR * export_state["last_cost"])
            if not urgent and (now - export_state["time"]) < interval:
                return
            export_state["time"] = now
            # Snapshot được chụp bên trong task (không await xen giữa) — xem
            # _consistent_snapshot.
            bg_io["export"] = asyncio.create_task(_background_export())

        async def _drain_background_io() -> None:
            """Trước khi lưu bản cuối: đợi hết việc ghi nền đang dở (tối đa
            ~START_SAVE_MIN_INTERVAL_S + một lần xuất). KHÔNG cancel: task bị
            hủy giữa lúc thread executor đang ghi vẫn ghi xong SAU manifest
            cuối và đè nó bằng bản cũ."""
            for task in (bg_io["export"], bg_io["start_save"]):
                if task is None:
                    continue
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass

        from app.cache import _video_id
        video_id = _video_id(job.download_url)

        # Stamp this sync_id as actively streaming so the delivery sidecar
        # (a separate process — it can't see get_scheduler()) ranks it first
        # in resolve, same as the main server does via the in-memory
        # scheduler registry.
        _live_sync.mark_stream_active(OUTPUT_DIR, key.sync_id)
        try:
            results = await synthesize_tts_parallel(
                segments=segments,
                translations=translations,
                ffmpeg_exe=FFMPEG_EXE,
                work_dir=run_dir,
                progress_callback=progress_cb,
                engine=job.tts_engine,
                voice_name=voice_name,
                scheduler_key=key.sync_id,
                on_segment_start=on_segment_start,
                on_segment_done=on_segment_done,
                video_id=video_id,
            )
        finally:
            _live_sync.mark_stream_inactive(OUTPUT_DIR, key.sync_id)
            await _drain_background_io()
        _ls_mark("tts_done")
        print(
            f"[TIMING-LS] {job.id} io: export {ls_io['export_n']}x {ls_io['export_s']:.1f}s, "
            f"start-save {ls_io['start_save_n']}x {ls_io['start_save_s']:.1f}s",
            flush=True,
        )

        # Final save — guarantees a fully up-to-date manifest+audio regardless
        # of the incremental throttle above.
        processing_indices.clear()

        # Every index is done by now (synthesize_tts_parallel only returns after
        # every on_segment_done has fired) — pass the full range explicitly
        # rather than the live completed_indices set, so the guaranteed final
        # placement pass can never be shortchanged by a stale/incomplete view.
        # Also makes every segment count as "ready" here (sealed, whether it
        # has real audio or not) — there is nothing left that could ever
        # resolve a permanently-failed cue after this point.
        final_completed = set(range(len(segments)))
        ready_count = sum(
            1 for i, r in enumerate(results)
            if r or i in skippable_indices or i in final_completed
        )
        manifest = None
        max_final_attempts = 5
        await progress_cb("merging", 95, "Dang ghep va kiem tra audio tong cho live sync...")
        for attempt in range(max_final_attempts):
            attempted_audio = target_dir / _versioned_audio_filename(int(audio_export_state["version"]) + 1)
            _live_sync.record_export_event(attempted_audio, "finalize_start", job_id=job.id,
                                          attempt=attempt + 1, total=len(segments), ready=ready_count)
            try:
                manifest = _build_manifest(
                    results, ready_count, force_export=True, completed_snapshot=final_completed
                )
                if manifest["audio_filename"] != attempted_audio.name:
                    raise RuntimeError("Final audio export did not produce a new file")
                _live_sync.save_manifest(OUTPUT_DIR, manifest)
                _live_sync.record_export_event(attempted_audio, "finalize_complete", job_id=job.id,
                                              attempt=attempt + 1, total=len(segments))
                break
            except Exception as e:
                _live_sync.record_export_event(attempted_audio, "finalize_error", job_id=job.id,
                                              attempt=attempt + 1, error=e)
                if attempt == max_final_attempts - 1:
                    print(f"[ERROR] Final save failed after {max_final_attempts} attempts: {e}", flush=True)
                    # Audio export keeps failing (e.g. the extension is
                    # actively streaming audio.mp3 via FileResponse, which
                    # holds an open handle on Windows) — but the readiness
                    # metadata below is already fully correct (final_completed
                    # covers every index), and save_manifest is a plain
                    # synchronous JSON write, not subject to the same
                    # FileResponse file-lock contention as the audio export.
                    # Without this, the on-disk manifest stays stuck at
                    # whatever the last successful periodic on_segment_done
                    # save left it at — FOREVER, since the job has already
                    # finished and nothing will ever retry it again. That
                    # desync is exactly what permanently stalls the
                    # extension's isFullyStreamed() gate and pauses playback
                    # indefinitely at a segment that's actually done.
                    manifest = manifest or _build_manifest(results, ready_count, export_audio=False)
                    try:
                        _live_sync.save_manifest(OUTPUT_DIR, manifest)
                    except Exception as e2:
                        _live_sync.record_export_event(attempted_audio, "manifest_fallback_error",
                                                      job_id=job.id, error=e2)
                        print(f"[ERROR] Final manifest-only fallback save also failed: {e2}", flush=True)
                    # Ready TTS cues can still be absent from the last served
                    # audio. Reporting done would leave the extension waiting
                    # forever and delete the fitted WAVs needed for recovery.
                    raise RuntimeError(
                        "Khong xuat duoc audio live sync cuoi; da giu file tam de khoi phuc."
                    ) from e
                else:
                    print(f"[WARN] Final save attempt {attempt + 1} failed: {e}. Retrying in 0.5s...", flush=True)
                    await asyncio.sleep(0.5)

        # Prune superseded progressive exports: every periodic export left a
        # full-length audio_NNNNNN.mp3 (~6MB each on a 24-min video, 10+ per
        # job) but only the final one is ever served again. Best-effort — a
        # version an extension is still streaming holds a Windows file lock
        # and simply survives until the next job prunes it. Stale *.tmp files
        # (crashed/cancelled atomic exports) go the same way.
        final_audio_name = str(audio_export_state["filename"] or "")
        if final_audio_name:
            for stale in list(target_dir.glob("audio_*.mp3")) + list(target_dir.glob("*.tmp")):
                if stale.name == final_audio_name:
                    continue
                try:
                    stale.unlink()
                except OSError:
                    pass

        _ls_mark("final_saved")
        loaded = _live_sync.load_manifest(OUTPUT_DIR, key.sync_id) or manifest
        _set_live_sync_result(job, loaded, cache_hit=False)

        if getattr(job, "imported_quiz", None):
            job.imported_quiz["sync_id"] = key.sync_id
            job.imported_quiz["duration_seconds"] = loaded.get("duration_seconds") or job.imported_quiz.get("duration_seconds")
            from app import learning_store
            learning_store.save_quiz_plan(OUTPUT_DIR, job.imported_quiz)

        await progress_cb("done", 100, f"Live sync da san sang: {key.sync_id}")
    finally:
        if job.status == "done":
            cleanup_run_dir(run_dir)
        else:
            print(f"[WARN] Live-sync job did not finish successfully (status={job.status}). Retaining run directory for debug/cache: {run_dir}", flush=True)
        if os.path.isdir(job_download_dir):
            try:
                shutil.rmtree(job_download_dir)
            except Exception as err:
                print(f"[WARN] Khong xoa duoc live sync temp dir {job_download_dir}: {err}", flush=True)


def _mark_video_download_failed(job: Job, fallback_message: str, percent: int = 40) -> None:
    """Preserve downloader-specific errors and point protected Udemy lectures to live sync."""
    existing_message = ""
    if job.status == "error":
        existing_message = (job.message or job.error or "").strip()
    if not existing_message:
        for entry in reversed(job.logs):
            if entry.get("stage") == "error" and entry.get("message"):
                existing_message = str(entry["message"]).strip()
                break

    message = existing_message or fallback_message
    if job.source == "udemy" and "live sync" not in message.lower():
        message = (
            f"{message} Neu bai hoc bi chan tai hoac DRM, chon che do "
            "Live sync Udemy de tao voice Viet tu phu de va dong bo ngay tren browser."
        )

    progress = job.progress if job.status == "error" else percent
    job.update("error", progress, message)
    job.error = message


async def run_job(job: Job):
    """Execute the full download + dub pipeline."""
    from app import perf_monitor
    perf_monitor.CURRENT_JOB.set(job.id)
    _jobs_store = None
    try:
        from app import cache as _vcache
        from app import jobs_store as _jobs_store

        async def progress_cb(stage, pct, msg, meta=None):
            job.update(stage, pct, msg, meta)
            _jobs_store.save_job_snapshot(OUTPUT_DIR, job)
            if stage == "awaiting_translation" and meta and "segments" in meta:
                job.transcript_en = meta["segments"]

        job.update("downloading", 2, "Bat dau tai video...")

        # Create a unique run directory for all intermediate files of this job.
        run_dir = create_run_dir(BASE_DIR)
        job.run_dir = run_dir

        # Shared StageTimer for the whole job — passed into dub_video so
        # download/translate-guard/Whisper marks made here land in the same
        # timings.json as dub_video's own stage marks (latency audit).
        _timer = StageTimer()

        if job.multi_voice_cast:
            from app.dub_helpers import force_thread_pool as _force_thread_pool
            _force_thread_pool()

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
        elif job.source == "instagram":
            if not job.cookies_file or not os.path.exists(job.cookies_file):
                job.update("error", 0, "Can cookies.txt de tai video tu Instagram.")
                job.error = "Missing cookies file"
                return

            if not netscape_file_has_instagram_session(job.cookies_file):
                job.update(
                    "error",
                    0,
                    "cookies.txt thieu sessionid (chua dang nhap). Bam 'Mo Edge helper' (Instagram), "
                    "dang nhap instagram.com trong cua so do, roi bam 'Tao cookies.txt' lai.",
                )
                job.error = "Cookies missing sessionid (not logged in)"
                return
        elif job.source == "linkedin_learning":
            if not job.cookies_file or not os.path.exists(job.cookies_file):
                job.update("error", 0, "Can cookies.txt de tai video tu LinkedIn Learning.")
                job.error = "Missing cookies file"
                return

            if not netscape_file_has_linkedin_session(job.cookies_file):
                job.update(
                    "error",
                    0,
                    "cookies.txt thieu li_at (chua dang nhap). Bam 'Mo Edge helper' (LinkedIn), "
                    "dang nhap linkedin.com trong cua so do, roi bam 'Tao cookies.txt' lai.",
                )
                job.error = "Cookies missing li_at (not logged in)"
                return

        if job.output_mode == "live_sync":
            await run_live_sync_job(job, run_dir, progress_cb)
            return

        job_download_dir = os.path.join(DOWNLOADS_DIR, job.id)
        os.makedirs(job_download_dir, exist_ok=True)

        audio_first_task = None

        # ── Download helper: check cache first, save on success ──────────────
        async def _download_with_cache(cb=None) -> Optional[str]:
            if audio_first_task is not None:
                try:
                    path = await audio_first_task
                    if path and job.use_cache:
                        _vcache.save_video_cache(job.download_url, path, DOWNLOADS_DIR)
                    return path
                except Exception as e:
                    print(f"[WARN] audio_first_task failed: {e}", flush=True)
            cached = _vcache.get_cached_video(job.download_url, DOWNLOADS_DIR) if job.use_cache else None
            if cached:
                job.update("downloading", 40, f"♻️ Video cache: {os.path.basename(cached)}")
                return cached
            path = await download_lecture(
                url=job.download_url, cookies_file=job.cookies_file,
                user_agent=job.user_agent, source=job.source,
                output_dir=job_download_dir, ffmpeg_path=FFMPEG_EXE,
                progress_callback=cb or progress_cb,
                active_subprocesses=job.active_subprocesses,
            )
            if path and job.use_cache:
                _vcache.save_video_cache(job.download_url, path, DOWNLOADS_DIR)
            return path

        # Callback dùng để lưu Whisper segments từ nhánh sequential
        async def _on_segments_ready(segs: list) -> None:
            if job.use_cache:
                _vcache.save_segments_cache(job.download_url, segs, DOWNLOADS_DIR)

        # Scan for existing downloads of the same video/lecture to rescue/resume
        if job.use_cache:
            import glob
            import re
            from app.sources import resolve_profile
            video_id = resolve_profile(job.download_url).extract_id(job.download_url)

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
                    loop = asyncio.get_running_loop()
                    for item in os.listdir(best_path):
                        s = os.path.join(best_path, item)
                        d = os.path.join(job_download_dir, item)
                        if os.path.isfile(s) and not os.path.exists(d) and (f"[{video_id}]" in item or video_id in item):
                            try:
                                await loop.run_in_executor(None, shutil.copy2, s, d)
                            except Exception as e:
                                print(f"[RESCUE ERROR] Failed to copy {s} -> {d}: {e}", flush=True)

        # Check segment cache first — skips both VTT download and Whisper
        segments = _vcache.get_cached_segments(job.download_url, DOWNLOADS_DIR) if job.use_cache else []
        sub_file = None

        if segments:
            job.update("downloading", 5, f"♻️ Phân đoạn cache: {len(segments)} câu — bỏ qua nhận diện giọng nói")
        else:
            # Try to download subtitles first to bypass Whisper in parallel
            job.update("downloading", 2, "Đang kiểm tra phụ đề/metadata...")
            from app.downloader import download_subtitles_only
            sub_file = await download_subtitles_only(
                url=job.download_url,
                cookies_file=job.cookies_file,
                user_agent=job.user_agent,
                source=job.source,
                output_dir=job_download_dir,
                ffmpeg_path=FFMPEG_EXE,
                active_subprocesses=job.active_subprocesses,
            )

            if not sub_file:
                sub_file = await _resolve_subtitle_gap(job, progress_cb, job_download_dir)

            if sub_file:
                from app.dub_helpers import parse_subtitle_file, split_long_segments, merge_short_segments, maybe_pack_segments
                segments = parse_subtitle_file(sub_file)
                if segments:
                    segments = split_long_segments(segments, max_ms=12_000)
                    segments = merge_short_segments(segments)
                    segments = maybe_pack_segments(segments)
                    if job.use_cache:
                        _vcache.save_segments_cache(job.download_url, segments, DOWNLOADS_DIR)
            elif os.environ.get("AUDIO_FIRST_TRANSCRIBE", "").strip() != "0":
                # Start downloading the full video in the background task
                async def _bg_full_download():
                    cached = _vcache.get_cached_video(job.download_url, DOWNLOADS_DIR) if job.use_cache else None
                    if cached:
                        return cached
                    return await download_lecture(
                        url=job.download_url, cookies_file=job.cookies_file,
                        user_agent=job.user_agent, source=job.source,
                        output_dir=job_download_dir, ffmpeg_path=FFMPEG_EXE,
                        progress_callback=progress_cb,
                        active_subprocesses=job.active_subprocesses,
                    )
                
                audio_first_task = asyncio.create_task(_bg_full_download())

                # Parallel audio download and Whisper transcription
                try:
                    job.update("downloading", 8, "Không tìm thấy phụ đề — đang tải audio song song để nhận diện...")
                    from app.downloader import download_audio_only
                    wav_path = await download_audio_only(
                        url=job.download_url,
                        cookies_file=job.cookies_file,
                        user_agent=job.user_agent,
                        source=job.source,
                        output_dir=job_download_dir,
                        ffmpeg_path=FFMPEG_EXE,
                        progress_callback=progress_cb,
                        active_subprocesses=job.active_subprocesses,
                    )
                    _timer.mark("audio_only_download_done")
                    if wav_path and os.path.exists(wav_path):
                        import wave
                        try:
                            with wave.open(wav_path, "rb") as wf:
                                duration_sec = wf.getnframes() / float(wf.getframerate())
                        except Exception:
                            duration_sec = 600.0
                        
                        eta_min = max(1, int(round((duration_sec / 3.0) / 60.0)))
                        job.update("downloading", 10, f"Đang nhận diện giọng nói (~{int(duration_sec // 60)} phút) — dự kiến ~{eta_min} phút...")
                        
                        from app.dub_helpers import transcribe_audio, build_segments_from_words, write_source_vtt, generated_subtitle_path, resolve_whisper_language
                        import gc
                        
                        loop = asyncio.get_running_loop()
                        lang_param = resolve_whisper_language(None)
                        trans_res = await loop.run_in_executor(
                            None,
                            lambda: transcribe_audio(
                                wav_path,
                                model_name=WHISPER_MODEL,
                                language=lang_param,
                                vad=True,
                                word_timestamps=True,
                            )
                        )
                        gc.collect()
                        _timer.mark("whisper_done")

                        raw_segs = build_segments_from_words(trans_res)
                        if raw_segs:
                            from app.dubbing import is_cinematic_quality_enabled
                            min_words = 8 if is_cinematic_quality_enabled() else 6
                            from app.dub_helpers import split_long_segments, merge_short_segments, maybe_pack_segments
                            segments = split_long_segments(raw_segs, max_ms=12_000)
                            segments = merge_short_segments(segments, min_words=min_words)
                            segments = maybe_pack_segments(segments)

                            # Cache it
                            if job.use_cache:
                                _vcache.save_segments_cache(job.download_url, segments, DOWNLOADS_DIR)
                                detected_lang = trans_res.get("language", "en")
                                sub_file = generated_subtitle_path(job_download_dir, job.id, lang=detected_lang)
                                write_source_vtt(segments, sub_file)
                                _vcache.save_subtitle_cache(job.download_url, sub_file, DOWNLOADS_DIR)
                                
                            job.update("downloading", 15, f"Nhận diện giọng nói hoàn tất, thu được {len(segments)} phân đoạn.")
                except Exception as e:
                    print(f"[WARN] Audio-first transcription failed: {e}", flush=True)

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

                trans = await acquire_guarded_translations(job, segs, content_for_trans, ai_mode=True, run_dir=run_dir)
                return trans, cfg

            if segments:
                # ── Có phân đoạn (từ cache / phụ đề): tải ‖ suy luận, rồi TTS
                # chồng lên PHẦN CÒN LẠI của tải (như nhánh pipelined bên dưới) ──
                job.transcript_en = segments
                job.update("downloading", 5, "🤖 AI Auto: tải video + phân tích song song...")

                async def _bg_download_ai():
                    return await _download_with_cache(progress_cb)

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
                warm_task = asyncio.create_task(_bg_warm())

                # Suy luận AI + dịch là thuần văn bản — không cần video, nên
                # chạy NGAY (không gather với download) để biết translations
                # càng sớm càng tốt và bắt đầu TTS trong lúc download vẫn
                # đang chạy dở, thay vì chờ CẢ HAI xong mới bắt đầu TTS.
                translations, cfg = await _reason(segments)
                from app.dub_helpers import is_batch_punct_realign_enabled, realign_segments_by_punctuation
                if is_batch_punct_realign_enabled():
                    segments, translations = realign_segments_by_punctuation(segments, translations)
                    job.transcript_vi = translations
                    job.transcript_en = segments
                    job.segments_raw = segments
                _timer.mark("translate_guard_done")

                # Áp cấu hình AI (fail-open: field thiếu → giữ giá trị job).
                from app.ai_director import apply_user_voice_locks
                cfg = apply_user_voice_locks(cfg, user_clone=job.clone_voice)
                ai_voice = cfg.get("voice") if cfg.get("voice") is not None else job.voice
                ai_engine = cfg.get("tts_engine") or job.tts_engine
                ai_clone = bool(cfg.get("clone_voice", job.clone_voice))
                ai_emph = float(cfg["emphasis_strength"]) if "emphasis_strength" in cfg else job.emphasis_strength
                ai_content = cfg.get("content_mode", job.content_mode)
                ai_prosody_overrides = cfg.get("prosody")
                ai_max_tempo = cfg.get("max_tempo")

                performance_plan = None
                if job.multi_voice_cast and ai_content == "drama":
                    performance_plan = await run_casting_pipeline(job, segments, translations)

                # Bắt đầu TTS NGAY khi có translations — chồng lên phần tải
                # video còn lại (mirror nhánh pipelined bên dưới). Không có
                # prosody_ctx ở đây (audio gốc chưa được trích xuất vì video
                # chưa tải xong) — cùng đánh đổi mà nhánh pipelined đã chấp
                # nhận từ trước; dub_video áp dụng cho pre_synthesized_results
                # y hệt cách nó đã làm ở nhánh đó.
                from app.dubbing import _job_scoped_voice_name as _job_scoped_voice_name_ai, synthesize_tts_parallel as _synthesize_tts_parallel_ai

                async def _bg_tts_ai():
                    if ai_clone and ai_engine == "vieneu":
                        print(f"[VOICE] Job {job.id[:8]}: clone voice requires source audio; TTS will run after download", flush=True)
                        return None
                    single_voice_name = _job_scoped_voice_name_ai(
                        ai_voice, ai_engine, performance_plan, ai_clone
                    )
                    if ai_engine == "vieneu":
                        await warm_task  # idempotent — no-op if already warmed
                    return await _synthesize_tts_parallel_ai(
                        segments=segments,
                        translations=translations,
                        ffmpeg_exe=FFMPEG_EXE,
                        work_dir=run_dir,
                        progress_callback=progress_cb,
                        engine=ai_engine,
                        performance_plan=performance_plan,
                        voice_name=single_voice_name,
                    )

                tts_task = asyncio.create_task(_bg_tts_ai())
                video_path, tts_results = await asyncio.gather(download_task, tts_task)
                _timer.mark("download_tts_done")

                if not video_path:
                    _mark_video_download_failed(job, "Tai video that bai.")
                    return

                basename = os.path.splitext(os.path.basename(video_path))[0]
                output_filename = f"{basename}_vi.mp4"
                output_path = os.path.join(OUTPUT_DIR, output_filename)
                job.video_path = video_path
                job.output_path = output_path

                print(f"[TIMING] download_and_prep -> dub_video start: {job.elapsed_seconds:.1f}s", flush=True)
                success = await dub_video(
                    video_path=video_path, output_path=output_path,
                    ffmpeg_exe=FFMPEG_EXE, whisper_model=WHISPER_MODEL,
                    progress_callback=progress_cb,
                    translations=translations,
                    pre_synthesized_results=tts_results,
                    tts_engine=ai_engine, work_dir=run_dir,
                    emphasis_strength=ai_emph, clone_voice=ai_clone,
                    voice=ai_voice, content_mode=ai_content,
                    prosody_overrides=ai_prosody_overrides,
                    max_tempo=ai_max_tempo,
                    refine_cb=_refine_cb,
                    subtitle_options=job.subtitle_options,
                    performance_plan=performance_plan,
                    segments=segments,
                    timer=_timer,
                    job=job,
                    create_presentation=job.create_presentation,
                )
            else:
                # ── Không có phụ đề/cache: cần audio→Whisper nên không overlap được ──
                job.update("downloading", 5, "🤖 AI Auto: thiếu phụ đề → tải trước rồi suy luận sau nhận diện...")
                video_path = await _download_with_cache()
                _timer.mark("download_done")
                if not video_path:
                    _mark_video_download_failed(job, "Tai video that bai.")
                    return

                basename = os.path.splitext(os.path.basename(video_path))[0]
                output_filename = f"{basename}_vi.mp4"
                output_path = os.path.join(OUTPUT_DIR, output_filename)
                job.video_path = video_path
                job.output_path = output_path

                print(f"[TIMING] download_and_prep -> dub_video start: {job.elapsed_seconds:.1f}s", flush=True)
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
                    on_segments_ready=_on_segments_ready,
                    subtitle_options=job.subtitle_options,
                    job=job,
                    timer=_timer,
                    create_presentation=job.create_presentation,
                )

        elif segments:
            # ─── Parallel/Pipelined Architecture ───
            job.transcript_en = segments

            # Start video download in the background
            async def bg_download_cb(stage, pct, msg, meta=None):
                if meta:
                    job.metrics.update(meta)
                print(f"[BG DOWNLOAD {job.id}] {stage} | {pct}% | {msg}", flush=True)
            
            async def bg_download():
                return await _download_with_cache(bg_download_cb)
            download_task = asyncio.create_task(bg_download())

            # Get translations (check cache first)
            # Lưới an toàn: job AI auto KHÔNG BAO GIỜ dừng chờ dịch tay. Nhánh này
            # về lý thuyết không bị job ai_auto chạm tới (vì `if job.ai_auto:` đứng
            # đầu), nhưng phòng khi control flow đổi → tự dịch thay vì treo job.
            if job.auto_translate or job.ai_auto:
                translations = await acquire_guarded_translations(job, segments, job.content_mode, ai_mode=job.ai_auto)
                job.transcript_vi = translations
                _timer.mark("translate_guard_done")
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
                await _complete_pending_translation(job)
                translations = job.transcript_vi

            from app.dub_helpers import is_batch_punct_realign_enabled, realign_segments_by_punctuation
            if is_batch_punct_realign_enabled():
                segments, translations = realign_segments_by_punctuation(segments, translations)
                job.transcript_vi = translations
                job.transcript_en = segments
                job.segments_raw = segments

            performance_plan = None
            if job.multi_voice_cast and job.content_mode == "drama":
                performance_plan = await run_casting_pipeline(job, segments, translations)

            # Start TTS synthesis in parallel in the background
            from app.dubbing import _job_scoped_voice_name, synthesize_tts_parallel
            from app.dub_helpers import force_thread_pool as _force_thread_pool, warm_vieneu_pool as _warm_vieneu_pool
            async def bg_tts():
                if job.clone_voice and job.tts_engine == "vieneu":
                    print(f"[VOICE] Job {job.id[:8]}: clone voice requires source audio; TTS will run after download", flush=True)
                    return None
                single_voice_name = _job_scoped_voice_name(
                    job.voice or (job.voice_fallback if performance_plan is not None else None),
                    job.tts_engine,
                    performance_plan,
                    job.clone_voice,
                )
                if job.tts_engine == "vieneu":
                    _force_thread_pool()
                    if single_voice_name:
                        print(f"[VOICE] Job {job.id[:8]}: preset={single_voice_name!r} (job-scoped)", flush=True)
                    else:
                        print(f"[VOICE] Job {job.id[:8]}: no preset (multi={job.multi_voice_cast}, voice={job.voice!r})", flush=True)
                    await asyncio.get_running_loop().run_in_executor(None, _warm_vieneu_pool)
                else:
                    print(f"[VOICE] Job {job.id[:8]}: no preset (multi={job.multi_voice_cast}, voice={job.voice!r})", flush=True)
                return await synthesize_tts_parallel(
                    segments=segments,
                    translations=translations,
                    ffmpeg_exe=FFMPEG_EXE,
                    work_dir=run_dir,
                    progress_callback=progress_cb,
                    engine=job.tts_engine,
                    performance_plan=performance_plan,
                    voice_name=single_voice_name,
                )
            tts_task = asyncio.create_task(bg_tts())

            # Wait for both download and TTS to finish
            job.update("downloading", job.progress, "Đang tải video và tổng hợp giọng nói song song...")
            video_path, tts_results = await asyncio.gather(download_task, tts_task)
            _timer.mark("download_tts_done")

            if not video_path:
                _mark_video_download_failed(job, "Tai video ngam that bai.")
                return

            basename = os.path.splitext(os.path.basename(video_path))[0]
            output_filename = f"{basename}_vi.mp4"
            output_path = os.path.join(OUTPUT_DIR, output_filename)
            job.video_path = video_path
            job.output_path = output_path

            print(f"[TIMING] download_and_prep -> dub_video start: {job.elapsed_seconds:.1f}s", flush=True)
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
                subtitle_options=job.subtitle_options,
                performance_plan=performance_plan,
                segments=segments,
                timer=_timer,
                job=job,
                create_presentation=job.create_presentation,
            )

        else:
            # ─── Fallback: Traditional Sequential Flow ───
            job.update("downloading", 5, "Không có sẵn phụ đề. Đang tải video (tuần tự)...")
            video_path = await _download_with_cache()
            _timer.mark("download_done")

            if not video_path:
                _mark_video_download_failed(job, "Tai video that bai. Kiem tra lai link va cookies.")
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
                    translations = await acquire_guarded_translations(job, segments_meta, job.content_mode, ai_mode=job.ai_auto)
                    job.transcript_vi = translations
                    _timer.mark("translate_guard_done")
                    return translations
                else:
                    await job._resume_event.wait()
                    await _complete_pending_translation(job)
                    _timer.mark("translate_guard_done")
                    return job.transcript_vi

            print(f"[TIMING] download_and_prep -> dub_video start: {job.elapsed_seconds:.1f}s", flush=True)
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
                on_segments_ready=_on_segments_ready,
                subtitle_options=job.subtitle_options,
                job=job,
                timer=_timer,
                create_presentation=job.create_presentation,
            )


        if success and os.path.exists(output_path):
            job.output_file = output_path
            job.video_filename = output_filename
            srt_path = output_path.rsplit(".", 1)[0] + ".srt"
            if os.path.exists(srt_path):
                job.subtitle_filename = os.path.basename(srt_path)
            # Capture subtitle artifact names emitted by dubbing.py into job.metrics.
            if job.metrics.get("ass_file"):
                job.subtitle_ass_filename = job.metrics["ass_file"]
            if job.metrics.get("styled_video_file"):
                job.subtitle_styled_video_filename = job.metrics["styled_video_file"]
            if job.metrics.get("presentation_file"):
                job.presentation_filename = job.metrics["presentation_file"]
            job.update("done", 100, f"Hoan thanh! Video: {output_filename}")
            # Persist TTS quality events (fallback/retake records) next to the
            # output BEFORE cleanup wipes run_dir, so voice-drift complaints stay
            # diagnosable (which cue used which engine). Fail-open.
            try:
                from app.dub_helpers import summarize_tts_quality_events
                _ev_src = os.path.join(run_dir, "tts_quality_events.jsonl")
                if os.path.exists(_ev_src):
                    _ev_dst = os.path.join(
                        OUTPUT_DIR, output_filename.rsplit(".", 1)[0] + ".tts_quality_events.jsonl"
                    )
                    shutil.copyfile(_ev_src, _ev_dst)
                _ev_summary = summarize_tts_quality_events(run_dir)
                if _ev_summary.get("tts_quality_event_count"):
                    job.metrics["tts_quality_events"] = _ev_summary
            except Exception as _ev_err:
                print(f"[QUALITY] persist events skipped: {_ev_err}", flush=True)
            cleanup_run_dir(run_dir)
            # Auto-delete downloads/<job_id>/ to prevent disk bloat.
            # Skip when caching is on (other jobs may reuse the same download).
            # Set CLEANUP_DOWNLOADS=0 in env to disable.
            _cleanup_dl = os.environ.get("CLEANUP_DOWNLOADS", "1").strip() not in ("0", "false", "no")
            if _cleanup_dl and not job.use_cache:
                _dl_dir = os.path.join(DOWNLOADS_DIR, job.id)
                if os.path.isdir(_dl_dir):
                    try:
                        shutil.rmtree(_dl_dir)
                        print(f"[CLEANUP] Đã xóa download dir: {_dl_dir}", flush=True)
                    except Exception as _dl_err:
                        print(f"[WARN] Không xóa được download dir {_dl_dir}: {_dl_err}", flush=True)
        else:
            # Preserve the specific error dub_video already emitted, if any.
            if job.status != "error":
                job.update("error", 95, "Dubbing that bai.")
            job.error = job.error or (job.message if job.status == "error" else None) or "Dubbing pipeline failed"
            print(f"[WARN] Giữ lại run directory để debug: {run_dir}", flush=True)

    except asyncio.CancelledError:
        print(f"[JOB CANCELLED] {job.id}", flush=True)
        # Safety net: the /cancel endpoint already kills registered
        # subprocesses immediately, but this must ALSO run here (before
        # cleanup below) in case cancellation was triggered some other way
        # (e.g. server shutdown) — otherwise a still-running ffmpeg/yt-dlp
        # process could keep writing into run_dir right as it's deleted.
        _kill_job_subprocesses(job)
        job.update("error", 0, "Tiến trình bị hủy bởi người dùng")
        job.error = "Cancelled by user"
        if hasattr(job, "run_dir") and job.run_dir:
            try:
                cleanup_run_dir(job.run_dir)
            except Exception:
                pass
        raise
    except Exception as e:
        tb = traceback.format_exc()
        print(f"[JOB ERROR] {job.id}: {tb}", flush=True)
        error_msg = str(e) or repr(e)
        job.update("error", 0, f"Loi he thong: {error_msg}")
        job.error = error_msg
    finally:
        active_tasks.pop(job.id, None)
        if _jobs_store is not None:
            try:
                _jobs_store.save_job_snapshot(OUTPUT_DIR, job)
            except Exception as snapshot_err:
                print(f"[WARN] Khong luu duoc job snapshot cuoi cho {job.id}: {snapshot_err}", flush=True)


@app.get("/api/voices")
async def get_voices():
    """Trả danh sách giọng preset VieNeu cho UI chọn giọng."""
    from app.dub_helpers import list_preset_voices
    return {"voices": list_preset_voices()}


@app.get("/api/tts-settings")
async def get_tts_settings():
    """Current VieNeu worker-count and ONNX thread settings for the UI's performance toggle.

    `effective_workers` is what a NEW job would actually use right now
    (may differ from `saved_workers` if VIENEU_WORKERS env is set, which
    always overrides the UI setting). `pool_built` tells the UI whether a
    change would apply immediately or only after a server restart — the
    VieNeu pool is a process-wide singleton, built once and never rebuilt.
    """
    from app.dub_helpers import (
        load_tts_worker_setting,
        load_tts_onnx_threads_setting,
        max_safe_vieneu_workers, is_vieneu_pool_built,
        vieneu_effective_workers,
        _vieneu_engine_threads,
    )
    max_workers = max_safe_vieneu_workers()
    saved = load_tts_worker_setting()
    saved_threads = load_tts_onnx_threads_setting()
    
    cpu = os.cpu_count() or 4
    max_threads = max(4, cpu)
    
    return {
        "saved_workers": saved,
        # vieneu_effective_workers() (not the old _vieneu_worker_count()) so
        # this reflects the actual virtual-worker count when shared-session
        # mode is active — otherwise the UI would show a stale, much lower
        # number than what a new job actually uses.
        "effective_workers": vieneu_effective_workers(),
        "max_safe_workers": max_workers,
        "options": list(range(1, max_workers + 1)),
        "pool_built": is_vieneu_pool_built(),
        "env_override_active": bool(os.environ.get("VIENEU_WORKERS")),
        
        # ONNX Threads configuration
        "saved_onnx_threads": saved_threads,
        "effective_onnx_threads": _vieneu_engine_threads(),
        "max_onnx_threads": max_threads,
        "onnx_threads_options": [1, 2, 3, 4],
        "env_onnx_threads_override_active": bool(os.environ.get("VIENEU_ONNX_THREADS")),
    }


@app.post("/api/tts-settings")
async def set_tts_settings(
    workers: Optional[int] = Form(None),
    onnx_threads: Optional[int] = Form(None)
):
    """Persist the user's chosen VieNeu worker count or ONNX thread count (config/tts_settings.json).

    Still re-validated against the RAM ceiling every time a job actually
    reads it (`_vieneu_worker_count`) — this endpoint accepting a value
    doesn't bypass that guard, it only rejects obviously-invalid input here.
    """
    from app.dub_helpers import (
        save_tts_worker_setting,
        save_tts_onnx_threads_setting,
        max_safe_vieneu_workers,
        is_vieneu_pool_built,
    )

    resp = {"ok": True}

    if workers is not None:
        max_workers = max_safe_vieneu_workers()
        if workers < 1 or workers > max(max_workers, 1):
            raise HTTPException(
                status_code=400,
                detail=f"workers phải trong khoảng 1-{max(max_workers, 1)} (giới hạn RAM hiện tại).",
            )
        save_tts_worker_setting(workers)
        resp["saved_workers"] = workers

    if onnx_threads is not None:
        if onnx_threads < 1 or onnx_threads > 16:
            raise HTTPException(
                status_code=400,
                detail="onnx_threads phải trong khoảng 1-16.",
            )
        save_tts_onnx_threads_setting(onnx_threads)
        resp["saved_onnx_threads"] = onnx_threads

    resp["applies_immediately"] = not is_vieneu_pool_built()
    return resp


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
    record_latest(COOKIES_DIR, "udemy", result.filepath, result.user_agent)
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


@app.get("/api/cookies/instagram/status")
async def get_instagram_cookie_status():
    """Check whether a local browser debug session can provide Instagram cookies."""
    return check_instagram_cdp_status().to_public_dict()


@app.post("/api/cookies/instagram/export")
async def export_instagram_cookies_endpoint():
    """Create a server-side cookies.txt from the local Instagram browser tab."""
    try:
        result = export_instagram_cookies(COOKIES_DIR)
    except CookieExportError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Khong the tao cookies.txt: {str(e)}")

    cookie_refs[result.cookie_ref] = {
        "path": result.filepath,
        "user_agent": result.user_agent,
        "created_at": time.time(),
    }
    record_latest(COOKIES_DIR, "instagram", result.filepath, result.user_agent)
    return result.to_public_dict()


@app.post("/api/cookies/instagram/launch-browser")
async def launch_instagram_cookie_browser():
    """Open a local Edge/Chrome helper window with CDP enabled for Instagram cookie export."""
    try:
        result = launch_instagram_debug_browser()
    except CookieExportError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Khong the mo browser helper: {str(e)}")

    return result.to_public_dict()


@app.get("/api/cookies/linkedin/status")
async def get_linkedin_cookie_status():
    """Check whether a local browser debug session can provide LinkedIn cookies."""
    return check_linkedin_cdp_status().to_public_dict()


@app.post("/api/cookies/linkedin/export")
async def export_linkedin_cookies_endpoint():
    """Create a server-side cookies.txt from the local LinkedIn browser tab."""
    try:
        result = export_linkedin_cookies(COOKIES_DIR)
    except CookieExportError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Khong the tao cookies.txt: {str(e)}")

    cookie_refs[result.cookie_ref] = {
        "path": result.filepath,
        "user_agent": result.user_agent,
        "created_at": time.time(),
    }
    record_latest(COOKIES_DIR, "linkedin", result.filepath, result.user_agent)
    return result.to_public_dict()


@app.get("/api/cookies/latest/{platform}")
async def get_latest_cookie_state(platform: str):
    """Kiem tra cookies gan nhat cua platform con dung duoc khong (offline check).

    Tra ve metadata only — khong bao gio lo gia tri cookie.
    """
    if platform not in PLATFORM_AUTH_COOKIES:
        raise HTTPException(status_code=400, detail="Platform khong ho tro kiem tra cookies.")

    extra_candidates = []
    shared_info = cookie_refs.get(f"{platform}_shared")
    if shared_info and shared_info.get("path"):
        extra_candidates.append(
            {
                "path": shared_info["path"],
                "user_agent": shared_info.get("user_agent"),
                "created_at": shared_info.get("created_at") or 0,
            }
        )
    usable = find_usable_cookies(COOKIES_DIR, platform, extra_candidates=extra_candidates)
    if usable:
        return {
            "platform": platform,
            "usable": True,
            "expires_at": usable.get("expires_at"),
            "created_at": usable.get("created_at"),
            "file": os.path.basename(usable["path"]),
        }

    entry = get_latest(COOKIES_DIR, platform)
    reason = "not_found"
    if entry:
        reason = evaluate_cookie_file(platform, entry.get("path", "")).get("reason") or "not_found"
    return {"platform": platform, "usable": False, "reason": reason}


@app.post("/api/cookies/linkedin/launch-browser")
async def launch_linkedin_cookie_browser():
    """Open a local Edge/Chrome helper window with CDP enabled for LinkedIn cookie export."""
    try:
        result = launch_linkedin_debug_browser()
    except CookieExportError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Khong the mo browser helper: {str(e)}")

    return result.to_public_dict()


from pydantic import BaseModel
from typing import List


class CookieSyncPayload(BaseModel):
    url: str
    cookies: List[dict]


@app.post("/api/cookies/sync")
async def sync_cookies_from_extension(payload: CookieSyncPayload):
    """Receive cookies from the companion browser extension and save as shared cookie files."""
    from app.sources import is_linkedin_url as _is_linkedin_cookie_url
    page_url = payload.url.strip()
    raw_cookies = payload.cookies
    if not raw_cookies:
        raise HTTPException(status_code=400, detail="No cookies provided.")

    # Convert Chrome cookie format (expirationDate) to our internal format (expires)
    normalized = []
    for c in raw_cookies:
        normalized.append({
            "domain": c.get("domain", ""),
            "path": c.get("path", "/"),
            "secure": c.get("secure", False),
            "expires": c.get("expirationDate", 0) or c.get("expires", 0),
            "name": c.get("name", ""),
            "value": c.get("value", ""),
        })

    # Determine platform from the page URL
    if is_udemy_url(page_url):
        platform = "udemy"
        shared_ref = "udemy_shared"
    elif is_instagram_cookie_url(page_url):
        platform = "instagram"
        shared_ref = "instagram_shared"
    elif _is_linkedin_cookie_url(page_url):
        # Cookies linkedin.com dung chung cho ca LinkedIn Learning.
        platform = "linkedin"
        shared_ref = "linkedin_shared"
    else:
        # Generic: save all cookies under the domain
        platform = "generic"
        shared_ref = "generic_shared"

    filepath = os.path.join(COOKIES_DIR, f"cookies_{shared_ref}.txt")
    cookie_count = write_netscape_cookies(normalized, filepath)

    cookie_refs[shared_ref] = {
        "path": filepath,
        "user_agent": None,
        "created_at": time.time(),
    }
    if platform in PLATFORM_AUTH_COOKIES:
        record_latest(COOKIES_DIR, platform, filepath)

    return {
        "status": "ok",
        "platform": platform,
        "cookie_ref": shared_ref,
        "cookie_count": cookie_count,
    }


async def _save_uploaded_video(upload: UploadFile, job_id: str) -> str:
    """Stream an uploaded local video to disk and return its saved path.

    Chunked (not a single .read()) so a multi-GB upload doesn't sit in memory
    at once - unlike the small cookies.txt upload, which is capped at 2MB.
    """
    import re
    safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", upload.filename or "video").strip(" ._") or "video"
    dest_path = os.path.join(UPLOADS_DIR, f"{job_id}_{safe_name}")

    total = 0
    with open(dest_path, "wb") as handle:
        while True:
            chunk = await upload.read(VIDEO_UPLOAD_CHUNK_BYTES)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_VIDEO_UPLOAD_BYTES:
                handle.close()
                os.remove(dest_path)
                raise HTTPException(status_code=400, detail="File video vuot qua gioi han upload (8GB).")
            handle.write(chunk)

    return dest_path


@app.post("/api/jobs")
async def create_job(
    url: Optional[str] = Form(None),
    local_video: Optional[UploadFile] = File(None),
    cookie_ref: Optional[str] = Form(None),
    cookies: Optional[UploadFile] = File(None),
    auto_translate: Optional[str] = Form(None),
    tts_engine: Optional[str] = Form(None),
    emphasis_strength: Optional[str] = Form(None),
    clone_voice: Optional[str] = Form(None),
    voice: Optional[str] = Form(None),
    content_mode: Optional[str] = Form(None),
    ai_auto: Optional[str] = Form(None),
    subtitle_mode: Optional[str] = Form(None),
    subtitle_effect: Optional[str] = Form(None),
    subtitle_style: Optional[str] = Form(None),
    subtitle_position: Optional[str] = Form(None),
    subtitle_intensity: Optional[str] = Form(None),
    subtitle_font_size: Optional[str] = Form(None),
    subtitle_primary_color: Optional[str] = Form(None),
    subtitle_emphasis_color: Optional[str] = Form(None),
    subtitle_outline_color: Optional[str] = Form(None),
    subtitle_ai_director: Optional[str] = Form(None),
    subtitle_show_english: Optional[str] = Form(None),
    multi_voice_cast: Optional[str] = Form(None),
    voice_cast_mode: Optional[str] = Form(None),
    voice_cast_strictness: Optional[str] = Form(None),
    voice_fallback: Optional[str] = Form(None),
    use_cache: Optional[str] = Form(None),
    output_mode: Optional[str] = Form(None),
    force_rebuild_live_sync: Optional[str] = Form(None),
    create_quiz: Optional[str] = Form(None),
    create_presentation: Optional[str] = Form(None),
    # Chạy lại một bản live-sync dở dang: nạp lại bản dịch đã có trong manifest
    # cũ thay vì bắt người dùng dán lại từ đầu (xem app/live_sync_resume.py).
    resume_from_sync_id: Optional[str] = Form(None),
):
    """Create a new dubbing job."""
    import os
    from app.sources import resolve_profile

    job_id = str(uuid.uuid4())[:8]
    has_upload = bool(local_video and local_video.filename)

    if not has_upload and (not url or not url.strip()):
        raise HTTPException(status_code=400, detail="Can nhap URL hoac chon file video tren may.")

    if has_upload:
        raw_url = await _save_uploaded_video(local_video, job_id)
        profile = resolve_profile(raw_url, source="local")
    else:
        raw_url = url.strip()
        from app.sources import parse_coursera_supplement, parse_coursera_ungraded_widget
        if parse_coursera_supplement(raw_url) or parse_coursera_ungraded_widget(raw_url):
            raise HTTPException(
                status_code=400,
                detail="Đây là bài ĐỌC/widget tương tác Coursera (không có video). Dùng khung \"📖 Bài đọc Coursera\" ngay dưới ô URL: lấy chữ → dịch → đọc thành mp3.",
            )
        profile = resolve_profile(raw_url)
        if profile.name != "local" and not raw_url.lower().startswith(("http://", "https://")):
            raise HTTPException(
                status_code=400,
                detail="URL phai hop le (bat dau bang http:// hoac https://), hoac la duong dan file cuc bo da ton tai.",
            )
        if profile.name == "generic" and os.getenv("GENERIC_SOURCE", "1") == "0":
            raise HTTPException(
                status_code=400,
                detail=SUPPORTED_SOURCES_DETAIL,
            )
    source = profile.name

    # Local files aren't backed by a live browser tab, so live-sync (which
    # needs the extension watching a real player) doesn't apply - always
    # dub to a finished .mp4 instead.
    if source == "local":
        chosen_output_mode = "video"
    else:
        chosen_output_mode = output_mode if output_mode in ("video", "live_sync") else "video"
    cookies_file = None
    user_agent = None
    cookies_from_upload = False

    if cookies and cookies.filename:
        cookies_from_upload = True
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
        if source in PLATFORM_FOR_SOURCE:
            record_latest(COOKIES_DIR, PLATFORM_FOR_SOURCE[source], cookies_file)
    elif cookie_ref:
        cookie_info = cookie_refs.get(cookie_ref)
        if not cookie_info or not os.path.exists(cookie_info["path"]):
            raise HTTPException(
                status_code=400,
                detail="Cookie ref khong hop le hoac da het han. Hay tao lai cookies.txt.",
            )
        cookies_file = cookie_info["path"]
        user_agent = cookie_info.get("user_agent")
        if source in PLATFORM_FOR_SOURCE:
            record_latest(COOKIES_DIR, PLATFORM_FOR_SOURCE[source], cookies_file, user_agent)
    elif source in PLATFORM_FOR_SOURCE:
        # Fallback: tu tai su dung cookies GAN NHAT con dung duoc cho platform
        # (registry ben vung tren dia + file shared cua extension + ref trong RAM),
        # da tham dinh offline: co cookie dang nhap va chua het han.
        platform = PLATFORM_FOR_SOURCE[source]
        _display_names = {"linkedin_learning": "LinkedIn Learning"}
        extra_candidates = []
        shared_info = cookie_refs.get(f"{platform}_shared")
        if shared_info and shared_info.get("path"):
            extra_candidates.append(
                {
                    "path": shared_info["path"],
                    "user_agent": shared_info.get("user_agent"),
                    "created_at": shared_info.get("created_at") or 0,
                }
            )
        usable = find_usable_cookies(COOKIES_DIR, platform, extra_candidates=extra_candidates)
        if usable:
            cookies_file = usable["path"]
            user_agent = usable.get("user_agent")
        else:
            display = _display_names.get(source, source.capitalize())
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Không có cookies {display} nào còn dùng được (chưa tạo, chưa đăng nhập hoặc đã hết hạn). "
                    "Bấm 'Tạo cookies.txt' trên dashboard hoặc upload file cookies.txt."
                ),
            )

    # Dashboard chi giu MOT `cookie_ref` dung chung cho moi nen tang va khong
    # xoa no khi nguoi dung doi link, nen ref cu (vi du Udemy) van bi gui kem
    # cho job Facebook/YouTube. Chan cookies sai domain o day thay vi de job
    # chay voi cookies vo dung roi that bai bang mot loi khong lien quan.
    if cookies_file and not cookie_file_matches_source(cookies_file, source):
        if cookies_from_upload:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"File cookies.txt vua upload khong chua cookie nao cua {source} — "
                    "co ve day la cookies cua nen tang khac. Hay xuat lai cookies "
                    "ngay tren trang can tai."
                ),
            )
        cookies_file = None
        user_agent = None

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

    _valid_modes = {"default", "education", "coding", "documentary", "drama"}
    chosen_mode = content_mode if (content_mode and content_mode in _valid_modes) else "default"

    is_ai_auto = ai_auto in ("on", "true", "1", True)

    from app.subtitle_models import SubtitleMode, SubtitleRenderOptions
    _sub_raw = {
        "subtitle_mode": subtitle_mode or "off",
        "subtitle_effect": subtitle_effect or "fade",
        "subtitle_style": subtitle_style or "education",
        "subtitle_position": subtitle_position or "bottom",
        "subtitle_intensity": subtitle_intensity or "subtle",
        "subtitle_font_size": subtitle_font_size or "48",
        "subtitle_primary_color": subtitle_primary_color or "#FFFFFF",
        "subtitle_emphasis_color": subtitle_emphasis_color or "#FFDD00",
        "subtitle_outline_color": subtitle_outline_color or "#000000",
        "subtitle_ai_director": subtitle_ai_director or "",
        "subtitle_show_english": subtitle_show_english or "on",
    }
    _sub_options = SubtitleRenderOptions.from_form(_sub_raw)
    # Only attach if mode is not off (avoids dead weight on every job).
    _sub_options_for_job = _sub_options if _sub_options.mode != SubtitleMode.OFF else None

    is_multi_voice = multi_voice_cast in ("on", "true", "1", True)
    chosen_cast_mode = voice_cast_mode if voice_cast_mode in ("off", "auto", "review") else "off"
    chosen_strictness = voice_cast_strictness if voice_cast_strictness in ("conservative", "balanced", "expressive") else "balanced"
    
    if is_multi_voice and chosen_cast_mode == "off":
        chosen_cast_mode = "auto"
    elif chosen_cast_mode != "off":
        is_multi_voice = True
        
    fb_voice = voice_fallback or "Ngọc Linh"
    wants_presentation = create_presentation in ("on", "true", "1", True)

    job = Job(
        job_id, raw_url, cookies_file, user_agent=user_agent, source=source,
        auto_translate=is_auto, tts_engine=engine,
        emphasis_strength=emph, clone_voice=is_clone,
        voice=chosen_voice, content_mode=chosen_mode,
        ai_auto=is_ai_auto,
        subtitle_options=_sub_options_for_job,
        multi_voice_cast=is_multi_voice,
        voice_cast_mode=chosen_cast_mode,
        voice_cast_strictness=chosen_strictness,
        voice_fallback=fb_voice,
        use_cache=use_cache in ("on", "true", "1", True),
        output_mode=chosen_output_mode,
        force_rebuild_live_sync=force_rebuild_live_sync in ("on", "true", "1", True),
        create_quiz=create_quiz != "off",
        create_presentation=wants_presentation,
    )
    # Không phải tham số của Job() — gắn rời để run_live_sync_job tự tra khi tới
    # bước chờ bản dịch (main.py, nhánh awaiting_translation).
    job.resume_from_sync_id = (resume_from_sync_id or "").strip() or None
    jobs[job_id] = job

    task = asyncio.create_task(run_job(job))
    active_tasks[job_id] = task
    add_done = getattr(task, "add_done_callback", None)
    if callable(add_done):  # tolerate test doubles without the full Task API
        add_done(lambda t, _job=job: _report_dead_job_task(t, _job))
    return job.to_dict()


class QuickDubPayload(BaseModel):
    url: str
    cookies: Optional[List[dict]] = None
    voice_gender: Optional[str] = None  # "female" | "male"


@app.post("/api/quick-dub")
async def quick_dub(payload: QuickDubPayload):
    """Nút 1 chạm của extension: lồng tiếng trang đang xem bằng preset server."""
    import inspect
    from app import quick_dub as _quick_dub
    from app.sources import resolve_profile

    raw_url = (payload.url or "").strip()
    if not raw_url.lower().startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Trang này không phải trang web có video (cần link http/https).")

    source = resolve_profile(raw_url).name
    running = _quick_dub.find_running_job(jobs, raw_url)
    if running:
        return {"job": running.to_dict(), "output_mode": running.output_mode, "reused": True}

    if payload.cookies and source in _quick_dub.COOKIE_SOURCES:
        await sync_cookies_from_extension(CookieSyncPayload(url=raw_url, cookies=payload.cookies))

    from app.dub_helpers import list_preset_voices
    voice = _quick_dub.pick_voice(payload.voice_gender, list_preset_voices())
    form = _quick_dub.build_quick_dub_form(source, ai_available=_quick_dub.ai_is_available(), voice=voice)
    # create_job khai báo mặc định bằng Form(None)/File(None); gọi trực tiếp thì
    # mọi tham số phải truyền tường minh, nếu không chúng là object FieldInfo
    # (truthy) chứ không phải None.
    kwargs = {name: None for name in inspect.signature(create_job).parameters}
    kwargs.update(form, url=raw_url)
    job_dict = await create_job(**kwargs)
    return {"job": job_dict, "output_mode": form["output_mode"], "reused": False}


@app.get("/api/quick-dub/status")
async def quick_dub_status(url: str):
    """Popup extension hỏi tiến độ của video đang mở (job mới nhất theo URL)."""
    from app import quick_dub as _quick_dub

    clean_url = (url or "").strip()
    job = _quick_dub.latest_job_for_url(jobs, clean_url)
    if job:
        return {"job": job.to_dict()}
    return {"job": _quick_dub.latest_done_snapshot_for_url(OUTPUT_DIR, clean_url)}


def _report_dead_job_task(task: "asyncio.Task", job: Job) -> None:
    """Make silent job-task death VISIBLE.

    A job task that ends while its job still reports an in-flight status
    (not done/error) died without passing through run_job's handlers — the
    dashboard would otherwise show it frozen mid-stage forever with no clue
    anywhere (two real jobs died exactly like this on 2026-07-08: stuck at
    'translating 56' after a translation paste, task gone, no error, no
    traceback surfaced). Whatever the cause, convert it into a loud console
    line + a visible error status so it can never be an invisible hang
    again.
    """
    terminal = ("done", "error")
    try:
        exc = task.exception() if not task.cancelled() else None
    except asyncio.CancelledError:
        exc = None
    if job.status in terminal and exc is None:
        return
    if task.cancelled():
        if job.status not in terminal:
            print(f"[WATCHDOG] Job {job.id}: task bị cancel khi job đang '{job.status}' — đánh dấu lỗi.", flush=True)
            job.update("error", 0, "Tiến trình bị dừng bất thường (task cancelled).")
            job.error = "Job task cancelled unexpectedly"
    elif exc is not None:
        import traceback as _tb
        detail = "".join(_tb.format_exception(type(exc), exc, exc.__traceback__))
        print(f"[WATCHDOG] Job {job.id}: task chết vì exception không được xử lý:\n{detail}", flush=True)
        if job.status not in terminal:
            job.update("error", 0, f"Tiến trình dừng bất thường: {exc}")
            job.error = str(exc) or repr(exc)
    elif job.status not in terminal:
        print(
            f"[WATCHDOG] Job {job.id}: task kết thúc khi job vẫn đang '{job.status}' "
            f"({job.progress}%) — pipeline thoát mà không chốt trạng thái. Đánh dấu lỗi.",
            flush=True,
        )
        job.update("error", 0, "Tiến trình kết thúc bất thường (không rõ nguyên nhân — xem console).")
        job.error = "Job task ended without a terminal status"
    # Persist the verdict so the dashboard/history reflect it even if the
    # in-flight snapshot hooks never fire again for this job.
    try:
        from app import jobs_store as _jobs_store
        _jobs_store.save_job_snapshot(OUTPUT_DIR, job)
    except Exception:
        pass


@app.post("/api/jobs/{job_id}/translation")
async def submit_translation(job_id: str, request: Request):
    """Submit Vietnamese translation to resume a paused job."""
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job not found")

    job = jobs[job_id]
    body = await request.json()
    translation_text = body.get("translation", "")

    result = apply_manual_translation(job, translation_text)
    if not result["ok"]:
        raise HTTPException(status_code=result["http_status"], detail=result["error"])

    return {
        "status": "ok",
        "matched": result["matched"],
        "total": result["total"],
        "missing": result["missing"],
        "fallback_pending": result["fallback_pending"],
        "used_prepack_numbering": result["used_prepack_numbering"],
    }


async def _complete_pending_translation(job) -> None:
    """Fill translation lines the paste didn't cover — concurrently, in
    executor threads, on the JOB's own event loop.

    Runs right after every ``job._resume_event.wait()`` site. Doing the
    Google fallback here (instead of inside submit_translation) keeps the
    HTTP endpoint instant and the event loop free; a failed line degrades to
    an empty string exactly as the old inline fallback did.
    """
    pending = getattr(job, "_pending_translation_fill", None)
    if not pending:
        return
    job._pending_translation_fill = None

    provided = dict(pending["provided"])
    missing = list(pending["missing"])
    target_segments = pending["target_segments"]
    finalize = pending["finalize"]
    total_missing = len(missing)

    from deep_translator import GoogleTranslator
    translator = GoogleTranslator(source="auto", target="vi")
    loop = asyncio.get_running_loop()
    # Matches the rate-limit-safe concurrency the auto-translate pipeline
    # already uses for Google calls (app/dubbing.py).
    translate_sem = asyncio.Semaphore(10)
    filled = dict(provided)
    done_state = {"count": 0}

    async def _translate_one(i: int) -> None:
        source_seg = target_segments[i - 1] if i - 1 < len(target_segments) else None
        source_text = str(source_seg.get("text", "")) if isinstance(source_seg, dict) else ""
        value = ""
        if source_text:
            async with translate_sem:
                try:
                    value = await loop.run_in_executor(
                        None, translate_text_google, translator, source_text
                    ) or ""
                except Exception:
                    value = ""
        filled[i] = value
        done_state["count"] += 1
        if done_state["count"] % 10 == 0 or done_state["count"] == total_missing:
            job.update(
                "translating", 55,
                f"Đang dịch bù dòng thiếu ({done_state['count']}/{total_missing})...",
            )

    try:
        await asyncio.gather(*(_translate_one(i) for i in missing))
    finally:
        # Always produce a full-length list — a translation failure degrades
        # one line to empty (same as the old inline fallback), it must never
        # leave transcript_vi shorter than the segment list.
        job.transcript_vi = finalize(filled)
        job.update(
            "translating", 56,
            f"Đã dịch bù {total_missing} dòng thiếu. Tiếp tục lồng tiếng...",
        )


@app.post("/api/jobs/{job_id}/subtitle-choice")
async def submit_subtitle_choice(
    job_id: str,
    choice: str = Form(...),
    file: Optional[UploadFile] = File(None),
):
    """Resume a job paused at awaiting_subtitle_choice.

    Either proceed with the existing video-download + Whisper fallback
    (``choice="download_video"``), or import a manually prepared transcript
    (``choice="manual_import"`` + an uploaded .md/.txt file) — e.g. copied by
    hand from YouTube's own transcript panel when automatic subtitle
    download is rate-limited.
    """
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job not found")

    job = jobs[job_id]
    if job.status != "awaiting_subtitle_choice":
        raise HTTPException(
            status_code=400,
            detail=f"Job is not awaiting a subtitle choice (status: {job.status})",
        )

    if choice not in ("download_video", "manual_import"):
        raise HTTPException(status_code=400, detail="choice phai la 'download_video' hoac 'manual_import'")

    if choice == "manual_import":
        if not file or not file.filename:
            raise HTTPException(status_code=400, detail="Can upload file phu de (.md/.txt) khi chon import thu cong.")
        if not file.filename.lower().endswith((".md", ".txt")):
            raise HTTPException(status_code=400, detail="Chi ho tro file .md hoac .txt.")

        content = await file.read(MAX_MANUAL_SUBTITLE_UPLOAD_BYTES + 1)
        if len(content) > MAX_MANUAL_SUBTITLE_UPLOAD_BYTES:
            raise HTTPException(status_code=400, detail="File phu de thu cong vuot qua gioi han upload (5MB).")
        if not content.strip():
            raise HTTPException(status_code=400, detail="File phu de thu cong rong.")

        import re
        safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", file.filename).strip(" ._") or "transcript.md"
        dest_path = os.path.join(SUB_MANUAL_DIR, f"{job_id}_{safe_name}")
        with open(dest_path, "wb") as handle:
            handle.write(content)
        job.manual_subtitle_path = dest_path

    job.subtitle_choice = choice
    job.update(
        "downloading", 10,
        "Đã nhận file phụ đề thủ công, đang xử lý..." if choice == "manual_import" else "Đang tải video để nhận diện giọng nói...",
    )
    job._subtitle_choice_event.set()

    return {"status": "ok", "choice": choice}


@app.post("/api/jobs/{job_id}/voice-cast")
async def submit_voice_cast(job_id: str, request: Request):
    """Submit voice cast overrides to resume a paused job."""
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job not found")

    job = jobs[job_id]
    if job.status != "awaiting_cast_review":
        raise HTTPException(status_code=400, detail=f"Job is not awaiting cast review (status: {job.status})")

    body = await request.json()
    overrides = body.get("overrides", {})  # dict mapping character_id -> voice_name

    job.voice_cast_overrides = overrides

    # Reload characters and turns from artifacts to re-run solver
    from app.artifacts import load_artifact, save_artifact
    from app.voice_models import CharacterInference, TurnInference
    from app.voice_cast import solve_casting, build_performance_plan

    char_raw = load_artifact(job.run_dir, "character_inference")
    turns_raw = load_artifact(job.run_dir, "turn_inference")

    if not char_raw or not turns_raw:
        job.update("dubbing", 56, "Resuming pipeline...")
        job._resume_cast_event.set()
        return {"status": "ok", "message": "Resumed without re-casting"}

    characters = [CharacterInference.from_dict(c) for c in char_raw]
    turns = [TurnInference.from_dict(t) for t in turns_raw]

    # Re-run solve_casting and build_performance_plan
    voice_cast = solve_casting(
        characters=characters,
        turns=turns,
        fallback_voice_name=job.voice_fallback,
        overrides=overrides
    )
    performance_plan = build_performance_plan(characters, turns, voice_cast)

    # Re-save artifacts
    save_artifact(job.run_dir, "voice_cast", voice_cast)
    save_artifact(job.run_dir, "turn_performance_plan", performance_plan)

    job.update("dubbing", 56, "Đã nhận cấu hình giọng nói. Tiếp tục lồng tiếng...")
    job._resume_cast_event.set()

    return {"status": "ok", "message": "Voice cast updated and resumed"}


def _kill_job_subprocesses(job: "Job") -> None:
    """Kill any subprocess still registered in `job.active_subprocesses`.

    `asyncio.Task.cancel()` only injects `CancelledError` at the coroutine's
    next `await` — it does NOT stop a subprocess (yt-dlp/ffmpeg) already
    running in a worker thread, which otherwise keeps running to completion
    in the background regardless of what the UI shows. Safe to call more
    than once for the same job: `proc.poll() is None` skips anything already
    dead, so calling this from both the cancel endpoint and run_job's
    CancelledError handler is harmless.
    """
    for proc in list(getattr(job, "active_subprocesses", []) or []):
        try:
            if proc.poll() is None:
                proc.kill()
        except Exception as e:
            print(f"[WARN] Failed to kill subprocess for job {job.id}: {e}", flush=True)


@app.post("/api/jobs/{job_id}/cancel")
async def cancel_job(job_id: str):
    """Cancel a running dubbing job.

    The button must ALWAYS give the user a way out — every branch below
    leaves the job in a terminal state. Two real failure modes shipped
    before this: (1) a job surviving only as an on-disk snapshot (server
    restarted since) got a 404 and the dashboard stayed frozen on 'Đang xử
    lý' forever; (2) a job whose runner task had already died silently got
    'inactive' back with its status untouched — same frozen dashboard.
    """
    if job_id not in jobs:
        # Not in memory — likely created before a server restart. Close the
        # on-disk snapshot so history/dashboard stop showing it as running.
        from app import jobs_store as _jobs_store
        snapshot = _jobs_store.load_job_snapshot(OUTPUT_DIR, job_id)
        if not snapshot:
            raise HTTPException(status_code=404, detail="Job not found")
        if snapshot.get("status") not in ("done", "error"):
            snapshot["status"] = "error"
            snapshot["error"] = "Cancelled after server restart"
            snapshot["message"] = "Tiến trình không còn chạy (server đã khởi động lại) — đã đóng."
            snapshot["progress"] = 0
            _jobs_store.update_jobs_index(OUTPUT_DIR, snapshot)
            import json as _json
            with open(_jobs_store.job_snapshot_path(OUTPUT_DIR, job_id), "w", encoding="utf-8") as fh:
                _json.dump(snapshot, fh, ensure_ascii=False)
        return {"status": "closed", "message": "Job không còn chạy (server đã khởi động lại) — đã đóng."}

    job = jobs[job_id]
    task = active_tasks.get(job_id)

    if task and not task.done():
        task.cancel()
        _kill_job_subprocesses(job)
        job.update("error", 0, "Tiến trình bị hủy bởi người dùng")
        job.error = "Cancelled by user"
        job._event.set()
        return {"status": "cancelling", "message": "Đang hủy tiến trình..."}

    # Task already gone/finished. If the job still claims to be running,
    # its runner died without a terminal status — close it out loudly
    # instead of leaving the dashboard frozen.
    if job.status not in ("done", "error"):
        _kill_job_subprocesses(job)
        job.update("error", 0, "Tiến trình đã dừng trước đó (task không còn chạy) — đã đóng.")
        job.error = job.error or "Job task was already dead when cancelled"
        job._event.set()
        try:
            from app import jobs_store as _jobs_store
            _jobs_store.save_job_snapshot(OUTPUT_DIR, job)
        except Exception:
            pass
        return {"status": "closed", "message": "Tiến trình đã dừng trước đó — đã đóng."}
    return {"status": "inactive", "message": "Tiến trình không chạy hoặc đã kết thúc."}


_TERMINAL_JOB_STATUSES = {"done", "error", "cancelled"}


@app.get("/api/jobs/active")
async def list_active_jobs():
    """Job chua ket thuc trong bo nho (ke ca dang CHO ban dich) + bai doc dang doc.

    `jobs` chi song trong tien trinh: khoi dong lai server la mat het. Kiem tra
    cho nay rong truoc khi khoi dong lai (2026-10-17: mot job awaiting_translation
    bi mat vi chi kiem job cua MOT URL)."""
    from app import routes_reading

    active = [
        {"id": j.id, "url": j.url, "status": j.status,
         "output_mode": getattr(j, "output_mode", None), "created_at": j.created_at}
        for j in jobs.values() if j.status not in _TERMINAL_JOB_STATUSES
    ]
    readings = [rid for rid, task in routes_reading._tasks.items() if not task.done()]
    return {"jobs": active, "readings": readings,
            "idle": not active and not readings and not routes_audiobook.service.active()}


@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str):
    """Get job status."""
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job not found")
    return jobs[job_id].to_dict()


@app.get("/api/jobs/{job_id}/perf")
async def get_job_perf(job_id: str):
    """Panel 📊: CPU/RAM + tốc độ TTS theo thời gian + ETA + cảnh báo của job."""
    from app import perf_monitor

    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job not found")
    payload = perf_monitor.build_perf_payload(job_id, loop_lag_ms=float(loop_lag_stats["last_ms"]))
    payload["job_status"] = jobs[job_id].status
    return payload


@app.get("/api/system/perf")
async def get_system_perf():
    """CPU/RAM hiện tại khi không có job nào được chọn."""
    from app import perf_monitor

    return perf_monitor.build_perf_payload(None, loop_lag_ms=float(loop_lag_stats["last_ms"]))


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

            await job.wait_for_update(timeout=5.0)
            if last_log_idx == len(job.logs):
                yield {
                    "event": "progress",
                    "data": json.dumps({**job.to_dict(), "heartbeat": True}),
                }

    return EventSourceResponse(event_generator())


@app.get("/api/live-sync/resolve")
async def resolve_live_sync_manifest(url: str, response: Response):
    """Resolve the saved live-sync manifest for the Udemy lecture currently open."""
    from app import live_sync as _live_sync
    from app.dubbing import get_scheduler

    if not url or not url.strip() or len(url) > 2000:
        raise HTTPException(status_code=400, detail="Invalid URL")

    # An actively-streaming job (registered TTS scheduler) outranks any saved
    # manifest; without this, a completed OLD build could shadow the job the
    # user just started for the same video — and a cancelled job's zombie
    # manifest could shadow a complete build.
    manifest = _live_sync.resolve_manifest_for_url(
        OUTPUT_DIR, url, is_active=lambda sid: get_scheduler(sid) is not None
    )
    if not manifest:
        raise HTTPException(status_code=404, detail="Chua co ban dich audio/sub cho video nay")

    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"

    return _public_live_sync_manifest(manifest, str(manifest["sync_id"]))


@app.get("/api/live-sync/{sync_id}/manifest")
async def get_live_sync_manifest(sync_id: str, response: Response):
    """Serve a local extension manifest without leaking filesystem paths."""
    from app import live_sync as _live_sync

    manifest = _live_sync.load_manifest(OUTPUT_DIR, sync_id)
    if not manifest:
        raise HTTPException(status_code=404, detail="Live sync job not found")

    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"

    return _public_live_sync_manifest(manifest, sync_id)


@app.get("/api/live-sync/{sync_id}/audio")
async def get_live_sync_audio(sync_id: str):
    """Serve generated Vietnamese narration audio for the extension."""
    from app import live_sync as _live_sync

    manifest = _live_sync.load_manifest(OUTPUT_DIR, sync_id)
    if not manifest:
        raise HTTPException(status_code=404, detail="Live sync job not found")

    audio_path = Path(manifest["audio_path"]).resolve()
    output_root = Path(OUTPUT_DIR).resolve()
    try:
        audio_path.relative_to(output_root)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid live sync path")

    if audio_path.suffix.lower() == ".wav":
        media_type = "audio/wav"
    else:
        media_type = "audio/mpeg"
    
    headers = {
        "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
        "Pragma": "no-cache",
        "Expires": "0",
    }
    return FileResponse(str(audio_path), media_type=media_type, filename=audio_path.name, headers=headers)


@app.post("/api/live-sync/{sync_id}/prioritize")
async def prioritize_live_sync_segment(sync_id: str, request: Request):
    """Ask the running TTS scheduler (if this job is still in progress) to
    jump to wherever the viewer just seeked, instead of waiting for strict
    front-to-back completion. No-op (but not an error) if the job already
    finished or its scheduler isn't running anymore — the manifest itself
    already tells the caller whether the target is ready."""
    from app import live_sync as _live_sync
    from app.dubbing import get_scheduler

    body = await request.json()
    try:
        time_seconds = float(body.get("time_seconds"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="time_seconds is required")

    manifest = _live_sync.load_manifest(OUTPUT_DIR, sync_id)
    if not manifest:
        raise HTTPException(status_code=404, detail="Live sync job not found")

    segments = manifest.get("segments") or []
    # Bump the segment covering time_seconds plus a lookahead buffer, so once
    # the viewer catches up there's already a bit of a runway processed ahead
    # of them (mirrors how video buffering stays ahead of the playhead).
    lookahead_seconds = 90.0
    target_indices = [
        i for i, seg in enumerate(segments)
        if seg.get("end", 0.0) >= time_seconds and seg.get("start", 0.0) <= time_seconds + lookahead_seconds
    ]

    already_ready = (
        all(bool(segments[i].get("ready")) for i in target_indices) if target_indices else True
    )

    bumped: list = []
    processing_indices: list = []
    scheduler = get_scheduler(sync_id)
    if scheduler:
        processing_indices = scheduler.processing_indices()
        if target_indices:
            bumped = scheduler.bump(target_indices)

    return {
        "segment_ready": already_ready,
        "target_indices": target_indices,
        "bumped_indices": bumped,
        "processing_indices": processing_indices,
    }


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
    elif ext == ".ass":
        media_type = "text/x-ass"
    else:
        media_type = "video/mp4"
    return FileResponse(str(filepath), media_type=media_type, filename=filepath.name)


@app.post("/api/preview/init")
async def preview_init(
    url: str = Form(...),
    cookie_ref: Optional[str] = Form(None),
    cookies: Optional[UploadFile] = File(None),
):
    """
    Starts a preview session: fetches subtitles or transcribes 1-2 sentences,
    slices original audio, and returns text and original audio URL.
    """
    from app.preview import init_preview_session
    import uuid

    if not url or not url.strip():
        raise HTTPException(status_code=400, detail="URL is required")
    raw_url = url.strip()

    import os
    from app.sources import resolve_profile
    profile = resolve_profile(raw_url)
    if not raw_url.lower().startswith(("http://", "https://")):
        raise HTTPException(
            status_code=400,
            detail="URL phai hop le (bat dau bang http:// hoac https://).",
        )
    if profile.name == "generic" and os.getenv("GENERIC_SOURCE", "1") == "0":
        raise HTTPException(
            status_code=400,
            detail=SUPPORTED_SOURCES_DETAIL,
        )
    source = profile.name

    session_id = str(uuid.uuid4())[:8]
    preview_dir = os.path.join(BASE_DIR, "temp_runs", f"preview_{session_id}")
    
    cookies_file = None
    user_agent = None

    if cookies and cookies.filename:
        cookies_file = os.path.join(COOKIES_DIR, f"cookies_preview_{session_id}.txt")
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
        if cookie_info and os.path.exists(cookie_info["path"]):
            cookies_file = cookie_info["path"]
            user_agent = cookie_info.get("user_agent")
    elif source == "udemy":
        raise HTTPException(
            status_code=400,
            detail="Cần tạo cookies.txt trên dashboard hoặc upload file cookies.txt để thử giọng Udemy.",
        )

    try:
        res = await init_preview_session(
            url=raw_url,
            work_dir=preview_dir,
            cookies_file=cookies_file,
            user_agent=user_agent
        )
        return {
            "status": "ok",
            "session_id": session_id,
            "segments": res["segments"],
            "original_audio_url": f"/api/preview/audio/{session_id}/original.wav",
            "duration": res["duration"]
        }
    except Exception as e:
        tb = traceback.format_exc()
        print(f"[PREVIEW ERROR] {tb}", flush=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/preview/synthesize")
async def preview_synthesize(request: Request):
    """
    Generates preview for a specific voice or cloned voice.
    """
    from app.preview import synthesize_preview
    body = await request.json()
    session_id = body.get("session_id")
    voice_name = body.get("voice_name")
    tts_engine = body.get("tts_engine", "vieneu")
    clone_voice = body.get("clone_voice", False)

    if not session_id or (not voice_name and not clone_voice):
        raise HTTPException(status_code=400, detail="Missing required fields")

    preview_dir = os.path.join(BASE_DIR, "temp_runs", f"preview_{session_id}")
    if not os.path.exists(preview_dir):
        raise HTTPException(status_code=404, detail="Preview session not found")

    try:
        out_path = await synthesize_preview(
            work_dir=preview_dir,
            voice_name=voice_name,
            tts_engine=tts_engine,
            clone_voice=clone_voice
        )
        filename = os.path.basename(out_path)
        return {
            "status": "ok",
            "audio_url": f"/api/preview/audio/{session_id}/{filename}"
        }
    except Exception as e:
        tb = traceback.format_exc()
        print(f"[PREVIEW SYNTH ERROR] {tb}", flush=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/preview/audio/{session_id}/{filename}")
async def preview_audio(session_id: str, filename: str):
    """
    Serves a preview audio clip.
    """
    # Prevent directory traversal
    preview_root = Path(BASE_DIR) / "temp_runs"
    filepath = (preview_root / f"preview_{session_id}" / filename).resolve()
    try:
        filepath.relative_to(preview_root)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid path")

    if not filepath.is_file():
        raise HTTPException(status_code=404, detail="Audio file not found")

    return FileResponse(str(filepath), media_type="audio/wav", filename=filepath.name)


@app.post("/api/voices/extract")
async def voices_extract(
    url: str = Form(...),
    cookie_ref: Optional[str] = Form(None),
    cookies: Optional[UploadFile] = File(None),
):
    from app.preview import init_preview_session
    from app.dub_helpers import prepare_clone_reference
    from vieneu._v3_turbo_engine.onnx_runtime_lite import OnnxV3LiteEngine
    from pydub import AudioSegment
    import uuid
    import shutil
    import subprocess

    if not url or not url.strip():
        raise HTTPException(status_code=400, detail="URL is required")
    raw_url = url.strip()

    import os
    from app.sources import resolve_profile
    profile = resolve_profile(raw_url)
    if not raw_url.lower().startswith(("http://", "https://")):
        raise HTTPException(
            status_code=400,
            detail="URL phai hop le (bat dau bang http:// hoac https://).",
        )
    if profile.name == "generic" and os.getenv("GENERIC_SOURCE", "1") == "0":
        raise HTTPException(
            status_code=400,
            detail=SUPPORTED_SOURCES_DETAIL,
        )
    source = profile.name

    session_id = str(uuid.uuid4())[:8]
    train_dir = os.path.join(BASE_DIR, "temp_runs", f"preview_train_{session_id}")
    os.makedirs(train_dir, exist_ok=True)
    
    cookies_file = None
    user_agent = None

    if cookies and cookies.filename:
        cookies_file = os.path.join(COOKIES_DIR, f"cookies_train_{session_id}.txt")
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
        if cookie_info and os.path.exists(cookie_info["path"]):
            cookies_file = cookie_info["path"]
            user_agent = cookie_info.get("user_agent")
    elif source == "udemy":
        raise HTTPException(
            status_code=400,
            detail="Cần tạo cookies.txt trên dashboard hoặc upload file cookies.txt để trích xuất giọng Udemy.",
        )

    try:
        # Run optimal window search and targeted download/crop
        print(f"[TRAIN] Running optimal speech window detection and targeted download...", flush=True)
        preview_data = await init_preview_session(
            url=raw_url,
            work_dir=train_dir,
            cookies_file=cookies_file,
            user_agent=user_agent,
            find_optimal=True
        )

        ref_path = os.path.join(train_dir, "original.wav")
        if not os.path.exists(ref_path):
            raise RuntimeError("Không thể tạo tệp âm thanh gốc để trích xuất.")

        # Run ONNX V3 Lite Engine to encode reference voice
        loop = asyncio.get_running_loop()
        def _encode():
            engine = OnnxV3LiteEngine(threads=1)
            return engine._encode_ref(ref_path)
        
        codes = await loop.run_in_executor(None, _encode)
        if codes is None:
            raise RuntimeError("Không thể trích xuất đặc trưng giọng nói (VieNeu encoding failed).")

        # Save codes to temp JSON file in train_dir
        codes_list = codes.tolist()
        with open(os.path.join(train_dir, "codes.json"), "w") as f:
            json.dump(codes_list, f)

        # Synthesize a preview sentence
        preview_text = "Xin chào! Đây là bản nghe thử của giọng nói mới vừa được trích xuất từ video."
        rel_segments = [{"start": 0.0, "end": 6.0, "text": preview_text}]
        translations = [preview_text]

        from app.dub_helpers import force_thread_pool, warm_vieneu_pool, set_clone_voice
        force_thread_pool()
        await loop.run_in_executor(None, warm_vieneu_pool)
        await loop.run_in_executor(None, set_clone_voice, ref_path)

        from app.dubbing import _job_scoped_voice_name, synthesize_tts_parallel
        single_voice_name = _job_scoped_voice_name(
            None, "vieneu", performance_plan=None, clone_voice=True
        )

        results = await synthesize_tts_parallel(
            segments=rel_segments,
            translations=translations,
            ffmpeg_exe=FFMPEG_EXE,
            work_dir=train_dir,
            engine="vieneu",
            voice_name=single_voice_name,
        )

        # Merge result to single wav
        output_path = os.path.join(train_dir, "preview.wav")
        final_audio = AudioSegment.silent(duration=6000, frame_rate=24000)
        for res in results:
            if res and res[2] and os.path.exists(res[2]):
                seg_sound = AudioSegment.from_wav(res[2])
                final_audio = final_audio.overlay(seg_sound, position=res[0])
        final_audio.export(output_path, format="wav")

        return {
            "status": "ok",
            "temp_session_id": session_id,
            "preview_audio_url": f"/api/preview/audio/train_{session_id}/preview.wav",
            "preview_text": preview_text
        }

    except Exception as e:
        tb = traceback.format_exc()
        print(f"[EXTRACT VOICE ERROR] {tb}", flush=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/voices/save")
async def voices_save(request: Request):
    body = await request.json()
    temp_session_id = body.get("temp_session_id")
    name = body.get("name", "").strip()
    gender = body.get("gender", "male").strip()
    description = body.get("description", "").strip()

    if not temp_session_id or not name:
        raise HTTPException(status_code=400, detail="Missing session_id or name")

    train_dir = os.path.join(BASE_DIR, "temp_runs", f"preview_train_{temp_session_id}")
    codes_path = os.path.join(train_dir, "codes.json")

    if not os.path.exists(codes_path):
        raise HTTPException(status_code=400, detail="Codes file not found or session expired.")

    try:
        with open(codes_path) as f:
            codes_list = json.load(f)

        custom_path = os.path.join(BASE_DIR, "custom_voices.json")
        custom_presets = {}
        if os.path.exists(custom_path):
            with open(custom_path, encoding="utf-8") as f:
                custom_presets = json.load(f)

        custom_presets[name] = {
            "codes": codes_list,
            "reserved_id": None,
            "gender": "nam" if gender == "male" else "nữ",
            "description": description or "Giọng trích xuất tự động"
        }

        with open(custom_path, "w", encoding="utf-8") as f:
            json.dump(custom_presets, f, ensure_ascii=False, indent=2)

        return {"status": "ok", "message": f"Đã lưu giọng '{name}' thành công."}

    except Exception as e:
        tb = traceback.format_exc()
        print(f"[SAVE VOICE ERROR] {tb}", flush=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/voices/delete")
async def voices_delete(request: Request):
    body = await request.json()
    name = body.get("name", "").strip()

    if not name:
        raise HTTPException(status_code=400, detail="Name is required")

    custom_path = os.path.join(BASE_DIR, "custom_voices.json")
    if not os.path.exists(custom_path):
        raise HTTPException(status_code=404, detail="Không tìm thấy thư viện giọng tùy chỉnh.")

    try:
        with open(custom_path, encoding="utf-8") as f:
            custom_presets = json.load(f)

        if name in custom_presets:
            del custom_presets[name]
            with open(custom_path, "w", encoding="utf-8") as f:
                json.dump(custom_presets, f, ensure_ascii=False, indent=2)
            return {"status": "ok", "message": f"Đã xóa giọng '{name}'."}
        else:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy giọng '{name}' trong thư viện.")

    except Exception as e:
        tb = traceback.format_exc()
        print(f"[DELETE VOICE ERROR] {tb}", flush=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/acronym-glossary")
async def get_acronym_glossary():
    """Danh sách từ viết tắt -> cách đọc tiếng Việt tùy chỉnh cho TTS."""
    from app.dub_helpers import DEFAULT_ACRONYM_GLOSSARY, load_acronym_glossary

    custom_path = os.path.join(BASE_DIR, "custom_acronym_glossary.json")
    custom_keys = set()
    if os.path.exists(custom_path):
        try:
            with open(custom_path, encoding="utf-8") as f:
                custom_keys = set(json.load(f).keys())
        except Exception:
            pass

    glossary = load_acronym_glossary(base_dir=BASE_DIR)
    return {
        "glossary": [
            {"acronym": k, "phonetic": v, "is_custom": k in custom_keys}
            for k, v in sorted(glossary.items())
        ]
    }


@app.post("/api/acronym-glossary/save")
async def acronym_glossary_save(request: Request):
    body = await request.json()
    acronym = body.get("acronym", "").strip()
    phonetic = body.get("phonetic", "").strip()

    if not acronym or not phonetic:
        raise HTTPException(status_code=400, detail="Acronym và phonetic không được để trống")

    custom_path = os.path.join(BASE_DIR, "custom_acronym_glossary.json")
    try:
        custom_glossary = {}
        if os.path.exists(custom_path):
            with open(custom_path, encoding="utf-8") as f:
                custom_glossary = json.load(f)

        custom_glossary[acronym] = phonetic

        with open(custom_path, "w", encoding="utf-8") as f:
            json.dump(custom_glossary, f, ensure_ascii=False, indent=2)

        return {"status": "ok", "message": f"Đã lưu phiên âm cho '{acronym}'."}

    except Exception as e:
        tb = traceback.format_exc()
        print(f"[SAVE ACRONYM GLOSSARY ERROR] {tb}", flush=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/acronym-glossary/delete")
async def acronym_glossary_delete(request: Request):
    body = await request.json()
    acronym = body.get("acronym", "").strip()

    if not acronym:
        raise HTTPException(status_code=400, detail="Acronym is required")

    custom_path = os.path.join(BASE_DIR, "custom_acronym_glossary.json")
    if not os.path.exists(custom_path):
        raise HTTPException(status_code=404, detail="Không tìm thấy danh sách tùy chỉnh.")

    try:
        with open(custom_path, encoding="utf-8") as f:
            custom_glossary = json.load(f)

        if acronym in custom_glossary:
            del custom_glossary[acronym]
            with open(custom_path, "w", encoding="utf-8") as f:
                json.dump(custom_glossary, f, ensure_ascii=False, indent=2)
            return {"status": "ok", "message": f"Đã xóa '{acronym}'."}
        else:
            raise HTTPException(
                status_code=404,
                detail=f"'{acronym}' không có trong danh sách tùy chỉnh (có thể là mục mặc định chưa từng ghi đè).",
            )

    except HTTPException:
        raise
    except Exception as e:
        tb = traceback.format_exc()
        print(f"[DELETE ACRONYM GLOSSARY ERROR] {tb}", flush=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/")
async def root():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
