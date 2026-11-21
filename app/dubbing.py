"""
Vietnamese Video Dubbing Engine (Web version).
Refactored to use shared helpers from app.dub_helpers.
Includes: VieNeu TTS (edge_tts fallback), word-level segmentation,
anti-drift overlay, sidechain ducking.
"""
import dataclasses
import os
import subprocess
import asyncio
import threading
import time
from typing import Optional, Callable, Tuple, Any

from app.timings import StageTimer

from pydub import AudioSegment
from app.dub_helpers import (
    _vieneu_stretch_worker_count,
    _vieneu_worker_count,
    is_lpt_scheduling_enabled,
    is_shared_sessions_enabled,
    vieneu_effective_workers,
    build_segments_from_words,
    fit_needs_quality_retake,
    is_cinematic_quality_enabled,
    maybe_pack_segments,
    merge_short_segments,
    overlay_segments,
    record_tts_quality_event,
    score_lite_naturalness,
    single_voice_lock_enabled,
    split_long_segments,
    summarize_tts_quality_events,
    synthesize_and_fit,
    transcribe_audio,
    translate_text_google,
    tts_dynamics_enabled,
    is_batch_punct_realign_enabled,
    is_streaming_punct_realign_enabled,
    realign_segments_by_punctuation,
    borrow_punctuation_boundary_from_next,
    _ends_sentence,
    run_subprocess_tracked,
    warm_vieneu_pool,
    force_thread_pool,
    prepare_clone_reference,
    set_clone_voice,
    write_bilingual_srt,
    DUBBED_SAMPLE_RATE,
    MAX_TEMPO,
    SIDECHAIN_FILTER,
)
from app.run_context import create_run_dir, cleanup_run_dir
from app import prosody

# Bounded wait for `synthesize_tts_parallel`'s auto_translate streaming path
# when segment i's own translated text lacks a sentence-ending punctuation
# mark and it needs to borrow one from segment i+1's translation (see
# borrow_punctuation_boundary_from_next). The next segment's translate call
# is already firing concurrently, so this normally resolves almost
# immediately — only a genuinely slow/failed next-segment translation hits
# the timeout, at which point segment i's own text is used unmodified.
STREAM_BORROW_TIMEOUT_S = 5.0


class TTSScheduler:
    """Ordered work queue for segment TTS, shared by a fixed pool of worker
    coroutines. Default order is chronological (segment index ascending);
    `bump()` moves specific indices to the front of what's still pending —
    it never touches a segment a worker has already started.

    Registered under a stable key (the live-sync `sync_id`) so an HTTP
    request (the extension asking to prioritize wherever the viewer just
    seeked to) can reach the scheduler of an in-flight job.
    """

    def __init__(self, indices: list[int]):
        self._pending: list[int] = list(indices)
        self.done: set[int] = set()
        self._processing: set[int] = set()
        # Every index ever moved to the front by bump(): a viewer is waiting
        # on it, so its caller should publish its audio without throttling.
        self.bumped: set[int] = set()

    def pop_next(self) -> Optional[int]:
        if not self._pending:
            return None
        return self._pending.pop(0)

    def bump(self, indices: list[int]) -> list[int]:
        """Move any of `indices` still pending to the front, preserving the
        given order among themselves. Returns the subset that was actually
        pending (i.e. not already done and not already at the front)."""
        seen: set[int] = set()
        want: list[int] = []
        for i in indices:
            if i not in seen:
                seen.add(i)
                want.append(i)
        pending_set = set(self._pending)
        front = [i for i in want if i in pending_set]
        if not front:
            return []
        front_set = set(front)
        remaining = [i for i in self._pending if i not in front_set]
        self._pending = front + remaining
        self.bumped.update(front)
        return front

    def is_pending(self, index: int) -> bool:
        return index in self._pending

    def mark_processing(self, index: int) -> None:
        if index not in self.done:
            self._processing.add(index)

    def mark_done(self, index: int) -> None:
        self._processing.discard(index)
        self.done.add(index)

    def processing_indices(self) -> list[int]:
        return sorted(self._processing)


_active_schedulers: dict[str, TTSScheduler] = {}


def register_scheduler(key: str, scheduler: TTSScheduler) -> None:
    _active_schedulers[key] = scheduler


def unregister_scheduler(key: str) -> None:
    _active_schedulers.pop(key, None)


def get_scheduler(key: str) -> Optional[TTSScheduler]:
    return _active_schedulers.get(key)


def _job_scoped_voice_name(
    voice: Optional[str],
    tts_engine: str,
    performance_plan: Optional["TurnPerformancePlan"] = None,
    clone_voice: bool = False,
) -> Optional[str]:
    if clone_voice or tts_engine != "vieneu":
        return None
    return voice or None


def _maybe_build_single_voice_plan(
    performance_plan: Optional["TurnPerformancePlan"],
    content_mode: str,
    prosody_ctx,
    segments: list[dict],
    single_voice_name: Optional[str],
) -> Optional["TurnPerformancePlan"]:
    """Single-voice performance-lite (Phase 2): derive per-cue intensity/
    emotion from the ORIGINAL audio's loudness+pitch and feed it into the
    SAME voice. Never runs for drama (which already has its own multi-voice
    performance_plan from casting) or when a plan already exists. Fail-open:
    any analysis error just skips dynamics, never breaks the render.
    """
    if performance_plan is not None or content_mode == "drama" or prosody_ctx is None:
        return performance_plan
    if not tts_dynamics_enabled():
        return performance_plan
    try:
        from app.performance_lite import analyze_cue_dynamics, build_single_voice_plan
        dynamics = analyze_cue_dynamics(prosody_ctx, segments)
        if dynamics:
            return build_single_voice_plan(dynamics, single_voice_name)
    except Exception as _dyn_err:
        print(f"[WARN] performance_lite: bỏ qua dynamics ({_dyn_err})", flush=True)
    return performance_plan


def _build_quality_event_meta(work_dir: str) -> dict:
    return summarize_tts_quality_events(work_dir)


def _should_run_quality_metrics(content_mode: str) -> bool:
    if os.environ.get("QUALITY_RUN_METRICS", "").strip() == "1":
        return True
    return content_mode == "drama" or is_cinematic_quality_enabled()


def _env_switch(name: str) -> bool | None:
    value = os.environ.get(name, "").strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    return None


def _should_retake_weak_cues() -> bool:
    # MultiTake retakes re-synthesize weak cues; a retake can fall back to the
    # edge_tts voice and (historically) replace the correct preset voice, breaking
    # the "1 video = 1 voice" invariant. Keep it OFF unless explicitly opted in —
    # do NOT enable it implicitly just because the cinematic *quality* profile is on.
    if os.environ.get("MULTITAKE", "").strip() == "1":
        return True
    configured = _env_switch("TTS_RETAKE")
    if configured is not None:
        return configured
    return is_cinematic_quality_enabled() and single_voice_lock_enabled()


def _quality_event_meta_for_emit(work_dir: str, content_mode: str) -> dict:
    meta = _build_quality_event_meta(work_dir)
    if meta.get("tts_quality_event_count") or _should_run_quality_metrics(content_mode):
        return meta
    return {}


def _extract_video_id(video_path: str, job: Optional[Any] = None) -> str:
    if job and getattr(job, "download_url", None):
        from app.cache import _video_id
        return _video_id(job.download_url)
    return os.path.basename(video_path).rsplit(".", 1)[0]


async def synthesize_tts_parallel(
    segments: list[dict],
    translations: list[str],
    ffmpeg_exe: str,
    work_dir: str,
    progress_callback: Optional[Callable] = None,
    engine: str = "vieneu",
    auto_translate: bool = False,
    prosody_ctx: Optional["prosody.ProsodyContext"] = None,
    max_tempo: float = MAX_TEMPO,
    only_indices: Optional[set] = None,
    performance_plan: Optional["TurnPerformancePlan"] = None,
    translations_out: Optional[list] = None,
    voice_name: Optional[str] = None,
    scheduler_key: Optional[str] = None,
    on_segment_start: Optional[Callable] = None,
    on_segment_done: Optional[Callable] = None,
    video_id: Optional[str] = None,
    active_subprocesses: Optional[list] = None,
) -> list:
    """Synthesize TTS for all segments, returning a list aligned by index of
    ``(start_ms, dur, path, onset_ms, fit)`` or ``None``.

    When *auto_translate* is True the translations list is ignored; instead,
    each segment is translated via Google Translate in a streaming fashion so
    TTS starts on the first line without waiting for all translations.

    When *scheduler_key* is given (known-translations path only), segments are
    processed through a :class:`TTSScheduler` registered under that key —
    chronological by default, but callers holding the same key can call
    ``get_scheduler(key).bump([...])`` to jump specific indices to the front
    of the queue (used by live-sync's "prioritize where the viewer is" API).
    *on_segment_start(index)* and *on_segment_done(index, result)* fire around
    each segment so callers can persist incremental progress without waiting
    for the whole batch.

    When *only_indices* is given, ONLY those segment indices are (re)synthesized
    — the rest come back as ``None`` so the caller can splice them over a prior
    full result. Cached ``temp_vi_{idx}.wav`` files for the targeted indices are
    deleted first, forcing a fresh voicing of the updated translation (used by
    the fit-refine loop). Ignored in *auto_translate* mode.
    """
    n = len(segments)
    if n == 0:
        return []

    workers = vieneu_effective_workers()
    # Outer semaphore: caps how many coroutines are inside TTS+stretch at
    # once. Sized at 2× workers so the ONNX engines stay fed (one batch
    # running, one batch queued) without GIL-contention spikes from 50+
    # simultaneous submissions.
    tts_sem = asyncio.Semaphore(workers * 2)
    # Inner semaphore: limits concurrent ffmpeg stretch processes only.
    stretch_sem = asyncio.Semaphore(_vieneu_stretch_worker_count(workers))
    completed_count = 0

    async def emit(stage, pct, msg):
        if progress_callback:
            await progress_callback(stage, pct, msg)

    # Log parallel TTS initialization with details on workers and mode
    is_shared = (engine == "vieneu" and is_shared_sessions_enabled() and 
                 os.environ.get("VIENEU_POOL", "thread").strip().lower() != "process")
    mode_str = "shared-session" if is_shared else "independent-engine"
    await emit("translating", 56, f"🤖 Bắt đầu TTS: {n} câu song song ({workers} workers, mode={mode_str})")

    # Giám sát tốc độ (panel 📊 trên dashboard). Chỉ lượt TTS đầy đủ; lượt
    # re-synth (only_indices) của vòng refine không được reset số đo.
    from app import perf_monitor
    track_perf = only_indices is None or auto_translate

    def _cue_audio_s(seg) -> float:
        try:
            return max(0.0, float(seg.get("end", 0.0)) - float(seg.get("start", 0.0)))
        except (TypeError, ValueError):
            return 0.0

    if track_perf:
        perf_monitor.tracker.note_tts_started([_cue_audio_s(s) for s in segments])

    if auto_translate:
        # Genuinely pipelined: each segment's own task translates THEN
        # synthesizes, so segment 0's TTS starts as soon as segment 0 is
        # translated — it does not wait for the whole list. Google Translate
        # calls are capped at 15 concurrent (matches translate_segments_
        # concurrently's rate-limit-safe cap); TTS concurrency is still
        # bounded by tts_sem. (Previously this translated ALL segments in a
        # serial for-loop — ~60s of pure translation latency — before firing
        # any TTS; that serial phase is gone.)
        from deep_translator import GoogleTranslator
        loop = asyncio.get_running_loop()
        translator = GoogleTranslator(source="auto", target="vi")
        translations_auto: list[str] = [""] * n
        translate_sem = asyncio.Semaphore(15)

        # Two-phase pipeline so a segment whose own translation lacks a
        # sentence-ending punctuation mark can borrow one from the FOLLOWING
        # segment's translation before its TTS is submitted — without
        # reverting to translate-everything-then-synth. Phase A (translate)
        # is unchanged from before and stays fully concurrent (capped by
        # translate_sem); Phase B (finalize+synth) is only chained on the
        # cheap in-memory boundary decision, not on translation or TTS
        # latency, so it doesn't serialize the expensive work.
        pending_segs: list[dict] = list(segments)
        pending_texts: list[str] = [""] * n
        translated_events = [asyncio.Event() for _ in range(n)]
        finalized_events = [asyncio.Event() for _ in range(n)]

        async def translate_only(i, seg):
            async with translate_sem:
                try:
                    vi_text = await loop.run_in_executor(
                        None, translate_text_google, translator, seg["text"]
                    )
                except Exception:
                    vi_text = ""
            pending_texts[i] = vi_text or ""
            translated_events[i].set()

        async def finalize_and_synth(i, seg):
            nonlocal completed_count
            await translated_events[i].wait()
            if i > 0:
                # Don't read/mutate pending[i] until the left neighbor is
                # done deciding whether IT borrowed from segment i.
                await finalized_events[i - 1].wait()

            if (
                is_streaming_punct_realign_enabled()
                and i + 1 < n
                and not _ends_sentence(pending_texts[i])
            ):
                # Only wait on the next segment's translation when THIS
                # segment's own text actually needs to borrow a boundary —
                # otherwise every segment would pay this wait even when
                # already sentence-complete, defeating the streaming design.
                try:
                    await asyncio.wait_for(
                        translated_events[i + 1].wait(), timeout=STREAM_BORROW_TIMEOUT_S
                    )
                    (
                        pending_segs[i], pending_texts[i],
                        pending_segs[i + 1], pending_texts[i + 1],
                    ) = borrow_punctuation_boundary_from_next(
                        pending_segs[i], pending_texts[i],
                        pending_segs[i + 1], pending_texts[i + 1],
                    )
                except asyncio.TimeoutError:
                    pass  # segment i+1's translation is too slow — proceed with segment i's own text

            finalized_events[i].set()
            translations_auto[i] = pending_texts[i]

            directive = performance_plan.directive_for(i) if performance_plan else None
            async with tts_sem:
                res = await synthesize_and_fit(
                    i, pending_segs[i], pending_texts[i], ffmpeg_exe, work_dir, stretch_sem,
                    engine, prosody_ctx, max_tempo,
                    voice_directive=directive, voice_name=voice_name,
                    video_id=video_id, active_subprocesses=active_subprocesses,
                )
            completed_count += 1
            if track_perf:
                perf_monitor.tracker.note_cue_done(_cue_audio_s(pending_segs[i]))
            pct = int(56 + (completed_count / n) * 29)
            if completed_count % 10 == 0 or completed_count == n:
                await emit("translating", pct, f"Đã xử lý {completed_count}/{n} phân đoạn")
            return res

        translate_tasks = [asyncio.create_task(translate_only(i, seg)) for i, seg in enumerate(segments)]
        finalize_tasks = [asyncio.create_task(finalize_and_synth(i, seg)) for i, seg in enumerate(segments)]
        try:
            results = list(await asyncio.gather(*finalize_tasks))
        finally:
            # Kể cả khi hủy/lỗi: job dở không được tính mãi là "đang TTS".
            if track_perf:
                perf_monitor.tracker.note_tts_finished()
        await asyncio.gather(*translate_tasks)  # surface any dangling exception
        if translations_out is not None:
            translations_out[:] = translations_auto
        return results

    else:
        # Translations are already known — process through an ordered,
        # priority-bumpable scheduler instead of firing all tasks at once.
        if only_indices is None:
            targets = list(range(n))
        else:
            targets = [i for i in range(n) if i in only_indices]
            # Force re-voicing: drop cached temp wavs so the updated (shorter)
            # translation actually gets synthesized instead of reused.
            for i in targets:
                import glob
                for p in (
                    glob.glob(os.path.join(work_dir, f"temp_vi_{i}*.wav"))
                    + glob.glob(os.path.join(work_dir, f"temp_vi_{i}*.mp3"))
                ):
                    try:
                        os.remove(p)
                    except Exception:
                        pass
        denom = max(1, len(targets))

        # LPT (Longest-Processing-Time-first): only for batch mode (no
        # scheduler_key). Live-sync always passes a scheduler_key and must
        # keep chronological order since it streams cues in play order to a
        # viewer. Sorting by translated-text length (a proxy for synth time)
        # shortens the tail — otherwise a handful of long cues starting last
        # gate when overlay/merge can begin. only_indices re-synth passes are
        # small and order doesn't matter there, but sorting is harmless.
        if scheduler_key is None and is_lpt_scheduling_enabled():
            targets = sorted(
                targets,
                key=lambda i: len(translations[i]) if i < len(translations) and translations[i] else 0,
                reverse=True,
            )

        scheduler = TTSScheduler(targets)
        if scheduler_key:
            register_scheduler(scheduler_key, scheduler)

        out: list = [None] * n

        async def worker():
            nonlocal completed_count
            while True:
                i = scheduler.pop_next()
                if i is None:
                    return
                seg = segments[i]
                vi_text = translations[i] if i < len(translations) else ""
                directive = performance_plan.directive_for(i) if performance_plan else None
                scheduler.mark_processing(i)
                if on_segment_start:
                    await on_segment_start(i)
                try:
                    res = await synthesize_and_fit(
                        i, seg, vi_text, ffmpeg_exe, work_dir, stretch_sem,
                        engine, prosody_ctx, max_tempo,
                        voice_directive=directive, voice_name=voice_name,
                        video_id=video_id, active_subprocesses=active_subprocesses,
                    )
                except Exception:
                    scheduler._processing.discard(i)
                    raise
                out[i] = res
                scheduler.mark_done(i)
                completed_count += 1
                if track_perf:
                    perf_monitor.tracker.note_cue_done(_cue_audio_s(seg))
                pct = int(56 + (completed_count / denom) * 29)
                if completed_count % 10 == 0 or completed_count == denom:
                    await emit("translating", pct, f"Đã xử lý {completed_count}/{denom} phân đoạn")
                if on_segment_done:
                    await on_segment_done(i, res)

        # Match the prior concurrency shape: more worker coroutines than
        # engines so the pool's internal queue always has one waiting the
        # instant an engine frees up (pipelines TTS with the ffmpeg stretch
        # step, which doesn't hold an engine).
        worker_count = max(1, min(workers * 2, denom))
        try:
            workers_list = [asyncio.create_task(worker()) for _ in range(worker_count)]
            await asyncio.gather(*workers_list)
        finally:
            if scheduler_key:
                unregister_scheduler(scheduler_key)
            if track_perf:
                perf_monitor.tracker.note_tts_finished()
        return out


async def _retake_weak_cues(
    results: list,
    segments: list[dict],
    translations: list[str],
    *,
    ffmpeg_exe: str,
    work_dir: str,
    engine: str,
    prosody_ctx,
    max_tempo: float,
    performance_plan: Optional["TurnPerformancePlan"] = None,
    voice_name: Optional[str] = None,
    score_threshold: float = 0.55,
    video_id: Optional[str] = None,
    active_subprocesses: Optional[list] = None,
) -> list:
    """Phase 3 MultiTake: sinh take-1 cho câu có lite-naturalness thấp, giữ take tốt hơn.

    Gated bằng env var MULTITAKE=1. Fail-open: lỗi bất kỳ → giữ results gốc.
    Take-1 dùng take_id=1 → filename khác (trap 1 đã fix).
    So sánh score(take-0) vs score(take-1) → giữ take cao điểm.
    """
    if not _should_retake_weak_cues():
        return results

    workers = _vieneu_worker_count()
    tts_sem = asyncio.Semaphore(workers * 2)
    stretch_sem_mt = asyncio.Semaphore(_vieneu_stretch_worker_count(workers))

    weak_indices = [
        i for i, r in enumerate(results)
        if r and len(r) > 4 and fit_needs_quality_retake(r[4], score_threshold)
    ]
    if not weak_indices:
        return results

    print(f"[MULTITAKE] {len(weak_indices)} câu điểm thấp → sinh take-1", flush=True)

    async def retake_one(i: int):
        seg = segments[i]
        vi_text = translations[i] if i < len(translations) else ""
        directive = performance_plan.directive_for(i) if performance_plan else None
        async with tts_sem:
            try:
                res1 = await synthesize_and_fit(
                    i, seg, vi_text, ffmpeg_exe, work_dir, stretch_sem_mt,
                    engine, prosody_ctx, max_tempo,
                    voice_directive=directive, voice_name=voice_name,
                    take_id=1, video_id=video_id, active_subprocesses=active_subprocesses,
                )
                return i, res1
            except Exception as exc:
                print(f"[MULTITAKE] retake câu {i} lỗi: {exc}", flush=True)
                return i, None

    retake_tasks = [asyncio.create_task(retake_one(i)) for i in weak_indices]
    retake_done = await asyncio.gather(*retake_tasks)

    def _engine_of(res) -> Optional[str]:
        if res and len(res) > 4 and isinstance(res[4], dict):
            return res[4].get("engine_used")
        return None

    for i, res1 in retake_done:
        if res1 is None:
            continue
        # Voice-consistency gate: never replace a primary-engine (vieneu) take with
        # an edge_tts fallback take — that silently swaps the narrator's voice and
        # breaks the "1 video = 1 voice" invariant, no matter how good the tempo is.
        engine0 = _engine_of(results[i])
        engine1 = _engine_of(res1)
        if engine1 == "edge_tts" and engine0 not in (None, "edge_tts"):
            print(f"[MULTITAKE] câu {i}: bỏ take-1 (edge_tts) để giữ giọng gốc '{engine0}'", flush=True)
            try:
                if len(res1) > 2 and res1[2] and os.path.exists(res1[2]):
                    os.remove(res1[2])
            except Exception:
                pass
            continue
        score0_lite = score_lite_naturalness(results[i][4]) if results[i] and len(results[i]) > 4 else 0.0
        score1_lite = score_lite_naturalness(res1[4]) if len(res1) > 4 else 0.0

        if is_cinematic_quality_enabled() and prosody_ctx is not None and prosody_ctx.en is not None:
            from app.prosody import slice_segment
            from app.dub_helpers import score_take_audio
            seg = segments[i]
            en_slice0 = slice_segment(prosody_ctx.en, prosody_ctx.sr, seg["start"], seg["end"])
            score0_aud = score_take_audio(results[i][4], results[i][2], en_slice0, prosody_ctx) if results[i] and len(results[i]) > 2 else 0.0
            score1_aud = score_take_audio(res1[4], res1[2], en_slice0, prosody_ctx) if len(res1) > 2 else 0.0
            score0 = 0.6 * score0_lite + 0.4 * score0_aud
            score1 = 0.6 * score1_lite + 0.4 * score1_aud
        else:
            score0 = score0_lite
            score1 = score1_lite

        if score1 > score0:
            print(f"[MULTITAKE] câu {i}: take-1 tốt hơn ({score1:.2f} > {score0:.2f})", flush=True)
            record_tts_quality_event(
                work_dir,
                {
                    "idx": i,
                    "event": "retake",
                    "engine": engine,
                    "score_before": round(score0, 3),
                    "score_after": round(score1, 3),
                },
            )
            results[i] = res1
        else:
            # take-0 giữ nguyên; dọn file take-1 không dùng
            try:
                if len(res1) > 2 and res1[2] and os.path.exists(res1[2]):
                    os.remove(res1[2])
            except Exception:
                pass

    return results


async def _refine_fit_loop(
    results: list,
    segments: list[dict],
    translations: list[str],
    *,
    refine_cb: Callable,
    ffmpeg_exe: str,
    work_dir: str,
    progress_callback: Optional[Callable],
    engine: str,
    prosody_ctx,
    max_tempo: float,
    target_rate: float = 5.5,
    max_rounds: int = 2,
    performance_plan: Optional["TurnPerformancePlan"] = None,
    voice_name: Optional[str] = None,
    video_id: Optional[str] = None,
    active_subprocesses: Optional[list] = None,
) -> list:
    """Vòng lặp fit: dịch lại NGẮN HƠN + re-TTS các câu bị nén quá trần tempo.

    Mỗi vòng: lọc câu ``fit.exceeded_cap`` → ``refine_cb`` trả bản ngắn hơn →
    re-TTS chỉ tập con đó (``only_indices``) → ghép đè vào *results*. Dừng khi
    không còn câu tràn, refine_cb rỗng/ lỗi, hoặc hết ``max_rounds``. *translations*
    bị sửa tại chỗ cho các idx được tinh chỉnh.
    """
    async def emit(stage, pct, msg):
        if progress_callback:
            await progress_callback(stage, pct, msg)

    def _overflow_indices(res_list):
        return [
            i for i, r in enumerate(res_list)
            if r and len(r) > 4 and isinstance(r[4], dict) and r[4].get("exceeded_cap")
        ]

    for round_i in range(1, max_rounds + 1):
        overflow = _overflow_indices(results)
        if not overflow:
            break
        await emit("translating", 84,
                   f"🔁 Fit vòng {round_i}/{max_rounds}: {len(overflow)} câu nén gấp → dịch lại")

        items = []
        for i in overflow:
            seg = segments[i]
            dur_s = max(0.0, float(seg["end"]) - float(seg["start"]))
            # Ngân sách siết chặt hơn để bản mới khớp ở tempo ≤ trần.
            tighter = max(2, int(dur_s * target_rate * 0.85))
            items.append({
                "idx": i,
                "text": seg.get("text", ""),
                "current": translations[i] if i < len(translations) else "",
                "budget": tighter,
            })

        try:
            fixes = await refine_cb(items)  # {idx(0-based): vi}
        except Exception as e:
            print(f"[AI] refine_cb lỗi: {e} — dừng fit loop", flush=True)
            break
        if not fixes:
            break

        changed = []
        for idx, vi in fixes.items():
            if 0 <= idx < len(translations) and vi and vi.strip():
                translations[idx] = vi.strip()
                changed.append(idx)
        if not changed:
            break

        re_results = await synthesize_tts_parallel(
            segments, translations, ffmpeg_exe, work_dir,
            progress_callback=progress_callback, engine=engine,
            prosody_ctx=prosody_ctx, max_tempo=max_tempo,
            only_indices=set(changed), performance_plan=performance_plan,
            voice_name=voice_name, video_id=video_id,
            active_subprocesses=active_subprocesses,
        )
        for i in changed:
            if i < len(re_results) and re_results[i] is not None:
                results[i] = re_results[i]

    remaining = len(_overflow_indices(results))
    await emit("translating", 85, f"✅ Fit xong: còn {remaining} câu vẫn hơi gấp (chấp nhận được)")
    return results


async def dub_video(
    video_path: str,
    output_path: str,
    ffmpeg_exe: str = "ffmpeg",
    whisper_model: str = "small",
    language: Optional[str] = "en",
    progress_callback: Optional[Callable] = None,
    translations: Optional[list[str]] = None,
    wait_translation_cb: Optional[Callable] = None,
    pre_synthesized_results: Optional[list] = None,
    tts_engine: str = "vieneu",
    work_dir: Optional[str] = None,
    emphasis_strength: Optional[float] = None,
    clone_voice: bool = False,
    voice: Optional[str] = None,
    content_mode: str = "default",
    ai_director_cb: Optional[Callable] = None,
    prosody_overrides: Optional[dict] = None,
    max_tempo: Optional[float] = None,
    refine_cb: Optional[Callable] = None,
    on_segments_ready: Optional[Callable] = None,
    subtitle_options=None,
    performance_plan: Optional["TurnPerformancePlan"] = None,
    job: Optional[Any] = None,
    segments: Optional[list[dict]] = None,
    timer: Optional[StageTimer] = None,
    create_presentation: bool = False,
) -> bool:
    """
    Full dubbing pipeline: extract audio → transcribe → translate → TTS → merge.

    Args:
        video_path: Path to source .mp4
        output_path: Path for output _vi.mp4
        ffmpeg_exe: Path to ffmpeg binary
        whisper_model: Whisper model name (tiny/base/small)
        progress_callback: async callable(stage, percent, msg, meta)
        translations: Pre-computed translations (None = auto or manual flow).
        wait_translation_cb: async callable returning translations list (manual flow).

    Returns:
        True on success, False on failure
    """
    # Use caller-provided run directory, or create a new one.
    _owns_work_dir = False
    if work_dir is None:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        work_dir = create_run_dir(base)
        _owns_work_dir = True
    temp_audio = os.path.join(work_dir, "temp_original_audio.wav")
    temp_dubbed = os.path.join(work_dir, "temp_vietnamese_audio.wav")

    ffmpeg_dir = os.path.dirname(os.path.abspath(ffmpeg_exe))
    if ffmpeg_dir and os.path.isdir(ffmpeg_dir):
        current_path = os.environ.get("PATH", "")
        if ffmpeg_dir not in current_path.split(os.pathsep):
            os.environ["PATH"] = ffmpeg_dir + os.pathsep + current_path

    prosody_ctx = None

    async def emit(stage, pct, msg, meta=None):
        if progress_callback:
            if meta:
                try:
                    await progress_callback(stage, pct, msg, meta)
                    return
                except TypeError:
                    pass
            await progress_callback(stage, pct, msg)

    # Per-stage wall-clock timing.  StageTimer accumulates durations AND
    # prints the familiar [TIMING] console lines, so existing log-grepping
    # workflows keep working.  At the end of the run it persists
    # ``work_dir/timings.json`` for offline analysis.  Callers that already
    # timed earlier phases (download, translation guard, Whisper on the
    # audio-first path) pass their own *timer* in so every stage of the same
    # job lands in one timings.json instead of the caller's marks being
    # silently overwritten by this function's persist() call.
    _timer = timer if timer is not None else StageTimer()
    _mark = _timer.mark

    try:
        # ─── Stage 1: Extract audio ───
        await emit("transcribing", 42, "Đang trích xuất âm thanh từ video...")
        cmd_extract = [
            ffmpeg_exe, "-i", video_path,
            "-vn", "-acodec", "pcm_s16le", "-ar", str(DUBBED_SAMPLE_RATE), "-ac", "1",
            "-y", temp_audio,
        ]
        loop = asyncio.get_running_loop()
        _active_subs = getattr(job, "active_subprocesses", None)
        await loop.run_in_executor(
            None, lambda: run_subprocess_tracked(
                cmd_extract, active_subprocesses=_active_subs,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        )

        if not os.path.exists(temp_audio):
            await emit("error", 42, "Không thể trích xuất âm thanh từ video.")
            return False
        _mark("audio_extracted")

        # Pre-warm VieNeu pool while transcription runs (hides ~80s ONNX build).
        if clone_voice or voice:
            force_thread_pool()
        _warm_thread = threading.Thread(target=warm_vieneu_pool, daemon=True, name="vieneu-warm")
        _warm_thread.start()

        # ─── Stage 2: Transcription (or subtitle bypass) ───
        # segments_prepack stays None when the caller passed segments= directly
        # (branches that already ran realign_segments_by_punctuation themselves
        # before calling dub_video) — this is what makes the realign call below
        # a no-op for those callers, without needing a separate flag check.
        segments_prepack: Optional[list[dict]] = None
        if segments is not None:
            # Copy to avoid mutating original caller segments
            import copy
            segments = copy.deepcopy(segments)
            await emit("transcribing", 55, f"Sử dụng {len(segments)} phân đoạn được định sẵn.")
        else:
            import re
            video_id = None
            if video_path:
                match = re.search(r"\[([^\]]+)\]\.\w+$", os.path.basename(video_path))
                if match:
                    video_id = match.group(1)

            from app.dub_helpers import find_subtitle_file, parse_subtitle_file
            sub_file = find_subtitle_file(os.path.dirname(video_path), video_id=video_id)
            segments = []

            if sub_file:
                await emit("transcribing", 45, f"Tìm thấy phụ đề: {os.path.basename(sub_file)}. Đang phân tích...")
                segments = parse_subtitle_file(sub_file)

            if segments:
                await emit(
                    "transcribing",
                    55,
                    f"Đã tải {len(segments)} phân đoạn từ phụ đề (bỏ qua nhận diện giọng nói).",
                )
            else:
                await emit("transcribing", 45, f"Không tìm thấy phụ đề, đang nhận diện giọng nói ({whisper_model}) bằng faster-whisper...")
                result = await loop.run_in_executor(None, transcribe_audio, temp_audio, whisper_model, language)
                segments = build_segments_from_words(result)
                await emit(
                    "transcribing",
                    55,
                    f"Đã xây dựng {len(segments)} phân đoạn từ phiên âm.",
                )

            segments = split_long_segments(segments, max_ms=12_000)
            min_w = 8 if is_cinematic_quality_enabled() else 6
            segments = merge_short_segments(segments, min_words=min_w)
            # True per-line list, captured BEFORE packing — feeds the
            # post-translation punctuation realign call below so it can
            # recompute packed_from against the real original boundaries.
            segments_prepack = list(segments)
            segments = maybe_pack_segments(segments)
            await emit("transcribing", 55, "Cap nhat so phan doan.", {"segment_total": len(segments)})

            # Audit transcript (fail-open)
            try:
                from app.ai_director import audit_transcript
                audit_res = audit_transcript(segments)
                if not audit_res["clean"]:
                    print(f"[WARN] Audit transcript phát hiện cảnh báo: {audit_res['findings']}", flush=True)
                    for finding in audit_res["findings"]:
                        await emit("transcribing", 55, f"⚠️ Cảnh báo transcript: {finding}")
            except Exception as _audit_err:
                print(f"[WARN] Lỗi khi chạy audit_transcript: {_audit_err}", flush=True)

            # Surface finalized segments to cache layer (fail-open).
            if on_segments_ready is not None:
                try:
                    await on_segments_ready(segments)
                except Exception as _cb_err:
                    print(f"[CACHE] on_segments_ready lỗi: {_cb_err}", flush=True)

        _mark("transcribed")

        # Enforce length invariants
        if pre_synthesized_results is not None:
            if len(segments) != len(pre_synthesized_results):
                raise ValueError(
                    f"Invariant violation: len(segments) ({len(segments)}) != len(pre_synthesized_results) ({len(pre_synthesized_results)}). "
                    "Segment timeline count has changed. Please clear the job cache and retry."
                )
        if translations is not None and len(translations) > 0:
            if len(segments) != len(translations):
                raise ValueError(
                    f"Invariant violation: len(segments) ({len(segments)}) != len(translations) ({len(translations)}). "
                    "Segment timeline count has changed. Please clear the job cache and retry."
                )

        # ─── AI Director branch (hoàn toàn tự động) ───
        auto_translate = False
        _effective_max_tempo = max_tempo if max_tempo is not None else MAX_TEMPO
        if ai_director_cb is not None:
            await emit("translating", 56, "🤖 AI Director đang phân tích transcript và chọn cấu hình...")
            try:
                translations, ai_cfg = await ai_director_cb(segments)
            except Exception as _ai_err:
                print(f"[AI] ai_director_cb lỗi: {_ai_err} — dùng mặc định", flush=True)
                translations, ai_cfg = None, {}
            # Áp cấu hình AI lên biến cục bộ (fail-open: field thiếu → giữ mặc định)
            if ai_cfg:
                from app.ai_director import apply_user_voice_locks
                ai_cfg = apply_user_voice_locks(ai_cfg, user_clone=clone_voice)
                if ai_cfg.get("tts_engine"):
                    tts_engine = ai_cfg["tts_engine"]
                if ai_cfg.get("voice") is not None:
                    voice = ai_cfg["voice"]
                if "clone_voice" in ai_cfg:
                    clone_voice = bool(ai_cfg["clone_voice"])
                if "emphasis_strength" in ai_cfg:
                    emphasis_strength = float(ai_cfg["emphasis_strength"])
                if "max_tempo" in ai_cfg:
                    _effective_max_tempo = float(ai_cfg["max_tempo"])
                if "content_mode" in ai_cfg:
                    content_mode = ai_cfg["content_mode"]
                if "prosody" in ai_cfg:
                    prosody_overrides = ai_cfg["prosody"]
                reasoning = ai_cfg.get("reasoning", "")
                if reasoning:
                    await emit("translating", 57, f"🤖 AI chọn: {reasoning}")
            # Nếu AI không trả về translations → fallback Google Translate
            if not translations:
                auto_translate = True
                translations = []
        else:
            # ─── Manual translation pause ───
            if translations is None:
                await emit(
                    "awaiting_translation",
                    55,
                    "Chờ bản dịch tiếng Việt...",
                    {
                        "segment_total": len(segments),
                        "segments": [{"idx": i + 1, "text": s["text"]} for i, s in enumerate(segments)],
                        "temp_audio": temp_audio,
                    },
                )
                if wait_translation_cb:
                    translations = await wait_translation_cb()

                if not translations:
                    return False  # Missing translation

            # Detect auto-translate mode: sentinel value [] or explicit flag.
            if translations == [] or translations == ["__auto__"]:
                auto_translate = True
                translations = []

        _mark("translated")

        # Punctuation-completeness realign — only for segments dub_video built
        # itself (segments_prepack is None when the caller already passed
        # segments= and ran this itself before calling dub_video). Skipped in
        # auto_translate mode: that path streams translation+TTS per-segment
        # (see synthesize_tts_parallel) and has its own bounded lookahead-
        # borrow mechanism instead, since there's no full translations list
        # yet at this point to hand to realign_segments_by_punctuation.
        if (
            segments_prepack is not None
            and not auto_translate
            and translations
            and is_batch_punct_realign_enabled()
        ):
            segments, translations = realign_segments_by_punctuation(
                segments, translations, segments_prepack=segments_prepack
            )
            if job is not None:
                job.transcript_en = segments
                job.transcript_vi = translations
                job.segments_raw = segments

        # ─── Stage 3: TTS (parallel) ───
        sound = AudioSegment.from_wav(temp_audio)
        _timer.video_duration_s = len(sound) / 1000.0
        dubbed_audio = AudioSegment.silent(duration=len(sound), frame_rate=DUBBED_SAMPLE_RATE)

        # Job-scoped single voice; stays None in clone mode and on the
        # pre-synthesized path so the retake call below is always well-defined.
        single_voice_name: Optional[str] = None
        # Computed unconditionally (not just in the else branch below) so the
        # _retake_weak_cues call after this if/else always has it defined,
        # including on the pre-synthesized-results path.
        video_id = _extract_video_id(video_path, job)
        if pre_synthesized_results is not None:
            await emit("translating", 85, "Sử dụng giọng nói đã tổng hợp sẵn...")
            results = pre_synthesized_results
        else:
            # Áp giọng: clone (cần audio) ưu tiên trên preset.
            if clone_voice and tts_engine == "vieneu":
                await loop.run_in_executor(None, _warm_thread.join)
                ref_path = await loop.run_in_executor(
                    None, prepare_clone_reference, temp_audio, segments, work_dir
                )
                if ref_path:
                    await loop.run_in_executor(None, set_clone_voice, ref_path)
            elif voice and tts_engine == "vieneu":
                await loop.run_in_executor(None, _warm_thread.join)

            # If multi-voice cast is active and we don't have a performance plan yet, run the casting pipeline
            if performance_plan is None and content_mode == "drama" and job and getattr(job, "multi_voice_cast", False):
                from app.main import run_casting_pipeline
                performance_plan = await run_casting_pipeline(job, segments, translations)

            # Prosody matching: âm VI bám cường độ + nhịp của âm EN gốc (bỏ qua cao độ).
            prosody_cfg = prosody.ProsodyConfig.from_env()
            if emphasis_strength is not None:
                prosody_cfg = dataclasses.replace(prosody_cfg, emphasis_strength=float(emphasis_strength))
            if prosody_overrides:
                _safe_overrides = {
                    k: v for k, v in prosody_overrides.items()
                    if hasattr(prosody_cfg, k)
                }
                if _safe_overrides:
                    prosody_cfg = dataclasses.replace(prosody_cfg, **_safe_overrides)
            prosody_ctx = prosody.build_context(temp_audio, segments, prosody_cfg)
            await emit("translating", 56, "Đang tổng hợp giọng nói song song...")
            _auto_translations: list = []
            single_voice_name = _job_scoped_voice_name(
                voice, tts_engine, performance_plan, clone_voice
            )
            performance_plan = _maybe_build_single_voice_plan(
                performance_plan, content_mode, prosody_ctx, segments, single_voice_name
            )

            # Ensure all segments have their idx key set
            for i, seg in enumerate(segments):
                seg.setdefault("idx", i)

            # Precompute/smooth loudness gains to ensure continuity
            if prosody_ctx:
                from app.prosody import precompute_segment_gains
                precompute_segment_gains(prosody_ctx, segments, performance_plan)

            _active_subs = getattr(job, "active_subprocesses", None)
            results = await synthesize_tts_parallel(
                segments, translations, ffmpeg_exe, work_dir,
                progress_callback=progress_callback,
                engine=tts_engine,
                auto_translate=auto_translate,
                prosody_ctx=prosody_ctx,
                max_tempo=_effective_max_tempo,
                performance_plan=performance_plan,
                translations_out=_auto_translations if auto_translate else None,
                voice_name=single_voice_name,
                video_id=video_id,
                active_subprocesses=_active_subs,
            )
            if auto_translate and _auto_translations:
                translations = _auto_translations
 
            # ─── Fit loop: dịch lại + re-TTS các câu nén quá trần (≤2 vòng) ───
            # Cần biết bản dịch cuối (không chạy ở chế độ auto_translate vì TTS
            # tự dịch streaming, không có list cố định để sửa).
            if refine_cb is not None and not auto_translate and translations:
                default_rounds = 3 if is_cinematic_quality_enabled() else 2
                max_rounds = int(os.environ.get("TTS_FIT_ROUNDS", str(default_rounds)))
                results = await _refine_fit_loop(
                    results, segments, translations,
                    refine_cb=refine_cb,
                    ffmpeg_exe=ffmpeg_exe, work_dir=work_dir,
                    progress_callback=progress_callback,
                    engine=tts_engine, prosody_ctx=prosody_ctx,
                    max_tempo=_effective_max_tempo,
                    performance_plan=performance_plan,
                    voice_name=single_voice_name,
                    max_rounds=max_rounds,
                    video_id=video_id,
                    active_subprocesses=_active_subs,
                )

        # ─── Phase 3: MultiTake — retake các cue điểm naturalness thấp ───
        results = await _retake_weak_cues(
            results, segments, translations,
            ffmpeg_exe=ffmpeg_exe, work_dir=work_dir,
            engine=tts_engine,
            prosody_ctx=prosody_ctx,
            max_tempo=_effective_max_tempo,
            performance_plan=performance_plan,
            voice_name=single_voice_name,
            video_id=video_id,
            active_subprocesses=getattr(job, "active_subprocesses", None),
        )
        # Feed per-cue TTS synth timing into the StageTimer (latency audit —
        # gives p50/p95 per-line synth cost alongside the coarse stage marks).
        # `results` is positionally indexed by segment (out[i] = res in
        # synthesize_tts_parallel), so enumerate() gives the true cue index.
        for _idx, _r in enumerate(results):
            if _r and len(_r) > 4 and isinstance(_r[4], dict) and "synth_ms" in _r[4]:
                _timer.add_synth_ms(_idx, _r[4]["synth_ms"])
        _mark("tts_done")
        if work_dir:
            quality_meta = _quality_event_meta_for_emit(work_dir, content_mode)
            if quality_meta:
                fallback_n = quality_meta.get("tts_fallback_count") or 0
                failed_n = quality_meta.get("tts_cue_failed_count") or 0
                if fallback_n or failed_n:
                    # Loud warning: the single-voice invariant was compromised
                    # (edge_tts voice swap) or a cue was dropped entirely.
                    quality_msg = (
                        f"⚠️ CẢNH BÁO GIỌNG NÓI: {fallback_n} câu đổi sang giọng edge_tts "
                        f"(khác giọng narrator), {failed_n} câu bỏ qua hoàn toàn — "
                        f"xem tts_quality_events.jsonl."
                    )
                elif quality_meta.get("tts_quality_event_count"):
                    quality_msg = "TTS quality events recorded."
                else:
                    quality_msg = "TTS quality summary ready."
                await emit("dubbing", 86, quality_msg, quality_meta)

        # ─── QC + artifact điện ảnh (chỉ chế độ drama; fail-open) ───
        # Lớp quan sát thuần: dựng EpisodePlan, chấm QC, lưu artifact dưới work_dir.
        # KHÔNG đổi audio/video render; lỗi gì cũng nuốt để không phá pipeline.
        if content_mode == "drama" and work_dir:
            try:
                from app import qc as _qc
                _trans_for_qc = translations if translations else None
                _summary = _qc.build_and_save_qc(work_dir, segments, _trans_for_qc, results)
                await emit(
                    "dubbing", 86,
                    f"🎬 QC drama: {_summary['blocking']} chặn / "
                    f"{_summary['warning']} cảnh báo / {_summary['info']} info "
                    f"(xem artifacts/qc.json)",
                )
            except Exception as _qc_err:
                print(f"[QC] bỏ qua (lỗi không nghiêm trọng): {_qc_err}", flush=True)

        # ─── Stage 4: Overlay (anti-drift) ───
        await emit("dubbing", 86, "Đang ghép âm thanh tiếng Việt vào timeline...")
        await emit(
            "translating",
            85,
            "Hoan tat xu ly phan doan.",
            {"segment_done": len(results), "segment_total": len(segments)},
        )

        # Pack index `i` into each valid result item so we can update segment timestamps later
        valid_results = []
        for i, res in enumerate(results):
            if res and res[2] and os.path.exists(res[2]):
                valid_results.append((res[0], res[1], res[2], res[3] if len(res) > 3 else 0.0, res[4] if len(res) > 4 else None, i))
        valid_results.sort(key=lambda x: x[0])

        dubbed_audio, count, overlap_shifts, placements = overlay_segments(dubbed_audio, valid_results)

        # Detect tail overflow: TTS at end of video extended past original duration.
        _video_dur_ms = len(sound)
        _tail_overflow_ms = max(0, len(dubbed_audio) - _video_dur_ms)
        if _tail_overflow_ms > 0:
            print(f"[INFO] Speech tràn {_tail_overflow_ms}ms qua cuối video — sẽ mở rộng video bằng freeze frame.", flush=True)

        # Snapshot ORIGINAL English cue starts BEFORE mutating segments below.
        # The mutation overwrites segments[idx]["start"] with the actual audio
        # placement; without this snapshot the sync-offset metric would compare a
        # value against itself and read 0 forever (it cannot measure dub drift).
        orig_start_ms_by_idx = {i: int(seg.get("start", 0.0) * 1000) for i, seg in enumerate(segments)}

        # Update segment timestamps with the actual audio timestamps
        for placement in placements:
            idx = placement["idx"]
            if idx is not None and idx < len(segments):
                segments[idx]["start"] = placement["start_ms"] / 1000.0
                segments[idx]["end"] = placement["end_ms"] / 1000.0

        # Build and save cue_timeline artifact (fail-open)
        if work_dir:
            try:
                cue_timeline = []
                placements_by_idx = {p["idx"]: p for p in placements if p["idx"] is not None}
                for i, seg in enumerate(segments):
                    text_en = seg.get("text", "")
                    text_vi = translations[i] if translations and i < len(translations) else ""
                    is_non_speech = False
                    clean_en = text_en.strip()
                    if (clean_en.startswith("[") and clean_en.endswith("]")) or (clean_en.startswith("(") and clean_en.endswith(")")):
                        is_non_speech = True
                    
                    p = placements_by_idx.get(i)
                    res = results[i] if results and i < len(results) else None
                    fit = res[4] if res and len(res) > 4 else None
                    
                    if p:
                        actual_audio_start_ms = p["start_ms"]
                        actual_audio_end_ms = p["end_ms"]
                        wav_dur_ms = p["end_ms"] - p["start_ms"]
                        shift_reason = p.get("shift_reason", "")
                    else:
                        actual_audio_start_ms = None
                        actual_audio_end_ms = None
                        wav_dur_ms = None
                        shift_reason = "skipped" if is_non_speech else "failed"

                    required_tempo = fit.get("required_tempo", 1.0) if fit else 1.0
                    applied_tempo = fit.get("applied_tempo", 1.0) if fit else 1.0
                    exceeded_cap = fit.get("exceeded_cap", False) if fit else False
                    
                    cue_timeline.append({
                        "idx": i,
                        "text_en": text_en,
                        "text_vi": text_vi,
                        "segment_start_ms": orig_start_ms_by_idx.get(i, int(seg.get("start", 0.0) * 1000)),
                        "actual_audio_start_ms": actual_audio_start_ms,
                        "actual_audio_end_ms": actual_audio_end_ms,
                        "wav_dur_ms": wav_dur_ms,
                        "required_tempo": required_tempo,
                        "applied_tempo": applied_tempo,
                        "exceeded_cap": exceeded_cap,
                        "shift_reason": shift_reason,
                        "is_non_speech": is_non_speech
                    })
                from app.artifacts import save_artifact
                save_artifact(work_dir, "cue_timeline", cue_timeline)
            except Exception as _timeline_err:
                print(f"[WARN] Không lưu được cue_timeline: {_timeline_err}", flush=True)

        await emit("dubbing", 90, f"Đã ghép {count} phân đoạn. Dịch chuyển {overlap_shifts} đoạn tránh chồng chéo.")

        dubbed_audio.export(temp_dubbed, format="wav")
        _mark("overlay_done")

        # ─── Stage 5: Merge audio + video (sidechain ducking) ───
        await emit("merging", 92, "Đang ghép âm thanh tiếng Việt và nhạc nền vào video (sidechain ducking ~45%)...")

        if _tail_overflow_ms > 0:
            # Overflow path (3-step, no full re-encode):
            # 1. Normal merge at original video duration (fast, stream-copy).
            # 2. Create a short tail clip (freeze frame + overflow audio).
            # 3. Concat merged + tail with -c copy.
            _overflow_s = _tail_overflow_ms / 1000.0
            _video_dur_s = _video_dur_ms / 1000.0

            _temp_merged = output_path + ".merged_main.mp4"
            _temp_overflow_audio = output_path + ".overflow_audio.wav"
            _temp_last_frame = output_path + ".last_frame.jpg"
            _temp_tail = output_path + ".tail.mp4"
            _temp_concat_list = output_path + ".concat_list.txt"

            # Step 1: normal merge at original video duration (fast, stream-copy)
            cmd_main = [
                ffmpeg_exe, "-i", video_path, "-i", temp_dubbed,
                "-filter_complex", SIDECHAIN_FILTER,
                "-map", "0:v", "-map", "[a]",
                "-c:v", "copy", "-y", _temp_merged,
            ]
            await loop.run_in_executor(None, lambda: run_subprocess_tracked(
                cmd_main, active_subprocesses=_active_subs,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            ))

            # Step 2a: export overflow audio slice from dubbed track
            overflow_audio_seg = AudioSegment.from_file(temp_dubbed)[_video_dur_ms:]
            overflow_audio_seg.export(_temp_overflow_audio, format="wav")

            # Step 2b: extract last video frame, then create freeze-frame tail clip
            await loop.run_in_executor(None, lambda: run_subprocess_tracked(
                [ffmpeg_exe, "-sseof", "-1", "-i", video_path, "-vframes", "1", "-y", _temp_last_frame],
                active_subprocesses=_active_subs,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            ))
            cmd_tail = [
                ffmpeg_exe,
                "-loop", "1", "-framerate", "30", "-i", _temp_last_frame,
                "-i", _temp_overflow_audio,
                "-c:v", "libx264", "-crf", "18", "-preset", "ultrafast",
                "-c:a", "aac", "-b:a", "128k",
                "-t", f"{_overflow_s:.3f}",
                "-map", "0:v", "-map", "1:a",
                "-y", _temp_tail,
            ]
            await loop.run_in_executor(None, lambda: run_subprocess_tracked(
                cmd_tail, active_subprocesses=_active_subs,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            ))

            # Step 3: concat main + tail
            with open(_temp_concat_list, "w") as _f:
                _f.write(f"file '{_temp_merged.replace(os.sep, '/')}'\n")
                _f.write(f"file '{_temp_tail.replace(os.sep, '/')}'\n")
            cmd_concat = [
                ffmpeg_exe, "-f", "concat", "-safe", "0",
                "-i", _temp_concat_list,
                "-c", "copy", "-y", output_path,
            ]
            await loop.run_in_executor(None, lambda: run_subprocess_tracked(
                cmd_concat, active_subprocesses=_active_subs,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            ))

            # Cleanup temp files
            for _tf in [_temp_merged, _temp_overflow_audio, _temp_last_frame, _temp_tail, _temp_concat_list]:
                try:
                    os.remove(_tf)
                except Exception:
                    pass
        else:
            # Fast path: no overflow, stream-copy video unchanged.
            cmd_merge = [
                ffmpeg_exe, "-i", video_path, "-i", temp_dubbed,
                "-filter_complex", SIDECHAIN_FILTER,
                "-map", "0:v", "-map", "[a]",
                "-c:v", "copy",
                "-y", output_path,
            ]
            await loop.run_in_executor(
                None, lambda: run_subprocess_tracked(
                    cmd_merge, active_subprocesses=_active_subs,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            )
        _mark("merged")

        # Keep the dialogue stems when the quality harness needs them. The harness
        # reads run_dir/temp_original_audio.wav + temp_vietnamese_audio.wav; deleting
        # them here is exactly why loudness/clipping/consistency went unmeasurable.
        # Default-on for drama/cinematic quality; opt-in elsewhere via QUALITY_KEEP_STEMS=1.
        _keep_stems = (
            os.environ.get("QUALITY_KEEP_STEMS", "").strip() == "1"
            or _should_run_quality_metrics(content_mode)
        )
        for f in ([] if _keep_stems else [temp_audio, temp_dubbed]):
            if os.path.exists(f):
                try:
                    os.remove(f)
                except Exception:
                    pass

        if os.path.exists(output_path):
            if work_dir and _should_run_quality_metrics(content_mode):
                try:
                    from app.quality_metrics import run_all_quality_metrics
                    quality_report = await loop.run_in_executor(
                        None,
                        lambda: run_all_quality_metrics(
                            work_dir,
                            ffmpeg_exe=ffmpeg_exe,
                            whisper_model=whisper_model,
                            run_wer=False,
                        ),
                    )
                    await emit(
                        "merging",
                        96,
                        "Quality metrics ready.",
                        {"quality_metrics": quality_report},
                    )
                except Exception as _qm_err:
                    print(f"[QUALITY] metrics skipped: {_qm_err}", flush=True)

            # Xuất phụ đề song ngữ EN+VI cạnh video output
            srt_path = output_path.rsplit(".", 1)[0] + ".srt"
            try:
                # translations đã được cập nhật từ _auto_translations sau auto-translate TTS
                _final_trans = translations if translations else []
                write_bilingual_srt(srt_path, segments, _final_trans)
            except Exception as _e:
                print(f"[WARN] write_bilingual_srt: {_e}", flush=True)
                srt_path = None

            # ─── Subtitle effects (file_only / burn_in) ───────────────────────
            _sub_meta: dict = {}
            if subtitle_options is not None:
                try:
                    from app.subtitle_renderer import generate_subtitle_artifacts
                    _final_trans_sub = translations if translations else []
                    _sub_result = await loop.run_in_executor(
                        None,
                        lambda: generate_subtitle_artifacts(
                            segments=segments,
                            translations=_final_trans_sub,
                            options=subtitle_options,
                            work_dir=work_dir,
                            video_path=video_path,
                            output_video=output_path,
                            ffmpeg_exe=ffmpeg_exe,
                        ),
                    )
                    if _sub_result.get("ass_path"):
                        _sub_meta["ass_file"] = os.path.basename(_sub_result["ass_path"])
                    if _sub_result.get("styled_video_path") and os.path.exists(
                        _sub_result["styled_video_path"]
                    ):
                        _sub_meta["styled_video_file"] = os.path.basename(
                            _sub_result["styled_video_path"]
                        )
                    if _sub_result.get("error"):
                        _sub_meta["subtitle_error"] = _sub_result["error"]
                    await emit(
                        "rendering_subtitles", 97,
                        "Xuất phụ đề styled... " + (_sub_result.get("error") or "OK"),
                        _sub_meta,
                    )
                except Exception as _sub_err:
                    print(f"[SUBTITLE] Lỗi tạo phụ đề (bỏ qua): {_sub_err}", flush=True)

            # ─── Video bài trình bày (slide đồng bộ theo cue) ──────────────────
            _present_meta: dict = {}
            if create_presentation:
                try:
                    from app.presentation import generate_presentation
                    await emit(
                        "rendering_presentation", 98,
                        "Đang tạo video bài trình bày (slide đồng bộ theo phụ đề)...",
                    )
                    _pr = await generate_presentation(
                        segments=segments,
                        translations=_final_trans,
                        output_video=output_path,
                        work_dir=work_dir,
                        ffmpeg_exe=ffmpeg_exe,
                        active_subprocesses=getattr(job, "active_subprocesses", None),
                    )
                    if _pr.get("presentation_file"):
                        _present_meta["presentation_file"] = _pr["presentation_file"]
                        _present_meta["presentation_plan_file"] = _pr.get("presentation_plan_file")
                        await emit(
                            "rendering_presentation", 99,
                            f"Đã tạo video bài trình bày: {_pr['presentation_file']}",
                            _present_meta,
                        )
                    elif _pr.get("error"):
                        _present_meta["presentation_error"] = _pr["error"]
                        await emit(
                            "rendering_presentation", 99,
                            f"Bỏ qua video bài trình bày: {_pr['error']}",
                            _present_meta,
                        )
                except Exception as _pr_err:
                    print(f"[PRESENT] Lỗi tạo video bài trình bày (bỏ qua): {_pr_err}", flush=True)

            await emit(
                "done", 100,
                f"Hoàn thành! Video: {os.path.basename(output_path)}",
                {
                    "srt_file": os.path.basename(srt_path) if srt_path else None,
                    **_sub_meta,
                    **_present_meta,
                },
            )
            # Persist stage timings before cleanup wipes work_dir.
            try:
                _timer.persist(work_dir)
            except Exception as _tm_err:
                print(f"[TIMING] persist skipped: {_tm_err}", flush=True)
            if _owns_work_dir:
                cleanup_run_dir(work_dir)
            return True
        else:
            await emit("error", 95, "Ghép video thất bại.")
            if _owns_work_dir:
                print(f"[WARN] Giữ lại run directory để debug: {work_dir}", flush=True)
            return False

    except Exception as e:
        import traceback
        tb = traceback.format_exc()
        try:
            with open(os.path.join(work_dir, "dub_error.log"), "w", encoding="utf-8") as f:
                f.write(tb)
        except Exception:
            pass
        print(("[DUB ERROR] " + tb).encode("ascii", "replace").decode("ascii"), flush=True)
        await emit("error", 0, f"Lỗi không mong đợi: {str(e) or repr(e)}")
        if _owns_work_dir:
            print(f"[WARN] Giữ lại run directory để debug: {work_dir}", flush=True)
        return False
