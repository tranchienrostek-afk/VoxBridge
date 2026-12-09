"""Trang web CHU -> dong tieng Anh [n] (app/web_article.py) + nhanh web cua /api/reading/export.

Khong goi mang that: HTML mau duoi day mo phong cau truc that cua
anthropic.com/engineering/demystifying-evals-for-ai-agents (2026-10-16) —
h1 o ngoai <article>, bang co <ul>/<br> trong o, <pre> YAML, <p> noi nhieu
doan bang <br><br>, newsletter nam trong <main> nhung ngoai <article>.
"""
import pytest

from app import web_article as wa
from app.coursera_reading import build_export_text

URL = "https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents"

HTML = """<!doctype html><html><head>
<meta charset="utf-8"><title>Demystifying evals for AI agents \\ Anthropic</title>
<meta property="og:title" content="Demystifying evals for AI agents">
<script>var x = "<p>not content</p>";</script><style>p{}</style>
</head><body>
<nav><ul><li>Research</li><li>Company</li></ul></nav>
<main>
  <header><h1>Demystifying evals for AI agents</h1></header>
  <article><div class="body">
    <h2 id="introduction">Introduction</h2>
    <p>Good evaluations help teams ship AI agents more confidently. Evals make problems visible
       before they affect users, and their value compounds over the lifecycle of an agent.</p>
    <p></p>
    <p>As we described in <a href="/engineering/building-effective-agents">Building effective agents</a>,
       agents operate over many turns (calling <code>tools</code>, modifying state).</p>
    <!-- comment that must not be read -->
    <p>When building agent evaluations, we use the following definitions:</p>
    <ul>
      <li>A <strong>task</strong> is a single test with defined inputs.</li>
      <li>A <strong>grader</strong> scores the agent.<ul><li>Code-based graders are fast.</li></ul></li>
    </ul>
    <figure><img src="x.png" alt="diagram"><figcaption>Components of evaluations for agents.</figcaption></figure>
    <h3>Code-based graders</h3>
    <table><tbody>
      <tr><th><strong>Methods</strong></th><th>Strengths</th><th>Weaknesses</th></tr>
      <tr><td>• String match checks<br/>• Binary tests</td>
          <td><ul><li>Fast</li><li>Cheap</li></ul></td><td>Brittle</td></tr>
    </tbody></table>
    <pre>task:
  id: "fix-auth-bypass_1"</pre>
    <div>Loose text directly inside a div is still read.</div>
    <h2>Appendix: Eval frameworks</h2>
    <p>Several frameworks can help.<br><br><a href="https://harbor">Harbor</a> runs agents in containers.<br><br>Braintrust combines offline evaluation with observability.</p>
  </div></article>
  <section><h3>Get the developer newsletter</h3><p>Product updates, how-tos, community spotlights, and more.</p>
    <form><input name="email"><button>Subscribe</button></form></section>
</main>
<footer><p>© 2026 Anthropic PBC</p></footer>
</body></html>"""


@pytest.fixture
def article():
    return wa.html_to_article(HTML, URL)


def _texts(article):
    return [line.text for line in article.lines]


# --- trich chu -------------------------------------------------------------------

def test_title_from_og_and_read_first_once(article):
    assert article.title == "Demystifying evals for AI agents"
    assert article.lines[0].text == article.title and article.lines[0].kind == "heading"
    assert _texts(article).count(article.title) == 1


def test_picks_article_over_main_and_drops_chrome(article):
    texts = " ".join(_texts(article))
    for noise in ("newsletter", "Product updates", "Research", "Anthropic PBC", "Subscribe",
                  "not content", "comment that", "fix-auth-bypass"):
        assert noise not in texts


def test_paragraphs_headings_and_spacing(article):
    texts = _texts(article)
    assert "Introduction" in texts
    assert any(t.startswith("Good evaluations help teams") and "  " not in t for t in texts)
    # khoang trang quanh the inline khong de lai "agents ," hay "( calling"
    assert any("Building effective agents, agents operate over many turns (calling tools, modifying state)." in t
               for t in texts)
    assert "" not in texts


def test_lists_including_nested(article):
    items = [l.text for l in article.lines if l.kind == "item"]
    assert items == [
        "A task is a single test with defined inputs.",
        "A grader scores the agent.",
        "Code-based graders are fast.",
    ]


def test_table_rows_read_as_labelled_sentences(article):
    rows = [l.text for l in article.lines if l.kind == "row"]
    assert rows == [
        "Methods: String match checks; Binary tests. Strengths: Fast; Cheap. Weaknesses: Brittle."
    ]


def test_br_splits_paragraph_and_loose_div_text(article):
    texts = _texts(article)
    assert "Several frameworks can help." in texts
    assert "Harbor runs agents in containers." in texts
    assert "Braintrust combines offline evaluation with observability." in texts
    assert "Loose text directly inside a div is still read." in texts
    assert "Components of evaluations for agents." in texts  # figcaption


def test_export_text_is_numbered(article):
    text = build_export_text(article)
    assert "[1] Demystifying evals for AI agents" in text
    assert f"({len(article.lines)} dòng)" in text


def test_no_media_on_text_page(article):
    assert article.media == ()


def test_media_detected_video_audio_iframe_and_links():
    html = """<html><body><article><p>x</p>
      <video><source src="/v/clip.mp4"></video>
      <audio src="https://cdn.example.com/talk.mp3"></audio>
      <iframe src="https://www.youtube.com/embed/abc"></iframe>
      <iframe src="https://ads.example.com/banner"></iframe>
      <a href="files/episode.m4a">Download</a><a href="/about">About</a>
    </article></body></html>"""
    media = wa.html_to_article(html, "https://blog.example.com/post/1").media
    urls = {m.url: m.type_name for m in media}
    assert urls == {
        "https://blog.example.com/v/clip.mp4": "video",
        "https://cdn.example.com/talk.mp3": "audio",
        "https://www.youtube.com/embed/abc": "video",
        "https://blog.example.com/post/files/episode.m4a": "audio",
    }


def test_falls_back_to_body_without_article():
    html = "<html><body><h1>Notes</h1><p>Only a body paragraph.</p></body></html>"
    article = wa.html_to_article(html, "https://example.com/notes")
    assert _texts(article) == ["Notes", "Only a body paragraph."]


# --- URL ------------------------------------------------------------------------

def test_is_web_page_url():
    assert wa.is_web_page_url(URL)
    assert wa.is_web_page_url("http://example.com/a")
    assert not wa.is_web_page_url("https://www.youtube.com/watch?v=abc")
    assert not wa.is_web_page_url("https://www.coursera.org/learn/x/lecture/abc/y")
    assert not wa.is_web_page_url("ftp://example.com/a")
    assert not wa.is_web_page_url("đang gõ dở")


def test_item_id_ignores_fragment():
    assert wa.article_item_id(URL + "#introduction") == wa.article_item_id(URL)
    assert wa.article_item_id(URL) != wa.article_item_id(URL + "?page=2")


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8000/api/jobs",
    "http://localhost/x",
    "http://192.168.1.1/",
    "http://169.254.169.254/latest/meta-data/",
    "file:///C:/Windows/win.ini",
])
def test_fetch_refuses_internal_targets(url):
    with pytest.raises(wa.WebArticleError):
        wa.fetch_html(url)


def test_fetch_article_errors_when_page_has_no_text(monkeypatch):
    monkeypatch.setattr(wa, "fetch_html", lambda url, ua=None: ("<html><body><div id=root></div></body></html>", url))
    with pytest.raises(wa.WebArticleError, match="JavaScript"):
        wa.fetch_article_sync("https://spa.example.com/")


# --- API ------------------------------------------------------------------------

@pytest.fixture
def api(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from app import main, routes_reading

    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    monkeypatch.setattr(routes_reading, "_states", {})
    monkeypatch.setattr(routes_reading, "_tasks", {})
    fetched = []

    def fake_fetch(url, user_agent=None):
        fetched.append(url)
        return HTML, url

    monkeypatch.setattr(wa, "fetch_html", fake_fetch)
    return TestClient(main.app), fetched


def test_export_endpoint_web_page(api, tmp_path):
    client, fetched = api
    body = client.post("/api/reading/export", json={"url": URL + "#introduction"}).json()
    assert fetched == [URL]  # fragment bo truoc khi tai
    assert body["title"] == "Demystifying evals for AI agents"
    assert body["export_text"].startswith("Dịch các dòng [n]")
    assert "[1] Demystifying evals for AI agents" in body["export_text"]
    assert body["media"] == []
    assert body["export_filename"].endswith("_en.txt")
    again = client.post("/api/reading/export", json={"url": URL}).json()
    assert again["reading_id"] == body["reading_id"]
    assert (tmp_path / "output" / "readings" / f"{body['reading_id']}.json").is_file()


def test_export_endpoint_web_page_then_dub_accepts_translation(api, monkeypatch):
    client, _ = api
    from app import routes_reading

    seen = {}

    async def fake_run(output_dir, reading_id, cues, out_name, voice):
        seen.update(cues=cues, out_name=out_name)

    monkeypatch.setattr(routes_reading, "_run", fake_run)
    body = client.post("/api/reading/export", json={"url": URL}).json()
    total = body["total_lines"]
    translation = "\n".join(f"[{i}] Dòng {i}." for i in range(1, total + 1))
    res = client.post(f"/api/reading/{body['reading_id']}/dub", json={"translation": translation})
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "dubbing"
    assert seen["out_name"].endswith(f"_{wa.article_item_id(URL)}_vi.mp3")


def test_export_endpoint_rejects_video_platform_url(api):
    client, fetched = api
    res = client.post("/api/reading/export", json={"url": "https://www.youtube.com/watch?v=abc"})
    assert res.status_code == 400
    assert fetched == []


def test_export_endpoint_reports_fetch_error(api, monkeypatch):
    client, _ = api

    def boom(url, user_agent=None):
        raise wa.WebArticleError("Trang trả về HTTP 403.")

    monkeypatch.setattr(wa, "fetch_html", boom)
    res = client.post("/api/reading/export", json={"url": URL})
    assert res.status_code == 502
    assert "403" in res.json()["detail"]
