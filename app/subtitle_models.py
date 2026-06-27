"""Subtitle effects data models (Phase 1).

All validation happens here: clamp ranges, reject invalid colors, cap AI
per-cue overrides, downgrade motion on short cues.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


# Cues shorter than this (ms) get motion effects downgraded to fade.
SHORT_CUE_MS = 900

# AI per-cue override cap (fraction of total cues).
AI_CUE_CAP_FRACTION = 0.20


class SubtitleMode(str, Enum):
    OFF = "off"
    FILE_ONLY = "file_only"
    BURN_IN = "burn_in"


class SubtitleEffectPreset(str, Enum):
    NONE = "none"
    FADE = "fade"
    SOFT_POP = "soft_pop"
    EMPHASIS_PULSE = "emphasis_pulse"
    TYPEWRITER = "typewriter"
    KARAOKE_SWEEP = "karaoke_sweep"
    TINY_SLIDE = "tiny_slide"
    GLOW_PULSE = "glow_pulse"


# Presets that involve motion / are downgraded on short cues.
MOTION_PRESETS: frozenset[SubtitleEffectPreset] = frozenset({
    SubtitleEffectPreset.SOFT_POP,
    SubtitleEffectPreset.TINY_SLIDE,
    SubtitleEffectPreset.TYPEWRITER,
    SubtitleEffectPreset.KARAOKE_SWEEP,
})


class SubtitlePosition(str, Enum):
    BOTTOM = "bottom"
    TOP = "top"
    MIDDLE = "middle"


class SubtitleStylePreset(str, Enum):
    CLEAN = "clean"
    CINEMATIC = "cinematic"
    EDUCATION = "education"
    CODING = "coding"
    DRAMATIC = "dramatic"
    KARAOKE = "karaoke"
    WHISPER = "whisper"
    SHOUT = "shout"


_STYLE_DEFAULTS: dict[SubtitleStylePreset, dict] = {
    SubtitleStylePreset.CLEAN: {
        "font_size": 48, "primary_color": "#FFFFFF", "emphasis_color": "#FFDD00",
        "outline_color": "#000000", "outline_width": 2.0, "shadow": 1.5,
    },
    SubtitleStylePreset.CINEMATIC: {
        "font_size": 52, "primary_color": "#F5F5DC", "emphasis_color": "#FFD700",
        "outline_color": "#000000", "outline_width": 2.5, "shadow": 2.0,
    },
    SubtitleStylePreset.EDUCATION: {
        "font_size": 44, "primary_color": "#FFFFFF", "emphasis_color": "#4FC3F7",
        "outline_color": "#1A237E", "outline_width": 2.0, "shadow": 1.5,
    },
    SubtitleStylePreset.CODING: {
        "font_size": 38, "primary_color": "#E0E0E0", "emphasis_color": "#80DEEA",
        "outline_color": "#212121", "outline_width": 1.5, "shadow": 1.0,
    },
    SubtitleStylePreset.DRAMATIC: {
        "font_size": 56, "primary_color": "#FFD700", "emphasis_color": "#FF6B35",
        "outline_color": "#1A0000", "outline_width": 3.0, "shadow": 2.5,
    },
    SubtitleStylePreset.KARAOKE: {
        "font_size": 48, "primary_color": "#FFFFFF", "emphasis_color": "#00E5FF",
        "outline_color": "#000000", "outline_width": 2.0, "shadow": 1.5,
    },
    SubtitleStylePreset.WHISPER: {
        "font_size": 38, "primary_color": "#CCCCCC", "emphasis_color": "#AAAAAA",
        "outline_color": "#333333", "outline_width": 1.0, "shadow": 0.5,
    },
    SubtitleStylePreset.SHOUT: {
        "font_size": 60, "primary_color": "#FF4444", "emphasis_color": "#FF8800",
        "outline_color": "#000000", "outline_width": 3.5, "shadow": 2.5,
    },
}

_HEX_RE = re.compile(r"^#([0-9A-Fa-f]{6})$")


def hex_to_ass_color(hex_color: str, alpha: int = 0) -> str:
    """Convert #RRGGBB hex to ASS &HAABBGGRR format.

    alpha: 0 = fully opaque, 255 = fully transparent.
    """
    m = _HEX_RE.match(hex_color)
    if not m:
        raise ValueError(f"Invalid hex color: {hex_color!r}")
    r = int(hex_color[1:3], 16)
    g = int(hex_color[3:5], 16)
    b = int(hex_color[5:7], 16)
    a = max(0, min(255, alpha))
    return f"&H{a:02X}{b:02X}{g:02X}{r:02X}"


def _validate_hex(value: str, fallback: str) -> str:
    """Return value if valid #RRGGBB hex, else fallback."""
    if _HEX_RE.match(value):
        return value
    return fallback


def _clamp(value: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, value))


def _valid_preset(value: str, enum_cls, fallback):
    try:
        return enum_cls(value)
    except ValueError:
        return fallback


@dataclass
class SubtitleRenderOptions:
    """User-facing subtitle configuration (from form fields)."""

    mode: SubtitleMode = SubtitleMode.OFF
    effect_preset: SubtitleEffectPreset = SubtitleEffectPreset.FADE
    style_preset: SubtitleStylePreset = SubtitleStylePreset.EDUCATION
    position: SubtitlePosition = SubtitlePosition.BOTTOM
    intensity: str = "subtle"  # subtle | medium | vivid
    font_size: int = 48
    primary_color: str = "#FFFFFF"
    emphasis_color: str = "#FFDD00"
    outline_color: str = "#000000"
    ai_director: bool = False
    show_english: bool = True

    @classmethod
    def from_form(cls, data: dict) -> "SubtitleRenderOptions":
        """Parse and validate from raw form/JSON dict. Never raises."""
        mode = _valid_preset(data.get("subtitle_mode", "off"), SubtitleMode, SubtitleMode.OFF)
        effect = _valid_preset(
            data.get("subtitle_effect", "fade"),
            SubtitleEffectPreset,
            SubtitleEffectPreset.FADE,
        )
        style = _valid_preset(
            data.get("subtitle_style", "education"),
            SubtitleStylePreset,
            SubtitleStylePreset.EDUCATION,
        )
        position = _valid_preset(
            data.get("subtitle_position", "bottom"),
            SubtitlePosition,
            SubtitlePosition.BOTTOM,
        )
        intensity = data.get("subtitle_intensity", "subtle")
        if intensity not in ("subtle", "medium", "vivid"):
            intensity = "subtle"

        try:
            font_size = _clamp(int(data.get("subtitle_font_size", 48)), 24, 96)
        except (ValueError, TypeError):
            font_size = 48

        primary = _validate_hex(data.get("subtitle_primary_color", "#FFFFFF"), "#FFFFFF")
        emphasis = _validate_hex(data.get("subtitle_emphasis_color", "#FFDD00"), "#FFDD00")
        outline = _validate_hex(data.get("subtitle_outline_color", "#000000"), "#000000")
        ai_dir = data.get("subtitle_ai_director") in ("on", "true", "1", True)
        show_en = data.get("subtitle_show_english", "on") in ("on", "true", "1", True)

        return cls(
            mode=mode,
            effect_preset=effect,
            style_preset=style,
            position=position,
            intensity=intensity,
            font_size=font_size,
            primary_color=primary,
            emphasis_color=emphasis,
            outline_color=outline,
            ai_director=ai_dir,
            show_english=show_en,
        )


@dataclass
class SubtitleCueEffect:
    """Per-cue effect assigned by the AI director."""

    idx: int
    preset: SubtitleEffectPreset
    intensity: str = "subtle"
    highlight_terms: list[str] = field(default_factory=list)
    mood: str = ""
    reason: str = ""
    confidence: float = 1.0

    @classmethod
    def from_dict(cls, d: dict) -> "SubtitleCueEffect":
        idx = int(d.get("idx", 0))
        preset = _valid_preset(
            d.get("effect", d.get("preset", "fade")),
            SubtitleEffectPreset,
            SubtitleEffectPreset.FADE,
        )
        intensity = d.get("intensity", "subtle")
        if intensity not in ("subtle", "medium", "vivid"):
            intensity = "subtle"
        highlight_terms = [str(t) for t in d.get("highlight_terms", [])]
        mood = str(d.get("mood", ""))
        reason = str(d.get("reason", ""))
        confidence = float(d.get("confidence", 1.0))
        return cls(
            idx=idx,
            preset=preset,
            intensity=intensity,
            highlight_terms=highlight_terms,
            mood=mood,
            reason=reason,
            confidence=confidence,
        )


@dataclass
class SubtitleEffectPlan:
    """Validated plan used by the renderer.

    Produced by build_subtitle_plan() from SubtitleRenderOptions + optional AI JSON.
    """

    mode: SubtitleMode
    style_preset: SubtitleStylePreset
    effect_preset: SubtitleEffectPreset
    position: SubtitlePosition
    intensity: str
    font_size: int
    primary_color: str
    emphasis_color: str
    outline_color: str
    outline_width: float
    shadow: float
    show_english: bool
    cue_effects: dict[int, SubtitleCueEffect] = field(default_factory=dict)
    global_mood: str = "neutral"
    rhythm: str = "steady"

    def resolve_cue_preset(self, idx: int, duration_ms: float) -> SubtitleEffectPreset:
        """Return the effect preset for a cue, downgrading motion on short cues."""
        preset = self.cue_effects[idx].preset if idx in self.cue_effects else self.effect_preset
        if duration_ms < SHORT_CUE_MS and preset in MOTION_PRESETS:
            return SubtitleEffectPreset.FADE
        return preset

    def to_dict(self) -> dict:
        return {
            "mode": self.mode.value,
            "style_preset": self.style_preset.value,
            "effect_preset": self.effect_preset.value,
            "position": self.position.value,
            "intensity": self.intensity,
            "font_size": self.font_size,
            "primary_color": self.primary_color,
            "emphasis_color": self.emphasis_color,
            "outline_color": self.outline_color,
            "outline_width": self.outline_width,
            "shadow": self.shadow,
            "show_english": self.show_english,
            "global_mood": self.global_mood,
            "rhythm": self.rhythm,
            "cue_effects": {
                str(k): {
                    "idx": v.idx,
                    "preset": v.preset.value,
                    "intensity": v.intensity,
                    "highlight_terms": v.highlight_terms,
                    "mood": v.mood,
                    "reason": v.reason,
                    "confidence": v.confidence,
                }
                for k, v in self.cue_effects.items()
            },
        }


def build_subtitle_plan(
    segments: list[dict],
    translations: list[str],
    options: SubtitleRenderOptions,
    ai_plan: Optional[dict] = None,
) -> SubtitleEffectPlan:
    """Produce a validated SubtitleEffectPlan from user options + optional AI overrides."""
    style_defs = _STYLE_DEFAULTS.get(options.style_preset, _STYLE_DEFAULTS[SubtitleStylePreset.EDUCATION])

    font_size = _clamp(options.font_size, 24, 96)
    primary = _validate_hex(options.primary_color, style_defs["primary_color"])
    emphasis = _validate_hex(options.emphasis_color, style_defs["emphasis_color"])
    outline = _validate_hex(options.outline_color, style_defs["outline_color"])
    outline_width = float(style_defs.get("outline_width", 2.0))
    shadow = float(style_defs.get("shadow", 1.5))

    plan = SubtitleEffectPlan(
        mode=options.mode,
        style_preset=options.style_preset,
        effect_preset=options.effect_preset,
        position=options.position,
        intensity=options.intensity,
        font_size=font_size,
        primary_color=primary,
        emphasis_color=emphasis,
        outline_color=outline,
        outline_width=outline_width,
        shadow=shadow,
        show_english=options.show_english,
    )

    if ai_plan and isinstance(ai_plan, dict):
        plan.global_mood = str(ai_plan.get("global_mood", "neutral"))
        plan.rhythm = str(ai_plan.get("rhythm", "steady"))

        per_cue_raw = ai_plan.get("per_cue", [])
        if isinstance(per_cue_raw, list):
            cap = max(1, int(len(segments) * AI_CUE_CAP_FRACTION))
            parsed: list[SubtitleCueEffect] = []
            for item in per_cue_raw:
                if not isinstance(item, dict):
                    continue
                try:
                    ce = SubtitleCueEffect.from_dict(item)
                except Exception:
                    continue
                if 0 <= ce.idx < len(segments):
                    parsed.append(ce)
            # Apply only up to cap overrides.
            for ce in parsed[:cap]:
                plan.cue_effects[ce.idx] = ce

    return plan
