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
import time
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, Request
from fastapi.middleware.cors import CORSMiddleware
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
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"(chrome-extension://.*|https://.*\.udemy\.com|https://(.*\.)?youtube\.com)",
    allow_origins=["http://127.0.0.1", "http://localhost"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

jobs: dict = {}
cookie_refs: dict = {}
active_tasks: dict = {}

from app.routes_courses import router as _courses_router  # noqa: E402
app.include_router(_courses_router)

from app.routes_jobs_history import router as _jobs_history_router  # noqa: E402
app.include_router(_jobs_history_router)

from app.routes_learning import router as _learning_router  # noqa: E402
app.include_router(_learning_router)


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
    ):
        self.id = job_id
        self.download_url = url
        self.url = sanitize_url_for_display(url)
        self.source = source
        self.output_mode = output_mode
        self.force_rebuild_live_sync = force_rebuild_live_sync
        self.create_quiz = create_quiz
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
            "output_mode": self.output_mode,
            "status": self.status,
            "progress": self.progress,
            "message": self.message,
            "created_at": self.created_at,
            "elapsed_seconds": self.elapsed_seconds,
            "eta_seconds": self.eta_seconds,
            "eta_label": format_duration_vi(self.eta_seconds),
            "metrics": self.metrics,
            "output_file": self.video_filename,
            "subtitle_file": self.subtitle_filename or self.metrics.get("srt_file"),
            "subtitle_ass_file": self.subtitle_ass_filename or self.metrics.get("ass_file"),
            "subtitle_styled_video_file": self.subtitle_styled_video_filename or self.metrics.get("styled_video_file"),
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
                "source_url": self.url,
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

    translator = GoogleTranslator(source='en', target='vi')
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
    _g = GoogleTranslator(source="en", target="vi")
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
        
    # 6. Save cache
    if job.use_cache:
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
    public_manifest = {
        key: value
        for key, value in manifest.items()
        if key not in {"audio_path", "manifest_path"}
    }
    resolved_sync_id = sync_id or str(public_manifest.get("sync_id") or "")
    public_manifest["audio_url"] = f"/api/live-sync/{resolved_sync_id}/audio"
    public_manifest["manifest_url"] = f"/api/live-sync/{resolved_sync_id}/manifest"
    return public_manifest


async def run_live_sync_job(job: Job, run_dir: str, progress_cb) -> None:
    """Build or reuse a persistent narration track for the Udemy browser companion."""
    from app import live_sync as _live_sync
    from app.downloader import download_subtitles_only
    from app.dub_helpers import (
        force_thread_pool,
        merge_short_segments,
        parse_subtitle_file,
        split_long_segments,
        warm_vieneu_pool,
    )
    from app.dubbing import _job_scoped_voice_name, synthesize_tts_parallel

    await progress_cb("downloading", 3, "Dang chuan bi live sync audio...")
    job_download_dir = os.path.join(DOWNLOADS_DIR, job.id)
    os.makedirs(job_download_dir, exist_ok=True)

    try:
        settings = _live_sync_settings(job)
        if not job.force_rebuild_live_sync and (job.auto_translate or job.ai_auto):
            cached = _live_sync.get_cached_manifest(OUTPUT_DIR, job.download_url, settings, source=job.source)
            if cached:
                _set_live_sync_result(job, cached, cache_hit=True)
                await progress_cb("done", 100, f"Live sync da san sang tu cache: {cached['sync_id']}")
                return

        await progress_cb("downloading", 8, "Dang tai phu de tieng Anh (khong tai video)...")
        sub_file = await download_subtitles_only(
            url=job.download_url,
            cookies_file=job.cookies_file,
            user_agent=job.user_agent,
            source=job.source,
            output_dir=job_download_dir,
            ffmpeg_path=FFMPEG_EXE,
        )
        if not sub_file:
            await progress_cb("error", 20, "Live sync can phu de co timestamp; bai nay chua lay duoc phu de.")
            job.error = "Missing subtitles for live sync"
            return

        segments = parse_subtitle_file(sub_file)
        if segments:
            segments = split_long_segments(segments, max_ms=12_000)
            segments = merge_short_segments(segments)
        if not segments:
            await progress_cb("error", 20, "Khong doc duoc phu de de tao live sync.")
            job.error = "Subtitle parse failed"
            return

        job.transcript_en = segments
        job.segments_raw = segments
        subtitle_checksum = _live_sync.file_sha256(sub_file)

        if job.auto_translate or job.ai_auto:
            translations = await acquire_guarded_translations(
                job, segments, job.content_mode, ai_mode=job.ai_auto, run_dir=run_dir
            )
            job.transcript_vi = translations
        else:
            formatted_segments = [{"idx": i + 1, "text": s["text"]} for i, s in enumerate(segments)]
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
            await job._resume_event.wait()
            translations = job.transcript_vi or []
            import hashlib as _hashlib
            translation_hash = _hashlib.sha256(
                json.dumps(translations, ensure_ascii=True, sort_keys=True).encode("utf-8")
            ).hexdigest()[:16]
            settings = _live_sync_settings(job, translation_hash=translation_hash)

        key = _live_sync.build_settings_key(job.download_url, settings, source=job.source)
        target_dir = _live_sync.artifact_dir(OUTPUT_DIR, key.sync_id)
        if target_dir is None:
            raise RuntimeError("Invalid live sync artifact id")
        audio_filename = "audio.mp3"
        audio_path = target_dir / audio_filename

        if job.tts_engine == "vieneu":
            force_thread_pool()
            await asyncio.get_running_loop().run_in_executor(None, warm_vieneu_pool)

        voice_name = _job_scoped_voice_name(job.voice, job.tts_engine, None, False)

        processing_indices: set[int] = set()
        last_duration_ms = {"value": 0}

        def _fallback_duration_ms() -> int:
            end_seconds = 0.0
            for seg in segments:
                try:
                    end_seconds = max(end_seconds, float(seg.get("end", 0.0)))
                except (TypeError, ValueError):
                    continue
            return max(1, int(end_seconds * 1000))

        def _build_manifest(
            results_so_far: list,
            segments_ready: int,
            export_audio: bool = True,
            processing_snapshot: set[int] | None = None,
        ) -> dict:
            if export_audio or not audio_path.is_file():
                duration_ms = _live_sync.export_timeline_audio(segments, results_so_far, str(audio_path))
                last_duration_ms["value"] = duration_ms
            else:
                duration_ms = last_duration_ms["value"] or _fallback_duration_ms()
            processing_source = processing_snapshot if processing_snapshot is not None else set(processing_indices)
            active_processing = {
                i for i in processing_source
                if 0 <= i < len(segments) and not (i < len(results_so_far) and results_so_far[i])
            }
            return {
                "manifest_version": 1,
                "sync_id": key.sync_id,
                "lecture_id": key.lecture_id,
                "settings_hash": key.settings_hash,
                "source_url": _live_sync.normalize_lecture_url(job.download_url),
                "source_host": _live_sync.source_host(job.download_url),
                "normalized_lecture_url": _live_sync.normalize_lecture_url(job.download_url),
                "created_at": datetime.now().isoformat(),
                "audio_filename": audio_filename,
                "duration_seconds": round(duration_ms / 1000, 3),
                "subtitle_checksum": subtitle_checksum,
                "segments": [
                    {
                        "start": float(seg.get("start", 0.0)),
                        "end": float(seg.get("end", 0.0)),
                        "text": str(seg.get("text", "")),
                        "translation": translations[i] if i < len(translations) else "",
                        "ready": bool(results_so_far[i]) if i < len(results_so_far) else False,
                        "processing": i in active_processing,
                    }
                    for i, seg in enumerate(segments)
                ],
                "segments_ready": segments_ready,
                "segments_processing": sorted(active_processing),
                "segments_total": len(segments),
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
        exported_results: list = list(placeholder_results)
        await loop.run_in_executor(
            None, lambda: _live_sync.save_manifest(OUTPUT_DIR, _build_manifest(placeholder_results, 0))
        )

        await progress_cb("translating", 55, "Dang tong hop audio tieng Viet cho live sync...")

        # Incremental re-export state: throttled to every N finished segments
        # OR every K seconds (whichever comes first), so re-exporting doesn't
        # get called on every single segment for very long videos.
        live_results: list = [None] * len(segments)
        export_state = {"time": time.monotonic(), "count": 0}
        EXPORT_EVERY_N = 8
        EXPORT_EVERY_SECONDS = 25.0

        async def on_segment_start(idx):
            processing_indices.add(idx)
            snapshot = list(exported_results)
            processing_snapshot = set(processing_indices)
            ready_count = sum(1 for r in snapshot if r)
            await loop.run_in_executor(
                None,
                lambda: _live_sync.save_manifest(
                    OUTPUT_DIR,
                    _build_manifest(
                        snapshot,
                        ready_count,
                        export_audio=False,
                        processing_snapshot=processing_snapshot,
                    ),
                ),
            )

        async def on_segment_done(idx, res):
            processing_indices.discard(idx)
            live_results[idx] = res
            export_state["count"] += 1
            now = time.monotonic()
            due = (
                export_state["count"] >= EXPORT_EVERY_N
                or (now - export_state["time"]) >= EXPORT_EVERY_SECONDS
            )
            if not due:
                return
            export_state["count"] = 0
            export_state["time"] = now
            snapshot = list(live_results)
            processing_snapshot = set(processing_indices)
            ready_count = sum(1 for r in snapshot if r)
            await loop.run_in_executor(
                None,
                lambda: _live_sync.save_manifest(
                    OUTPUT_DIR,
                    _build_manifest(snapshot, ready_count, processing_snapshot=processing_snapshot),
                ),
            )
            exported_results[:] = snapshot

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
        )

        # Final save — guarantees a fully up-to-date manifest+audio regardless
        # of the incremental throttle above.
        processing_indices.clear()
        ready_count = sum(1 for r in results if r)
        manifest = _build_manifest(results, ready_count)
        _live_sync.save_manifest(OUTPUT_DIR, manifest)
        loaded = _live_sync.load_manifest(OUTPUT_DIR, key.sync_id) or manifest
        _set_live_sync_result(job, loaded, cache_hit=False)

        if getattr(job, "imported_quiz", None):
            job.imported_quiz["sync_id"] = key.sync_id
            job.imported_quiz["duration_seconds"] = loaded.get("duration_seconds") or job.imported_quiz.get("duration_seconds")
            from app import learning_store
            learning_store.save_quiz_plan(OUTPUT_DIR, job.imported_quiz)

        await progress_cb("done", 100, f"Live sync da san sang: {key.sync_id}")
    finally:
        cleanup_run_dir(run_dir)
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

        if job.output_mode == "live_sync":
            await run_live_sync_job(job, run_dir, progress_cb)
            return

        job_download_dir = os.path.join(DOWNLOADS_DIR, job.id)
        os.makedirs(job_download_dir, exist_ok=True)

        # ── Download helper: check cache first, save on success ──────────────
        async def _download_with_cache(cb=None) -> Optional[str]:
            cached = _vcache.get_cached_video(job.download_url, DOWNLOADS_DIR) if job.use_cache else None
            if cached:
                job.update("downloading", 40, f"♻️ Video cache: {os.path.basename(cached)}")
                return cached
            path = await download_lecture(
                url=job.download_url, cookies_file=job.cookies_file,
                user_agent=job.user_agent, source=job.source,
                output_dir=job_download_dir, ffmpeg_path=FFMPEG_EXE,
                progress_callback=cb or progress_cb,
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

            if sub_file:
                from app.dub_helpers import parse_subtitle_file, split_long_segments, merge_short_segments
                segments = parse_subtitle_file(sub_file)
                if segments:
                    segments = split_long_segments(segments, max_ms=12_000)
                    segments = merge_short_segments(segments)
                    if job.use_cache:
                        _vcache.save_segments_cache(job.download_url, segments, DOWNLOADS_DIR)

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
                # ── Có phân đoạn (từ cache / phụ đề): pipeline suy luận ‖ tải ‖ pre-warm TTS ──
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
                reason_task = asyncio.create_task(_reason(segments))
                warm_task = asyncio.create_task(_bg_warm())
                video_path, (translations, cfg), _ = await asyncio.gather(
                    download_task, reason_task, warm_task
                )
                job.transcript_vi = translations

                if not video_path:
                    _mark_video_download_failed(job, "Tai video that bai.")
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

                performance_plan = None
                if job.multi_voice_cast and ai_content == "drama":
                    performance_plan = await run_casting_pipeline(job, segments, translations)

                print(f"[TIMING] download_and_prep -> dub_video start: {job.elapsed_seconds:.1f}s", flush=True)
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
                    subtitle_options=job.subtitle_options,
                    performance_plan=performance_plan,
                    segments=segments,
                )
            else:
                # ── Không có phụ đề/cache: cần audio→Whisper nên không overlap được ──
                job.update("downloading", 5, "🤖 AI Auto: thiếu phụ đề → tải trước rồi suy luận sau nhận diện...")
                video_path = await _download_with_cache()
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
            )

        else:
            # ─── Fallback: Traditional Sequential Flow ───
            job.update("downloading", 5, "Không có sẵn phụ đề. Đang tải video (tuần tự)...")
            video_path = await _download_with_cache()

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
                    return translations
                else:
                    await job._resume_event.wait()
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

    chosen_output_mode = output_mode if output_mode in ("video", "live_sync") else "video"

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
    )
    jobs[job_id] = job

    task = asyncio.create_task(run_job(job))
    active_tasks[job_id] = task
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


@app.post("/api/jobs/{job_id}/cancel")
async def cancel_job(job_id: str):
    """Cancel a running dubbing job."""
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job not found")

    job = jobs[job_id]
    task = active_tasks.get(job_id)

    if task and not task.done():
        task.cancel()
        job.update("error", 0, "Tiến trình bị hủy bởi người dùng")
        job.error = "Cancelled by user"
        job._event.set()
        return {"status": "cancelling", "message": "Đang hủy tiến trình..."}
    else:
        return {"status": "inactive", "message": "Tiến trình không chạy hoặc đã kết thúc."}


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

            await job.wait_for_update(timeout=5.0)
            if last_log_idx == len(job.logs):
                yield {
                    "event": "progress",
                    "data": json.dumps({**job.to_dict(), "heartbeat": True}),
                }

    return EventSourceResponse(event_generator())


@app.get("/api/live-sync/resolve")
async def resolve_live_sync_manifest(url: str):
    """Resolve the saved live-sync manifest for the Udemy lecture currently open."""
    from app import live_sync as _live_sync

    if not url or not url.strip() or len(url) > 2000:
        raise HTTPException(status_code=400, detail="Invalid URL")

    manifest = _live_sync.resolve_manifest_for_url(OUTPUT_DIR, url)
    if not manifest:
        raise HTTPException(status_code=404, detail="Chua co ban dich audio/sub cho video nay")

    return _public_live_sync_manifest(manifest, str(manifest["sync_id"]))


@app.get("/api/live-sync/{sync_id}/manifest")
async def get_live_sync_manifest(sync_id: str):
    """Serve a local extension manifest without leaking filesystem paths."""
    from app import live_sync as _live_sync

    manifest = _live_sync.load_manifest(OUTPUT_DIR, sync_id)
    if not manifest:
        raise HTTPException(status_code=404, detail="Live sync job not found")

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
    return FileResponse(str(audio_path), media_type=media_type, filename=audio_path.name)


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

    # Determine source
    if is_youtube_url(raw_url):
        source = "youtube"
    elif is_udemy_url(raw_url):
        source = "udemy"
    else:
        raise HTTPException(
            status_code=400,
            detail="URL phải thuộc udemy.com/fpt.udemy.com hoặc youtube.com.",
        )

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

    # Determine source
    if is_youtube_url(raw_url):
        source = "youtube"
    elif is_udemy_url(raw_url):
        source = "udemy"
    else:
        raise HTTPException(
            status_code=400,
            detail="URL phải thuộc udemy.com/fpt.udemy.com hoặc youtube.com.",
        )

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


@app.get("/")
async def root():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
