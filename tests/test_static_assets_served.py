"""The dashboard page and every file it links must be served by the real app.

A page that links a file which is missing, or served with the wrong type, shows up as an
unstyled or dead dashboard, and no text-assertion test notices. These tests follow the links
through the app itself: the page, its stylesheets and scripts, and the fonts the stylesheets name.
"""
from __future__ import annotations

import posixpath
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main

STATIC_DIR = Path(main.STATIC_DIR)
CLASSIC_DIR = STATIC_DIR / "classic"
LINKED = re.compile(r'(?:href|src)="(/static/[^"#]+)"')
CSS_URL = re.compile(r"url\(\s*['\"]?([^'\")]+?)['\"]?\s*\)")
WOFF2_MAGIC = b"wOF2"


@pytest.fixture(scope="module")
def client() -> TestClient:
    # No `with`: the app's startup work (sidecar, voice warm-up, publish queue) must not run here.
    return TestClient(main.app)


def linked_assets(html: str) -> list[str]:
    return sorted({link.split("?")[0] for link in LINKED.findall(html)})


def test_home_serves_the_dashboard_page(client: TestClient) -> None:
    response = client.get("/")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert response.content == (STATIC_DIR / "index.html").read_bytes()


def test_every_file_the_page_links_is_served(client: TestClient) -> None:
    assets = linked_assets(client.get("/").text)
    assert any(path.endswith(".css") for path in assets) and any(path.endswith(".js") for path in assets)

    missing = [path for path in assets if client.get(path).status_code != 200]

    assert missing == []


def test_stylesheets_are_served_as_css(client: TestClient) -> None:
    # A browser in standards mode refuses a stylesheet that arrives with another type.
    stylesheets = [path for path in linked_assets(client.get("/").text) if path.endswith(".css")]

    wrong = {path: client.get(path).headers["content-type"] for path in stylesheets if "text/css" not in client.get(path).headers["content-type"]}

    assert wrong == {}


def test_every_font_the_stylesheets_name_is_served(client: TestClient) -> None:
    stylesheets = [path for path in linked_assets(client.get("/").text) if path.endswith(".css")]
    fonts = sorted(
        {
            posixpath.normpath(posixpath.join(posixpath.dirname(sheet), target.split("?")[0]))
            for sheet in stylesheets
            for target in CSS_URL.findall(client.get(sheet).text)
            if not target.startswith(("data:", "#"))    # inline data and references to an SVG id are not files
        }
    )
    assert fonts, "the stylesheets name no font file: has the font setup moved?"

    broken = [path for path in fonts if client.get(path).status_code != 200 or not client.get(path).content.startswith(WOFF2_MAGIC)]

    assert broken == []


@pytest.mark.skipif(not CLASSIC_DIR.is_dir(), reason="the previous UI is no longer kept beside the new one")
def test_previous_ui_loads_only_its_own_copies(client: TestClient) -> None:
    response = client.get("/static/classic/index.html")
    assert response.status_code == 200
    assets = linked_assets(response.text)

    outside = [path for path in assets if not path.startswith("/static/classic/")]
    missing = [path for path in assets if client.get(path).status_code != 200]

    assert assets and outside == [] and missing == []
