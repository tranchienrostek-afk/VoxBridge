"""Kế hoạch camera cho video bài giảng sketchnote — phần THUẦN (không I/O).

Video bài giảng = MỘT ảnh sketchnote (ChatGPT vẽ) + đúng file giọng Việt đã
lồng của video gốc. Thay vì một khung ảnh đứng yên suốt 10 phút, "camera" bay
qua từng vùng ý của ảnh đúng lúc giáo viên giảng tới ý đó.

Kế hoạch (plan v1, thường do Claude Code viết sau khi XEM ảnh và ĐỌC lời
thoại; thiếu plan thì ``auto_plan`` chia lưới theo thứ tự đọc)::

    {
      "version": 1,
      "title": "Khoán theo đầu người",          # tuỳ chọn, hiện ở đầu video
      "subtitle": "Module 2 · Physician Payment", # tuỳ chọn
      "captions": true,                          # phụ đề tiếng Việt
      "shots": [
        {"start": 0, "end": 8, "focus": "overview"},
        {"start": 8, "end": 41.5, "focus": [0.04, 0.16, 0.38, 0.52],
         "label": "1 · Khoán là gì"}
      ]
    }

``focus`` = khung [x0, y0, x1, y1] theo tỉ lệ 0..1 của ẢNH (không phải khung
hình), hoặc "overview" (toàn ảnh). Thời gian tính theo giây của file giọng.

Hệ toạ độ "stage": ảnh được đặt giữa một nền 16:9 (phần thừa là ảnh mờ), mọi
camera là một khung 16:9 trên stage: ``Cam(cx, cy, w)`` với h = w / ASPECT.
"""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass
from typing import Callable, Optional

ASPECT = 16 / 9
OVERVIEW = "overview"
PLAN_VERSION = 1
MIN_SHOT_S = 2.0
FOCUS_PADDING = 0.06
CAPTION_RESERVE = 0.12        # đáy khung dành cho phụ đề: vùng ý được đặt phía trên
DEFAULT_MAX_UPSCALE = 2.6      # điểm ảnh gốc bị phóng tối đa ~2.6 lần -> không vỡ nét
MIN_FOCUS_SIDE = 0.02
MAX_LABEL_CHARS = 60
MOVE_MIN_S, MOVE_MAX_S, MOVE_FRACTION = 0.6, 1.6, 0.3
DRIFT_PATTERNS = (            # (thu nhỏ khung, lệch x, lệch y) theo tỉ lệ bề rộng khung
    (0.05, 0.0, 0.0),
    (0.03, 0.02, 0.0),
    (0.05, 0.0, 0.012),
    (0.03, -0.02, 0.0),
)
INTRO_OVERVIEW_S = 6.0
OUTRO_OVERVIEW_S = 6.0
SECONDS_PER_REGION = 20.0


@dataclass(frozen=True)
class Stage:
    width: float
    height: float
    img_x: float
    img_y: float
    img_w: float
    img_h: float


@dataclass(frozen=True)
class Cam:
    cx: float
    cy: float
    w: float

    @property
    def h(self) -> float:
        return self.w / ASPECT

    def box(self) -> tuple[float, float, float, float]:
        return (self.cx - self.w / 2, self.cy - self.h / 2, self.cx + self.w / 2, self.cy + self.h / 2)


@dataclass(frozen=True)
class Shot:
    start: float
    end: float
    cam: Cam
    label: Optional[str]
    drift: tuple[float, float, float]

    @property
    def move_s(self) -> float:
        return min(MOVE_MAX_S, max(MOVE_MIN_S, MOVE_FRACTION * (self.end - self.start)))


def make_stage(img_w: float, img_h: float) -> Stage:
    if img_w <= 0 or img_h <= 0:
        raise ValueError("Kích thước ảnh không hợp lệ")
    # Kích thước nguyên: ảnh stage được dựng đúng cỡ này, khung camera không
    # bao giờ vượt mép ảnh (Pillow từ chối box vượt mép dù chỉ 0.4 px).
    if img_w / img_h >= ASPECT:
        width, height = float(img_w), float(round(img_w / ASPECT))
    else:
        width, height = float(round(img_h * ASPECT)), float(img_h)
    return Stage(width, height, round((width - img_w) / 2), round((height - img_h) / 2), float(img_w), float(img_h))


def overview_cam(stage: Stage) -> Cam:
    return Cam(stage.width / 2, stage.height / 2, stage.width)


def _clamp_axis(center: float, size: float, img_start: float, img_size: float) -> float:
    # Khung nằm gọn trong ảnh thì không được lộ nền mờ ở mép; khung rộng hơn
    # ảnh thì phần thừa chia đều hai bên. Biên đổi liên tục theo cỡ khung nên
    # lúc camera bay qua ngưỡng "bằng ảnh" không bị giật.
    margin = max(0.0, (size - img_size) / 2)
    lo, hi = img_start - margin + size / 2, img_start + img_size + margin - size / 2
    return min(hi, max(lo, center))


def clamp_cam(stage: Stage, cam: Cam, min_w: float) -> Cam:
    w = min(stage.width, max(min_w, cam.w))
    h = w / ASPECT
    cx = _clamp_axis(cam.cx, w, stage.img_x, stage.img_w)
    cy = _clamp_axis(cam.cy, h, stage.img_y, stage.img_h)
    return Cam(cx, cy, w)


def min_cam_width(out_w: int, max_upscale: float = DEFAULT_MAX_UPSCALE) -> float:
    return out_w / max(1.0, max_upscale)


def focus_to_cam(stage: Stage, focus, out_w: int, max_upscale: float = DEFAULT_MAX_UPSCALE,
                 reserve: float = 0.0) -> Cam:
    """Khung ý trên ảnh -> camera 16:9 bao trọn ý đó (có lề), không phóng quá tay.

    ``reserve`` = phần đáy khung hình để trống cho phụ đề: vùng ý được đặt gọn
    trong phần trên, phụ đề không che chữ của ý đang giảng.
    """
    if focus is None or focus == OVERVIEW:
        return overview_cam(stage)
    x0, y0, x1, y1 = focus
    fx0, fx1 = stage.img_x + x0 * stage.img_w, stage.img_x + x1 * stage.img_w
    fy0, fy1 = stage.img_y + y0 * stage.img_h, stage.img_y + y1 * stage.img_h
    w = (fx1 - fx0) * (1 + 2 * FOCUS_PADDING)
    h = (fy1 - fy0) * (1 + 2 * FOCUS_PADDING) / (1 - reserve)
    cam_w = max(w, h * ASPECT, min_cam_width(out_w, max_upscale))
    cy = (fy0 + fy1) / 2 + reserve * (cam_w / ASPECT) / 2
    return clamp_cam(stage, Cam((fx0 + fx1) / 2, cy, cam_w), min_cam_width(out_w, max_upscale))


# ── Chuẩn hoá plan ───────────────────────────────────────────────────────────

def _parse_focus(raw, warnings: list[str], where: str):
    if raw is None or raw == OVERVIEW:
        return OVERVIEW
    try:
        x0, y0, x1, y1 = (min(1.0, max(0.0, float(v))) for v in raw)
    except (TypeError, ValueError):
        warnings.append(f"{where}: focus không hợp lệ -> dùng toàn ảnh")
        return OVERVIEW
    if x1 - x0 < MIN_FOCUS_SIDE or y1 - y0 < MIN_FOCUS_SIDE:
        warnings.append(f"{where}: focus quá nhỏ hoặc ngược chiều -> dùng toàn ảnh")
        return OVERVIEW
    return [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)]


def _parse_shot(raw, index: int, duration: float, warnings: list[str]) -> Optional[dict]:
    where = f"shot {index + 1}"
    if not isinstance(raw, dict):
        warnings.append(f"{where}: không phải object, bỏ qua")
        return None
    try:
        start = min(duration, max(0.0, float(raw.get("start", 0))))
        end = min(duration, max(0.0, float(raw.get("end", 0))))
    except (TypeError, ValueError):
        warnings.append(f"{where}: start/end không phải số, bỏ qua")
        return None
    if end <= start:
        warnings.append(f"{where}: end <= start, bỏ qua")
        return None
    label = str(raw.get("label") or "").strip()[:MAX_LABEL_CHARS] or None
    return {"start": start, "end": end, "focus": _parse_focus(raw.get("focus"), warnings, where), "label": label}


def _merge_short(shots: list[dict], warnings: list[str]) -> list[dict]:
    merged: list[dict] = []
    for shot in shots:
        if merged and shot["end"] - shot["start"] < MIN_SHOT_S:
            merged[-1] = {**merged[-1], "end": shot["end"]}
            warnings.append(f"shot {shot['start']:.1f}s ngắn hơn {MIN_SHOT_S}s -> gộp vào shot trước")
            continue
        merged.append(shot)
    if len(merged) > 1 and merged[0]["end"] - merged[0]["start"] < MIN_SHOT_S:
        merged = [{**merged[1], "start": 0.0}] + merged[2:]
    return merged


def normalize_plan(plan: Optional[dict], duration: float) -> tuple[dict, list[str]]:
    """Sửa plan thành dạng render được: shot nối liền từ 0 tới hết giọng.

    Khoảng hở được lấp bằng shot đứng trước, chồng lấn bị cắt, shot quá ngắn
    gộp vào shot trước. Trả (plan_mới, cảnh_báo) — không bao giờ ném lỗi vì
    một plan viết tay hơi sai.
    """
    duration = max(0.1, float(duration))
    plan = plan if isinstance(plan, dict) else {}
    warnings: list[str] = []
    raw_shots = plan.get("shots") if isinstance(plan.get("shots"), list) else []
    shots = [s for i, raw in enumerate(raw_shots) if (s := _parse_shot(raw, i, duration, warnings))]
    shots.sort(key=lambda s: s["start"])
    if not shots:
        warnings.append("plan không có shot hợp lệ -> một shot toàn ảnh")
        shots = [{"start": 0.0, "end": duration, "focus": OVERVIEW, "label": None}]
    contiguous = []
    for i, shot in enumerate(shots):
        start = contiguous[-1]["end"] if contiguous else 0.0
        end = shots[i + 1]["start"] if i + 1 < len(shots) else duration
        if end - start <= 0:
            continue
        contiguous.append({**shot, "start": round(start, 3), "end": round(end, 3)})
    out = {
        "version": PLAN_VERSION,
        "title": str(plan.get("title") or "").strip()[:120] or None,
        "subtitle": str(plan.get("subtitle") or "").strip()[:120] or None,
        "captions": plan.get("captions", True) is not False,
        "shots": _merge_short(contiguous, warnings),
    }
    return out, warnings


def build_shots(plan: dict, stage: Stage, out_w: int, max_upscale: float = DEFAULT_MAX_UPSCALE) -> list[Shot]:
    reserve = CAPTION_RESERVE if plan.get("captions", True) else 0.0
    return [
        Shot(
            start=float(s["start"]),
            end=float(s["end"]),
            cam=focus_to_cam(stage, s.get("focus"), out_w, max_upscale, reserve),
            label=s.get("label"),
            drift=DRIFT_PATTERNS[i % len(DRIFT_PATTERNS)],
        )
        for i, s in enumerate(plan["shots"])
    ]


# ── Camera theo thời gian ────────────────────────────────────────────────────

def ease_in_out(p: float) -> float:
    p = min(1.0, max(0.0, p))
    return 4 * p ** 3 if p < 0.5 else 1 - (-2 * p + 2) ** 3 / 2


def drifted(stage: Stage, cam: Cam, drift: tuple[float, float, float], p: float, min_w: float) -> Cam:
    """Ken Burns: trong lúc giữ một ý, khung chậm rãi zoom vào / trôi nhẹ."""
    p = min(1.0, max(0.0, p))
    dz, dx, dy = drift
    w = cam.w * (1 - dz * p)
    return clamp_cam(stage, Cam(cam.cx + dx * cam.w * p, cam.cy + dy * cam.w * p, w), min_w)


def fly(stage: Stage, a: Cam, b: Cam, e: float) -> Cam:
    """Bay từ a sang b: zoom theo cấp số nhân, hai ý xa nhau thì lùi ra giữa đường."""
    w = a.w * (b.w / a.w) ** e
    distance = math.hypot(b.cx - a.cx, b.cy - a.cy)
    bump = min(0.6, 0.5 * distance / max(a.w, b.w))
    w *= 1 + bump * math.sin(math.pi * e)
    return clamp_cam(stage, Cam(a.cx + (b.cx - a.cx) * e, a.cy + (b.cy - a.cy) * e, w), 1.0)


def shot_index_at(shots: list[Shot], t: float) -> int:
    starts = [s.start for s in shots]
    return max(0, min(len(shots) - 1, bisect.bisect_right(starts, t) - 1))


def camera_at(stage: Stage, shots: list[Shot], t: float, min_w: float) -> Cam:
    i = shot_index_at(shots, t)
    shot = shots[i]
    local = t - shot.start
    move = shot.move_s if i > 0 else 0.0
    if local < move:
        prev = shots[i - 1]
        start_cam = drifted(stage, prev.cam, prev.drift, 1.0, min_w)
        return fly(stage, start_cam, shot.cam, ease_in_out(local / move))
    hold = max(1e-6, shot.end - shot.start - move)
    return drifted(stage, shot.cam, shot.drift, (local - move) / hold, min_w)


# ── Plan tự động (không có Claude) ───────────────────────────────────────────

def grid_for_aspect(img_w: float, img_h: float) -> tuple[int, int]:
    ratio = img_w / img_h
    if ratio >= 1.3:
        return 3, 2
    if ratio <= 0.77:
        return 2, 3
    return 2, 2


def auto_plan(duration: float, img_w: float, img_h: float, title: Optional[str] = None) -> dict:
    """Toàn ảnh -> từng ô lưới theo thứ tự đọc (trái->phải, trên->dưới) -> toàn ảnh.

    Sketchnote do ChatGPT vẽ được yêu cầu đánh số ý theo đúng thứ tự đọc, nên
    lưới thường khớp thô với mạch bài giảng. Claude viết plan theo vùng thật
    thì đẹp hơn nhiều; đây chỉ là lưới an toàn.
    """
    duration = max(0.1, float(duration))
    cols, rows = grid_for_aspect(img_w, img_h)
    intro = min(INTRO_OVERVIEW_S, duration * 0.15)
    outro = min(OUTRO_OVERVIEW_S, duration * 0.1)
    body = duration - intro - outro
    regions = max(1, min(cols * rows, int(body // SECONDS_PER_REGION) or 1))
    cells = [(c, r) for r in range(rows) for c in range(cols)][:regions]
    pad = 0.04
    shots = [{"start": 0.0, "end": intro, "focus": OVERVIEW}]
    step = body / len(cells)
    for k, (c, r) in enumerate(cells):
        focus = [max(0.0, c / cols - pad), max(0.0, r / rows - pad),
                 min(1.0, (c + 1) / cols + pad), min(1.0, (r + 1) / rows + pad)]
        shots.append({"start": intro + k * step, "end": intro + (k + 1) * step, "focus": focus})
    shots.append({"start": duration - outro, "end": duration, "focus": OVERVIEW})
    return {"version": PLAN_VERSION, "title": title, "captions": True, "shots": shots}


# ── Phụ đề: chia trang ≤ N dòng ──────────────────────────────────────────────

def paginate_cue(
    text: str, start: float, end: float, wrap: Callable[[str], list[str]], max_lines: int = 2,
) -> list[tuple[float, float, list[str]]]:
    """Câu dài hơn ``max_lines`` dòng -> nhiều trang, thời gian chia theo số chữ."""
    lines = wrap(text)
    if not lines:
        return []
    pages = [lines[i:i + max_lines] for i in range(0, len(lines), max_lines)]
    weights = [max(1, sum(len(line) for line in page)) for page in pages]
    total = float(sum(weights))
    out, cursor = [], start
    for page, weight in zip(pages, weights):
        span = (end - start) * weight / total
        out.append((cursor, cursor + span, page))
        cursor += span
    return out
