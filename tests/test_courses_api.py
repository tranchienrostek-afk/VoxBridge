from fastapi.testclient import TestClient

from app import course_batches, course_batch, routes_courses
from app.course_curriculum import CourseCurriculum, CurriculumItem
from app import main


client = TestClient(main.app)


def _fake_curriculum():
    return CourseCurriculum(
        course_id="7151685",
        items=[
            CurriculumItem(lecture_id="100", title="Intro", order=1, is_video=True, asset_type="Video"),
            CurriculumItem(lecture_id="101", title="Slides", order=2, is_video=False, asset_type="Article"),
            CurriculumItem(lecture_id="102", title="Setup", order=3, is_video=True, asset_type="Video"),
        ],
    )


def test_post_courses_requires_cookie_ref_or_upload(monkeypatch, tmp_path):
    response = client.post(
        "/api/courses",
        data={"course_url": "https://fpt.udemy.com/course/x/learn/lecture/1"},
    )
    assert response.status_code == 400
    assert "cookies" in response.json()["detail"].lower()


def test_post_courses_rejects_non_udemy_url(monkeypatch):
    response = client.post(
        "/api/courses",
        data={
            "course_url": "https://www.youtube.com/watch?v=abc",
            "cookie_ref": "whatever",
        },
    )
    assert response.status_code == 400
    assert "udemy" in response.json()["detail"].lower()


def test_post_courses_starts_background_batch_and_creates_state(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)

    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    main.cookie_refs.clear()
    main.cookie_refs["course-ref"] = {"path": str(cookie_file), "user_agent": "UA"}

    async def fake_fetch(*args, **kwargs):
        return _fake_curriculum()

    monkeypatch.setattr(routes_courses, "fetch_course_curriculum", fake_fetch)

    started = {"n": 0}

    async def noop_run_course_batch(*args, **kwargs):
        started["n"] += 1

    # routes_courses imports run_course_batch lazily inside the handler from
    # app.course_batch, so patch it at the source module.
    monkeypatch.setattr(course_batch, "run_course_batch", noop_run_course_batch)

    response = client.post(
        "/api/courses",
        data={
            "course_url": "https://fpt.udemy.com/course/claude-code-bootcamp/learn/lecture/1",
            "cookie_ref": "course-ref",
            "tts_engine": "vieneu",
            "content_mode": "education",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["course_id"] == "7151685"
    assert body["total_videos"] == 2  # only the 2 "Video" items, article excluded

    state = course_batches.load_course_batch(output_dir, "7151685")
    assert state is not None
    assert [l["lecture_id"] for l in state["lectures"]] == ["100", "102"]
    assert state["settings"]["translation_mode"] == "ai_auto"


def test_get_courses_lists_summary_counts(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)

    state = course_batches.new_course_batch_state(
        course_id="1", course_url="u", course_slug="x", source_host="h",
        cookie_ref=None,
        settings={"target_language": "vi", "tts_engine": "vieneu", "voice": "", "content_mode": "default", "translation_mode": "ai_auto"},
        lectures=[
            {"lecture_id": "1", "title": "A", "order": 1, "url": "u1", "status": "done", "sync_id": "ud_1_x", "error": None, "updated_at": None},
            {"lecture_id": "2", "title": "B", "order": 2, "url": "u2", "status": "pending", "sync_id": None, "error": None, "updated_at": None},
        ],
    )
    course_batches.save_course_batch(output_dir, state)

    response = client.get("/api/courses")
    assert response.status_code == 200
    courses = response.json()["courses"]
    assert len(courses) == 1
    assert courses[0]["total_videos"] == 2
    assert courses[0]["done"] == 1
    assert courses[0]["pending"] == 1


def test_get_course_detail_returns_per_lecture_status_and_audio_links(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)

    state = course_batches.new_course_batch_state(
        course_id="1", course_url="u", course_slug="x", source_host="h",
        cookie_ref=None,
        settings={"target_language": "vi", "tts_engine": "vieneu", "voice": "", "content_mode": "default", "translation_mode": "ai_auto"},
        lectures=[
            {"lecture_id": "1", "title": "A", "order": 1, "url": "u1", "status": "done", "sync_id": "ud_1_x", "error": None, "updated_at": None},
        ],
    )
    course_batches.save_course_batch(output_dir, state)

    response = client.get("/api/courses/1")
    assert response.status_code == 200
    body = response.json()
    assert body["lectures"][0]["audio_url"] == "/api/live-sync/ud_1_x/audio"
    assert body["lectures"][0]["manifest_url"] == "/api/live-sync/ud_1_x/manifest"


def test_get_course_detail_404_for_unknown_course(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    response = client.get("/api/courses/does-not-exist")
    assert response.status_code == 404


def test_resume_course_reports_409_if_already_running(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)

    state = course_batches.new_course_batch_state(
        course_id="1", course_url="u", course_slug="x", source_host="h",
        cookie_ref=None,
        settings={"target_language": "vi", "tts_engine": "vieneu", "voice": "", "content_mode": "default", "translation_mode": "ai_auto"},
        lectures=[{"lecture_id": "1", "title": "A", "order": 1, "url": "u1", "status": "pending", "sync_id": None, "error": None, "updated_at": None}],
    )
    course_batches.save_course_batch(output_dir, state)

    course_batch.running_course_batches.add("1")
    try:
        response = client.post("/api/courses/1/resume")
        assert response.status_code == 409
    finally:
        course_batch.running_course_batches.discard("1")


def test_resume_course_404_for_unknown_course(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    response = client.post("/api/courses/does-not-exist/resume")
    assert response.status_code == 404
