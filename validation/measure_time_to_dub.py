"""Đo thời gian từ lúc mở trang tới lúc bản lồng tiếng sẵn sàng, qua extension thật.

Mở Chromium (Playwright) với extension nạp từ thư mục nguồn. Địa chỉ YouTube
được trả bằng một trang cục bộ có sẵn thẻ <video>, nên phép đo không phụ thuộc
mạng hay YouTube; extension vẫn chạy đúng như trên youtube.com và hỏi máy chủ
thật trên máy (cổng chính và cổng phát file = cổng chính - 1).

Mốc thời gian lấy từ `data-ls-timeline` trên bảng Live Sync (content.js ghi
mili giây tính từ lúc tải trang cho lần đầu của mỗi sự kiện).

Điều kiện đo:
- mặc định: hồ sơ trình duyệt mới, không cookie (mức sàn);
- `--video-delay-ms N`: thẻ <video> được gắn muộn N mili giây;
- `--cookie-hold-ms N`: trình duyệt có cookie của trang; mọi yêu cầu tới cổng
  chính được Chromium chuyển sang một máy chủ giả trong kịch bản này
  (`--host-resolver-rules`). Máy chủ giả giữ `POST /api/cookies/sync` N mili
  giây rồi trả lời giả, nên lệnh đó không bao giờ tới máy chủ thật (không ghi
  đè tệp cookie). Cổng phát file vẫn là máy chủ thật.

Chạy:
    python validation/measure_time_to_dub.py --video-id <id đã lồng tiếng> --runs 10
    python validation/measure_time_to_dub.py --video-id <id> --cookie-hold-ms 8000 --label truoc
"""
from __future__ import annotations

import argparse
import http.server
import json
import math
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

from playwright.sync_api import BrowserContext, Page, Route, sync_playwright

REPO_ROOT = Path(__file__).resolve().parents[1]
EXTENSION_DIR = REPO_ROOT / "extension" / "udemy-live-sync"
RESULTS_DIR = REPO_ROOT / "temp_runs" / "time_to_dub"
PANEL_ID = "udemy-live-sync-panel"
DONE_EVENTS = ("connect:success", "connect:error", "resolver:error")
REPORT_EVENTS = (
    "boot",
    "resolver:start",
    "sidecar:probe",
    "resolver:response",
    "resolver:found",
    "connect:start",
    "manifest:fetch",
    "manifest:response",
    "manifest:received",
    "connect:success",
)
WATCH_URL = re.compile(r"^https://www\.youtube\.com/watch")
STUB_PING_PATH = "/__stub_ping"
STUB_PING_BODY = "stub-ok"
COOKIE_SYNC_PATH = "/api/cookies/sync"
PROBE_TIMEOUT_S = 15.0
POLL_MS = 25


class StubMain:
    """Máy chủ giả đứng thay cổng chính trong trình duyệt thử.

    Chỉ trả lời hai thứ: lệnh thăm dò của kịch bản, và lệnh gửi cookie (giữ
    `hold_s` rồi trả lời giả). Mọi yêu cầu khác tới cổng chính bị trả 502 và
    được ghi lại: đường phát lại không nên gọi cổng chính, nên danh sách này
    chính là thứ cần nhìn.
    """

    def __init__(self, hold_s: float) -> None:
        self.hold_s = hold_s
        self.cookie_posts = 0
        self.other_requests: list[str] = []
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), self._handler_class())
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def _handler_class(self) -> type[http.server.BaseHTTPRequestHandler]:
        stub = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _reply(self, status: int, body: str, content_type: str = "text/plain") -> None:
                data = body.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:  # noqa: N802 — tên do http.server quy định
                if self.path.startswith(STUB_PING_PATH):
                    self._reply(200, STUB_PING_BODY)
                    return
                stub.other_requests.append("GET " + self.path.split("?", 1)[0])
                self._reply(502, "stub: not forwarded")

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                if self.path.startswith(COOKIE_SYNC_PATH):
                    stub.cookie_posts += 1
                    time.sleep(stub.hold_s)
                    self._reply(200, '{"status":"ok","held":true}', "application/json")
                    return
                stub.other_requests.append("POST " + self.path.split("?", 1)[0])
                self._reply(502, "stub: not forwarded")

            def log_message(self, *_args: Any) -> None:
                return

        return Handler

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def fixture_html(video_delay_ms: int) -> str:
    """Trang giả lập: thẻ <video> có sẵn, hoặc được gắn sau `video_delay_ms`
    để mô phỏng trình phát dựng muộn như các trang thật."""
    video = '<video id="v" width="640" height="360" muted playsinline></video>'
    if video_delay_ms <= 0:
        return f"<!doctype html><html><head><title>dub timing</title></head><body>{video}</body></html>"
    return (
        "<!doctype html><html><head><title>dub timing</title></head><body><script>"
        f"setTimeout(() => {{ document.body.insertAdjacentHTML('beforeend', {json.dumps(video)}); }}, {video_delay_ms});"
        "</script></body></html>"
    )


def probe_ms(url: str) -> Optional[float]:
    """Độ trễ một lệnh GET, mili giây. None nếu lỗi hoặc quá hạn."""
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(url, timeout=PROBE_TIMEOUT_S) as response:
            response.read()
    except (urllib.error.URLError, TimeoutError, OSError):
        return None
    return (time.perf_counter() - started) * 1000.0


def read_panel(page: Page) -> dict[str, Any]:
    return page.evaluate(
        """(panelId) => {
            const panel = document.getElementById(panelId);
            if (!panel) return { panel: false, timeline: {}, status: '' };
            let timeline = {};
            try { timeline = JSON.parse(panel.dataset.lsTimeline || '{}'); } catch (_e) { timeline = {}; }
            const status = panel.querySelector('[data-status]');
            return { panel: true, timeline, status: status ? status.textContent : '' };
        }""",
        PANEL_ID,
    )


def measure_once(context: BrowserContext, url: str, timeout_s: float) -> dict[str, Any]:
    page = context.new_page()
    try:
        page.goto(url, wait_until="commit")
        deadline = time.perf_counter() + timeout_s
        seen: dict[str, Any] = {"panel": False, "timeline": {}, "status": ""}
        while time.perf_counter() < deadline:
            seen = read_panel(page)
            if any(event in seen["timeline"] for event in DONE_EVENTS):
                break
            page.wait_for_timeout(POLL_MS)
        return seen
    finally:
        page.close()


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(fraction * len(ordered)) - 1)]


def format_ms(value: Optional[float]) -> str:
    return "-" if value is None else f"{value:.0f}"


def launch(playwright, profile_dir: str, headed: bool, extra_args: list[str]) -> BrowserContext:
    args = [
        f"--disable-extensions-except={EXTENSION_DIR}",
        f"--load-extension={EXTENSION_DIR}",
        "--autoplay-policy=no-user-gesture-required",
        *extra_args,
    ]
    if not headed:
        args.append("--headless=new")
    context = playwright.chromium.launch_persistent_context(profile_dir, headless=False, args=args)
    if not context.service_workers:
        context.wait_for_event("serviceworker", timeout=15000)
    return context


def main_port_is_stubbed(context: BrowserContext, main_base: str) -> bool:
    """Mở thẳng cổng chính trong trình duyệt thử. Chỉ khi thấy trả lời của máy
    chủ giả mới được thêm cookie: nếu việc chuyển cổng không có hiệu lực, lệnh
    gửi cookie sẽ tới máy chủ thật."""
    page = context.new_page()
    try:
        response = page.goto(main_base + STUB_PING_PATH, wait_until="commit", timeout=15000)
        return response is not None and response.text().strip() == STUB_PING_BODY
    except Exception:  # noqa: BLE001 — lỗi nào cũng nghĩa là chưa chứng minh được
        return False
    finally:
        page.close()


def summarize(args: argparse.Namespace, runs: list[dict[str, Any]], stub: Optional[StubMain]) -> dict[str, Any]:
    connected = [r["timeline"]["connect:success"] for r in runs if "connect:success" in r["timeline"]]
    summary: dict[str, Any] = {
        "label": args.label,
        "video_id": args.video_id,
        "with_dashboard": args.with_dashboard,
        "video_delay_ms": args.video_delay_ms,
        "cookie_hold_ms": args.cookie_hold_ms,
        "cookie_posts_held": stub.cookie_posts if stub is not None else None,
        "other_main_requests": sorted(set(stub.other_requests)) if stub is not None else None,
        "runs": len(runs),
        "connected": len(connected),
        "panel_missing": sum(1 for r in runs if not r["panel"]),
    }
    if connected:
        summary.update(
            p50_ms=percentile(connected, 0.5),
            p90_ms=percentile(connected, 0.9),
            max_ms=max(connected),
            min_ms=min(connected),
        )
    return summary


def run(args: argparse.Namespace) -> int:
    url = f"https://www.youtube.com/watch?v={args.video_id}"
    main_base = f"http://127.0.0.1:{args.port}"
    sidecar_base = f"http://127.0.0.1:{args.port - 1}"
    html = fixture_html(args.video_delay_ms)
    stub: Optional[StubMain] = None
    extra_args: list[str] = []
    if args.cookie_hold_ms is not None:
        stub = StubMain(args.cookie_hold_ms / 1000.0)
        stub.start()
        extra_args.append(f"--host-resolver-rules=MAP 127.0.0.1:{args.port} 127.0.0.1:{stub.port}")
    profile_dir = tempfile.mkdtemp(prefix="ls-time-to-dub-")
    runs: list[dict[str, Any]] = []

    def fulfill(route: Route) -> None:
        route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)

    try:
        with sync_playwright() as playwright:
            context = launch(playwright, profile_dir, args.headed, extra_args)
            context.route(WATCH_URL, fulfill)
            if stub is not None:
                if not main_port_is_stubbed(context, main_base):
                    print("ABORT: cổng chính chưa được chuyển sang máy chủ giả; không thêm cookie.", flush=True)
                    context.close()
                    return 2
                context.add_cookies([{"name": "ls_probe", "value": "1", "domain": ".youtube.com", "path": "/"}])
            dashboard = None
            if args.with_dashboard:
                dashboard = context.new_page()
                dashboard.goto(main_base + "/", wait_until="commit", timeout=120000)
                dashboard.wait_for_timeout(args.dashboard_warmup_s * 1000)
            for index in range(args.runs):
                main_ms = probe_ms(main_base + "/api/jobs/active") if args.probe_main else None
                sidecar_ms = probe_ms(sidecar_base + "/healthz")
                seen = measure_once(context, url, args.timeout_s)
                runs.append({"run": index + 1, "main_ms": main_ms, "sidecar_ms": sidecar_ms, **seen})
                timeline = seen["timeline"]
                cells = " ".join(f"{event}={format_ms(timeline.get(event))}" for event in REPORT_EVENTS)
                print(
                    f"run {index + 1:>2}: {cells} | main={format_ms(main_ms)}ms "
                    f"sidecar={format_ms(sidecar_ms)}ms | {seen['status']!r}",
                    flush=True,
                )
            if dashboard is not None:
                dashboard.close()
            context.close()
    finally:
        if stub is not None:
            stub.stop()
        shutil.rmtree(profile_dir, ignore_errors=True)

    summary = summarize(args, runs, stub)
    print("SUMMARY " + json.dumps(summary, ensure_ascii=False), flush=True)
    if args.label:
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        out_path = RESULTS_DIR / f"{args.label}_{time.strftime('%Y%m%d_%H%M%S')}.json"
        out_path.write_text(json.dumps({"summary": summary, "runs": runs}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"SAVED {out_path}", flush=True)
    return 0 if summary["connected"] else 1


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--video-id", required=True, help="Mã video YouTube đã có bản lồng tiếng trên máy")
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--port", type=int, default=8899, help="Cổng máy chủ chính")
    parser.add_argument("--timeout-s", type=float, default=60.0, help="Hạn chờ mỗi lần đo")
    parser.add_argument("--video-delay-ms", type=int, default=0, help="Gắn thẻ <video> muộn bấy nhiêu mili giây")
    parser.add_argument("--cookie-hold-ms", type=int, default=None, help="Có cookie và giữ lệnh gửi cookie bấy nhiêu mili giây (0 = trả lời ngay)")
    parser.add_argument("--with-dashboard", action="store_true", help="Mở trang quản trị trong cùng trình duyệt khi đo")
    parser.add_argument("--dashboard-warmup-s", type=int, default=8)
    parser.add_argument("--no-probe-main", dest="probe_main", action="store_false", help="Không đo độ trễ máy chủ chính trước mỗi lượt")
    parser.add_argument("--headed", action="store_true", help="Hiện cửa sổ trình duyệt")
    parser.add_argument("--label", default="", help="Nhãn kết quả; có nhãn thì lưu JSON vào temp_runs/time_to_dub/")
    return parser.parse_args(argv)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(run(parse_args(sys.argv[1:])))
