"""Phase 5 — Timeline Solver.

Thay thế overlay_segments tuyến tính bằng solver có lane / priority / overlap
có chủ ý + cost function:

    minimize(sync_cost + overlap_cost + pause_damage + tempo_pressure)

Kích hoạt bằng env var: TIMELINE_SOLVER=1

Fail-open: lỗi bất kỳ → caller tự dùng overlay_segments gốc.

Không thêm dependency mới (chỉ stdlib + numpy).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List, Optional

import numpy as np


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class TimelineSlot:
    """Metadata một cue cần đặt lên timeline."""

    idx: int
    seg_start_ms: int     # vị trí gốc trong video (ms)
    seg_end_ms: int       # kết thúc slot gốc (ms)
    vi_dur_ms: int        # độ dài audio VI đã stretch (ms)
    en_onset_ms: float = 0.0   # onset tiếng Anh (ms) — bù vào vị trí đặt
    priority: int = 0     # 0 = narration; 1 = offscreen; 2 = onscreen; 3 = closeup
    is_overlap: bool = False   # thoại overlap có chủ ý (drama)


# ---------------------------------------------------------------------------
# Cost functions
# ---------------------------------------------------------------------------

_SYNC_WEIGHT = 1.0      # phạt lệch khỏi vị trí gốc
_OVERLAP_WEIGHT = 2.5   # phạt đè lên cue khác (ngoài is_overlap)
_PAUSE_WEIGHT = 1.5     # phạt lấp đầy khoảng nghỉ tự nhiên
_TEMPO_WEIGHT = 0.5     # phạt khi tempo > 1.3x (không liên quan đến overlap)


def _sync_cost(actual_start: int, desired_start: int) -> float:
    """Penalize deviation from original start (in ms)."""
    return abs(actual_start - desired_start) * _SYNC_WEIGHT / 100.0


def _overlap_cost(
    actual_start: int,
    vi_dur: int,
    placed: List[dict],
    allow_overlap: bool,
) -> float:
    """Penalize overlapping any already-placed cue (unless allowed)."""
    if allow_overlap:
        return 0.0
    actual_end = actual_start + vi_dur
    cost = 0.0
    for p in placed:
        p_end = p["end_ms"]
        p_start = p["start_ms"]
        overlap_ms = max(0, min(actual_end, p_end) - max(actual_start, p_start))
        if overlap_ms > 0:
            cost += overlap_ms * _OVERLAP_WEIGHT / 100.0
    return cost


def _pause_damage(
    actual_start: int,
    vi_dur: int,
    seg_start: int,
    seg_end: int,
    prev_seg_end: Optional[int],
) -> float:
    """Penalize filling a natural pause (gap between previous segment end and current start)."""
    if prev_seg_end is None:
        return 0.0
    gap_ms = max(0, seg_start - prev_seg_end)
    if gap_ms < 50:
        return 0.0
    actual_end = actual_start + vi_dur
    filled = max(0, min(actual_end, seg_start) - max(actual_start, prev_seg_end))
    return filled * _PAUSE_WEIGHT / 100.0


# ---------------------------------------------------------------------------
# Solver
# ---------------------------------------------------------------------------

def solve_timeline(
    slots: List[TimelineSlot],
    track_len_ms: int,
) -> List[dict]:
    """Đặt tất cả slot lên timeline sao cho tổng cost tối thiểu.

    Thuật toán: greedy left-to-right, với 3 ứng viên vị trí cho mỗi slot:
      A = vị trí tự nhiên (seg_start + en_onset)
      B = last_end_ms (tránh overlap)
      C = trung bình A và B (compromise)
    Chọn ứng viên có cost thấp nhất.

    Returns list[dict] — định dạng y hệt ``placements`` từ overlay_segments.
    """
    placed: List[dict] = []
    last_end_ms = 0
    prev_seg_end: Optional[int] = None

    for slot in slots:
        vi_dur = max(1, slot.vi_dur_ms)
        desired = slot.seg_start_ms + int(slot.en_onset_ms)

        candidates = [desired]
        if last_end_ms > desired:
            candidates.append(last_end_ms)
            mid = (desired + last_end_ms) // 2
            if mid not in candidates:
                candidates.append(mid)

        best_start = desired
        best_cost = float("inf")
        for cand in candidates:
            cand = max(0, min(cand, track_len_ms - vi_dur))
            cost = (
                _sync_cost(cand, desired)
                + _overlap_cost(cand, vi_dur, placed, slot.is_overlap)
                + _pause_damage(cand, vi_dur, slot.seg_start_ms, slot.seg_end_ms, prev_seg_end)
            )
            if cost < best_cost:
                best_cost = cost
                best_start = cand

        actual_start = max(0, min(best_start, track_len_ms - vi_dur))
        actual_end = actual_start + vi_dur

        if actual_start == desired:
            shift_reason = "snap" if int(slot.en_onset_ms) == 0 else "onset_nudge"
        else:
            shift_reason = "solver_shift"

        placed.append({
            "idx": slot.idx,
            "start_ms": actual_start,
            "end_ms": actual_end,
            "wav_dur_ms": vi_dur,
            "shift_reason": shift_reason,
        })
        last_end_ms = max(last_end_ms, actual_end)
        prev_seg_end = slot.seg_end_ms

    return placed


# ---------------------------------------------------------------------------
# Integration helper
# ---------------------------------------------------------------------------

def is_enabled() -> bool:
    """Trả True nếu TIMELINE_SOLVER=1."""
    return os.environ.get("TIMELINE_SOLVER", "").strip() == "1"


def build_slots_from_results(valid_results: list) -> List[TimelineSlot]:
    """Chuyển valid_results (từ overlay_segments caller) thành TimelineSlot list."""
    slots: List[TimelineSlot] = []
    for item in valid_results:
        if len(item) < 3:
            continue
        start_ms = int(item[0])
        orig_dur = int(item[1])
        en_onset = float(item[3]) if len(item) > 3 else 0.0
        fit = item[4] if len(item) > 4 else None
        idx = item[5] if len(item) > 5 else None
        # Kích thước vi_dur_ms lấy từ file (chưa biết ở bước này) → dùng orig_dur
        # thực tế overlay_segments đọc file mới biết vi_dur; solver nhận sau khi đọc
        slots.append(TimelineSlot(
            idx=idx if idx is not None else len(slots),
            seg_start_ms=start_ms,
            seg_end_ms=start_ms + orig_dur,
            vi_dur_ms=orig_dur,  # placeholder; caller cập nhật sau khi đọc WAV
            en_onset_ms=en_onset,
        ))
    return slots
