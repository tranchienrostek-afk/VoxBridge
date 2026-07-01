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


def tts_quality_profile() -> str:
    profile = os.environ.get("TTS_QUALITY_PROFILE", QUALITY_PROFILE_BALANCED).strip().lower()
    if profile in {QUALITY_PROFILE_BALANCED, QUALITY_PROFILE_CINEMATIC}:
        return profile
    return QUALITY_PROFILE_BALANCED


def is_cinematic_quality_enabled() -> bool:
    return tts_quality_profile() == QUALITY_PROFILE_CINEMATIC


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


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


# ---------------------------------------------------------------------------
# Transcription: faster-whisper (preferred) → openai-whisper fallback
# ---------------------------------------------------------------------------

def transcribe_audio(audio_path: str, model_name: str = "small", language: str = "en") -> dict:
    """Transcribe *audio_path* and return a dict compatible with build_segments_from_words.

    Tries faster-whisper (CTranslate2, 2–4x faster on CPU) first; falls back
    to openai-whisper when faster-whisper is not installed.

    word_timestamps is OFF by default (saves ~50% transcription time). Enable
    with env WHISPER_WORD_TIMESTAMPS=1 when fine-grained pause detection matters.
    VAD filter is always on to skip silence regions.

    Returns {"segments": [{"start", "end", "text", "words": [...]}]}.
    """
    word_ts = os.environ.get("WHISPER_WORD_TIMESTAMPS", "").strip() == "1"
    # vad_filter: useful but its silero-vad model download adds ~80s on first use;
    # disable by default, opt-in via env WHISPER_VAD=1.
    vad = os.environ.get("WHISPER_VAD", "").strip() == "1"
    try:
        from faster_whisper import WhisperModel
        model = WhisperModel(model_name, device="cpu", compute_type="int8")
        fw_segments, _info = model.transcribe(
            audio_path, language=language,
            word_timestamps=word_ts,
            vad_filter=vad,
        )
        result: dict = {"segments": []}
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
        return model.transcribe(audio_path, fp16=False, verbose=False, language=language, word_timestamps=word_ts)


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
# Benchmark (12 cores): a thread pool plateaus ~2.75x (GIL on the per-frame
# NumPy sampling), so the default backend is a PROCESS pool (each worker its
# own GIL → uses all cores). Thread pool is the fallback (VIENEU_POOL=thread).

_VIENEU_SR = 48000  # VieNeu v3 Turbo native sample rate.


def _vieneu_worker_count() -> int:
    """Number of parallel TTS workers (override with VIENEU_WORKERS)."""
    cpu = os.cpu_count() or 4
    # VIENEU_AUTOSCALE=1 takes priority: measure RAM and pick workers automatically.
    # VIENEU_WORKERS is ignored when autoscale is on (avoids start.bat default=1 conflict).
    if _env_flag("VIENEU_AUTOSCALE"):
        mem_gb = _total_memory_gb()
        if mem_gb is None or mem_gb < 14:
            return 1
        headroom_gb = _memory_headroom_gb()
        if headroom_gb is not None and headroom_gb < 6:
            return 1
        mem_cap = 3 if mem_gb >= 24 else 2
        if headroom_gb is not None and headroom_gb < 9:
            mem_cap = min(mem_cap, 2)
        return max(1, min(cpu // 2, mem_cap))
    env = os.environ.get("VIENEU_WORKERS")
    if env:
        try:
            n = int(env)
            if n > 0:
                return n
        except ValueError:
            pass
    return 1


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

    import vieneu

    base = os.path.dirname(vieneu.__file__)
    path = os.path.join(base, "assets", "voices_v3_turbo.json")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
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
        import vieneu

        base = os.path.dirname(vieneu.__file__)
        path = os.path.join(base, "assets", "voices_v3_turbo.json")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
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
    _W_ENGINE = OnnxV3LiteEngine(threads=1)


def _engine_synth(engine, codes, tok, out_path: str, text: str, voice_directive=None) -> Tuple[str, bool]:
    """Synthesize *text* with *engine* → write a 48 kHz WAV at *out_path*."""
    import soundfile as sf
    from vieneu_utils.phonemize_text import phonemize_text_with_emotions

    # Apply voice_directive emotion/intensity mapping (P2)
    emo_param = "natural"
    temp_val = 0.8
    if voice_directive is not None:
        emo_str = getattr(voice_directive, "emotion", "neutral")
        if emo_str and emo_str not in ("neutral", "natural"):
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
    sf.write(out_path, wav, _VIENEU_SR)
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
    try:
        return _engine_synth(engine, codes, token, out_path, text, voice_directive)
    except Exception as e:  # pragma: no cover - defensive
        print(f"[WARN] VieNeu thread error: {e}", flush=True)
        return (out_path, False)
    finally:
        _T_QUEUE.put(engine)


def _build_thread_pool(n: int, voice: Optional[str]) -> ThreadPoolExecutor:
    global _T_QUEUE, _T_CODES, _T_TOK
    import queue
    from vieneu._v3_turbo_engine.onnx_runtime_lite import OnnxV3LiteEngine

    _, _T_CODES, _T_TOK = _load_preset_voice(voice)
    _T_QUEUE = queue.Queue()
    # Load engines SERIALLY to avoid simultaneous peak-memory spikes.
    # Concurrent loading of n engines at once can trigger WinError 1455
    # (paging file too small) because each engine allocates ~1.1 GB during
    # ONNX compilation before settling. Serial loading keeps peak at
    # (n × steady-state) + 1 loading spike rather than n loading spikes at once.
    engines: list = []
    for i in range(n):
        try:
            engines.append(OnnxV3LiteEngine(threads=1))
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

        n = _vieneu_worker_count()
        voice = _vieneu_voice_name()
        # Thread pool is the default: on this memory-bandwidth-bound workload it
        # beat the process pool per-line (1.9s vs 2.6s), uses one shared address
        # space (≈1/8 the RAM), and avoids spawn-under-uvicorn fragility. Set
        # VIENEU_POOL=process to opt into separate processes (helps only when
        # RAM bandwidth is ample and many physical cores are free).
        kind = os.environ.get("VIENEU_POOL", "thread").strip().lower()
        if _FORCE_THREAD:
            kind = "thread"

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
) -> bool:
    """Synthesize Vietnamese speech to *outfile* (48 kHz WAV).

    VieNeu via the parallel pool first (when *engine* == ``"vieneu"``); falls
    back to edge_tts ``vi-VN-HoaiMyNeural`` only when *allow_edge_fallback* is
    True AND VieNeu failed. Returns True on success. When *allow_edge_fallback*
    is False and VieNeu fails, returns False so the caller can retry VieNeu
    rather than silently swapping the narrator's voice.
    """
    if engine == "vieneu":
        codes = None
        token = None
        if voice_directive is not None:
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
    try:
        import edge_tts
        communicate = edge_tts.Communicate(text, "vi-VN-HoaiMyNeural")
        await communicate.save(outfile)
        if os.path.exists(outfile) and os.path.getsize(outfile) > 0:
            return True
    except Exception as e:
        print(f"[WARN] edge_tts synthesis error: {e}", flush=True)
    return False


def _tame_edge_fallback(wav_path: str, ffmpeg_exe: str,
                        sample_rate: int = DUBBED_SAMPLE_RATE) -> None:
    """Reduce brightness/harshness of an edge_tts WAV before mixing.

    HoaiMyNeural is brighter and louder than VieNeu presets. Apply a gentle
    low-pass + −2.5 dB so unavoidable fallback cues blend better with
    surrounding VieNeu audio. Modifies *wav_path* in-place; silently skips
    on any error so the pipeline never stalls.
    """
    try:
        out = wav_path + ".tamed.wav"
        cmd = [
            ffmpeg_exe, "-i", wav_path,
            "-filter:a", "lowpass=f=8000,volume=-2.5dB",
            "-ar", str(sample_rate), "-ac", "1",
            "-y", out,
        ]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        if os.path.exists(out):
            os.replace(out, wav_path)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Per-segment TTS + stretch (shared by CLI and web front-ends)
# ---------------------------------------------------------------------------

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

    if not text or len(text) < 2 or orig_dur < 300:
        return None
    if not translated_text or not translated_text.strip():
        return None

    # Skip bracketed or parenthesized non-speech sound annotations (e.g. [Laughter], [Cười], [Music])
    clean_text = translated_text.strip()
    if (clean_text.startswith("[") and clean_text.endswith("]")) or (clean_text.startswith("(") and clean_text.endswith(")")):
        return None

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
    if os.path.exists(temp_vi_out) and os.path.getsize(temp_vi_out) > 0:
        tts_success = True
    else:
        tts_success = False
        # Lazy text repair: normalize once (fast, sync), call LLM only on-demand
        # inside the retry loop. Segments that succeed on first VieNeu attempt
        # pay zero LLM overhead.
        from app.tts_text_repair import normalize_for_tts, llm_repair_text
        _norm = normalize_for_tts(translated_text)  # compute once, reuse

        # Default 3 VieNeu retries. Set VIENEU_RETRIES=5+ to enable LLM repair
        # for pathological segments (opt-in, avoids per-segment LLM latency).
        _vieneu_retries = max(1, int(os.environ.get("VIENEU_RETRIES", "3")))
        _disable_edge = os.environ.get("DISABLE_EDGE_TTS_FALLBACK", "").strip() in ("1", "true", "yes")
        _total = _vieneu_retries if _disable_edge else _vieneu_retries + 1
        for _retry in range(_total):
            _allow_fallback = (not _disable_edge) and (_retry >= _vieneu_retries)

            # Text ladder: LLM repair only when really needed (retry 3+).
            if _retry == 0:
                _text = translated_text
            elif _retry <= 2:
                _text = _norm
            elif _retry == 3:
                _text = await llm_repair_text(translated_text, style="simplify")
            elif _retry == 4:
                _text = await llm_repair_text(translated_text, style="shorten")
            else:
                _text = _norm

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

        if not tts_success:
            print(
                f"[ERROR] segment {idx} — tất cả {_total} TTS attempt thất bại. "
                f"Text gốc: {translated_text[:80]!r}",
                flush=True,
            )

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
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
        )
        await proc.wait()
        try:
            os.remove(temp_vi_out)
        except Exception:
            pass
        temp_vi_out = wav_path
        if not os.path.exists(temp_vi_out):
            return None

    # Part C: attenuate edge_tts cues — HoaiMyNeural is brighter than VieNeu.
    # Also skip per-segment prosody boost to avoid further amplification of a
    # cue that already used the wrong voice.
    _used_edge = quality_ctx.get("engine_used") == "edge_tts"
    if _used_edge:
        _tame_edge_fallback(temp_vi_out, ffmpeg_exe)

    # Class-based tempo caps (P4)
    from app.cinematic_models import LipSyncClass, LIP_SYNC_TEMPO_CAP
    class_val = segment.get("lip_sync_class", LipSyncClass.NARRATION.value)
    effective_max_tempo = LIP_SYNC_TEMPO_CAP.get(LipSyncClass(class_val), max_tempo)

    async with stretch_sem:
        loop = asyncio.get_running_loop()
        # Skip prosody loudness/emphasis for edge_tts fallback cues.
        effective_prosody_ctx = None if _used_edge else prosody_ctx
        result = await loop.run_in_executor(
            None, prosody._stretch_then_prosody,
            temp_vi_out, orig_dur, ffmpeg_exe, effective_max_tempo, DUBBED_SAMPLE_RATE,
            segment, effective_prosody_ctx, voice_directive,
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
        vi_sound = trim_silence(vi_sound, silence_thresh=-40, chunk_size=10, padding_ms=25)
        vi_sound.export(wav_path, format="wav")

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

        if vi_dur > orig_dur_ms or pitch_factor != 1.0:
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
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if os.path.exists(stretched):
                try:
                    os.remove(wav_path)
                    os.rename(stretched, wav_path)
                except Exception:
                    pass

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
            vi_sound = vi_sound.fade_in(20).fade_out(20)
            vi_dur = len(vi_sound)

            if _use_solver and item_idx is not None and item_idx in _solver_plan:
                sp = _solver_plan[item_idx]
                actual_start = max(0, min(sp["start_ms"], len(dubbed_audio) - vi_dur))
                shift_reason = sp.get("shift_reason", "solver_shift")
                if actual_start != start_ms:
                    overlap_shifts += 1
            else:
                # --- Anti-drift: snap vs shift ---
                if start_ms >= last_end_ms:
                    # There's a gap (pause) → snap to original start, then nudge in
                    # by the English onset. Clamp so the clip still ends within the
                    # original slot → next segment's last_end_ms is unchanged → no
                    # drift cascade.
                    slack = max(0, orig_dur - vi_dur)
                    onset = int(max(0.0, min(en_onset_ms, float(slack))))
                    actual_start = start_ms + onset
                    shift_reason = "snap" if onset == 0 else "onset_nudge"
                else:
                    # Would overlap → shift forward minimally.
                    actual_start = last_end_ms
                    overlap_shifts += 1
                    shift_reason = "overlap_shift"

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
            time.sleep(0.1)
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
        extensions = [
            f"*[{video_id}]*.en.vtt",
            f"*[{video_id}]*.en-US.vtt",
            f"*[{video_id}]*.en.srt",
            f"*[{video_id}]*.en-US.srt",
            f"*[{video_id}]*.[Ee][Nn]*.vtt",
            f"*[{video_id}]*.[Ee][Nn]*.srt",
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
        for ext in [f"*[{video_id}]*.vtt", f"*[{video_id}]*.srt", f"*{video_id}*.vtt", f"*{video_id}*.srt"]:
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
