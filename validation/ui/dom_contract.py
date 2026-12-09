"""Structural contract between the dashboard HTML/CSS and the scripts that drive it.

The dashboard has no build step and no browser test runner: `app.js` and the
helper modules find elements by id, toggle state classes and emit HTML
templates. A redesign that drops an id, changes a form field or forgets to
style a class the scripts emit breaks a feature without any error. This tool
makes that checkable.

    # compare a candidate build against the build it replaces
    python validation/ui/dom_contract.py --baseline app/static --candidate app/static/next

    # self-check one build (reports what is already loose)
    python validation/ui/dom_contract.py --baseline app/static --candidate app/static

Exit code 0 = contract holds, 1 = at least one violation.
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from bs4 import BeautifulSoup

SCRIPT_GLOB = "*.js"
STATIC_URL_PREFIX = "/static/"
FORM_ID = "dubForm"
ENUM_ATTRS = ("data-tab", "data-stage", "data-history-filter")

_STRING_LITERAL = re.compile(r"'((?:[^'\\\n]|\\.)*)'|\"((?:[^\"\\\n]|\\.)*)\"")
_QUERY_SELECTOR = re.compile(r"querySelector(?:All)?\(\s*(['\"])(.*?)\1\s*\)")
_CLASS_ATTR = re.compile(r"class=\\?\"([^\"]*)\"")
_CLASSLIST_CALL = re.compile(r"classList\.(?:add|remove|toggle|contains|replace)\(([^)]*)\)")
_CLASSNAME_ASSIGN = re.compile(r"className\s*\+?=\s*([^;\n]+)")
_TEMPLATE_ID = re.compile(r"\bid=\\?\"([A-Za-z][\w-]*)\"")
_ID_ASSIGN = re.compile(r"\.id\s*=\s*['\"]([A-Za-z][\w-]*)['\"]")
_TOKEN = re.compile(r"[A-Za-z_][\w-]*")
_CSS_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_CSS_URL = re.compile(r"url\([^)]*\)")
_CSS_CLASS = re.compile(r"\.(-?[_a-zA-Z][\w-]*)")


@dataclass(frozen=True)
class FormControl:
    """One submitted field of the job form, as the backend sees it."""

    name: str
    tag: str
    type: str
    value: str
    checked: bool
    options: tuple[str, ...]


@dataclass(frozen=True)
class Build:
    """Everything the contract needs to know about one static directory."""

    root: Path
    ids: frozenset[str]
    duplicate_ids: tuple[str, ...]
    form_controls: frozenset[FormControl]
    enums: dict[str, frozenset[str]]
    html_classes: frozenset[str]
    css_classes: frozenset[str]
    script_order: tuple[str, ...]
    script_literals: frozenset[str]
    script_selectors: frozenset[str]
    script_classes: frozenset[str]
    script_created_ids: frozenset[str]
    soup: BeautifulSoup


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _form_controls(soup: BeautifulSoup) -> frozenset[FormControl]:
    form = soup.find(id=FORM_ID)
    if form is None:
        return frozenset()
    controls: set[FormControl] = set()
    for element in form.find_all(["input", "select", "textarea"]):
        name = element.get("name")
        if not name:
            continue
        options: tuple[str, ...] = ()
        if element.name == "select":
            options = tuple(
                option.get("value", "") + ("*" if option.has_attr("selected") else "")
                for option in element.find_all("option")
            )
        controls.add(
            FormControl(
                name=name,
                tag=element.name,
                type=element.get("type", ""),
                value=element.get("value", ""),
                checked=element.has_attr("checked"),
                options=options,
            )
        )
    return frozenset(controls)


def _script_order(soup: BeautifulSoup) -> tuple[str, ...]:
    sources = [tag.get("src", "") for tag in soup.find_all("script") if tag.get("src")]
    return tuple(Path(src.split("?")[0]).name for src in sources)


def _class_tokens(fragment: str) -> set[str]:
    return set(_TOKEN.findall(fragment.replace("${", " ").replace("}", " ")))


def _script_classes(source: str) -> set[str]:
    tokens: set[str] = set()
    for match in _CLASS_ATTR.finditer(source):
        tokens |= _class_tokens(match.group(1))
    for pattern in (_CLASSLIST_CALL, _CLASSNAME_ASSIGN):
        for match in pattern.finditer(source):
            for literal in _STRING_LITERAL.finditer(match.group(1)):
                tokens |= _class_tokens(literal.group(1) or literal.group(2) or "")
    return tokens


def _css_classes(css: str) -> frozenset[str]:
    cleaned = _CSS_URL.sub("", _CSS_COMMENT.sub("", css))
    return frozenset(_CSS_CLASS.findall(cleaned))


def linked_stylesheets(root: Path, soup: BeautifulSoup) -> list[Path]:
    """Stylesheets index.html links from its own static directory, in load order."""
    paths: list[Path] = []
    for tag in soup.find_all("link", rel="stylesheet"):
        href = tag.get("href", "").split("?")[0]
        if href.startswith(STATIC_URL_PREFIX):
            paths.append(root / href[len(STATIC_URL_PREFIX):])
    return paths


def load_build(root: Path) -> Build:
    """Read index.html, the stylesheets it links and every script under `root`."""
    soup = BeautifulSoup(_read(root / "index.html"), "html.parser")
    id_counts = Counter(tag["id"] for tag in soup.find_all(id=True))
    html_classes = {name for tag in soup.find_all(class_=True) for name in tag["class"]}
    css_text = "\n".join(_read(path) for path in linked_stylesheets(root, soup) if path.is_file())
    literals: set[str] = set()
    selectors: set[str] = set()
    classes: set[str] = set()
    created: set[str] = set()
    for path in sorted(root.glob(SCRIPT_GLOB)):
        source = _read(path)
        literals |= {m.group(1) or m.group(2) or "" for m in _STRING_LITERAL.finditer(source)}
        selectors |= {m.group(2) for m in _QUERY_SELECTOR.finditer(source) if "${" not in m.group(2)}
        classes |= _script_classes(source)
        created |= set(_TEMPLATE_ID.findall(source)) | set(_ID_ASSIGN.findall(source))
    return Build(
        root=root,
        ids=frozenset(id_counts),
        duplicate_ids=tuple(sorted(name for name, count in id_counts.items() if count > 1)),
        form_controls=_form_controls(soup),
        enums={
            attr: frozenset(tag[attr] for tag in soup.find_all(attrs={attr: True}))
            for attr in ENUM_ATTRS
        },
        html_classes=frozenset(html_classes),
        css_classes=_css_classes(css_text),
        script_order=_script_order(soup),
        script_literals=frozenset(literals),
        script_selectors=frozenset(selectors),
        script_classes=frozenset(classes),
        script_created_ids=frozenset(created),
        soup=soup,
    )


def _matches(build: Build, selector: str) -> bool:
    try:
        return bool(build.soup.select(selector))
    except Exception:  # soupsieve rejects a few browser-only selectors
        return True


def _describe(control: FormControl) -> str:
    extra = f" options={list(control.options)}" if control.options else ""
    checked = " checked" if control.checked else ""
    return f"{control.tag}[name={control.name}] type={control.type!r} value={control.value!r}{checked}{extra}"


def compare(baseline: Build, candidate: Build, allow_removed: frozenset[str]) -> dict[str, list[str]]:
    """Return violations grouped by rule. Empty lists mean the rule holds."""
    referenced_ids = baseline.script_literals & baseline.ids
    candidate_referenced = candidate.script_literals & (baseline.ids | candidate.ids)
    styled_by_script = baseline.script_classes & baseline.css_classes
    report: dict[str, list[str]] = {
        "ids removed from the page": sorted(baseline.ids - candidate.ids - allow_removed),
        "duplicate ids": list(candidate.duplicate_ids),
        "ids a script looks up but the page no longer has": sorted(
            (referenced_ids | candidate_referenced)
            - candidate.ids
            - candidate.script_created_ids
            - allow_removed
        ),
        "job form fields changed (removed)": sorted(
            _describe(c) for c in baseline.form_controls - candidate.form_controls
        ),
        "job form fields changed (added)": sorted(
            _describe(c) for c in candidate.form_controls - baseline.form_controls
        ),
        "selectors that used to match and now match nothing": sorted(
            selector
            for selector in baseline.script_selectors | candidate.script_selectors
            if _matches(baseline, selector) and not _matches(candidate, selector)
        ),
        "classes scripts emit that lost their styling": sorted(
            (styled_by_script | (candidate.script_classes & baseline.css_classes))
            - candidate.css_classes
        ),
    }
    for attr in ENUM_ATTRS:
        missing = sorted(baseline.enums[attr] - candidate.enums[attr])
        report[f"{attr} values removed"] = missing
    order = candidate.script_order
    for earlier, later in (("platforms.js", "app.js"), ("poll-visible.js", "app.js"), ("app.js", "ui.js")):
        if earlier in order and later in order and order.index(earlier) > order.index(later):
            report.setdefault("script order broken", []).append(f"{earlier} must load before {later}")
    missing_scripts = sorted(set(baseline.script_order) - set(order))
    report["scripts no longer loaded"] = missing_scripts
    return report


def unstyled_classes(build: Build) -> list[str]:
    """Classes present in the page markup with no rule in any stylesheet."""
    return sorted(build.html_classes - build.css_classes)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--baseline", type=Path, required=True, help="static dir of the build being replaced")
    parser.add_argument("--candidate", type=Path, required=True, help="static dir of the new build")
    parser.add_argument("--allow-removed", default="", help="comma-separated ids that are removed on purpose")
    parser.add_argument("--show-unstyled", action="store_true", help="also list page classes with no CSS rule")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    baseline = load_build(args.baseline)
    candidate = load_build(args.candidate)
    allow = frozenset(filter(None, (item.strip() for item in args.allow_removed.split(","))))
    report = compare(baseline, candidate, allow)

    print(f"baseline  {args.baseline}: {len(baseline.ids)} ids, {len(baseline.form_controls)} form fields")
    print(f"candidate {args.candidate}: {len(candidate.ids)} ids, {len(candidate.form_controls)} form fields")
    violations = 0
    for rule, items in report.items():
        status = "OK  " if not items else "FAIL"
        print(f"[{status}] {rule}: {len(items)}")
        for item in items:
            print(f"         - {item}")
        violations += len(items)
    if args.show_unstyled:
        loose = unstyled_classes(candidate)
        print(f"[INFO] page classes with no CSS rule: {len(loose)}")
        for item in loose:
            print(f"         - {item}")
    print("CONTRACT HOLDS" if violations == 0 else f"CONTRACT BROKEN: {violations} violation(s)")
    return 0 if violations == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
