from pathlib import Path


STATIC_DIR = Path("app/static")


def test_dashboard_has_cookie_export_and_eta_elements():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")

    assert 'id="cookieCheckBtn"' in html
    assert 'id="cookieExportBtn"' in html
    assert 'id="cookieStatus"' in html
    assert 'id="elapsedTime"' in html
    assert 'id="etaTime"' in html


def test_frontend_submits_cookie_ref_and_formats_eta():
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert "currentCookieRef" in script
    assert "exportCookies" in script
    assert "formData.append('cookie_ref'" in script
    assert "formatDuration" in script


def test_frontend_auto_selects_live_sync_for_udemy_links():
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert "isUdemyLink" in script
    assert "autoSelectOutputModeForUrl" in script
    assert "outputModeTouched" in script
    assert "setOutputMode('live_sync')" in script


def test_styles_include_cookie_panel_and_progress_stats():
    css = (STATIC_DIR / "style.css").read_text(encoding="utf-8")

    assert ".cookie-panel" in css
    assert ".cookie-status" in css
    assert ".progress-stats" in css
