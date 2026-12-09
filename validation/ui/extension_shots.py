"""Screenshots of the browser extension's own UI, without installing the extension.

    python -m validation.ui.extension_shots --label ext-before

Popup: the real popup page, with a stand-in for the `chrome` API and canned answers from the
local server; one shot per state, in the light and the dark colour scheme.
In-page UI: the real content scripts build their panel on a stand-in video page; the states
that need a running dub (readiness bar, quiz, slides, highlight picker) are filled in with
the same class names the scripts use.

Output: temp_runs/ui/shots/<label>/<name>.png, plus report.json with any script error.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Browser, Page, Route, sync_playwright

EXT_DIR = Path("extension/udemy-live-sync")
POPUP_ORIGIN = "http://extension.test"
HOST_ORIGIN = "http://video.test"
SERVER = "http://127.0.0.1:8899"
SETTLE_MS = 500
JSON_HEADERS = {"content-type": "application/json", "access-control-allow-origin": "*"}
VIDEO_TAB = {"id": 7, "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "title": "Agentic AI: tool calling in practice"}
OFFLINE = "offline"
CONTENT_SCRIPTS = ("sync-controller.js", "local-fetch.js", "viewer-prefs.js", "content.js", "highlight-core.js", "highlight-panel.js")

SHOWN_THOUGH_HIDDEN = """
() => [...document.querySelectorAll('[hidden]')]
  .filter((el) => getComputedStyle(el).display !== 'none')
  .map((el) => (typeof el.className === 'string' && el.className) || el.tagName.toLowerCase())
  .slice(0, 6)
"""

CHROME_STUB = """
(tab) => {
  window.chrome = {
    storage: { local: { get: async (defaults) => ({ ...defaults }), set() {} }, onChanged: { addListener() {} } },
    tabs: { query: async () => (tab ? [tab] : []), create() {}, sendMessage: async () => ({}) },
    runtime: { sendMessage: async () => ({ ok: true }) },
  };
}
"""

# On the video page the scripts must see a live extension, or the highlight picker removes itself
# (that is how an orphaned script cleans up after the extension is reloaded). The port never
# answers, so every call to the local server stays pending: the panel is shown as "not connected".
HOST_CHROME_STUB = """
window.chrome = {
  runtime: {
    id: 'harness',
    lastError: null,
    onMessage: { addListener() {} },
    sendMessage(message, done) { if (typeof done === 'function') done(undefined); return Promise.resolve(undefined); },
    connect() { return { onMessage: { addListener() {} }, onDisconnect: { addListener() {} }, postMessage() {}, disconnect() {} }; },
  },
  storage: {
    local: {
      get(defaults, done) {
        const out = defaults && typeof defaults === 'object' && !Array.isArray(defaults) ? { ...defaults } : {};
        if (typeof done === 'function') done(out);
        return Promise.resolve(out);
      },
      set(values, done) { if (typeof done === 'function') done(); return Promise.resolve(); },
    },
    onChanged: { addListener() {} },
  },
};
"""

HOST_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Tool calling in practice</title>
<style>
  body { margin: 0; background: #f7f7f8; color: #1d1f23; font: 15px/1.5 system-ui, sans-serif; }
  .player { width: min(1040px, 94vw); aspect-ratio: 16 / 9; margin: 20px auto 0; background: linear-gradient(135deg, #39445a, #12151c); }
  video { width: 100%; height: 100%; display: block; }
  .text { width: min(1040px, 94vw); margin: 16px auto; }
</style></head>
<body><div class="player"><video></video></div>
<div class="text"><h1>Tool calling in practice</h1><p>Lesson 3 of 12. The agent reads the task, picks one action, and reads the result before the next step.</p></div>
</body></html>"""


@dataclass(frozen=True)
class PopupState:
    name: str
    tab: dict | None = None
    job: dict | str | None = None       # None = nothing dubbed yet, OFFLINE = local server not running
    youtube: dict | None = None         # answer of GET /api/jobs/<id>/youtube, None = 404
    after: str = ""


_DONE = {"id": "a1b2c3d4", "status": "done", "progress": 100, "output_mode": "live_sync"}
POPUP_STATES: tuple[PopupState, ...] = (
    PopupState("popup-01-no-video", tab={"id": 1, "url": "chrome://newtab/", "title": "New Tab"}),
    PopupState("popup-02-ready", tab=VIDEO_TAB),
    PopupState("popup-03-running", tab=VIDEO_TAB, job={"id": "a1b2c3d4", "status": "translating", "progress": 42, "output_mode": "live_sync", "eta_label": "còn ~1 phút"}),
    PopupState("popup-04-partly-audible", tab=VIDEO_TAB, job={"id": "a1b2c3d4", "status": "translating", "progress": 71, "output_mode": "live_sync", "eta_label": "còn ~4 phút"}),
    PopupState("popup-05-done", tab=VIDEO_TAB, job=_DONE),
    PopupState("popup-06-uploaded", tab=VIDEO_TAB, job=_DONE, youtube={"status": "done", "url": "https://youtu.be/abc", "local_files": True}),
    PopupState("popup-07-youtube-login", tab=VIDEO_TAB, job=_DONE, youtube={"status": "error", "error": "Phiên đăng nhập YouTube đã hết hạn.", "reason": "token_dead"}),
    PopupState("popup-08-error", tab=VIDEO_TAB, job={"id": "a1b2c3d4", "status": "error", "progress": 35, "output_mode": "live_sync", "error": "Không tải được phụ đề (HTTP 403)."}),
    PopupState("popup-09-server-off", tab=VIDEO_TAB, job=OFFLINE),
    PopupState("popup-10-subtitle-options", tab=VIDEO_TAB, after="document.querySelector('details').open = true; document.querySelector('[data-bilingual]').click();"),
)

_STREAMING = """
const panel = document.getElementById('udemy-live-sync-panel');
panel.querySelector('[data-status]').textContent = 'Đã kết nối yt_dQw4w9WgXcQ_1f3a9c · 40 câu phụ đề';
panel.querySelector('[data-readiness]').hidden = false;
panel.querySelector('[data-readiness-summary]').textContent = 'Sẵn sàng 18/40 · đang xử lý 4 · chưa 18';
const bar = panel.querySelector('[data-readiness-bar]');
for (let i = 0; i < 40; i += 1) {
  const item = document.createElement('span');
  item.className = 'udemy-live-sync-readiness-segment state-' + (i < 18 ? 'ready' : i < 22 ? 'processing' : 'pending');
  item.style.flexGrow = String(1 + (i % 3));
  bar.appendChild(item);
}
panel.querySelector('[data-sync-id]').value = 'yt_dQw4w9WgXcQ_1f3a9c';
panel.querySelector('[data-disconnect]').disabled = false;
panel.querySelector('[data-debug-log]').textContent = '16:38:20 resolver:hit yt_dQw4w9WgXcQ\\n16:38:21 audio:prefetch\\n16:38:24 audio:swapped';
"""
_QUIZ = """
const overlay = document.querySelector('.udemy-live-sync-quiz-overlay');
overlay.hidden = false;
overlay.querySelector('[data-quiz-meta]').textContent = 'Learning check 2/5 - understand';
overlay.querySelector('[data-quiz-prompt]').textContent = 'Vì sao agent cần đọc kết quả của công cụ trước khi chọn bước tiếp theo?';
const form = overlay.querySelector('[data-quiz-form]');
['Để biết bước vừa rồi có thành công không', 'Để tiết kiệm số lần gọi mô hình', 'Vì công cụ luôn trả về lỗi', 'Không cần đọc, chỉ cần gọi tiếp'].forEach((text, i) => {
  const label = document.createElement('label');
  label.className = 'udemy-live-sync-quiz-choice';
  const input = Object.assign(document.createElement('input'), { type: 'radio', name: 'quiz-1', value: String(i), checked: i === 0 });
  const span = document.createElement('span');
  span.textContent = text;
  label.append(input, span);
  form.appendChild(label);
});
const feedback = overlay.querySelector('[data-quiz-feedback]');
feedback.hidden = false;
feedback.textContent = 'Đúng. Kết quả của công cụ là quan sát mà bước tiếp theo dựa vào.';
"""
_SLIDES = """
const slides = document.createElement('section');
slides.className = 'udemy-live-sync-slides-panel';
const add = (className, text) => { const el = document.createElement('div'); el.className = className; el.textContent = text; slides.appendChild(el); };
add('udemy-live-sync-slides-kicker', 'Slide 3/9');
add('udemy-live-sync-slides-title', 'Vòng lặp của một agent');
add('udemy-live-sync-slides-bullet', 'Đọc nhiệm vụ và chọn một hành động');
add('udemy-live-sync-slides-bullet active', 'Gọi công cụ, đọc kết quả trả về');
add('udemy-live-sync-slides-bullet upcoming', 'Quyết định dừng hay làm tiếp');
document.documentElement.appendChild(slides);
document.querySelector('[data-test-subtitle]').click();
"""
_HIGHLIGHT = """
document.querySelector('.lsh-bar').hidden = false;
const overlay = document.querySelector('.lsh-overlay');
overlay.hidden = false;
const list = overlay.querySelector('.lsh-list');
[['0:00–0:42', 'Chào mừng trở lại. Bài này xem agent chọn công cụ nào để gọi.', true], ['0:42–1:31', '⭐ Mỗi hành động trả về một quan sát mà agent đọc trước bước sau.', true], ['1:31–2:10', 'Vòng lặp tiếp tục tới khi agent thấy nhiệm vụ đã xong.', false]].forEach(([time, text, checked]) => {
  const row = document.createElement('label');
  row.className = 'lsh-row';
  const box = Object.assign(document.createElement('input'), { type: 'checkbox', checked });
  const when = document.createElement('button');
  when.className = 'lsh-time';
  when.textContent = time;
  const preview = document.createElement('span');
  preview.className = 'lsh-preview';
  preview.textContent = text;
  row.append(box, when, preview);
  list.appendChild(row);
});
overlay.querySelector('.lsh-summary').textContent = 'Đã chọn 2 đoạn · 1 phút 31 giây';
"""
CHATGPT_ORIGIN = "https://chatgpt.com"
CHATGPT_SCRIPTS = ("quick-dub.js", "local-fetch.js", "chatgpt-bridge-core.js", "chatgpt-dom.js", "chatgpt-bridge.js", "chatgpt-sketchnote.js")
CHATGPT_PAGE = (
    "<!doctype html><html><head><meta charset='utf-8'><title>ChatGPT</title>"
    "<style>body{margin:0;background:#fff;font:15px system-ui}main{max-width:640px;margin:70px auto;color:#555}</style>"
    "</head><body><main><h2>Stand-in page</h2><p>Only the extension's own panel matters here.</p></main></body></html>"
)
CHATGPT_STATES: tuple[tuple[str, str], ...] = (
    ("chatgpt-01-translate-batch", "#dub-batch=list-demo"),
    ("chatgpt-02-sketchnote", "#dub-sketch=list-demo"),
)
PANEL_STATES: tuple[tuple[str, str], ...] = (
    ("panel-01-idle", ""),
    ("panel-02-streaming", _STREAMING),
    ("panel-03-collapsed", "document.querySelector('#udemy-live-sync-panel [data-minimize]').click();"),
    ("panel-04-quiz", _QUIZ),
    ("panel-05-slides-and-subtitle", _SLIDES),
    ("panel-06-highlight-picker", _HIGHLIGHT),
)


def _serve_extension_file(route: Route, path: str) -> None:
    target = EXT_DIR / path.lstrip("/")
    if not target.is_file():
        route.fulfill(status=404, body="not found")
        return
    route.fulfill(status=200, body=target.read_bytes(), headers={"content-type": mimetypes.guess_type(target.name)[0] or "application/octet-stream"})


def _popup_routes(state: PopupState):
    def handle(route: Route) -> None:
        url = urlsplit(route.request.url)
        origin = f"{url.scheme}://{url.netloc}"
        if origin == POPUP_ORIGIN:
            _serve_extension_file(route, url.path)
        elif origin != SERVER or state.job == OFFLINE:
            route.abort()
        elif url.path == "/api/quick-dub/status":
            route.fulfill(status=200, body=json.dumps({"job": state.job}), headers=JSON_HEADERS)
        elif url.path.endswith("/youtube") and state.youtube is not None:
            route.fulfill(status=200, body=json.dumps(state.youtube), headers=JSON_HEADERS)
        else:
            route.fulfill(status=404, body='{"detail":"not found"}', headers=JSON_HEADERS)

    return handle


def _watch(page: Page, name: str, errors: dict[str, list[str]]) -> None:
    page.on("pageerror", lambda error: errors.setdefault(name, []).append(str(error)))


def _check_hidden_parts(page: Page, name: str, errors: dict[str, list[str]]) -> None:
    """The scripts hide parts with the `hidden` attribute; a stylesheet that sets `display` can undo that silently."""
    shown = page.evaluate(SHOWN_THOUGH_HIDDEN)
    if shown:
        errors.setdefault(name, []).append("marked hidden but displayed: " + ", ".join(shown))


def shoot_popup(browser: Browser, state: PopupState, scheme: str, out_dir: Path, errors: dict[str, list[str]]) -> None:
    name = f"{state.name}-{scheme}"
    context = browser.new_context(viewport={"width": 420, "height": 640}, color_scheme=scheme, device_scale_factor=2)
    context.add_init_script(f"({CHROME_STUB})({json.dumps(state.tab)})")
    context.route("**/*", _popup_routes(state))
    page = context.new_page()
    _watch(page, name, errors)
    try:
        page.goto(POPUP_ORIGIN + "/popup.html", wait_until="load")
        page.wait_for_timeout(SETTLE_MS)
        if state.after:
            page.evaluate(f"() => {{ {state.after} }}")
            page.wait_for_timeout(200)
        _check_hidden_parts(page, name, errors)
        width = int(page.evaluate("() => Math.ceil(document.body.getBoundingClientRect().width)"))
        page.set_viewport_size({"width": width, "height": 640})
        page.screenshot(path=str(out_dir / f"{name}.png"), full_page=True)
    finally:
        context.close()


def shoot_panel(browser: Browser, name: str, setup: str, out_dir: Path, errors: dict[str, list[str]]) -> None:
    context = browser.new_context(viewport={"width": 1280, "height": 800}, device_scale_factor=1)
    context.add_init_script(HOST_CHROME_STUB)
    context.route("**/*", lambda route: route.fulfill(status=200, body=HOST_PAGE, headers={"content-type": "text/html; charset=utf-8"}) if route.request.url.startswith(HOST_ORIGIN) else route.abort())
    page = context.new_page()
    _watch(page, name, errors)
    try:
        page.goto(HOST_ORIGIN + "/learn/lecture/3", wait_until="load")
        page.add_style_tag(path=str(EXT_DIR / "panel.css"))
        for script in CONTENT_SCRIPTS:
            page.add_script_tag(path=str(EXT_DIR / script))
        page.wait_for_timeout(SETTLE_MS)
        if setup:
            page.evaluate(f"() => {{ {setup} }}")
            page.wait_for_timeout(300)
        _check_hidden_parts(page, name, errors)
        page.screenshot(path=str(out_dir / f"{name}.png"))
    finally:
        context.close()


def shoot_chatgpt(browser: Browser, name: str, fragment: str, out_dir: Path, errors: dict[str, list[str]]) -> None:
    """The helper panels of chatgpt.com, on a stand-in page served under that address (nothing goes to the real site)."""
    context = browser.new_context(viewport={"width": 900, "height": 620}, device_scale_factor=1)
    context.add_init_script(HOST_CHROME_STUB)
    context.route("**/*", lambda route: route.fulfill(status=200, body=CHATGPT_PAGE, headers={"content-type": "text/html; charset=utf-8"}) if route.request.url.startswith(CHATGPT_ORIGIN) else route.abort())
    page = context.new_page()
    _watch(page, name, errors)
    try:
        page.goto(CHATGPT_ORIGIN + "/" + fragment, wait_until="load")
        for script in CHATGPT_SCRIPTS:
            page.add_script_tag(path=str(EXT_DIR / script))
        page.wait_for_timeout(SETTLE_MS)
        page.screenshot(path=str(out_dir / f"{name}.png"))
    finally:
        context.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--label", required=True, help="name of the output gallery")
    parser.add_argument("--out", type=Path, default=Path("temp_runs/ui/shots"))
    parser.add_argument("--only", default="", help="name fragment: capture only the matching shots")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    out_dir = args.out / args.label
    out_dir.mkdir(parents=True, exist_ok=True)
    errors: dict[str, list[str]] = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            for state in POPUP_STATES:
                for scheme in ("light", "dark"):
                    if args.only in f"{state.name}-{scheme}":
                        shoot_popup(browser, state, scheme, out_dir, errors)
            for name, setup in PANEL_STATES:
                if args.only in name:
                    shoot_panel(browser, name, setup, out_dir, errors)
            for name, fragment in CHATGPT_STATES:
                if args.only in name:
                    shoot_chatgpt(browser, name, fragment, out_dir, errors)
        finally:
            browser.close()
    (out_dir / "report.json").write_text(json.dumps(errors, ensure_ascii=False, indent=2), encoding="utf-8")
    shots = len(list(out_dir.glob("*.png")))
    print(f"{shots} shots -> {out_dir}; with script errors: {len(errors)}")
    for name, messages in errors.items():
        print(f"  {name}: {messages[0]}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
