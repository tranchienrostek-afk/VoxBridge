#!/usr/bin/env python3
"""CLI tool to compare quality metrics between two dubbed video runs (P0).

Usage:
  python validation/benchmark/compare.py --report-a validation/reports/job1.json --report-b validation/reports/job2.json
  python validation/benchmark/compare.py --video-a video1.mp4 --srt-a s1.srt --video-b video2.mp4 --srt-b s2.srt
"""

import os
import sys
import json
import argparse
import subprocess
from typing import Dict, Any

try:
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
except AttributeError:
    pass

def parse_args():
    parser = argparse.ArgumentParser(description="So sánh chất lượng lồng tiếng giữa 2 phiên bản (P0).")
    parser.add_argument("--report-a", type=str, help="Báo cáo JSON chất lượng phiên bản A.")
    parser.add_argument("--report-b", type=str, help="Báo cáo JSON chất lượng phiên bản B.")
    parser.add_argument("--video-a", type=str, help="Video lồng tiếng phiên bản A (nếu chưa có report).")
    parser.add_argument("--srt-a", type=str, help="Subtitle phiên bản A.")
    parser.add_argument("--video-b", type=str, help="Video lồng tiếng phiên bản B (nếu chưa có report).")
    parser.add_argument("--srt-b", type=str, help="Subtitle phiên bản B.")
    parser.add_argument("--name-a", type=str, default="Phiên bản A", help="Tên hiển thị cho phiên bản A.")
    parser.add_argument("--name-b", type=str, default="Phiên bản B", help="Tên hiển thị cho phiên bản B.")
    parser.add_argument("--output", type=str, default="validation/benchmark/comparison.md", help="Đường dẫn lưu file kết quả Markdown.")
    parser.add_argument("--wer", action="store_true", help="Chạy Re-ASR WER (tốn thời gian).")
    return parser.parse_args()

def run_report_cli(video: str, srt: str, run_wer: bool) -> Dict[str, Any]:
    """Chạy run_quality_report.py để tạo báo cáo tạm thời và đọc kết quả."""
    script_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    report_script = os.path.join(script_dir, "run_quality_report.py")
    
    # Tạo job_id để tìm file xuất ra
    job_id = os.path.splitext(os.path.basename(video))[0]
    out_json = os.path.join(script_dir, "reports", f"{job_id}.json")
    
    cmd = [
        sys.executable, report_script,
        "--video", video,
        "--srt", srt,
    ]
    if run_wer:
        cmd.append("--wer")
        
    print(f"[*] Đang phân tích chất lượng cho {video}...")
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    
    if os.path.exists(out_json):
        with open(out_json, "r", encoding="utf-8") as f:
            data = json.load(f)
        # Dọn dẹp báo cáo tạm thời
        try:
            os.remove(out_json)
            os.remove(out_json.replace(".json", ".html"))
        except Exception:
            pass
        return data
    else:
        raise RuntimeError(f"Không thể tạo báo cáo chất lượng cho {video}")

def format_value(val: Any) -> str:
    if val is None:
        return "N/A"
    if isinstance(val, float):
        return f"{val:.2f}"
    return str(val)

def generate_comparison_md(name_a: str, report_a: Dict[str, Any], name_b: str, report_b: Dict[str, Any]) -> str:
    """Tạo bảng so sánh A/B dạng Markdown."""
    gates_a = report_a.get("gates", {})
    gates_b = report_b.get("gates", {})
    metrics_a = report_a.get("metrics", {})
    metrics_b = report_b.get("metrics", {})
    
    # Extract values
    decision_a = report_a.get("release_decision", "N/A")
    decision_b = report_b.get("release_decision", "N/A")
    
    lufs_a = metrics_a.get("loudness", {}).get("integrated_loudness")
    lufs_b = metrics_b.get("loudness", {}).get("integrated_loudness")
    
    lra_a = metrics_a.get("loudness", {}).get("loudness_range")
    lra_b = metrics_b.get("loudness", {}).get("loudness_range")
    
    tp_a = metrics_a.get("loudness", {}).get("true_peak")
    tp_b = metrics_b.get("loudness", {}).get("true_peak")
    
    clip_a = metrics_a.get("clipping", {}).get("clipping_count")
    clip_b = metrics_b.get("clipping", {}).get("clipping_count")
    
    closeup_v_a = metrics_a.get("sync_offset", {}).get("violations_closeup")
    closeup_v_b = metrics_b.get("sync_offset", {}).get("violations_closeup")
    
    normal_v_a = metrics_a.get("sync_offset", {}).get("violations_normal")
    normal_v_b = metrics_b.get("sync_offset", {}).get("violations_normal")
    
    overflow_a = metrics_a.get("tempo_overflow", {}).get("overflow_count")
    overflow_b = metrics_b.get("tempo_overflow", {}).get("overflow_count")
    
    missing_a = metrics_a.get("missing_line", {}).get("missing_count")
    missing_b = metrics_b.get("missing_line", {}).get("missing_count")
    
    consistency_a = metrics_a.get("consistency", {}).get("dbfs_variance")
    consistency_b = metrics_b.get("consistency", {}).get("dbfs_variance")
    
    intelligibility_a = metrics_a.get("dialogue_intelligibility", {}).get("average_ratio")
    intelligibility_b = metrics_b.get("dialogue_intelligibility", {}).get("average_ratio")
    
    wer_a = metrics_a.get("re_asr_wer", {}).get("wer")
    wer_b = metrics_b.get("re_asr_wer", {}).get("wer")
    
    wer_str_a = f"{wer_a * 100:.2f}%" if wer_a is not None else "N/A"
    wer_str_b = f"{wer_b * 100:.2f}%" if wer_b is not None else "N/A"
    
    nat_score_a = metrics_a.get("naturalness", {}).get("naturalness_score")
    nat_score_b = metrics_b.get("naturalness", {}).get("naturalness_score")
    
    voice_consistency_a = metrics_a.get("naturalness", {}).get("metrics", {}).get("voice_consistency")
    voice_consistency_b = metrics_b.get("naturalness", {}).get("metrics", {}).get("voice_consistency")
    
    md = f"""# Báo cáo Benchmark So Sánh A/B: {name_a} vs {name_b}

Bảng so sánh định lượng chất lượng lồng tiếng giữa hai phiên bản đầu ra theo các tiêu chí Release Gates và tham số chất lượng.

## 1. Bảng So Sánh Chỉ Số Kỹ Thuật

| Chỉ số / Tiêu chí | Ngưỡng Chất Lượng | {name_a} | {name_b} | Đánh giá / Gap |
| :--- | :--- | :--- | :--- | :--- |
| **Release Decision** | Tất cả Gates đạt PASS | **{decision_a}** | **{decision_b}** | {"Cả hai đều PASS" if decision_a == "PASS" and decision_b == "PASS" else "Có phiên bản vi phạm Release Gate"} |
| **Integrated Loudness** | `[-25.0, -19.0]` LUFS | {format_value(lufs_a)} LUFS | {format_value(lufs_b)} LUFS | {f"Lệch: {abs((lufs_a or 0) - (lufs_b or 0)):.2f} LU" if lufs_a and lufs_b else "N/A"} |
| **True Peak** | `<= -1.0` dBTP | {format_value(tp_a)} dBTP | {format_value(tp_b)} dBTP | - |
| **Méo tiếng (Clipping)** | `0` samples | {format_value(clip_a)} samples | {format_value(clip_b)} samples | {name_b if (clip_b or 0) > (clip_a or 0) else name_a} có độ méo thấp hơn |
| **Lệch nhịp Cận cảnh (Closeup)** | `0` cues (>120ms) | {format_value(closeup_v_a)} | {format_value(closeup_v_b)} | - |
| **Lệch nhịp Thường (Normal)** | `0` cues (>200ms) | {format_value(normal_v_a)} | {format_value(normal_v_b)} | - |
| **Nén quá ngưỡng (Tempo)** | `0` cues (applied > cap) | {format_value(overflow_a)} | {format_value(overflow_b)} | - |
| **Thiếu lời thoại** | `0` cues | {format_value(missing_a)} | {format_value(missing_b)} | - |
| **Độ rõ lời (Re-ASR WER)** | Càng nhỏ càng tốt | {wer_str_a} | {wer_str_b} | - |
| **Nhất quán âm lượng (LRA)** | Càng nhỏ càng tốt | {format_value(lra_a)} LU | {format_value(lra_b)} LU | - |
| **Phương sai âm thoại (Var)** | Càng nhỏ càng tốt | {format_value(consistency_a)} | {format_value(consistency_b)} | Biểu thị độ ổn định mic/giọng |
| **Độ nổi thoại (Intelligibility)** | `> 1.0` | {format_value(intelligibility_a)}x | {format_value(intelligibility_b)}x | Tỉ lệ cường độ RMS thoại VI / gốc |
| **Độ tự nhiên (Naturalness)** | `≥ 0.70` (Warning-only) | {format_value(nat_score_a)} | {format_value(nat_score_b)} | Biểu thị độ tự nhiên tổng hợp |
| **Nhất quán giọng (Consistency)** | `≥ 0.85` (Warning-only) | {format_value(voice_consistency_a)} | {format_value(voice_consistency_b)} | Timbre invariant (1 video = 1 giọng) |

## 2. Nhận Xét & Phân Tích Khoảng Cách

- **Loudness & Peak**: Nhóm chỉ số này quyết định độ nhất quán âm lượng khi nghe toàn dải.
- **Sync & Tempo**: Kiểm soát lệch hình và nói gấp (nuốt chữ).
- **Intelligibility & Consistency**: Đo mức độ nổi bật của lời thoại tiếng Việt so với nhạc nền và độ ổn định của giọng đọc.
"""
    return md

def main():
    args = parse_args()
    
    # Đọc báo cáo A
    if args.report_a:
        with open(args.report_a, "r", encoding="utf-8") as f:
            report_a = json.load(f)
    elif args.video_a and args.srt_a:
        report_a = run_report_cli(args.video_a, args.srt_a, args.wer)
    else:
        print("[ERROR] Thiếu thông tin phiên bản A. Hãy truyền --report-a hoặc cả --video-a và --srt-a.", file=sys.stderr)
        sys.exit(1)
        
    # Đọc báo cáo B
    if args.report_b:
        with open(args.report_b, "r", encoding="utf-8") as f:
            report_b = json.load(f)
    elif args.video_b and args.srt_b:
        report_b = run_report_cli(args.video_b, args.srt_b, args.wer)
    else:
        print("[ERROR] Thiếu thông tin phiên bản B. Hãy truyền --report-b hoặc cả --video-b và --srt-b.", file=sys.stderr)
        sys.exit(1)
        
    # Tạo nội dung Markdown
    md_content = generate_comparison_md(args.name_a, report_a, args.name_b, report_b)
    
    # Tạo thư mục output nếu chưa có
    out_dir = os.path.dirname(args.output)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        
    with open(args.output, "w", encoding="utf-8") as f:
        f.write(md_content)
        
    print("==================================================")
    print(" BẢNG SO SÁNH BENCHMARK ĐÃ ĐƯỢC TẠO")
    print(f" - Phiên bản A: {args.name_a} (Decision: {report_a.get('release_decision')})")
    print(f" - Phiên bản B: {args.name_b} (Decision: {report_b.get('release_decision')})")
    print("==================================================")
    print(f"[*] Bảng so sánh lưu tại: {args.output}")

if __name__ == "__main__":
    main()
