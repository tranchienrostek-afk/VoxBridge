"""Screenshot every dashboard state from a static directory, without the live server.

    python validation/ui/capture.py --static app/static --label baseline
    python validation/ui/capture.py --static app/static/next --label next --states job,history

The page, its scripts and its stylesheets come from `--static`. `/api/*` comes
from recorded fixtures (see fixtures.py). One headless page is open at a time.

Output: temp_runs/ui/shots/<label>/<viewport>-<theme>/<state>.png and a
`report.json` listing page errors, console errors, missing fixtures and
horizontal overflow per shot.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

from playwright.sync_api import BrowserContext, Page, Route, sync_playwright

from validation.ui.fixtures import fixture_name
from validation.ui.states import State, select

ORIGIN = "http://dashboard.test"
VIEWPORTS: dict[str, tuple[int, int]] = {"desktop": (1440, 900), "tablet": (820, 1100), "mobile": (390, 844)}
THEMES = ("dark", "light")
SETTLE_MS = 450
FREEZE_CSS = "*,*::before,*::after{animation-duration:0s!important;animation-delay:0s!important;transition:none!important;caret-color:transparent!important}"
OVERFLOW_JS = "() => Math.max(0, document.documentElement.scrollWidth - document.documentElement.clientWidth)"


@dataclass
class ShotReport:
    shot: str
    page_errors: list[str] = field(default_factory=list)
    console_errors: list[str] = field(default_factory=list)
    missing_fixtures: list[str] = field(default_factory=list)
    overflow_px: int = 0


def _fulfill_file(route: Route, path: Path) -> None:
    if not path.is_file():
        route.fulfill(status=404, body="not found")
        return
    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    route.fulfill(status=200, body=path.read_bytes(), headers={"content-type": content_type})


def _handler(static_dir: Path, fixtures_dir: Path, static_prefix: str, report: ShotReport):
    def handle(route: Route) -> None:
        request = route.request
        parts = urlsplit(request.url)
        if parts.netloc == "127.0.0.1:8898":
            route.fulfill(status=200, body='{"ok":true}', headers={"content-type": "application/json", "access-control-allow-origin": "*"})
            return
        if parts.netloc != urlsplit(ORIGIN).netloc:
            route.continue_()
            return
        path = unquote(parts.path)
        if path in ("/", "/index.html"):
            _fulfill_file(route, static_dir / "index.html")
        elif path.startswith(static_prefix):
            _fulfill_file(route, static_dir / path[len(static_prefix):])
        elif path.startswith("/api/"):
            query = f"?{parts.query}" if parts.query else ""
            fixture = fixtures_dir / fixture_name(request.method, parts.path + query)
            if fixture.is_file():
                route.fulfill(status=200, body=fixture.read_bytes(), headers={"content-type": "application/json"})
            else:
                report.missing_fixtures.append(f"{request.method} {parts.path}{query}")
                route.fulfill(status=404, body='{"detail":"no fixture"}', headers={"content-type": "application/json"})
        else:
            route.fulfill(status=404, body="not found")

    return handle


def _open(context: BrowserContext, report: ShotReport) -> Page:
    page = context.new_page()
    page.on("pageerror", lambda error: report.page_errors.append(str(error)))
    page.on(
        "console",
        lambda message: report.console_errors.append(message.text)
        if message.type == "error" and "404" not in message.text
        else None,
    )
    return page


def _shoot(context: BrowserContext, state: State, out_path: Path, report: ShotReport) -> None:
    page = _open(context, report)
    try:
        page.goto(ORIGIN + "/", wait_until="load")
        page.wait_for_timeout(SETTLE_MS)
        if state.setup:
            page.evaluate(f"() => {{ {state.setup} }}")
        page.wait_for_timeout(SETTLE_MS)
        page.add_style_tag(content=FREEZE_CSS)
        report.overflow_px = int(page.evaluate(OVERFLOW_JS))
        page.screenshot(path=str(out_path), full_page=state.full_page)
    finally:
        page.close()


def capture(static_dir: Path, fixtures_dir: Path, out_dir: Path, states: tuple[State, ...], viewports: list[str], themes: list[str], static_prefix: str) -> list[ShotReport]:
    reports: list[ShotReport] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            for viewport in viewports:
                width, height = VIEWPORTS[viewport]
                for theme in themes:
                    shot_dir = out_dir / f"{viewport}-{theme}"
                    shot_dir.mkdir(parents=True, exist_ok=True)
                    for state in states:
                        report = ShotReport(shot=f"{viewport}-{theme}/{state.name}")
                        context = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=1)
                        context.add_init_script(f"try {{ localStorage.setItem('udemy-dubber:theme', '{theme}'); }} catch (e) {{}}")
                        context.route("**/*", _handler(static_dir, fixtures_dir, static_prefix, report))
                        try:
                            _shoot(context, state, shot_dir / f"{state.name}.png", report)
                        except Exception as error:  # a broken state must not hide the others
                            report.page_errors.append(f"capture failed: {error}")
                        finally:
                            context.close()
                        reports.append(report)
                        print(f"{report.shot}: errors={len(report.page_errors)} console={len(report.console_errors)} overflow={report.overflow_px}px")
        finally:
            browser.close()
    return reports


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--static", type=Path, required=True, help="directory that holds index.html")
    parser.add_argument("--label", required=True, help="name of the output gallery")
    parser.add_argument("--fixtures", type=Path, default=Path("temp_runs/ui/fixtures"))
    parser.add_argument("--out", type=Path, default=Path("temp_runs/ui/shots"))
    parser.add_argument("--states", default="all", help="comma-separated name fragments, or 'all'")
    parser.add_argument("--viewports", default="desktop,mobile")
    parser.add_argument("--themes", default="dark,light")
    parser.add_argument("--static-prefix", default="/static/", help="URL prefix the page uses for its assets")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    out_dir = args.out / args.label
    reports = capture(
        static_dir=args.static,
        fixtures_dir=args.fixtures,
        out_dir=out_dir,
        states=select(args.states),
        viewports=[name for name in args.viewports.split(",") if name],
        themes=[name for name in args.themes.split(",") if name],
        static_prefix=args.static_prefix,
    )
    # A gallery is usually filled by several runs (one per viewport or theme): keep the earlier entries.
    report_path = out_dir / "report.json"
    entries = {entry["shot"]: entry for entry in json.loads(report_path.read_text(encoding="utf-8"))} if report_path.is_file() else {}
    entries.update({r.shot: asdict(r) for r in reports})
    report_path.write_text(json.dumps(list(entries.values()), ensure_ascii=False, indent=2), encoding="utf-8")
    broken = [r for r in reports if r.page_errors]
    overflowing = [r for r in reports if r.overflow_px > 0]
    print(f"{len(reports)} shots -> {out_dir}; with page errors: {len(broken)}; with horizontal overflow: {len(overflowing)}")
    return 1 if broken else 0


if __name__ == "__main__":
    raise SystemExit(main())
