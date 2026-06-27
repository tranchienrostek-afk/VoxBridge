"""QC release gates cho lồng tiếng điện ảnh (Phase 1, tập con của spec §3.8).

Lát cắt đầu kiểm 3 nhóm:
- **Missing line**: câu có thoại EN nhưng thiếu bản dịch / thiếu audio.
- **Tempo overflow**: tempo thực tế vượt trần lớp lip-sync (warning) hoặc vượt
  trần phát hành 1.35x (blocking) — dùng tín hiệu ``fit`` đã surface ở vòng trước.
- **Voice assignment**: câu chưa gán nhân vật (info, vì chưa có diarization).

Các phase sau bổ sung: voice consistency, pronoun continuity, lip offset,
overlap, clipping, loudness…
"""

from __future__ import annotations

from typing import Optional

from .cinematic_models import (
    DialogueTurn,
    QcMetric,
    QcSeverity,
    RELEASE_TEMPO_CAP,
    UNKNOWN_SPEAKER,
)


def _has_text(turn: DialogueTurn) -> bool:
    return bool((turn.text or "").strip())


def qc_missing_lines(
    turns: list[DialogueTurn],
    results: Optional[list] = None,
) -> list[QcMetric]:
    """Câu có thoại EN nhưng thiếu bản dịch (blocking) hoặc thiếu audio (blocking)."""
    out: list[QcMetric] = []
    for t in turns:
        if not _has_text(t):
            continue
        if t.translation is not None and not (t.translation or "").strip():
            out.append(QcMetric(
                "missing_translation", QcSeverity.BLOCKING,
                f"Câu [{t.idx + 1}] có thoại EN nhưng thiếu bản dịch.", t.idx,
            ))
    if results is not None:
        for t in turns:
            if not _has_text(t):
                continue
            r = results[t.idx] if t.idx < len(results) else None
            if not r:
                out.append(QcMetric(
                    "missing_audio", QcSeverity.BLOCKING,
                    f"Câu [{t.idx + 1}] không tạo được giọng (audio rỗng).", t.idx,
                ))
    return out


def _required_tempo(result) -> Optional[float]:
    """Bóc ``required_tempo`` từ phần tử fit (index 4) của một result, nếu có."""
    if not result or len(result) < 5 or not isinstance(result[4], dict):
        return None
    try:
        return float(result[4].get("required_tempo", 1.0))
    except (TypeError, ValueError):
        return None


def qc_tempo_overflow(turns: list[DialogueTurn], results: list) -> list[QcMetric]:
    """Tempo thực tế vượt trần lớp (warning) hoặc trần phát hành (blocking)."""
    out: list[QcMetric] = []
    for t in turns:
        r = results[t.idx] if results and t.idx < len(results) else None
        req = _required_tempo(r)
        if req is None:
            continue
        cap = t.tempo_cap()
        if req > RELEASE_TEMPO_CAP + 1e-3:
            out.append(QcMetric(
                "tempo_overflow_release", QcSeverity.BLOCKING,
                f"Câu [{t.idx + 1}] cần tempo {req:.2f}x > trần phát hành {RELEASE_TEMPO_CAP}x.",
                t.idx,
            ))
        elif req > cap + 1e-3:
            out.append(QcMetric(
                "tempo_overflow_class", QcSeverity.WARNING,
                f"Câu [{t.idx + 1}] cần tempo {req:.2f}x > trần lớp "
                f"{t.lip_sync_class.value} ({cap:.2f}x).",
                t.idx,
            ))
    return out


def qc_voice_assignment(turns: list[DialogueTurn]) -> list[QcMetric]:
    """Câu chưa gán nhân vật (info — chờ diarization ở phase sau)."""
    out: list[QcMetric] = []
    for t in turns:
        if _has_text(t) and t.speaker == UNKNOWN_SPEAKER:
            out.append(QcMetric(
                "unassigned_speaker", QcSeverity.INFO,
                f"Câu [{t.idx + 1}] chưa gán nhân vật (chưa có diarization).", t.idx,
            ))
    return out


def run_qc(turns: list[DialogueTurn], results: Optional[list] = None) -> list[QcMetric]:
    """Chạy toàn bộ check QC của lát cắt đầu."""
    findings: list[QcMetric] = []
    findings += qc_missing_lines(turns, results)
    if results is not None:
        findings += qc_tempo_overflow(turns, results)
    findings += qc_voice_assignment(turns)
    return findings


def summarize_qc(findings: list[QcMetric]) -> dict:
    """Đếm theo mức độ + tổng."""
    counts = {QcSeverity.BLOCKING: 0, QcSeverity.WARNING: 0, QcSeverity.INFO: 0}
    for f in findings:
        counts[f.severity] = counts.get(f.severity, 0) + 1
    return {
        "blocking": counts[QcSeverity.BLOCKING],
        "warning": counts[QcSeverity.WARNING],
        "info": counts[QcSeverity.INFO],
        "total": len(findings),
    }


def qc_multi_voice(run_dir: str) -> list[QcMetric]:
    """Kiểm tra cảnh báo lồng tiếng đa nhân vật (fallback voice, low confidence, trùng giọng sát nhau)."""
    from .artifacts import load_artifact
    out: list[QcMetric] = []

    cast_data = load_artifact(run_dir, "voice_cast")
    if not cast_data:
        return out

    entries = cast_data.get("entries", [])

    # 1. Fallback voice used
    for entry in entries:
        if entry.get("fallback_used"):
            out.append(QcMetric(
                "voice_fallback_used", QcSeverity.WARNING,
                f"Nhân vật '{entry.get('character_id')}' phải dùng giọng fallback '{entry.get('voice_name')}'.",
                None,
            ))

    # 2. Low-confidence character inference
    char_data = load_artifact(run_dir, "character_inference")
    if char_data and isinstance(char_data, list):
        for char in char_data:
            if not isinstance(char, dict):
                continue
            try:
                conf = float(char.get("confidence", 1.0))
            except (TypeError, ValueError):
                conf = 1.0
            if conf < 0.5:
                out.append(QcMetric(
                    "low_confidence_character", QcSeverity.WARNING,
                    f"Nhân vật '{char.get('character_id')}' có độ tin cậy thấp ({conf:.2f} < 0.5).",
                    None,
                ))

    # 3. Adjacent speaker reuse — cross-reference turn_inference for character_id
    plan_data = load_artifact(run_dir, "turn_performance_plan")
    turn_data = load_artifact(run_dir, "turn_inference")

    turn_char: dict[int, str] = {}
    if turn_data and isinstance(turn_data, list):
        for t in turn_data:
            if isinstance(t, dict):
                try:
                    idx = int(t.get("turn_idx", -1))
                except (TypeError, ValueError):
                    continue
                turn_char[idx] = str(t.get("character_id", "unknown"))

    if plan_data:
        directives = plan_data.get("directives", {})
        try:
            sorted_keys = sorted([int(k) for k in directives.keys()])
        except (TypeError, ValueError):
            sorted_keys = []
        for i in range(len(sorted_keys) - 1):
            k1, k2 = sorted_keys[i], sorted_keys[i + 1]
            dir1 = directives.get(str(k1), {})
            dir2 = directives.get(str(k2), {})
            char1 = turn_char.get(k1, "unknown")
            char2 = turn_char.get(k2, "unknown")
            if (
                abs(k2 - k1) <= 2
                and dir1.get("voice_name") == dir2.get("voice_name")
                and char1 != char2
                and char1 != "unknown"
                and char2 != "unknown"
            ):
                out.append(QcMetric(
                    "voice_reuse_adjacent", QcSeverity.WARNING,
                    f"Trùng giọng '{dir1.get('voice_name')}' giữa nhân vật '{char1}' và '{char2}' sát nhau (Turn {k1} và {k2}).",
                    k2,
                ))
    return out


def build_and_save_qc(
    run_dir: str,
    segments: list[dict],
    translations: Optional[list[str]],
    results: Optional[list],
) -> dict:
    """Dựng EpisodePlan từ segments+translations, chạy QC, lưu cả 2 artifact.

    Trả về summary. Không ném lỗi ra ngoài (fail-open) — chỉ là lớp quan sát,
    không bao giờ được phá pipeline render.
    """
    from . import artifacts
    from .cinematic_models import episode_plan_from_segments

    plan = episode_plan_from_segments(segments)
    if translations:
        for t in plan.turns:
            if t.idx < len(translations):
                t.translation = translations[t.idx]

    findings = run_qc(plan.turns, results)
    findings += qc_multi_voice(run_dir)
    summary = summarize_qc(findings)

    artifacts.save_artifact(run_dir, "episode_plan", plan)
    artifacts.save_artifact(run_dir, "qc", {
        "summary": summary,
        "findings": findings,
    })
    return summary
