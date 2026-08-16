#!/usr/bin/env python3
"""CLI tool to generate quality report for dubbed videos (P0).

Usage:
  python validation/run_quality_report.py --run-dir output/test_job_...
  python validation/run_quality_report.py --video output_vi.mp4 --srt source.srt
"""

import os
import sys
import json
import argparse
import subprocess
from typing import Dict, Any, List

# Add workspace root to python path so we can import from app
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
except AttributeError:
    pass

from app.quality_metrics import run_all_quality_metrics
from app.dub_helpers import parse_subtitle_file

def resolve_ffmpeg_exe() -> str:
    """Tìm đường dẫn ffmpeg.exe trong workspace."""
    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ffmpeg_local = os.path.join(root_dir, "ffmpeg.exe")
    if os.path.exists(ffmpeg_local):
        return ffmpeg_local
    return "ffmpeg"

def parse_args():
    parser = argparse.ArgumentParser(description="Đánh giá chất lượng video lồng tiếng (P0).")
    parser.add_argument("--run-dir", type=str, help="Thư mục chạy (chứa artifacts và các file temp).")
    parser.add_argument("--video", type=str, help="Đường dẫn video đã lồng tiếng (chế độ fallback).")
    parser.add_argument("--srt", type=str, help="Đường dẫn file phụ đề (chế độ fallback).")
    parser.add_argument("--wer", action="store_true", help="Chạy Re-ASR WER (tốn thời gian).")
    parser.add_argument("--whisper-model", type=str, default="small", help="Whisper model cho Re-ASR WER.")
    return parser.parse_args()

def check_success_gates(metrics: Dict[str, Any]) -> Dict[str, Any]:
    """Kiểm tra các cổng chất lượng (Release Gates) từ spec §2."""
    gates = {}
    
    # 1. Loudness: [-25.0, -19.0] LUFS
    loudness = metrics.get("loudness", {})
    lufs = loudness.get("integrated_loudness")
    if lufs is not None:
        gates["loudness"] = {
            "status": "PASS" if -25.0 <= lufs <= -19.0 else "FAIL",
            "value": f"{lufs:.2f} LUFS",
            "target": "[-25.0, -19.0] LUFS"
        }
    else:
        gates["loudness"] = {"status": "N/A", "value": "N/A", "target": "[-25.0, -19.0] LUFS"}
        
    # 2. True Peak <= -1.0 dBTP
    tp = loudness.get("true_peak")
    if tp is not None:
        gates["true_peak"] = {
            "status": "PASS" if tp <= -1.0 else "FAIL",
            "value": f"{tp:.2f} dBTP",
            "target": "<= -1.0 dBTP"
        }
    else:
        gates["true_peak"] = {"status": "N/A", "value": "N/A", "target": "<= -1.0 dBTP"}
        
    # 3. Clipping Count == 0
    clipping = metrics.get("clipping", {})
    clip_count = clipping.get("clipping_count")
    if clip_count is not None:
        gates["clipping"] = {
            "status": "PASS" if clip_count == 0 else "FAIL",
            "value": f"{clip_count} samples",
            "target": "0 samples"
        }
    else:
        gates["clipping"] = {"status": "N/A", "value": "N/A", "target": "0 samples"}
        
    # 4. Sync Closeup Violations == 0
    sync = metrics.get("sync_offset", {})
    closeup_v = sync.get("violations_closeup")
    if closeup_v is not None:
        gates["sync_closeup"] = {
            "status": "PASS" if closeup_v == 0 else "FAIL",
            "value": f"{closeup_v} cues",
            "target": "0 cues (>120ms)"
        }
    else:
        gates["sync_closeup"] = {"status": "N/A", "value": "N/A", "target": "0 cues (>120ms)"}
        
    # 5. Sync Normal Violations == 0
    normal_v = sync.get("violations_normal")
    if normal_v is not None:
        gates["sync_normal"] = {
            "status": "PASS" if normal_v == 0 else "FAIL",
            "value": f"{normal_v} cues",
            "target": "0 cues (>200ms)"
        }
    else:
        gates["sync_normal"] = {"status": "N/A", "value": "N/A", "target": "0 cues (>200ms)"}
        
    # 6. Missing Lines == 0
    missing = metrics.get("missing_line", {})
    m_count = missing.get("missing_count")
    if m_count is not None:
        gates["missing_lines"] = {
            "status": "PASS" if m_count == 0 else "FAIL",
            "value": f"{m_count} cues",
            "target": "0 cues"
        }
    else:
        gates["missing_lines"] = {"status": "N/A", "value": "N/A", "target": "0 cues"}
        
    # 7. Tempo Overflow == 0 (exceeded_cap)
    overflow = metrics.get("tempo_overflow", {})
    o_count = overflow.get("overflow_count")
    if o_count is not None:
        gates["tempo_overflow"] = {
            "status": "PASS" if o_count == 0 else "FAIL",
            "value": f"{o_count} cues",
            "target": "0 cues (applied > cap)"
        }
    else:
        gates["tempo_overflow"] = {"status": "N/A", "value": "N/A", "target": "0 cues (applied > cap)"}
        
    # 8. Translation English Unchanged == 0
    t_quality = metrics.get("translation_quality", {})
    t_status = t_quality.get("status")
    if t_status == "ok":
        eng_unchanged = t_quality.get("english_unchanged")
        if eng_unchanged is not None:
            gates["translation_english_unchanged"] = {
                "status": "PASS" if eng_unchanged == 0 else "FAIL",
                "value": f"{eng_unchanged} cues",
                "target": "0 cues unchanged"
            }
        else:
            gates["translation_english_unchanged"] = {"status": "N/A", "value": "N/A", "target": "0 cues unchanged"}
            
        # 9. Translation Missing == 0
        missing_tr = t_quality.get("missing")
        if missing_tr is not None:
            gates["translation_missing"] = {
                "status": "PASS" if missing_tr == 0 else "FAIL",
                "value": f"{missing_tr} cues",
                "target": "0 cues missing"
            }
        else:
            gates["translation_missing"] = {"status": "N/A", "value": "N/A", "target": "0 cues missing"}
    else:
        gates["translation_english_unchanged"] = {"status": "N/A", "value": "N/A", "target": "0 cues unchanged"}
        gates["translation_missing"] = {"status": "N/A", "value": "N/A", "target": "0 cues missing"}
        
    # Naturalness (Phase 1 Lite) — warning-only, NGOÀI CORE_GATES
    nat = metrics.get("naturalness", {})
    nat_status = nat.get("status")
    if nat_status == "ok":
        nat_score = nat.get("naturalness_score", 0.0)
        nat_level = nat.get("level", "ok")
        if nat_level == "poor":
            gates["naturalness"] = {
                "status": "WARN",
                "value": f"{nat_score:.3f}",
                "target": "≥ 0.70",
                "note": "WARNING-ONLY — không block release",
            }
        else:
            gates["naturalness"] = {
                "status": "OK",
                "value": f"{nat_score:.3f}",
                "target": "≥ 0.70",
            }
    else:
        gates["naturalness"] = {"status": "N/A", "value": "N/A", "target": "≥ 0.70"}

    # Voice-drift warning (Phase 1) — số câu bị đổi sang giọng edge_tts hoặc bỏ
    # qua hoàn toàn, đọc từ tts_quality_events.jsonl. WARNING-ONLY, NGOÀI
    # CORE_GATES (không block release) nhưng cảnh báo TO vì vi phạm nguyên tắc
    # "1 video = 1 giọng narrator".
    tts_events = metrics.get("tts_quality_events", {})
    fallback_n = tts_events.get("tts_fallback_count")
    failed_n = tts_events.get("tts_cue_failed_count")
    if fallback_n is not None:
        drift_n = fallback_n + (failed_n or 0)
        gates["voice_drift"] = {
            "status": "PASS" if drift_n == 0 else "WARN",
            "value": f"{fallback_n} đổi giọng edge_tts / {failed_n or 0} câu bỏ qua",
            "target": "0 câu đổi giọng, 0 câu bỏ qua",
        }
        if drift_n:
            gates["voice_drift"]["note"] = (
                "⚠️ WARNING-ONLY — không block release, nhưng vi phạm nguyên tắc 1 giọng narrator"
            )
    else:
        gates["voice_drift"] = {"status": "N/A", "value": "N/A", "target": "0 câu đổi giọng, 0 câu bỏ qua"}

    # Overall Release Decision
    # PASS chỉ khi TẤT CẢ gate cốt lõi được đo thật VÀ đạt.
    # Gate cốt lõi N/A → INSUFFICIENT_DATA (không bao giờ PASS từ dữ liệu rỗng).
    CORE_GATES = {
        "loudness", "true_peak", "clipping", "sync_closeup", "sync_normal",
        "missing_lines", "tempo_overflow", "translation_english_unchanged", "translation_missing"
        # NOTE: "naturalness" cố ý không nằm trong CORE_GATES (warning-only)
    }
    has_fail = any(v.get("status") == "FAIL" for k, v in gates.items() if isinstance(v, dict))
    has_insufficient = any(
        v.get("status") == "N/A"
        for k, v in gates.items()
        if k in CORE_GATES and isinstance(v, dict)
    )

    if has_fail:
        gates["decision"] = "FAIL"
    elif has_insufficient:
        gates["decision"] = "INSUFFICIENT_DATA"
    else:
        gates["decision"] = "PASS"
    return gates

def generate_html_report(job_id: str, metrics: Dict[str, Any], gates: Dict[str, Any], cue_timeline: List[Dict[str, Any]]) -> str:
    """Tạo trang báo cáo HTML chất lượng cao (Sleek Dark Mode)."""
    # Precompute display values — tránh nhúng dict "unavailable" vào f-string
    _decision = gates.get("decision", "FAIL")
    _badge_cls = "pass" if _decision == "PASS" else ("warn" if _decision == "INSUFFICIENT_DATA" else "fail")

    t_quality = metrics.get("translation_quality", {})
    if t_quality.get("status") == "ok":
        eng_unchanged = t_quality.get("english_unchanged", 0)
        missing_tr = t_quality.get("missing", 0)
        leakage = t_quality.get("leakage", 0)
        over_budget = t_quality.get("over_budget", 0)
        
        t_val = f"{eng_unchanged + missing_tr} lỗi chặn"
        
        # Determine status class and message
        if eng_unchanged > 0 or missing_tr > 0:
            t_status_class = "fail"
            t_status_text = f"FAIL: {eng_unchanged} giữ nguyên EN, {missing_tr} thiếu dịch"
        elif leakage > 0 or over_budget > 0:
            t_status_class = "warn"
            t_status_text = f"CẢNH BÁO: {leakage} lọt EN, {over_budget} quá từ"
        else:
            t_status_class = "pass"
            t_status_text = "PASS: Bản dịch sạch & khớp nhịp"
    else:
        t_val = "N/A"
        t_status_class = "warn"
        t_status_text = "Không có dữ liệu bản dịch (chỉ chạy --video)"

    _di = metrics.get("dialogue_intelligibility", {})
    if _di.get("status") == "ok":
        _avg_ratio = f"{_di.get('average_ratio', 0.0):.2f}x"
        _louder_pct = f"VI louder: {_di.get('vietnamese_louder_percentage', 0.0):.1f}%"
    else:
        _avg_ratio = "N/A"
        _louder_pct = "Không đủ dữ liệu audio"

    _lm = metrics.get("loudness", {})
    _lra = f"{_lm.get('loudness_range', 'N/A')} LU" if _lm.get("status") == "ok" else "N/A"

    _wer_data = metrics.get("re_asr_wer", {})
    _wer = f"{_wer_data.get('wer', 0.0) * 100:.1f}%" if _wer_data.get("wer") is not None else "N/A"

    _nat = metrics.get("naturalness", {})
    if _nat.get("status") == "ok":
        _nat_score = f"{_nat.get('naturalness_score', 0.0):.3f}"
        _nat_level = _nat.get("level", "ok")
        _nat_status_cls = "pass" if _nat_level == "ok" else ("warn" if _nat_level == "warning" else "fail")
        _nat_warnings = "; ".join(_nat.get("warnings", [])) or "Không có cảnh báo"
        _iso = _nat.get("metrics", {}).get("isochrony")
        _tone = _nat.get("metrics", {}).get("tone_health")
        _rhythm = _nat.get("metrics", {}).get("rhythm_sync")
        _nat_detail = f"iso={_iso:.2f} tone={_tone:.2f}" + (f" rhythm={_rhythm:.2f}" if _rhythm is not None else " rhythm=N/A")
    else:
        _nat_score = "N/A"
        _nat_status_cls = "warn"
        _nat_warnings = "Cần QUALITY_KEEP_STEMS=1 để đo rhythm/pause"
        _nat_detail = "Chưa có stem WAV"

    # CSS & Layout
    html = f"""<!DOCTYPE html>
<html lang="vi">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Quality Audit Report - {job_id}</title>
    <style>
        :root {{
            --bg-color: #0f172a;
            --card-bg: #1e293b;
            --text-color: #f8fafc;
            --text-muted: #94a3b8;
            --primary: #3b82f6;
            --success: #10b981;
            --warning: #f59e0b;
            --danger: #ef4444;
            --border: #334155;
        }}
        body {{
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
            background-color: var(--bg-color);
            color: var(--text-color);
            margin: 0;
            padding: 24px;
            line-height: 1.5;
        }}
        .container {{
            max-width: 1200px;
            margin: 0 auto;
        }}
        header {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            border-bottom: 1px solid var(--border);
            padding-bottom: 16px;
            margin-bottom: 24px;
        }}
        h1 {{
            margin: 0;
            font-size: 24px;
            font-weight: 700;
        }}
        .badge {{
            padding: 6px 12px;
            border-radius: 9999px;
            font-size: 14px;
            font-weight: 600;
            text-transform: uppercase;
        }}
        .badge-pass {{ background-color: rgba(16, 185, 129, 0.2); color: var(--success); border: 1px solid var(--success); }}
        .badge-fail {{ background-color: rgba(239, 68, 68, 0.2); color: var(--danger); border: 1px solid var(--danger); }}
        .badge-warn {{ background-color: rgba(245, 158, 11, 0.2); color: var(--warning); border: 1px solid var(--warning); }}
        
        .grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
            gap: 20px;
            margin-bottom: 32px;
        }}
        .card {{
            background-color: var(--card-bg);
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 20px;
            box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.1), 0 2px 4px -1px rgba(0, 0, 0, 0.06);
        }}
        .card-title {{
            font-size: 14px;
            font-weight: 500;
            color: var(--text-muted);
            margin-bottom: 8px;
            text-transform: uppercase;
            letter-spacing: 0.05em;
        }}
        .card-value {{
            font-size: 32px;
            font-weight: 700;
            margin-bottom: 4px;
        }}
        .card-status {{
            font-size: 13px;
            display: flex;
            align-items: center;
            gap: 4px;
        }}
        .status-pass {{ color: var(--success); }}
        .status-fail {{ color: var(--danger); }}
        .status-warn {{ color: var(--warning); }}
        
        .section-title {{
            font-size: 18px;
            font-weight: 600;
            margin-top: 32px;
            margin-bottom: 16px;
            border-left: 4px solid var(--primary);
            padding-left: 12px;
        }}
        
        table {{
            width: 100%;
            border-collapse: collapse;
            background-color: var(--card-bg);
            border: 1px solid var(--border);
            border-radius: 12px;
            overflow: hidden;
            margin-bottom: 32px;
        }}
        th, td {{
            padding: 12px 16px;
            text-align: left;
            border-bottom: 1px solid var(--border);
        }}
        th {{
            background-color: rgba(51, 65, 85, 0.5);
            font-size: 13px;
            font-weight: 600;
            color: var(--text-muted);
            text-transform: uppercase;
        }}
        tr:last-child td {{
            border-bottom: none;
        }}
        .cue-row:hover {{
            background-color: rgba(51, 65, 85, 0.2);
        }}
        
        .text-en {{ color: var(--text-muted); font-style: italic; font-size: 14px; }}
        .text-vi {{ font-weight: 500; font-size: 14px; }}
    </style>
</head>
<body>
    <div class="container">
        <header>
            <div>
                <h1>Báo Cáo Đánh Giá Chất Lượng Lồng Tiếng</h1>
                <p style="color: var(--text-muted); margin: 4px 0 0 0;">Mã công việc: {job_id}</p>
            </div>
            <div>
                <span class="badge badge-{_badge_cls}">
                    Release: {_decision}
                </span>
            </div>
        </header>

        <div class="section-title">Cổng Chất Lượng (Release Gates)</div>
        <div class="grid">
            <div class="card">
                <div class="card-title">Độ Lớn Âm Thanh (Loudness)</div>
                <div class="card-value">{gates['loudness']['value']}</div>
                <div class="card-status status-{"pass" if gates['loudness']['status'] == 'PASS' else "fail"}">
                    Ngưỡng: {gates['loudness']['target']} • {gates['loudness']['status']}
                </div>
            </div>
            <div class="card">
                <div class="card-title">True Peak</div>
                <div class="card-value">{gates['true_peak']['value']}</div>
                <div class="card-status status-{"pass" if gates['true_peak']['status'] == 'PASS' else "fail"}">
                    Ngưỡng: {gates['true_peak']['target']} • {gates['true_peak']['status']}
                </div>
            </div>
            <div class="card">
                <div class="card-title">Méo Tiếng (Clipping)</div>
                <div class="card-value">{gates['clipping']['value']}</div>
                <div class="card-status status-{"pass" if gates['clipping']['status'] == 'PASS' else "fail"}">
                    Ngưỡng: {gates['clipping']['target']} • {gates['clipping']['status']}
                </div>
            </div>
        </div>

        <div class="grid">
            <div class="card">
                <div class="card-title">Lệch Nhịp Cận Cảnh (Sync Closeup)</div>
                <div class="card-value">{gates['sync_closeup']['value']}</div>
                <div class="card-status status-{"pass" if gates['sync_closeup']['status'] == 'PASS' else "fail"}">
                    Ngưỡng: {gates['sync_closeup']['target']} • {gates['sync_closeup']['status']}
                </div>
            </div>
            <div class="card">
                <div class="card-title">Lệch Nhịp Thường (Sync Normal)</div>
                <div class="card-value">{gates['sync_normal']['value']}</div>
                <div class="card-status status-{"pass" if gates['sync_normal']['status'] == 'PASS' else "fail"}">
                    Ngưỡng: {gates['sync_normal']['target']} • {gates['sync_normal']['status']}
                </div>
            </div>
            <div class="card">
                <div class="card-title">Nén Quá Ngưỡng (Tempo Overflow)</div>
                <div class="card-value">{gates['tempo_overflow']['value']}</div>
                <div class="card-status status-{"pass" if gates['tempo_overflow']['status'] == 'PASS' else "fail"}">
                    Ngưỡng: {gates['tempo_overflow']['target']} • {gates['tempo_overflow']['status']}
                </div>
            </div>
        </div>

        <div class="grid">
            <div class="card">
                <div class="card-title">Giữ Nguyên English (Translation Unchanged)</div>
                <div class="card-value">{gates['translation_english_unchanged']['value']}</div>
                <div class="card-status status-{"pass" if gates['translation_english_unchanged']['status'] == 'PASS' else "fail"}">
                    Ngưỡng: {gates['translation_english_unchanged']['target']} • {gates['translation_english_unchanged']['status']}
                </div>
            </div>
            <div class="card">
                <div class="card-title">Thiếu Bản Dịch (Translation Missing)</div>
                <div class="card-value">{gates['translation_missing']['value']}</div>
                <div class="card-status status-{"pass" if gates['translation_missing']['status'] == 'PASS' else "fail"}">
                    Ngưỡng: {gates['translation_missing']['target']} • {gates['translation_missing']['status']}
                </div>
            </div>
            <div class="card">
                <div class="card-title">Chất Lượng Bản Dịch (Translation Quality)</div>
                <div class="card-value">{t_val}</div>
                <div class="card-status status-{t_status_class}">
                    {t_status_text}
                </div>
            </div>
        </div>

        <div class="grid">
            <div class="card">
                <div class="card-title">Nhất Quán Âm Lượng (LRA)</div>
                <div class="card-value">{_lra}</div>
                <div class="card-status status-pass">Loudness Range</div>
            </div>
            <div class="card">
                <div class="card-title">Dialogue Intelligibility</div>
                <div class="card-value">{_avg_ratio}</div>
                <div class="card-status status-pass">{_louder_pct}</div>
            </div>
            <div class="card">
                <div class="card-title">Re-ASR WER (Rõ Lời)</div>
                <div class="card-value">{_wer}</div>
                <div class="card-status status-warn">Độ sai lệch từ (WER)</div>
            </div>
        </div>

        <div class="section-title">Độ Tự Nhiên (Naturalness — Phase 1 Critic Lite)</div>
        <div class="grid">
            <div class="card">
                <div class="card-title">Naturalness Score (WARNING-ONLY)</div>
                <div class="card-value">{_nat_score}</div>
                <div class="card-status status-{_nat_status_cls}">{_nat_detail} · ngưỡng ≥ 0.70</div>
            </div>
            <div class="card">
                <div class="card-title">Cảnh Báo Tự Nhiên</div>
                <div class="card-value" style="font-size:14px;line-height:1.4">{_nat_warnings}</div>
                <div class="card-status status-{_nat_status_cls}">Không block release</div>
            </div>
        </div>

        <div class="section-title">Chi Tiết Phân Đoạn (Cues Timeline)</div>
        <table>
            <thead>
                <tr>
                    <th style="width: 50px;">#</th>
                    <th style="width: 150px;">Thời gian (Gốc)</th>
                    <th style="width: 120px;">Lệch nhịp</th>
                    <th style="width: 100px;">Tempo</th>
                    <th>Nội Dung Phụ Đề</th>
                    <th style="width: 120px;">Dịch chuyển</th>
                </tr>
            </thead>
            <tbody>
"""
    for cue in cue_timeline:
        idx = cue["idx"]
        start_ms = cue.get("segment_start_ms", 0)
        actual_start = cue.get("actual_audio_start_ms")
        
        offset_str = "N/A"
        offset_class = "status-pass"
        if actual_start is not None:
            offset = actual_start - start_ms
            offset_str = f"{offset:+d} ms"
            if abs(offset) > 200:
                offset_class = "status-fail"
            elif abs(offset) > 120:
                offset_class = "status-warn"
                
        tempo = cue.get("applied_tempo", 1.0)
        tempo_class = "status-pass"
        if cue.get("exceeded_cap", False):
            tempo_class = "status-fail"
            
        shift_reason = cue.get("shift_reason", "")
        shift_class = "status-pass"
        if shift_reason == "overlap_shift":
            shift_class = "status-warn"
            
        start_s = start_ms / 1000.0
        
        html += f"""
                <tr class="cue-row">
                    <td>{idx + 1}</td>
                    <td>{start_s:.2f}s</td>
                    <td class="{offset_class}">{offset_str}</td>
                    <td class="{tempo_class}">{tempo:.2f}x</td>
                    <td>
                        <div class="text-vi">{cue.get('text_vi', '')}</div>
                        <div class="text-en">{cue.get('text_en', '')}</div>
                    </td>
                    <td class="{shift_class}">{shift_reason}</td>
                </tr>
"""
        
    html += """
            </tbody>
        </table>
    </div>
</body>
</html>
"""
    return html

def main():
    args = parse_args()
    ffmpeg_exe = resolve_ffmpeg_exe()
    
    if args.run_dir:
        run_dir = args.run_dir
        if not os.path.isdir(run_dir):
            print(f"[ERROR] Thư mục '{run_dir}' không tồn tại.", file=sys.stderr)
            sys.exit(1)
            
        job_id = os.path.basename(run_dir)
        print(f"[*] Đang phân tích chất lượng lồng tiếng cho thư mục chạy: {run_dir}")
        
    elif args.video and args.srt:
        # Chế độ Fallback: video + srt bên ngoài
        video_path = args.video
        srt_path = args.srt
        
        if not os.path.exists(video_path):
            print(f"[ERROR] File video '{video_path}' không tồn tại.", file=sys.stderr)
            sys.exit(1)
        if not os.path.exists(srt_path):
            print(f"[ERROR] File phụ đề '{srt_path}' không tồn tại.", file=sys.stderr)
            sys.exit(1)
            
        job_id = os.path.splitext(os.path.basename(video_path))[0]
        print(f"[*] Đang chạy ở chế độ Fallback cho video: {video_path}")
        
        # Trích xuất âm thanh để đo loudness/clipping
        run_dir = os.path.join("temp_runs", f"quality_temp_{job_id}")
        os.makedirs(run_dir, exist_ok=True)
        
        temp_vi_wav = os.path.join(run_dir, "temp_vietnamese_audio.wav")
        print("[*] Đang trích xuất track âm thanh của video...")
        cmd_extract = [
            ffmpeg_exe, "-i", video_path,
            "-vn", "-acodec", "pcm_s16le", "-ar", "48000", "-ac", "1",
            "-y", temp_vi_wav
        ]
        subprocess.run(cmd_extract, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        
        # Chế độ --video: chỉ đo được loudness/clipping từ audio trích xuất thật.
        # KHÔNG bịa cue_timeline — actual_audio_start = segment_start là giả mạo,
        # sẽ khiến sync luôn = 0ms và quyết định PASS từ dữ liệu rỗng.
        # sync/tempo/missing sẽ là "unavailable" → decision = INSUFFICIENT_DATA.
        print("[!] Chế độ --video: sync/tempo/missing không thể đo — cần pipeline đầy đủ với QUALITY_KEEP_STEMS=1.", flush=True)
    else:
        print("[ERROR] Bạn phải chỉ định --run-dir hoặc cả --video và --srt.", file=sys.stderr)
        sys.exit(1)
        
    # Chạy đo lường chất lượng
    metrics = run_all_quality_metrics(
        run_dir=run_dir,
        ffmpeg_exe=ffmpeg_exe,
        whisper_model=args.whisper_model,
        run_wer=args.wer
    )

    # Voice-drift summary (Phase 1): đếm câu đổi giọng edge_tts / bỏ qua hoàn
    # toàn từ tts_quality_events.jsonl trong run_dir.
    from app.dub_helpers import summarize_tts_quality_events
    metrics["tts_quality_events"] = summarize_tts_quality_events(run_dir)

    # Kiểm tra cổng chất lượng
    gates = check_success_gates(metrics)
    
    # Đọc cue_timeline để làm báo cáo
    from app.artifacts import load_artifact
    cue_timeline = load_artifact(run_dir, "cue_timeline") or []
    
    # Lưu báo cáo JSON & HTML
    reports_dir = os.path.join("validation", "reports")
    os.makedirs(reports_dir, exist_ok=True)
    
    json_path = os.path.join(reports_dir, f"{job_id}.json")
    html_path = os.path.join(reports_dir, f"{job_id}.html")
    
    # Lưu JSON
    report_data = {
        "job_id": job_id,
        "release_decision": gates["decision"],
        "gates": gates,
        "metrics": metrics
    }
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(report_data, f, ensure_ascii=False, indent=2)
        
    # Lưu HTML
    html_content = generate_html_report(job_id, metrics, gates, cue_timeline)
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html_content)
        
    print("==================================================")
    print(f" Audit Result: {gates['decision']}")
    print(f" - Integrated Loudness: {gates['loudness']['value']} (Status: {gates['loudness']['status']})")
    print(f" - True Peak: {gates['true_peak']['value']} (Status: {gates['true_peak']['status']})")
    print(f" - Clipping count: {gates['clipping']['value']} (Status: {gates['clipping']['status']})")
    print(f" - Sync Violations (closeup/normal): {gates['sync_closeup']['value']} / {gates['sync_normal']['value']}")
    print(f" - Missing Cues: {gates['missing_lines']['value']}")
    print(f" - Tempo Overflow Cues: {gates['tempo_overflow']['value']}")
    print(f" - Translation Unchanged: {gates['translation_english_unchanged']['value']} (Status: {gates['translation_english_unchanged']['status']})")
    print(f" - Translation Missing: {gates['translation_missing']['value']} (Status: {gates['translation_missing']['status']})")
    nat_gate = gates.get("naturalness", {})
    print(f" - Naturalness Score: {nat_gate.get('value', 'N/A')} (WARNING-ONLY, không block)")
    drift_gate = gates.get("voice_drift", {})
    if drift_gate.get("status") == "WARN":
        print(f" - ⚠️ VOICE DRIFT: {drift_gate.get('value', 'N/A')} — {drift_gate.get('note', '')}")
    else:
        print(f" - Voice Drift: {drift_gate.get('value', 'N/A')} (Status: {drift_gate.get('status')})")
    print("==================================================")
    print(f"[*] JSON report saved to: {json_path}")
    print(f"[*] HTML report saved to: {html_path}")
    
    # Nếu chạy ở chế độ Fallback, dọn dẹp thư mục tạm
    if not args.run_dir:
        import shutil
        try:
            shutil.rmtree(run_dir, ignore_errors=True)
        except Exception:
            pass

if __name__ == "__main__":
    main()
