# Dashboard Cookies and ETA Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the dashboard create a server-side `cookies.txt` from a logged-in local FPT Udemy browser session, while showing elapsed time and ETA during long download/dubbing jobs.

**Architecture:** Add a focused `app/cookies.py` module for CDP target discovery, Udemy cookie extraction, Netscape cookie writing, and safe metadata. Add a focused `app/progress.py` module for yt-dlp ETA parsing and duration labels. Wire both into `app/main.py`, `app/downloader.py`, `app/dubbing.py`, and the static dashboard without exposing cookie values to the browser.

**Tech Stack:** Python 3.11, FastAPI, `websocket-client`, yt-dlp, SSE, static HTML/CSS/JS, pytest-style tests.

---

## File Map

- Create `app/cookies.py`: CDP status, cookie export, safe metadata, Netscape writer.
- Create `app/progress.py`: yt-dlp progress parser, elapsed/ETA helpers, Vietnamese duration labels.
- Create `tests/test_cookies.py`: unit tests for Udemy target filtering, safe metadata, cookie writer, and export with fake CDP.
- Create `tests/test_progress.py`: unit tests for ETA parsing and labels.
- Create `tests/test_main_cookie_api.py`: API tests for `/api/cookies/status`, `/api/cookies/export`, and `/api/jobs` cookie selection.
- Modify `app/main.py`: cookie endpoints, `cookie_ref` job flow, safe no-cookie error, elapsed/ETA SSE fields.
- Modify `app/downloader.py`: use progress parser, emit ETA metadata, accept optional user-agent.
- Modify `app/dubbing.py`: emit segment counts for ETA, tolerate progress callbacks with metadata.
- Modify `app/static/index.html`: cookie generation controls and ETA fields.
- Modify `app/static/app.js`: call cookie status/export endpoints, submit `cookie_ref`, render elapsed/ETA.
- Modify `app/static/style.css`: styles for cookie controls and progress stats.
- Modify `.ccg/tasks/dashboard-cookies-export-ui/review.md`: write review summary after verification.

---

### Task 1: Cookie Export Module

**Files:**
- Create: `tests/test_cookies.py`
- Create: `app/cookies.py`

- [ ] **Step 1: Write failing tests**

```python
from app.cookies import (
    build_cookie_metadata,
    find_udemy_target,
    write_netscape_cookies,
    export_udemy_cookies,
)

def test_find_udemy_target_ignores_non_udemy_fallback():
    targets = [
        {"type": "page", "url": "https://example.com", "webSocketDebuggerUrl": "ws://x"},
        {"type": "page", "url": "https://fpt.udemy.com/course/a/learn/lecture/1", "webSocketDebuggerUrl": "ws://u", "title": "Udemy"},
    ]
    assert find_udemy_target(targets)["webSocketDebuggerUrl"] == "ws://u"

def test_cookie_metadata_never_includes_values():
    metadata = build_cookie_metadata([
        {"domain": ".udemy.com", "name": "access_token", "value": "secret", "expires": 2000000000},
        {"domain": "fpt.udemy.com", "name": "sessionid", "value": "secret2", "expires": 0},
    ])
    assert metadata["cookie_count"] == 2
    assert metadata["domains"] == [".udemy.com", "fpt.udemy.com"]
    assert "secret" not in str(metadata)

def test_write_netscape_cookies(tmp_path):
    path = tmp_path / "cookies.txt"
    count = write_netscape_cookies([
        {"domain": ".udemy.com", "path": "/", "secure": True, "expires": 2000000000, "name": "a", "value": "b"}
    ], path)
    assert count == 1
    text = path.read_text(encoding="utf-8")
    assert "# Netscape HTTP Cookie File" in text
    assert ".udemy.com\tTRUE\t/\tTRUE\t2000000000\ta\tb" in text

def test_export_udemy_cookies_uses_fake_cdp(tmp_path):
    class FakeResponse:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self):
            return b'[{"type":"page","url":"https://fpt.udemy.com/","title":"FPT Udemy","webSocketDebuggerUrl":"ws://tab"}]'

    class FakeWs:
        def __init__(self):
            self.messages = [
                '{"result":{"result":{"value":"UA"}}}',
                '{"result":{}}',
                '{"result":{"cookies":[{"domain":"fpt.udemy.com","path":"/","secure":true,"expires":2000000000,"name":"sid","value":"secret"}]}}',
            ]
        def send(self, _): pass
        def recv(self): return self.messages.pop(0)
        def close(self): pass

    result = export_udemy_cookies(
        tmp_path,
        opener=lambda *_args, **_kwargs: FakeResponse(),
        ws_factory=lambda *_args, **_kwargs: FakeWs(),
        ref_factory=lambda: "abc123",
    )
    assert result.cookie_ref == "abc123"
    assert result.cookie_count == 1
    assert result.user_agent == "UA"
    assert (tmp_path / "cookies_abc123.txt").exists()
    assert "secret" not in str(result.to_public_dict())
```

- [ ] **Step 2: Run tests to verify RED**

Run: `python -m pytest tests/test_cookies.py -q`
Expected: import failure for `app.cookies`.

- [ ] **Step 3: Implement `app/cookies.py` minimally**

Create dataclasses `CookieExportResult` and `CookieStatus`, functions `find_udemy_target`, `build_cookie_metadata`, `write_netscape_cookies`, `check_cdp_status`, and `export_udemy_cookies`. Filter only `udemy.com` and `fpt.udemy.com`, never fall back to a random tab.

- [ ] **Step 4: Run tests to verify GREEN**

Run: `python -m pytest tests/test_cookies.py -q`
Expected: all cookie tests pass.

---

### Task 2: Progress and ETA Helpers

**Files:**
- Create: `tests/test_progress.py`
- Create: `app/progress.py`

- [ ] **Step 1: Write failing tests**

```python
from app.progress import format_duration_vi, parse_ytdlp_progress_line, estimate_eta_seconds

def test_parse_ytdlp_progress_line_extracts_percent_speed_and_eta():
    parsed = parse_ytdlp_progress_line("[download]  45.2% of ~500.00MiB at 4.00MiB/s ETA 00:30")
    assert parsed["download_percent"] == 45.2
    assert parsed["download_speed"] == "4.00MiB/s"
    assert parsed["eta_seconds"] == 30

def test_estimate_eta_seconds_uses_observed_progress_rate():
    assert estimate_eta_seconds(progress=25, elapsed_seconds=60) == 180

def test_format_duration_vi_uses_ranges_for_long_waits():
    assert format_duration_vi(None) == "Dang uoc tinh..."
    assert format_duration_vi(75) == "Con khoang 1-2 phut"
    assert format_duration_vi(900) == "Con khoang 15-18 phut"
```

- [ ] **Step 2: Run tests to verify RED**

Run: `python -m pytest tests/test_progress.py -q`
Expected: import failure for `app.progress`.

- [ ] **Step 3: Implement `app/progress.py` minimally**

Add ETA parsing for yt-dlp lines, observed-rate ETA fallback, and Vietnamese labels without fake second-level precision.

- [ ] **Step 4: Run tests to verify GREEN**

Run: `python -m pytest tests/test_progress.py -q`
Expected: all progress tests pass.

---

### Task 3: API Wiring

**Files:**
- Create: `tests/test_main_cookie_api.py`
- Modify: `app/main.py`
- Modify: `app/downloader.py`
- Modify: `app/dubbing.py`

- [ ] **Step 1: Write failing API tests**

```python
from fastapi.testclient import TestClient
from app import main

client = TestClient(main.app)

def test_cookie_status_endpoint_returns_safe_status(monkeypatch):
    monkeypatch.setattr(main, "check_cdp_status", lambda: type("S", (), {"to_public_dict": lambda self: {"cdp_available": True, "udemy_tab_found": True, "message": "ok"}})())
    response = client.get("/api/cookies/status")
    assert response.status_code == 200
    assert response.json()["udemy_tab_found"] is True

def test_cookie_export_endpoint_returns_ref_without_cookie_value(monkeypatch, tmp_path):
    main.cookie_refs.clear()
    monkeypatch.setattr(main, "COOKIES_DIR", str(tmp_path))
    class Result:
        cookie_ref = "ref1"
        filepath = str(tmp_path / "cookies_ref1.txt")
        user_agent = "UA"
        def to_public_dict(self):
            return {"cookie_ref": "ref1", "cookie_count": 1, "domains": ["fpt.udemy.com"]}
    monkeypatch.setattr(main, "export_udemy_cookies", lambda output_dir: Result())
    response = client.post("/api/cookies/export")
    assert response.status_code == 200
    assert response.json()["cookie_ref"] == "ref1"
    assert "secret" not in response.text
    assert main.cookie_refs["ref1"]["user_agent"] == "UA"

def test_create_job_requires_cookie_ref_or_upload(monkeypatch):
    response = client.post("/api/jobs", data={"url": "https://fpt.udemy.com/course/a/learn/lecture/1"})
    assert response.status_code == 400
    assert "cookies" in response.json()["detail"].lower()
```

- [ ] **Step 2: Run tests to verify RED**

Run: `python -m pytest tests/test_main_cookie_api.py -q`
Expected: missing `/api/cookies/*` routes or missing `cookie_refs`.

- [ ] **Step 3: Implement API wiring**

Add cookie routes, in-memory `cookie_refs`, `cookie_ref` handling in `/api/jobs`, no first `.txt` fallback, and `Job` elapsed/ETA fields.

- [ ] **Step 4: Wire downloader/dubbing metadata**

Use `parse_ytdlp_progress_line()` in `app/downloader.py`; accept optional `user_agent`; let callbacks accept `meta=None`. Emit segment totals from `app/dubbing.py`.

- [ ] **Step 5: Run API and helper tests**

Run: `python -m pytest tests/test_cookies.py tests/test_progress.py tests/test_main_cookie_api.py -q`
Expected: all focused tests pass.

---

### Task 4: Dashboard UI

**Files:**
- Modify: `app/static/index.html`
- Modify: `app/static/app.js`
- Modify: `app/static/style.css`

- [ ] **Step 1: Add cookie controls**

Add buttons `cookieCheckBtn` and `cookieExportBtn`, status region `cookieStatus`, and keep `cookiesInput` upload fallback.

- [ ] **Step 2: Add frontend behavior**

Add `currentCookieRef`, `checkCookieStatus()`, `exportCookies()`, append `cookie_ref` on submit when present, and clear cookie ref when a manual file is selected.

- [ ] **Step 3: Add ETA display**

Add `elapsedTime`, `etaTime`, and `progressStats`; update them from SSE fields `elapsed_seconds`, `eta_seconds`, and `eta_label`.

- [ ] **Step 4: Add responsive styles**

Add cookie panel states, status colors, secondary/ghost button layout, and progress stat styles with mobile wrapping.

- [ ] **Step 5: Smoke check static references**

Run: `python -m pytest tests/test_cookies.py tests/test_progress.py tests/test_main_cookie_api.py -q`
Expected: tests still pass after UI edits.

---

### Task 5: Verification and Review

**Files:**
- Modify: `.ccg/tasks/dashboard-cookies-export-ui/review.md`
- Move task folder to archive if possible.

- [ ] **Step 1: Full verification**

Run: `python -m pytest tests/test_cookies.py tests/test_progress.py tests/test_main_cookie_api.py -q`
Expected: all focused tests pass.

- [ ] **Step 2: Start local server**

Run: `python -m uvicorn app.main:app --host 127.0.0.1 --port 8899`
Expected: server starts and dashboard is available at `http://127.0.0.1:8899/`.

- [ ] **Step 3: External CCG review**

Run Codex and Claude reviewer wrappers on the code diff/current files. If Claude remains unavailable, record the failure in `review.md` and use the successful review plus local verification.

- [ ] **Step 4: Archive CCG task**

If git is available, move `.ccg/tasks/dashboard-cookies-export-ui` to `.ccg/tasks/archive/2026-06/` and commit. If git is not available, archive by moving the folder and note that commit was impossible because this workspace is not a git repository.

---

## Self-Review

- Spec coverage: cookie generation, manual fallback, cookie secrecy, Docker/CDP constraints, ETA/elapsed display, and no silent waiting are covered.
- Placeholder scan: no TBD/TODO/later instructions remain.
- Type consistency: `cookie_ref`, `eta_seconds`, `elapsed_seconds`, and `eta_label` are used consistently across backend and frontend.
