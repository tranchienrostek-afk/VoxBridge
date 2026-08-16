import pytest

from app import presentation


def _segments(n, *, gap=0.2, dur=3.0, start_offset=0.0):
    """n cue lien tiep, moi cue dai `dur`s, cach nhau `gap`s."""
    segments = []
    t = start_offset
    for i in range(n):
        segments.append({"start": round(t, 3), "end": round(t + dur, 3), "text": f"Cau {i}"})
        t += dur + gap
    return segments


def _translations(n):
    return [f"Ban dich cau {i}" for i in range(n)]


# ─────────────────────────────────────────────────────────────────────────
# build_fallback_plan
# ─────────────────────────────────────────────────────────────────────────

def test_fallback_plan_covers_every_cue_with_no_gaps():
    segments = _segments(20)
    translations = _translations(20)
    plan = presentation.build_fallback_plan(segments, translations, video_duration_ms=100_000)

    assert plan["generated_by"] == "fallback"
    covered = set()
    for slide in plan["slides"]:
        for bullet in slide["bullets"]:
            for i in range(bullet["cue_from"], bullet["cue_to"] + 1):
                assert i not in covered, "cue duoc gan cho 2 bullet"
                covered.add(i)
    assert covered == set(range(20))


def test_fallback_plan_slide_durations_within_band():
    # ~2s/cue, khong co khoang lang lon -> slide se bi cat boi MAX_SLIDE_SECONDS
    segments = _segments(60, gap=0.1, dur=1.9)
    translations = _translations(60)
    plan = presentation.build_fallback_plan(segments, translations, video_duration_ms=200_000)

    assert len(plan["slides"]) > 1
    for slide in plan["slides"][:-1]:
        # Slide truoc chot phai nam trong [MIN, MAX] (co the hoi le do gop)
        dur_s = (slide["end_ms"] - slide["start_ms"]) / 1000.0
        assert dur_s <= presentation.MAX_SLIDE_SECONDS + 0.5


def test_fallback_plan_splits_at_long_silence():
    # Moi nua keo dai ~15.8s (>= MIN_SLIDE_SECONDS) de khoang lang khong bi
    # _merge_short_ranges gop nguoc lai voi nhau.
    first_half = _segments(5, gap=0.2, dur=3.0)
    second_half = _segments(5, gap=0.2, dur=3.0)
    offset = first_half[-1]["end"] + 5.0  # khoang lang 5s giua 2 nua
    for seg in second_half:
        seg["start"] = round(seg["start"] + offset, 3)
        seg["end"] = round(seg["end"] + offset, 3)
    segments = first_half + second_half
    translations = _translations(10)

    plan = presentation.build_fallback_plan(segments, translations, video_duration_ms=100_000)
    starts = [slide["bullets"][0]["cue_from"] for slide in plan["slides"]]
    assert 5 in starts, "slide moi phai bat dau tai cue sau khoang lang lon"


def test_fallback_plan_titles_truncated_to_60_chars():
    segments = [{"start": 0.0, "end": 5.0, "text": "x" * 100}]
    translations = ["y" * 100]
    plan = presentation.build_fallback_plan(segments, translations, video_duration_ms=5000)
    assert len(plan["slides"][0]["title"]) <= 60


def test_fallback_plan_empty_segments_returns_no_slides():
    plan = presentation.build_fallback_plan([], [], video_duration_ms=0)
    assert plan["slides"] == []
    assert plan["generated_by"] == "fallback"


# ─────────────────────────────────────────────────────────────────────────
# validate_and_repair_plan
# ─────────────────────────────────────────────────────────────────────────

def test_repair_clamps_out_of_range_cue_indices():
    segments = _segments(5)
    translations = _translations(5)
    raw = {"slides": [{"title": "Slide 1", "bullets": [
        {"text": "bullet 1", "cue_from": -3, "cue_to": 999},
    ]}]}
    plan = presentation.validate_and_repair_plan(raw, segments, translations, video_duration_ms=50_000)
    assert plan is not None
    bullet = plan["slides"][0]["bullets"][0]
    assert 0 <= bullet["cue_from"] <= bullet["cue_to"] <= 4


def test_repair_autofills_uncovered_cue_range():
    segments = _segments(10)
    translations = _translations(10)
    # AI chi phu cue 0-2 va 7-9, bo trong 3-6
    raw = {"slides": [
        {"title": "Dau bai", "bullets": [{"text": "mo dau", "cue_from": 0, "cue_to": 2}]},
        {"title": "Cuoi bai", "bullets": [{"text": "ket luan", "cue_from": 7, "cue_to": 9}]},
    ]}
    plan = presentation.validate_and_repair_plan(raw, segments, translations, video_duration_ms=100_000)
    assert plan is not None
    assert plan["generated_by"] == "ai+repair"

    covered = set()
    for slide in plan["slides"]:
        for bullet in slide["bullets"]:
            covered.update(range(bullet["cue_from"], bullet["cue_to"] + 1))
    assert covered == set(range(10))


def test_repair_returns_none_for_garbage_input():
    segments = _segments(5)
    translations = _translations(5)
    assert presentation.validate_and_repair_plan(None, segments, translations, 50_000) is None
    assert presentation.validate_and_repair_plan({}, segments, translations, 50_000) is None
    assert presentation.validate_and_repair_plan({"slides": "not-a-list"}, segments, translations, 50_000) is None
    assert presentation.validate_and_repair_plan(
        {"slides": [{"bullets": [{"text": "x"}]}]}, segments, translations, 50_000,
    ) is None  # thieu cue_from/cue_to


def test_repair_resolves_overlapping_bullets():
    segments = _segments(10)
    translations = _translations(10)
    raw = {"slides": [
        {"title": "A", "bullets": [{"text": "a", "cue_from": 0, "cue_to": 5}]},
        {"title": "B", "bullets": [{"text": "b", "cue_from": 3, "cue_to": 9}]},  # chong lan 3-5
    ]}
    plan = presentation.validate_and_repair_plan(raw, segments, translations, video_duration_ms=100_000)
    assert plan is not None

    seen = []
    for slide in plan["slides"]:
        for bullet in slide["bullets"]:
            seen.append((bullet["cue_from"], bullet["cue_to"]))
    for i in range(len(seen) - 1):
        assert seen[i][1] < seen[i + 1][0], "cac khoang cue phai tang dan, khong chong lan"


# ─────────────────────────────────────────────────────────────────────────
# build_timeline
# ─────────────────────────────────────────────────────────────────────────

def _plan_one_slide_two_bullets(segments):
    return {
        "version": 1, "video_duration_ms": 0, "generated_by": "fallback",
        "slides": [{
            "title": "Slide 1", "start_ms": 0, "end_ms": 0,
            "bullets": [
                {"text": "b0", "cue_from": 0, "cue_to": 0},
                {"text": "b1", "cue_from": 1, "cue_to": 1},
            ],
        }],
    }


def test_timeline_total_duration_matches_video_duration():
    segments = _segments(6, gap=0.3, dur=2.0)
    plan = presentation.build_fallback_plan(segments, _translations(6), video_duration_ms=0)
    video_duration_s = segments[-1]["end"] + 1.5
    timeline = presentation.build_timeline(plan, segments, video_duration_s)
    total = sum(dur for _, dur in timeline)
    assert total == pytest.approx(video_duration_s, abs=1e-6)


def test_timeline_starts_with_base_variant_before_first_cue():
    segments = _segments(2, gap=0.3, dur=2.0, start_offset=2.0)  # cue dau tien bat dau tai t=2.0
    plan = _plan_one_slide_two_bullets(segments)
    timeline = presentation.build_timeline(plan, segments, video_duration_s=segments[-1]["end"])

    first_key, first_dur = timeline[0]
    assert first_key == "s0base"
    assert first_dur == pytest.approx(2.0)


def test_timeline_has_tail_entry_after_last_cue():
    segments = _segments(2, gap=0.3, dur=2.0)
    plan = _plan_one_slide_two_bullets(segments)
    video_duration_s = segments[-1]["end"] + 3.0
    timeline = presentation.build_timeline(plan, segments, video_duration_s)

    last_key, last_dur = timeline[-1]
    assert last_key == "s0base"
    assert last_dur >= 3.0 - 1e-6


def test_timeline_short_gap_keeps_highlight_long_gap_resets_to_base():
    # Gap ngan (<1.0s) giua 2 cue cung slide -> giu highlight cu.
    segments_short_gap = _segments(2, gap=0.5, dur=2.0)
    plan = _plan_one_slide_two_bullets(segments_short_gap)
    timeline_short = presentation.build_timeline(plan, segments_short_gap, segments_short_gap[-1]["end"])
    keys_short = [k for k, _ in timeline_short]
    # cue0 (s0b0) phai duoc noi dai qua khoang lang ngan, khong chen s0base giua chung
    idx0 = keys_short.index("s0b0")
    assert keys_short[idx0 + 1] == "s0b1"

    # Gap dai (>=2.0s) -> chen base giua 2 highlight.
    segments_long_gap = _segments(2, gap=2.5, dur=2.0)
    plan2 = _plan_one_slide_two_bullets(segments_long_gap)
    timeline_long = presentation.build_timeline(plan2, segments_long_gap, segments_long_gap[-1]["end"])
    keys_long = [k for k, _ in timeline_long]
    idx_b0 = keys_long.index("s0b0")
    assert keys_long[idx_b0 + 1] == "s0base"


def test_timeline_merges_consecutive_duplicate_keys():
    segments = _segments(3, gap=0.05, dur=2.0)  # gap < GAP_ABSORB_SECONDS -> giu highlight
    plan = {
        "version": 1, "video_duration_ms": 0, "generated_by": "fallback",
        "slides": [{
            "title": "S", "start_ms": 0, "end_ms": 0,
            "bullets": [{"text": "b0", "cue_from": 0, "cue_to": 2}],  # ca 3 cue cung 1 bullet
        }],
    }
    timeline = presentation.build_timeline(plan, segments, segments[-1]["end"])
    keys = [k for k, _ in timeline]
    assert keys.count("s0b0") == 1, "cac doan lien tiep cung key phai duoc gop lam mot"


def test_timeline_empty_slides_returns_empty():
    segments = _segments(2)
    plan = {"version": 1, "video_duration_ms": 0, "generated_by": "fallback", "slides": []}
    assert presentation.build_timeline(plan, segments, 10.0) == []


# ─────────────────────────────────────────────────────────────────────────
# write_concat_file
# ─────────────────────────────────────────────────────────────────────────

def test_write_concat_file_format(tmp_path):
    timeline = [("s0base", 3.4801), ("s0b0", 5.12)]
    png_by_key = {
        "s0base": str(tmp_path / "f_aaa.png"),
        "s0b0": str(tmp_path / "f_bbb.png"),
    }
    concat_path = tmp_path / "timeline.ffconcat"
    presentation.write_concat_file(timeline, png_by_key, str(concat_path))

    lines = concat_path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "ffconcat version 1.0"
    assert lines[1] == "file 'f_aaa.png'"
    assert lines[2] == "duration 3.480"
    assert lines[3] == "file 'f_bbb.png'"
    assert lines[4] == "duration 5.120"
    # File cuoi lap lai KHONG kem duration, de giu frame chot.
    assert lines[5] == "file 'f_bbb.png'"
    assert len(lines) == 6


def test_write_concat_file_skips_missing_pngs(tmp_path):
    timeline = [("s0base", 1.0), ("missing_key", 2.0)]
    png_by_key = {"s0base": str(tmp_path / "f_aaa.png")}
    concat_path = tmp_path / "timeline.ffconcat"
    presentation.write_concat_file(timeline, png_by_key, str(concat_path))

    text = concat_path.read_text(encoding="utf-8")
    assert "missing_key" not in text
    assert "f_aaa.png" in text


# ─────────────────────────────────────────────────────────────────────────
# render_slide_html
# ─────────────────────────────────────────────────────────────────────────

def test_render_slide_html_escapes_bullet_text():
    slide = {"title": "Tieu de", "bullets": [{"text": "<script>alert(1)</script>"}]}
    out = presentation.render_slide_html(slide, active_bullet=None, slide_no=1, slide_total=1)
    assert "<script>alert(1)</script>" not in out
    assert "&lt;script&gt;" in out


def test_render_slide_html_marks_active_bullet():
    slide = {"title": "T", "bullets": [{"text": "b0"}, {"text": "b1"}]}
    out_active = presentation.render_slide_html(slide, active_bullet=1, slide_no=1, slide_total=1)
    out_none = presentation.render_slide_html(slide, active_bullet=None, slide_no=1, slide_total=1)

    assert "bullet active" in out_active
    assert "bullet active" not in out_none
