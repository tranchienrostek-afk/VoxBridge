"""Widget tuong tac Coursera (/ungradedWidget/) -> dong [n] qua app/storyline.py.

Khong goi mang that: so do duoi day mo phong dung chuoi that (2026-10-23,
khoa introduction-to-systems-architecture, bai cJRFI):
- `onDemandWidgetSessions.v1/<userId>~<courseId>~<itemId>` -> session.src la
  wrapper SCORM tren CloudFront, `configuration.SCORM_entry` moi la goi Storyline;
- trang Coursera (ke ca khi co phien dang nhap) khong chua chu cua bai.
"""
import json

import pytest

from app import coursera_widget as cw
from app import web_article as wa
from app.coursera import CourseraError
from app.sources import parse_coursera_lecture, parse_coursera_supplement, parse_coursera_ungraded_widget

WIDGET_URL = (
    "https://www.coursera.org/learn/introduction-to-systems-architecture"
    "/ungradedWidget/cJRFI/storyline-solving-retail-bottlenecks-with-systems-architecture-tools"
)
COURSE_ID = "ryboyo2dEfCWYxI4N3bFDw"
USER_ID = "90777045"
ASSET = "https://d10o6em2qtnr4q.cloudfront.net/assets/47fc111937584862a9eb16885812465d"
WRAPPER_SRC = ASSET + "/index.html"
CONTENT_URL = ASSET + "/scorm-content/index_lms.html"

INDEX_HTML = """<!doctype html><html lang="en-US"><head><meta charset="utf-8">
<!-- Created using Storyline 360 x64 - http://www.articulate.com  -->
<title>Solve Retail Bottlenecks with Analyst Tools</title></head>
<body><div id="app"></div></body></html>"""


def provide(kind: str, payload: dict) -> str:
    text = json.dumps(payload, ensure_ascii=False).replace("\\", "\\\\").replace("'", "\\'")
    return f"\ufeffwindow.globalProvideData('{kind}', '{text}');"


DATA_JS = provide("data", {"scenes": [
    {"slides": [{"id": "slide1"}]},
    {"isMessageScene": True, "slides": [{"id": "dialog1"}]},
]})

SLIDE_JS = provide("slide", {
    "title": "Objectives",
    "slideLayers": [
        {"objects": [{"textLib": [{"vartext": {"blocks": [
            {"spans": [{"text": "Fix the inventory bottleneck", "style": {"fontFamily": "Montserrat"}}]},
        ]}}]}]},
        {"objects": [{"textLib": [{"vartext": {"blocks": [
            {"spans": [{"text": "Correct!", "style": {"fontFamily": "Montserrat"}}]},
        ]}}]}]},
    ],
})

SESSION = {
    "src": WRAPPER_SRC,
    "configuration": {"SCORM_entry": "scorm-content/index_lms.html", "title": "Solve Retail Bottlenecks"},
}


def test_parse_widget_url_only_matches_widget_items():
    assert parse_coursera_ungraded_widget(WIDGET_URL) == (
        "introduction-to-systems-architecture", "cJRFI",
    )
    assert parse_coursera_ungraded_widget(WIDGET_URL.upper().replace("HTTPS", "https")) is not None
    assert parse_coursera_ungraded_widget(WIDGET_URL.replace("/ungradedWidget/", "/lecture/")) is None
    assert parse_coursera_ungraded_widget(WIDGET_URL.replace("/ungradedWidget/", "/supplement/")) is None
    assert parse_coursera_ungraded_widget("https://evil.com/learn/x/ungradedWidget/cJRFI/y") is None
    # Cac parser cu khong duoc nhan nham widget la bai giang / bai doc.
    assert parse_coursera_lecture(WIDGET_URL) is None
    assert parse_coursera_supplement(WIDGET_URL) is None


def test_widget_content_url_uses_scorm_entry():
    assert cw.widget_content_url(SESSION) == CONTENT_URL
    assert cw.widget_content_url({"src": WRAPPER_SRC}) == WRAPPER_SRC
    assert cw.widget_content_url({"src": WRAPPER_SRC, "configuration": {}}) == WRAPPER_SRC
    with pytest.raises(cw.CourseraWidgetError):
        cw.widget_content_url({})


def test_cookie_file_prefers_shared_then_newest_with_coursera_domain(tmp_path):
    old_coursera = tmp_path / "cookies_job1.txt"
    old_coursera.write_text(
        ".coursera.org\tTRUE\t/\tTRUE\t1999999999\tCAUTH\txyz\n", encoding="utf-8"
    )
    newer_udemy = tmp_path / "cookies_job2.txt"
    newer_udemy.write_text(
        ".udemy.com\tTRUE\t/\tTRUE\t1999999999\taccess_token\tabc\n", encoding="utf-8"
    )
    assert cw.coursera_cookie_file(str(tmp_path)).endswith("cookies_job1.txt")

    shared = tmp_path / "cookies_generic_shared.txt"
    shared.write_text(
        ".coursera.org\tTRUE\t/\tTRUE\t1999999999\tCAUTH\tabc\n", encoding="utf-8"
    )
    assert cw.coursera_cookie_file(str(tmp_path)).endswith("cookies_generic_shared.txt")
    assert cw.coursera_cookie_file(None) is None


def _patch_network(monkeypatch):
    materials = {
        "elements": [{"id": COURSE_ID}],
        "linked": {"onDemandCourseMaterialItems.v2": [
            {"id": "cJRFI", "name": "Storyline: Solving Retail Bottlenecks with Systems Architecture Tools"},
        ]},
    }

    def fake_get_json(url, cookies_file=None, user_agent=None):
        if "onDemandCourseMaterials.v2" in url:
            return materials
        if "idVerifications.v1" in url:
            return {"elements": [{"id": USER_ID}]}
        if "onDemandWidgetSessions.v1" in url:
            assert f"{USER_ID}~{COURSE_ID}~cJRFI" in url
            return {"elements": [{"itemId": "cJRFI", "session": SESSION, "sessionId": "x"}]}
        raise AssertionError("URL khong mong doi: " + url)

    def fake_fetch_html(url, user_agent=None):
        if url == CONTENT_URL:
            return INDEX_HTML, CONTENT_URL
        if url.endswith("/html5/data/js/data.js"):
            return DATA_JS, url
        if url.endswith("/html5/data/js/slide1.js"):
            return SLIDE_JS, url
        raise wa.WebArticleHTTPError("khong co", 403)

    monkeypatch.setattr(cw, "_get_json", fake_get_json)
    monkeypatch.setattr(cw.web_article, "fetch_html", fake_fetch_html)


def test_fetch_widget_article_builds_numbered_lines(monkeypatch):
    _patch_network(monkeypatch)
    article = cw.fetch_widget_article_sync(WIDGET_URL, "cookies.txt")

    assert article.item_id == "cJRFI"
    assert article.title.startswith("Storyline: Solving Retail")
    texts = [line.text for line in article.lines]
    assert texts[0] == "Slide 1: Objectives"
    assert "Fix the inventory bottleneck" in texts
    assert "Correct!" in texts  # lop sau (hien khi bam) van duoc doc
    assert "## [1] Slide 1: Objectives" in article.markdown
    # Scene he thong (isMessageScene) khong duoc lay.
    assert not any("Select one" in t for t in texts)


def test_widget_session_requires_login(monkeypatch):
    def deny(url, cookies_file=None, user_agent=None):
        raise CourseraError("HTTP 403 khi goi Coursera API: Not Authorized")

    monkeypatch.setattr(cw, "_get_json", deny)
    with pytest.raises(cw.CourseraWidgetError) as exc:
        cw.fetch_widget_article_sync(WIDGET_URL, None)
    assert "cookies" in str(exc.value)
