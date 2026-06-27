"""Tests cho subtitle models (Phase 1).

Bao phủ: validation, color conversion, AI override capping, short-cue downgrade.
Không cần Azure, audio, hay ffmpeg.
"""

import pytest

from app.subtitle_models import (
    AI_CUE_CAP_FRACTION,
    MOTION_PRESETS,
    SHORT_CUE_MS,
    SubtitleCueEffect,
    SubtitleEffectPlan,
    SubtitleEffectPreset,
    SubtitleMode,
    SubtitlePosition,
    SubtitleRenderOptions,
    SubtitleStylePreset,
    build_subtitle_plan,
    hex_to_ass_color,
    _validate_hex,
)


# ─── hex_to_ass_color ────────────────────────────────────────────────────────

def test_hex_to_ass_white():
    assert hex_to_ass_color("#FFFFFF") == "&H00FFFFFF"


def test_hex_to_ass_black():
    assert hex_to_ass_color("#000000") == "&H00000000"


def test_hex_to_ass_blue():
    # #0000FF → B=FF, G=00, R=00 → &H00FF0000
    assert hex_to_ass_color("#0000FF") == "&H00FF0000"


def test_hex_to_ass_with_alpha():
    # alpha=128 → &H80
    result = hex_to_ass_color("#FFFFFF", alpha=128)
    assert result == "&H80FFFFFF"


def test_hex_to_ass_invalid_raises():
    with pytest.raises(ValueError):
        hex_to_ass_color("not-a-color")


def test_validate_hex_valid():
    assert _validate_hex("#AABBCC", "#FFFFFF") == "#AABBCC"


def test_validate_hex_invalid_falls_back():
    assert _validate_hex("garbage", "#FFFFFF") == "#FFFFFF"
    assert _validate_hex("", "#FF0000") == "#FF0000"


# ─── SubtitleRenderOptions.from_form ─────────────────────────────────────────

def test_from_form_defaults():
    opts = SubtitleRenderOptions.from_form({})
    assert opts.mode == SubtitleMode.OFF
    assert opts.effect_preset == SubtitleEffectPreset.FADE
    assert opts.style_preset == SubtitleStylePreset.EDUCATION
    assert opts.font_size == 48
    assert opts.intensity == "subtle"


def test_from_form_valid_mode():
    opts = SubtitleRenderOptions.from_form({"subtitle_mode": "burn_in"})
    assert opts.mode == SubtitleMode.BURN_IN


def test_from_form_invalid_mode_falls_back():
    opts = SubtitleRenderOptions.from_form({"subtitle_mode": "explode"})
    assert opts.mode == SubtitleMode.OFF


def test_from_form_invalid_color_falls_back():
    opts = SubtitleRenderOptions.from_form({"subtitle_primary_color": "notacolor"})
    assert opts.primary_color == "#FFFFFF"


def test_from_form_font_size_clamped():
    opts = SubtitleRenderOptions.from_form({"subtitle_font_size": "200"})
    assert opts.font_size == 96

    opts_low = SubtitleRenderOptions.from_form({"subtitle_font_size": "1"})
    assert opts_low.font_size == 24


def test_from_form_invalid_intensity_falls_back():
    opts = SubtitleRenderOptions.from_form({"subtitle_intensity": "extreme"})
    assert opts.intensity == "subtle"


def test_from_form_ai_director_flag():
    opts = SubtitleRenderOptions.from_form({"subtitle_ai_director": "on"})
    assert opts.ai_director is True

    opts_off = SubtitleRenderOptions.from_form({"subtitle_ai_director": "off"})
    assert opts_off.ai_director is False


# ─── SubtitleCueEffect.from_dict ─────────────────────────────────────────────

def test_cue_effect_from_dict_valid():
    ce = SubtitleCueEffect.from_dict({
        "idx": 3, "effect": "glow_pulse", "intensity": "medium",
        "highlight_terms": ["AI", "speed"], "reason": "energetic section",
        "confidence": 0.9,
    })
    assert ce.idx == 3
    assert ce.preset == SubtitleEffectPreset.GLOW_PULSE
    assert ce.intensity == "medium"
    assert ce.highlight_terms == ["AI", "speed"]


def test_cue_effect_from_dict_unknown_effect_falls_back():
    ce = SubtitleCueEffect.from_dict({"idx": 0, "effect": "zoom_explode"})
    assert ce.preset == SubtitleEffectPreset.FADE


def test_cue_effect_from_dict_invalid_intensity_falls_back():
    ce = SubtitleCueEffect.from_dict({"idx": 0, "effect": "fade", "intensity": "nuclear"})
    assert ce.intensity == "subtle"


# ─── build_subtitle_plan ─────────────────────────────────────────────────────

def _make_segments(n: int) -> list[dict]:
    return [{"start": i * 2.0, "end": (i + 1) * 2.0, "text": f"Sentence {i}"} for i in range(n)]


def _make_translations(n: int) -> list[str]:
    return [f"Câu {i}" for i in range(n)]


def test_build_plan_defaults():
    segs = _make_segments(5)
    trans = _make_translations(5)
    opts = SubtitleRenderOptions.from_form({"subtitle_mode": "file_only"})
    plan = build_subtitle_plan(segs, trans, opts)

    assert plan.mode == SubtitleMode.FILE_ONLY
    assert plan.font_size == 48
    assert plan.cue_effects == {}


def test_build_plan_no_ai_plan():
    segs = _make_segments(10)
    trans = _make_translations(10)
    opts = SubtitleRenderOptions()
    plan = build_subtitle_plan(segs, trans, opts, ai_plan=None)
    assert plan.global_mood == "neutral"
    assert plan.cue_effects == {}


def test_build_plan_ai_plan_valid():
    segs = _make_segments(10)
    trans = _make_translations(10)
    opts = SubtitleRenderOptions.from_form({"subtitle_mode": "file_only"})
    ai_plan = {
        "global_mood": "educational",
        "rhythm": "steady",
        "per_cue": [
            {"idx": 2, "effect": "glow_pulse", "intensity": "subtle", "reason": "key term"},
            {"idx": 5, "effect": "fade", "intensity": "medium", "reason": "transition"},
        ],
    }
    plan = build_subtitle_plan(segs, trans, opts, ai_plan=ai_plan)
    assert plan.global_mood == "educational"
    assert 2 in plan.cue_effects
    assert plan.cue_effects[2].preset == SubtitleEffectPreset.GLOW_PULSE


def test_build_plan_ai_cue_cap():
    n = 20
    segs = _make_segments(n)
    trans = _make_translations(n)
    opts = SubtitleRenderOptions()
    cap = max(1, int(n * AI_CUE_CAP_FRACTION))  # = 4

    ai_plan = {
        "per_cue": [
            {"idx": i, "effect": "glow_pulse", "intensity": "vivid", "reason": "test"}
            for i in range(15)  # way over cap
        ]
    }
    plan = build_subtitle_plan(segs, trans, opts, ai_plan=ai_plan)
    assert len(plan.cue_effects) <= cap


def test_build_plan_ai_unknown_effect_skipped():
    segs = _make_segments(5)
    trans = _make_translations(5)
    opts = SubtitleRenderOptions()
    ai_plan = {
        "per_cue": [
            {"idx": 0, "effect": "fire_explosion", "intensity": "vivid"},
        ]
    }
    plan = build_subtitle_plan(segs, trans, opts, ai_plan=ai_plan)
    # Unknown effect falls back to FADE, plan still stores the cue.
    if 0 in plan.cue_effects:
        assert plan.cue_effects[0].preset == SubtitleEffectPreset.FADE


def test_build_plan_ai_out_of_range_idx_ignored():
    segs = _make_segments(3)
    trans = _make_translations(3)
    opts = SubtitleRenderOptions()
    ai_plan = {
        "per_cue": [{"idx": 99, "effect": "fade", "intensity": "subtle", "reason": "out of range"}]
    }
    plan = build_subtitle_plan(segs, trans, opts, ai_plan=ai_plan)
    assert 99 not in plan.cue_effects


# ─── SubtitleEffectPlan.resolve_cue_preset ───────────────────────────────────

def test_resolve_cue_preset_no_override():
    plan = build_subtitle_plan(
        _make_segments(5), _make_translations(5),
        SubtitleRenderOptions.from_form({"subtitle_effect": "fade"}),
    )
    assert plan.resolve_cue_preset(0, 2000.0) == SubtitleEffectPreset.FADE


def test_resolve_short_cue_downgrades_motion():
    opts = SubtitleRenderOptions.from_form({"subtitle_effect": "soft_pop"})
    plan = build_subtitle_plan(_make_segments(3), _make_translations(3), opts)
    # Duration below threshold → motion → downgraded to fade.
    result = plan.resolve_cue_preset(0, SHORT_CUE_MS - 1)
    assert result == SubtitleEffectPreset.FADE


def test_resolve_fade_not_downgraded_on_short_cue():
    opts = SubtitleRenderOptions.from_form({"subtitle_effect": "fade"})
    plan = build_subtitle_plan(_make_segments(3), _make_translations(3), opts)
    result = plan.resolve_cue_preset(0, 200.0)
    assert result == SubtitleEffectPreset.FADE


def test_resolve_cue_with_override():
    segs = _make_segments(5)
    trans = _make_translations(5)
    opts = SubtitleRenderOptions.from_form({"subtitle_effect": "fade", "subtitle_mode": "file_only"})
    ai_plan = {"per_cue": [{"idx": 2, "effect": "glow_pulse", "intensity": "subtle", "reason": "x"}]}
    plan = build_subtitle_plan(segs, trans, opts, ai_plan=ai_plan)
    # Cue 2 has override (glow_pulse, long enough)
    assert plan.resolve_cue_preset(2, 2000.0) == SubtitleEffectPreset.GLOW_PULSE
    # Cue 0 falls back to global
    assert plan.resolve_cue_preset(0, 2000.0) == SubtitleEffectPreset.FADE


def test_motion_presets_set_not_empty():
    assert SubtitleEffectPreset.SOFT_POP in MOTION_PRESETS
    assert SubtitleEffectPreset.FADE not in MOTION_PRESETS


def test_plan_to_dict_round_trip():
    segs = _make_segments(5)
    trans = _make_translations(5)
    opts = SubtitleRenderOptions.from_form({"subtitle_mode": "file_only", "subtitle_effect": "glow_pulse"})
    plan = build_subtitle_plan(segs, trans, opts)
    d = plan.to_dict()
    assert d["mode"] == "file_only"
    assert d["effect_preset"] == "glow_pulse"
    assert isinstance(d["cue_effects"], dict)
