import io
import os
import zipfile

from fastapi.testclient import TestClient

from app import main, routes_linkedin_course
from app.linkedin_curriculum import (
    LinkedInCourseCurriculum,
    LinkedInCurriculumFetchError,
    LinkedInCurriculumItem,
)


client = TestClient(main.app)

_COURSE_LESSON_URL = (
    "https://www.linkedin.com/learning/agentic-ai-build-your-first-agentic-ai-system"
    "/from-baseline-to-autonomy-your-ongoing-agentic-ai-journey?resume=false"
)


def _fake_curriculum(n=3):
    return LinkedInCourseCurriculum(
        course_id="agentic-ai-build-your-first-agentic-ai-system",
        course_title="Agentic AI: Build Your First Agentic AI System",
        items=[
            LinkedInCurriculumItem(
                lecture_id=str(i), title=f"Bai hoc {i}", order=i,
                chapter="Introduction", url=f"https://www.linkedin.com/learning/x/lesson-{i}",
            )
            for i in range(1, n + 1)
        ],
    )


def test_rejects_non_linkedin_learning_url():
    response = client.post(
        "/api/linkedin-learning/subtitles-zip",
        data={"url": "https://www.youtube.com/watch?v=abc", "cookie_ref": "whatever"},
    )
    assert response.status_code == 400
    assert "linkedin learning" in response.json()["detail"].lower()


def test_400_when_no_cookies_available(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "COOKIES_DIR", str(tmp_path))
    main.cookie_refs.clear()
    monkeypatch.setattr(
        "app.cookie_registry.find_usable_cookies",
        lambda *a, **k: None,
    )
    response = client.post(
        "/api/linkedin-learning/subtitles-zip",
        data={"url": _COURSE_LESSON_URL},
    )
    assert response.status_code == 400
    assert "cookies linkedin" in response.json()["detail"].lower()


def test_400_for_invalid_cookie_ref(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "COOKIES_DIR", str(tmp_path))
    main.cookie_refs.clear()
    response = client.post(
        "/api/linkedin-learning/subtitles-zip",
        data={"url": _COURSE_LESSON_URL, "cookie_ref": "does-not-exist"},
    )
    assert response.status_code == 400
    assert "cookie ref" in response.json()["detail"].lower()


def test_502_when_curriculum_fetch_fails(monkeypatch, tmp_path):
    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    main.cookie_refs.clear()
    main.cookie_refs["li-ref"] = {"path": str(cookie_file), "user_agent": "UA"}

    async def fake_fetch(*a, **k):
        raise LinkedInCurriculumFetchError("khong liet ke duoc")

    monkeypatch.setattr(routes_linkedin_course, "fetch_linkedin_course_curriculum", fake_fetch)

    response = client.post(
        "/api/linkedin-learning/subtitles-zip",
        data={"url": _COURSE_LESSON_URL, "cookie_ref": "li-ref"},
    )
    assert response.status_code == 502


def test_404_when_curriculum_has_no_lectures(monkeypatch, tmp_path):
    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    main.cookie_refs.clear()
    main.cookie_refs["li-ref"] = {"path": str(cookie_file), "user_agent": "UA"}

    async def fake_fetch(*a, **k):
        return _fake_curriculum(n=0)

    monkeypatch.setattr(routes_linkedin_course, "fetch_linkedin_course_curriculum", fake_fetch)

    response = client.post(
        "/api/linkedin-learning/subtitles-zip",
        data={"url": _COURSE_LESSON_URL, "cookie_ref": "li-ref"},
    )
    assert response.status_code == 404


def test_zip_contains_one_subtitle_file_per_lecture_and_index(monkeypatch, tmp_path):
    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    main.cookie_refs.clear()
    main.cookie_refs["li-ref"] = {"path": str(cookie_file), "user_agent": "UA"}

    async def fake_fetch(*a, **k):
        return _fake_curriculum(n=3)

    async def fake_download_subtitles_only(*, url, output_dir, **kwargs):
        # Mo phong dung hanh vi that: ghi 1 file .srt vao output_dir, tra ve duong dan.
        idx = url.rsplit("-", 1)[-1]
        path = os.path.join(output_dir, f"lesson_{idx}.en.srt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"1\n00:00:00,000 --> 00:00:02,000\nHello lesson {idx}\n")
        return path

    monkeypatch.setattr(routes_linkedin_course, "fetch_linkedin_course_curriculum", fake_fetch)
    monkeypatch.setattr("app.downloader.download_subtitles_only", fake_download_subtitles_only)

    response = client.post(
        "/api/linkedin-learning/subtitles-zip",
        data={"url": _COURSE_LESSON_URL, "cookie_ref": "li-ref"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert "attachment" in response.headers["content-disposition"]
    assert ".zip" in response.headers["content-disposition"]

    zf = zipfile.ZipFile(io.BytesIO(response.content))
    names = zf.namelist()
    assert "_INDEX.txt" in names
    srt_names = [n for n in names if n.endswith(".srt")]
    assert len(srt_names) == 3
    assert all(n.startswith(("01 ", "02 ", "03 ")) for n in srt_names)

    index_text = zf.read("_INDEX.txt").decode("utf-8")
    assert "OK" in index_text
    assert "Bai hoc 1" in index_text


def test_zip_notes_error_for_a_lecture_without_failing_whole_request(monkeypatch, tmp_path):
    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    main.cookie_refs.clear()
    main.cookie_refs["li-ref"] = {"path": str(cookie_file), "user_agent": "UA"}

    async def fake_fetch(*a, **k):
        return _fake_curriculum(n=2)

    async def fake_download_subtitles_only(*, url, output_dir, **kwargs):
        if url.endswith("-1"):
            return None  # khong co phu de cho bai nay
        path = os.path.join(output_dir, "lesson.en.srt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("1\n00:00:00,000 --> 00:00:02,000\nHi\n")
        return path

    monkeypatch.setattr(routes_linkedin_course, "fetch_linkedin_course_curriculum", fake_fetch)
    monkeypatch.setattr("app.downloader.download_subtitles_only", fake_download_subtitles_only)

    response = client.post(
        "/api/linkedin-learning/subtitles-zip",
        data={"url": _COURSE_LESSON_URL, "cookie_ref": "li-ref"},
    )
    assert response.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(response.content))
    srt_names = [n for n in zf.namelist() if n.endswith(".srt")]
    assert len(srt_names) == 1  # chi bai 2 co sub, bai 1 bi bo qua

    index_text = zf.read("_INDEX.txt").decode("utf-8")
    assert "khong co phu de" in index_text
