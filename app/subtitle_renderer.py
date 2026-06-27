"""ASS subtitle renderer (Phase 2).

Generates ASS files from segment/translation data and optionally burns them
into video via a second FFmpeg pass.
"""

from __future__ import annotations

import os
import re
import subprocess
from typing import Optional

from app.subtitle_models import (
    SubtitleEffectPlan,
    SubtitleEffectPreset,
    SubtitleMode,
    SubtitlePosition,
    SubtitleRenderOptions,
    SubtitleStylePreset,
    build_subtitle_plan,
    hex_to_ass_color,
)


# Font choices per style preset.
_STYLE_FONT: dict[SubtitleStylePreset, str] = {
    SubtitleStylePreset.CLEAN: "Arial",
    SubtitleStylePreset.CINEMATIC: "Arial",
    SubtitleStylePreset.EDUCATION: "Arial",
    SubtitleStylePreset.CODING: "Consolas",
    SubtitleStylePreset.DRAMATIC: "Arial",
    SubtitleStylePreset.KARAOKE: "Arial",
    SubtitleStylePreset.WHISPER: "Arial",
    SubtitleStylePreset.SHOUT: "Arial",
}

# ASS alignment constant per position.
_POSITION_ALIGN: dict[SubtitlePosition, int] = {
    SubtitlePosition.BOTTOM: 2,   # bottom center
    SubtitlePosition.TOP: 8,      # top center
    SubtitlePosition.MIDDLE: 5,   # middle center
}


def probe_video_size(ffprobe_exe: str, video_path: str) -> tuple[int, int]:
    """Return (width, height) from ffprobe. Defaults to (1920, 1080) on error."""
    ffprobe = ffprobe_exe
    if not os.path.isfile(ffprobe):
        # Try sibling ffprobe next to ffmpeg.
        ffprobe = os.path.join(os.path.dirname(ffprobe_exe), "ffprobe.exe")
        if not os.path.isfile(ffprobe):
            ffprobe = os.path.join(os.path.dirname(ffprobe_exe), "ffprobe")
        if not os.path.isfile(ffprobe):
            ffprobe = "ffprobe"
    try:
        result = subprocess.run(
            [
                ffprobe, "-v", "quiet",
                "-select_streams", "v:0",
                "-show_entries", "stream=width,height",
                "-of", "csv=s=x:p=0",
                video_path,
            ],
            capture_output=True, text=True, timeout=10,
        )
        m = re.match(r"(\d+)x(\d+)", result.stdout.strip())
        if m:
            return int(m.group(1)), int(m.group(2))
    except Exception:
        pass
    return 1920, 1080


def check_subtitle_capabilities(ffmpeg_exe: str) -> dict:
    """Return which subtitle filters are available in this FFmpeg build."""
    caps = {"ass": False, "subtitles": False, "libass": False}
    try:
        result = subprocess.run(
            [ffmpeg_exe, "-filters"],
            capture_output=True, text=True, timeout=10,
        )
        text = result.stdout + result.stderr
        caps["ass"] = " ass " in text or "\tass\t" in text or "ass " in text
        caps["subtitles"] = "subtitles" in text
        caps["libass"] = "libass" in text or caps["ass"]
    except Exception:
        pass
    return caps


def _ass_time(seconds: float) -> str:
    """Convert seconds to ASS time format H:MM:SS.cs"""
    cs = int(round(seconds * 100))
    s, cs = divmod(cs, 100)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _escape_ass_text(text: str) -> str:
    """Escape characters that would break ASS dialogue lines."""
    # Remove or replace ASS reserved chars in user text.
    text = text.replace("{", "｛").replace("}", "｝")
    text = text.replace("\n", r"\N").replace("\r", "")
    return text


def _effect_tags(
    preset: SubtitleEffectPreset,
    duration_ms: float,
    plan: SubtitleEffectPlan,
) -> str:
    """Return ASS override tag content (no braces) for the given preset."""
    if preset == SubtitleEffectPreset.NONE:
        return ""
    if preset == SubtitleEffectPreset.FADE:
        return r"\fad(200,200)"
    if preset == SubtitleEffectPreset.SOFT_POP:
        # Start slightly large, settle to normal.
        return r"\fscx104\fscy104\t(0,300,\fscx100\fscy100)"
    if preset == SubtitleEffectPreset.EMPHASIS_PULSE:
        # Briefly shift to emphasis color, then back.
        ec = hex_to_ass_color(plan.emphasis_color)
        pc = hex_to_ass_color(plan.primary_color)
        return rf"\fad(150,150)\t(0,300,\c{ec}&)\t(300,600,\c{pc}&)"
    if preset == SubtitleEffectPreset.GLOW_PULSE:
        return r"\fad(200,200)\blur4\t(0,400,\blur0)"
    if preset == SubtitleEffectPreset.TINY_SLIDE:
        # Small downward-to-position slide; values in pixels.
        return r"\fad(200,150)\t(0,300,\fscx101\fscy101)\t(300,400,\fscx100\fscy100)"
    if preset == SubtitleEffectPreset.TYPEWRITER:
        # Approximate with a fade — full typewriter needs per-char events.
        return r"\fad(0,200)"
    if preset == SubtitleEffectPreset.KARAOKE_SWEEP:
        # Approximate with fade; full karaoke needs word-level timing.
        return r"\fad(100,200)"
    return ""


def _build_ass_header(
    plan: SubtitleEffectPlan,
    width: int,
    height: int,
) -> str:
    font = _STYLE_FONT.get(plan.style_preset, "Arial")
    align = _POSITION_ALIGN.get(plan.position, 2)
    pc = hex_to_ass_color(plan.primary_color)
    oc = hex_to_ass_color(plan.outline_color)
    # Shadow color: black with 50% transparency.
    sc = "&H80000000"
    bold = -1 if plan.style_preset in (SubtitleStylePreset.SHOUT, SubtitleStylePreset.DRAMATIC) else 0
    outline = round(plan.outline_width, 1)
    shadow = round(plan.shadow, 1)

    header = (
        "[Script Info]\n"
        "Title: Udemy Video Dubber\n"
        "ScriptType: v4.00+\n"
        "Collisions: Normal\n"
        f"PlayResX: {width}\n"
        f"PlayResY: {height}\n"
        "ScaledBorderAndShadow: yes\n"
        "\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{font},{plan.font_size},{pc},&H000000FF,{oc},{sc},{bold},0,0,0,100,100,0,0,1,{outline},{shadow},{align},10,10,20,1\n"
        "\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    return header


def write_ass(
    path: str,
    segments: list[dict],
    translations: list[str],
    plan: SubtitleEffectPlan,
    width: int = 1920,
    height: int = 1080,
) -> None:
    """Write an ASS subtitle file.

    Each cue has a Vietnamese primary line and optionally an English secondary
    line (smaller, semi-transparent) appended with hard newline.
    """
    lines: list[str] = [_build_ass_header(plan, width, height)]

    en_font_size = max(20, plan.font_size - 14)

    for i, seg in enumerate(segments):
        start_s = float(seg.get("start", 0.0))
        end_s = float(seg.get("end", 0.0))
        dur_ms = (end_s - start_s) * 1000.0

        vi_text = translations[i] if i < len(translations) else ""
        en_text = str(seg.get("text", ""))

        vi_text = _escape_ass_text(vi_text)
        en_text = _escape_ass_text(en_text)

        preset = plan.resolve_cue_preset(i, dur_ms)
        tags = _effect_tags(preset, dur_ms, plan)
        tag_prefix = f"{{{tags}}}" if tags else ""

        # Build bilingual text.
        if plan.show_english and en_text and vi_text:
            text = (
                f"{tag_prefix}{vi_text}"
                rf"\N{{\fn{_STYLE_FONT.get(plan.style_preset, 'Arial')}"
                rf"\fs{en_font_size}\alpha&H80&}}{en_text}"
            )
        elif vi_text:
            text = f"{tag_prefix}{vi_text}"
        else:
            text = f"{tag_prefix}{en_text}"

        start_ass = _ass_time(start_s)
        end_ass = _ass_time(end_s)
        lines.append(f"Dialogue: 0,{start_ass},{end_ass},Default,,0,0,0,,{text}")

    with open(path, "w", encoding="utf-8-sig") as fh:
        fh.write("\n".join(lines) + "\n")


def _escape_ffmpeg_filter_path(path: str) -> str:
    """Escape a file path for use inside an FFmpeg filter string on Windows."""
    path = path.replace("\\", "/")
    # Escape drive-letter colon: C:/... → C\:/...
    if len(path) >= 2 and path[1] == ":":
        path = path[0] + "\\:" + path[2:]
    # Escape remaining special chars for the filter parser.
    path = path.replace(",", "\\,").replace("[", "\\[").replace("]", "\\]")
    return path


def build_burn_in_command(
    ffmpeg_exe: str,
    input_video: str,
    ass_path: str,
    output_video: str,
    quality: int = 20,
) -> list[str]:
    """Build the FFmpeg command for burning ASS subtitles into video."""
    escaped = _escape_ffmpeg_filter_path(ass_path)
    return [
        ffmpeg_exe,
        "-i", input_video,
        "-vf", f"ass={escaped}",
        "-c:v", "libx264",
        "-crf", str(quality),
        "-preset", "fast",
        "-c:a", "copy",
        "-y", output_video,
    ]


def render_subtitles(
    ffmpeg_exe: str,
    input_video: str,
    ass_path: str,
    output_video: str,
    quality: int = 20,
) -> bool:
    """Run FFmpeg burn-in and return True on success."""
    cmd = build_burn_in_command(ffmpeg_exe, input_video, ass_path, output_video, quality)
    try:
        result = subprocess.run(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=600
        )
        return result.returncode == 0
    except Exception as exc:
        print(f"[SUBTITLE] render_subtitles lỗi: {exc}", flush=True)
        return False


def generate_subtitle_artifacts(
    segments: list[dict],
    translations: list[str],
    options: SubtitleRenderOptions,
    work_dir: str,
    video_path: str,
    output_video: str,
    ffmpeg_exe: str,
    ai_plan: Optional[dict] = None,
) -> dict:
    """Full subtitle artifact pipeline.

    Returns a dict with keys:
      ass_path, srt_path, plan_path, report_path, styled_video_path, mode, error
    """
    import json
    import time

    result: dict = {
        "ass_path": None,
        "plan_path": None,
        "report_path": None,
        "styled_video_path": None,
        "mode": options.mode.value,
        "error": None,
    }

    if options.mode == SubtitleMode.OFF:
        return result

    # Probe video resolution.
    width, height = probe_video_size(ffmpeg_exe, video_path)

    plan = build_subtitle_plan(segments, translations, options, ai_plan)

    # .ass goes next to the output video (OUTPUT_DIR) so it survives run-dir cleanup.
    output_dir = os.path.dirname(output_video)
    ass_stem = os.path.splitext(os.path.basename(output_video))[0]
    ass_path = os.path.join(output_dir, ass_stem + ".ass")

    # Plan + report stay in work_dir (debug artifacts, not user-downloadable).
    plan_path = os.path.join(work_dir, "subtitle_effect_plan.json")
    report_path = os.path.join(work_dir, "subtitle_render_report.json")

    write_ass(ass_path, segments, translations, plan, width, height)
    result["ass_path"] = ass_path

    with open(plan_path, "w", encoding="utf-8") as fh:
        json.dump(plan.to_dict(), fh, ensure_ascii=False, indent=2)
    result["plan_path"] = plan_path

    report: dict = {
        "mode": options.mode.value,
        "renderer": "native_ass",
        "ffmpeg_subtitle_capability": check_subtitle_capabilities(ffmpeg_exe),
        "video_resolution": f"{width}x{height}",
        "cue_count": len(segments),
        "animated_cue_count": len(plan.cue_effects),
        "render_duration_seconds": None,
        "fallback_reason": None,
    }

    if options.mode == SubtitleMode.BURN_IN:
        t0 = time.time()
        caps = report["ffmpeg_subtitle_capability"]
        if not caps.get("ass") and not caps.get("subtitles"):
            report["fallback_reason"] = "ass_filter_unavailable"
            result["error"] = "ass_filter_unavailable"
        else:
            # Write to a temp path next to the output so the path is simple.
            burn_out = output_video.rsplit(".", 1)[0] + "_subbed.mp4"
            ok = render_subtitles(ffmpeg_exe, output_video, ass_path, burn_out)
            report["render_duration_seconds"] = round(time.time() - t0, 2)
            if ok and os.path.exists(burn_out):
                result["styled_video_path"] = burn_out
            else:
                report["fallback_reason"] = "ffmpeg_burn_failed"
                result["error"] = "ffmpeg_burn_failed"

    with open(report_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    result["report_path"] = report_path

    return result
