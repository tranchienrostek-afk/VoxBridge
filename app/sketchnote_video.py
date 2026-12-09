"""Dựng video bài giảng sketchnote: MỘT ảnh + ĐÚNG file giọng Việt đã lồng -> MP4.

Lời thoại và nhịp thời gian giữ nguyên 100% (dùng thẳng mp3 của live sync);
phần hình là camera bay qua các vùng ý của ảnh (``app/sketchnote_plan.py``),
kèm thẻ tiêu đề, nhãn ý, phụ đề tiếng Việt, thanh tiến độ.

Claude Code chạy theo skill ``.claude/skills/sketchnote-lecture-video``::

    py -3.11 -m app.sketchnote_video cues      --brief B --lecture 1
    py -3.11 -m app.sketchnote_video grid      --brief B --lecture 1
    py -3.11 -m app.sketchnote_video auto-plan --brief B --lecture 1
    py -3.11 -m app.sketchnote_video preview   --brief B --lecture 1
    py -3.11 -m app.sketchnote_video render    --brief B --lecture 1|all
    py -3.11 -m app.sketchnote_video combine   --brief B

``B`` = brief.json do dashboard tạo (``POST /api/translate-batch/{id}/lecture-video-brief``).
Không import code lồng tiếng nặng: tiến trình con dựng khung chỉ cần Pillow + numpy.
"""
from __future__ import annotations

import argparse
import bisect
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from typing import Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app import sketchnote_plan as sp

FPS = 25
DEFAULT_SIZE = (1920, 1080)
FADE_IN_S, FADE_OUT_S = 0.8, 1.2
TITLE_START_S, TITLE_END_S, TITLE_FADE_S = 0.5, 6.5, 0.6
LABEL_FADE_S = 0.45
CAPTION_FADE_S = 0.12
# "medium" làm 6 bộ mã hoá song song nghẽn CPU (4 phút video mất >3 phút);
# "veryfast" nhanh ~3 lần, hình vẽ nét phẳng nên chất lượng gần như không đổi.
X264_PRESET, X264_CRF = "veryfast", "19"
ACCENT = (16, 185, 129)
INK = (17, 24, 39)
PREVIEW_THUMB = (480, 270)
PREVIEW_MAX = 12
_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_FONT_CANDIDATES = {
    False: ["C:/Windows/Fonts/segoeui.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf", "C:/Windows/Fonts/arial.ttf"],
    True: ["C:/Windows/Fonts/seguisb.ttf", "C:/Windows/Fonts/segoeuib.ttf",
           "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
           "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf", "C:/Windows/Fonts/arialbd.ttf"],
}
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class SketchVideoError(RuntimeError):
    pass


# ── Đầu vào ──────────────────────────────────────────────────────────────────

def resolve_ffmpeg() -> str:
    for name in ("ffmpeg.exe", "ffmpeg"):
        path = os.path.join(BASE_DIR, name)
        if os.path.isfile(path):
            return path
    found = shutil.which("ffmpeg")
    if not found:
        raise SketchVideoError("Không tìm thấy ffmpeg (đặt ffmpeg.exe ở thư mục gốc dự án hoặc thêm vào PATH).")
    return found


def find_font(bold: bool) -> str:
    env = os.environ.get("SKETCH_FONT_BOLD" if bold else "SKETCH_FONT")
    for path in ([env] if env else []) + _FONT_CANDIDATES[bold]:
        if path and os.path.isfile(path):
            return path
    raise SketchVideoError("Không tìm thấy font có dấu tiếng Việt (đặt biến SKETCH_FONT=đường_dẫn.ttf).")


def load_brief(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        brief = json.load(fh)
    if not isinstance(brief.get("lectures"), list):
        raise SketchVideoError(f"Brief không hợp lệ: {path}")
    return brief


def lecture_entry(brief: dict, order: int) -> dict:
    for lecture in brief["lectures"]:
        if int(lecture.get("order", -1)) == order:
            return lecture
    raise SketchVideoError(f"Brief không có bài số {order}.")


def load_cues(manifest_path: str) -> list[tuple[float, float, str]]:
    """Câu tiếng Việt + mốc thời gian trên file giọng (manifest live sync)."""
    with open(manifest_path, encoding="utf-8") as fh:
        manifest = json.load(fh)
    cues = []
    for seg in manifest.get("segments") or []:
        text = " ".join(str(seg.get("translation") or "").split())
        try:
            start, end = float(seg["start"]), float(seg["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if text and end > start:
            cues.append((start, end, text))
    return cues


def probe_duration(ffmpeg: str, media_path: str) -> Optional[float]:
    proc = subprocess.run([ffmpeg, "-hide_banner", "-i", media_path], capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    match = _DURATION_RE.search(proc.stderr or "")
    if not match:
        return None
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def read_plan(path: Optional[str]) -> Optional[dict]:
    if not path or not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ── Vẽ khung hình ────────────────────────────────────────────────────────────

def _rounded_panel(size: tuple[int, int], radius: int, fill: tuple[int, int, int, int]) -> Image.Image:
    panel = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(panel).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), radius=radius, fill=fill)
    return panel


def _paste(frame: Image.Image, rgba: Image.Image, xy: tuple[int, int], alpha: float) -> None:
    if alpha <= 0.01:
        return
    mask = rgba.getchannel("A")
    if alpha < 0.999:
        mask = mask.point(lambda v, a=alpha: int(v * a))
    frame.paste(rgba, xy, mask)


def _fade(t: float, start: float, end: float, fade: float) -> float:
    if t < start or t > end:
        return 0.0
    return max(0.0, min(1.0, (t - start) / fade, (end - t) / fade))


class FrameRenderer:
    def __init__(self, image_path: str, plan: dict, cues: list, duration: float,
                 size: tuple[int, int] = DEFAULT_SIZE) -> None:
        self.W, self.H = size
        self.duration = duration
        self.plan = plan
        image = Image.open(image_path).convert("RGB")
        self.stage = sp.make_stage(*image.size)
        self.stage_img = self._compose_stage(image)
        self.min_w = sp.min_cam_width(self.W)
        self.shots = sp.build_shots(plan, self.stage, self.W)
        self.vignette = self._vignette_mask()
        self.black = Image.new("RGB", size, (0, 0, 0))
        regular, bold = find_font(False), find_font(True)
        self.font_caption = ImageFont.truetype(bold, round(self.H * 0.040))
        self.font_label = ImageFont.truetype(bold, round(self.H * 0.029))
        self.font_title = ImageFont.truetype(bold, round(self.H * 0.056))
        self.font_sub = ImageFont.truetype(regular, round(self.H * 0.027))
        self.pages = []
        if plan.get("captions", True):
            for start, end, text in cues:
                self.pages.extend(sp.paginate_cue(text, start, end, self._wrap_caption))
        self._page_starts = [p[0] for p in self.pages]
        self._cache: dict = {}
        self.title_card = self._title_card()

    def _compose_stage(self, image: Image.Image) -> Image.Image:
        s = self.stage
        sw, sh = int(s.width), int(s.height)
        scale = max(sw / image.width, sh / image.height)
        bg = image.resize((math.ceil(image.width * scale), math.ceil(image.height * scale)), Image.BILINEAR)
        bg = bg.crop((0, 0, sw, sh)).filter(ImageFilter.GaussianBlur(radius=max(8, sh // 30)))
        bg = Image.blend(bg, Image.new("RGB", bg.size, INK), 0.45)
        shadow = Image.new("L", (sw, sh), 0)
        ImageDraw.Draw(shadow).rectangle((round(s.img_x), round(s.img_y) + 6,
                                          round(s.img_x + s.img_w), round(s.img_y + s.img_h) + 6), fill=140)
        bg.paste(Image.new("RGB", (sw, sh), (0, 0, 0)), (0, 0), shadow.filter(ImageFilter.GaussianBlur(14)))
        bg.paste(image, (round(s.img_x), round(s.img_y)))
        return bg

    def _vignette_mask(self) -> Image.Image:
        ys, xs = np.mgrid[0:self.H, 0:self.W].astype(np.float32)
        r = np.hypot((xs - self.W / 2) / (self.W / 2), (ys - self.H / 2) / (self.H / 2)) / math.sqrt(2)
        keep = 1 - 0.32 * np.clip((r - 0.55) / 0.45, 0, 1) ** 2
        return Image.fromarray((keep * 255).astype(np.uint8))

    def _wrap(self, text: str, font: ImageFont.FreeTypeFont, max_w: float) -> list[str]:
        lines, line = [], ""
        for word in text.split():
            candidate = f"{line} {word}".strip()
            if line and font.getlength(candidate) > max_w:
                lines.append(line)
                line = word
            else:
                line = candidate
        return lines + ([line] if line else [])

    def _wrap_caption(self, text: str) -> list[str]:
        return self._wrap(text, self.font_caption, self.W * 0.80)

    def _text_block(self, lines: list[str], font, fill, pad: tuple[int, int], bg) -> Image.Image:
        line_h = round(font.size * 1.32)
        width = max(font.getlength(line) for line in lines)
        size = (round(width + 2 * pad[0]), round(line_h * len(lines) + 2 * pad[1]))
        panel = _rounded_panel(size, round(font.size * 0.45), bg)
        draw = ImageDraw.Draw(panel)
        for i, line in enumerate(lines):
            x = (size[0] - font.getlength(line)) / 2
            draw.text((x, pad[1] + i * line_h), line, font=font, fill=fill)
        return panel

    def _caption_image(self, index: int) -> Image.Image:
        key = ("cap", index)
        if key not in self._cache:
            pad = (round(self.H * 0.022), round(self.H * 0.012))
            self._cache[key] = self._text_block(self.pages[index][2], self.font_caption, (255, 255, 255),
                                                pad, (10, 12, 20, 184))
        return self._cache[key]

    def _label_image(self, label: str) -> Image.Image:
        key = ("label", label)
        if key not in self._cache:
            font = self.font_label
            pad_x, pad_y, bar = round(self.H * 0.018), round(self.H * 0.010), round(self.H * 0.007)
            w = round(font.getlength(label) + 2 * pad_x + bar)
            h = round(font.size * 1.3 + 2 * pad_y)
            chip = _rounded_panel((w, h), h // 2, (255, 255, 255, 236))
            draw = ImageDraw.Draw(chip)
            draw.rounded_rectangle((0, 0, bar + h // 2, h - 1), radius=h // 2, fill=ACCENT + (255,))
            draw.rectangle((bar, 0, bar + h // 2, h - 1), fill=(255, 255, 255, 236))
            draw.text((bar + pad_x, pad_y), label, font=font, fill=INK)
            self._cache[key] = chip
        return self._cache[key]

    def _title_card(self) -> Optional[Image.Image]:
        title = self.plan.get("title")
        if not title:
            return None
        lines = self._wrap(title, self.font_title, self.W * 0.62)[:2]
        sub = self.plan.get("subtitle")
        pad_x, pad_y, bar = round(self.H * 0.034), round(self.H * 0.026), round(self.H * 0.009)
        title_h = round(self.font_title.size * 1.25)
        sub_h = round(self.font_sub.size * 1.6) if sub else 0
        width = max([self.font_title.getlength(line) for line in lines]
                    + ([self.font_sub.getlength(sub)] if sub else []))
        size = (round(width + 2 * pad_x + bar), round(sub_h + title_h * len(lines) + 2 * pad_y))
        card = _rounded_panel(size, round(self.H * 0.018), (255, 255, 255, 242))
        draw = ImageDraw.Draw(card)
        draw.rectangle((0, round(self.H * 0.018), bar, size[1] - round(self.H * 0.018)), fill=ACCENT + (255,))
        y = pad_y
        if sub:
            draw.text((bar + pad_x, y), sub.upper(), font=self.font_sub, fill=(75, 85, 99))
            y += sub_h
        for line in lines:
            draw.text((bar + pad_x, y), line, font=self.font_title, fill=INK)
            y += title_h
        return card

    def frame(self, t: float) -> Image.Image:
        cam = sp.camera_at(self.stage, self.shots, t, self.min_w)
        x0, y0, x1, y1 = cam.box()
        sw, sh = self.stage_img.size
        box = (max(0.0, x0), max(0.0, y0), min(float(sw), x1), min(float(sh), y1))
        frame = self.stage_img.resize((self.W, self.H), Image.BICUBIC, box=box)
        frame = Image.composite(frame, self.black, self.vignette)
        self._draw_title(frame, t)
        self._draw_label(frame, t)
        self._draw_caption(frame, t)
        bar_h = max(3, round(self.H * 0.0045))
        ImageDraw.Draw(frame).rectangle((0, self.H - bar_h, round(self.W * t / self.duration), self.H),
                                        fill=ACCENT)
        fade = min(1.0, t / FADE_IN_S, (self.duration - t) / FADE_OUT_S)
        return frame if fade >= 1.0 else Image.blend(self.black, frame, max(0.0, fade))

    def _draw_title(self, frame: Image.Image, t: float) -> None:
        if self.title_card is None:
            return
        alpha = _fade(t, TITLE_START_S, min(TITLE_END_S, self.duration * 0.5), TITLE_FADE_S)
        if alpha <= 0:
            return
        rise = round((1 - sp.ease_in_out(alpha)) * self.H * 0.025)
        x = round(self.W * 0.06)
        y = round(self.H * 0.60 - self.title_card.height / 2) + rise
        _paste(frame, self.title_card, (x, y), alpha)

    def _draw_label(self, frame: Image.Image, t: float) -> None:
        i = sp.shot_index_at(self.shots, t)
        shot = self.shots[i]
        if not shot.label:
            return
        start = shot.start + (shot.move_s if i > 0 else 0.0)
        alpha = _fade(t, start, shot.end - 0.15, LABEL_FADE_S)
        if alpha <= 0:
            return
        slide = round((1 - sp.ease_in_out(alpha)) * -self.W * 0.02)
        _paste(frame, self._label_image(shot.label), (round(self.W * 0.03) + slide, round(self.H * 0.045)), alpha)

    def _draw_caption(self, frame: Image.Image, t: float) -> None:
        if not self.pages:
            return
        i = bisect.bisect_right(self._page_starts, t) - 1
        if i < 0 or t >= self.pages[i][1]:
            return
        start = self.pages[i][0]
        follows = i > 0 and start - self.pages[i - 1][1] < 0.05
        alpha = 1.0 if follows else min(1.0, (t - start) / CAPTION_FADE_S)
        img = self._caption_image(i)
        x = (self.W - img.width) // 2
        y = round(self.H * 0.935) - img.height
        _paste(frame, img, (x, y), alpha)


# ── Mã hoá ───────────────────────────────────────────────────────────────────

def _encode_range(job: dict) -> str:
    """Tiến trình con: dựng khung [f0, f1) và mã hoá thành một đoạn H.264 câm."""
    renderer = FrameRenderer(job["image"], job["plan"], job["cues"], job["duration"], tuple(job["size"]))
    w, h = job["size"]
    cmd = [job["ffmpeg"], "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{w}x{h}", "-r", str(FPS), "-i", "-", "-an", "-c:v", "libx264", "-preset", X264_PRESET,
           "-crf", X264_CRF, "-pix_fmt", "yuv420p", "-g", str(FPS * 2), job["out"]]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for f in range(job["f0"], job["f1"]):
            proc.stdin.write(renderer.frame(f / FPS).tobytes())
        proc.stdin.close()
    except BrokenPipeError:
        pass
    err = proc.stderr.read().decode("utf-8", "replace")
    if proc.wait() != 0:
        raise SketchVideoError(f"ffmpeg mã hoá đoạn {job['out']} lỗi: {err[-400:]}")
    return job["out"]


def _concat_line(path: str, list_dir: str) -> str:
    # Đường dẫn TƯƠNG ĐỐI so với file danh sách, dùng "/": concat demuxer coi
    # "C:/..." là tương đối và tự ghép thư mục vào trước, còn "\" không được
    # hiểu là dấu phân cách thư mục.
    rel = os.path.relpath(path, list_dir).replace("\\", "/").replace("'", "'\\''")
    return f"file '{rel}'\n"


def _slash(path: str) -> str:
    return os.path.abspath(path).replace("\\", "/")


def default_workers() -> int:
    return max(1, min(6, (os.cpu_count() or 2) // 2))


def render_video(image: str, audio: str, plan: dict, cues: list, duration: float, out_path: str,
                 size: tuple[int, int] = DEFAULT_SIZE, workers: Optional[int] = None) -> dict:
    ffmpeg = resolve_ffmpeg()
    workers = workers or default_workers()
    total = max(1, math.ceil(duration * FPS))
    step = math.ceil(total / workers)
    started = time.time()
    with tempfile.TemporaryDirectory(prefix="sketchvid_", dir=os.path.dirname(out_path)) as tmp:
        jobs = [{"image": image, "plan": plan, "cues": cues, "duration": duration, "size": list(size),
                 "ffmpeg": ffmpeg, "f0": f0, "f1": min(total, f0 + step),
                 "out": os.path.join(tmp, f"part_{k:02d}.mp4")}
                for k, f0 in enumerate(range(0, total, step))]
        with ProcessPoolExecutor(max_workers=len(jobs)) as pool:
            parts = list(pool.map(_encode_range, jobs))
        listing = os.path.join(tmp, "parts.txt")
        with open(listing, "w", encoding="utf-8") as fh:
            fh.writelines(_concat_line(p, tmp) for p in parts)
        partial = os.path.join(tmp, "final.mp4")
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", _slash(listing),
               "-i", audio, "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
               "-af", "apad", "-t", f"{duration:.3f}", "-movflags", "+faststart", partial]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            raise SketchVideoError(f"ffmpeg ghép tiếng lỗi: {(proc.stderr or '')[-400:]}")
        os.replace(partial, out_path)
    return {"video": out_path, "seconds": round(time.time() - started, 1), "frames": total,
            "workers": len(jobs), "size": f"{size[0]}x{size[1]}"}


# ── Lệnh cho Claude Code ─────────────────────────────────────────────────────

def _lecture_inputs(brief: dict, order: int) -> tuple[dict, list, float]:
    lecture = lecture_entry(brief, order)
    for key in ("image", "audio", "manifest"):
        if not lecture.get(key) or not os.path.isfile(lecture[key]):
            raise SketchVideoError(f"Bài {order}: thiếu {key} ({lecture.get(key) or 'chưa có'}).")
    cues = load_cues(lecture["manifest"])
    duration = probe_duration(resolve_ffmpeg(), lecture["audio"]) or float(lecture.get("duration") or 0)
    if duration <= 0:
        raise SketchVideoError(f"Bài {order}: không đọc được độ dài file giọng.")
    return lecture, cues, duration


def plan_for(lecture: dict, duration: float, explicit: Optional[str] = None) -> tuple[dict, list[str], str]:
    path = explicit or lecture["plan"]
    raw = read_plan(path)
    source = path
    if raw is None:
        with Image.open(lecture["image"]) as img:
            raw = sp.auto_plan(duration, img.width, img.height, title=lecture.get("title"))
        source = "auto (chưa có plan)"
    plan, warnings = sp.normalize_plan(raw, duration)
    if not plan.get("subtitle") and lecture.get("subtitle"):
        plan = {**plan, "subtitle": lecture["subtitle"]}
    return plan, warnings, source


def cmd_cues(brief: dict, order: int) -> None:
    lecture, cues, duration = _lecture_inputs(brief, order)
    with Image.open(lecture["image"]) as img:
        size = img.size
    print(f"Bài {order}: {lecture.get('title')}")
    print(f"Ảnh: {lecture['image']} ({size[0]}x{size[1]})")
    print(f"Giọng: {lecture['audio']} ({duration:.1f}s)")
    print(f"Plan: {lecture['plan']} ({'đã có' if os.path.isfile(lecture['plan']) else 'chưa có'})")
    print("#\tstart\tend\tlời thoại")
    for i, (start, end, text) in enumerate(cues):
        print(f"{i}\t{start:.2f}\t{end:.2f}\t{text}")


def cmd_auto_plan(brief: dict, order: int, force: bool) -> None:
    lecture, _cues, duration = _lecture_inputs(brief, order)
    if os.path.isfile(lecture["plan"]) and not force:
        raise SketchVideoError(f"Đã có plan {lecture['plan']} (thêm --force để ghi đè).")
    with Image.open(lecture["image"]) as img:
        plan = sp.auto_plan(duration, img.width, img.height, title=lecture.get("title"))
    write_json(lecture["plan"], plan)
    print(f"Đã ghi plan tự động: {lecture['plan']} ({len(plan['shots'])} shot)")


def cmd_grid(brief: dict, order: int) -> None:
    """Ảnh sketchnote + lưới 10% có nhãn — để đọc toạ độ focus [x0,y0,x1,y1] cho chính xác."""
    lecture = lecture_entry(brief, order)
    with Image.open(lecture["image"]) as src:
        img = src.convert("RGB")
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(find_font(True), max(14, img.height // 45))
    for k in range(1, 10):
        x, y = img.width * k / 10, img.height * k / 10
        draw.line((x, 0, x, img.height), fill=(220, 38, 38), width=2)
        draw.line((0, y, img.width, y), fill=(37, 99, 235), width=2)
        draw.text((x + 4, 4), f"x{k / 10:.1f}", font=font, fill=(220, 38, 38))
        draw.text((4, y + 2), f"y{k / 10:.1f}", font=font, fill=(37, 99, 235))
    out = os.path.splitext(lecture["video"])[0] + "_grid.png"
    os.makedirs(os.path.dirname(out), exist_ok=True)
    img.save(out)
    print(f"Ảnh lưới: {out} ({img.width}x{img.height})")


def preview_times(shots: list[sp.Shot]) -> list[tuple[float, str]]:
    times = []
    for i, shot in enumerate(shots):
        settle = shot.start + (shot.move_s if i > 0 else 0.0)
        times.append((settle + 0.35 * max(0.0, shot.end - settle), shot.label or f"shot {i + 1}"))
    if len(times) > PREVIEW_MAX:
        pick = np.linspace(0, len(times) - 1, PREVIEW_MAX).round().astype(int)
        times = [times[i] for i in sorted(set(pick.tolist()))]
    return times


def cmd_preview(brief: dict, order: int, plan_path: Optional[str]) -> None:
    lecture, cues, duration = _lecture_inputs(brief, order)
    plan, warnings, source = plan_for(lecture, duration, plan_path)
    renderer = FrameRenderer(lecture["image"], plan, cues, duration, DEFAULT_SIZE)
    times = preview_times(renderer.shots)
    cols = 3
    rows = math.ceil(len(times) / cols)
    tw, th = PREVIEW_THUMB
    gap, caption_h = 12, 28
    sheet = Image.new("RGB", (cols * (tw + gap) + gap, rows * (th + caption_h + gap) + gap), (255, 255, 255))
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.truetype(find_font(False), 16)
    for k, (t, name) in enumerate(times):
        x = gap + (k % cols) * (tw + gap)
        y = gap + (k // cols) * (th + caption_h + gap)
        sheet.paste(renderer.frame(t).resize(PREVIEW_THUMB, Image.LANCZOS), (x, y))
        draw.text((x + 6, y + th + 4), f"{t:6.1f}s  {name}"[:52], font=font, fill=INK)
    out = lecture.get("preview") or os.path.splitext(lecture["video"])[0] + "_preview.png"
    os.makedirs(os.path.dirname(out), exist_ok=True)
    sheet.save(out)
    print(f"Plan: {source} ({len(plan['shots'])} shot)")
    for warning in warnings:
        print(f"[CẢNH BÁO] {warning}")
    print(f"Ảnh xem trước: {out}")


def cmd_render(brief: dict, order: int, plan_path: Optional[str], size: tuple[int, int],
               workers: Optional[int]) -> dict:
    lecture, cues, duration = _lecture_inputs(brief, order)
    plan, warnings, source = plan_for(lecture, duration, plan_path)
    for warning in warnings:
        print(f"[CẢNH BÁO] bài {order}: {warning}")
    os.makedirs(os.path.dirname(lecture["video"]), exist_ok=True)
    print(f"Bài {order}: dựng {duration:.1f}s, plan {source}, {len(plan['shots'])} shot…", flush=True)
    result = render_video(lecture["image"], lecture["audio"], plan, cues, duration, lecture["video"],
                          size=size, workers=workers)
    print(f"✓ Bài {order}: {result['video']} ({result['seconds']}s, {result['workers']} tiến trình)", flush=True)
    return result


def cmd_combine(brief: dict) -> None:
    ffmpeg = resolve_ffmpeg()
    videos = [lec["video"] for lec in sorted(brief["lectures"], key=lambda x: int(x["order"]))
              if os.path.isfile(lec.get("video") or "")]
    if not videos:
        raise SketchVideoError("Chưa có video bài nào để ghép.")
    out = brief["module_video"]
    with tempfile.TemporaryDirectory(prefix="sketchcat_", dir=os.path.dirname(out)) as tmp:
        listing = os.path.join(tmp, "list.txt")
        with open(listing, "w", encoding="utf-8") as fh:
            fh.writelines(_concat_line(v, tmp) for v in videos)
        partial = os.path.join(tmp, "module.mp4")
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", _slash(listing),
               "-c", "copy", "-movflags", "+faststart", partial]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            raise SketchVideoError(f"ffmpeg ghép video lỗi: {(proc.stderr or '')[-400:]}")
        os.replace(partial, out)
    print(f"✓ Đã ghép {len(videos)} bài: {out}")


def _parse_size(raw: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d{3,4})x(\d{3,4})", raw or "")
    if not match:
        raise argparse.ArgumentTypeError("size dạng 1920x1080")
    w, h = int(match.group(1)), int(match.group(2))
    # Camera luôn là khung 16:9; cỡ khác sẽ méo hình. Mọi bài cùng cỡ thì combine (-c copy) mới ghép được.
    if abs(w / h - sp.ASPECT) > 0.01 or w % 2 or h % 2:
        raise argparse.ArgumentTypeError("size phải là 16:9 và chẵn, vd 1920x1080 hoặc 1280x720")
    return w, h


def main(argv: Optional[list[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="python -m app.sketchnote_video")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("cues", "grid", "auto-plan", "preview", "render", "combine"):
        p = sub.add_parser(name)
        p.add_argument("--brief", required=True)
        if name != "combine":
            p.add_argument("--lecture", required=True, help="số thứ tự bài; render nhận cả 'all'")
        if name in ("preview", "render"):
            p.add_argument("--plan", help="đường dẫn plan khác plan mặc định của bài")
        if name == "render":
            p.add_argument("--size", type=_parse_size, default=DEFAULT_SIZE)
            p.add_argument("--workers", type=int)
        if name == "auto-plan":
            p.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    try:
        brief = load_brief(args.brief)
        if args.cmd == "combine":
            cmd_combine(brief)
        elif args.cmd == "render" and args.lecture == "all":
            for lecture in sorted(brief["lectures"], key=lambda x: int(x["order"])):
                if lecture.get("image") and os.path.isfile(lecture["image"]):
                    cmd_render(brief, int(lecture["order"]), None, args.size, args.workers)
                else:
                    print(f"[BỎ QUA] bài {lecture['order']}: chưa có ảnh sketchnote")
        else:
            order = int(args.lecture)
            if args.cmd == "cues":
                cmd_cues(brief, order)
            elif args.cmd == "grid":
                cmd_grid(brief, order)
            elif args.cmd == "auto-plan":
                cmd_auto_plan(brief, order, args.force)
            elif args.cmd == "preview":
                cmd_preview(brief, order, args.plan)
            else:
                cmd_render(brief, order, args.plan, args.size, args.workers)
    except (SketchVideoError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"LỖI: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
