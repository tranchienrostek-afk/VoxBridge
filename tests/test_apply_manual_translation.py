"""Direct unit tests of app.dub_helpers.apply_manual_translation — the
extracted core of app/main.py::submit_translation, callable without an HTTP
Request or TestClient so a non-HTTP caller (the LinkedIn whole-course
translate-batch orchestrator) can drive it programmatically. See
tests/test_main_live_sync.py's test_submit_translation_* for the equivalent
HTTP-level regression coverage — those must keep passing unchanged since
submit_translation is now a thin wrapper around this function.
"""
import asyncio

from app import dub_helpers, main


def _make_translation_job(job_id, segments_en, segments_prepack=None):
    job = main.Job(job_id, "https://www.youtube.com/watch?v=abc123XYZ", source="youtube", output_mode="live_sync")
    job.status = "awaiting_translation"
    job.transcript_en = segments_en
    job.segments_prepack = segments_prepack or segments_en
    job._resume_event = asyncio.Event()
    return job


def test_rejects_job_not_awaiting_translation():
    job = _make_translation_job("j1", [{"idx": 1, "text": "Hi."}])
    job.status = "translating"
    result = dub_helpers.apply_manual_translation(job, "[1] Chao.")
    assert result["ok"] is False
    assert result["http_status"] == 400
    assert "awaiting translation" in result["error"]


def test_rejects_empty_translation_text():
    job = _make_translation_job("j2", [{"idx": 1, "text": "Hi."}])
    result = dub_helpers.apply_manual_translation(job, "   ")
    assert result["ok"] is False
    assert result["http_status"] == 400


def test_rejects_text_with_no_numbered_lines():
    job = _make_translation_job("j3", [{"idx": 1, "text": "Hi."}])
    result = dub_helpers.apply_manual_translation(job, "khong co dinh dang [n] nao ca")
    assert result["ok"] is False
    assert "[n]" in result["error"]


def test_accepts_packed_numbering_and_sets_transcript_vi_and_resume_event():
    segments_en = [{"idx": 1, "text": "Hello there, welcome."}]
    job = _make_translation_job("j4", segments_en)

    result = dub_helpers.apply_manual_translation(job, "[1] Xin chao, chao mung.")

    assert result["ok"] is True
    assert result["used_prepack_numbering"] is False
    assert result["total"] == 1
    assert result["missing"] == 0
    assert job.transcript_vi == ["Xin chao, chao mung."]
    assert job._resume_event.is_set()


def test_accepts_prepack_numbering_and_joins_via_packed_from():
    segments_prepack = [
        {"text": "Hello there,"},
        {"text": "welcome to the show."},
        {"text": "Let's get started."},
    ]
    segments_en = [
        {"idx": 1, "text": "Hello there, welcome to the show.", "packed_from": [0, 1]},
        {"idx": 2, "text": "Let's get started.", "packed_from": [2]},
    ]
    job = _make_translation_job("j5", segments_en, segments_prepack)

    text = "[1] Xin chao,\n[2] chao mung den voi chuong trinh.\n[3] Bat dau nao."
    result = dub_helpers.apply_manual_translation(job, text)

    assert result["ok"] is True
    assert result["used_prepack_numbering"] is True
    assert result["total"] == 2
    assert job.transcript_vi == [
        "Xin chao, chao mung den voi chuong trinh.",
        "Bat dau nao.",
    ]


def test_few_extra_lines_beyond_packed_count_keep_packed_numbering():
    """Regression (job 7713cbd1, 2026-11-03): export had 638 packed cues over
    1495 original captions; the pasted translation had 641 lines (3 extra,
    e.g. an AI that split a line). The old rule "max line > packed count =>
    prepack numbering" flipped to 1495-line numbering, mapped the 641 packed
    translations onto the WRONG original captions and Google-filled 854
    lines. A paste whose size is close to the packed count is packed."""
    packed_count, prepack_count = 638, 1495
    segments_prepack = [{"text": f"Caption {j}."} for j in range(prepack_count)]
    segments_en = [
        {"idx": i + 1, "text": f"Cue {i}.", "packed_from": [i]} for i in range(packed_count)
    ]
    job = _make_translation_job("j8", segments_en, segments_prepack)
    text = "\n".join(f"[{n}] Cau {n}." for n in range(1, 642))

    result = dub_helpers.apply_manual_translation(job, text)

    assert result["ok"] is True
    assert result["used_prepack_numbering"] is False
    assert result["missing"] == 0
    assert job.transcript_vi[0] == "Cau 1."
    assert job.transcript_vi[-1] == "Cau 638."
    assert len(job.transcript_vi) == packed_count


def test_missing_lines_defer_fill_and_still_set_resume_event():
    segments_en = [{"idx": i + 1, "text": f"Sentence {i}."} for i in range(5)]
    job = _make_translation_job("j6", segments_en)

    result = dub_helpers.apply_manual_translation(job, "[1] Cau mot.")

    assert result["ok"] is True
    assert result["missing"] == 4
    assert result["fallback_pending"] == 4
    assert job._resume_event.is_set()
    assert job._pending_translation_fill is not None
    assert job._pending_translation_fill["missing"] == [2, 3, 4, 5]


def test_never_raises_returns_error_dict_instead():
    """The whole point of the extraction: a non-HTTP caller can't catch
    HTTPException meaningfully — this function must always return a plain
    dict, never raise, even for every rejection path above."""
    job = _make_translation_job("j7", [{"idx": 1, "text": "Hi."}])
    job.status = "queued"
    for bad_text in ("", "   ", "no brackets here"):
        result = dub_helpers.apply_manual_translation(job, bad_text)
        assert isinstance(result, dict)
        assert result["ok"] is False
