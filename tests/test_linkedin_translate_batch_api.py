from fastapi.testclient import TestClient

from app import linkedin_translate_batch, linkedin_translate_batches as batches, main, routes_linkedin_translate
from app.linkedin_curriculum import LinkedInCourseCurriculum, LinkedInCurriculumFetchError, LinkedInCurriculumItem


client = TestClient(main.app)

_COURSE_LESSON_URL = (
    "https://www.linkedin.com/learning/agentic-ai-build-your-first-agentic-ai-system"
    "/from-baseline-to-autonomy-your-ongoing-agentic-ai-journey?resume=false"
)


def _fake_curriculum(n=2):
    return LinkedInCourseCurriculum(
        course_id="agentic-ai", course_title="Agentic AI Course",
        items=[
            LinkedInCurriculumItem(
                lecture_id=str(i), title=f"Bai hoc {i}", order=i,
                chapter="Introduction", url=f"https://www.linkedin.com/learning/x/lesson-{i}",
            )
            for i in range(1, n + 1)
        ],
    )


def _seed_cookie_ref(tmp_path):
    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    main.cookie_refs.clear()
    main.cookie_refs["li-ref"] = {"path": str(cookie_file), "user_agent": "UA"}


def _fake_segments(n):
    # >= 6 tu/cau de khong bi merge_short_segments gop lai, VA khoang cach
    # > 900ms de khong bi pack_segments gop lai (ca hai chay THAT, khong
    # mock, ben trong _segment_one_lecture — dung thiet ke, khong phai loi).
    return [
        {"start": float(i) * 5.0, "end": float(i) * 5.0 + 3.5,
         "text": f"This is sentence number {i} for testing purposes here."}
        for i in range(n)
    ]


# ─────────────────────────────────────────────────────────────────────────
# POST /api/linkedin-learning/translate-batch/export
# ─────────────────────────────────────────────────────────────────────────

def test_export_rejects_non_linkedin_learning_url(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    response = client.post(
        "/api/linkedin-learning/translate-batch/export",
        data={"url": "https://www.youtube.com/watch?v=abc", "cookie_ref": "whatever"},
    )
    assert response.status_code == 400


def test_export_502_when_curriculum_fetch_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    _seed_cookie_ref(tmp_path)

    async def fake_fetch(*a, **k):
        raise LinkedInCurriculumFetchError("khong liet ke duoc")

    monkeypatch.setattr(routes_linkedin_translate, "fetch_linkedin_course_curriculum", fake_fetch)

    response = client.post(
        "/api/linkedin-learning/translate-batch/export",
        data={"url": _COURSE_LESSON_URL, "cookie_ref": "li-ref"},
    )
    assert response.status_code == 502


def test_export_builds_combined_transcript_with_continuous_numbering_and_markers(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    _seed_cookie_ref(tmp_path)

    async def fake_fetch(*a, **k):
        return _fake_curriculum(n=2)

    async def fake_download_subtitles_only(*, url, output_dir, **kwargs):
        return f"{output_dir}/fake.srt"  # đường dẫn giả — parse_subtitle_file bị mock riêng

    def fake_parse_subtitle_file(path):
        # Bài 1 có 2 câu, bài 2 có 1 câu -> tổng 3, đánh số liên tục [1]-[3].
        return _fake_segments(2) if "fake.srt" in path else []

    monkeypatch.setattr(routes_linkedin_translate, "fetch_linkedin_course_curriculum", fake_fetch)
    monkeypatch.setattr("app.downloader.download_subtitles_only", fake_download_subtitles_only)
    monkeypatch.setattr("app.dub_helpers.parse_subtitle_file", fake_parse_subtitle_file)

    response = client.post(
        "/api/linkedin-learning/translate-batch/export",
        data={"url": _COURSE_LESSON_URL, "cookie_ref": "li-ref", "tts_engine": "vieneu", "content_mode": "education"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["course_id"] == "agentic-ai"
    assert body["total_lectures"] == 2
    assert body["total_segments"] == 4  # 2 segments moi bai x 2 bai (fake_parse tra ve 2 luon)

    text = body["export_text"]
    assert "<<< BÀI 1/2:" in text
    assert "<<< BÀI 2/2:" in text
    assert "[1] This is sentence number 0" in text
    assert "[4] This is sentence number 1" in text  # danh so LIEN TUC qua ca 2 bai, khong reset

    state = batches.load_translate_batch(output_dir, "agentic-ai")
    assert state is not None
    assert state["lectures"][0]["global_start_index"] == 1
    assert state["lectures"][0]["global_end_index"] == 2
    assert state["lectures"][1]["global_start_index"] == 3
    assert state["lectures"][1]["global_end_index"] == 4
    assert state["settings"]["translation_mode"] == "manual_batch"


def test_export_404_when_no_lecture_has_subtitles(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    _seed_cookie_ref(tmp_path)

    async def fake_fetch(*a, **k):
        return _fake_curriculum(n=1)

    async def fake_download_subtitles_only(*, url, output_dir, **kwargs):
        return None

    monkeypatch.setattr(routes_linkedin_translate, "fetch_linkedin_course_curriculum", fake_fetch)
    monkeypatch.setattr("app.downloader.download_subtitles_only", fake_download_subtitles_only)

    response = client.post(
        "/api/linkedin-learning/translate-batch/export",
        data={"url": _COURSE_LESSON_URL, "cookie_ref": "li-ref"},
    )
    assert response.status_code == 404


# ─────────────────────────────────────────────────────────────────────────
# GET list/detail
# ─────────────────────────────────────────────────────────────────────────

def _seed_state(output_dir, course_id="1", lectures=None):
    lectures = lectures if lectures is not None else [
        {
            "lecture_id": "1", "title": "A", "order": 1, "chapter": "", "url": "u1",
            "global_start_index": 1, "global_end_index": 2, "segment_count": 2,
            "status": "done", "sync_id": "lil_1_x", "error": None,
            "current_stage": None, "current_message": None, "updated_at": None,
            "translation_text": None,
        },
    ]
    state = batches.new_translate_batch_state(
        course_id=course_id, course_url="u", course_title="X",
        cookie_ref=None,
        settings={"target_language": "vi", "tts_engine": "vieneu", "voice": "", "content_mode": "default",
                  "translation_mode": "manual_batch", "quiz_enabled": True},
        lectures=lectures, total_segments=sum(l["segment_count"] for l in lectures),
    )
    batches.save_translate_batch(output_dir, state)
    return state


def test_list_translate_batches(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    _seed_state(output_dir)

    response = client.get("/api/linkedin-learning/translate-batch")
    assert response.status_code == 200
    courses = response.json()["courses"]
    assert len(courses) == 1
    assert courses[0]["course_id"] == "1"


def test_get_translate_batch_detail_returns_audio_links(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    _seed_state(output_dir)

    response = client.get("/api/linkedin-learning/translate-batch/1")
    assert response.status_code == 200
    body = response.json()
    assert body["lectures"][0]["audio_url"] == "/api/live-sync/lil_1_x/audio"


def test_get_translate_batch_detail_404_for_unknown_course(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    response = client.get("/api/linkedin-learning/translate-batch/nope")
    assert response.status_code == 404


# ─────────────────────────────────────────────────────────────────────────
# GET .../lookup — lets the frontend find an already-exported batch again
# after a page reload (or a different lesson URL from the same course)
# without forcing the user through export a second time.
# ─────────────────────────────────────────────────────────────────────────

def test_lookup_finds_existing_batch_from_a_different_lesson_url_in_same_course(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    _seed_state(output_dir, course_id="agentic-ai", lectures=[
        {"lecture_id": "1", "title": "A", "order": 1, "chapter": "", "url": "u1",
         "global_start_index": 1, "global_end_index": 2, "segment_count": 2,
         "status": "pending", "sync_id": None, "error": None,
         "current_stage": None, "current_message": None, "updated_at": None, "translation_text": None},
    ])
    state = batches.load_translate_batch(output_dir, "agentic-ai")
    state["course_url"] = _COURSE_LESSON_URL
    batches.save_translate_batch(output_dir, state)

    other_lesson_in_same_course = (
        "https://www.linkedin.com/learning/agentic-ai-build-your-first-agentic-ai-system"
        "/a-totally-different-lesson-slug?u=999"
    )
    response = client.get(
        "/api/linkedin-learning/translate-batch/lookup",
        params={"url": other_lesson_in_same_course},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["course_id"] == "agentic-ai"
    assert body["translation_status"] == "awaiting_paste"


def test_lookup_404_when_no_batch_exported_for_that_course(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    _seed_state(output_dir, course_id="agentic-ai")
    state = batches.load_translate_batch(output_dir, "agentic-ai")
    state["course_url"] = _COURSE_LESSON_URL
    batches.save_translate_batch(output_dir, state)

    unrelated_course_url = "https://www.linkedin.com/learning/some-other-course/lesson-1"
    response = client.get(
        "/api/linkedin-learning/translate-batch/lookup",
        params={"url": unrelated_course_url},
    )
    assert response.status_code == 404


def test_lookup_404_for_non_linkedin_learning_url(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    response = client.get(
        "/api/linkedin-learning/translate-batch/lookup",
        params={"url": "https://www.youtube.com/watch?v=abc"},
    )
    assert response.status_code == 404


# ─────────────────────────────────────────────────────────────────────────
# POST .../import
# ─────────────────────────────────────────────────────────────────────────

def test_import_404_for_unknown_course(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    response = client.post(
        "/api/linkedin-learning/translate-batch/nope/import",
        json={"translation": "[1] xin chao"},
    )
    assert response.status_code == 404


def test_import_400_for_empty_translation(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    _seed_state(output_dir, lectures=[
        {"lecture_id": "1", "title": "A", "order": 1, "chapter": "", "url": "u1",
         "global_start_index": 1, "global_end_index": 1, "segment_count": 1,
         "status": "pending", "sync_id": None, "error": None,
         "current_stage": None, "current_message": None, "updated_at": None, "translation_text": None},
    ])
    response = client.post("/api/linkedin-learning/translate-batch/1/import", json={"translation": "   "})
    assert response.status_code == 400


def test_import_422_when_lecture_missing_too_many_lines(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    _seed_state(output_dir, lectures=[
        {"lecture_id": "1", "title": "A", "order": 1, "chapter": "", "url": "u1",
         "global_start_index": 1, "global_end_index": 10, "segment_count": 10,
         "status": "pending", "sync_id": None, "error": None,
         "current_stage": None, "current_message": None, "updated_at": None, "translation_text": None},
    ])
    # Chi cung cap 2/10 dong -> thieu 80%, vuot han muc cung 20%.
    response = client.post(
        "/api/linkedin-learning/translate-batch/1/import",
        json={"translation": "[1] mot\n[2] hai"},
    )
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["lectures"][0]["missing"] == 8


def test_import_success_slices_per_lecture_and_starts_batch(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    _seed_state(output_dir, lectures=[
        {"lecture_id": "1", "title": "A", "order": 1, "chapter": "", "url": "u1",
         "global_start_index": 1, "global_end_index": 2, "segment_count": 2,
         "status": "pending", "sync_id": None, "error": None,
         "current_stage": None, "current_message": None, "updated_at": None, "translation_text": None},
        {"lecture_id": "2", "title": "B", "order": 2, "chapter": "", "url": "u2",
         "global_start_index": 3, "global_end_index": 3, "segment_count": 1,
         "status": "pending", "sync_id": None, "error": None,
         "current_stage": None, "current_message": None, "updated_at": None, "translation_text": None},
    ])

    started = {"n": 0}

    async def noop_run(*args, **kwargs):
        started["n"] += 1

    monkeypatch.setattr(linkedin_translate_batch, "run_lecture_translate_batch", noop_run)

    translation = "[1] Xin chao mot.\n[2] Xin chao hai.\n[3] Tam biet."
    response = client.post(
        "/api/linkedin-learning/translate-batch/1/import",
        json={"translation": translation},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "started"

    state = batches.load_translate_batch(output_dir, "1")
    assert state["translation_status"] == "imported"
    by_id = {l["lecture_id"]: l for l in state["lectures"]}
    assert by_id["1"]["translation_text"] == "[1] Xin chao mot.\n[2] Xin chao hai."
    assert by_id["2"]["translation_text"] == "[1] Tam biet."


# ─────────────────────────────────────────────────────────────────────────
# POST .../resume, .../cancel
# ─────────────────────────────────────────────────────────────────────────

def test_resume_translate_batch_404_for_unknown_course(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    response = client.post("/api/linkedin-learning/translate-batch/nope/resume")
    assert response.status_code == 404


def test_resume_translate_batch_409_if_already_running(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    _seed_state(output_dir)

    linkedin_translate_batch.running_translate_batches.add("1")
    try:
        response = client.post("/api/linkedin-learning/translate-batch/1/resume")
        assert response.status_code == 409
    finally:
        linkedin_translate_batch.running_translate_batches.discard("1")


def test_cancel_translate_batch_inactive_when_nothing_running(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    response = client.post("/api/linkedin-learning/translate-batch/no-such-course/cancel")
    assert response.status_code == 200
    assert response.json()["status"] == "inactive"
