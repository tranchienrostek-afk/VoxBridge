"""Phase 4 — Acoustic Diarization (optional dependency).

Thay text-heuristic trong app/diarization.py bằng WhisperX forced alignment +
pyannote speaker embedding.

Yêu cầu:
    pip install whisperx pyannote.audio

Kích hoạt bằng env var: DIARIZATION_BACKEND=whisperx

Fail-open ở mọi bước: thiếu package / lỗi model → trả None → caller dùng
text-heuristic gốc. Không bao giờ raise exception ra ngoài module.
"""

from __future__ import annotations

import os
from typing import Optional, List, Dict, Any

_WHISPERX_AVAILABLE = False
_PYANNOTE_AVAILABLE = False

try:
    import whisperx as _whisperx  # type: ignore
    _WHISPERX_AVAILABLE = True
except ImportError:
    pass

try:
    from pyannote.audio import Pipeline as _PyannPipeline  # type: ignore
    _PYANNOTE_AVAILABLE = True
except ImportError:
    pass


def is_enabled() -> bool:
    """Trả True nếu DIARIZATION_BACKEND=whisperx VÀ package đã cài."""
    return (
        os.environ.get("DIARIZATION_BACKEND", "").strip().lower() == "whisperx"
        and _WHISPERX_AVAILABLE
    )


def diarize_audio(
    audio_path: str,
    whisper_model: str = "small",
    language: str = "en",
    hf_token: Optional[str] = None,
    min_speakers: int = 1,
    max_speakers: int = 8,
) -> Optional[List[Dict[str, Any]]]:
    """Chạy WhisperX forced alignment + pyannote diarization.

    Trả list[dict] với keys:
        start (float), end (float), text (str), speaker (str), words (list)

    Trả None nếu không khả dụng hoặc lỗi.
    """
    if not is_enabled():
        return None
    if not _WHISPERX_AVAILABLE:
        print("[WARN] diarization_whisperx: whisperx chưa cài (pip install whisperx)", flush=True)
        return None

    try:
        import torch
        device = "cuda" if torch.cuda.is_available() else "cpu"
        compute_type = "float16" if device == "cuda" else "int8"

        # 1. Transcribe với WhisperX (word-level timestamps)
        model = _whisperx.load_model(whisper_model, device, compute_type=compute_type)
        audio = _whisperx.load_audio(audio_path)
        result = model.transcribe(audio, language=language, batch_size=16)

        # 2. Forced alignment
        align_model, metadata = _whisperx.load_align_model(
            language_code=result.get("language", language),
            device=device,
        )
        aligned = _whisperx.align(
            result["segments"], align_model, metadata, audio, device,
            return_char_alignments=False,
        )

        # 3. Diarization (cần pyannote + HF token)
        if _PYANNOTE_AVAILABLE and hf_token:
            diarize_model = _whisperx.DiarizationPipeline(
                use_auth_token=hf_token, device=device
            )
            diarize_segments = diarize_model(
                audio_path, min_speakers=min_speakers, max_speakers=max_speakers
            )
            result_with_speakers = _whisperx.assign_word_speakers(diarize_segments, aligned)
            segments = result_with_speakers.get("segments", [])
        else:
            segments = aligned.get("segments", [])
            for seg in segments:
                seg.setdefault("speaker", "SPEAKER_00")

        # Chuẩn hoá về format nội bộ
        out = []
        for seg in segments:
            out.append({
                "start": float(seg.get("start", 0.0)),
                "end": float(seg.get("end", 0.0)),
                "text": (seg.get("text") or "").strip(),
                "speaker": seg.get("speaker", "SPEAKER_00"),
                "words": seg.get("words", []),
            })
        return out

    except Exception as exc:
        print(f"[WARN] diarization_whisperx: {exc} — fall back to text heuristic", flush=True)
        return None


def enrich_segments_with_speakers(
    segments: List[Dict[str, Any]],
    audio_path: str,
    whisper_model: str = "small",
    hf_token: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Làm giàu segments hiện tại bằng speaker label từ WhisperX.

    Nếu diarization thành công, thêm field "speaker" vào mỗi segment bằng cách
    overlap-match với kết quả WhisperX. Trả segments gốc nếu thất bại.
    """
    if not is_enabled():
        return segments

    diarized = diarize_audio(audio_path, whisper_model=whisper_model, hf_token=hf_token)
    if not diarized:
        return segments

    # Build lookup: mỗi giây → speaker
    def _speaker_at(t: float) -> str:
        best = "SPEAKER_00"
        for d in diarized:
            if d["start"] <= t <= d["end"]:
                best = d.get("speaker", "SPEAKER_00")
                break
        return best

    enriched = []
    for seg in segments:
        mid = (float(seg.get("start", 0.0)) + float(seg.get("end", 0.0))) / 2.0
        seg = dict(seg)
        seg["speaker"] = _speaker_at(mid)
        enriched.append(seg)
    return enriched
