"""Controls for validation/ui/dom_contract.py.

The contract tool is only worth trusting if it reports every kind of break it
claims to compare. Each test seeds ONE known-bad change into a copy of the real
dashboard and asserts the tool names it.

The seeds avoid layout details (file names of stylesheets, cache-busting
versions) so the controls keep working when the dashboard is restyled.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from validation.ui import dom_contract

STATIC_DIR = Path("app/static")
TEXT_SUFFIXES = {".html", ".css", ".js"}


@pytest.fixture()
def copy_of_dashboard(tmp_path: Path) -> Path:
    target = tmp_path / "static"
    for path in STATIC_DIR.rglob("*"):
        if path.is_file() and path.suffix in TEXT_SUFFIXES:
            destination = target / path.relative_to(STATIC_DIR)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
    return target


def _rewrite(path: Path, pattern: str, replacement: str) -> None:
    text = path.read_text(encoding="utf-8")
    changed, count = re.subn(pattern, replacement, text, count=1)
    assert count == 1, f"seed pattern not found in {path.name}: {pattern!r}"
    path.write_text(changed, encoding="utf-8")


def _mutate(root: Path, filename: str, old: str, new: str) -> None:
    _rewrite(root / filename, re.escape(old), new.replace("\\", "\\\\"))


def _stylesheet_with(root: Path, class_name: str) -> Path:
    soup = dom_contract.BeautifulSoup((root / "index.html").read_text(encoding="utf-8"), "html.parser")
    for path in dom_contract.linked_stylesheets(root, soup):
        if f".{class_name}" in path.read_text(encoding="utf-8"):
            return path
    raise AssertionError(f"no linked stylesheet styles .{class_name}")


def _script_tag(root: Path, name: str) -> str:
    html = (root / "index.html").read_text(encoding="utf-8")
    match = re.search(rf'<script src="/static/{re.escape(name)}[^"]*"></script>', html)
    assert match, f"script tag for {name} not found"
    return match.group(0)


def _report(candidate: Path) -> dict[str, list[str]]:
    return dom_contract.compare(
        dom_contract.load_build(STATIC_DIR),
        dom_contract.load_build(candidate),
        frozenset(),
    )


def test_identical_copy_holds_the_contract(copy_of_dashboard: Path):
    assert all(not items for items in _report(copy_of_dashboard).values())


def test_removed_id_is_reported_as_removed_and_as_a_broken_lookup(copy_of_dashboard: Path):
    _mutate(copy_of_dashboard, "index.html", 'id="cookieExportBtn"', 'id="renamedBtn"')
    report = _report(copy_of_dashboard)
    assert "cookieExportBtn" in report["ids removed from the page"]
    assert "cookieExportBtn" in report["ids a script looks up but the page no longer has"]


def test_allow_removed_silences_an_intentional_removal(copy_of_dashboard: Path):
    _mutate(copy_of_dashboard, "index.html", 'id="cookieExportBtn"', 'id="renamedBtn"')
    report = dom_contract.compare(
        dom_contract.load_build(STATIC_DIR),
        dom_contract.load_build(copy_of_dashboard),
        frozenset({"cookieExportBtn"}),
    )
    assert report["ids removed from the page"] == []
    assert report["ids a script looks up but the page no longer has"] == []


def test_duplicate_id_is_reported(copy_of_dashboard: Path):
    _mutate(copy_of_dashboard, "index.html", 'id="cookieCheckBtn"', 'id="cookieExportBtn"')
    assert "cookieExportBtn" in _report(copy_of_dashboard)["duplicate ids"]


def test_renamed_form_field_is_reported(copy_of_dashboard: Path):
    _mutate(copy_of_dashboard, "index.html", 'name="auto_translate"', 'name="auto_translation"')
    report = _report(copy_of_dashboard)
    assert any("auto_translate]" in item for item in report["job form fields changed (removed)"])
    assert any("auto_translation]" in item for item in report["job form fields changed (added)"])


def test_changed_default_of_a_checkbox_is_reported(copy_of_dashboard: Path):
    _mutate(
        copy_of_dashboard,
        "index.html",
        'id="createQuizCheck" name="create_quiz" value="on" checked',
        'id="createQuizCheck" name="create_quiz" value="on"',
    )
    removed = _report(copy_of_dashboard)["job form fields changed (removed)"]
    assert any("create_quiz" in item and "checked" in item for item in removed)


def test_removed_select_option_is_reported(copy_of_dashboard: Path):
    _rewrite(copy_of_dashboard / "index.html", r'<option value="drama">[^<]*</option>', "")
    removed = _report(copy_of_dashboard)["job form fields changed (removed)"]
    assert any("content_mode" in item and "drama" in item for item in removed)


def test_script_emitted_class_that_loses_its_rule_is_reported(copy_of_dashboard: Path):
    path = _stylesheet_with(copy_of_dashboard, "li-progress-fill")
    path.write_text(path.read_text(encoding="utf-8").replace(".li-progress-fill", ".renamed-fill"), encoding="utf-8")
    assert "li-progress-fill" in _report(copy_of_dashboard)["classes scripts emit that lost their styling"]


def test_removed_pipeline_stage_is_reported(copy_of_dashboard: Path):
    _mutate(copy_of_dashboard, "index.html", 'data-stage="rendering_presentation"', 'data-step="x"')
    assert "rendering_presentation" in _report(copy_of_dashboard)["data-stage values removed"]


def test_selector_that_stops_matching_is_reported(copy_of_dashboard: Path):
    path = copy_of_dashboard / "index.html"
    path.write_text(path.read_text(encoding="utf-8").replace('class="pipeline-stage"', 'class="stage"'), encoding="utf-8")
    assert ".pipeline-stage" in _report(copy_of_dashboard)["selectors that used to match and now match nothing"]


def test_broken_script_order_is_reported(copy_of_dashboard: Path):
    path = copy_of_dashboard / "index.html"
    platforms = _script_tag(copy_of_dashboard, "platforms.js")
    app = _script_tag(copy_of_dashboard, "app.js")
    text = path.read_text(encoding="utf-8")
    swapped = text.replace(platforms, "@@P@@").replace(app, platforms).replace("@@P@@", app)
    path.write_text(swapped, encoding="utf-8")
    assert "platforms.js must load before app.js" in _report(copy_of_dashboard)["script order broken"]


def test_dropped_script_is_reported(copy_of_dashboard: Path):
    tag = _script_tag(copy_of_dashboard, "reading-dub.js")
    _mutate(copy_of_dashboard, "index.html", tag, "")
    assert "reading-dub.js" in _report(copy_of_dashboard)["scripts no longer loaded"]
