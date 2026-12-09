"""Bai tuong tac Articulate Storyline -> dong [n] + ban .md theo slide (app/storyline.py).

Khong goi mang that: cac file JS mau mo phong cau truc that cua lab IBM
Skills Network Choose_Architecture (2026-10-22) — index.html rong, data.js liet
ke scene/slide (co scene he thong isMessageScene), moi slide mot file
`globalProvideData('slide', '<JSON trong chuoi JS nhay don>')`, lop 0 la nen,
lop sau hien khi bam, icon Wingdings nam chung khung chu.
"""
import json

import pytest

from app import storyline as sl
from app import web_article as wa

PAGE = "https://cf-courses-data.example.com/labs/Module%204/Choose_Architecture/index.html"
BASE = "https://cf-courses-data.example.com/labs/Module%204/Choose_Architecture/html5/data/js/"

INDEX_HTML = """<!doctype html><html lang="en-US"><head><meta charset="utf-8">
<!-- Created using Storyline 360 - http://www.articulate.com  -->
<title>Choose architectural diagrams</title></head><body><div id="app"></div>
<p>Internet connection lost. Please check your connection.</p>
<script src="html5/lib/scripts/bootstrapper.min.js"></script></body></html>"""


def provide(kind: str, payload: dict) -> str:
    """Giong file Storyline that: JSON nam trong chuoi JS nhay don."""
    text = json.dumps(payload, ensure_ascii=False).replace("\\", "\\\\").replace("'", "\\'")
    return f"﻿window.globalProvideData('{kind}', '{text}');"


def box(*paragraphs, font="Montserrat", children=None):
    blocks = [{"spans": [{"text": t, "style": {"fontFamily": font}}]} for t in paragraphs]
    obj = {"kind": "vectorshape", "textLib": [{"vartext": {"blocks": blocks}}]}
    if children:
        obj["objects"] = children
    return obj


DATA = {
    "scenes": [
        {"isMessageScene": True, "slides": [{"id": "MsgScene_X.InvalidPromptSlide", "title": "Select one"}]},
        {"isMessageScene": False, "slides": [{"id": "6jk.S1"}, {"id": "6jk.S2"}, {"id": "6jk.GONE"}]},
        {"isMessageScene": False, "slides": [{"id": "6wo.S3"}]},
    ]
}
S1 = {
    "title": "Part 1 Describe architectural patterns",
    "slideLayers": [
        {"objects": [
            box("P", font='"Wingdings 2 Charset0_v8F614FBF1","Wingdings 2"'),
            box("Click each pattern below. Then click Next."),
            {"kind": "objgroup", "objects": [box("Three-tier"), box("Two-tier")]},
        ]},
        {"objects": [{"kind": "objgroup", "objects": [
            box("Three-tier architectures consist of three tiers: presentation, application, and data."),
            box("Two-tier"),  # da co o lop nen -> khong lap
        ]}]},
        {"objects": []},
    ],
}
S2 = {
    "title": "Solve the scenarios",
    "slideLayers": [
        {"objects": [box("Click one diagram.  To check your answer,\n click Solve.", "Client's \"API\" Gateway")]},
        {"objects": [box("Correct!")]},
    ],
    "audio": "story_content/5abc_44100_48_0.mp3",
}
S3 = {"title": "Untitled Slide", "slideLayers": [{"objects": [box("3-Tier")]}]}
FILES = {
    BASE + "data.js": provide("data", DATA),
    BASE + "S1.js": provide("slide", S1),
    BASE + "S2.js": provide("slide", S2),
    BASE + "S3.js": provide("slide", S3),
}


def fake_fetch_text(url):
    return FILES.get(url)


def test_detects_storyline_page():
    assert sl.is_storyline_html(INDEX_HTML)
    assert not sl.is_storyline_html("<html><body><article><p>Hi</p></article></body></html>")


def test_parse_provide_data_unescapes_js_string():
    data = sl.parse_provide_data(provide("slide", {"t": "it's a \\ \"q\" é"}))
    assert data == {"t": "it's a \\ \"q\" é"}
    # JS giai A \x42 \/ truoc; "\\n" (backslash da escape) moi la \n cua JSON.
    raw = "window.globalProvideData('slide', '{\"t\":\"\\u0041\\x42\\/c\\\\nd\"}');"
    assert sl.parse_provide_data(raw) == {"t": "AB/c\nd"}


def test_parse_provide_data_rejects_other_files():
    with pytest.raises(sl.StorylineError):
        sl.parse_provide_data("var x = 1;")


def test_content_slides_skip_message_scenes():
    assert sl.content_slide_ids(DATA) == ["S1", "S2", "GONE", "S3"]


def test_slide_layers_drop_icons_dedupe_and_normalize_space():
    assert sl.slide_layers(S1) == (
        ("Click each pattern below. Then click Next.", "Three-tier", "Two-tier"),
        ("Three-tier architectures consist of three tiers: presentation, application, and data.",),
        (),
    )
    assert sl.slide_layers(S2)[0][0] == "Click one diagram. To check your answer, click Solve."


def test_fetch_slides_skips_missing_files_and_lists_media():
    slides, media = sl.fetch_slides(PAGE, fake_fetch_text)
    assert [(s.number, s.title) for s in slides] == [
        (1, "Part 1 Describe architectural patterns"), (2, "Solve the scenarios"), (3, "Untitled Slide")]
    assert [(m.name, m.type_name, m.url) for m in media] == [(
        "5abc_44100_48_0.mp3", "audio",
        "https://cf-courses-data.example.com/labs/Module%204/Choose_Architecture/story_content/5abc_44100_48_0.mp3",
    )]


def test_fetch_slides_requires_data_js():
    with pytest.raises(sl.StorylineError):
        sl.fetch_slides(PAGE, lambda url: None)


def test_lines_and_markdown_share_numbering():
    slides, _media = sl.fetch_slides(PAGE, fake_fetch_text)
    lines = sl.build_lines(slides)
    assert [(line.kind, line.text) for line in lines][:2] == [
        ("heading", "Slide 1: Part 1 Describe architectural patterns"),
        ("para", "Click each pattern below. Then click Next."),
    ]
    assert lines[-2].text == "Slide 3"  # "Untitled Slide" -> chi so slide
    md = sl.build_markdown("Choose architectural diagrams", slides)
    assert md.startswith("# Choose architectural diagrams\n")
    assert "_(Lớp 1 — hiện khi bấm/chọn)_" in md
    for n, line in enumerate(lines, start=1):
        assert f"[{n}] {line.text}" in md


def test_fetch_article_uses_storyline_branch(monkeypatch):
    def fake_fetch_html(url, user_agent=None):
        if url == PAGE:
            return INDEX_HTML, url
        if url in FILES:
            return FILES[url], url
        raise wa.WebArticleHTTPError("Trang trả về HTTP 403.", 403)

    monkeypatch.setattr(wa, "fetch_html", fake_fetch_html)
    article = wa.fetch_article_sync(PAGE)
    assert article.title == "Choose architectural diagrams"
    assert "Internet connection lost" not in " ".join(line.text for line in article.lines)
    assert article.lines[0].text == "Slide 1: Part 1 Describe architectural patterns"
    assert article.markdown.count("## [") == 3


def test_fetch_article_storyline_network_error_is_not_swallowed(monkeypatch):
    def fake_fetch_html(url, user_agent=None):
        if url == PAGE:
            return INDEX_HTML, url
        if url in FILES and not url.endswith("S2.js"):
            return FILES[url], url
        raise wa.WebArticleError("Không tải được trang: timed out")

    monkeypatch.setattr(wa, "fetch_html", fake_fetch_html)
    with pytest.raises(wa.WebArticleError, match="timed out"):
        wa.fetch_article_sync(PAGE)


def test_export_endpoint_returns_markdown_for_storyline(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from app import main, routes_reading

    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    monkeypatch.setattr(routes_reading, "_states", {})
    monkeypatch.setattr(routes_reading, "_tasks", {})
    monkeypatch.setattr(wa, "fetch_html", lambda url, ua=None: (INDEX_HTML, url) if url == PAGE
                        else (FILES[url], url) if url in FILES
                        else (_ for _ in ()).throw(wa.WebArticleHTTPError("HTTP 404", 404)))
    body = TestClient(main.app).post("/api/reading/export", json={"url": PAGE}).json()
    assert body["export_filename"] == "Choose architectural diagrams_en.txt"
    assert body["export_markdown_filename"] == "Choose architectural diagrams_en.md"
    assert "[1] Slide 1: Part 1 Describe architectural patterns" in body["export_text"]
    assert "[1] Slide 1: Part 1 Describe architectural patterns" in body["export_markdown"]
