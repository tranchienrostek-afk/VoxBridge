from app import linkedin_translate_batches as batches


def _lecture(lecture_id, order, global_start, global_end, status="pending"):
    return {
        "lecture_id": lecture_id,
        "title": f"Lecture {lecture_id}",
        "order": order,
        "chapter": "",
        "url": f"https://www.linkedin.com/learning/x/lesson-{lecture_id}",
        "global_start_index": global_start,
        "global_end_index": global_end,
        "segment_count": global_end - global_start + 1,
        "status": status,
        "sync_id": None,
        "error": None,
        "current_stage": None,
        "current_message": None,
        "updated_at": None,
        "translation_text": None,
    }


def _settings():
    return {
        "target_language": "vi",
        "tts_engine": "vieneu",
        "voice": "Ngọc Linh",
        "content_mode": "education",
        "translation_mode": "manual_batch",
        "quiz_enabled": True,
    }


def test_save_and_load_translate_batch_roundtrip(tmp_path):
    output_dir = str(tmp_path / "output")
    state = batches.new_translate_batch_state(
        course_id="agentic-ai", course_url="https://www.linkedin.com/learning/agentic-ai",
        course_title="Agentic AI", cookie_ref="ref1", settings=_settings(),
        lectures=[_lecture("1", 1, 1, 3), _lecture("2", 2, 4, 5)],
        total_segments=5,
    )
    batches.save_translate_batch(output_dir, state)

    loaded = batches.load_translate_batch(output_dir, "agentic-ai")
    assert loaded is not None
    assert loaded["course_id"] == "agentic-ai"
    assert len(loaded["lectures"]) == 2
    assert loaded["status"] == "pending"
    assert loaded["translation_status"] == "awaiting_paste"
    assert loaded["total_segments"] == 5


def test_load_translate_batch_returns_none_for_unknown_course(tmp_path):
    assert batches.load_translate_batch(str(tmp_path / "output"), "nope") is None


def test_set_lecture_status_updates_single_lecture_and_recomputes_course_status(tmp_path):
    output_dir = str(tmp_path / "output")
    state = batches.new_translate_batch_state(
        course_id="1", course_url="u", course_title="X", cookie_ref=None,
        settings=_settings(), lectures=[_lecture("100", 1, 1, 2), _lecture("101", 2, 3, 4)],
        total_segments=4,
    )
    batches.save_translate_batch(output_dir, state)

    updated = batches.set_lecture_status(output_dir, "1", "100", "done", sync_id="lil_100_abc")
    lec100 = next(l for l in updated["lectures"] if l["lecture_id"] == "100")
    lec101 = next(l for l in updated["lectures"] if l["lecture_id"] == "101")
    assert lec100["status"] == "done"
    assert lec100["sync_id"] == "lil_100_abc"
    assert lec101["status"] == "pending"
    assert updated["status"] == "running"

    batches.set_lecture_status(output_dir, "1", "101", "error", error="No captions")
    final = batches.load_translate_batch(output_dir, "1")
    assert final["status"] == "done"


def test_set_lecture_status_raises_for_unknown_lecture(tmp_path):
    output_dir = str(tmp_path / "output")
    state = batches.new_translate_batch_state(
        course_id="1", course_url="u", course_title="X", cookie_ref=None,
        settings=_settings(), lectures=[_lecture("100", 1, 1, 1)], total_segments=1,
    )
    batches.save_translate_batch(output_dir, state)
    try:
        batches.set_lecture_status(output_dir, "1", "does-not-exist", "done")
        assert False, "expected ValueError"
    except ValueError:
        pass


def test_index_summary_reflects_done_error_pending_counts(tmp_path):
    output_dir = str(tmp_path / "output")
    state = batches.new_translate_batch_state(
        course_id="1", course_url="u", course_title="X", cookie_ref=None,
        settings=_settings(),
        lectures=[
            _lecture("1", 1, 1, 1, "done"),
            _lecture("2", 2, 2, 2, "error"),
            _lecture("3", 3, 3, 3, "pending"),
        ],
        total_segments=3,
    )
    batches.save_translate_batch(output_dir, state)

    idx = batches.load_translate_batches_index(output_dir)
    summary = idx["1"]
    assert summary["total_videos"] == 3
    assert summary["done"] == 1
    assert summary["error"] == 1
    assert summary["pending"] == 1
    assert summary["total_segments"] == 3


def test_mark_lecture_running_sets_status_and_live_message(tmp_path):
    output_dir = str(tmp_path / "output")
    state = batches.new_translate_batch_state(
        course_id="1", course_url="u", course_title="X", cookie_ref=None,
        settings=_settings(), lectures=[_lecture("100", 1, 1, 1)], total_segments=1,
    )
    batches.save_translate_batch(output_dir, state)

    updated = batches.mark_lecture_running(output_dir, "1", "100")
    lec = updated["lectures"][0]
    assert lec["status"] == "running"
    assert lec["current_message"]
    assert updated["status"] == "running"


def test_set_lecture_progress_ignored_once_lecture_finished(tmp_path):
    output_dir = str(tmp_path / "output")
    state = batches.new_translate_batch_state(
        course_id="1", course_url="u", course_title="X", cookie_ref=None,
        settings=_settings(), lectures=[_lecture("100", 1, 1, 1)], total_segments=1,
    )
    batches.save_translate_batch(output_dir, state)
    batches.mark_lecture_running(output_dir, "1", "100")
    batches.set_lecture_status(output_dir, "1", "100", "done", sync_id="lil_100_abc")

    batches.set_lecture_progress(output_dir, "1", "100", "translating", "Dang dich...")

    state = batches.load_translate_batch(output_dir, "1")
    lec = state["lectures"][0]
    assert lec["status"] == "done"
    assert lec["current_message"] is None


def test_set_lecture_progress_persists_clamped_pct_and_clears_when_finished(tmp_path):
    output_dir = str(tmp_path / "output")
    state = batches.new_translate_batch_state(
        course_id="1", course_url="u", course_title="X", cookie_ref=None,
        settings=_settings(), lectures=[_lecture("100", 1, 1, 1)], total_segments=1,
    )
    batches.save_translate_batch(output_dir, state)
    assert batches.mark_lecture_running(output_dir, "1", "100")["lectures"][0]["current_progress"] == 0.0

    batches.set_lecture_progress(output_dir, "1", "100", "dubbing", "Dang long tieng...", 42)
    assert batches.load_translate_batch(output_dir, "1")["lectures"][0]["current_progress"] == 42.0
    # pct None (callback không gửi %) giữ giá trị cũ; pct vượt khung bị kẹp
    batches.set_lecture_progress(output_dir, "1", "100", "dubbing", "...")
    assert batches.load_translate_batch(output_dir, "1")["lectures"][0]["current_progress"] == 42.0
    batches.set_lecture_progress(output_dir, "1", "100", "dubbing", "...", 250)
    assert batches.load_translate_batch(output_dir, "1")["lectures"][0]["current_progress"] == 100.0

    batches.set_lecture_status(output_dir, "1", "100", "done", sync_id="lil_100_abc")
    assert batches.load_translate_batch(output_dir, "1")["lectures"][0]["current_progress"] is None


def test_set_lecture_translation_persists_local_numbered_text(tmp_path):
    output_dir = str(tmp_path / "output")
    state = batches.new_translate_batch_state(
        course_id="1", course_url="u", course_title="X", cookie_ref=None,
        settings=_settings(), lectures=[_lecture("100", 1, 5, 7)], total_segments=7,
    )
    batches.save_translate_batch(output_dir, state)

    local_text = "[1] Xin chao.\n[2] Cau hai.\n[3] Cau ba."
    updated = batches.set_lecture_translation(output_dir, "1", "100", local_text)
    lec = updated["lectures"][0]
    assert lec["translation_text"] == local_text

    reloaded = batches.load_translate_batch(output_dir, "1")
    assert reloaded["lectures"][0]["translation_text"] == local_text


def test_set_lecture_translation_raises_for_unknown_lecture(tmp_path):
    output_dir = str(tmp_path / "output")
    state = batches.new_translate_batch_state(
        course_id="1", course_url="u", course_title="X", cookie_ref=None,
        settings=_settings(), lectures=[_lecture("100", 1, 1, 1)], total_segments=1,
    )
    batches.save_translate_batch(output_dir, state)
    try:
        batches.set_lecture_translation(output_dir, "1", "nope", "[1] x")
        assert False, "expected ValueError"
    except ValueError:
        pass
