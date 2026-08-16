import pytest


@pytest.fixture(autouse=True)
def _isolate_cookies_dir(monkeypatch, tmp_path_factory):
    """Khong bao gio de test ghi vao thu muc cookies/ that cua may dev.

    `create_job` va cac endpoint export goi `record_latest()`, ghi
    `cookies/latest_cookies.json`. Test khong patch COOKIES_DIR se lam
    ban registry that bang duong dan tmp cua pytest — dung shape voi loi
    `cookies_*_shared.txt` / `perf_profile.json` da gap truoc day
    (xem CLAUDE.md). Test nao can COOKIES_DIR rieng van tu patch de len.
    """
    from app import main

    isolated = tmp_path_factory.mktemp("cookies_isolated")
    monkeypatch.setattr(main, "COOKIES_DIR", str(isolated), raising=False)
    yield
