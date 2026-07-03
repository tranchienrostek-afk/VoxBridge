import json

import pytest

from app import course_curriculum


def _course_url():
    return "https://fpt.udemy.com/course/claude-code-bootcamp/learn/lecture/55907463"


def test_build_lecture_url_reconstructs_standard_udemy_lecture_url():
    url = course_curriculum.build_lecture_url(_course_url(), "999")
    assert url == "https://fpt.udemy.com/course/claude-code-bootcamp/learn/lecture/999"


def test_build_lecture_url_raises_on_unrecognized_url():
    with pytest.raises(course_curriculum.CurriculumFetchError):
        course_curriculum.build_lecture_url("https://example.com/not-a-course", "1")


def _mock_page(results, next_url=None):
    return json.dumps({"count": len(results), "next": next_url, "results": results}).encode("utf-8")


def test_filters_only_video_lectures_by_asset_type(monkeypatch):
    results = [
        {"_class": "chapter", "id": 1, "title": "Section 1"},
        {"_class": "lecture", "id": 100, "title": "Intro", "asset": {"asset_type": "Video"}},
        {"_class": "lecture", "id": 101, "title": "Slides", "asset": {"asset_type": "Article"}},
        {"_class": "quiz", "id": 102, "title": "Quiz 1"},
        {"_class": "practice", "id": 103, "title": "Practice 1"},
        {"_class": "lecture", "id": 104, "title": "Demo", "asset": {"asset_type": "Video"}},
    ]

    monkeypatch.setattr(course_curriculum, "extract_course_id_from_html", lambda html: "12345")
    monkeypatch.setattr(
        course_curriculum,
        "open_with_cookies",
        lambda url, cookies_file, user_agent, referer=None: (
            b"<html></html>" if "api-2.0" not in url else _mock_page(results)
        ),
    )

    curriculum = course_curriculum._fetch_course_curriculum_sync(_course_url(), None, None)

    assert curriculum.course_id == "12345"
    # Only "lecture" _class items are returned at all (chapters/quiz/practice excluded).
    assert [i.lecture_id for i in curriculum.items] == ["100", "101", "104"]
    video_ids = [i.lecture_id for i in curriculum.items if i.is_video]
    assert video_ids == ["100", "104"]


def test_skips_chapters_quizzes_practice_entirely(monkeypatch):
    results = [
        {"_class": "chapter", "id": 1, "title": "Section 1"},
        {"_class": "quiz", "id": 2, "title": "Quiz"},
        {"_class": "practice", "id": 3, "title": "Practice"},
    ]
    monkeypatch.setattr(course_curriculum, "extract_course_id_from_html", lambda html: "12345")
    monkeypatch.setattr(
        course_curriculum,
        "open_with_cookies",
        lambda url, cookies_file, user_agent, referer=None: (
            b"<html></html>" if "api-2.0" not in url else _mock_page(results)
        ),
    )

    curriculum = course_curriculum._fetch_course_curriculum_sync(_course_url(), None, None)
    assert curriculum.items == []


def test_raises_curriculum_fetch_error_on_missing_results(monkeypatch):
    monkeypatch.setattr(course_curriculum, "extract_course_id_from_html", lambda html: "12345")
    monkeypatch.setattr(
        course_curriculum,
        "open_with_cookies",
        lambda url, cookies_file, user_agent, referer=None: (
            b"<html></html>" if "api-2.0" not in url else json.dumps({"unexpected": "shape"}).encode()
        ),
    )

    with pytest.raises(course_curriculum.CurriculumFetchError):
        course_curriculum._fetch_course_curriculum_sync(_course_url(), None, None)


def test_raises_curriculum_fetch_error_when_course_id_not_found(monkeypatch):
    monkeypatch.setattr(course_curriculum, "extract_course_id_from_html", lambda html: None)
    monkeypatch.setattr(
        course_curriculum,
        "open_with_cookies",
        lambda url, cookies_file, user_agent, referer=None: b"<html></html>",
    )

    with pytest.raises(course_curriculum.CurriculumFetchError):
        course_curriculum._fetch_course_curriculum_sync(_course_url(), None, None)


def test_pagination_follows_next_until_none(monkeypatch):
    page1_results = [{"_class": "lecture", "id": 1, "title": "A", "asset": {"asset_type": "Video"}}]
    page2_results = [{"_class": "lecture", "id": 2, "title": "B", "asset": {"asset_type": "Video"}}]

    calls = {"n": 0}

    def fake_open(url, cookies_file, user_agent, referer=None):
        if "api-2.0" not in url:
            return b"<html></html>"
        calls["n"] += 1
        if calls["n"] == 1:
            return _mock_page(page1_results, next_url="https://fpt.udemy.com/api-2.0/page2")
        return _mock_page(page2_results, next_url=None)

    monkeypatch.setattr(course_curriculum, "extract_course_id_from_html", lambda html: "12345")
    monkeypatch.setattr(course_curriculum, "open_with_cookies", fake_open)

    curriculum = course_curriculum._fetch_course_curriculum_sync(_course_url(), None, None)
    assert [i.lecture_id for i in curriculum.items] == ["1", "2"]
    assert calls["n"] == 2
