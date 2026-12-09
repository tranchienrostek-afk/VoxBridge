"""Kế hoạch camera video bài giảng sketchnote (app/sketchnote_plan.py, pure)."""
import math

from app import sketchnote_plan as sp

OUT_W = 1920


def _stage():
    return sp.make_stage(1536, 1024)


def test_stage_is_16_9_integer_and_centers_image():
    stage = _stage()
    assert stage.width == round(1024 * 16 / 9) and stage.height == 1024
    assert stage.width == int(stage.width) and stage.img_y == 0
    assert stage.img_x == round((stage.width - 1536) / 2)


def test_normalize_plan_makes_shots_contiguous_and_fixes_bad_input():
    plan = {"title": " Bài 1 ", "shots": [
        {"start": 5, "end": 20, "focus": [0.1, 0.1, 0.4, 0.5], "label": "1 · Ý một"},
        {"start": 25, "end": 26, "focus": [0.5, 0.5, 0.9, 0.9]},          # ngắn -> gộp
        {"start": 26, "end": 70, "focus": [0.9, 0.9, 0.2, 0.2]},          # ngược -> overview
        {"start": "x", "end": 3},                                          # hỏng -> bỏ
    ]}

    out, warnings = sp.normalize_plan(plan, duration=60)

    shots = out["shots"]
    assert shots[0]["start"] == 0 and shots[-1]["end"] == 60
    assert all(a["end"] == b["start"] for a, b in zip(shots, shots[1:]))
    assert all(s["end"] - s["start"] >= sp.MIN_SHOT_S for s in shots)
    assert shots[-1]["focus"] == sp.OVERVIEW and out["title"] == "Bài 1"
    assert len(warnings) >= 3


def test_normalize_plan_without_shots_falls_back_to_one_overview():
    out, warnings = sp.normalize_plan(None, duration=12)
    assert out["shots"] == [{"start": 0.0, "end": 12, "focus": sp.OVERVIEW, "label": None}]
    assert warnings


def test_focus_cam_contains_focus_respects_zoom_cap_and_stays_inside_image():
    stage = _stage()
    tiny = sp.focus_to_cam(stage, [0.0, 0.0, 0.05, 0.05], OUT_W)
    assert math.isclose(tiny.w, sp.min_cam_width(OUT_W))     # không phóng quá 2.6 lần
    x0, y0, x1, y1 = tiny.box()
    assert x0 >= stage.img_x - 1e-6 and y0 >= stage.img_y - 1e-6   # không lộ nền mờ ở góc

    cam = sp.focus_to_cam(stage, [0.4, 0.3, 0.7, 0.6], OUT_W, reserve=0.12)
    bx0, by0, bx1, by1 = cam.box()
    fx0, fx1 = stage.img_x + 0.4 * 1536, stage.img_x + 0.7 * 1536
    fy0, fy1 = 0.3 * 1024, 0.6 * 1024
    assert bx0 <= fx0 and bx1 >= fx1 and by0 <= fy0
    # Đáy khung chừa chỗ cho phụ đề: vùng ý kết thúc trước 88% chiều cao khung.
    assert fy1 <= by0 + 0.88 * cam.h + 1e-6


def test_camera_moves_smoothly_and_lands_on_each_shot():
    stage = _stage()
    plan, _ = sp.normalize_plan({"shots": [
        {"start": 0, "end": 8, "focus": "overview"},
        {"start": 8, "end": 30, "focus": [0.02, 0.15, 0.33, 0.55]},
        {"start": 30, "end": 60, "focus": [0.66, 0.57, 0.98, 0.96]},
    ]}, duration=60)
    shots = sp.build_shots(plan, stage, OUT_W)
    min_w = sp.min_cam_width(OUT_W)
    prev = None
    for f in range(60 * 25):
        cam = sp.camera_at(stage, shots, f / 25, min_w)
        x0, y0, x1, y1 = cam.box()
        assert x0 >= -1e-6 and y0 >= -1e-6 and x1 <= stage.width + 1e-6 and y1 <= stage.height + 1e-6
        if prev is not None:   # không có bước nhảy giữa hai khung liền nhau
            assert abs(cam.cx - prev.cx) < 0.05 * stage.width
            assert abs(cam.w - prev.w) < 0.05 * stage.width
        prev = cam
    landed = sp.camera_at(stage, shots, 8 + shots[1].move_s, min_w)
    assert math.isclose(landed.cx, shots[1].cam.cx, rel_tol=1e-6)
    assert math.isclose(landed.w, shots[1].cam.w, rel_tol=1e-6)


def test_auto_plan_tours_grid_in_reading_order_and_covers_duration():
    plan = sp.auto_plan(240, 1536, 1024, title="T")
    out, warnings = sp.normalize_plan(plan, 240)
    shots = out["shots"]
    assert not warnings
    assert shots[0]["focus"] == sp.OVERVIEW and shots[-1]["focus"] == sp.OVERVIEW
    cells = [s["focus"] for s in shots[1:-1]]
    assert len(cells) == 6
    assert cells[0][0] < cells[1][0] < cells[2][0] and cells[3][1] > cells[0][1]


def test_paginate_cue_splits_long_text_by_characters():
    wrap = lambda text: [text[i:i + 10] for i in range(0, len(text), 10)]
    pages = sp.paginate_cue("a" * 30 + "b" * 10, 0.0, 8.0, wrap, max_lines=2)
    assert [len(p[2]) for p in pages] == [2, 2]
    assert pages[0][0] == 0.0 and math.isclose(pages[-1][1], 8.0)
    assert math.isclose(pages[0][1], 4.0)
