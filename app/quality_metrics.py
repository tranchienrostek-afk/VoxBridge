"""Module đo lường chất lượng lồng tiếng tự động (P0).

Tính toán 8 nhóm chỉ số:
1. Loudness/peak EBU R128 (Integrated LUFS, LRA, True Peak).
2. Clipping (Astats flat factor, peak count).
3. Sync-offset (Offset distribution, violations by LipSyncClass).
4. Tempo-overflow rate.
5. Missing-line rate.
6. Voice consistency (RMS variance across speech segments).
7. Dialogue intelligibility (VI RMS vs English/Original RMS).
8. Re-ASR WER (Whisper transcription of Vietnamese audio compared to expected translations).
"""

from __future__ import annotations

import os
import re
import math
import subprocess
from typing import Optional, List, Dict, Any, Tuple

import numpy as np
import soundfile as sf
from pydub import AudioSegment
from app.artifacts import load_artifact
from app.dub_helpers import transcribe_audio

def calculate_wer(reference: str, hypothesis: str) -> float:
    """Tính toán Word Error Rate (WER) bằng thuật toán Levenshtein distance."""
    # Làm sạch text và tách từ
    ref_words = [w for w in re.split(r'\s+', reference.lower().strip()) if w]
    hyp_words = [w for w in re.split(r'\s+', hypothesis.lower().strip()) if w]
    
    if not ref_words:
        if not hyp_words:
            return 0.0
        return 1.0  # reference rỗng nhưng hypothesis có từ
        
    n = len(ref_words)
    m = len(hyp_words)
    
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        dp[i][0] = i
    for j in range(m + 1):
        dp[0][j] = j
        
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            if ref_words[i - 1] == hyp_words[j - 1]:
                dp[i][j] = dp[i - 1][j - 1]
            else:
                dp[i][j] = min(
                    dp[i - 1][j] + 1,      # deletion
                    dp[i][j - 1] + 1,      # insertion
                    dp[i - 1][j - 1] + 1    # substitution
                )
    return dp[n][m] / n

def _run_ffmpeg_cmd(cmd: List[str]) -> str:
    """Thực thi lệnh ffmpeg và trả về stderr (nơi in log filter)."""
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            timeout=60
        )
        return proc.stderr or ""
    except Exception as e:
        print(f"[WARN] Lỗi khi chạy lệnh ffmpeg: {e}", flush=True)
        return ""

def calculate_ebur128(audio_path: str, ffmpeg_exe: str = "ffmpeg") -> Dict[str, float]:
    """Đo độ lớn âm thanh theo chuẩn EBU R128."""
    cmd = [
        ffmpeg_exe, "-i", audio_path,
        "-filter:a", "ebur128=peak=true",
        "-f", "null", "-"
    ]
    stderr = _run_ffmpeg_cmd(cmd)
    
    metrics = {
        "integrated_loudness": 0.0,
        "loudness_range": 0.0,
        "true_peak": 0.0
    }
    
    i_match = re.search(r"Integrated loudness:\s*\n\s*I:\s*(-?\d+\.?\d*)\s*LUFS", stderr)
    if i_match:
        metrics["integrated_loudness"] = float(i_match.group(1))
        
    lra_match = re.search(r"Loudness range:\s*\n\s*LRA:\s*(-?\d+\.?\d*)\s*LU", stderr)
    if lra_match:
        metrics["loudness_range"] = float(lra_match.group(1))
        
    peak_match = re.search(r"True peak:\s*\n\s*Peak:\s*(-?\d+\.?\d*)\s*(?:dBFS|dBTP)", stderr)
    if peak_match:
        metrics["true_peak"] = float(peak_match.group(1))
        
    return metrics

def calculate_clipping(audio_path: str, ffmpeg_exe: str = "ffmpeg") -> Dict[str, Any]:
    """Đo clipping và độ suy hao tín hiệu bằng astats."""
    cmd = [
        ffmpeg_exe, "-i", audio_path,
        "-filter:a", "astats",
        "-f", "null", "-"
    ]
    stderr = _run_ffmpeg_cmd(cmd)
    
    metrics = {
        "clipping_count": 0,
        "flat_factor": 0.0,
        "peak_level_db": 0.0
    }
    
    flat_matches = re.findall(r"Flat factor:\s*(\d+\.?\d*)", stderr)
    if flat_matches:
        metrics["flat_factor"] = float(flat_matches[-1])
        
    peak_matches = re.findall(r"Peak level dB:\s*(-?\d+\.?\d*)", stderr)
    if peak_matches:
        metrics["peak_level_db"] = float(peak_matches[-1])
        
    peak_count_matches = re.findall(r"Peak count:\s*(\d+\.?\d*)", stderr)
    if peak_count_matches:
        raw_peak_count = int(float(peak_count_matches[-1]))
        # Chỉ coi là clipping thực sự nếu peak gần sát 0.0 dB
        if metrics["peak_level_db"] >= -0.01:
            metrics["clipping_count"] = raw_peak_count
            
    return metrics

def _calculate_variance(data: List[float]) -> float:
    """Tính phương sai mẫu."""
    if not data or len(data) < 2:
        return 0.0
    mean = sum(data) / len(data)
    return sum((x - mean) ** 2 for x in data) / (len(data) - 1)

def _measure_translation_quality(cue_timeline: List[Dict[str, Any]], plan_data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Đo lường chất lượng bản dịch (text-only) bằng cách tái sử dụng detector của guard."""
    if not cue_timeline:
        return {"status": "unavailable", "reason": "thiếu cue_timeline"}
        
    content_mode = "default"
    if plan_data:
        if isinstance(plan_data, dict):
            content_mode = plan_data.get("content_mode") or "default"
        else:
            content_mode = getattr(plan_data, "content_mode", "default")
            
    segments = []
    translations = []
    
    for cue in cue_timeline:
        if cue.get("is_non_speech", False):
            continue
            
        start_ms = cue.get("segment_start_ms", 0.0)
        actual_audio_start = cue.get("actual_audio_start_ms", start_ms)
        actual_audio_end = cue.get("actual_audio_end_ms", start_ms)
        dur_ms = max(0.0, actual_audio_end - actual_audio_start)
        
        seg = {
            "start": start_ms / 1000.0,
            "end": (start_ms + dur_ms) / 1000.0,
            "text": cue.get("text_en", "")
        }
        segments.append(seg)
        translations.append(cue.get("text_vi", ""))
        
    if not segments:
        return {
            "status": "ok",
            "english_unchanged": 0,
            "missing": 0,
            "leakage": 0,
            "over_budget": 0,
            "total_speech_cues": 0
        }
        
    from app.ai_director import find_translation_quality_issues
    issues = find_translation_quality_issues(segments, translations, content_mode)
    
    english_unchanged = 0
    missing = 0
    leakage = 0
    over_budget = 0
    
    for issue in issues:
        code = issue.get("code")
        if code == "english_unchanged":
            english_unchanged += 1
        elif code == "missing_translation":
            missing += 1
        elif code == "english_leakage":
            leakage += 1
        elif code == "over_budget":
            over_budget += 1
            
    return {
        "status": "ok",
        "english_unchanged": english_unchanged,
        "missing": missing,
        "leakage": leakage,
        "over_budget": over_budget,
        "total_speech_cues": len(segments)
    }

# ---------------------------------------------------------------------------
# Phase 1 — Naturalness Critic Lite
# Thuần numpy/soundfile (đã có trong requirements.txt). Fail-open: thiếu stem
# → status=unavailable, không bao giờ trả 0.0 (0.0 đọc như "hoàn hảo").
# ---------------------------------------------------------------------------

def _modulation_cosine(env_a: np.ndarray, env_b: np.ndarray, hop_ms: float = 10.0) -> float:
    """Cosine phổ điều biến 1–8 Hz của hai bao hình năng lượng.

    Đây là "vân tay tiết tấu": giá trị cao ↔ VI nhấn/nghỉ đúng chỗ như EN.
    hop_ms = 10 → sr_mod = 100 Hz → dải 1–8 Hz ứng với nhịp lời/ngắt nghỉ.
    """
    L = max(len(env_a), len(env_b))
    if L < 8:
        return float("nan")
    a = np.interp(np.linspace(0.0, 1.0, L), np.linspace(0.0, 1.0, len(env_a)), env_a)
    b = np.interp(np.linspace(0.0, 1.0, L), np.linspace(0.0, 1.0, len(env_b)), env_b)
    sr_mod = 1000.0 / hop_ms
    freqs = np.fft.rfftfreq(L, d=1.0 / sr_mod)
    band = (freqs >= 1.0) & (freqs <= 8.0)
    if not band.any():
        return float("nan")
    fa = np.abs(np.fft.rfft(a - a.mean()))[band]
    fb = np.abs(np.fft.rfft(b - b.mean()))[band]
    denom = float(np.linalg.norm(fa) * np.linalg.norm(fb))
    if denom < 1e-8:
        return float("nan")
    return float(np.clip(np.dot(fa, fb) / denom, 0.0, 1.0))


def _measure_naturalness(
    cue_timeline: List[Dict[str, Any]],
    orig_wav: str,
    vi_wav: str,
) -> Dict[str, Any]:
    """Phase 1 Naturalness Critic Lite — chỉ ĐO, không đổi render.

    6 metric từ cue_timeline + 2 stem WAV (nếu có):
      rhythm_sync  0.18 — phổ điều biến năng lượng EN vs VI
      pause_match  0.14 — tỉ lệ im lặng đầu/đuôi khớp nhau
      isochrony    0.14 — applied_tempo gần 1.0
      sync_cost    0.12 — actual_start gần segment_start
      tone_health  0.06 — phạt tempo > 1.3x (phá thanh điệu)
      mix_intel    0.04 — VI RMS vs EN RMS trong cùng cửa sổ

    NaturalnessScore = tổng trọng số chuẩn hoá (bỏ metric thiếu dữ liệu).
    Ngưỡng: ≥ 0.82 ok · 0.70–0.82 warning · < 0.70 poor.
    """
    if not cue_timeline:
        return {"status": "unavailable", "reason": "thiếu cue_timeline"}

    from app.prosody import energy_envelope, speech_bounds, estimate_f0_median, spectral_profile_vector

    stems_ok = os.path.exists(orig_wav) and os.path.exists(vi_wav)
    en_data: Optional[np.ndarray] = None
    vi_data: Optional[np.ndarray] = None
    sr_en = sr_vi = 1
    if stems_ok:
        try:
            en_data, sr_en = sf.read(orig_wav, dtype="float32", always_2d=False)
            vi_data, sr_vi = sf.read(vi_wav, dtype="float32", always_2d=False)
            if en_data.ndim == 2:
                en_data = en_data.mean(axis=1)
            if vi_data.ndim == 2:
                vi_data = vi_data.mean(axis=1)
            en_data = np.ascontiguousarray(en_data, dtype=np.float32)
            vi_data = np.ascontiguousarray(vi_data, dtype=np.float32)
        except Exception as exc:
            print(f"[WARN] naturalness: không đọc stem WAV ({exc})", flush=True)
            stems_ok = False
            en_data = vi_data = None

    WEIGHTS = {
        "rhythm_sync": 0.18,
        "pause_match": 0.14,
        "isochrony": 0.14,
        "sync_cost": 0.12,
        "voice_consistency": 0.08,
        "f0_continuity": 0.06,
        "tone_health": 0.06,
        "mix_intelligibility": 0.04,
    }

    rhythm_vals: List[float] = []
    pause_vals: List[float] = []
    isochrony_vals: List[float] = []
    sync_cost_vals: List[float] = []
    tone_health_vals: List[float] = []
    mix_intel_vals: List[float] = []
    per_cue: List[dict] = []
    # voice_consistency / f0_continuity: computed on the VI stem only (they
    # measure whether the DUBBED narrator stays the same speaker/pitch across
    # cues, independent of how well it tracks the English original).
    f0_by_idx: List[Tuple[Any, float]] = []
    spectral_by_idx: List[Tuple[Any, np.ndarray]] = []

    for cue in cue_timeline:
        if cue.get("is_non_speech", False):
            continue

        cue_r: dict = {"idx": cue["idx"]}

        # isochrony: applied_tempo gần 1.0 là tốt
        app_tempo = float(cue.get("applied_tempo") or 1.0)
        isochrony = float(np.clip(1.0 - (app_tempo - 1.0) / 0.5, 0.0, 1.0))
        isochrony_vals.append(isochrony)
        cue_r["isochrony"] = round(isochrony, 3)

        # sync_cost: actual_start gần segment_start
        actual_ms = cue.get("actual_audio_start_ms")
        seg_ms = float(cue.get("segment_start_ms") or 0.0)
        if actual_ms is not None:
            offset_ms = abs(float(actual_ms) - seg_ms)
            sync_score = float(np.clip(1.0 - offset_ms / 500.0, 0.0, 1.0))
            sync_cost_vals.append(sync_score)
            cue_r["sync_cost"] = round(sync_score, 3)

        # tone_health: phạt tempo > 1.3x (atempo kéo giãn mạnh → biến dạng thanh)
        if app_tempo <= 1.1:
            tone_h = 1.0
        elif app_tempo <= 1.3:
            tone_h = 1.0 - (app_tempo - 1.1) / 0.2 * 0.2
        else:
            tone_h = max(0.0, 0.8 - (app_tempo - 1.3) / 0.2 * 0.4)
        tone_health_vals.append(tone_h)
        cue_r["tone_health"] = round(tone_h, 3)

        # rhythm_sync + pause_match + mix_intelligibility (cần stems)
        if stems_ok and actual_ms is not None and en_data is not None and vi_data is not None:
            try:
                end_ms_val = cue.get("actual_audio_end_ms")
                wav_dur = cue.get("wav_dur_ms") or 0
                end_ms = float(end_ms_val if end_ms_val is not None else float(actual_ms) + wav_dur)
                if end_ms <= float(actual_ms):
                    per_cue.append(cue_r)
                    continue

                en_s = int(float(actual_ms) / 1000.0 * sr_en)
                en_e = min(int(end_ms / 1000.0 * sr_en), len(en_data))
                vi_s = int(float(actual_ms) / 1000.0 * sr_vi)
                vi_e = min(int(end_ms / 1000.0 * sr_vi), len(vi_data))

                en_sl = en_data[en_s:en_e] if en_e > en_s else np.zeros(0, dtype=np.float32)
                vi_sl = vi_data[vi_s:vi_e] if vi_e > vi_s else np.zeros(0, dtype=np.float32)

                if len(en_sl) >= 80 and len(vi_sl) >= 80:
                    en_env = energy_envelope(en_sl, sr_en, hop_ms=10.0)
                    vi_env = energy_envelope(vi_sl, sr_vi, hop_ms=10.0)
                    rs = _modulation_cosine(en_env, vi_env)
                    if not math.isnan(rs):
                        rhythm_vals.append(rs)
                        cue_r["rhythm_sync"] = round(rs, 3)

                    # pause_match
                    en_dur = len(en_sl) / sr_en
                    vi_dur = len(vi_sl) / sr_vi
                    en_on, en_off = speech_bounds(en_sl, sr_en)
                    vi_on, vi_off = speech_bounds(vi_sl, sr_vi)
                    en_pr = max(0.0, en_dur - (en_off - en_on)) / max(en_dur, 1e-4)
                    vi_pr = max(0.0, vi_dur - (vi_off - vi_on)) / max(vi_dur, 1e-4)
                    pm = float(np.clip(1.0 - abs(en_pr - vi_pr), 0.0, 1.0))
                    pause_vals.append(pm)
                    cue_r["pause_match"] = round(pm, 3)

                if len(vi_sl) > 0 and len(en_sl) > 0:
                    vi_rms = float(np.sqrt(np.mean(vi_sl ** 2)))
                    en_rms = float(np.sqrt(np.mean(en_sl ** 2)))
                    if en_rms > 1e-8:
                        ratio = vi_rms / en_rms
                        if ratio < 0.3:
                            mi = ratio / 0.3 * 0.5
                        elif ratio <= 1.0:
                            mi = 0.5 + 0.5 * ratio
                        elif ratio <= 2.0:
                            mi = 1.0 - (ratio - 1.0) / 1.0 * 0.3
                        else:
                            mi = max(0.0, 0.7 - (ratio - 2.0) / 2.0 * 0.7)
                        mi = float(np.clip(mi, 0.0, 1.0))
                        mix_intel_vals.append(mi)
                        cue_r["mix_intelligibility"] = round(mi, 3)

                # voice_consistency / f0_continuity: VI-only, no EN dependency.
                if len(vi_sl) >= 256:
                    f0 = estimate_f0_median(vi_sl, sr_vi)
                    if f0 is not None:
                        f0_by_idx.append((cue["idx"], f0))
                        cue_r["f0_hz"] = round(f0, 1)
                    spec_vec = spectral_profile_vector(vi_sl, sr_vi)
                    if spec_vec is not None:
                        spectral_by_idx.append((cue["idx"], spec_vec))
            except Exception as exc2:
                print(f"[WARN] naturalness cue {cue.get('idx')}: {exc2}", flush=True)

        per_cue.append(cue_r)

    def _avg(vals: list) -> Optional[float]:
        return float(np.mean(vals)) if vals else None

    # f0_continuity: penalize big pitch jumps between ADJACENT cues (by cue
    # order, not audio position) — a sudden multi-semitone jump reads as an
    # unnatural persona flicker even when each cue's pitch is individually
    # plausible.
    f0_continuity_val: Optional[float] = None
    if len(f0_by_idx) >= 2:
        f0_sorted = sorted(f0_by_idx, key=lambda pair: pair[0])
        jump_scores = []
        for (_, f0_a), (_, f0_b) in zip(f0_sorted, f0_sorted[1:]):
            if f0_a > 0 and f0_b > 0:
                jump_semitones = abs(12.0 * math.log2(f0_b / f0_a))
                jump_scores.append(float(np.clip(1.0 - jump_semitones / 12.0, 0.0, 1.0)))
        f0_continuity_val = _avg(jump_scores)

    # voice_consistency: cosine similarity of each cue's spectral-shape vector
    # to the video-wide median vector. Low similarity flags a probable
    # voice/timbre swap (e.g. an edge_tts fallback cue in an otherwise
    # VieNeu-voiced video) — the direct measuring stick for the "1 video = 1
    # giọng" invariant.
    voice_consistency_val: Optional[float] = None
    voice_consistency_outliers: List[Any] = []
    if len(spectral_by_idx) >= 2:
        matrix = np.stack([vec for _, vec in spectral_by_idx])
        median_vec = np.median(matrix, axis=0)
        median_norm = float(np.linalg.norm(median_vec))
        sims: List[float] = []
        for _cue_idx, vec in spectral_by_idx:
            vec_norm = float(np.linalg.norm(vec))
            if median_norm < 1e-8 or vec_norm < 1e-8:
                sims.append(0.0)
            else:
                sims.append(float(np.dot(vec, median_vec) / (vec_norm * median_norm)))
        voice_consistency_val = float(np.clip(np.mean(sims), 0.0, 1.0))
        outlier_thresh = voice_consistency_val - 0.15
        voice_consistency_outliers = [
            cue_idx for (cue_idx, _vec), sim in zip(spectral_by_idx, sims) if sim < outlier_thresh
        ]

    metric_vals = {
        "rhythm_sync": _avg(rhythm_vals),
        "pause_match": _avg(pause_vals),
        "isochrony": _avg(isochrony_vals),
        "sync_cost": _avg(sync_cost_vals),
        "voice_consistency": voice_consistency_val,
        "f0_continuity": f0_continuity_val,
        "tone_health": _avg(tone_health_vals),
        "mix_intelligibility": _avg(mix_intel_vals),
    }

    total_w = sum(WEIGHTS[k] for k, v in metric_vals.items() if v is not None)
    if total_w < 0.01:
        return {"status": "unavailable", "reason": "không đủ dữ liệu tính điểm"}

    weighted_sum = sum(v * WEIGHTS[k] for k, v in metric_vals.items() if v is not None)
    score = weighted_sum / total_w

    warnings: List[str] = []
    if metric_vals["isochrony"] is not None and metric_vals["isochrony"] < 0.7:
        n_bad = sum(1 for v in isochrony_vals if v < 0.7)
        warnings.append(f"isochrony={metric_vals['isochrony']:.2f}: {n_bad} câu kéo giãn mạnh")
    if metric_vals["tone_health"] is not None and metric_vals["tone_health"] < 0.7:
        warnings.append(f"tone_health={metric_vals['tone_health']:.2f}: tempo > 1.3x → thanh điệu có thể bị méo")
    if metric_vals["rhythm_sync"] is not None and metric_vals["rhythm_sync"] < 0.5:
        warnings.append(f"rhythm_sync={metric_vals['rhythm_sync']:.2f}: nhịp VI khác xa EN gốc")
    if metric_vals["sync_cost"] is not None and metric_vals["sync_cost"] < 0.7:
        warnings.append(f"sync_cost={metric_vals['sync_cost']:.2f}: audio đặt lệch nhiều so với gốc")
    if metric_vals["voice_consistency"] is not None and metric_vals["voice_consistency"] < 0.85:
        warnings.append(
            f"voice_consistency={metric_vals['voice_consistency']:.2f}: "
            f"{len(voice_consistency_outliers)} câu có timbre lệch khỏi giọng chung — có thể lẫn giọng"
        )
    if metric_vals["f0_continuity"] is not None and metric_vals["f0_continuity"] < 0.7:
        warnings.append(f"f0_continuity={metric_vals['f0_continuity']:.2f}: cao độ nhảy mạnh giữa các câu liền kề")

    if score >= 0.82:
        level = "ok"
    elif score >= 0.70:
        level = "warning"
    else:
        level = "poor"

    return {
        "status": "ok",
        "naturalness_score": round(score, 3),
        "level": level,
        "metrics": {k: (round(v, 3) if v is not None else None) for k, v in metric_vals.items()},
        "per_cue": per_cue,
        "warnings": warnings,
        "stems_used": stems_ok,
        "voice_consistency_outliers": voice_consistency_outliers,
    }


def run_all_quality_metrics(

    run_dir: str,
    ffmpeg_exe: str = "ffmpeg",
    whisper_model: str = "small",
    run_wer: bool = False
) -> Dict[str, Any]:
    """Chạy toàn bộ các đo lường chất lượng cho run directory."""
    out = {
        "loudness": {},
        "clipping": {},
        "sync_offset": {},
        "tempo_overflow": {},
        "missing_line": {},
        "translation_quality": {},
        "consistency": {},
        "dialogue_intelligibility": {},
        "re_asr_wer": {},
        "naturalness": {},
    }
    
    # 1. Load artifacts
    cue_timeline = load_artifact(run_dir, "cue_timeline")
    if not cue_timeline:
        cue_timeline = []
        
    plan_data = load_artifact(run_dir, "episode_plan")
    turns_by_idx = {}
    if plan_data and "turns" in plan_data:
        for t in plan_data["turns"]:
            turns_by_idx[t["idx"]] = t
            
    # Xác định đường dẫn các file audio
    temp_vi_wav = os.path.join(run_dir, "temp_vietnamese_audio.wav")
    temp_orig_wav = os.path.join(run_dir, "temp_original_audio.wav")
    
    # 2. Đo Loudness & Clipping (nếu có file Vietnamese audio).
    # Thiếu file → trạng thái "unavailable" (KHÔNG trả 0.0 vì 0.0 đọc như "hoàn hảo").
    if os.path.exists(temp_vi_wav):
        out["loudness"] = calculate_ebur128(temp_vi_wav, ffmpeg_exe)
        out["loudness"]["status"] = "ok"
        out["clipping"] = calculate_clipping(temp_vi_wav, ffmpeg_exe)
        out["clipping"]["status"] = "ok"
    else:
        _reason = "thiếu temp_vietnamese_audio.wav (chạy job với QUALITY_KEEP_STEMS=1)"
        out["loudness"] = {"status": "unavailable", "reason": _reason}
        out["clipping"] = {"status": "unavailable", "reason": _reason}
        
    # 3. Tính toán từ cue_timeline
    total_cues = len(cue_timeline)
    missing_count = 0
    overflow_count = 0
    
    offsets: List[float] = []
    distribution = {"0_50ms": 0, "50_120ms": 0, "120_200ms": 0, "gt_200ms": 0}
    
    # Ràng buộc lệch nhịp theo lớp lip-sync (closeup <= 120ms, thường <= 200ms)
    closeup_violations = 0
    normal_violations = 0
    
    for cue in cue_timeline:
        idx = cue["idx"]
        is_non_speech = cue.get("is_non_speech", False)
        
        # Check missing line
        if not is_non_speech:
            if cue.get("actual_audio_start_ms") is None or not cue.get("text_vi"):
                missing_count += 1
                
        # Check tempo overflow
        if cue.get("exceeded_cap", False):
            overflow_count += 1
            
        # Check sync offset
        start_ms = cue.get("actual_audio_start_ms")
        seg_start_ms = cue.get("segment_start_ms")
        
        if start_ms is not None and seg_start_ms is not None:
            offset = abs(start_ms - seg_start_ms)
            offsets.append(offset)
            
            # Phân loại phân phối
            if offset < 50:
                distribution["0_50ms"] += 1
            elif offset < 120:
                distribution["50_120ms"] += 1
            elif offset < 200:
                distribution["120_200ms"] += 1
            else:
                distribution["gt_200ms"] += 1
                
            # Đếm vi phạm theo class
            turn_meta = turns_by_idx.get(idx)
            is_closeup = False
            if turn_meta:
                is_closeup = turn_meta.get("lip_sync_class") in ("tight_closeup", "normal_onscreen")
                
            if is_closeup:
                if offset > 120:
                    closeup_violations += 1
            else:
                if offset > 200:
                    normal_violations += 1
                    
    # Lưu kết quả sync_offset
    mean_offset = sum(offsets) / len(offsets) if offsets else 0.0
    max_offset = max(offsets) if offsets else 0.0
    
    # Độ lệch chuẩn offset
    if len(offsets) >= 2:
        mean_val = mean_offset
        variance_val = sum((x - mean_val) ** 2 for x in offsets) / (len(offsets) - 1)
        std_dev = math.sqrt(variance_val)
    else:
        std_dev = 0.0
        
    out["sync_offset"] = {
        "status": "ok" if offsets else "unavailable",
        "mean_offset_ms": mean_offset,
        "max_offset_ms": max_offset,
        "std_dev_offset_ms": std_dev,
        "violations_closeup": closeup_violations,
        "violations_normal": normal_violations,
        "distribution": distribution
    }

    # Tempo overflow
    out["tempo_overflow"] = {
        "status": "ok" if total_cues > 0 else "unavailable",
        "overflow_rate": (overflow_count / total_cues) if total_cues > 0 else 0.0,
        "total_cues": total_cues,
        "overflow_count": overflow_count
    }

    # Missing lines
    out["missing_line"] = {
        "status": "ok" if total_cues > 0 else "unavailable",
        "missing_rate": (missing_count / total_cues) if total_cues > 0 else 0.0,
        "total_cues": total_cues,
        "missing_count": missing_count
    }

    # 3b. Translation-quality (text-only) — TÁI SỬ DỤNG detector của guard để ĐO
    # đúng thứ guard phải ngăn: english_unchanged / missing / leakage / over_budget.
    # Nối vòng A↔B: harness chứng minh guard hiệu quả + bắt khi guard trượt.
    out["translation_quality"] = _measure_translation_quality(cue_timeline, plan_data)

    # 4. Tính toán Voice Consistency (RMS variance) & Intelligibility
    vi_dbfs_list: List[float] = []
    intelligibility_ratios: List[float] = []
    louder_count = 0
    speech_placed_count = 0
    
    if os.path.exists(temp_vi_wav) and os.path.exists(temp_orig_wav):
        try:
            vi_audio = AudioSegment.from_file(temp_vi_wav)
            orig_audio = AudioSegment.from_file(temp_orig_wav)
            
            for cue in cue_timeline:
                if cue.get("is_non_speech", False):
                    continue
                start_ms = cue.get("actual_audio_start_ms")
                end_ms = cue.get("actual_audio_end_ms")
                
                if start_ms is not None and end_ms is not None and end_ms > start_ms:
                    # Cắt track tiếng Việt
                    vi_seg = vi_audio[start_ms:end_ms]
                    # Cắt track tiếng Anh gốc
                    orig_seg = orig_audio[start_ms:end_ms]
                    
                    vi_rms = vi_seg.rms
                    orig_rms = orig_seg.rms
                    
                    if vi_rms > 0:
                        vi_dbfs_list.append(vi_seg.dBFS)
                        speech_placed_count += 1
                        
                        # Dialogue intelligibility: tỉ lệ VI vs original trong vùng thoại
                        ratio = vi_rms / (orig_rms + 1e-5)
                        intelligibility_ratios.append(ratio)
                        
                        # So sánh âm lượng
                        if vi_rms > orig_rms:
                            louder_count += 1
        except Exception as e:
            print(f"[WARN] Lỗi khi tính toán RMS/Consistency: {e}", flush=True)

    if speech_placed_count > 0:
        avg_intel = sum(intelligibility_ratios) / len(intelligibility_ratios)
        louder_pct = louder_count / speech_placed_count * 100.0
        out["consistency"] = {"status": "ok", "dbfs_variance": _calculate_variance(vi_dbfs_list)}
        out["dialogue_intelligibility"] = {
            "status": "ok",
            "average_ratio": avg_intel,
            "vietnamese_louder_percentage": louder_pct,
        }
    else:
        # Thiếu một trong hai stem (VI/gốc) → KHÔNG bịa 0.0 (đọc như "hoàn hảo").
        _reason = "cần cả temp_vietnamese_audio.wav và temp_original_audio.wav"
        out["consistency"] = {"status": "unavailable", "reason": _reason}
        out["dialogue_intelligibility"] = {"status": "unavailable", "reason": _reason}
    
    # 4b. Phase 1 Naturalness Critic Lite (đo nhịp/isochrony/sync/tone, warning-only)
    out["naturalness"] = _measure_naturalness(cue_timeline, temp_orig_wav, temp_vi_wav)

    # 5. Re-ASR WER (chạy Whisper tiếng Việt nếu được kích hoạt)
    if run_wer and os.path.exists(temp_vi_wav):
        try:
            print(f"[ASR] Bắt đầu nhận diện lại track tiếng Việt bằng Whisper ({whisper_model})...", flush=True)
            asr_res = transcribe_audio(temp_vi_wav, model_name=whisper_model, language="vi")
            
            # Ghép chuỗi hypothesis
            hyp_segments = asr_res.get("segments", [])
            hyp_text = " ".join([seg["text"] for seg in hyp_segments])
            
            # Ghép chuỗi reference từ cue_timeline
            ref_texts = []
            for cue in cue_timeline:
                if not cue.get("is_non_speech", False) and cue.get("text_vi"):
                    ref_texts.append(cue["text_vi"])
            ref_text = " ".join(ref_texts)
            
            wer_val = calculate_wer(ref_text, hyp_text)
            out["re_asr_wer"] = {
                "wer": wer_val,
                "transcription": hyp_text,
                "reference": ref_text
            }
        except Exception as e:
            print(f"[WARN] Không chạy được Re-ASR WER: {e}", flush=True)
            out["re_asr_wer"] = {
                "wer": 1.0,
                "error": str(e)
            }
            
    return out
