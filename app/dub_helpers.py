"""
Shared helpers for the Vietnamese dubbing pipeline.

Extracted from dub_video.py (CLI) and app/dubbing.py (web) so both
front-ends stay in sync without duplicating logic.
"""

import asyncio
import json
import multiprocessing as mp
import os
import re
import subprocess
import threading
import time
from concurrent.futures import BrokenExecutor, ProcessPoolExecutor, ThreadPoolExecutor
from typing import Any, Optional, Tuple

try:
    import torch
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
except Exception:
    pass

from pydub import AudioSegment
from pydub.silence import detect_nonsilent

from . import prosody

# Ensure workspace root is in PATH so pydub and whisper can find ffmpeg.exe
_app_dir = os.path.dirname(os.path.abspath(__file__))
_workspace_dir = os.path.dirname(_app_dir)
_ffmpeg_exe = os.path.join(_workspace_dir, "ffmpeg.exe")
_ffprobe_exe = os.path.join(_workspace_dir, "ffprobe.exe")
if os.path.exists(_ffmpeg_exe):
    _current_path = os.environ.get("PATH", "")
    if _workspace_dir not in _current_path.split(os.pathsep):
        os.environ["PATH"] = _workspace_dir + os.pathsep + _current_path
    AudioSegment.converter = _ffmpeg_exe
if os.path.exists(_ffprobe_exe):
    AudioSegment.ffprobe = _ffprobe_exe

DOWNLOADS_DIR = os.path.join(_workspace_dir, "downloads")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Max time-stretch applied to Vietnamese TTS so it fits the English slot.
MAX_TEMPO = 1.5

# Sample rate for the dubbed audio track. VieNeu outputs 48 kHz; we use
# 24 kHz as a good compromise between quality and file size.
DUBBED_SAMPLE_RATE = 24000

QUALITY_PROFILE_BALANCED = "balanced"
QUALITY_PROFILE_CINEMATIC = "cinematic"


def run_subprocess_tracked(
    cmd: list, *, active_subprocesses: Optional[list] = None, **popen_kwargs
) -> subprocess.CompletedProcess:
    """`subprocess.run()`-compatible wrapper that registers the live `Popen`
    handle in *active_subprocesses* (typically `job.active_subprocesses`) so
    an external caller (the `/cancel` endpoint, or `run_job`'s
    `CancelledError` handler) can `.kill()` it — `subprocess.run()` itself
    never exposes a handle the caller could reach in and kill once started.

    Deliberately Popen-based, not `asyncio.create_subprocess_exec` — this
    project already hit `NotImplementedError` from that API under Windows'
    SelectorEventLoop for the yt-dlp download (see `app/downloader.py`'s
    `_run_ytdlp`), so callers here stay on the same proven, blocking
    Popen+communicate() approach; call this via `run_in_executor` from async
    code exactly like the `subprocess.run()` calls it replaces.
    """
    proc = subprocess.Popen(cmd, **popen_kwargs)
    if active_subprocesses is not None:
        active_subprocesses.append(proc)
    try:
        stdout, stderr = proc.communicate()
        return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)
    finally:
        if active_subprocesses is not None and proc in active_subprocesses:
            active_subprocesses.remove(proc)


def tts_quality_profile() -> str:
    profile = os.environ.get("TTS_QUALITY_PROFILE", QUALITY_PROFILE_BALANCED).strip().lower()
    if profile in {QUALITY_PROFILE_BALANCED, QUALITY_PROFILE_CINEMATIC}:
        return profile
    return QUALITY_PROFILE_BALANCED


def is_cinematic_quality_enabled() -> bool:
    return tts_quality_profile() == QUALITY_PROFILE_CINEMATIC


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _env_switch(name: str) -> Optional[bool]:
    """Tri-state env read: True/False if explicitly set, None if unset."""
    value = os.environ.get(name, "").strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    return None


def single_voice_lock_enabled() -> bool:
    """Single-voice invariant lock: 1 video = đúng 1 giọng narrator.

    When enabled, ``synthesize_and_fit`` exhausts an extended same-voice
    retry ladder (text repair → split-cue → pool recycle) before permitting
    edge_tts as an absolute last resort — never as the first fallback rung.
    Explicit ``SINGLE_VOICE_LOCK`` always wins; otherwise auto-on with the
    cinematic quality profile.
    """
    configured = _env_switch("SINGLE_VOICE_LOCK")
    if configured is not None:
        return configured
    return is_cinematic_quality_enabled()


def tts_dynamics_enabled() -> bool:
    """Single-voice performance-lite (Phase 2): derive per-cue intensity/
    emotion from the ORIGINAL audio's loudness+pitch and feed it into the
    SAME voice's temperature/prosody strength — never changes voice_name.
    Explicit ``TTS_DYNAMICS`` always wins; otherwise auto-on with cinematic.
    """
    configured = _env_switch("TTS_DYNAMICS")
    if configured is not None:
        return configured
    return is_cinematic_quality_enabled()


def tts_dynamics_expressive_enabled() -> bool:
    """Whether the lite dynamics plan may use the "expressive" checkpoint
    token for high-intensity cues. Off by default even under cinematic —
    the VieNeu emotion checkpoint's "expressive" token is a binary switch
    (see app/dub_helpers.py's engine.infer emotion= kwarg) whose timbre
    stability must be A/B-verified before enabling broadly."""
    return _env_flag("TTS_DYNAMICS_EXPRESSIVE")


def _memory_status_gb() -> dict[str, float]:
    try:
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MEMORYSTATUSEX()
        status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            gb = float(1024 ** 3)
            return {
                "total_physical": status.ullTotalPhys / gb,
                "available_physical": status.ullAvailPhys / gb,
                "available_page_file": status.ullAvailPageFile / gb,
            }
    except Exception:
        pass

    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        return {"total_physical": (pages * page_size) / float(1024 ** 3)}
    except (AttributeError, ValueError, OSError):
        return {}


def _total_memory_gb() -> Optional[float]:
    return _memory_status_gb().get("total_physical")


def _memory_headroom_gb() -> Optional[float]:
    status = _memory_status_gb()
    headroom = [
        status[key]
        for key in ("available_physical", "available_page_file")
        if status.get(key) is not None and status[key] > 0
    ]
    return min(headroom) if headroom else None

# ---------------------------------------------------------------------------
# Silence trimming
# ---------------------------------------------------------------------------

def trim_silence(
    sound: AudioSegment,
    silence_thresh: int = -40,
    chunk_size: int = 10,
    padding_ms: int = 50,
) -> AudioSegment:
    """Trim leading/trailing silence from an AudioSegment, keeping a small buffer."""
    nonsilent = detect_nonsilent(sound, min_silence_len=chunk_size, silence_thresh=silence_thresh)
    if not nonsilent:
        return sound  # All silence, return as-is
    start = max(0, nonsilent[0][0] - padding_ms)
    end = min(len(sound), nonsilent[-1][1] + padding_ms)
    return sound[start:end]


# ---------------------------------------------------------------------------
# Word-level segment building
# ---------------------------------------------------------------------------

# Characters that suggest a sentence boundary.
_SENTENCE_END_RE = re.compile(r"[.!?]$")

def build_segments_from_words(
    whisper_result: dict,
    max_pause_ms: float = 750.0,
    max_segment_ms: float = 10_000.0,
    min_segment_ms: float = 300.0,
) -> list[dict]:
    """Build segments by splitting at natural pauses in word-level timestamps.

    Instead of relying on Whisper's default chunking (which is erratic on
    ``tiny``/``small``), this function uses ``word_timestamps=True`` output
    to place breaks where the speaker actually pauses or at punctuation
    boundaries.

    Returns a list of ``{"start": float, "end": float, "text": str}`` dicts
    compatible with the downstream pipeline.
    """
    # Collect all words across all Whisper segments.
    words: list[dict] = []
    for seg in whisper_result.get("segments", []):
        for w in seg.get("words", []):
            text = (w.get("word") or "").strip()
            if text:
                words.append({"start": float(w["start"]), "end": float(w["end"]), "word": text})

    if not words:
        # Fallback: no word-level data → return raw segments as-is.
        return _fallback_segments(whisper_result)

    segments: list[dict] = []
    cur_words: list[dict] = []

    def _flush():
        if not cur_words:
            return
        text = " ".join(w["word"] for w in cur_words)
        segments.append({
            "start": cur_words[0]["start"],
            "end": cur_words[-1]["end"],
            "text": text,
        })

    for i, w in enumerate(words):
        cur_words.append(w)
        cur_dur_ms = (w["end"] - cur_words[0]["start"]) * 1000.0

        # Decide whether to break after this word.
        should_break = False

        # 1. Hard break: segment too long.
        if cur_dur_ms >= max_segment_ms:
            should_break = True

        # 2. Natural pause: gap to the *next* word exceeds threshold.
        if not should_break and i + 1 < len(words):
            gap_ms = (words[i + 1]["start"] - w["end"]) * 1000.0
            if gap_ms >= max_pause_ms:
                should_break = True

        # 3. Sentence-ending punctuation (only if segment is long enough).
        if not should_break and cur_dur_ms >= min_segment_ms:
            if _SENTENCE_END_RE.search(w["word"]):
                should_break = True

        # 4. Last word → always flush.
        if i + 1 == len(words):
            should_break = True

        if should_break:
            _flush()
            cur_words = []

    return segments


def _fallback_segments(whisper_result: dict) -> list[dict]:
    """Return raw Whisper segments when word-level data is unavailable."""
    out = []
    for seg in whisper_result.get("segments", []):
        text = (seg.get("text") or "").strip()
        if text:
            out.append({"start": float(seg["start"]), "end": float(seg["end"]), "text": text})
    return out


_SPLIT_PUNCT_RE = re.compile(r"[,;:—–\-]\s+|\.\s+|!\s+|\?\s+")


def split_long_segments(segments: list[dict], max_ms: int = 12_000) -> list[dict]:
    """Split segments longer than *max_ms* at punctuation boundaries.

    Time is distributed proportionally to character count so the TTS+stretch
    pipeline doesn't have to compress extremely long segments at MAX_TEMPO.
    Segments already within budget pass through unchanged.
    """
    out: list[dict] = []
    for seg in segments:
        dur_ms = (seg["end"] - seg["start"]) * 1000.0
        if dur_ms <= max_ms:
            out.append(seg)
            continue

        text = seg["text"].strip()
        # Find split points at punctuation followed by whitespace.
        splits: list[int] = [m.end() for m in _SPLIT_PUNCT_RE.finditer(text)]
        if not splits:
            out.append(seg)
            continue

        # Choose a split point near the middle to balance the two halves.
        mid = len(text) // 2
        best = min(splits, key=lambda p: abs(p - mid))

        parts = [text[:best].strip(), text[best:].strip()]
        parts = [p for p in parts if p]
        if len(parts) < 2:
            out.append(seg)
            continue

        total_chars = sum(len(p) for p in parts)
        t = seg["start"]
        total_dur = seg["end"] - seg["start"]
        for part in parts:
            frac = len(part) / total_chars if total_chars else 1 / len(parts)
            end_t = t + total_dur * frac
            sub = {"start": t, "end": end_t, "text": part}
            # Recurse in case the sub-segment is still too long.
            out.extend(split_long_segments([sub], max_ms))
            t = end_t

    return out


def merge_short_segments(
    segments: list[dict],
    min_words: int = 6,
    max_combined_ms: float = 11_500.0,
) -> list[dict]:
    """Gộp segment < min_words từ vào segment kế tiếp để TTS có context đủ dài.

    Tránh sinh ra các câu ngắn được tổng hợp TTS như câu độc lập với prosodic
    arc riêng (lên đầu câu / xuống cuối câu) — nguồn gốc của cảm giác rời rạc
    khi nghe bản lồng tiếng.
    """
    if not segments:
        return segments

    def is_non_speech(t: str) -> bool:
        clean = t.strip()
        if not clean:
            return True
        return (clean.startswith("[") and clean.endswith("]")) or (clean.startswith("(") and clean.endswith(")"))

    result: list[dict] = []
    i = 0
    while i < len(segments):
        seg = dict(segments[i])
        # If this segment is non-speech, don't merge it into anything
        if is_non_speech(seg["text"]):
            result.append(seg)
            i += 1
            continue

        while (
            i + 1 < len(segments)
            and not is_non_speech(seg["text"])
            and not is_non_speech(segments[i + 1]["text"])
            and len(seg["text"].split()) < min_words
            and (segments[i + 1]["end"] - seg["start"]) * 1000.0 < max_combined_ms
        ):
            nxt = segments[i + 1]
            seg["text"] = seg["text"].rstrip() + " " + nxt["text"].lstrip()
            seg["end"] = nxt["end"]
            i += 1
        result.append(seg)
        i += 1
    return result


# Broader than _SENTENCE_END_RE (which build_segments_from_words uses on a
# single trailing word): pack_segments judges the whole accumulated cue
# text, so it also needs to treat a sentence-final mark followed by a
# closing quote/paren/bracket ("."/."/.") as still "sentence complete" —
# that trailing character would otherwise defeat a bare `[.!?]$` check even
# though the sentence itself is finished. ASCII "..." already matches via
# its trailing "."; the unicode ellipsis char "…" does not, so it's added
# explicitly. Deliberately separate from _SENTENCE_END_RE (not reused/
# broadened) so this doesn't change build_segments_from_words' unrelated
# per-word break decisions.
_SENTENCE_COMPLETE_RE = re.compile(r"(?:…|[.!?])[\"'’”)\]}]*$")


def _ends_sentence(text: str) -> bool:
    """True when *text* appears to end at a complete sentence/thought."""
    return bool(_SENTENCE_COMPLETE_RE.search(text.rstrip()))


def pack_segments(
    segments: list[dict],
    max_combined_ms: float = 12_000.0,
    max_gap_ms: float = 900.0,
    max_chars: int = 240,
    always_attach_packed_from: bool = False,
    grace_combined_ms: Optional[float] = None,
    grace_chars: Optional[int] = None,
) -> list[dict]:
    """Merge adjacent same-flow captions into fewer, longer TTS cues.

    Latency lever: each VieNeu synth call pays a roughly-fixed per-call
    overhead regardless of cue length, so cutting cue COUNT (not just total
    audio duration) is one of the biggest levers on total TTS wall-clock —
    on a typical lecture-caption source this merges ~30% of cues away
    (e.g. 62 → 42 on the reference benchmark video). It is also
    quality-positive: fewer cue boundaries means fewer independent prosodic
    arcs / fade seams, the same direction as the naturalness "continuity"
    work.

    Two adjacent segments are merged only when ALL of:
      - the gap between them is small (``max_gap_ms``) — a real pause in the
        original speech is preserved, not bridged;
      - the combined cue still fits ``max_combined_ms`` (keeps VieNeu/ffmpeg
        per-call cost bounded, same spirit as ``split_long_segments``);
      - the combined text fits ``max_chars``.

    Grace extension: stopping exactly at ``max_combined_ms``/``max_chars``
    can cut a cue off mid-sentence — the next cue then starts an entirely
    independent TTS call with its own prosodic arc, while this cue's audio
    already trails off with sentence-final falling intonation, producing a
    jarring/choppy transition. When the accumulated text does NOT yet end
    at a sentence boundary but merging exactly ONE more segment would
    complete it, the merge is allowed to exceed the soft caps up to
    ``grace_combined_ms``/``grace_chars`` (default ``max_combined_ms * 1.2``
    / ``max_chars + 80``) to finish the thought. If even the grace budget
    can't fit it, falls back to the plain cap-cut behavior — there's no
    general fix for a single sentence that's simply too long without
    rewriting it. The gap check (``max_gap_ms``) is never relaxed by grace —
    a real pause in the original speech is always a hard stop.

    Non-speech bracketed segments (``[Music]``, ``[Laughter]``) are never
    merged into or out of — merging them into spoken text would garble the
    non-speech marker into the dubbed line.

    Merged segments carry a ``packed_from`` list of the ORIGINAL segment
    ``idx`` (or, if segments don't carry one yet, their position in
    *segments*) so downstream consumers (subtitle rendering, quiz timing)
    can still map a packed cue back to its source captions.
    """
    if not segments:
        return segments

    if grace_combined_ms is None:
        grace_combined_ms = max_combined_ms * 1.2
    if grace_chars is None:
        grace_chars = max_chars + 80

    def is_non_speech(t: str) -> bool:
        clean = t.strip()
        if not clean:
            return True
        return (clean.startswith("[") and clean.endswith("]")) or (clean.startswith("(") and clean.endswith(")"))

    result: list[dict] = []
    i = 0
    n = len(segments)
    while i < n:
        seg = dict(segments[i])
        packed_from = [seg.get("idx", i)]

        while (
            i + 1 < n
            and not is_non_speech(seg["text"])
            and not is_non_speech(segments[i + 1]["text"])
        ):
            nxt = segments[i + 1]
            gap_ms = (nxt["start"] - seg["end"]) * 1000.0
            combined_ms = (nxt["end"] - seg["start"]) * 1000.0
            combined_text = seg["text"].rstrip() + " " + nxt["text"].lstrip()

            if gap_ms > max_gap_ms:
                break  # real pause in the original speech — hard stop, grace never applies

            over_cap = combined_ms > max_combined_ms or len(combined_text) > max_chars
            if over_cap:
                # Stopping here would cut `seg` off mid-sentence. Allow ONE
                # look-ahead grace merge past the soft caps if doing so
                # completes the sentence and stays inside the grace ceiling.
                if (
                    not _ends_sentence(seg["text"])
                    and _ends_sentence(combined_text)
                    and combined_ms <= grace_combined_ms
                    and len(combined_text) <= grace_chars
                ):
                    seg["text"] = combined_text
                    seg["end"] = nxt["end"]
                    packed_from.append(nxt.get("idx", i + 1))
                    i += 1
                break

            seg["text"] = combined_text
            seg["end"] = nxt["end"]
            packed_from.append(nxt.get("idx", i + 1))
            i += 1

        if len(packed_from) > 1 or always_attach_packed_from:
            seg["packed_from"] = packed_from
        result.append(seg)
        i += 1
    return result


def is_segment_packing_enabled() -> bool:
    """SEGMENT_PACKING defaults ON — packing is quality-positive (fewer
    prosody seams) as well as a latency win, so it needs an explicit opt-out
    rather than an explicit opt-in."""
    return os.environ.get("SEGMENT_PACKING", "1").strip() != "0"


def is_lpt_scheduling_enabled() -> bool:
    """TTS_LPT defaults ON — Longest-Processing-Time-first ordering for the
    known-translations batch scheduler. Synth time is ~linear in text length,
    so starting the longest cues first shortens the tail of the whole batch
    (the last worker to finish gates when overlay/merge can start). Applies
    ONLY to batch mode (no scheduler_key): live-sync always passes a
    scheduler_key and must stay chronological, since a viewer plays cues in
    order."""
    return os.environ.get("TTS_LPT", "1").strip() != "0"


def maybe_pack_segments(segments: list[dict], **kwargs) -> list[dict]:
    """Apply :func:`pack_segments` when ``SEGMENT_PACKING`` is enabled (default)."""
    if not is_segment_packing_enabled():
        return segments
    return pack_segments(segments, **kwargs)


def is_live_sync_packing_enabled() -> bool:
    """LIVE_SYNC_PACKING defaults ON — separate from SEGMENT_PACKING (batch)
    so live-sync's UX tradeoff (merged captions display as one longer block)
    can be toggled independently. Packing live-sync cues shrinks tempo
    pressure per cue, which is the main lever against Vietnamese TTS
    overrunning its slot and colliding with the next cue."""
    return os.environ.get("LIVE_SYNC_PACKING", "1").strip() != "0"


def is_batch_punct_realign_enabled() -> bool:
    """PUNCT_REALIGN_BATCH defaults ON — gates `realign_segments_by_punctuation`
    for the batch pipeline. Deliberately a SEPARATE flag from SEGMENT_PACKING:
    that flag's docstring describes a narrower cue-count/latency tradeoff, and
    conflating the two would mean "disable packing to debug caption length"
    silently also disables the punctuation-completeness guarantee, which the
    user has ranked above latency (an incomplete thought at a cue's end is
    worse than a small timing drift)."""
    return os.environ.get("PUNCT_REALIGN_BATCH", "1").strip() != "0"


def is_live_sync_punct_realign_enabled() -> bool:
    """PUNCT_REALIGN_LIVE_SYNC defaults ON — separate from LIVE_SYNC_PACKING
    for the same reason PUNCT_REALIGN_BATCH is separate from SEGMENT_PACKING:
    lets packing (pre-translation, English-side cue merging) and punctuation
    realignment (post-translation, Vietnamese-side boundary correction) be
    toggled independently for live-sync."""
    return os.environ.get("PUNCT_REALIGN_LIVE_SYNC", "1").strip() != "0"


def is_streaming_punct_realign_enabled() -> bool:
    """PUNCT_REALIGN_STREAMING defaults ON — gates the bounded 1-segment
    lookahead-borrow inside `synthesize_tts_parallel`'s `auto_translate`
    streaming path (see `borrow_punctuation_boundary_from_next`). Separate
    flag because this mechanism trades a small bounded wait (capped by
    `STREAM_BORROW_TIMEOUT_S`) for punctuation-completeness in a path that
    was otherwise tuned purely for translate-then-synth latency."""
    return os.environ.get("PUNCT_REALIGN_STREAMING", "1").strip() != "0"


def resolve_whisper_language(default: Optional[str] = None) -> Optional[str]:
    """Resolve Whisper transcription language from environment."""
    lang = os.environ.get("WHISPER_LANGUAGE", "").strip()
    if not lang or lang.lower() == "auto":
        return default
    return lang


# ---------------------------------------------------------------------------
# Transcription: faster-whisper (preferred) → openai-whisper fallback
# ---------------------------------------------------------------------------

def transcribe_audio(
    audio_path: str,
    model_name: str = "small",
    language: Optional[str] = "en",
    vad: Optional[bool] = None,
    word_timestamps: Optional[bool] = None,
) -> dict:
    """Transcribe *audio_path* and return a dict compatible with build_segments_from_words.

    Tries faster-whisper (CTranslate2, 2–4x faster on CPU) first; falls back
    to openai-whisper when faster-whisper is not installed.

    word_timestamps is OFF by default (saves ~50% transcription time). Enable
    with env WHISPER_WORD_TIMESTAMPS=1 when fine-grained pause detection matters.
    VAD filter is always on to skip silence regions.

    Returns {"segments": [{"start", "end", "text", "words": [...]}], "language": str}.
    """
    word_ts = (
        word_timestamps
        if word_timestamps is not None
        else (os.environ.get("WHISPER_WORD_TIMESTAMPS", "").strip() == "1")
    )
    vad_filter = (
        vad
        if vad is not None
        else (os.environ.get("WHISPER_VAD", "").strip() == "1")
    )
    try:
        from faster_whisper import WhisperModel
        model = WhisperModel(model_name, device="cpu", compute_type="int8")
        fw_segments, _info = model.transcribe(
            audio_path, language=language,
            word_timestamps=word_ts,
            vad_filter=vad_filter,
        )
        result: dict = {"segments": [], "language": getattr(_info, "language", language or "en")}
        for seg in fw_segments:
            words = []
            if word_ts and seg.words:
                words = [{"start": w.start, "end": w.end, "word": w.word} for w in seg.words]
            result["segments"].append({
                "start": seg.start,
                "end": seg.end,
                "text": seg.text,
                "words": words,
            })
        return result
    except ImportError:
        import whisper
        model = whisper.load_model(model_name)
        raw_res = model.transcribe(audio_path, fp16=False, verbose=False, language=language, word_timestamps=word_ts)
        if "language" not in raw_res:
            raw_res["language"] = language or "en"
        return raw_res


# ---------------------------------------------------------------------------
# TTS abstraction: VieNeu (parallel pool) primary, edge_tts fallback
# ---------------------------------------------------------------------------
#
# Why a pool: VieNeu's CPU engine (OnnxV3LiteEngine) is autoregressive — each
# sentence fires thousands of tiny ONNX calls and is guarded by an internal
# RLock, so ONE shared instance runs strictly serial. Worse, ONNX's default
# intra-op threading (all cores on a single tiny-op stream) measured 3.25x
# SLOWER than threads=1. The fast path is data-parallelism: many engines, each
# pinned to ONE core (intra_op_num_threads=1), run concurrently.
#
# VIENEU_POOL default is "thread" (measured faster on this project's actual
# dev hardware: ~1.9s/line vs ~2.6s/line for process pool at the time this
# was tuned). A prior note here claimed a 12-core benchmark found process
# pool wins past ~2.75x thread-pool GIL contention and should be the
# default — that claim was never actually applied to the code (the default
# stayed "thread"), and there's no re-measured data confirming it holds on
# current hardware. Latency Phase 4 (validation/benchmark_tts.py) is meant
# to settle this with real numbers instead of dueling comments; until that
# runs, "thread" remains the default and VIENEU_POOL=process is opt-in for
# experimentation. Process pool also uses materially more RAM (separate
# address space per worker) for the same worker count — a real cost on the
# WinError-1455-constrained machines this project targets.

_VIENEU_SR = 48000  # VieNeu v3 Turbo native sample rate.


def _ram_capped_workers(suggested: int, cpu: int) -> int:
    """Clamp *suggested* to the same RAM-safety ceiling VIENEU_AUTOSCALE uses.

    Applied to BOTH the autoscale path and the perf_profile.json fallback —
    a profile measured on a different day (or copied from another machine)
    is not a promise about CURRENT RAM headroom, so it's re-validated the
    same way every time, never trusted outright. This is the WinError 1455
    guard: never exceed it regardless of where the worker count came from.
    """
    mem_gb = _total_memory_gb()
    if mem_gb is None or mem_gb < 14:
        return 1
    headroom_gb = _memory_headroom_gb()
    if headroom_gb is not None and headroom_gb < 4:
        return 1
    mem_cap = 3 if mem_gb >= 24 else 2
    if headroom_gb is not None and headroom_gb < 7:
        mem_cap = min(mem_cap, 2)
    return max(1, min(suggested, cpu // 2, mem_cap))


def _vieneu_worker_count() -> int:
    """Number of parallel TTS workers (override with VIENEU_WORKERS)."""
    cpu = os.cpu_count() or 4
    # Explicit VIENEU_WORKERS always wins — trusts the caller completely (a
    # developer setting an env var accepts responsibility for it), bypasses
    # even the RAM cap. Autoscale/UI-setting/default only run when not set.
    env = os.environ.get("VIENEU_WORKERS")
    if env:
        try:
            n = int(env)
            if n > 0:
                return n
        except ValueError:
            pass
    # UI-chosen setting (config/tts_settings.json, via POST /api/tts-settings)
    # — unlike the env var, this comes from a UI button click rather than a
    # developer who read the docs, so it IS RAM-capped for safety.
    ui_setting = load_tts_worker_setting()
    if ui_setting is not None:
        return _ram_capped_workers(ui_setting, cpu)
    # VIENEU_AUTOSCALE=1: measure RAM and pick workers automatically. A measured
    # validation/perf_profile.json (real numbers on THIS machine) refines the
    # RAM-heuristic suggestion when available; both still go through the same
    # RAM ceiling. Deliberately does NOT run without explicit autoscale opt-in
    # — a bare perf_profile.json on disk must not silently change worker count
    # for callers who never asked for autoscaling (e.g. cinematic mode, which
    # requires an explicit opt-in for other reasons — see _should_retake_weak_cues
    # and the single-voice-invariant notes in CLAUDE.md).
    if _env_flag("VIENEU_AUTOSCALE"):
        suggested = cpu // 2
        profile = _load_perf_profile()
        if profile and isinstance(profile.get("workers"), int) and profile["workers"] > 0:
            suggested = profile["workers"]
        return _ram_capped_workers(suggested, cpu)
    return 1


def is_shared_sessions_enabled() -> bool:
    """Check if shared sessions parallelism is enabled (default True)."""
    env = os.environ.get("VIENEU_SHARED_SESSIONS")
    if env is not None:
        return env.strip().lower() not in {"0", "false", "no", "off"}
    # Check perf_profile.json
    profile = _load_perf_profile()
    if profile and "shared" in profile:
        return bool(profile["shared"])
    return True


def _virtual_worker_ram_cap(suggested: int, cpu: int) -> int:
    """RAM-safety ceiling for VIRTUAL workers (shared-session mode) — far more
    lenient than _ram_capped_workers (physical engines: ~1.1GB RAM each). A
    virtual worker only adds one generation's KV-cache (tens of MB) on top of
    the ONE shared engine, so the hard ceiling is CPU-bound (cpu - 2, floor 2),
    not memory-bound, and only demotes at genuinely low headroom."""
    hard_ceiling = max(2, cpu - 2)
    result = min(hard_ceiling, suggested)
    # Đo 2026-10-12 (1 engine dùng chung, i5-1235U/15.7GB): RAM tiến trình khi
    # TTS chạy gần như KHÔNG đổi theo số luồng ảo — 2 luồng 3.8GB, 4 luồng
    # 4.0GB, 10 luồng 4.3GB (phần lớn là arena ONNX của engine, có sẵn dù chạy
    # 1 luồng). Bậc cũ "<3GB trống → 3 luồng, <4GB → 4" nên chỉ cắt tốc độ
    # (6 luồng 1.87× vs 4 luồng 1.47×) mà không tiết kiệm RAM. Chỉ còn hạ khi
    # RAM gần cạn hẳn.
    headroom_gb = _memory_headroom_gb()
    if headroom_gb is not None and headroom_gb < 1.0:
        return min(result, 2)
    return result


def _vieneu_virtual_worker_count() -> int:
    """Number of virtual concurrent VieNeu workers when using shared sessions.

    Precedence: VIENEU_VIRTUAL_WORKERS env (bypasses the RAM cap entirely,
    same trust model as VIENEU_WORKERS) > the UI-saved worker setting
    (config/tts_settings.json, RAM-reclamped — the UI slider must actually
    take effect once shared-sessions is the default, or picking "2" in the
    UI silently does nothing while 6 workers run anyway) > perf_profile.json
    > default min(cpu - 2, 6). Applies a lightweight memory check to demote
    the count if RAM headroom is low, but always yields at least 2 since
    virtual threads have negligible RAM footprint compared to physical
    engines.
    """
    env = os.environ.get("VIENEU_VIRTUAL_WORKERS")
    if env:
        try:
            n = int(env)
            if n > 0:
                return n
        except ValueError:
            pass

    cpu = os.cpu_count() or 4

    ui_setting = load_tts_worker_setting()
    if ui_setting is not None:
        return _virtual_worker_ram_cap(ui_setting, cpu)

    suggested = max(2, min(cpu - 2, 6))

    # Read from perf_profile if it matches shared session mode
    profile = _load_perf_profile()
    if profile and profile.get("shared") and isinstance(profile.get("workers"), int) and profile["workers"] > 0:
        suggested = profile["workers"]

    return _virtual_worker_ram_cap(suggested, cpu)


def vieneu_effective_workers() -> int:
    """Return the active worker count based on pool configuration."""
    kind = os.environ.get("VIENEU_POOL", "thread").strip().lower()
    if _FORCE_THREAD:
        kind = "thread"
    if kind == "thread" and is_shared_sessions_enabled():
        return _vieneu_virtual_worker_count()
    return _vieneu_worker_count()


def _make_shared_engine_clones(base_engine, n: int) -> list:
    """Create n shallow copies of base_engine with unique locks."""
    import copy
    import threading

    expected_attrs = ["sess_pre", "sess_dec", "sess_ac", "sess_codec_dec", "_lock"]
    for attr in expected_attrs:
        if not hasattr(base_engine, attr):
            print(f"[WARN] VieNeu engine does not have expected attribute '{attr}'. Shared sessions cannot be used.", flush=True)
            return []

    # Pre-initialize _sess_codec_enc on the base engine if present to avoid race conditions
    if hasattr(base_engine, "_sess_codec_enc") and base_engine._sess_codec_enc is None:
        try:
            import onnxruntime as ort
            base_engine._sess_codec_enc = ort.InferenceSession(base_engine._codec_enc_path, providers=["CPUExecutionProvider"])
            print("[INFO] Pre-initialized _sess_codec_enc on base engine.", flush=True)
        except Exception as e:
            print(f"[WARN] Failed to pre-initialize _sess_codec_enc: {e}", flush=True)

    clones = []
    for i in range(n):
        clone = copy.copy(base_engine)
        clone._lock = threading.RLock()
        clones.append(clone)
    return clones


def _vieneu_engine_threads() -> int:
    """ONNX intra-op thread count for each VieNeu engine instance.

    Hardcoded at 1 everywhere the engine is constructed, because ONNX's
    default (all cores on one op stream) measured 3.25x SLOWER than
    threads=1 for this autoregressive per-token workload (see the pool
    comment above _vieneu_worker_count). That measurement was taken at
    threads=1 vs the ONNX *default* (unbounded) — the 2..4 range in between
    was never benchmarked, so this is left as an explicit, overridable knob
    rather than a claim that 1 is provably optimal in that range.

    Precedence: VIENEU_ONNX_THREADS env > UI-chosen setting (config/tts_settings.json)
    > validation/perf_profile.json (written by validation/benchmark_tts.py) > default of 1.
    """
    env = os.environ.get("VIENEU_ONNX_THREADS")
    if env:
        try:
            n = int(env)
            if n > 0:
                return n
        except ValueError:
            pass
    ui_setting = load_tts_onnx_threads_setting()
    if ui_setting is not None:
        return ui_setting
    profile = _load_perf_profile()
    if profile and isinstance(profile.get("onnx_threads"), int) and profile["onnx_threads"] > 0:
        return profile["onnx_threads"]
    return 1


def _load_perf_profile() -> Optional[dict]:
    """Load validation/perf_profile.json if present (fail-open to None)."""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "validation", "perf_profile.json")
    try:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return None


def _tts_settings_path() -> str:
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_dir, "config", "tts_settings.json")


def load_tts_worker_setting() -> Optional[int]:
    """User-chosen worker count from the web UI (`POST /api/tts-settings`),
    or None if never set. Fail-open to None on any read error."""
    path = _tts_settings_path()
    try:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            workers = data.get("workers")
            if isinstance(workers, int) and workers > 0:
                return workers
    except Exception:
        pass
    return None


def save_tts_worker_setting(workers: int) -> None:
    """Persist the UI's chosen worker count to config/tts_settings.json, keeping other settings."""
    path = _tts_settings_path()
    try:
        data = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        data["workers"] = workers
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def load_tts_onnx_threads_setting() -> Optional[int]:
    """User-chosen ONNX thread count from the web UI (`POST /api/tts-settings`),
    or None if never set. Fail-open to None on any read error."""
    path = _tts_settings_path()
    try:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            threads = data.get("onnx_threads")
            if isinstance(threads, int) and threads > 0:
                return threads
    except Exception:
        pass
    return None


def save_tts_onnx_threads_setting(threads: int) -> None:
    """Persist the UI's chosen ONNX threads count to config/tts_settings.json, keeping other settings."""
    path = _tts_settings_path()
    try:
        data = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        data["onnx_threads"] = threads
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def max_safe_vieneu_workers() -> int:
    """Highest worker count the RAM guard would currently allow — used to
    cap the choices the settings UI offers, so a user can never pick a value
    the guard would silently override anyway.

    Shared-sessions mode (the default) is far less RAM-constrained than the
    old per-engine model — reporting the physical-engine ceiling (typically
    1-2) here would leave the UI stuck offering only 1-2 workers while the
    system actually runs several times that many, and picking a UI value
    within that stale 1-2 range would silently do nothing (see
    _vieneu_virtual_worker_count, which now DOES honor the UI setting).
    """
    cpu = os.cpu_count() or 4
    if is_shared_sessions_enabled() and os.environ.get("VIENEU_POOL", "thread").strip().lower() != "process":
        return _virtual_worker_ram_cap(cpu, cpu)
    return _ram_capped_workers(cpu, cpu)


def is_vieneu_pool_built() -> bool:
    """Whether the process-wide VieNeu pool singleton has already been
    constructed. A worker-count change only takes effect for a pool built
    AFTER the change — the running pool is not torn down and rebuilt, since
    that would mean reloading already-warm ONNX engines (~80s+ each)."""
    return _POOL is not None


def _vieneu_stretch_worker_count(tts_workers: Optional[int] = None) -> int:
    """Number of concurrent ffmpeg stretch jobs during TTS.

    Stretching is quick, but every ffmpeg subprocess raises peak memory while
    VieNeu ONNX engines are resident. Default is capped at 2.
    """
    env = os.environ.get("VIENEU_STRETCH_WORKERS")
    if env:
        try:
            n = int(env)
            if n > 0:
                return n
        except ValueError:
            pass
    workers = tts_workers if tts_workers and tts_workers > 0 else _vieneu_worker_count()
    return max(1, min(workers, 2))


def _vieneu_voice_name() -> Optional[str]:
    """Preset voice id (override with VIENEU_VOICE); None → package default."""
    name = os.environ.get("VIENEU_VOICE", "").strip()
    return name or None


def _read_builtin_preset_catalog() -> dict:
    import vieneu

    base = os.path.dirname(vieneu.__file__)
    path = os.path.join(base, "assets", "voices_v3_turbo.json")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_builtin_preset_voice(name: str):
    """Resolve an exact VieNeu preset, without aliases, custom voices or fallback."""
    import numpy as np

    preset = _read_builtin_preset_catalog().get("presets", {}).get(name)
    if preset is None:
        raise ValueError(f"Unknown built-in VieNeu preset: {name}")
    codes = np.asarray(preset["codes"], dtype=np.int64)
    if not codes.size:
        raise ValueError(f"Empty built-in VieNeu preset: {name}")
    token = int(preset["reserved_id"]) if preset.get("reserved_id") is not None else None
    return codes, token


def _load_preset_voice(name: Optional[str] = None):
    """Load ``(voice_name, ref_codes, reserved_id)`` from the custom registry or vieneu package JSON."""
    import numpy as np
    import json
    import os

    custom_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "custom_voices.json")
    if name and os.path.exists(custom_path):
        try:
            with open(custom_path, encoding="utf-8") as f:
                custom_presets = json.load(f)
            if name in custom_presets:
                v = custom_presets[name]
                codes = np.asarray(v["codes"], dtype=np.int64)
                tok = int(v["reserved_id"]) if v.get("reserved_id") is not None else None
                return name, codes, tok
        except Exception as e:
            print(f"[WARN] Failed to load custom voice {name}: {e}", flush=True)

    data = _read_builtin_preset_catalog()
    presets = data.get("presets", {})
    if not presets:
        raise RuntimeError("VieNeu has no preset voices.")
    chosen = name if (name and name in presets) else (data.get("default_voice") or next(iter(presets)))
    v = presets[chosen]
    codes = np.asarray(v["codes"], dtype=np.int64)
    tok = int(v["reserved_id"]) if v.get("reserved_id") is not None else None
    return chosen, codes, tok


def list_preset_voices() -> list:
    """Trả danh sách giọng preset cho UI: ``[{name, gender, description, is_default, is_custom}]``."""
    import json
    import os

    voices_list = []
    try:
        data = _read_builtin_preset_catalog()
        presets = data.get("presets", {})
        default = data.get("default_voice")
        voices_list = [
            {
                "name": k,
                "gender": v.get("gender", ""),
                "description": v.get("description", ""),
                "is_default": (k == default),
            }
            for k, v in presets.items()
        ]
    except Exception as e:
        print(f"[WARN] list_preset_voices (preset): {e}", flush=True)

    custom_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "custom_voices.json")
    if os.path.exists(custom_path):
        try:
            with open(custom_path, encoding="utf-8") as f:
                custom_presets = json.load(f)
            for k, v in custom_presets.items():
                voices_list.append({
                    "name": k,
                    "gender": v.get("gender", ""),
                    "description": v.get("description", "Giọng trích xuất từ YouTube"),
                    "is_default": False,
                    "is_custom": True
                })
        except Exception as e:
            print(f"[WARN] list_preset_voices (custom): {e}", flush=True)

    return voices_list


# ---- Worker state (per process for the process pool; module-global for threads) ----
_W_CODES = None
_W_TOK = None
_W_ENGINE = None


def _vieneu_worker_init(voice_name: Optional[str]) -> None:
    """Process-pool initializer: build ONE single-threaded engine per worker."""
    global _W_CODES, _W_TOK, _W_ENGINE
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    from vieneu._v3_turbo_engine.onnx_runtime_lite import OnnxV3LiteEngine

    _, _W_CODES, _W_TOK = _load_preset_voice(voice_name)
    _W_ENGINE = OnnxV3LiteEngine(threads=_vieneu_engine_threads())


# Non-verbal cues the VieNeu emotion checkpoint actually recognizes as
# bracketed text tags (see vieneu_utils.phonemize_text._EMOTION_TAG_TO_K).
# Anything else passed as voice_directive.emotion (e.g. "expressive",
# "anger", "excited") is a CHECKPOINT-LEVEL conditioning label, not a
# phonemizable cue — prefixing it into the text as "[anger] ..." would leave
# an unrecognized bracket span that gets phonemized as literal (garbage)
# text instead of being dropped or tokenized.
_RECOGNIZED_NONVERBAL_TAGS = {
    "cười", "cuoi", "chuckle",
    "thở dài", "tho dai", "sigh",
    "hắng giọng", "hang giong", "clear throat",
}


def _engine_synth(engine, codes, tok, out_path: str, text: str, voice_directive=None) -> Tuple[str, bool]:
    """Synthesize *text* with *engine* → write a 48 kHz WAV at *out_path*."""
    import soundfile as sf
    from vieneu_utils.phonemize_text import phonemize_text_with_emotions

    # Apply voice_directive emotion/intensity mapping (P2)
    emo_param = "natural"
    # VIENEU_TEMPERATURE overrides the no-directive default only — a
    # directive's own intensity-derived value below always wins when
    # present, unchanged from before. The engine has no seed, so this
    # doesn't make sampling deterministic; it only shifts how much each cue
    # can drift from a fixed-voice baseline delivery (lower = more
    # consistent/flat, higher = more varied — a lever for the "sounds like
    # occasionally a different person" complaint, opt-in since 0.8 is the
    # long-standing default and changing it is unverified without A/B).
    temp_val = float(os.environ.get("VIENEU_TEMPERATURE", "0.8"))
    if voice_directive is not None:
        emo_str = getattr(voice_directive, "emotion", "neutral")
        if emo_str and emo_str not in ("neutral", "natural"):
            if emo_str.lower() in _RECOGNIZED_NONVERBAL_TAGS:
                text = f"[{emo_str}] {text}"
            emo_param = emo_str
        intensity = getattr(voice_directive, "intensity", 0.5)
        temp_val = float(intensity) * 0.4 + 0.6

    phonemes = phonemize_text_with_emotions(text)
    wav = engine.infer(
        phonemes=phonemes, ref_codes=codes, voice_token_id=tok,
        temperature=temp_val, top_k=25, top_p=0.95,
        max_new_frames=300, repetition_penalty=1.2,
        emotion=emo_param
    )
    if wav is None or len(wav) == 0:
        return (out_path, False)

    tmp_path = out_path + ".tmp"
    try:
        # soundfile infers the output format from the file extension when
        # `format=` isn't given — the ".tmp" suffix on tmp_path has no
        # recognized extension, so this MUST be explicit or every write
        # fails with "No format specified and unable to get format from
        # file extension", which cascades into the full retry ladder
        # (including edge_tts fallback — a single-voice-invariant violation)
        # for every single cue.
        sf.write(tmp_path, wav, _VIENEU_SR, format="WAV")
        os.replace(tmp_path, out_path)
    except Exception as e:
        print(f"[ERROR] Atomic sf.write failed for {out_path}: {e}", flush=True)
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass
        return (out_path, False)

    return (out_path, os.path.exists(out_path) and os.path.getsize(out_path) > 0)


def _vieneu_proc_synth(args) -> Tuple[str, bool]:
    """Process-pool task. Uses the per-process engine built in the initializer."""
    if len(args) == 5:
        out_path, text, codes, token, voice_directive = args
    elif len(args) == 4:
        out_path, text, codes, token = args
        voice_directive = None
    else:
        out_path, text = args
        codes, token = _W_CODES, _W_TOK
        voice_directive = None
    # Không có directive (chế độ 1 giọng) → caller gửi codes=None. Neo về giọng
    # đã ghim của worker, KHÔNG để ref_codes=None (engine sample giọng ngẫu nhiên
    # mỗi câu → "đổi giọng liên tục"). Sentinel là codes (token có thể None hợp lệ).
    if codes is None:
        codes, token = _W_CODES, _W_TOK
    try:
        return _engine_synth(_W_ENGINE, codes, token, out_path, text, voice_directive)
    except Exception as e:  # pragma: no cover - defensive
        print(f"[WARN] VieNeu worker error: {e}", flush=True)
        return (out_path, False)


# ---- Thread-pool backend (fallback): borrow one engine per task ----
_T_QUEUE = None
_T_CODES = None
_T_TOK = None


def _vieneu_thread_synth(args) -> Tuple[str, bool]:
    if len(args) == 5:
        out_path, text, codes, token, voice_directive = args
    elif len(args) == 4:
        out_path, text, codes, token = args
        voice_directive = None
    else:
        out_path, text = args
        codes, token = _T_CODES, _T_TOK
        voice_directive = None
    # Không có directive (chế độ 1 giọng) → codes=None → neo về giọng đã ghim.
    if codes is None:
        codes, token = _T_CODES, _T_TOK
    engine = _T_QUEUE.get()
    
    put_back = True
    try:
        return _engine_synth(engine, codes, token, out_path, text, voice_directive)
    except (MemoryError, OSError) as e:
        is_win_1455 = getattr(e, "winerror", None) == 1455 or "paging file" in str(e).lower()
        if isinstance(e, MemoryError) or is_win_1455:
            put_back = False
            print(
                f"[WARN] VieNeu thread engine hit out-of-memory / WinError 1455. "
                f"Discarding this engine clone to reduce RAM pressure. Active clones remaining: {_T_QUEUE.qsize()}",
                flush=True
            )
        else:
            print(f"[WARN] VieNeu thread error (Exception): {e}", flush=True)
        return (out_path, False)
    except Exception as e:
        print(f"[WARN] VieNeu thread error: {e}", flush=True)
        return (out_path, False)
    finally:
        if put_back:
            _T_QUEUE.put(engine)


def _build_thread_pool(n: int, voice: Optional[str]) -> ThreadPoolExecutor:
    global _T_QUEUE, _T_CODES, _T_TOK
    import queue
    from vieneu._v3_turbo_engine.onnx_runtime_lite import OnnxV3LiteEngine

    _, _T_CODES, _T_TOK = _load_preset_voice(voice)
    _T_QUEUE = queue.Queue()

    if is_shared_sessions_enabled():
        print(f"[INFO] Building single base VieNeu engine for shared-session pool (virtual workers={n}).", flush=True)
        try:
            base_engine = OnnxV3LiteEngine(threads=_vieneu_engine_threads())
            print("[INFO] Base VieNeu engine loaded successfully.", flush=True)
        except Exception as exc:
            print(f"[ERROR] Failed to load base VieNeu engine: {exc}", flush=True)
            raise

        clones = _make_shared_engine_clones(base_engine, n)
        if clones:
            for clone in clones:
                _T_QUEUE.put(clone)
            return ThreadPoolExecutor(max_workers=n)
        else:
            # Cloning failed (incompatible vieneu version) — n here was sized
            # for VIRTUAL workers (up to 6-8, ~tens of MB of KV-cache each),
            # NOT physical engines (~1.1GB resident each). Falling through to
            # "load n SEPARATE real engines" below would try to build 6-8 full
            # engines and blow straight through the RAM cap this project
            # depends on (WinError 1455 history) — reclamp to a RAM-safe
            # physical-engine count before falling back.
            cpu = os.cpu_count() or 4
            safe_n = _ram_capped_workers(n, cpu)
            print(
                f"[WARN] Clone creation failed or engine incompatible. Falling back to "
                f"serial multi-engine load ({safe_n} RAM-capped engine(s), not {n} "
                "virtual workers).",
                flush=True,
            )
            n = safe_n
            # base_engine already loaded successfully — reuse it as engine #1
            # instead of discarding it and paying another ~80s load for a
            # fresh one.
            _T_QUEUE.put(base_engine)
            if n <= 1:
                return ThreadPoolExecutor(max_workers=1)
            n -= 1
            engines = [base_engine]
            for i in range(1, n + 1):
                try:
                    engine = OnnxV3LiteEngine(threads=_vieneu_engine_threads())
                    engines.append(engine)
                    _T_QUEUE.put(engine)
                    print(f"[INFO] VieNeu engine {i + 1}/{n + 1} tải xong.", flush=True)
                except OSError as exc:
                    if getattr(exc, "winerror", None) == 1455 or "paging file" in str(exc).lower():
                        print(
                            f"[WARN] VieNeu: hết virtual memory khi tải engine {i + 1}/{n + 1}; "
                            f"dùng {len(engines)} engine(s).",
                            flush=True,
                        )
                        break
                    raise
            return ThreadPoolExecutor(max_workers=len(engines))

    # Fallback to loading engines SERIALLY (shared sessions disabled)
    engines: list = []
    for i in range(n):
        try:
            engines.append(OnnxV3LiteEngine(threads=_vieneu_engine_threads()))
            print(f"[INFO] VieNeu engine {i + 1}/{n} tải xong.", flush=True)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1455 or "paging file" in str(exc).lower():
                print(
                    f"[WARN] VieNeu: hết virtual memory khi tải engine {i + 1}/{n}; "
                    f"dùng {len(engines)} engine(s). "
                    "Đặt VIENEU_WORKERS=1 hoặc tăng paging file Windows để giảm RAM.",
                    flush=True,
                )
                break
            raise
    if not engines:
        raise RuntimeError(
            "Không tải được engine VieNeu nào — paging file Windows quá nhỏ. "
            "Tăng virtual memory trong System > Advanced > Performance Settings."
        )
    for e in engines:
        _T_QUEUE.put(e)
    return ThreadPoolExecutor(max_workers=len(engines))


class _VieNeuPool:
    """Uniform submit() over a process or thread executor."""

    def __init__(self, executor, kind: str):
        self.executor = executor
        self.kind = kind

    def submit(self, out_path: str, text: str, codes=None, token=None, voice_directive=None):
        worker = _vieneu_proc_synth if self.kind == "process" else _vieneu_thread_synth
        return self.executor.submit(worker, (out_path, text, codes, token, voice_directive))


_POOL: Optional[_VieNeuPool] = None
_POOL_LOCK = threading.Lock()
_POOL_DISABLED = False
_FORCE_THREAD = False  # set when a process pool breaks (e.g. spawn under uvicorn)


def _handle_broken_pool() -> None:
    """A process pool died — tear it down and force a thread pool next time."""
    global _POOL, _FORCE_THREAD
    with _POOL_LOCK:
        _FORCE_THREAD = True
        old, _POOL = _POOL, None
    if old is not None and old.kind == "process":
        try:
            old.executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
    print("[WARN] VieNeu process pool broke; falling back to thread pool.", flush=True)


def _get_vieneu_pool() -> Optional[_VieNeuPool]:
    """Lazily build (once) and return the VieNeu pool, or None to use edge_tts."""
    global _POOL, _POOL_DISABLED
    if _POOL_DISABLED:
        return None
    if _POOL is not None:
        return _POOL
    with _POOL_LOCK:
        if _POOL is not None:
            return _POOL
        if _POOL_DISABLED:
            return None

        voice = _vieneu_voice_name()
        kind = os.environ.get("VIENEU_POOL", "thread").strip().lower()
        if _FORCE_THREAD:
            kind = "thread"

        if kind == "thread" and is_shared_sessions_enabled():
            n = _vieneu_virtual_worker_count()
        else:
            n = _vieneu_worker_count()

        # Thread pool is the default: on this memory-bandwidth-bound workload it
        # beat the process pool per-line (1.9s vs 2.6s), uses one shared address
        # space (≈1/8 the RAM), and avoids spawn-under-uvicorn fragility. Set
        # VIENEU_POOL=process to opt into separate processes (helps only when
        # RAM bandwidth is ample and many physical cores are free).

        # Make sure VieNeu is importable and the preset loads before spawning.
        try:
            voice = _load_preset_voice(voice)[0]
        except Exception as e:
            print(f"[WARN] VieNeu unavailable ({e}); using edge_tts.", flush=True)
            _POOL_DISABLED = True
            return None

        if kind != "thread":
            try:
                ctx = mp.get_context("spawn")
                ex = ProcessPoolExecutor(
                    max_workers=n, mp_context=ctx,
                    initializer=_vieneu_worker_init, initargs=(voice,),
                )
                _POOL = _VieNeuPool(ex, "process")
            except Exception as e:
                print(f"[WARN] VieNeu process pool failed ({e}); trying thread pool.", flush=True)
                kind = "thread"

        if _POOL is None:
            try:
                _POOL = _VieNeuPool(_build_thread_pool(n, voice), "thread")
            except Exception as e:
                print(f"[WARN] VieNeu thread pool failed ({e}); using edge_tts.", flush=True)
                _POOL_DISABLED = True
                return None

        msg = f"[INFO] VieNeu pool ready: kind={_POOL.kind} workers={n} warmup_voice={voice} (job voice overrides per-call)"
        print(msg.encode("ascii", "replace").decode("ascii"), flush=True)
        return _POOL


def warm_vieneu_pool() -> None:
    """Pre-warm the VieNeu engine pool (idempotent, thread-safe).

    Call this in a daemon thread right after audio extraction so the ~80s ONNX
    build time is hidden behind transcription + translation, not counted against
    the TTS phase.
    """
    _get_vieneu_pool()


def force_thread_pool() -> None:
    """Ép dùng thread pool (bắt buộc khi clone giọng, vì process pool có địa chỉ bộ nhớ riêng).

    Gọi TRƯỚC warm_vieneu_pool. Idempotent.
    """
    global _FORCE_THREAD
    _FORCE_THREAD = True


def prepare_clone_reference(
    en_wav_path: str,
    segments: list,
    work_dir: str,
    target_s: float = 12.0,
) -> Optional[str]:
    """Chọn cửa sổ ~12s sạch (dBFS cao nhất) từ audio EN rồi ghi ra work_dir/reference_voice.wav.

    Tái sử dụng prosody.load_en_audio + prosody.dbfs; không thêm dependency.
    Tránh 10s đầu (thường có nhạc/cảnh báo). Trả đường dẫn file; lỗi → None (fail-open).
    """
    try:
        import numpy as np
        import soundfile as sf

        en, sr = prosody.load_en_audio(en_wav_path)
        n = len(en)
        if n == 0 or sr == 0:
            return None

        win_samples = int(target_s * sr)
        skip_samples = int(10.0 * sr)  # bỏ 10s đầu
        if n <= skip_samples + win_samples:
            skip_samples = 0
        if n <= win_samples:
            # file quá ngắn → dùng toàn bộ
            best_slice = en
        else:
            hop = max(1, win_samples // 4)
            best_dbfs = -999.0
            best_start = skip_samples
            pos = skip_samples
            while pos + win_samples <= n:
                sl = en[pos: pos + win_samples]
                d = prosody.dbfs(sl)
                if d > best_dbfs:
                    best_dbfs = d
                    best_start = pos
                pos += hop
            best_slice = en[best_start: best_start + win_samples]

        out_path = os.path.join(work_dir, "reference_voice.wav")
        sf.write(out_path, best_slice.astype(np.float32), sr, subtype="PCM_16")
        print(f"[INFO] Clone reference: {out_path} ({len(best_slice)/sr:.1f}s, dBFS={prosody.dbfs(best_slice):.1f})", flush=True)
        return out_path
    except Exception as e:
        print(f"[WARN] prepare_clone_reference: {e}", flush=True)
        return None


def set_clone_voice(ref_wav_path: str) -> bool:
    """Mã hoá ref_wav_path → ref_codes rồi gán vào _T_CODES toàn cục (thread pool).

    Fail-open: nếu pool chưa sẵn sàng hoặc _encode_ref lỗi → trả False, pipeline
    tiếp tục với giọng preset.
    """
    global _T_CODES, _T_TOK
    pool = _get_vieneu_pool()
    if pool is None:
        print("[WARN] set_clone_voice: VieNeu pool chưa sẵn sàng; bỏ qua clone.", flush=True)
        return False
    if pool.kind != "thread":
        print("[WARN] set_clone_voice: chỉ hỗ trợ thread pool; bỏ qua clone.", flush=True)
        return False
    if _T_QUEUE is None:
        print("[WARN] set_clone_voice: _T_QUEUE chưa khởi tạo; bỏ qua clone.", flush=True)
        return False
    try:
        engine = _T_QUEUE.get(timeout=30)
        try:
            codes = engine._encode_ref(ref_wav_path)
        finally:
            _T_QUEUE.put(engine)
        _T_CODES = codes
        _T_TOK = None  # clone dùng ref_codes, không dùng voice_token_id
        print("[INFO] Đã clone giọng từ âm gốc.", flush=True)
        return True
    except Exception as e:
        print(f"[WARN] set_clone_voice: {e}; dùng giọng preset.", flush=True)
        return False


def set_preset_voice(name: str) -> bool:
    """Chuyển giọng preset cho toàn bộ thread pool (giống set_clone_voice).

    Ghi đè module-global ``_T_CODES``/``_T_TOK`` để các worker trong pool
    thread dùng giọng mới cho tất cả TTS tiếp theo. Fail-open: lỗi giữ nguyên
    giọng cũ và trả False.
    """
    global _T_CODES, _T_TOK
    pool = _get_vieneu_pool()
    if pool is None:
        print("[WARN] set_preset_voice: VieNeu pool chưa sẵn sàng.", flush=True)
        return False
    if pool.kind != "thread":
        print("[WARN] set_preset_voice: chỉ hỗ trợ thread pool.", flush=True)
        return False
    try:
        _, _T_CODES, _T_TOK = _load_preset_voice(name)
        print(f"[INFO] Đã chuyển giọng preset: {name}.", flush=True)
        return True
    except Exception as e:
        print(f"[WARN] set_preset_voice: {e}; giữ giọng cũ.", flush=True)
        return False


def recommended_concurrency() -> int:
    """Suggested in-flight task count for callers' semaphores."""
    return _vieneu_worker_count()


_VOICE_CODES_CACHE: dict = {}

def get_voice_slug(voice_name: Optional[str]) -> str:
    """Helper to convert a voice name to an alphanumeric lowercase slug."""
    import unicodedata
    import re
    if not voice_name:
        return "default"
    s = unicodedata.normalize("NFKD", voice_name)
    s = "".join([c for c in s if not unicodedata.combining(c)])
    s = s.lower().replace('đ', 'd').strip()
    s = re.sub(r'[^a-z0-9_]', '_', s)
    return s


def resolve_voice_codes(voice_name: Optional[str]) -> Tuple[Any, Any]:
    """Loads and caches immutable voice codes and token for the given voice name."""
    if not voice_name:
        return _load_preset_voice(None)[1:]
        
    if voice_name not in _VOICE_CODES_CACHE:
        try:
            from app.voice_cast import find_voice_profile
            vp = find_voice_profile(voice_name)
            target_name = vp.name if vp else voice_name
            
            _, codes, tok = _load_preset_voice(target_name)
            _VOICE_CODES_CACHE[voice_name] = (codes, tok)
        except Exception as e:
            print(f"[WARN] resolve_voice_codes: error resolving '{voice_name}' ({e}); using default voice.", flush=True)
            _, codes, tok = _load_preset_voice(None)
            _VOICE_CODES_CACHE[voice_name] = (codes, tok)
            
    return _VOICE_CODES_CACHE[voice_name]


async def synthesize_tts(
    text: str,
    outfile: str,
    engine: str = "vieneu",
    voice_directive: Optional["VoiceDirective"] = None,
    voice_name: Optional[str] = None,
    quality_context: Optional[dict] = None,
    allow_edge_fallback: bool = True,
    *,
    preset_voice_codes: Optional[Tuple[Any, Optional[int]]] = None,
) -> bool:
    """Synthesize Vietnamese speech to *outfile* (48 kHz WAV).

    VieNeu via the parallel pool first (when *engine* == ``"vieneu"``); falls
    back to edge_tts ``vi-VN-HoaiMyNeural`` only when *allow_edge_fallback* is
    True AND VieNeu failed. Returns True on success. When *allow_edge_fallback*
    is False and VieNeu fails, returns False so the caller can retry VieNeu
    rather than silently swapping the narrator's voice.

    *preset_voice_codes* supplies an already-resolved VieNeu voice and bypasses
    name resolution for callers that must keep the exact codes across cues.
    """
    if engine == "vieneu":
        codes = None
        token = None
        # A directive with an EMPTY voice_name means clone mode (or a shared
        # single-voice plan) — codes stay None so the pool falls through to
        # the worker-pinned clone/preset codes (see the sentinel check in
        # _vieneu_proc_synth/_vieneu_thread_synth). Resolving voice_name=None
        # here would silently load the DEFAULT preset instead, swapping out
        # the cloned narrator voice.
        if preset_voice_codes is not None:
            codes, token = preset_voice_codes
        elif voice_directive is not None and voice_directive.voice_name:
            codes, token = resolve_voice_codes(voice_directive.voice_name)
        elif voice_name:
            codes, token = resolve_voice_codes(voice_name)

        # Two attempts: if a process pool breaks (e.g. spawn issues), the first
        # failure rebuilds it as a thread pool and the second uses that.
        for _attempt in range(2):
            pool = _get_vieneu_pool()
            if pool is None:
                break
            try:
                _out, ok = await asyncio.wrap_future(pool.submit(outfile, text, codes, token, voice_directive))
                if ok:
                    if quality_context is not None:
                        quality_context["engine_used"] = "vieneu"
                    return True
                break  # produced but empty → fall through
            except BrokenExecutor:
                _handle_broken_pool()
                continue
            except Exception as e:
                print(f"[WARN] VieNeu submit failed: {e}", flush=True)
                break
        # VieNeu failed. Refuse to swap voices unless caller explicitly permits it.
        if not allow_edge_fallback:
            return False
        print(f"[WARN] VieNeu synthesis failed/fallback to edge_tts for text: {text[:60]}...", flush=True)

    ok = await _synthesize_edge_tts(text, outfile)
    if ok and quality_context is not None:
        # edge_tts uses a FIXED voice (vi-VN-HoaiMyNeural) that differs from the
        # chosen preset/clone voice. Mark it so single-voice callers can refuse to
        # keep a take that silently swapped the narrator's voice.
        quality_context["engine_used"] = "edge_tts"
    if ok and engine == "vieneu" and quality_context and quality_context.get("work_dir"):
        record_tts_quality_event(
            quality_context["work_dir"],
            {
                "idx": quality_context.get("idx"),
                "event": "fallback",
                "engine": "edge_tts",
                "requested_engine": engine,
                "voice_name": voice_name or getattr(voice_directive, "voice_name", None),
            },
        )
    return ok


async def _synthesize_edge_tts(text: str, outfile: str) -> bool:
    """Async edge_tts synthesis.  Returns True on success."""
    tmp_path = outfile + ".tmp"
    try:
        import edge_tts
        communicate = edge_tts.Communicate(text, "vi-VN-HoaiMyNeural")
        await communicate.save(tmp_path)
        if os.path.exists(tmp_path) and os.path.getsize(tmp_path) > 0:
            os.replace(tmp_path, outfile)
            return True
    except Exception as e:
        print(f"[WARN] edge_tts synthesis error: {e}", flush=True)
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass
    return False


def _tame_edge_fallback(wav_path: str, ffmpeg_exe: str,
                        sample_rate: int = DUBBED_SAMPLE_RATE,
                        active_subprocesses: Optional[list] = None) -> None:
    """Reduce brightness/harshness of an edge_tts WAV before mixing.

    HoaiMyNeural is brighter and louder than VieNeu presets. Apply a gentle
    low-pass + −2.5 dB so unavoidable fallback cues blend better with
    surrounding VieNeu audio. Modifies *wav_path* in-place; silently skips
    on any error so the pipeline never stalls.

    Note: called directly (not via run_in_executor) from synthesize_and_fit,
    so it already blocks the event loop synchronously when it runs — a
    pre-existing perf characteristic, out of scope here, but it also means
    Task.cancel() can't interrupt mid-call regardless of active_subprocesses.
    """
    try:
        out = wav_path + ".tamed.wav"
        cmd = [
            ffmpeg_exe, "-i", wav_path,
            "-filter:a", "lowpass=f=8000,volume=-2.5dB",
            "-ar", str(sample_rate), "-ac", "1",
            "-y", out,
        ]
        run_subprocess_tracked(
            cmd, active_subprocesses=active_subprocesses,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
        )
        if os.path.exists(out):
            os.replace(out, wav_path)
    except Exception:
        pass


_SPLIT_PUNCT_RE = re.compile(r"[,;:.!?…]+\s+")


def _find_split_point(text: str) -> Optional[int]:
    """Find an index inside *text* near its midpoint to split it in two.

    Prefers a punctuation boundary closest to the middle; falls back to the
    nearest whitespace. Returns ``None`` when *text* is too short to split
    usefully (avoids producing a near-empty half).
    """
    if len(text) < 20:
        return None
    mid = len(text) / 2
    best_pos: Optional[int] = None
    best_dist: Optional[float] = None
    for m in _SPLIT_PUNCT_RE.finditer(text):
        pos = m.end()
        if 0 < pos < len(text):
            dist = abs(pos - mid)
            if best_dist is None or dist < best_dist:
                best_dist = dist
                best_pos = pos
    if best_pos is not None:
        return best_pos
    for offset in range(int(mid) + 1):
        for cand in (int(mid) - offset, int(mid) + offset):
            if 0 < cand < len(text) and text[cand] == " ":
                return cand + 1
    return None


async def _synthesize_split_cue(
    text: str,
    out_path: str,
    *,
    engine: str,
    voice_directive: Optional["VoiceDirective"],
    voice_name: Optional[str],
    quality_context: Optional[dict],
) -> bool:
    """Split *text* near its midpoint and synthesize both halves with the
    SAME voice (edge_tts fallback disabled for both), concatenating into
    *out_path*.

    Pathologically long sentences are VieNeu's dominant failure mode. This
    rung converts a would-be voice-swap into a same-voice success at the
    cost of one extra prosodic seam — used only by the single-voice lock's
    extended retry ladder, never as a general-purpose feature.
    """
    split_at = _find_split_point(text)
    if split_at is None:
        return False
    part_a = text[:split_at].strip()
    part_b = text[split_at:].strip()
    if not part_a or not part_b:
        return False

    base, ext = os.path.splitext(out_path)
    ext = ext or ".wav"
    path_a = f"{base}_splitA{ext}"
    path_b = f"{base}_splitB{ext}"
    try:
        ok_a = await synthesize_tts(
            part_a, path_a, engine=engine, voice_directive=voice_directive,
            voice_name=voice_name, quality_context=quality_context,
            allow_edge_fallback=False,
        )
        if not ok_a:
            return False
        ok_b = await synthesize_tts(
            part_b, path_b, engine=engine, voice_directive=voice_directive,
            voice_name=voice_name, quality_context=quality_context,
            allow_edge_fallback=False,
        )
        if not ok_b:
            return False

        joined = (
            AudioSegment.from_file(path_a)
            + AudioSegment.silent(duration=60)
            + AudioSegment.from_file(path_b)
        )
        tmp_path = out_path + ".tmp"
        try:
            joined.export(tmp_path, format="wav")
            os.replace(tmp_path, out_path)
        except Exception as e:
            print(f"[ERROR] Atomic export failed in _synthesize_split_cue: {e}", flush=True)
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
            return False
        return os.path.exists(out_path) and os.path.getsize(out_path) > 0
    finally:
        for p in (path_a, path_b):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Per-segment TTS + stretch (shared by CLI and web front-ends)
# ---------------------------------------------------------------------------


# Non-speech annotation markers ([Music], (Applause), {SFX}, 【Nhạc】, ♪...♪),
# tolerant of trailing punctuation an LLM/translator sometimes appends
# (e.g. "[Âm thanh].", "[Vỗ tay]!") and of not being wrapped at both ends by
# the exact same bracket style.
_NON_SPEECH_MARKER_RE = re.compile(r'^[\[\(\{【♪].*[\]\)\}】♪][.!?,:;…]*$', re.DOTALL)


def is_permanently_skippable_cue(text: str, translated_text: str, orig_dur_ms: int) -> bool:
    """True if this cue will NEVER produce TTS audio, regardless of retries.

    Mirrors the early-return conditions in ``synthesize_and_fit`` — callers
    that track "is every cue done yet" (e.g. live-sync's segments_ready vs
    segments_total gate) need this to know a cue is deliberately silent
    on purpose, not stuck. Without it, a cue this function will always skip
    (too short, empty, or a bracketed non-speech marker like [Music]) can
    never flip to "ready", so a ready-count that never reaches the total
    stalls forever waiting for something that will never arrive.

    This only catches DELIBERATE skips knowable in advance from the text
    alone. A cue that looks synthesizable but permanently fails every rung
    of the TTS retry ladder (garbled/unsupported characters, etc.) is a
    separate case — see the completed_indices-based "sealed" handling in
    app/main.py's run_live_sync_job, which covers both alike.
    """
    text = (text or "").strip()
    if not text or len(text) < 2 or orig_dur_ms < 300:
        return True
    translated_text = (translated_text or "").strip()
    if not translated_text:
        return True
    if _NON_SPEECH_MARKER_RE.match(translated_text):
        return True
    return False


async def synthesize_and_fit(
    idx: int,
    segment: dict,
    translated_text: str,
    ffmpeg_exe: str,
    work_dir: str,
    stretch_sem: asyncio.Semaphore,
    engine: str = "vieneu",
    prosody_ctx: "prosody.ProsodyContext | None" = None,
    max_tempo: float = MAX_TEMPO,
    voice_directive: Optional["VoiceDirective"] = None,
    voice_name: Optional[str] = None,
    take_id: int = 0,
    video_id: Optional[str] = None,
    active_subprocesses: Optional[list] = None,
) -> Optional[Tuple[int, int, str, float, dict]]:
    """Synthesize one segment then time-stretch to fit the original slot.

    The TTS step is NOT guarded by a caller semaphore — the pool's internal
    queue already limits concurrency to the number of engines.  Only the
    ffmpeg stretch step is bounded (by *stretch_sem*) to avoid spawning
    dozens of ffmpeg processes at once.

    When *prosody_ctx* is provided, after the stretch the Vietnamese clip is
    energy/loudness-matched to the English original and the English speech
    onset (ms into the slot) is measured for timing alignment.

    Returns ``(start_ms, orig_dur_ms, wav_path, en_onset_ms, fit)`` or ``None``.
    ``fit`` is a dict ``{required_tempo, applied_tempo, exceeded_cap,
    overflow_ms}`` — the per-segment fit signal the refine loop consumes.
    Callers that only need placement read indices 0..3 and ignore ``fit``.
    """
    start_ms = int(segment["start"] * 1000)
    end_ms = int(segment["end"] * 1000)
    orig_dur = end_ms - start_ms
    text = segment["text"].strip()

    if is_permanently_skippable_cue(text, translated_text, orig_dur):
        return None

    clean_text = translated_text.strip()

    selected_voice_name = voice_directive.voice_name if (voice_directive and voice_directive.voice_name) else voice_name
    voice_slug = get_voice_slug(selected_voice_name) if selected_voice_name else None
    # take_id > 0 → MultiTake mode: dùng suffix khác để tránh reuse file take-0
    take_suffix = f"_t{take_id}" if take_id > 0 else ""
    if voice_slug:
        temp_vi_out = os.path.join(work_dir, f"temp_vi_{idx}_{voice_slug}{take_suffix}.wav")
    else:
        temp_vi_out = os.path.join(work_dir, f"temp_vi_{idx}{take_suffix}.wav")

    # quality_context is mutated by synthesize_tts to report engine_used so the
    # caller (and MultiTake retake selection) knows whether the chosen voice or
    # the edge_tts fallback voice actually produced this take.
    quality_ctx: dict = {"work_dir": work_dir, "idx": idx}
    _synth_t0 = time.perf_counter()

    # Validate existing temp WAV file to prevent silent degradation from corrupt files (Task 2.1)
    reuse_ok = False
    if os.path.exists(temp_vi_out) and os.path.getsize(temp_vi_out) > 0:
        try:
            import soundfile as sf
            info = sf.info(temp_vi_out)
            if info.duration > 0:
                reuse_ok = True
        except Exception as e:
            print(f"[WARN] Existing WAV file {temp_vi_out} is invalid/corrupt ({e}). Deleting.", flush=True)
            try:
                os.remove(temp_vi_out)
            except Exception:
                pass

    from_persistent_cache = False
    tts_success = False

    if reuse_ok:
        tts_success = True
    else:
        # Check persistent TTS cue cache tier (Task 2.2)
        if video_id:
            from app.cache import get_cached_tts_cue
            cached_path = get_cached_tts_cue(DOWNLOADS_DIR, video_id, clean_text, voice_slug, engine)
            if cached_path:
                import shutil
                try:
                    shutil.copyfile(cached_path, temp_vi_out)
                    # Validate copied file to be sure
                    import soundfile as sf
                    info = sf.info(temp_vi_out)
                    if info.duration > 0:
                        tts_success = True
                        from_persistent_cache = True
                        quality_ctx["engine_used"] = "vieneu" # Default to vieneu
                        print(f"[CACHE-HIT] TTS cue cache hit for segment {idx} (video_id={video_id})", flush=True)
                except Exception as e:
                    print(f"[WARN] Failed to use cached WAV for segment {idx}: {e}", flush=True)
                    if os.path.exists(temp_vi_out):
                        try:
                            os.remove(temp_vi_out)
                        except Exception:
                            pass

        if not tts_success:
            # Lazy text repair: normalize once (fast, sync), call LLM only on-demand
            # inside the retry loop. Segments that succeed on first VieNeu attempt
            # pay zero LLM overhead.
            from app.tts_text_repair import normalize_for_tts, llm_repair_text, apply_acronym_glossary
            # Applied first (before normalize_for_tts's naive all-caps
            # hyphenation) so a user-customized reading like "AI" -> "êi ai"
            # takes priority — anything left over still falls through to the
            # old letter-by-letter fallback unchanged.
            _glossed_text = apply_acronym_glossary(translated_text, load_acronym_glossary())
            _norm = normalize_for_tts(_glossed_text)  # compute once, reuse

            _voice_lock = single_voice_lock_enabled()
            # Default 3 VieNeu retries (5 under the single-voice lock, so the full
            # text-repair ladder — normalize → simplify → shorten — runs before
            # any same-voice fallback rung is needed). Set VIENEU_RETRIES to
            # override either default.
            _default_retries = "5" if _voice_lock else "3"
            _vieneu_retries = max(1, int(os.environ.get("VIENEU_RETRIES", _default_retries)))
            _disable_edge = os.environ.get("DISABLE_EDGE_TTS_FALLBACK", "").strip() in ("1", "true", "yes")
            # Under the single-voice lock, edge_tts is never the automatic last
            # rung of this loop — it's only permitted afterwards, once the
            # extended same-voice ladder (split-cue + pool recycle) is exhausted.
            _total = _vieneu_retries if (_disable_edge or _voice_lock) else _vieneu_retries + 1
            _last_text = translated_text
            for _retry in range(_total):
                _allow_fallback = (not _disable_edge) and (not _voice_lock) and (_retry >= _vieneu_retries)

                # Text ladder: LLM repair only when really needed (retry 3+).
                # Every rung (including the very first attempt) starts from
                # _glossed_text, not raw translated_text — otherwise a
                # user-customized acronym reading would only ever apply
                # starting on retry 1+, missing the common case where VieNeu
                # succeeds on the first try but mispronounces the acronym.
                if _retry == 0:
                    _text = _glossed_text
                elif _retry <= 2:
                    _text = _norm
                elif _retry == 3:
                    _text = await llm_repair_text(_glossed_text, style="simplify")
                elif _retry == 4:
                    _text = await llm_repair_text(_glossed_text, style="shorten")
                else:
                    _text = _norm
                _last_text = _text

                ok = await synthesize_tts(
                    _text,
                    temp_vi_out,
                    engine=engine,
                    voice_directive=voice_directive,
                    voice_name=voice_name,
                    quality_context=quality_ctx,
                    allow_edge_fallback=_allow_fallback,
                )
                if ok:
                    tts_success = True
                    break
                if _retry < _total - 1:
                    # Short sleep for text-issue retries; longer only for pool recovery.
                    _retry_sleep = 0.2 if _retry == 0 else (0.3 if _retry == 1 else 0.5 * (_retry - 1))
                    await asyncio.sleep(_retry_sleep)

            # Extended same-voice rungs (single-voice lock only). Long
            # pathological sentences are VieNeu's dominant failure mode: try
            # splitting the sentence in two (same voice, no fallback), then one
            # more attempt against a freshly recycled pool, before permitting the
            # edge_tts last resort below.
            if not tts_success and _voice_lock:
                split_ok = await _synthesize_split_cue(
                    _last_text, temp_vi_out,
                    engine=engine, voice_directive=voice_directive,
                    voice_name=voice_name, quality_context=quality_ctx,
                )
                if split_ok:
                    tts_success = True
                else:
                    _handle_broken_pool()
                    ok = await synthesize_tts(
                        _norm, temp_vi_out, engine=engine, voice_directive=voice_directive,
                        voice_name=voice_name, quality_context=quality_ctx,
                        allow_edge_fallback=False,
                    )
                    tts_success = ok

                if not tts_success and not _disable_edge:
                    print(
                        f"[WARN][VOICE-DRIFT] segment {idx}: mọi rung cùng giọng đã cạn "
                        f"(text-repair + split-cue + pool recycle) — dùng edge_tts "
                        f"(giọng KHÁC narrator) làm phương án cuối cùng.",
                        flush=True,
                    )
                    ok = await synthesize_tts(
                        translated_text, temp_vi_out, engine=engine, voice_directive=voice_directive,
                        voice_name=voice_name, quality_context=quality_ctx, allow_edge_fallback=True,
                    )
                    tts_success = ok

            if not tts_success:
                record_tts_quality_event(
                    work_dir,
                    {"idx": idx, "event": "cue_failed", "text_preview": translated_text[:80]},
                )
                print(
                    f"[ERROR] segment {idx} — tất cả {_total} TTS attempt thất bại. "
                    f"Text gốc: {translated_text[:80]!r}",
                    flush=True,
                )

    _synth_ms = (time.perf_counter() - _synth_t0) * 1000.0

    if not tts_success or not os.path.exists(temp_vi_out):
        return None

    # edge_tts produces MP3; convert to WAV before stretching.
    if temp_vi_out.endswith(".mp3"):
        if voice_slug:
            wav_path = os.path.join(work_dir, f"temp_vi_{idx}_{voice_slug}{take_suffix}_conv.wav")
        else:
            wav_path = os.path.join(work_dir, f"temp_vi_{idx}{take_suffix}_conv.wav")
        cmd = [
            ffmpeg_exe, "-i", temp_vi_out,
            "-ar", str(DUBBED_SAMPLE_RATE), "-ac", "1",
            "-y", wav_path,
        ]
        # Popen-based (via run_in_executor), not asyncio.create_subprocess_exec
        # — standardized on the same proven approach used everywhere else in
        # the pipeline (see run_subprocess_tracked's own docstring for why
        # create_subprocess_exec is avoided on this project's Windows target).
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(
            None, lambda: run_subprocess_tracked(
                cmd, active_subprocesses=active_subprocesses,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        )
        try:
            os.remove(temp_vi_out)
        except Exception:
            pass
        temp_vi_out = wav_path
        if not os.path.exists(temp_vi_out):
            return None

    # Save raw WAV to persistent cache if cache is enabled and it wasn't a cache hit (Task 2.2)
    if tts_success and not from_persistent_cache and not reuse_ok and video_id:
        from app.cache import save_tts_cue_cache
        save_tts_cue_cache(DOWNLOADS_DIR, video_id, clean_text, voice_slug, quality_ctx.get("engine_used") or engine, temp_vi_out)

    # Part C: attenuate edge_tts cues — HoaiMyNeural is brighter than VieNeu.
    # Also skip per-segment prosody boost to avoid further amplification of a
    # cue that already used the wrong voice.
    _used_edge = quality_ctx.get("engine_used") == "edge_tts"
    if _used_edge:
        _tame_edge_fallback(temp_vi_out, ffmpeg_exe, active_subprocesses=active_subprocesses)

    # Class-based tempo caps (P4)
    from app.cinematic_models import LipSyncClass, LIP_SYNC_TEMPO_CAP
    class_val = segment.get("lip_sync_class", LipSyncClass.NARRATION.value)
    cap = LIP_SYNC_TEMPO_CAP.get(LipSyncClass(class_val), max_tempo)
    if LipSyncClass(class_val) == LipSyncClass.NARRATION:
        default_narration_cap = 1.30 if is_cinematic_quality_enabled() else 1.50
        narration_cap = float(os.environ.get("TTS_NARRATION_TEMPO_CAP", str(default_narration_cap)))
        effective_max_tempo = min(cap, narration_cap)
    else:
        effective_max_tempo = cap

    async with stretch_sem:
        loop = asyncio.get_running_loop()
        # Skip prosody loudness/emphasis for edge_tts fallback cues.
        effective_prosody_ctx = None if _used_edge else prosody_ctx
        result = await loop.run_in_executor(
            None, prosody._stretch_then_prosody,
            temp_vi_out, orig_dur, ffmpeg_exe, effective_max_tempo, DUBBED_SAMPLE_RATE,
            segment, effective_prosody_ctx, voice_directive, active_subprocesses,
        )

    if result is None:
        return None

    result_path, seg_orig_dur, en_onset_ms, required_tempo, applied_tempo = result
    fit = {
        "required_tempo": required_tempo,
        "applied_tempo": applied_tempo,
        # Couldn't fit even at max stretch → reads rushed; the refine loop
        # re-translates these shorter.
        "exceeded_cap": required_tempo > applied_tempo + 1e-3,
        "overflow_ms": int(max(0.0, (required_tempo - 1.0) * seg_orig_dur)),
        # Which TTS engine produced this take. "edge_tts" means the narrator
        # voice was swapped for the fallback — retake selection must not keep it
        # over a "vieneu" take. Empty when the WAV was reused from cache.
        "engine_used": quality_ctx.get("engine_used"),
        # Wall-clock ms spent acquiring the TTS WAV (retries + fallback rungs
        # included; ~0 when reused from an on-disk cache hit). Latency audit
        # signal — consumed by StageTimer.add_synth_ms in dubbing.py.
        "synth_ms": round(_synth_ms, 1),
    }
    return (start_ms, seg_orig_dur, result_path, en_onset_ms, fit)


# ---------------------------------------------------------------------------
# Time-stretching
# ---------------------------------------------------------------------------

def check_and_stretch(
    wav_path: str,
    orig_dur_ms: int,
    ffmpeg_exe: str,
    max_tempo: float = MAX_TEMPO,
    sample_rate: int = DUBBED_SAMPLE_RATE,
    voice_directive=None,
    active_subprocesses: Optional[list] = None,
) -> Optional[Tuple[str, int, float, float]]:
    """Trim silence, then time-stretch *wav_path* to fit *orig_dur_ms*.

    Returns ``(wav_path, orig_dur_ms, required_tempo, applied_tempo)`` on
    success, or ``None`` on error. The file is modified **in-place**.

    ``required_tempo`` = ``vi_dur / orig_dur_ms`` (the tempo that WOULD be
    needed to make the Vietnamese clip fit exactly). ``applied_tempo`` is what
    actually got used (capped at *max_tempo*). When ``required_tempo`` exceeds
    ``applied_tempo`` the segment couldn't fit and reads rushed — this is the
    fit signal the refine loop watches.
    """
    try:
        vi_sound = AudioSegment.from_file(wav_path)
        original_len_ms = len(vi_sound)
        default_padding = 80 if is_cinematic_quality_enabled() else 25
        padding_ms = int(os.environ.get("TTS_TRIM_PAD_MS", str(default_padding)))
        vi_sound = trim_silence(vi_sound, silence_thresh=-40, chunk_size=10, padding_ms=padding_ms)
        # >10ms is smaller than the padding_ms this same trim already leaves
        # in place (25-80ms) — below that, trimming changed nothing audible
        # and rewriting the WAV to disk would be a wasted export+IO per cue.
        trim_changed = abs(len(vi_sound) - original_len_ms) > 10

        vi_dur = len(vi_sound)
        required_tempo = (vi_dur / orig_dur_ms) if orig_dur_ms > 0 else 1.0
        applied_tempo = 1.0
        if vi_dur > orig_dur_ms:
            speed = required_tempo
            if speed > max_tempo:
                speed = max_tempo
            applied_tempo = speed

        # Pitch shifting (P2)
        pitch_factor = 1.0
        if voice_directive is not None:
            semitones = getattr(voice_directive, "pitch_shift_semitones", 0.0)
            if semitones != 0.0:
                pitch_factor = 2 ** (semitones / 12)

        # Include a sample-rate mismatch so EVERY cue goes through the SAME
        # ffmpeg aresample pass, not just cues that also need stretching.
        # VieNeu always synthesizes at 48kHz; without this, a cue that
        # happens to already fit its slot skipped ffmpeg entirely and kept
        # its 48kHz WAV, which live-sync's TimelineAccumulator would then
        # downsample via pydub's low-quality audioop.ratecv (linear
        # interpolation, no anti-alias) — while the ADJACENT cue (stretched)
        # went through ffmpeg's higher-quality aresample. Two different
        # resamplers on neighboring cues is a real, audible timbre
        # difference ("sounds like two people"), not just a hypothesis.
        needs_ffmpeg = vi_dur > orig_dur_ms or pitch_factor != 1.0 or vi_sound.frame_rate != sample_rate

        # Only rewrite the WAV when the trim actually moved the boundary, or
        # an ffmpeg pass is about to run and needs the trimmed audio on disk
        # first (its filter reads wav_path, not the in-memory AudioSegment).
        if trim_changed or needs_ffmpeg:
            tmp_path = wav_path + ".tmp"
            try:
                vi_sound.export(tmp_path, format="wav")
                os.replace(tmp_path, wav_path)
            except Exception as e:
                print(f"[ERROR] Atomic export failed in check_and_stretch: {e}", flush=True)
                if os.path.exists(tmp_path):
                    try: os.remove(tmp_path)
                    except Exception: pass
                raise

        if needs_ffmpeg:
            speed_ratio = applied_tempo / pitch_factor
            filters = []
            if pitch_factor != 1.0:
                filters.append(f"asetrate={sample_rate}*{pitch_factor}")
            if speed_ratio != 1.0:
                if speed_ratio < 0.5:
                    filters.append("atempo=0.5")
                elif speed_ratio > 2.0:
                    r = speed_ratio
                    while r > 2.0:
                        filters.append("atempo=2.0")
                        r /= 2.0
                    filters.append(f"atempo={r}")
                else:
                    filters.append(f"atempo={speed_ratio}")
            else:
                filters.append(f"aresample={sample_rate}")

            filter_str = ",".join(filters)
            stretched = wav_path + ".stretched.wav"
            cmd = [
                ffmpeg_exe, "-i", wav_path,
                "-filter:a", filter_str,
                "-ar", str(sample_rate), "-ac", "1",
                "-y", stretched,
            ]
            run_subprocess_tracked(
                cmd, active_subprocesses=active_subprocesses,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            if os.path.exists(stretched):
                try:
                    os.replace(stretched, wav_path)
                except Exception as e:
                    print(f"[ERROR] Failed to replace stretched WAV atomically: {e}", flush=True)
                    if os.path.exists(stretched):
                        try: os.remove(stretched)
                        except Exception: pass

        return (wav_path, orig_dur_ms, required_tempo, applied_tempo)
    except Exception as e:
        print(f"[ERROR] check_and_stretch: {e}", flush=True)
        # Stretch failed but TTS succeeded — return un-stretched WAV rather than
        # dropping the segment entirely. Timing will be slightly off but the
        # listener gets audio instead of silence.
        if os.path.exists(wav_path) and os.path.getsize(wav_path) > 0:
            try:
                vi_dur_fb = len(AudioSegment.from_file(wav_path))
                return (wav_path, vi_dur_fb, 1.0, 1.0)
            except Exception:
                pass
        return None


# ---------------------------------------------------------------------------
# Overlay with anti-drift timing
# ---------------------------------------------------------------------------

def compute_anti_drift_placement(
    start_ms: int,
    orig_dur_ms: int,
    vi_dur_ms: int,
    en_onset_ms: float,
    last_end_ms: int,
    min_gap_ms: int = 0,
) -> Tuple[int, str]:
    """Pure anti-drift placement decision for ONE clip on a growing timeline.

    Returns ``(actual_start_ms, shift_reason)``. Shared between the batch
    overlay (`overlay_segments`) and live-sync's TimelineAccumulator so both
    paths place audio with identical no-overlap semantics:

    - Gap case (``start_ms >= last_end_ms + min_gap_ms``): snap to the
      original start, then nudge forward by the English speech onset — but
      clamped to the slot's own slack so the clip still ends inside its
      original slot and no drift cascades to the next segment.
    - Overlap case: shift forward to exactly ``last_end_ms + min_gap_ms`` —
      the minimum move that avoids overlapping the previously placed clip.
      *min_gap_ms* > 0 inserts a small breathing pause between butted cues;
      the batch path passes 0 (its output mixes over the original audio bed,
      which masks seams), live-sync passes a small positive value because a
      dry narration track with zero inter-cue gap reads as breathless.
    """
    if start_ms >= last_end_ms + min_gap_ms:
        slack = max(0, orig_dur_ms - vi_dur_ms)
        onset = int(max(0.0, min(en_onset_ms, float(slack))))
        return start_ms + onset, ("snap" if onset == 0 else "onset_nudge")
    return last_end_ms + min_gap_ms, "overlap_shift"


def overlay_segments(
    dubbed_audio: AudioSegment,
    valid_results: list,
    keep_selected_wav: bool = False,
) -> Tuple[AudioSegment, int, int, list[dict]]:
    """Place TTS segments onto *dubbed_audio* with anti-drift snap logic.

    *valid_results* is a sorted list of ``(start_ms, orig_dur_ms, wav_path)`` or
    ``(start_ms, orig_dur_ms, wav_path, en_onset_ms)`` or
    ``(start_ms, orig_dur_ms, wav_path, en_onset_ms, fit, idx)``.

    **Anti-drift rules:**
    1. If the current segment's original start is *after* `last_end_ms` (there
       is a gap / pause), **snap to the original start** — don't let previous
       drift carry over. With an onset, shift forward into the slot by the
       English speech onset, but never past the slot's own end.
    2. If it would overlap, shift forward to `last_end_ms` — but only the
       minimum needed.
    3. Never place beyond the track length.

    Returns ``(dubbed_audio, count, overlap_shifts, placements)``.
    """
    count = 0
    last_end_ms = 0
    overlap_shifts = 0
    placements = []
    prev_orig_end = -999999

    # Phase 5: Timeline Solver (kích hoạt bằng TIMELINE_SOLVER=1)
    _use_solver = False
    _solver_plan: dict = {}
    try:
        from app.timeline_solver import is_enabled as _ts_enabled, TimelineSlot, solve_timeline as _solve_tl
        if _ts_enabled():
            _use_solver = True
            # Đọc vi_dur trước từng item (cần đọc file thật)
            _pre_slots = []
            _wav_dur_cache: dict = {}
            for _item in valid_results:
                if len(_item) < 3:
                    continue
                _wav = _item[2]
                try:
                    _snd = AudioSegment.from_file(_wav)
                    _wav_dur_cache[_wav] = len(_snd)
                except Exception:
                    _wav_dur_cache[_wav] = int(_item[1])
                _en_onset = float(_item[3]) if len(_item) > 3 else 0.0
                _idx_v = _item[5] if len(_item) > 5 else None
                _pre_slots.append(TimelineSlot(
                    idx=_idx_v if _idx_v is not None else len(_pre_slots),
                    seg_start_ms=int(_item[0]),
                    seg_end_ms=int(_item[0]) + int(_item[1]),
                    vi_dur_ms=_wav_dur_cache[_wav],
                    en_onset_ms=_en_onset,
                ))
            _solver_placements = _solve_tl(_pre_slots, len(dubbed_audio))
            _solver_plan = {p["idx"]: p for p in _solver_placements}
    except Exception as _ts_exc:
        print(f"[WARN] timeline_solver fail-open: {_ts_exc}", flush=True)
        _use_solver = False

    for item in valid_results:
        start_ms, orig_dur, wav_path = item[0], item[1], item[2]
        en_onset_ms = item[3] if len(item) > 3 else 0.0
        item_idx = item[5] if len(item) > 5 else None
        try:
            vi_sound = AudioSegment.from_file(wav_path)
            if is_cinematic_quality_enabled():
                gap = start_ms - prev_orig_end if prev_orig_end >= 0 else start_ms
                fade_in_len = 20 if gap < 150 else 50
                fade_out_len = 20
                vi_sound = vi_sound.fade_in(fade_in_len).fade_out(fade_out_len)
            else:
                vi_sound = vi_sound.fade_in(20).fade_out(20)
            prev_orig_end = start_ms + orig_dur
            vi_dur = len(vi_sound)

            if _use_solver and item_idx is not None and item_idx in _solver_plan:
                sp = _solver_plan[item_idx]
                actual_start = max(0, min(sp["start_ms"], len(dubbed_audio) - vi_dur))
                shift_reason = sp.get("shift_reason", "solver_shift")
                if actual_start != start_ms:
                    overlap_shifts += 1
            else:
                actual_start, shift_reason = compute_anti_drift_placement(
                    start_ms, orig_dur, vi_dur, en_onset_ms, last_end_ms, min_gap_ms=0,
                )
                if shift_reason == "overlap_shift":
                    overlap_shifts += 1

            # Tail overflow: extend track instead of truncating so the last
            # segments are never silently clipped mid-sentence.
            if actual_start + vi_dur > len(dubbed_audio):
                _tail_ext = actual_start + vi_dur - len(dubbed_audio) + 500
                dubbed_audio = dubbed_audio + AudioSegment.silent(
                    duration=_tail_ext, frame_rate=dubbed_audio.frame_rate
                )

            dubbed_audio = dubbed_audio.overlay(vi_sound, position=actual_start)
            last_end_ms = actual_start + vi_dur
            count += 1

            # Track placements for subtitle alignment
            pl: dict = {
                "idx": item_idx,
                "start_ms": actual_start,
                "end_ms": last_end_ms,
                "wav_dur_ms": vi_dur,
                "shift_reason": shift_reason,
            }
            # Phase 3: giữ đường dẫn WAV trước cleanup để Critic có thể score
            if keep_selected_wav:
                pl["wav_path"] = wav_path
            placements.append(pl)
        except Exception as _ov_err:
            print(f"[WARN] overlay_segments: bỏ qua segment idx={item_idx}: {_ov_err}", flush=True)

        # Cleanup temp WAV (bỏ qua nếu Critic cần giữ)
        if not keep_selected_wav:
            try:
                os.remove(wav_path)
            except Exception:
                pass

    return dubbed_audio, count, overlap_shifts, placements


# ---------------------------------------------------------------------------
# Phase 3 — Naturalness score nhanh từ fit data (không cần stem WAV)
# Dùng trước overlay để chọn take tốt nhất.
# ---------------------------------------------------------------------------

def score_lite_naturalness(fit: Optional[dict]) -> float:
    """Điểm tự nhiên nhanh từ fit dict (isochrony + tone_health + fit_success).

    Trả 0–1. fit=None hoặc thiếu key → 0.5 (neutral, không phạt không thưởng).
    """
    if not fit or not isinstance(fit, dict):
        return 0.5
    app_tempo = float(fit.get("applied_tempo") or 1.0)
    exceeded = bool(fit.get("exceeded_cap", False))

    isochrony = float(min(1.0, max(0.0, 1.0 - (app_tempo - 1.0) / 0.5)))
    if app_tempo <= 1.1:
        tone_health = 1.0
    elif app_tempo <= 1.3:
        tone_health = 1.0 - (app_tempo - 1.1) / 0.2 * 0.2
    else:
        tone_health = max(0.0, 0.8 - (app_tempo - 1.3) / 0.2 * 0.4)
    fit_success = 0.0 if exceeded else 1.0

    return float(0.40 * isochrony + 0.30 * tone_health + 0.30 * fit_success)


def score_take_audio(fit: Optional[dict], wav_path: str, en_slice, ctx) -> float:
    """Chấm điểm chất lượng âm thanh thật của file WAV đầu ra (clipping, duration error, energy correlation, silence)."""
    if not os.path.exists(wav_path):
        return 0.0
    try:
        import soundfile as sf
        import numpy as np
        data, sr = sf.read(wav_path, dtype="float32", always_2d=False)
        if data.ndim == 2:
            data = data.mean(axis=1)
    except Exception:
        return 0.0

    if len(data) == 0:
        return 0.0

    # 1. Clipping ratio
    clipping_ratio = float(np.mean(np.abs(data) >= 0.99))
    score_clipping = max(0.0, 1.0 - clipping_ratio * 50.0)

    # 2. Duration error
    orig_dur_s = len(en_slice) / ctx.sr if (en_slice is not None and len(en_slice) > 0 and ctx is not None) else 0.0
    if orig_dur_s > 0:
        actual_dur_s = len(data) / sr
        duration_error = abs(actual_dur_s - orig_dur_s)
        score_dur = max(0.0, 1.0 - duration_error / 0.5)
    else:
        score_dur = 1.0

    # 3. Energy correlation
    from app.prosody import energy_envelope
    try:
        env_en = energy_envelope(en_slice, ctx.sr) if (en_slice is not None and len(en_slice) > 0 and ctx is not None) else np.array([])
        env_vi = energy_envelope(data, sr)
        if len(env_en) >= 3 and len(env_vi) >= 3:
            n_points = max(5, len(env_en))
            x_en = np.linspace(0, 1, len(env_en))
            x_vi = np.linspace(0, 1, len(env_vi))
            x_new = np.linspace(0, 1, n_points)
            env_en_res = np.interp(x_new, x_en, env_en)
            env_vi_res = np.interp(x_new, x_vi, env_vi)

            std_en = np.std(env_en_res)
            std_vi = np.std(env_vi_res)
            if std_en > 1e-6 and std_vi > 1e-6:
                corr = np.corrcoef(env_en_res, env_vi_res)[0, 1]
                if np.isnan(corr):
                    corr = 0.0
            else:
                corr = 1.0 if (std_en <= 1e-6 and std_vi <= 1e-6) else 0.0
            score_corr = max(0.0, corr)
        else:
            score_corr = 0.5
    except Exception:
        score_corr = 0.5

    # 4. Silence anomaly
    max_en = np.max(np.abs(en_slice)) if (en_slice is not None and len(en_slice) > 0) else 0.0
    max_vi = np.max(np.abs(data))
    if max_en > 0.01 and max_vi < 0.005:
        score_silence = 0.0
    else:
        score_silence = 1.0

    score_audio = 0.5 * score_corr + 0.3 * score_dur + 0.2 * score_clipping
    return score_audio * score_silence


def fit_needs_quality_retake(fit: Optional[dict], threshold: float = 0.55) -> bool:
    if not fit or not isinstance(fit, dict):
        return False
    return score_lite_naturalness(fit) < threshold


def record_tts_quality_event(work_dir: str, event: dict) -> str:
    path = os.path.join(work_dir, "tts_quality_events.jsonl")
    payload = dict(event)
    payload.setdefault("time", time.time())
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=False) + "\n")
    return path


def load_tts_quality_events(work_dir: str) -> list[dict]:
    path = os.path.join(work_dir, "tts_quality_events.jsonl")
    if not os.path.exists(path):
        return []
    events: list[dict] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return events


def summarize_tts_quality_events(work_dir: str) -> dict:
    events = load_tts_quality_events(work_dir)
    return {
        "tts_quality_event_count": len(events),
        "tts_fallback_count": sum(1 for e in events if e.get("event") == "fallback"),
        "tts_retake_count": sum(1 for e in events if e.get("event") == "retake"),
        "tts_cue_failed_count": sum(1 for e in events if e.get("event") == "cue_failed"),
    }


# ---------------------------------------------------------------------------
# Sidechain ducking FFmpeg filter
# ---------------------------------------------------------------------------

SIDECHAIN_FILTER = (
    "[0:a]volume=0.15[orig];"
    "[1:a]volume=1.8,asplit=2[vi][sc];"
    "[orig][sc]sidechaincompress=threshold=0.05:ratio=8:attack=15:release=400[duck];"
    "[duck][vi]amix=inputs=2:duration=first,loudnorm=I=-16:tp=-1.0,alimiter=limit=-0.5dB[a]"
)


# ---------------------------------------------------------------------------
# Manual translation I/O
# ---------------------------------------------------------------------------

def export_transcript_en(segments: list[dict], outfile: str) -> None:
    """Write numbered English transcript lines to *outfile*.

    Format:  ``[1] Hello and welcome to this lecture.``
    """
    with open(outfile, "w", encoding="utf-8") as f:
        for i, seg in enumerate(segments, 1):
            f.write(f"[{i}] {seg['text'].strip()}\n")


# ---------------------------------------------------------------------------
# Coding-mode glossary: correct Google Translate's common mistranslations
# for technical terms observed in practice.
# Format: (wrong_vi_pattern_regex, correct_term)
# ---------------------------------------------------------------------------
TECH_GLOSSARY: list[tuple[str, str]] = [
    # Claude-specific
    (r"\bmã\s+Claude\b", "Claude Code"),
    (r"\bClaude\s+code\b", "Claude Code"),
    # Git/workflow terms
    (r"\bcam\s+kết\b", "commit"),
    (r"\bnhánh\s+chính\b", "main branch"),
    (r"\bcạnh\s+tranh\b(?=\s+merge|\s+pull)", "merge conflict"),
    # Agent terms
    (r"\bđại\s+lý\s+phụ\b", "sub-agent"),
    (r"\bđại\s+lý\b(?!\s+(?:bảo\s+hiểm|du\s+lịch|bất\s+động))", "agent"),
    (r"\btác\s+nhân\b", "agent"),
    # Common dev terms Google mangles
    (r"\bkho\s+lưu\s+trữ\b", "repository"),
    (r"\bthư\s+viện\b(?=\s+(?:mã|code|phần\s+mềm))", "library"),
    (r"\bgỡ\s+lỗi\b", "debug"),
    (r"\btriển\s+khai\b(?=\s+(?:code|mã|ứng\s+dụng))", "deploy"),
    (r"\bxây\s+dựng\b(?=\s+(?:code|mã|dự\s+án))", "build"),
    (r"\bkiểm\s+tra\b(?=\s+(?:đơn\s+vị|tích\s+hợp))", "test"),
    (r"\bkhung\s+làm\s+việc\b", "framework"),
    (r"\bphần\s+mềm\s+trung\s+gian\b", "middleware"),
    (r"\bcơ\s+sở\s+dữ\s+liệu\b(?=\s+(?:quan\s+hệ|SQL|NoSQL))", "database"),
    (r"\bdòng\s+lệnh\b", "command line"),
    (r"\bgiao\s+diện\s+lập\s+trình\b", "API"),
    (r"\bđiểm\s+cuối\b", "endpoint"),
    (r"\bphần\s+phụ\s+thuộc\b", "dependency"),
]


def apply_tech_glossary(vi_text: str) -> str:
    """Sửa lỗi dịch thuật ngữ kỹ thuật của Google Translate (chỉ dùng trong coding mode).

    Áp regex substitution theo ``TECH_GLOSSARY``; không phụ trợ ML. An toàn
    cho văn bản thường — chỉ bắt các mẫu đặc thù và bảo toàn hoa thường.
    """
    for pattern, replacement in TECH_GLOSSARY:
        vi_text = re.sub(pattern, replacement, vi_text, flags=re.IGNORECASE)
    return vi_text


# ---------------------------------------------------------------------------
# User-customizable acronym pronunciation glossary (fixes TTS mispronouncing
# English acronyms left untranslated in the Vietnamese text, e.g. VieNeu
# reading "AI" as if it were the number 150). Different from TECH_GLOSSARY
# above: that one corrects mistranslated Vietnamese back to English; this one
# spells an acronym OUT phonetically so the TTS engine reads it correctly.
# ---------------------------------------------------------------------------
DEFAULT_ACRONYM_GLOSSARY: dict[str, str] = {
    "AI": "êi ai",
    "CLI": "xê lờ i",
}


def load_acronym_glossary(base_dir: Optional[str] = None) -> dict[str, str]:
    """Merge DEFAULT_ACRONYM_GLOSSARY with the user-managed
    custom_acronym_glossary.json (custom entries override defaults on key
    collision) — mirrors how list_preset_voices merges custom_voices.json
    over the built-in presets.

    *base_dir* defaults to the repo root (same directory as
    custom_voices.json); overridable for tests.
    """
    glossary = dict(DEFAULT_ACRONYM_GLOSSARY)
    if base_dir is None:
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    custom_path = os.path.join(base_dir, "custom_acronym_glossary.json")
    if os.path.exists(custom_path):
        try:
            with open(custom_path, encoding="utf-8") as f:
                custom = json.load(f)
            glossary.update(custom)
        except Exception as e:
            print(f"[WARN] Failed to load custom_acronym_glossary.json: {e}", flush=True)
    return glossary


_PROMPT_TEMPLATES: dict[str, str] = {
    "default": (
        "Dịch các câu sau sang tiếng Việt nói tự nhiên, dùng để lồng tiếng video.\n"
        "Quy tắc:\n"
        "- Giữ nguyên mã [n] ở đầu mỗi dòng.\n"
        "- Mỗi câu dịch PHẢI NGẮN GỌN, tối đa bằng hoặc ngắn hơn câu gốc tiếng Anh "
        "(để khớp thời lượng khi lồng tiếng).\n"
        "- Dùng ngôn ngữ nói tự nhiên, tránh văn viết cứng nhắc.\n"
        "- Không thêm giải thích, ghi chú, hay nội dung ngoài bản dịch.\n"
        "- Thuật ngữ kỹ thuật giữ nguyên tiếng Anh nếu phổ biến (ví dụ: API, server, cloud).\n\n"
        "Bắt đầu dịch:\n\n"
    ),
    "education": (
        "Dịch các câu sau sang tiếng Việt rõ ràng, súc tích, phù hợp lồng tiếng bài giảng học thuật.\n"
        "Quy tắc:\n"
        "- Giữ nguyên mã [n] ở đầu mỗi dòng.\n"
        "- Mỗi câu dịch PHẢI NGẮN GỌN, không dài hơn câu gốc.\n"
        "- Giải thích thuật ngữ chuyên ngành bằng cách chú thích ngắn trong ngoặc khi cần.\n"
        "- Dùng văn phong giảng dạy: dễ hiểu, trực tiếp, không hoa mỹ.\n"
        "- Không thêm nội dung ngoài bản dịch.\n\n"
        "Bắt đầu dịch:\n\n"
    ),
    "coding": (
        "Dịch các câu sau sang tiếng Việt, dùng để lồng tiếng video hướng dẫn lập trình.\n"
        "Quy tắc:\n"
        "- Giữ nguyên mã [n] ở đầu mỗi dòng.\n"
        "- Mỗi câu dịch PHẢI NGẮN GỌN, không dài hơn câu gốc.\n"
        "- GIỮ NGUYÊN tiếng Anh các thuật ngữ kỹ thuật: function, variable, class, method, "
        "commit, branch, merge, deploy, build, test, debug, API, endpoint, framework, "
        "middleware, repository, dependency, pipeline, container, runtime, token, "
        "prompt, agent, sub-agent, Claude Code, workflow, refactor, lint, type.\n"
        "- Không Việt hoá tên riêng công nghệ: React, Vue, FastAPI, Docker, Git, v.v.\n"
        "- Không thêm nội dung ngoài bản dịch.\n\n"
        "Bắt đầu dịch:\n\n"
    ),
    "documentary": (
        "Dịch các câu sau sang tiếng Việt theo phong cách thuyết minh phim tài liệu.\n"
        "Quy tắc:\n"
        "- Giữ nguyên mã [n] ở đầu mỗi dòng.\n"
        "- Mỗi câu dịch PHẢI NGẮN GỌN, không dài hơn câu gốc (khớp nhịp lồng tiếng).\n"
        "- Văn phong truyền cảm, giàu hình ảnh, như người kể chuyện — tránh khô khan.\n"
        "- Dùng câu chủ động, nhịp điệu tự nhiên khi đọc thành tiếng.\n"
        "- Giữ nguyên tên riêng, địa danh, danh từ riêng.\n"
        "- Không thêm nội dung ngoài bản dịch.\n\n"
        "Bắt đầu dịch:\n\n"
    ),
    "drama": (
        "Dịch các câu thoại sau sang tiếng Việt để LỒNG TIẾNG PHIM/TRUYỀN HÌNH.\n"
        "Quy tắc:\n"
        "- Giữ nguyên mã [n] ở đầu mỗi dòng.\n"
        "- Mỗi câu PHẢI NGẮN GỌN, không dài hơn câu gốc (khớp khẩu hình).\n"
        "- Tiếng Việt nói TỰ NHIÊN như diễn viên đang diễn, đúng cảm xúc câu thoại.\n"
        "- Giữ ĐẠI TỪ XƯNG HÔ nhất quán theo quan hệ nhân vật "
        "(tôi/anh/em/ông/bà/cô/chú/mày/tao...), tránh đổi xưng hô giữa chừng.\n"
        "- Ưu tiên khẩu ngữ đời thường, tránh văn dịch cứng nhắc.\n"
        "- Giữ nguyên tên riêng nhân vật, địa danh.\n"
        "- Không thêm nội dung ngoài bản dịch.\n\n"
        "Bắt đầu dịch:\n\n"
    ),
}


def write_prompt_dich(outfile: str, mode: str = "default") -> None:
    """Ghi PROMPT_DICH.txt với template phù hợp *mode* (default/education/coding/documentary)."""
    prompt = _PROMPT_TEMPLATES.get(mode, _PROMPT_TEMPLATES["default"])
    with open(outfile, "w", encoding="utf-8") as f:
        f.write(prompt)


def write_bilingual_srt(out_path: str, segments: list, translations_vi: list[str]) -> None:
    """Xuất phụ đề tiếng Việt màu vàng ra file *out_path* theo chuẩn SRT.

    Mỗi block gồm: số thứ tự, timecode ``HH:MM:SS,mmm --> HH:MM:SS,mmm``,
    và dòng phụ đề tiếng Việt màu vàng. Dùng stdlib thuần.
    """

    def _fmt(seconds: float) -> str:
        ms = int(round(seconds * 1000))
        h = ms // 3_600_000
        ms %= 3_600_000
        m = ms // 60_000
        ms %= 60_000
        s = ms // 1_000
        ms %= 1_000
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    with open(out_path, "w", encoding="utf-8") as f:
        for i, (seg, vi) in enumerate(zip(segments, translations_vi), start=1):
            start = seg.get("start", 0.0) if isinstance(seg, dict) else getattr(seg, "start", 0.0)
            end = seg.get("end", start) if isinstance(seg, dict) else getattr(seg, "end", start)
            f.write(f"{i}\n")
            f.write(f"{_fmt(start)} --> {_fmt(end)}\n")
            f.write(f'<font color="yellow">{vi.strip()}</font>\n')
            f.write("\n")


def write_source_vtt(segments: list, out_path: str) -> None:
    """Write Whisper-like segments to a WebVTT file.

    Format must round-trip correctly through parse_subtitle_file.
    """
    def _fmt(seconds: float) -> str:
        ms = int(round(seconds * 1000))
        h = ms // 3_600_000
        ms %= 3_600_000
        m = ms // 60_000
        ms %= 60_000
        s = ms // 1_000
        ms %= 1_000
        return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"

    with open(out_path, "w", encoding="utf-8") as f:
        f.write("WEBVTT\n\n")
        for seg in segments:
            start = seg.get("start", 0.0) if isinstance(seg, dict) else getattr(seg, "start", 0.0)
            end = seg.get("end", start) if isinstance(seg, dict) else getattr(seg, "end", start)
            text = seg.get("text", "") if isinstance(seg, dict) else getattr(seg, "text", "")
            f.write(f"{_fmt(start)} --> {_fmt(end)}\n")
            f.write(f"{text.strip()}\n\n")


def generated_subtitle_path(directory: str, video_id: str, lang: str = "en") -> str:
    """Return the deterministic path for generated subtitle file."""
    return os.path.join(directory, f"{video_id}.gen.{lang}.vtt")


def parse_numbered_lines(text: str) -> dict[int, str]:
    """Parse ``[n] translated text`` lines → ``{n: text}`` dict.

    Robust to extra blank lines, trailing whitespace, and out-of-order entries.
    """
    result: dict[int, str] = {}
    for line in text.splitlines():
        line = line.strip()
        m = re.match(r"\[(\d+)\]\s*(.*)", line)
        if m:
            idx = int(m.group(1))
            result[idx] = m.group(2).strip()
    return result


def apply_manual_translation(job, translation_text: str) -> dict:
    """Parse a pasted ``[n] text`` Vietnamese translation against *job*'s
    current transcript, resolve prepack-vs-packed numbering, and resume the
    job's manual-translation wait (``job._resume_event``).

    Pure extraction of the parsing/resume body ``app/main.py::submit_translation``
    used to contain inline — factored out so a non-HTTP caller (a whole-course
    translate-batch orchestrator looping over many synthetic jobs) can drive
    the exact same pause/resume path ``run_live_sync_job`` exposes at its
    manual-translation branch, without a `Request` object and without raising
    `HTTPException`.

    Requires ``job.status == "awaiting_translation"``. Never raises — any
    failure returns ``{"ok": False, "error": str, "http_status": int}`` so an
    HTTP wrapper can re-raise the equivalent HTTPException unchanged.

    On success sets ``job.transcript_vi`` (directly, or via
    ``job._pending_translation_fill`` for the caller's own event-loop-bound
    Google-fallback pass — see ``_complete_pending_translation`` in
    app/main.py) and sets ``job._resume_event``. Returns
    ``{"ok": True, "matched": int, "total": int, "missing": int,
      "fallback_pending": int, "used_prepack_numbering": bool}``.
    """
    if job.status != "awaiting_translation":
        return {
            "ok": False,
            "error": f"Job is not awaiting translation (status: {job.status})",
            "http_status": 400,
        }

    if not translation_text.strip():
        return {"ok": False, "error": "Translation text is empty", "http_status": 400}

    parsed = parse_numbered_lines(translation_text)
    segments_en = job.transcript_en or []
    segment_count = len(segments_en)

    if not parsed:
        return {
            "ok": False,
            "error": "Không tìm thấy dòng nào có dạng [n] text",
            "http_status": 400,
        }

    # Packing (LIVE_SYNC_PACKING) only ever REDUCES cue count relative to the
    # original per-caption transcript, so a translation numbered against the
    # PRE-pack transcript will contain line numbers beyond segment_count —
    # unambiguous proof of which numbering the user used. Accept both so a
    # translation already done against an earlier (unpacked) transcript_en.txt
    # export doesn't need to be redone.
    # A line number beyond segment_count alone is NOT proof: an AI translator
    # that splits a line or two produces e.g. 641 lines for a 638-cue export.
    # Treating that as prepack numbering mapped every packed translation onto
    # the wrong original caption (job 7713cbd1: 641 lines read as 641/1495,
    # 854 lines Google-filled). Also require the paste's size to be closer to
    # the prepack count than to the exported (packed) count.
    segments_prepack = job.segments_prepack or segments_en
    prepack_count = len(segments_prepack)
    paste_count = len(parsed)
    using_prepack_numbering = (
        prepack_count > segment_count
        and max(parsed.keys(), default=0) > segment_count
        and abs(paste_count - prepack_count) < abs(paste_count - segment_count)
    )

    if using_prepack_numbering:
        target_count = prepack_count
        target_segments = segments_prepack
    else:
        target_count = segment_count
        target_segments = segments_en

    provided = {
        i: parsed[i] for i in parsed if 1 <= i <= target_count and parsed[i]
    }
    missing = [i for i in range(1, target_count + 1) if i not in provided]

    def _finalize_translations(filled: dict) -> list:
        base = [filled.get(i, "") for i in range(1, target_count + 1)]
        if not using_prepack_numbering:
            return base
        prepack_translations = base
        translations = []
        for seg in segments_en:
            packed_from = seg.get("packed_from") if isinstance(seg, dict) else None
            if packed_from:
                # Space-joined to match how pack_segments merges the ORIGINAL
                # English text for the same packed cue (dub_helpers.py:433:
                # "seg['text'].rstrip() + ' ' + nxt['text'].lstrip()") — a
                # comma separator would double up if a translated fragment
                # already ends in its own punctuation.
                parts = [prepack_translations[j] for j in packed_from if 0 <= j < prepack_count]
                translations.append(" ".join(p.strip() for p in parts if p.strip()))
            else:
                translations.append("")
        return translations

    if not missing:
        job.transcript_vi = _finalize_translations(provided)
        job.update("translating", 56, f"Đã nhận {len(parsed)}/{segment_count} câu dịch. Tiếp tục lồng tiếng...")
        job._resume_event.set()
        return {
            "ok": True,
            "matched": len(parsed),
            "total": segment_count,
            "missing": 0,
            "fallback_pending": 0,
            "used_prepack_numbering": using_prepack_numbering,
        }

    # Some line numbers didn't match this job's segmentation. The Google
    # fallback for those lines used to run RIGHT HERE, synchronously, on the
    # event loop — one blocking HTTP request per missing line. A paste whose
    # numbering was off froze the ENTIRE server for minutes (py-spy caught
    # MainThread inside deep_translator mid-SSL-handshake, 2026-07-08) and
    # the job never reached TTS because _resume_event.set() sat below the
    # loop. The fallback is now handed to the RESUMED job coroutine
    # (_complete_pending_translation runs right after every
    # _resume_event.wait()) which translates the gaps concurrently in
    # executor threads — this function returns immediately.
    if len(missing) > target_count * 0.2:
        print(
            f"[WARN] apply_manual_translation job {job.id}: {len(missing)}/{target_count} dòng dịch "
            f"không khớp số thứ tự — bản dán vào có thể đánh số theo segmentation khác. "
            f"Đang dịch bù nền bằng Google Translate.",
            flush=True,
        )
    job.update(
        "translating", 55,
        f"Đã nhận {len(provided)}/{target_count} câu; đang dịch bù {len(missing)} dòng thiếu...",
    )
    job._pending_translation_fill = {
        "provided": provided,
        "missing": missing,
        "target_segments": target_segments,
        "finalize": _finalize_translations,
        "target_count": target_count,
    }
    job._resume_event.set()

    return {
        "ok": True,
        "matched": len(parsed),
        "total": segment_count,
        "missing": len(missing),
        "fallback_pending": len(missing),
        "used_prepack_numbering": using_prepack_numbering,
    }


def load_transcript_vi(
    filepath: str,
    segment_count: int,
    google_translator=None,
    segments: list[dict] | None = None,
) -> list[str]:
    """Load a ``[n] text`` file and return a list of translated lines.

    If a line is missing, falls back to Google Translate for that line
    (if *google_translator* and *segments* are provided), or returns an
    empty string.
    """
    with open(filepath, "r", encoding="utf-8") as f:
        parsed = parse_numbered_lines(f.read())

    result: list[str] = []
    for i in range(1, segment_count + 1):
        if i in parsed and parsed[i]:
            result.append(parsed[i])
        elif google_translator and segments and i - 1 < len(segments):
            # Fallback: translate missing line via Google.
            try:
                val = translate_text_google(google_translator, segments[i - 1]["text"])
                result.append(val or "")
            except Exception:
                result.append("")
        else:
            result.append("")
    return result


# ---------------------------------------------------------------------------
# Google Translate wrapper (with retry)
# ---------------------------------------------------------------------------

def translate_text_google(translator, text: str, retries: int = 3, delay: float = 1.0) -> str:
    """Translate *text* using a ``deep_translator.GoogleTranslator`` with retries."""
    for i in range(retries):
        try:
            val = translator.translate(text)
            if val:
                return val
        except Exception:
            time.sleep(delay)
    return ""


def split_non_speech_from_speech(segments: list[dict]) -> list[dict]:
    """Phân tách các chú thích phi thoại dạng [Music], (Laughter) khỏi thoại."""
    import re
    pattern = r"(\[[^\]]+\]|\([^\)]+\))"
    result = []
    for seg in segments:
        text = seg.get("text", "")
        parts = re.split(pattern, text)
        clean_parts = [p.strip() for p in parts if p.strip()]
        if len(clean_parts) <= 1:
            result.append(seg)
            continue
            
        start = float(seg.get("start", 0.0))
        end = float(seg.get("end", 0.0))
        duration = end - start
        
        total_len = sum(len(p) for p in clean_parts) or 1
        current_start = start
        for p in clean_parts:
            part_dur = duration * (len(p) / total_len)
            part_end = current_start + part_dur
            result.append({
                "start": current_start,
                "end": part_end,
                "text": p
            })
            current_start = part_end
    return result


_MANUAL_TRANSCRIPT_TIMESTAMP_RE = re.compile(r"^\d{1,2}(:\d{2}){1,2}$")


def _parse_manual_transcript_timestamp(text: str) -> float:
    parts = [int(p) for p in text.split(":")]
    if len(parts) == 2:
        minutes, seconds = parts
        return float(minutes * 60 + seconds)
    hours, minutes, seconds = parts
    return float(hours * 3600 + minutes * 60 + seconds)


def parse_manual_transcript_md(filepath: str) -> list[dict]:
    """Parse a manually-pasted YouTube "Show transcript" export into segments.

    Expected shape (what the transcript panel's copy button puts on the
    clipboard): a bare timestamp line (``0:00``, ``1:02:03``) followed by the
    line of text spoken from that point. YouTube sometimes inserts a chapter
    title with no timestamp of its own right before the next cue's timestamp
    — a second text line in a row with no intervening timestamp — which is
    never actually spoken, so it's dropped rather than merged into a cue.

    Used as the manual fallback when automatic subtitle download fails (e.g.
    YouTube rate-limiting the caption endpoint): returns the same
    ``{"start": float, "end": float, "text": str}`` shape as
    ``parse_subtitle_file``/``build_segments_from_words`` so callers can push
    it through ``write_source_vtt`` and reuse the existing subtitle pipeline
    unchanged.
    """
    with open(filepath, "r", encoding="utf-8-sig") as f:
        lines = [ln.strip() for ln in f if ln.strip()]

    cues: list[tuple[float, str]] = []
    pending_start: Optional[float] = None
    for line in lines:
        if _MANUAL_TRANSCRIPT_TIMESTAMP_RE.match(line):
            pending_start = _parse_manual_transcript_timestamp(line)
            continue
        if pending_start is None:
            # Stray line with no timestamp yet (leading title, or a chapter
            # heading that already consumed the previous timestamp) — not
            # spoken content, skip it.
            continue
        cues.append((pending_start, line))
        pending_start = None

    segments: list[dict] = []
    for i, (start, text) in enumerate(cues):
        if i + 1 < len(cues):
            end = cues[i + 1][0]
        else:
            # Last cue has no following timestamp to derive an end from —
            # estimate from word count at an average spoken rate.
            word_count = len(text.split())
            end = start + max(1.5, min(15.0, word_count / 2.5))
        segments.append({"start": start, "end": max(end, start + 0.5), "text": text})
    return segments


def parse_subtitle_file(filepath: str) -> list[dict]:
    """Parse WebVTT (.vtt) or SubRip (.srt) file into list of Whisper-like segments.

    Returns:
        list of {"start": float, "end": float, "text": str}
    """
    import re
    if not os.path.exists(filepath):
        return []

    with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
        content = f.read()

    # WebVTT/SRT timestamp pattern: hh:mm:ss.mmm --> hh:mm:ss.mmm
    # Supports optional hours, and dot (.) or comma (,) milliseconds separator.
    pattern = r"((?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{3})\s*-->\s*((?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{3})[^\n]*\n(.*?)(?=\n\n|\Z|\n\d+\n|\n\d+\r?\n)"
    matches = re.finditer(pattern, content, re.DOTALL)

    def time_to_seconds(t_str: str) -> float:
        t_str = t_str.replace(",", ".")
        parts = t_str.split(":")
        if len(parts) == 3:
            h, m, s = int(parts[0]), int(parts[1]), float(parts[2])
            return h * 3600 + m * 60 + s
        elif len(parts) == 2:
            m, s = int(parts[0]), float(parts[1])
            return m * 60 + s
        else:
            return float(parts[0])

    segments = []
    for match in matches:
        start_str, end_str, text_str = match.groups()
        start = time_to_seconds(start_str.strip())
        end = time_to_seconds(end_str.strip())

        # Clean text lines
        text_lines = []
        for line in text_str.splitlines():
            line = line.strip()
            # Ignore VTT cue styling headers
            if line.startswith("align:") or line.startswith("position:"):
                continue
            text_lines.append(line)
        text = " ".join(text_lines)

        # Remove HTML tags (e.g. <c.color>, <i>)
        text = re.sub(r"<[^>]+>", "", text)
        text = text.strip()

        if text:
            if text.startswith("- "):
                text = text[2:]
            segments.append({
                "start": start,
                "end": end,
                "text": text
            })

    # Tách non-speech khỏi speech trước khi gộp
    segments = split_non_speech_from_speech(segments)

    # Deduplicate and clean rolling captions/duplicates
    cleaned = []
    for seg in segments:
        text = seg["text"].strip()
        if not text:
            continue
        if cleaned:
            prev = cleaned[-1]
            prev_text = prev["text"].strip()
            if text == prev_text:
                prev["end"] = max(prev["end"], seg["end"])
                continue
            if text.startswith(prev_text):
                remaining = text[len(prev_text):].strip()
                if not remaining:
                    prev["end"] = max(prev["end"], seg["end"])
                else:
                    seg["text"] = remaining
                    cleaned.append(seg)
                continue
            if prev_text.endswith(text) or text in prev_text:
                prev["end"] = max(prev["end"], seg["end"])
                continue
        seg["text"] = text
        cleaned.append(seg)

    return cleaned


def find_subtitle_file(directory: str, video_id: Optional[str] = None) -> Optional[str]:
    """Find the English subtitle file (.vtt or .srt) in directory, matching video_id if provided."""
    import glob
    if video_id:
        # yt-dlp writes the id in literal brackets, e.g. "Title [abc123].en.vtt".
        # glob.escape() is required around the bracketed form: glob/fnmatch treats
        # "[...]" as a character class, so an unescaped f"*[{video_id}]*..." pattern
        # matches ANY filename containing a single character from the id (almost
        # everything) instead of the literal "[video_id]" substring — which
        # previously returned an unrelated video's subtitle file whenever a job's
        # download directory held captions for more than one video.
        bracketed = glob.escape(f"[{video_id}]")
        extensions = [
            f"*{bracketed}*.en.vtt",
            f"*{bracketed}*.en-US.vtt",
            f"*{bracketed}*.en.srt",
            f"*{bracketed}*.en-US.srt",
            f"*{bracketed}*.[Ee][Nn]*.vtt",
            f"*{bracketed}*.[Ee][Nn]*.srt",
            f"*{video_id}*.en.vtt",
            f"*{video_id}*.en-US.vtt",
            f"*{video_id}*.en.srt",
            f"*{video_id}*.en-US.srt",
            f"*{video_id}*.[Ee][Nn]*.vtt",
            f"*{video_id}*.[Ee][Nn]*.srt"
        ]
        for ext in extensions:
            pattern = os.path.join(directory, ext)
            files = glob.glob(pattern)
            if files:
                return files[0]

        # Fallback if no specific English match found for video_id but any subtitle contains video_id
        for ext in [f"*{bracketed}*.vtt", f"*{bracketed}*.srt", f"*{video_id}*.vtt", f"*{video_id}*.srt"]:
            pattern = os.path.join(directory, ext)
            files = glob.glob(pattern)
            if files:
                return files[0]

    # Global search (if video_id is not provided or if fallback is needed)
    extensions = ["*.en.vtt", "*.en-US.vtt", "*.en.srt", "*.en-US.srt", "*.[Ee][Nn]*.vtt", "*.[Ee][Nn]*.srt"]
    for ext in extensions:
        pattern = os.path.join(directory, ext)
        files = glob.glob(pattern)
        if files:
            return files[0]

    # Fallback to any vtt/srt
    for ext in ["*.vtt", "*.srt"]:
        pattern = os.path.join(directory, ext)
        files = glob.glob(pattern)
        if files:
            return files[0]

    return None


def _packed_from_by_time_overlap(start: float, end: float, segments_prepack: list[dict]) -> list[int]:
    """Map a realigned segment's absolute [start, end) window back to the
    original per-line ``segments_prepack`` indices it overlaps.

    Used instead of carrying forward any prior `packed_from` list because
    realignment's boundaries are derived independently (from punctuation
    position in the translated text), so they generally do NOT coincide with
    whatever boundaries an earlier `pack_segments` pass produced.
    """
    overlap = [
        j for j, s in enumerate(segments_prepack)
        if s.get("start", 0.0) < end and s.get("end", 0.0) > start
    ]
    if overlap:
        return overlap
    if not segments_prepack:
        return []
    # Edge case: float-rounding-adjacent boundaries with no strict overlap —
    # fall back to the nearest original segment by midpoint distance.
    mid = (start + end) / 2.0
    best = min(
        range(len(segments_prepack)),
        key=lambda j: abs(
            ((segments_prepack[j].get("start", 0.0) + segments_prepack[j].get("end", 0.0)) / 2.0) - mid
        ),
    )
    return [best]


# ── Chọn điểm cắt theo "vùng đích + độ mạnh dấu câu" ──────────────────────
# _realign_island từng greedy "dấu câu XA NHẤT trong ngân sách 12s/240 ký tự"
# → cue luôn dài tối đa → drift trong-cue lớn nhất có thể (VI không bám kịp
# nhịp video bên trong một cue dài; overlay chỉ re-anchor tại RANH GIỚI cue).
# Giờ mỗi ứng viên dấu câu được chấm điểm quanh vùng đích ~6s: cue vẫn kết
# thúc tại dấu câu (không "xước" giữa ý) nhưng ngắn lại → snap-to-start của
# overlay_segments reset drift đều đặn hơn.
_REALIGN_MIN_CUE_CHARS = 12      # sàn cứng: không cắt cue ngắn hơn mức này
_REALIGN_STRONG_BONUS = 1.0      # .!?… — kết thúc trọn ý
_REALIGN_WEAK_BONUS = 0.5        # ,;: — ngắt hơi giữa câu
_REALIGN_W_DIST = 1.0            # phạt lệch xa vùng đích (chuẩn hoá theo target)
_REALIGN_W_SHORT = 0.6           # phạt cue ngắn hơn min_chars (sàn mềm)
_REALIGN_W_TAIL = 1.0            # phạt để lại đuôi mồ côi ngắn, không dấu câu
_REALIGN_TEMPO_SOFT_RATIO = 1.2  # est_nói/slot vượt mức này bắt đầu phạt
_REALIGN_TEMPO_HARD_RATIO = 1.5  # trần atempo của check_and_stretch — quá là tràn slot
_REALIGN_W_TEMPO_SOFT = 1.5
_REALIGN_W_TEMPO_HARD = 3.0
_STRONG_PUNCT_CHARS = set(".!?…")


def _punct_realign_target_ms() -> float:
    """Vùng đích thời lượng cue (ms) cho realign — env PUNCT_REALIGN_TARGET_MS."""
    try:
        return float(os.environ.get("PUNCT_REALIGN_TARGET_MS", "6000"))
    except ValueError:
        return 6000.0


def _vi_speech_chars_per_sec() -> float:
    """Tốc độ đọc TTS tiếng Việt ước lượng (ký tự/giây) — env VI_TTS_CHARS_PER_SEC.

    Dùng cho penalty tempo-pressure khi chọn điểm cắt: nếu văn bản VI của một
    ứng viên dài hơn hẳn slot thời gian tương ứng thì check_and_stretch sẽ
    phải nén > 1.2x (và quá 1.5x là tràn slot, dồn cue sau)."""
    try:
        return float(os.environ.get("VI_TTS_CHARS_PER_SEC", "16"))
    except ValueError:
        return 16.0


def realign_segments_by_punctuation(
    segments: list[dict],
    translations: list[str],
    max_chars: int = 240,
    max_ms: float = 12000.0,
    min_chars: int = 40,
    max_gap_ms: float = 900.0,
    segments_prepack: Optional[list[dict]] = None,
    target_ms: Optional[float] = None,
) -> tuple[list[dict], list[str]]:
    """Re-segments translated subtitles so each segment ends with a punctuation mark (comma, period, etc.).

    Partitions the segments into 'islands' based on large pauses (gaps > max_gap_ms)
    to avoid merging speech across long silent gaps.

    When *segments_prepack* (the true original per-line segment list, before
    any earlier packing pass) is given, each output segment that spans more
    than one original line gets a `packed_from` list of those original
    indices attached — mirrors `pack_segments`'s own convention, so consumers
    like the live-sync manifest's `sub_segments` re-split-for-display feature
    and `submit_translation`'s prepack-numbering keep working after
    realignment moves the boundaries.
    """
    # Ensure translations has the same length as segments
    translations = list(translations) + [""] * (len(segments) - len(translations))
    if not segments:
        return [], []

    # 1. Group segments into islands separated by gaps > max_gap_ms
    islands = []
    current_island_segs = []
    current_island_trans = []
    
    for i, (seg, trans) in enumerate(zip(segments, translations)):
        if not current_island_segs:
            current_island_segs.append(seg)
            current_island_trans.append(trans)
        else:
            prev_seg = current_island_segs[-1]
            gap_ms = (seg["start"] - prev_seg["end"]) * 1000.0
            if gap_ms > max_gap_ms:
                islands.append((current_island_segs, current_island_trans))
                current_island_segs = [seg]
                current_island_trans = [trans]
            else:
                current_island_segs.append(seg)
                current_island_trans.append(trans)
                
    if current_island_segs:
        islands.append((current_island_segs, current_island_trans))

    # 2. Run realignment on each island independently
    realigned_segments = []
    realigned_translations = []
    
    for island_segs, island_trans in islands:
        r_segs, r_trans = _realign_island(
            island_segs, island_trans, max_chars=max_chars, max_ms=max_ms, min_chars=min_chars,
            target_ms=target_ms,
        )
        realigned_segments.extend(r_segs)
        realigned_translations.extend(r_trans)

    if segments_prepack:
        for seg in realigned_segments:
            overlap = _packed_from_by_time_overlap(seg["start"], seg["end"], segments_prepack)
            if len(overlap) > 1:
                seg["packed_from"] = overlap

    if realigned_segments:
        durs = sorted(max(s["end"] - s["start"], 0.0) for s in realigned_segments)
        med = durs[len(durs) // 2]
        p90 = durs[min(len(durs) - 1, int(len(durs) * 0.9))]
        print(
            f"[REALIGN] cues: {len(segments)} → {len(realigned_segments)}, "
            f"dur median/p90: {med:.1f}/{p90:.1f}s",
            flush=True,
        )

    return realigned_segments, realigned_translations


def borrow_punctuation_boundary_from_next(
    seg: dict,
    text: str,
    next_seg: Optional[dict],
    next_text: Optional[str],
    max_chars: int = 240,
    max_ms: float = 12000.0,
    min_chars: int = 40,
    target_ms: Optional[float] = None,
) -> tuple[dict, str, Optional[dict], Optional[str]]:
    """Borrow a punctuation boundary from the following segment when *text*
    doesn't already end at a complete sentence/thought.

    Used by `synthesize_tts_parallel`'s streaming `auto_translate` path,
    where translations arrive one segment at a time and there's no full
    `translations` list yet to hand to `realign_segments_by_punctuation`.
    Bounded to a single lookahead (this segment + the next one) so it never
    requires waiting on more than one additional translation.

    Returns ``(seg, text, next_seg, next_text)`` — unchanged (identity)
    passthrough when there's nothing to borrow (no next segment, *text*
    already ends a sentence, or the two texts happen to collapse into a
    single merged segment, which the streaming architecture doesn't support
    reducing cue count for).
    """
    if next_seg is None or next_text is None or _ends_sentence(text):
        return seg, text, next_seg, next_text

    r_segs, r_trans = _realign_island(
        [seg, next_seg], [text, next_text],
        max_chars=max_chars, max_ms=max_ms, min_chars=min_chars,
        target_ms=target_ms,
    )
    if len(r_segs) != 2:
        return seg, text, next_seg, next_text

    new_seg = dict(seg)
    new_seg["end"] = r_segs[0]["end"]
    new_next_seg = dict(next_seg)
    new_next_seg["start"] = r_segs[1]["start"]
    return new_seg, r_trans[0], new_next_seg, r_trans[1]


def _realign_island(
    segments: list[dict],
    translations: list[str],
    max_chars: int,
    max_ms: float,
    min_chars: int,
    target_ms: Optional[float] = None,
) -> tuple[list[dict], list[str]]:
    all_vi_chars = []
    all_en_words = []
    
    # 1. Build character-level timestamps for Vietnamese and word-level for English
    for i, (seg, trans) in enumerate(zip(segments, translations)):
        start = seg["start"]
        end = seg["end"]
        text_en = (seg["text"] or "").strip()
        text_vi = (trans or "").strip()
        
        # If not the first segment, add space at boundary
        if i > 0 and all_vi_chars and all_vi_chars[-1]["char"] != " " and text_vi and not text_vi.startswith(" "):
            all_vi_chars.append({
                "char": " ",
                "orig_seg_idx": i,
                "char_in_seg_idx": 0,
                "len_vi": len(text_vi) if text_vi else 1
            })
            
        len_vi = len(text_vi)
        if len_vi > 0:
            for j, char in enumerate(text_vi):
                all_vi_chars.append({
                    "char": char,
                    "orig_seg_idx": i,
                    "char_in_seg_idx": j,
                    "len_vi": len_vi
                })
        else:
            all_vi_chars.append({
                "char": " ",
                "orig_seg_idx": i,
                "char_in_seg_idx": 0,
                "len_vi": 1
            })
            
        # Split English by words and interpolate
        words_en = text_en.split()
        len_en_words = len(words_en)
        if len_en_words > 0:
            for j, word in enumerate(words_en):
                # Interpolate word time
                t = start + (end - start) * (j / len_en_words)
                all_en_words.append((word, t))

    # Helper to calculate boundary time after a VI character index
    def get_boundary_time_after(char_idx: int) -> float:
        item = all_vi_chars[char_idx]
        seg_idx = item["orig_seg_idx"]
        char_in_seg_idx = item["char_in_seg_idx"]
        len_vi = item["len_vi"]
        
        if char_idx + 1 >= len(all_vi_chars):
            return segments[seg_idx]["end"]
            
        next_item = all_vi_chars[char_idx + 1]
        next_seg_idx = next_item["orig_seg_idx"]
        
        if seg_idx == next_seg_idx:
            seg = segments[seg_idx]
            fraction = (char_in_seg_idx + 1) / len_vi
            return seg["start"] + (seg["end"] - seg["start"]) * fraction
        else:
            return segments[seg_idx]["end"]

    # Helper to get start time of a VI character index
    def get_char_start_time(char_idx: int) -> float:
        item = all_vi_chars[char_idx]
        seg_idx = item["orig_seg_idx"]
        char_in_seg_idx = item["char_in_seg_idx"]
        len_vi = item["len_vi"]
        
        seg = segments[seg_idx]
        fraction = char_in_seg_idx / len_vi
        return seg["start"] + (seg["end"] - seg["start"]) * fraction

    # 2. Split VI characters into new segments
    n_vi = len(all_vi_chars)
    start_idx = 0
    new_segments_ranges = []
    new_vi_texts = []

    PUNCT_CHARS = set(".,!?;:…")
    CLOSING_CHARS = set("\"''\"”’)]}")

    if target_ms is None:
        target_ms = _punct_realign_target_ms()
    target_s = max(target_ms / 1000.0, 0.5)
    vi_rate = max(_vi_speech_chars_per_sec(), 1.0)
    # Vị trí dấu câu CUỐI CÙNG của island — để nhận diện "đuôi mồ côi":
    # phần còn lại ngắn mà không còn dấu câu nào thì vòng sau sẽ phải cắt
    # sống ở khoảng trắng (nguồn tiếng "xước" giữa ý).
    last_punct_idx = -1
    for _j in range(n_vi - 1, -1, -1):
        if all_vi_chars[_j]["char"] in PUNCT_CHARS:
            last_punct_idx = _j
            break

    while start_idx < n_vi:
        t_start = get_char_start_time(start_idx)

        # Find limit_idx (trần cứng max_chars / max_ms — giữ nguyên)
        limit_idx = start_idx
        while limit_idx + 1 < n_vi:
            next_idx = limit_idx + 1
            t_next = get_char_start_time(next_idx)
            if next_idx - start_idx >= max_chars:
                break
            if t_next - t_start > max_ms / 1000.0:
                break
            limit_idx = next_idx

        # Determine split index: chấm điểm mọi ứng viên dấu câu trong cửa sổ
        # và chọn điểm TỐT NHẤT quanh vùng đích ~target_s, thay vì greedy
        # "dấu câu xa nhất trong ngân sách" (nguồn gốc cue dài 12s → drift).
        is_island_tail = limit_idx == n_vi - 1
        if is_island_tail:
            # Đuôi island đã vừa ngân sách: việc cắt thêm là tùy chọn "cân
            # bằng" — chỉ xét ứng viên đủ dài (min_chars là sàn CỨNG như cũ)
            # và loại ký tự cuối (cắt tại đó là no-op).
            cand_lo = start_idx + max(1, min_chars)
            cand_hi = limit_idx - 1
        else:
            # Cửa sổ bị chặn bởi ngân sách: một nhát cắt là BẮT BUỘC, nên bất
            # kỳ dấu câu nào cũng tốt hơn cắt ở khoảng trắng — sàn cứng hạ
            # xuống _REALIGN_MIN_CUE_CHARS; min_chars chỉ còn là penalty mềm.
            cand_lo = start_idx + max(1, min(min_chars, _REALIGN_MIN_CUE_CHARS))
            cand_hi = limit_idx
            if cand_lo > cand_hi:
                cand_lo = start_idx + 1

        best_k: Optional[int] = None
        best_score = 0.0
        k = cand_lo
        while k <= cand_hi:
            char = all_vi_chars[k]["char"]
            if char not in PUNCT_CHARS:
                k += 1
                continue
            # Include trailing quotes/brackets
            p_end = k
            while p_end + 1 <= cand_hi and all_vi_chars[p_end + 1]["char"] in CLOSING_CHARS:
                p_end += 1
            t_bound = get_boundary_time_after(p_end)
            slot_s = max(t_bound - t_start, 1e-3)
            cue_chars = p_end - start_idx + 1

            score = _REALIGN_STRONG_BONUS if char in _STRONG_PUNCT_CHARS else _REALIGN_WEAK_BONUS
            score -= _REALIGN_W_DIST * abs(slot_s - target_s) / target_s
            pressure = (cue_chars / vi_rate) / slot_s
            score -= _REALIGN_W_TEMPO_SOFT * max(0.0, pressure - _REALIGN_TEMPO_SOFT_RATIO)
            score -= _REALIGN_W_TEMPO_HARD * max(0.0, pressure - _REALIGN_TEMPO_HARD_RATIO)
            if cue_chars < min_chars:
                score -= _REALIGN_W_SHORT * (1.0 - cue_chars / max(min_chars, 1))
            tail_chars = (n_vi - 1) - p_end
            if 0 < tail_chars < _REALIGN_MIN_CUE_CHARS and last_punct_idx <= p_end:
                score -= _REALIGN_W_TAIL
            # Điểm bằng nhau → ưu tiên ứng viên MUỘN hơn (ít cue hơn).
            if best_k is None or score >= best_score:
                best_score = score
                best_k = p_end
            k = p_end + 1

        if best_k is not None:
            split_idx = best_k
        elif is_island_tail:
            # Không có dấu câu nội bộ đủ điều kiện — giữ nguyên cả đuôi
            # (kết thúc island là khoảng lặng thật ≥ max_gap_ms, an toàn).
            split_idx = limit_idx
        else:
            # Không có dấu câu trong cửa sổ: cắt ở khoảng trắng GẦN VÙNG ĐÍCH
            # (trước đây: gần trần ngân sách), bất đắc dĩ mới cắt cứng.
            split_idx = limit_idx
            best_space_dist: Optional[float] = None
            for k in range(cand_lo, limit_idx + 1):
                if all_vi_chars[k]["char"] != " ":
                    continue
                d = abs((get_boundary_time_after(k) - t_start) - target_s)
                if best_space_dist is None or d <= best_space_dist:
                    best_space_dist = d
                    split_idx = k

        # Segment text and time range
        segment_vi_text = "".join(all_vi_chars[k]["char"] for k in range(start_idx, split_idx + 1)).strip()
        segment_start_time = t_start
        segment_end_time = get_boundary_time_after(split_idx)
        
        new_segments_ranges.append((segment_start_time, segment_end_time))
        new_vi_texts.append(segment_vi_text)
        
        start_idx = split_idx + 1

    # 3. Partition English words into the new segment time ranges
    new_en_words = [[] for _ in range(len(new_segments_ranges))]
    for word, t in all_en_words:
        best_seg_idx = 0
        min_dist = float("inf")
        for idx, (s_start, s_end) in enumerate(new_segments_ranges):
            if s_start <= t <= s_end:
                best_seg_idx = idx
                break
            dist = min(abs(t - s_start), abs(t - s_end))
            if dist < min_dist:
                min_dist = dist
                best_seg_idx = idx
        new_en_words[best_seg_idx].append(word)
        
    # 4. Construct final segments and translations lists
    realigned_segments = []
    realigned_translations = []
    
    for idx, (s_start, s_end) in enumerate(new_segments_ranges):
        en_text = " ".join(new_en_words[idx])
        en_text = re.sub(r"\s+", " ", en_text).strip()
        vi_text = new_vi_texts[idx]
        vi_text = re.sub(r"\s+", " ", vi_text).strip()
        
        realigned_segments.append({
            "start": s_start,
            "end": s_end,
            "text": en_text
        })
        realigned_translations.append(vi_text)
        
    return realigned_segments, realigned_translations
