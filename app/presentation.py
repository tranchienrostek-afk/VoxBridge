"""Sinh video bài trình bày (slide) đồng bộ theo cue phụ đề khi lồng tiếng.

Luồng: AI (hoặc rule-based fallback) gom các cue thành "slide" (tiêu đề +
bullet) → mỗi (slide, bullet-đang-highlight) render 1 ảnh PNG qua Playwright
→ ffmpeg concat-demuxer ghép PNG thành MP4 đúng mốc thời gian của video đã
lồng tiếng. Không bao giờ làm job thất bại: mọi lỗi (thiếu AI, thiếu
Playwright/Chromium, ffmpeg lỗi) chỉ bỏ qua bước này kèm log tiếng Việt.
"""
from __future__ import annotations

import asyncio
import hashlib
import html
import json
import os
import re
import subprocess
from typing import Any, Optional

from app import ai_client
from app.dub_helpers import run_subprocess_tracked

PRESENT_W = 1280
PRESENT_H = 720
MIN_SLIDE_SECONDS = 15.0
MAX_SLIDE_SECONDS = 45.0
MAX_BULLETS_PER_SLIDE = 5
GAP_ABSORB_SECONDS = 1.0  # gap giữa 2 cue ngắn hơn mức này -> giữ highlight cũ (chống nháy)
SLIDE_SPLIT_SILENCE_SECONDS = 2.0
AI_CHUNK_MAX_CUES = 80
AI_PLAN_TIMEOUT_SECONDS = 120.0
_FONT_STACK = "'Segoe UI', 'Helvetica Neue', Arial, sans-serif"

_SLIDE_PLAN_SYSTEM = (
    "Ban la chuyen gia thiet ke slide bai giang. Nhiem vu: gom cac cau thoai "
    "tieng Viet (da danh so) thanh cac \"y\" — moi y la MOT slide dai 15-45 giay. "
    "Chi tra JSON hop le, khong them van ban ngoai JSON."
)


def _present_max_cues() -> int:
    """Số cue tối đa cho phép sinh bài trình bày (ghi đè bằng PRESENT_MAX_CUES)."""
    try:
        return int(os.environ.get("PRESENT_MAX_CUES", "2500"))
    except (TypeError, ValueError):
        return 2500


def _cue_text(segments: list[dict], translations: list[str], index: int) -> str:
    if 0 <= index < len(translations) and translations[index]:
        return str(translations[index]).strip()
    if 0 <= index < len(segments):
        return str(segments[index].get("text") or "").strip()
    return ""


def _truncate(text: Optional[str], limit: int) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _ms(segments: list[dict], index: int, key: str) -> int:
    return round(float(segments[index].get(key) or 0.0) * 1000)


# ─────────────────────────────────────────────────────────────────────────
# Fallback (rule-based) slide plan — dùng khi AI không sẵn sàng hoặc lỗi.
# ─────────────────────────────────────────────────────────────────────────

def _group_cues_into_slides(segments: list[dict]) -> list[tuple[int, int]]:
    """Tách cue thành các khoảng (start_cue, end_cue) — mỗi khoảng 1 slide."""
    n = len(segments)
    ranges: list[tuple[int, int]] = []
    slide_start = 0
    for i in range(n):
        # Nếu thêm cue i sẽ vượt MAX_SLIDE_SECONDS và slide hiện tại đã có
        # ít nhất 1 cue, đóng slide TRƯỚC i (không gồm i), bắt đầu slide mới
        # tại i — tránh slide bị vượt ngưỡng bởi chính cue gây tràn.
        if i > slide_start and segments[i]["end"] - segments[slide_start]["start"] > MAX_SLIDE_SECONDS:
            ranges.append((slide_start, i - 1))
            slide_start = i

        is_last = i == n - 1
        gap_after = 0.0
        if not is_last:
            gap_after = max(0.0, segments[i + 1]["start"] - segments[i]["end"])
        if is_last or gap_after >= SLIDE_SPLIT_SILENCE_SECONDS:
            ranges.append((slide_start, i))
            slide_start = i + 1
    return ranges


def _merge_short_ranges(ranges: list[tuple[int, int]], segments: list[dict]) -> list[tuple[int, int]]:
    """Gộp slide ngắn hơn MIN_SLIDE_SECONDS vào slide liền trước."""
    if len(ranges) <= 1:
        return ranges
    merged = [ranges[0]]
    for start, end in ranges[1:]:
        dur = segments[end]["end"] - segments[start]["start"]
        if dur < MIN_SLIDE_SECONDS:
            prev_start, _prev_end = merged[-1]
            merged[-1] = (prev_start, end)
        else:
            merged.append((start, end))
    return merged


def _split_bullets(start_cue: int, end_cue: int, max_bullets: int = MAX_BULLETS_PER_SLIDE) -> list[tuple[int, int]]:
    """Chia đều một khoảng cue liên tục thành tối đa max_bullets bullet liên tục."""
    total = end_cue - start_cue + 1
    count = min(max_bullets, total)
    base, extra = divmod(total, count)
    out: list[tuple[int, int]] = []
    cur = start_cue
    for i in range(count):
        size = base + (1 if i < extra else 0)
        out.append((cur, cur + size - 1))
        cur += size
    return out


def build_fallback_plan(segments: list[dict], translations: list[str], video_duration_ms: int) -> dict:
    """Gom slide theo khoảng lặng ≥2s / vượt 45s; slide <15s gộp về slide trước."""
    n = len(segments)
    if n == 0:
        return {"version": 1, "video_duration_ms": video_duration_ms, "generated_by": "fallback", "slides": []}

    ranges = _merge_short_ranges(_group_cues_into_slides(segments), segments)
    slides: list[dict] = []
    for start_cue, end_cue in ranges:
        bullets: list[dict] = []
        for b_start, b_end in _split_bullets(start_cue, end_cue):
            text = " ".join(_cue_text(segments, translations, i) for i in range(b_start, b_end + 1))
            bullets.append({
                "text": _truncate(text, 90) or "...",
                "cue_from": b_start,
                "cue_to": b_end,
                "cue_start_ms": _ms(segments, b_start, "start"),
                "cue_end_ms": _ms(segments, b_end, "end"),
            })
        title = _truncate(_cue_text(segments, translations, start_cue), 60) or f"Phần {len(slides) + 1}"
        slides.append({
            "title": title,
            "start_ms": _ms(segments, start_cue, "start"),
            "end_ms": _ms(segments, end_cue, "end"),
            "bullets": bullets,
        })
    return {"version": 1, "video_duration_ms": video_duration_ms, "generated_by": "fallback", "slides": slides}


# ─────────────────────────────────────────────────────────────────────────
# Validate + repair một plan AI trả về (có thể hỏng/thiếu/chồng lấn).
# ─────────────────────────────────────────────────────────────────────────

def validate_and_repair_plan(
    raw: Optional[dict], segments: list[dict], translations: list[str], video_duration_ms: int,
) -> Optional[dict]:
    """Chuẩn hóa plan AI: clamp cue index, bỏ slide/bullet hỏng, resolve chồng
    lấn, tự lấp khoảng cue chưa được phủ bằng fallback. None nếu raw quá hỏng
    để dùng."""
    n = len(segments)
    if n == 0 or not isinstance(raw, dict) or not isinstance(raw.get("slides"), list):
        return None

    candidates: list[dict] = []
    for slide in raw["slides"]:
        if not isinstance(slide, dict):
            continue
        bullets: list[dict] = []
        for bullet in slide.get("bullets") or []:
            if not isinstance(bullet, dict):
                continue
            try:
                cue_from = int(bullet["cue_from"])
                cue_to = int(bullet["cue_to"])
            except (KeyError, TypeError, ValueError):
                continue
            cue_from = max(0, min(cue_from, n - 1))
            cue_to = max(cue_from, min(cue_to, n - 1))
            text = _truncate(str(bullet.get("text") or ""), 90)
            if not text:
                continue
            bullets.append({"text": text, "cue_from": cue_from, "cue_to": cue_to})
        if not bullets:
            continue
        bullets.sort(key=lambda b: b["cue_from"])
        candidates.append({"title": _truncate(str(slide.get("title") or ""), 60), "bullets": bullets})

    if not candidates:
        return None
    candidates.sort(key=lambda s: s["bullets"][0]["cue_from"])

    # Resolve chồng lấn: cursor đảm bảo cue tăng dần, không lặp lại.
    covered = [False] * n
    resolved_slides: list[dict] = []
    cursor = 0
    for slide in candidates:
        resolved_bullets: list[dict] = []
        for bullet in slide["bullets"]:
            cue_from = max(bullet["cue_from"], cursor)
            cue_to = max(cue_from, bullet["cue_to"])
            if cue_from >= n:
                continue
            cue_to = min(cue_to, n - 1)
            for i in range(cue_from, cue_to + 1):
                covered[i] = True
            resolved_bullets.append({
                "text": bullet["text"],
                "cue_from": cue_from,
                "cue_to": cue_to,
                "cue_start_ms": _ms(segments, cue_from, "start"),
                "cue_end_ms": _ms(segments, cue_to, "end"),
            })
            cursor = cue_to + 1
        if resolved_bullets:
            start_cue = resolved_bullets[0]["cue_from"]
            end_cue = resolved_bullets[-1]["cue_to"]
            resolved_slides.append({
                "title": slide["title"] or _truncate(_cue_text(segments, translations, start_cue), 60),
                "start_ms": _ms(segments, start_cue, "start"),
                "end_ms": _ms(segments, end_cue, "end"),
                "bullets": resolved_bullets,
            })

    if not resolved_slides:
        return None

    # Tự lấp các khoảng cue chưa được slide nào phủ, bằng fallback cục bộ.
    generated_by = "ai"
    i = 0
    while i < n:
        if covered[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and not covered[j + 1]:
            j += 1
        generated_by = "ai+repair"
        gap_segments = segments[i:j + 1]
        gap_translations = translations[i:j + 1] if translations else []
        gap_plan = build_fallback_plan(gap_segments, gap_translations, video_duration_ms)
        for slide in gap_plan["slides"]:
            for bullet in slide["bullets"]:
                bullet["cue_from"] += i
                bullet["cue_to"] += i
            resolved_slides.append(slide)
        i = j + 1

    resolved_slides.sort(key=lambda s: s["bullets"][0]["cue_from"])
    return {
        "version": 1,
        "video_duration_ms": video_duration_ms,
        "generated_by": generated_by,
        "slides": resolved_slides,
    }


# ─────────────────────────────────────────────────────────────────────────
# Gọi AI sinh slide plan (chunk theo video dài), luôn có fallback.
# ─────────────────────────────────────────────────────────────────────────

def _format_cue_time(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    return f"{total // 60:02d}:{total % 60:02d}"


def _build_chunk_prompt(segments: list[dict], translations: list[str], start: int, end: int) -> str:
    lines = []
    for i in range(start, end + 1):
        text = _cue_text(segments, translations, i)
        t0 = _format_cue_time(segments[i]["start"])
        t1 = _format_cue_time(segments[i]["end"])
        lines.append(f"[{i}] {t0}–{t1} | {text}")
    return "\n".join(lines)


def _chunk_cue_ranges(segments: list[dict], max_cues: int) -> list[tuple[int, int]]:
    n = len(segments)
    if n <= max_cues:
        return [(0, n - 1)]
    ranges: list[tuple[int, int]] = []
    start = 0
    while start < n:
        target_end = min(start + max_cues - 1, n - 1)
        snapped = target_end
        # snap tới khoảng lặng ≥1s gần nhất phía sau để không cắt giữa 1 slide
        search_limit = min(target_end + 20, n - 1)
        for i in range(target_end, search_limit):
            if i + 1 >= n:
                snapped = n - 1
                break
            if segments[i + 1]["start"] - segments[i]["end"] >= 1.0:
                snapped = i
                break
        else:
            if search_limit == n - 1:
                snapped = n - 1
        ranges.append((start, snapped))
        start = snapped + 1
    return ranges


async def generate_slide_plan(segments: list[dict], translations: list[str], video_duration_ms: int) -> dict:
    """Sinh slide plan qua AI theo từng chunk cue; fallback rule-based khi AI
    không sẵn sàng, timeout, hoặc trả JSON không hợp lệ. Không bao giờ raise."""
    n = len(segments)
    if n == 0 or not ai_client.is_available():
        return build_fallback_plan(segments, translations, video_duration_ms)

    all_slides: list[dict] = []
    any_ai = False
    for chunk_start, chunk_end in _chunk_cue_ranges(segments, AI_CHUNK_MAX_CUES):
        chunk_segments = segments[chunk_start:chunk_end + 1]
        chunk_translations = translations[chunk_start:chunk_end + 1] if translations else []
        chunk_duration_ms = _ms(segments, chunk_end, "end")

        user = (
            "Schema bat buoc: {\"slides\":[{\"title\":\"...\",\"bullets\":"
            "[{\"text\":\"...\",\"cue_from\":N,\"cue_to\":N}]}]}\n"
            "Quy tac:\n"
            "- title: tieng Viet, toi da 60 ky tu, tom tat y chinh cua slide.\n"
            "- Moi slide 2-5 bullet; moi bullet toi da 90 ky tu, viet lai gon "
            "(khong chep nguyen van).\n"
            "- cue_from/cue_to: chi so cau (so trong ngoac vuong), lien tuc, "
            "khong bo sot cau nao, khong trung lap giua cac bullet/slide.\n"
            "- Moi slide dai 15-45 giay theo moc thoi gian cua cac cau.\n\n"
            "CAC CAU (chi so | moc thoi gian | noi dung):\n"
            + _build_chunk_prompt(segments, translations, chunk_start, chunk_end)
        )
        try:
            raw = await asyncio.wait_for(
                ai_client.chat_json(_SLIDE_PLAN_SYSTEM, user),
                timeout=AI_PLAN_TIMEOUT_SECONDS,
            )
        except (asyncio.TimeoutError, Exception):
            raw = None

        chunk_plan = None
        if raw:
            chunk_plan = validate_and_repair_plan(raw, chunk_segments, chunk_translations, chunk_duration_ms)
        if chunk_plan is None:
            chunk_plan = build_fallback_plan(chunk_segments, chunk_translations, chunk_duration_ms)
        elif chunk_plan.get("generated_by") != "fallback":
            any_ai = True

        for slide in chunk_plan["slides"]:
            for bullet in slide["bullets"]:
                bullet["cue_from"] += chunk_start
                bullet["cue_to"] += chunk_start
            all_slides.append(slide)

    return {
        "version": 1,
        "video_duration_ms": video_duration_ms,
        "generated_by": "ai" if any_ai else "fallback",
        "slides": all_slides,
    }


# ─────────────────────────────────────────────────────────────────────────
# HTML slide render.
# ─────────────────────────────────────────────────────────────────────────

def render_slide_html(slide: dict, active_bullet: Optional[int], slide_no: int, slide_total: int) -> str:
    """Render 1 trạng thái slide (bullet nào đang highlight) thành HTML tĩnh."""
    bullets_html = []
    for i, bullet in enumerate(slide.get("bullets") or []):
        is_active = active_bullet is not None and i == active_bullet
        cls = "bullet active" if is_active else "bullet"
        text = html.escape(str(bullet.get("text") or ""))
        bullets_html.append(
            f'<div class="{cls}"><span class="dot"></span><span class="text">{text}</span></div>'
        )
    title = html.escape(str(slide.get("title") or ""))
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  body {{
    width: {PRESENT_W}px; height: {PRESENT_H}px;
    background: #0f1420; color: #eef1f7;
    font-family: {_FONT_STACK};
    display: flex; flex-direction: column; justify-content: center;
    padding: 64px 72px;
  }}
  .eyebrow {{ font-size: 20px; color: #7fa6ff; letter-spacing: 2px; margin-bottom: 16px; }}
  .title {{ font-size: 44px; font-weight: 700; margin-bottom: 40px; line-height: 1.25; }}
  .bullet {{
    display: flex; align-items: flex-start; gap: 16px;
    font-size: 28px; line-height: 1.4; padding: 14px 20px;
    border-radius: 12px; margin-bottom: 10px; opacity: 0.55;
  }}
  .bullet .dot {{
    width: 10px; height: 10px; border-radius: 50%;
    background: #7fa6ff; margin-top: 10px; flex: none;
  }}
  .bullet.active {{ opacity: 1; background: rgba(127, 166, 255, 0.16); font-weight: 700; }}
  .bullet.active .dot {{ background: #ffd166; }}
</style></head><body>
  <div class="eyebrow">SLIDE {slide_no}/{slide_total}</div>
  <div class="title">{title}</div>
  {''.join(bullets_html)}
</body></html>"""


# ─────────────────────────────────────────────────────────────────────────
# Timeline: (variant_key, duration_s) phủ đúng [0, video_duration_s].
# ─────────────────────────────────────────────────────────────────────────

def _cue_owner_map(plan: dict, n_cues: int) -> list[Optional[tuple[int, int]]]:
    owners: list[Optional[tuple[int, int]]] = [None] * n_cues
    for slide_idx, slide in enumerate(plan.get("slides") or []):
        for bullet_idx, bullet in enumerate(slide.get("bullets") or []):
            cue_from = max(0, int(bullet.get("cue_from", 0)))
            cue_to = min(n_cues - 1, int(bullet.get("cue_to", cue_from)))
            for i in range(cue_from, cue_to + 1):
                owners[i] = (slide_idx, bullet_idx)
    return owners


def _variant_key(slide_idx: int, bullet_idx: Optional[int]) -> str:
    if bullet_idx is None:
        return f"s{slide_idx}base"
    return f"s{slide_idx}b{bullet_idx}"


def build_timeline(plan: dict, segments: list[dict], video_duration_s: float) -> list[tuple[str, float]]:
    """Timeline (variant_key, duration_s) — tổng duration khớp chính xác
    video_duration_s (entry cuối hấp thụ sai số làm tròn)."""
    slides = plan.get("slides") or []
    n = len(segments)
    if not slides:
        return []
    if n == 0:
        return [(_variant_key(0, None), max(0.01, video_duration_s))]

    owners = _cue_owner_map(plan, n)

    def slide_for_cue(i: int) -> int:
        t = (segments[i]["start"] + segments[i]["end"]) / 2
        best_idx, best_dist = 0, float("inf")
        for idx, slide in enumerate(slides):
            mid = (slide.get("start_ms", 0) + slide.get("end_ms", 0)) / 2000.0
            dist = abs(mid - t)
            if dist < best_dist:
                best_idx, best_dist = idx, dist
        return best_idx

    raw: list[tuple[float, float, str]] = []

    first_start = segments[0]["start"]
    if first_start > 0:
        raw.append((0.0, first_start, _variant_key(owners[0][0] if owners[0] else slide_for_cue(0), None)))

    for i in range(n):
        owner = owners[i]
        slide_idx = owner[0] if owner else slide_for_cue(i)
        bullet_idx = owner[1] if owner else None
        raw.append((segments[i]["start"], segments[i]["end"], _variant_key(slide_idx, bullet_idx)))

        if i + 1 < n:
            gap_start, gap_end = segments[i]["end"], segments[i + 1]["start"]
            gap = gap_end - gap_start
            if gap > 1e-6:
                if gap < GAP_ABSORB_SECONDS:
                    raw.append((gap_start, gap_end, _variant_key(slide_idx, bullet_idx)))
                else:
                    next_owner = owners[i + 1]
                    next_slide = next_owner[0] if next_owner else slide_for_cue(i + 1)
                    raw.append((gap_start, gap_end, _variant_key(next_slide, None)))

    last_end = segments[-1]["end"]
    if video_duration_s > last_end:
        last_owner = owners[-1]
        last_slide = last_owner[0] if last_owner else slide_for_cue(n - 1)
        raw.append((last_end, video_duration_s, _variant_key(last_slide, None)))

    merged: list[tuple[str, float]] = []
    for t_start, t_end, key in raw:
        dur = max(0.0, t_end - t_start)
        if dur <= 0.0:
            continue
        if merged and merged[-1][0] == key:
            merged[-1] = (key, merged[-1][1] + dur)
        else:
            merged.append((key, dur))

    if not merged:
        return [(_variant_key(0, None), max(0.01, video_duration_s))]

    # Gấp lát cắt siêu nhỏ (<40ms) vào entry trước, rồi gộp lại các key liền kề trùng nhau.
    folded: list[tuple[str, float]] = []
    for key, dur in merged:
        if dur < 0.04 and folded:
            prev_key, prev_dur = folded[-1]
            folded[-1] = (prev_key, prev_dur + dur)
        else:
            folded.append((key, dur))
    final: list[tuple[str, float]] = []
    for key, dur in folded:
        if final and final[-1][0] == key:
            final[-1] = (key, final[-1][1] + dur)
        else:
            final.append((key, dur))

    total = sum(d for _, d in final)
    drift = video_duration_s - total
    if abs(drift) > 1e-9:
        last_key, last_dur = final[-1]
        final[-1] = (last_key, max(0.01, last_dur + drift))

    return final


def write_concat_file(timeline: list[tuple[str, float]], png_by_key: dict[str, str], concat_path: str) -> None:
    """Ghi file ffconcat: file cuối lặp lại không kèm duration để giữ frame chót."""
    lines = ["ffconcat version 1.0"]
    last_name: Optional[str] = None
    for key, duration in timeline:
        path = png_by_key.get(key)
        if not path:
            print(f"[PRESENT] Bỏ qua đoạn không có ảnh cho '{key}'.", flush=True)
            continue
        name = os.path.basename(path)
        lines.append(f"file '{name}'")
        lines.append(f"duration {duration:.3f}")
        last_name = name
    if last_name is not None:
        lines.append(f"file '{last_name}'")
    with open(concat_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")


# ─────────────────────────────────────────────────────────────────────────
# Playwright (tùy chọn) + ffmpeg assembly.
# ─────────────────────────────────────────────────────────────────────────

_VARIANT_KEY_RE = re.compile(r"^s(\d+)(?:b(\d+)|base)$")


def render_variants_to_pngs(plan: dict, timeline_keys: set[str], out_dir: str) -> Optional[dict[str, str]]:
    """Chụp 1 PNG cho mỗi variant key cần dùng. Trả None nếu thiếu
    Playwright/Chromium — job vẫn tiếp tục, chỉ bỏ qua bài trình bày."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print(
            "[PRESENT] Thiếu thư viện playwright — bỏ qua video bài trình bày. "
            "Cài một lần: pip install playwright && python -m playwright install chromium",
            flush=True,
        )
        return None

    os.makedirs(out_dir, exist_ok=True)
    slides = plan.get("slides") or []
    slide_total = len(slides)
    png_by_key: dict[str, str] = {}

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as exc:
            print(
                f"[PRESENT] Không khởi động được Chromium ({exc}) — chạy: "
                "python -m playwright install chromium",
                flush=True,
            )
            return None
        try:
            page = browser.new_page(
                viewport={"width": PRESENT_W, "height": PRESENT_H}, device_scale_factor=1,
            )
            for key in sorted(timeline_keys):
                m = _VARIANT_KEY_RE.match(key)
                if not m:
                    continue
                slide_idx = int(m.group(1))
                if slide_idx >= slide_total:
                    continue
                bullet_idx = int(m.group(2)) if m.group(2) is not None else None
                html_doc = render_slide_html(slides[slide_idx], bullet_idx, slide_idx + 1, slide_total)
                digest = hashlib.md5(html_doc.encode("utf-8")).hexdigest()[:16]
                path = os.path.join(out_dir, f"f_{digest}.png")
                if not os.path.exists(path):
                    page.set_content(html_doc, wait_until="load")
                    tmp_path = path + ".tmp"
                    page.screenshot(path=tmp_path, type="png")
                    os.replace(tmp_path, path)
                png_by_key[key] = path
        finally:
            browser.close()
    return png_by_key


def _resolve_ffprobe(ffmpeg_exe: str) -> str:
    ffprobe = os.path.join(os.path.dirname(ffmpeg_exe), "ffprobe.exe")
    if not os.path.isfile(ffprobe):
        ffprobe = os.path.join(os.path.dirname(ffmpeg_exe), "ffprobe")
    if not os.path.isfile(ffprobe):
        ffprobe = "ffprobe"
    return ffprobe


def probe_video_duration_seconds(ffmpeg_exe: str, video_path: str, fallback: float) -> float:
    try:
        result = subprocess.run(
            [
                _resolve_ffprobe(ffmpeg_exe), "-v", "quiet",
                "-show_entries", "format=duration", "-of", "csv=p=0", video_path,
            ],
            capture_output=True, text=True, timeout=10,
        )
        value = float(result.stdout.strip())
        if value > 0:
            return value
    except Exception:
        pass
    return fallback


def assemble_presentation_video(
    ffmpeg_exe: str,
    concat_path: str,
    cwd_dir: str,
    duration_s: float,
    out_mp4: str,
    active_subprocesses: Optional[list] = None,
) -> bool:
    """Ghép PNG → MP4 qua ffmpeg concat demuxer. cwd_dir phải chứa concat_path
    và mọi PNG mà nó tham chiếu (tên tương đối, né lỗi quote path Windows)."""
    cmd = [
        ffmpeg_exe, "-y",
        "-f", "concat", "-safe", "0", "-i", os.path.basename(concat_path),
        "-vf", (
            f"scale={PRESENT_W}:{PRESENT_H}:force_original_aspect_ratio=decrease,"
            f"pad={PRESENT_W}:{PRESENT_H}:-1:-1:color=0x0f1420,fps=25,format=yuv420p"
        ),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-movflags", "+faststart",
        "-t", f"{duration_s:.3f}",
        out_mp4,
    ]
    try:
        result = run_subprocess_tracked(
            cmd, active_subprocesses=active_subprocesses, cwd=cwd_dir,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        if result.returncode != 0:
            print(f"[PRESENT] ffmpeg ghép slide thất bại: {(result.stderr or '')[-800:]}", flush=True)
            return False
    except Exception as exc:
        print(f"[PRESENT] Lỗi chạy ffmpeg ghép slide: {exc}", flush=True)
        return False
    return os.path.exists(out_mp4) and os.path.getsize(out_mp4) > 0


async def generate_presentation(
    *,
    segments: list[dict],
    translations: list[str],
    output_video: str,
    work_dir: str,
    ffmpeg_exe: str,
    active_subprocesses: Optional[list] = None,
) -> dict:
    """Orchestrator chính. Không bao giờ raise — lỗi chỉ được ghi vào
    result['error'] và log tiếng Việt, để caller (dub_video) không fail job."""
    result: dict[str, Any] = {"presentation_file": None, "presentation_plan_file": None, "error": None}
    try:
        if not segments:
            result["error"] = "khong_co_cue"
            return result

        max_cues = _present_max_cues()
        if len(segments) > max_cues:
            print(
                f"[PRESENT] Video có {len(segments)} câu, vượt giới hạn {max_cues} — "
                "bỏ qua video bài trình bày.",
                flush=True,
            )
            result["error"] = "qua_dai"
            return result

        fallback_duration_s = max((float(seg.get("end", 0.0)) for seg in segments), default=1.0)
        duration_s = probe_video_duration_seconds(ffmpeg_exe, output_video, fallback_duration_s)
        video_duration_ms = round(duration_s * 1000)

        plan = await generate_slide_plan(segments, translations, video_duration_ms)
        if not plan.get("slides"):
            result["error"] = "khong_tao_duoc_slide"
            return result

        out_dir = os.path.dirname(os.path.abspath(output_video))
        stem = os.path.splitext(os.path.basename(output_video))[0]

        plan_path = os.path.join(out_dir, f"{stem}_present.json")
        try:
            with open(plan_path, "w", encoding="utf-8") as f:
                json.dump(plan, f, ensure_ascii=False, indent=2)
        except OSError as exc:
            print(f"[PRESENT] Không ghi được plan JSON: {exc}", flush=True)
            plan_path = None

        timeline = build_timeline(plan, segments, duration_s)
        if not timeline:
            result["error"] = "timeline_rong"
            return result
        timeline_keys = {key for key, _ in timeline}

        frames_dir = os.path.join(work_dir, "present_frames")
        loop = asyncio.get_running_loop()
        png_by_key = await loop.run_in_executor(
            None, render_variants_to_pngs, plan, timeline_keys, frames_dir,
        )
        if not png_by_key:
            result["error"] = "playwright_missing"
            return result

        concat_path = os.path.join(frames_dir, "present_timeline.ffconcat")
        write_concat_file(timeline, png_by_key, concat_path)

        out_mp4 = os.path.join(out_dir, f"{stem}_present.mp4")
        ok = await loop.run_in_executor(
            None,
            lambda: assemble_presentation_video(
                ffmpeg_exe, concat_path, frames_dir, duration_s, out_mp4, active_subprocesses,
            ),
        )
        if not ok:
            result["error"] = "ffmpeg_that_bai"
            return result

        result["presentation_file"] = os.path.basename(out_mp4)
        result["presentation_plan_file"] = os.path.basename(plan_path) if plan_path else None
        return result
    except Exception as exc:
        print(f"[PRESENT] Lỗi tạo video bài trình bày (bỏ qua): {exc}", flush=True)
        result["error"] = f"loi_khong_xac_dinh: {exc}"
        return result
