"""Behaviour checks for the dashboard in a real browser, without the live server.

    python -m validation.ui.smoke --static scratch/ui-redesign/stage --baseline temp_runs/ui/baseline_static
    python -m validation.ui.smoke --live http://127.0.0.1:8899      # the real server, read-only

Two kinds of check:
  * parity: the same user choices, applied to the baseline build and to the
    candidate build, must send the same fields to POST /api/jobs;
  * behaviour: navigation, the "Cách dịch" choice, source detection, sub-tabs,
    filters, history search, modals, restored settings, narrow-screen overflow.

The page and scripts come from `--static`, `/api/*` from recorded fixtures.
Exit code 1 if any check fails.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from playwright.sync_api import Browser, Page, Route, sync_playwright

from validation.ui.capture import ORIGIN, ShotReport, _handler
from validation.ui.states import select

JOB_ENDPOINT = "/api/jobs"
SETTLE_MS = 350
ACTION_TIMEOUT_MS = 8000   # a control that is missing or hidden should fail the check quickly
NAVIGATION_TIMEOUT_MS = 60000
DATA_TIMEOUT_MS = 30000    # a server busy voicing a video answers its lists slowly
TABLE_WIDTHS = (1260, 1100, 1024, 950, 820)   # around the width where table rows turn into cards
WRITES_CAUSED_BY_TYPING = ("/api/preview/",)
CLOSE_DETAIL_DURING_REFRESH = """
async () => {
  const pending = loadLinkedInTranslateCourseDetail(selectedLinkedInTranslateCourseId);
  document.getElementById('closeBatchDetailBtn').click();
  await pending;
}
"""
CONTROLS_OUTSIDE = """
() => [...document.querySelectorAll('.tab-panel.is-active .table-scroll')].flatMap((box) => {
  const edge = box.getBoundingClientRect().right;
  return [...box.querySelectorAll('button, a')]
    .filter((el) => el.getClientRects().length && el.getBoundingClientRect().right - edge > 1)
    .map((el) => `${(el.textContent || '').trim().slice(0, 20)} +${Math.round(el.getBoundingClientRect().right - edge)}px`);
}).slice(0, 4)
"""
YOUTUBE_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
UDEMY_URL = "https://fpt.udemy.com/course/agentic-ai/learn/lecture/412233"
COURSERA_READING_URL = "https://www.coursera.org/learn/intro-to-healthcare/supplement/ab12C/reading-one"
WEB_PAGE_URL = "https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents"
_PART = re.compile(rb'name="([^"]+)"(?:; filename="[^"]*")?\r\n(?:[^\r\n]+\r\n)*\r\n(.*?)\r\n--', re.DOTALL)

SCENARIOS: tuple[dict[str, object], ...] = (
    {"name": "youtube, manual translation, mp4", "url": YOUTUBE_URL, "ai": False, "google": False, "output": "video", "extras": []},
    {"name": "youtube, google translate, live sync", "url": YOUTUBE_URL, "ai": False, "google": True, "output": "live_sync", "extras": []},
    {
        "name": "udemy, AI auto, live sync, extras on",
        "url": UDEMY_URL,
        "ai": True,
        "google": False,
        "output": "live_sync",
        "extras": ["cloneVoiceCheck", "createPresentationCheck", "useCacheCheck", "forceRebuildLiveSyncCheck"],
    },
)

APPLY_SCENARIO = """
(scenario) => {
  const byId = (id) => document.getElementById(id);
  const setChecked = (id, value) => {
    const el = byId(id);
    if (el.checked !== value) { el.checked = value; el.dispatchEvent(new Event('change', {bubbles: true})); }
  };
  byId('urlInput').value = scenario.url;
  byId('urlInput').dispatchEvent(new Event('input'));
  setOutputMode(scenario.output);
  setChecked('aiAutoCheck', scenario.ai);
  setChecked('autoTranslateCheck', scenario.google);
  scenario.extras.forEach((id) => setChecked(id, true));
  byId('dubForm').requestSubmit();
}
"""


@dataclass
class Results:
    failures: list[str] = field(default_factory=list)
    passed: int = 0

    def check(self, label: str, condition: bool, detail: str = "") -> None:
        if condition:
            self.passed += 1
            print(f"PASS  {label}")
        else:
            self.failures.append(label)
            print(f"FAIL  {label}{' — ' + detail if detail else ''}")


def parse_multipart(body: bytes) -> dict[str, str]:
    """Field name -> value for a multipart/form-data body (text fields only)."""
    return {name.decode(): value.decode("utf-8", "replace") for name, value in _PART.findall(body)}


@dataclass(frozen=True)
class Target:
    """Where the dashboard under test comes from: a build on disk with recorded API answers, or a running server."""
    static_dir: Path | None = None
    fixtures: Path | None = None
    live_origin: str = ""


@dataclass
class PageLog(ShotReport):
    blocked_writes: list[str] = field(default_factory=list)
    failed_requests: list[str] = field(default_factory=list)


def open_page(browser: Browser, target: Target, width: int = 1440, init_script: str = "") -> tuple[Page, PageLog, list[dict[str, str]]]:
    """Open the dashboard. Job submissions are captured, and on a running server every other write is blocked."""
    origin = target.live_origin or ORIGIN
    log = PageLog(shot=target.live_origin or str(target.static_dir))
    submitted: list[dict[str, str]] = []
    context = browser.new_context(viewport={"width": width, "height": 900})
    if init_script:
        context.add_init_script(init_script)
    from_disk = None if target.live_origin else _handler(target.static_dir, target.fixtures, "/static/", log)

    def handle(route: Route) -> None:
        request = route.request
        if request.method == "POST" and request.url == origin + JOB_ENDPOINT:
            submitted.append(parse_multipart(request.post_data_buffer or b""))
            route.fulfill(status=200, body=json.dumps({"id": "smoke01"}), headers={"content-type": "application/json"})
        elif from_disk:
            from_disk(route)
        elif request.method != "GET" and request.url.startswith(origin + "/api/"):
            log.blocked_writes.append(f"{request.method} {request.url}")
            route.abort()
        else:
            route.continue_()

    def note_failure(response) -> None:
        if response.status >= 400 and response.url.startswith(origin):
            log.failed_requests.append(f"{response.status} {response.url}")

    context.route("**/*", handle)
    page = context.new_page()
    page.set_default_timeout(ACTION_TIMEOUT_MS)
    page.set_default_navigation_timeout(NAVIGATION_TIMEOUT_MS)
    page.on("pageerror", lambda error: log.page_errors.append(str(error)))
    page.on("response", note_failure)
    page.goto(origin + "/", wait_until="load")
    page.wait_for_timeout(SETTLE_MS)
    return page, log, submitted


def submitted_fields(browser: Browser, static_dir: Path, fixtures: Path, scenario: dict[str, object]) -> dict[str, str]:
    page, _, submitted = open_page(browser, Target(static_dir, fixtures))
    try:
        page.evaluate(APPLY_SCENARIO, scenario)
        page.wait_for_timeout(SETTLE_MS)
        return submitted[0] if submitted else {}
    finally:
        page.context.close()


def check_parity(browser: Browser, baseline: Path, candidate: Path, fixtures: Path, results: Results) -> None:
    for scenario in SCENARIOS:
        old = submitted_fields(browser, baseline, fixtures, scenario)
        new = submitted_fields(browser, candidate, fixtures, scenario)
        differing = sorted(key for key in set(old) | set(new) if old.get(key) != new.get(key))
        results.check(
            f"same fields sent to the server: {scenario['name']} ({len(old)} fields)",
            bool(old) and not differing,
            f"differ: {differing}; old={ {k: old.get(k) for k in differing} } new={ {k: new.get(k) for k in differing} }",
        )


def check_navigation(page: Page, results: Results) -> None:
    for tab in ("courses", "history", "learning", "settings", "workspace"):
        page.click(f"#tab-{tab}")
        active = page.evaluate("() => document.querySelector('.tab-panel.is-active').id")
        results.check(f"nav opens {tab}", active == f"panel-{tab}", active)
    page.focus("#tab-workspace")
    page.keyboard.press("ArrowDown")
    active = page.evaluate("() => document.querySelector('.tab-panel.is-active').id")
    results.check("arrow key moves to the next view", active == "panel-courses", active)
    page.click("#tab-workspace")
    before = page.evaluate("() => document.documentElement.dataset.theme")
    page.click("#themeToggleBtn")
    after = page.evaluate("() => document.documentElement.dataset.theme")
    stored = page.evaluate("() => localStorage.getItem('udemy-dubber:theme')")
    results.check("theme toggle flips and is remembered", before != after and stored == after, f"{before}->{after}, stored={stored}")


def _flags(page: Page) -> tuple[bool, bool]:
    return tuple(page.evaluate("() => [aiAutoCheck.checked, autoTranslateCheck.checked]"))  # type: ignore[return-value]


def check_translate_choice(page: Page, results: Results) -> None:
    results.check("default is manual translation, both flags off", _flags(page) == (False, False))
    page.click('[data-translate-mode="ai"]')
    results.check("choosing AI turns ai_auto on", _flags(page)[0] is True)
    results.check("AI hides manual voice controls", page.evaluate("() => manualControls.classList.contains('hidden')"))
    page.click('[data-translate-mode="google"]')
    results.check("choosing Google: ai_auto off, auto_translate on", _flags(page) == (False, True))
    results.check("manual voice controls are back", not page.evaluate("() => manualControls.classList.contains('hidden')"))
    page.click('[data-translate-mode="manual"]')
    results.check("choosing manual: both flags off", _flags(page) == (False, False))
    page.evaluate("() => { aiAutoCheck.checked = true; aiAutoCheck.dispatchEvent(new Event('change', {bubbles: true})); }")
    checked = page.get_attribute('[data-translate-mode="ai"]', "aria-checked")
    results.check("a flag set by script moves the visible choice", checked == "true", str(checked))
    page.click('[data-translate-mode="manual"]')
    page.focus('[data-translate-mode="manual"]')
    page.keyboard.press("ArrowRight")
    results.check("arrow key picks the next choice", _flags(page) == (False, True))
    page.click('[data-translate-mode="manual"]')


def _type_url(page: Page, url: str) -> None:
    page.fill("#urlInput", url)
    page.wait_for_timeout(SETTLE_MS)


def check_source_detection(page: Page, results: Results) -> None:
    _type_url(page, UDEMY_URL)
    results.check("udemy link shows its login panel", page.is_visible("#udemyCookieHeader"))
    results.check("udemy link is labelled", page.inner_text("#platformChip").strip() == "Udemy", page.inner_text("#platformChip"))
    results.check("udemy link selects live sync", page.evaluate("() => selectedOutputMode()") == "live_sync")
    _type_url(page, YOUTUBE_URL)
    results.check("youtube link hides the login panel", not page.is_visible("#udemyCookieHeader"))
    results.check("youtube link is labelled", page.inner_text("#platformChip").strip() == "YouTube")
    _type_url(page, COURSERA_READING_URL)
    results.check("coursera reading opens the reading panel", page.is_visible("#readingPanel"))
    results.check("coursera reading hides the video-only start button", not page.is_visible("#submitBtn"))
    _type_url(page, WEB_PAGE_URL)
    results.check("plain web page opens the reading panel", page.is_visible("#readingPanel"))
    results.check("plain web page keeps the start button (it may be a video link)", page.is_visible("#submitBtn"))
    _type_url(page, "")
    results.check("empty box shows no source label", not page.is_visible("#platformChip"))
    page.check("#sourceModeLocalRadio", force=True)
    results.check("local file mode hides the link box", not page.is_visible("#urlSourceGroup") and page.is_visible("#localVideoGroup"))
    results.check("local file mode forces mp4 output", page.evaluate("() => selectedOutputMode()") == "video")
    page.check("#sourceModeUrlRadio", force=True)
    _type_url(page, COURSERA_READING_URL)
    page.check("#sourceModeLocalRadio", force=True)
    results.check(
        "a reading link typed earlier does not take the start button away from a local file",
        page.is_visible("#submitBtn") and not page.is_visible("#readingPanel"),
    )
    page.check("#sourceModeUrlRadio", force=True)
    _type_url(page, "")


def check_courses(page: Page, results: Results) -> None:
    page.click("#tab-courses")
    for name in ("progress", "udemy", "linkedin", "create"):
        page.click(f'[data-subtab="{name}"]')
        active = page.evaluate("() => document.querySelector('#panel-courses .subpanel.is-active').dataset.subpanel")
        results.check(f"sub-tab opens {name}", active == name, active)
    page.evaluate("() => window.uiShell.goTo('courses', 'udemy')")
    active = page.evaluate("() => document.querySelector('#panel-courses .subpanel.is-active').dataset.subpanel")
    results.check("a script can jump straight to a sub-tab", active == "udemy", active)
    page.click('[data-subtab="progress"]')
    page.wait_for_selector("#linkedinTranslateCoursesList .li-course-card", timeout=DATA_TIMEOUT_MS)
    total = page.locator("#linkedinTranslateCoursesList .li-course-card").count()
    results.check("batch cards are rendered", total > 0, str(total))
    for name in ("running", "done", "pending", "all"):
        page.click(f'[data-batch-filter="{name}"]')
        visible = page.locator("#linkedinTranslateCoursesList .li-course-card:visible").count()
        shown = int(page.inner_text(f'[data-batch-filter="{name}"] .chip-count'))
        results.check(f"batch filter {name}: {visible} cards shown, chip says {shown}", visible == shown)
    page.click('#linkedinTranslateCoursesList [data-li-course-action="detail"] >> nth=0')
    page.wait_for_timeout(SETTLE_MS)
    results.check("batch detail opens beside the list", page.is_visible("#linkedinTranslateCourseDetailPanel"))
    # Close while a refresh of the detail is still on its way: the late answer must not reopen the pane.
    page.evaluate(CLOSE_DETAIL_DURING_REFRESH)
    page.wait_for_timeout(SETTLE_MS)
    results.check("batch detail stays closed when an answer arrives late", not page.is_visible("#linkedinTranslateCourseDetailPanel"))


def check_history(page: Page, results: Results) -> None:
    page.click("#tab-history")
    page.wait_for_selector("#recentJobsTableBody .course-status-badge", timeout=DATA_TIMEOUT_MS)
    rows = page.locator("#recentJobsTableBody tr").count()
    results.check("history shows the first page of rows", rows == 25, str(rows))
    last_action = page.locator("#recentJobsTableBody tr >> nth=0").locator(".course-actions").bounding_box()
    width = page.viewport_size["width"]
    results.check("row actions are inside the screen", bool(last_action) and last_action["x"] + last_action["width"] <= width, str(last_action))
    page.click('[data-history-filter="error"]')
    labels = set(page.locator("#recentJobsTableBody .course-status-badge").all_inner_texts())
    results.check("error filter shows only failed rows", labels == {"Có lỗi"}, str(labels))
    page.click('[data-history-filter="all"]')
    first_id = page.evaluate("() => historyAllJobs[3].id")
    page.fill("#historySearchInput", first_id)
    page.wait_for_timeout(SETTLE_MS)
    results.check("search by job id narrows to that job", page.locator("#recentJobsTableBody tr").count() == 1)
    page.fill("#historySearchInput", "")
    page.click("#historyMoreBtn")
    results.check("load more adds a page", page.locator("#recentJobsTableBody tr").count() == 50)


def check_modal(page: Page, results: Results) -> None:
    page.click("#tab-settings")
    page.click("#btnOpenExtractor")
    results.check("voice extractor opens", page.is_visible("#voiceExtractorModal"))
    page.keyboard.press("Escape")
    results.check("escape closes it", not page.is_visible("#voiceExtractorModal"))
    page.click("#tab-workspace")
    page.click("summary:has(#voiceGroupNote)")
    page.click("#goToVoiceLibraryBtn")
    active = page.evaluate("() => document.querySelector('.tab-panel.is-active').id")
    results.check("voice shortcut jumps to settings", active == "panel-settings", active)


def check_live_traffic(log: PageLog, results: Results) -> None:
    """On a running server: every asset arrived, nothing answered 5xx, and browsing needed no write."""
    broken_assets = [line for line in log.failed_requests if "/static/" in line]
    server_errors = [line for line in log.failed_requests if line.startswith("5")]
    results.check("every page asset loaded from the server", not broken_assets, "; ".join(broken_assets))
    results.check("no server error while browsing", not server_errors, "; ".join(server_errors))
    # Typing a video link makes the page ask for a preview (a POST). That is the page's normal
    # reaction to these checks' own typing; it was blocked, so the server never saw it.
    unexpected = [line for line in log.blocked_writes if not any(path in line for path in WRITES_CAUSED_BY_TYPING)]
    results.check("the page sent no write of its own", not unexpected, "; ".join(unexpected))
    for line in sorted(set(log.blocked_writes) - set(unexpected)):
        print(f"info  blocked, as intended: {line}")
    for line in log.failed_requests:
        if line not in broken_assets and line not in server_errors:
            print(f"info  {line}")


def check_tables_fit(browser: Browser, target: Target, results: Results) -> None:
    """Row buttons must stay inside the table area at in-between widths, with and without the sidebar."""
    sample_courses = "" if target.live_origin else select("09c-courses-udemy")[0].setup
    for width in TABLE_WIDTHS:
        page, _, _ = open_page(browser, target, width=width)
        try:
            page.click("#tab-history")
            page.wait_for_selector("#recentJobsTableBody .course-status-badge", timeout=DATA_TIMEOUT_MS)
            outside = page.evaluate(CONTROLS_OUTSIDE)
            results.check(f"history row buttons stay on screen at {width} px", not outside, "; ".join(outside))
            page.click("#tab-courses")
            page.evaluate(f"() => {{ window.uiShell.goTo('courses', 'udemy'); {sample_courses} }}")
            page.wait_for_timeout(SETTLE_MS)
            outside = page.evaluate(CONTROLS_OUTSIDE)
            results.check(f"Udemy course row buttons stay on screen at {width} px", not outside, "; ".join(outside))
        finally:
            page.context.close()


def check_restore_and_mobile(browser: Browser, target: Target, results: Results) -> None:
    snapshot = json.dumps({"checkboxes": {"aiAutoCheck": True}, "selects": {}, "ranges": {}, "colors": {}})
    page, report, _ = open_page(browser, target, init_script=f"localStorage.setItem('udemy-dubber:last-config', {json.dumps(snapshot)});")
    try:
        checked = page.get_attribute('[data-translate-mode="ai"]', "aria-checked")
        results.check("settings from the last visit restore the visible choice", checked == "true", str(checked))
        results.check("no script error on load with restored settings", not report.page_errors, "; ".join(report.page_errors))
    finally:
        page.context.close()
    page, report, _ = open_page(browser, target, width=390)
    try:
        for tab in ("workspace", "courses", "history", "settings"):
            page.click(f"#tab-{tab}")
            page.wait_for_timeout(200)
            overflow = page.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
            results.check(f"no sideways scroll at 390 px on {tab}", overflow <= 0, f"{overflow}px")
    finally:
        page.context.close()


def run_check(results: Results, check, *args) -> None:
    """A check that raises (missing element, timeout) counts as one failure; the rest still run."""
    try:
        check(*args)
    except Exception as error:  # noqa: BLE001 - any error here is a finding to report, not a crash
        results.check(f"{check.__name__} ran to the end", False, str(error).splitlines()[0])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--static", type=Path, help="build on disk, served with recorded API answers")
    parser.add_argument("--live", default="", help="origin of a running server, e.g. http://127.0.0.1:8899 (read-only: writes are blocked)")
    parser.add_argument("--baseline", type=Path, help="build to compare submitted fields against (with --static)")
    parser.add_argument("--fixtures", type=Path, default=Path("temp_runs/ui/fixtures"))
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if bool(args.static) == bool(args.live):
        parser.error("give exactly one of --static or --live")
    target = Target(args.static, args.fixtures, args.live.rstrip("/"))

    results = Results()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            if args.baseline and args.static:
                run_check(results, check_parity, browser, args.baseline, args.static, args.fixtures, results)
            page, report, _ = open_page(browser, target)
            try:
                for check in (check_navigation, check_translate_choice, check_source_detection, check_courses, check_history, check_modal):
                    run_check(results, check, page, results)
                results.check("no script error during the whole run", not report.page_errors, "; ".join(report.page_errors))
                if target.live_origin:
                    check_live_traffic(report, results)
            finally:
                page.context.close()
            run_check(results, check_tables_fit, browser, target, results)
            run_check(results, check_restore_and_mobile, browser, target, results)
        finally:
            browser.close()
    print(f"\n{results.passed} passed, {len(results.failures)} failed")
    return 1 if results.failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
