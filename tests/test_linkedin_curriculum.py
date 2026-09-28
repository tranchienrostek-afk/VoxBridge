import json
import subprocess

import pytest

from app import linkedin_curriculum


def _course_lesson_url():
    return (
        "https://www.linkedin.com/learning/agentic-ai-build-your-first-agentic-ai-system"
        "/from-baseline-to-autonomy-your-ongoing-agentic-ai-journey?resume=false&u=556470434"
    )


def test_course_url_from_lesson_url_strips_lesson_slug_and_query():
    url = linkedin_curriculum.course_url_from_lesson_url(_course_lesson_url())
    assert url == "https://www.linkedin.com/learning/agentic-ai-build-your-first-agentic-ai-system"


def test_course_url_from_lesson_url_passes_through_bare_course_url():
    bare = "https://www.linkedin.com/learning/agentic-ai-build-your-first-agentic-ai-system"
    assert linkedin_curriculum.course_url_from_lesson_url(bare) == bare


def test_course_url_from_lesson_url_raises_on_unrecognized_url():
    with pytest.raises(linkedin_curriculum.LinkedInCurriculumFetchError):
        linkedin_curriculum.course_url_from_lesson_url("https://example.com/not-a-course")


def _fake_result(stdout, returncode=0, stderr=""):
    return subprocess.CompletedProcess(["yt-dlp"], returncode, stdout, stderr)


def test_run_flat_playlist_sync_parses_entries_in_order(monkeypatch):
    payload = {
        "id": "agentic-ai-build-your-first-agentic-ai-system",
        "title": "Agentic AI: Build Your First Agentic AI System",
        "entries": [
            {"id": "8674013", "title": "Building the right way", "url": "https://x/1", "chapter": "Introduction"},
            {"id": "8665025", "title": "Identifying opportunities", "url": "https://x/2", "chapter": "1. Project"},
        ],
    }
    monkeypatch.setattr(
        linkedin_curriculum, "run_subprocess_tracked",
        lambda cmd, **kw: _fake_result(json.dumps(payload)),
    )

    curriculum = linkedin_curriculum._run_flat_playlist_sync(
        "https://www.linkedin.com/learning/x", None, None, [],
    )

    assert curriculum.course_id == "agentic-ai-build-your-first-agentic-ai-system"
    assert curriculum.course_title == "Agentic AI: Build Your First Agentic AI System"
    assert [i.lecture_id for i in curriculum.items] == ["8674013", "8665025"]
    assert [i.order for i in curriculum.items] == [1, 2]
    assert curriculum.items[0].chapter == "Introduction"
    assert curriculum.items[0].url == "https://x/1"


def test_run_flat_playlist_sync_skips_entries_missing_id_or_url(monkeypatch):
    payload = {
        "id": "c", "title": "C",
        "entries": [
            {"id": "1", "title": "Good", "url": "https://x/1"},
            {"id": "", "title": "No id", "url": "https://x/2"},
            {"id": "3", "title": "No url", "url": ""},
            "not-a-dict",
        ],
    }
    monkeypatch.setattr(
        linkedin_curriculum, "run_subprocess_tracked",
        lambda cmd, **kw: _fake_result(json.dumps(payload)),
    )

    curriculum = linkedin_curriculum._run_flat_playlist_sync(
        "https://www.linkedin.com/learning/x", None, None, [],
    )
    assert [i.lecture_id for i in curriculum.items] == ["1"]


def test_run_flat_playlist_sync_raises_on_nonzero_exit(monkeypatch):
    monkeypatch.setattr(
        linkedin_curriculum, "run_subprocess_tracked",
        lambda cmd, **kw: _fake_result("", returncode=1, stderr="ERROR: no video formats"),
    )
    with pytest.raises(linkedin_curriculum.LinkedInCurriculumFetchError, match="cookies LinkedIn"):
        linkedin_curriculum._run_flat_playlist_sync("https://www.linkedin.com/learning/x", None, None, [])


def test_run_flat_playlist_sync_raises_on_invalid_json(monkeypatch):
    monkeypatch.setattr(
        linkedin_curriculum, "run_subprocess_tracked",
        lambda cmd, **kw: _fake_result("not json"),
    )
    with pytest.raises(linkedin_curriculum.LinkedInCurriculumFetchError, match="JSON"):
        linkedin_curriculum._run_flat_playlist_sync("https://www.linkedin.com/learning/x", None, None, [])


def test_run_flat_playlist_sync_raises_when_entries_missing(monkeypatch):
    monkeypatch.setattr(
        linkedin_curriculum, "run_subprocess_tracked",
        lambda cmd, **kw: _fake_result(json.dumps({"id": "x", "title": "Single video, not a course"})),
    )
    with pytest.raises(linkedin_curriculum.LinkedInCurriculumFetchError, match="entries"):
        linkedin_curriculum._run_flat_playlist_sync("https://www.linkedin.com/learning/x", None, None, [])


@pytest.mark.asyncio
async def test_fetch_linkedin_course_curriculum_end_to_end(monkeypatch):
    payload = {
        "id": "c", "title": "Course title",
        "entries": [{"id": "1", "title": "Lesson 1", "url": "https://x/1"}],
    }
    monkeypatch.setattr(
        linkedin_curriculum, "run_subprocess_tracked",
        lambda cmd, **kw: _fake_result(json.dumps(payload)),
    )

    async def fake_identity_args(profile, url, cookies_file, user_agent):
        return ["--add-headers", "x-li-identity: fake"]

    monkeypatch.setattr("app.downloader._linkedin_identity_args", fake_identity_args)

    curriculum = await linkedin_curriculum.fetch_linkedin_course_curriculum(
        (
            "https://www.linkedin.com/learning/course-slug/lesson-slug-123456"
            "?resume=false"
        ),
        cookies_file=None,
        user_agent=None,
    )
    assert curriculum.course_title == "Course title"
    assert len(curriculum.items) == 1
