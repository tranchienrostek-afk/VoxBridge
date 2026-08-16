import os
import pytest
from fastapi.testclient import TestClient

from app.sources import resolve_profile
from app import cache as vcache
from app import main

LESSON_URL = (
    "https://www.linkedin.com/learning/claude-code-101-from-prompt-to-product/"
    "anyone-can-build-with-the-claude-code-cli?u=556470434"
)
SHARE_URL = (
    "https://www.linkedin.com/learning-login/share?account=556470434&forceAccount=false"
    "&redirect=https%3A%2F%2Fwww.linkedin.com%2Flearning%2Fclaude-code-101-from-prompt-to-product"
    "%3Ftrk%3Dshare_ent_url%26shareId%3DXx0A7%252FlGTSOONSX%252B0ub1yA%253D%253D"
)
POST_URL = "https://www.linkedin.com/posts/activity-7274767163876388865"


def test_learning_url_classification():
    assert resolve_profile(LESSON_URL).name == "linkedin_learning"
    assert resolve_profile(SHARE_URL).name == "linkedin_learning"
    # Link post LinkedIn thuong van dung profile cu
    assert resolve_profile(POST_URL).name == "linkedin"


def test_learning_profile_requires_cookies():
    profile = resolve_profile(LESSON_URL)
    assert profile.cookies_required is True
    assert profile.prefix == "lil"
    assert profile.merge_mp4 is True


def test_learning_id_extraction():
    profile = resolve_profile(LESSON_URL)
    assert profile.extract_id(LESSON_URL) == (
        "claude-code-101-from-prompt-to-product_anyone-can-build-with-the-claude-code-cli"
    )
    # Share URL: unwrap redirect roi lay slug khoa hoc
    assert profile.extract_id(SHARE_URL) == "claude-code-101-from-prompt-to-product"


def test_learning_share_url_rewrite():
    profile = resolve_profile(SHARE_URL)
    rewritten = profile.rewrite_url(SHARE_URL)
    assert rewritten.startswith(
        "https://www.linkedin.com/learning/claude-code-101-from-prompt-to-product"
    )
    assert "learning-login" not in rewritten
    # URL bai hoc binh thuong: giu nguyen
    assert profile.rewrite_url(LESSON_URL) == LESSON_URL


def test_learning_share_rejects_foreign_redirect():
    # redirect ra ngoai linkedin.com: khong duoc unwrap (chong open-redirect)
    evil = (
        "https://www.linkedin.com/learning-login/share?account=1"
        "&redirect=https%3A%2F%2Fevil.example.com%2Fvideo"
    )
    profile = resolve_profile(evil)
    assert profile.name == "linkedin_learning"
    assert profile.rewrite_url(evil) == evil
    assert profile.extract_id(evil) is None


SUFFIXED_URL = (
    "https://www.linkedin.com/learning/claude-code-101-from-prompt-to-product/"
    "understand-the-terminal-and-shell-33802895?resume=false&u=556470434"
)
BARE_URL = (
    "https://www.linkedin.com/learning/claude-code-101-from-prompt-to-product/"
    "understand-the-terminal-and-shell?resume=false&u=556470434"
)


def test_numeric_lecture_suffix_stripped_and_unified():
    profile = resolve_profile(SUFFIXED_URL)
    # Duoi -<ma-so> cua LinkedIn bi bo => hai dang URL cho cung mot id
    assert profile.extract_id(SUFFIXED_URL) == (
        "claude-code-101-from-prompt-to-product_understand-the-terminal-and-shell"
    )
    assert profile.extract_id(SUFFIXED_URL) == profile.extract_id(BARE_URL)


def test_short_numeric_suffix_not_stripped():
    # Khong nham duoi so ngan la mot phan slug that (vd "part-2")
    url = (
        "https://www.linkedin.com/learning/some-course/"
        "intro-to-part-2?u=1"
    )
    profile = resolve_profile(url)
    assert profile.extract_id(url) == "some-course_intro-to-part-2"


def test_cache_video_id_prefix():
    assert vcache._video_id(LESSON_URL) == (
        "lil_claude-code-101-from-prompt-to-product_anyone-can-build-with-the-claude-code-cli"
    )


@pytest.fixture
def isolated_app_dirs(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "DOWNLOADS_DIR", str(tmp_path / "downloads"))
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    monkeypatch.setattr(main, "COOKIES_DIR", str(tmp_path / "cookies"))
    os.makedirs(str(tmp_path / "downloads"), exist_ok=True)
    os.makedirs(str(tmp_path / "output"), exist_ok=True)
    os.makedirs(str(tmp_path / "cookies"), exist_ok=True)
    main.cookie_refs.clear()

    async def noop_run_job(_job):
        return None

    monkeypatch.setattr(main, "run_job", noop_run_job)
    yield tmp_path
    main.cookie_refs.clear()


def test_create_job_fails_without_cookies(isolated_app_dirs):
    client = TestClient(main.app)
    resp = client.post("/api/jobs", data={"url": LESSON_URL, "auto_translate": "on"})
    assert resp.status_code == 400
    assert "cookies.txt" in resp.json()["detail"]


def test_create_job_with_cookie_ref(isolated_app_dirs):
    tmp_path = isolated_app_dirs
    cookie_file = tmp_path / "cookies_li.txt"
    cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    main.cookie_refs["ref-li"] = {"path": str(cookie_file), "user_agent": "UA"}

    client = TestClient(main.app)
    resp = client.post(
        "/api/jobs",
        data={"url": LESSON_URL, "cookie_ref": "ref-li", "auto_translate": "on"},
    )
    assert resp.status_code == 200
    body = resp.json()
    job = main.jobs.get(body.get("id") or body.get("job_id"))
    assert job is not None
    assert job.source == "linkedin_learning"


def test_create_job_with_shared_linkedin_cookies(isolated_app_dirs):
    import time as _time

    tmp_path = isolated_app_dirs
    shared_file = tmp_path / "cookies" / "cookies_linkedin_shared.txt"
    future = int(_time.time()) + 30 * 86400
    shared_file.write_text(
        "# Netscape HTTP Cookie File\n"
        f".linkedin.com\tTRUE\t/\tTRUE\t{future}\tli_at\ttok\n",
        encoding="utf-8",
    )
    main.cookie_refs["linkedin_shared"] = {
        "path": str(shared_file),
        "user_agent": None,
    }

    client = TestClient(main.app)
    resp = client.post("/api/jobs", data={"url": LESSON_URL, "auto_translate": "on"})
    assert resp.status_code == 200
    body = resp.json()
    job = main.jobs.get(body.get("id") or body.get("job_id"))
    assert job is not None
    assert job.source == "linkedin_learning"
    assert job.cookies_file == str(shared_file)


def test_cookie_sync_detects_linkedin_platform(isolated_app_dirs):
    client = TestClient(main.app)
    resp = client.post(
        "/api/cookies/sync",
        json={
            "url": "https://www.linkedin.com/learning/claude-code-101-from-prompt-to-product",
            "cookies": [
                {
                    "domain": ".linkedin.com",
                    "path": "/",
                    "secure": True,
                    "expirationDate": 4102444800,
                    "name": "li_at",
                    "value": "token",
                }
            ],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["platform"] == "linkedin"
    assert body["cookie_ref"] == "linkedin_shared"
    assert "linkedin_shared" in main.cookie_refs
