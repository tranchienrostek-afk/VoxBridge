from app import course_batches


def _lecture(lecture_id, order, status="pending"):
    return {
        "lecture_id": lecture_id,
        "title": f"Lecture {lecture_id}",
        "order": order,
        "url": f"https://fpt.udemy.com/course/x/learn/lecture/{lecture_id}",
        "status": status,
        "sync_id": None,
        "error": None,
        "updated_at": None,
    }


def _settings():
    return {
        "target_language": "vi",
        "tts_engine": "vieneu",
        "voice": "Ngọc Linh",
        "content_mode": "education",
        "translation_mode": "ai_auto",
    }


def test_save_and_load_course_batch_roundtrip(tmp_path):
    output_dir = str(tmp_path / "output")
    state = course_batches.new_course_batch_state(
        course_id="7151685",
        course_url="https://fpt.udemy.com/course/claude-code-bootcamp/learn/lecture/1",
        course_slug="claude-code-bootcamp",
        source_host="fpt.udemy.com",
        cookie_ref="ref1",
        settings=_settings(),
        lectures=[_lecture("100", 1), _lecture("101", 2)],
    )
    course_batches.save_course_batch(output_dir, state)

    loaded = course_batches.load_course_batch(output_dir, "7151685")
    assert loaded is not None
    assert loaded["course_id"] == "7151685"
    assert len(loaded["lectures"]) == 2
    assert loaded["status"] == "pending"


def test_load_course_batch_returns_none_for_unknown_course(tmp_path):
    assert course_batches.load_course_batch(str(tmp_path / "output"), "nope") is None


def test_set_lecture_status_updates_single_lecture_and_recomputes_course_status(tmp_path):
    output_dir = str(tmp_path / "output")
    state = course_batches.new_course_batch_state(
        course_id="1", course_url="https://fpt.udemy.com/course/x/learn/lecture/1",
        course_slug="x", source_host="fpt.udemy.com", cookie_ref=None,
        settings=_settings(), lectures=[_lecture("100", 1), _lecture("101", 2)],
    )
    course_batches.save_course_batch(output_dir, state)

    updated = course_batches.set_lecture_status(
        output_dir, "1", "100", "done", sync_id="ud_100_abc"
    )
    lec100 = next(l for l in updated["lectures"] if l["lecture_id"] == "100")
    lec101 = next(l for l in updated["lectures"] if l["lecture_id"] == "101")
    assert lec100["status"] == "done"
    assert lec100["sync_id"] == "ud_100_abc"
    assert lec101["status"] == "pending"
    assert updated["status"] == "running"  # one done, one still pending

    course_batches.set_lecture_status(output_dir, "1", "101", "error", error="DRM protected")
    final = course_batches.load_course_batch(output_dir, "1")
    assert final["status"] == "done"  # nothing pending left (done + error)


def test_set_lecture_status_raises_for_unknown_lecture(tmp_path):
    output_dir = str(tmp_path / "output")
    state = course_batches.new_course_batch_state(
        course_id="1", course_url="u", course_slug="x", source_host="h",
        cookie_ref=None, settings=_settings(), lectures=[_lecture("100", 1)],
    )
    course_batches.save_course_batch(output_dir, state)
    try:
        course_batches.set_lecture_status(output_dir, "1", "does-not-exist", "done")
        assert False, "expected ValueError"
    except ValueError:
        pass


def test_index_summary_reflects_done_error_pending_counts(tmp_path):
    output_dir = str(tmp_path / "output")
    state = course_batches.new_course_batch_state(
        course_id="1", course_url="u", course_slug="x", source_host="h",
        cookie_ref=None, settings=_settings(),
        lectures=[_lecture("1", 1, "done"), _lecture("2", 2, "error"), _lecture("3", 3, "pending")],
    )
    course_batches.save_course_batch(output_dir, state)

    idx = course_batches.load_course_batches_index(output_dir)
    summary = idx["1"]
    assert summary["total_videos"] == 3
    assert summary["done"] == 1
    assert summary["error"] == 1
    assert summary["pending"] == 1


def test_settings_fingerprint_is_stable_regardless_of_dict_key_order():
    a = course_batches.settings_fingerprint({"tts_engine": "vieneu", "voice": "X"})
    b = course_batches.settings_fingerprint({"voice": "X", "tts_engine": "vieneu"})
    assert a == b


def test_mark_lecture_running_sets_status_and_live_message(tmp_path):
    output_dir = str(tmp_path / "output")
    state = course_batches.new_course_batch_state(
        course_id="1", course_url="u", course_slug="x", source_host="h",
        cookie_ref=None, settings=_settings(), lectures=[_lecture("100", 1)],
    )
    course_batches.save_course_batch(output_dir, state)

    updated = course_batches.mark_lecture_running(output_dir, "1", "100")
    lec = updated["lectures"][0]
    assert lec["status"] == "running"
    assert lec["current_message"]
    assert updated["status"] == "running"


def test_set_lecture_progress_updates_message_while_running(tmp_path):
    output_dir = str(tmp_path / "output")
    state = course_batches.new_course_batch_state(
        course_id="1", course_url="u", course_slug="x", source_host="h",
        cookie_ref=None, settings=_settings(), lectures=[_lecture("100", 1)],
    )
    course_batches.save_course_batch(output_dir, state)
    course_batches.mark_lecture_running(output_dir, "1", "100")

    course_batches.set_lecture_progress(output_dir, "1", "100", "translating", "Dang dich...")

    state = course_batches.load_course_batch(output_dir, "1")
    lec = state["lectures"][0]
    assert lec["current_stage"] == "translating"
    assert lec["current_message"] == "Dang dich..."


def test_set_lecture_progress_ignored_once_lecture_finished(tmp_path):
    output_dir = str(tmp_path / "output")
    state = course_batches.new_course_batch_state(
        course_id="1", course_url="u", course_slug="x", source_host="h",
        cookie_ref=None, settings=_settings(), lectures=[_lecture("100", 1)],
    )
    course_batches.save_course_batch(output_dir, state)
    course_batches.mark_lecture_running(output_dir, "1", "100")
    course_batches.set_lecture_status(output_dir, "1", "100", "done", sync_id="ud_100_abc")

    # A stray late progress callback after completion must not resurrect stale text.
    course_batches.set_lecture_progress(output_dir, "1", "100", "translating", "Dang dich...")

    state = course_batches.load_course_batch(output_dir, "1")
    lec = state["lectures"][0]
    assert lec["status"] == "done"
    assert lec["current_message"] is None


def test_set_lecture_status_done_clears_progress_fields(tmp_path):
    output_dir = str(tmp_path / "output")
    state = course_batches.new_course_batch_state(
        course_id="1", course_url="u", course_slug="x", source_host="h",
        cookie_ref=None, settings=_settings(), lectures=[_lecture("100", 1)],
    )
    course_batches.save_course_batch(output_dir, state)
    course_batches.mark_lecture_running(output_dir, "1", "100")
    course_batches.set_lecture_progress(output_dir, "1", "100", "translating", "Dang dich...")

    course_batches.set_lecture_status(output_dir, "1", "100", "done", sync_id="ud_100_abc")

    state = course_batches.load_course_batch(output_dir, "1")
    lec = state["lectures"][0]
    assert lec["current_stage"] is None
    assert lec["current_message"] is None


def test_summary_exposes_current_lecture_while_running(tmp_path):
    output_dir = str(tmp_path / "output")
    state = course_batches.new_course_batch_state(
        course_id="1", course_url="u", course_slug="x", source_host="h",
        cookie_ref=None, settings=_settings(),
        lectures=[_lecture("100", 1, "done"), _lecture("101", 2)],
    )
    course_batches.save_course_batch(output_dir, state)
    course_batches.mark_lecture_running(output_dir, "1", "101")
    course_batches.set_lecture_progress(output_dir, "1", "101", "translating", "Dang dich...")

    idx = course_batches.load_course_batches_index(output_dir)
    summary = idx["1"]
    assert summary["current_lecture_id"] == "101"
    assert summary["current_message"] == "Dang dich..."
    assert summary["status"] == "running"


def test_merge_new_lectures_preserves_existing_status_and_appends_new(tmp_path):
    output_dir = str(tmp_path / "output")
    state = course_batches.new_course_batch_state(
        course_id="1", course_url="u", course_slug="x", source_host="h",
        cookie_ref=None, settings=_settings(),
        lectures=[_lecture("1", 1, "done"), _lecture("2", 2, "pending")],
    )
    merged = course_batches.merge_new_lectures(
        state, [_lecture("1", 1, "pending"), _lecture("2", 2, "pending"), _lecture("3", 3, "pending")]
    )
    by_id = {l["lecture_id"]: l for l in merged["lectures"]}
    assert by_id["1"]["status"] == "done"  # untouched, not reset to pending
    assert by_id["2"]["status"] == "pending"
    assert by_id["3"]["status"] == "pending"  # newly appended
    assert len(merged["lectures"]) == 3
