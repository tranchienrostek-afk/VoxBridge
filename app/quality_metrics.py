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
from typing import Optional, List, Dict, Any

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
        "consistency": {},
        "dialogue_intelligibility": {},
        "re_asr_wer": {}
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
