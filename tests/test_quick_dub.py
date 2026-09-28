"""Nút "Lồng tiếng 1 chạm" của extension: POST /api/quick-dub.

Người dùng chỉ bấm icon extension trên trang đang xem — server tự chọn
preset (dịch tự động, VieNeu, cache) thay vì bắt họ mở dashboard.
"""
from fastapi.testclient import TestClient

from app import main, quick_dub


client = TestClient(main.app)


def _noop_run_job(monkeypatch):
    async def noop_run_job(_job):
        return None

    monkeypatch.setattr(main, "run_job", noop_run_job)


def test_every_web_source_plays_live_on_the_page():
    for source in ("youtube", "udemy", "coursera", "facebook", "instagram", "generic"):
        assert quick_dub.choose_output_mode(source) == "live_sync"


def test_local_files_still_export_a_video():
    assert quick_dub.choose_output_mode("local") == "video"


VOICES = [
    {"name": "Ngọc Lan", "gender": "nữ"},
    {"name": "Gia Bảo", "gender": "nam"},
    {"name": "Ngọc Linh", "gender": "nữ", "is_default": True},
    {"name": "BLV Anh Quân", "gender": "nam", "is_custom": True},
]


def test_pick_voice_uses_configured_voice_per_gender(monkeypatch):
    monkeypatch.delenv("QUICK_DUB_VOICE_FEMALE", raising=False)
    monkeypatch.delenv("QUICK_DUB_VOICE_MALE", raising=False)
    assert quick_dub.pick_voice("female", VOICES) == "Ngọc Linh"
    assert quick_dub.pick_voice("male", VOICES) == "Gia Bảo"
    assert quick_dub.pick_voice(None, VOICES) is None
    assert quick_dub.pick_voice("robot", VOICES) is None


def test_pick_voice_falls_back_to_first_preset_of_that_gender(monkeypatch):
    monkeypatch.setenv("QUICK_DUB_VOICE_MALE", "Không Tồn Tại")
    voices = [v for v in VOICES if v["name"] != "Gia Bảo"]
    # Giọng custom không được chọn tự động (có thể là giọng clone riêng).
    assert quick_dub.pick_voice("male", voices) is None
    monkeypatch.setenv("QUICK_DUB_VOICE_FEMALE", "Không Tồn Tại")
    assert quick_dub.pick_voice("female", VOICES) == "Ngọc Lan"


def test_form_never_pauses_for_manual_translation():
    with_ai = quick_dub.build_quick_dub_form("youtube", ai_available=True)
    without_ai = quick_dub.build_quick_dub_form("youtube", ai_available=False)

    assert with_ai["ai_auto"] == "on"
    assert "auto_translate" not in with_ai
    assert without_ai["auto_translate"] == "on"
    assert "ai_auto" not in without_ai
    assert with_ai["use_cache"] == "on"
    assert with_ai["output_mode"] == "live_sync"


def test_quick_dub_creates_live_sync_job_for_youtube(monkeypatch):
    _noop_run_job(monkeypatch)
    monkeypatch.setattr(quick_dub, "ai_is_available", lambda: False)

    response = client.post(
        "/api/quick-dub",
        json={"url": "https://www.youtube.com/watch?v=quickDub001"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["reused"] is False
    assert body["output_mode"] == "live_sync"
    job = main.jobs[body["job"]["id"]]
    assert job.output_mode == "live_sync"
    assert job.auto_translate is True
    assert job.source == "youtube"


def test_quick_dub_plays_generic_site_live_with_chosen_voice(monkeypatch):
    _noop_run_job(monkeypatch)
    monkeypatch.setattr(quick_dub, "ai_is_available", lambda: True)
    monkeypatch.setattr(quick_dub, "pick_voice", lambda gender, _voices: "Gia Bảo" if gender == "male" else None)
    monkeypatch.setattr("app.dub_helpers.list_preset_voices", lambda: [{"name": "Gia Bảo", "gender": "nam"}])

    response = client.post(
        "/api/quick-dub",
        json={"url": "https://example.org/talks/some-video", "voice_gender": "male"},
    )

    assert response.status_code == 200
    job = main.jobs[response.json()["job"]["id"]]
    assert job.output_mode == "live_sync"
    assert job.ai_auto is True
    assert job.voice == "Gia Bảo"


def test_second_click_on_same_video_reuses_running_job(monkeypatch):
    _noop_run_job(monkeypatch)
    monkeypatch.setattr(quick_dub, "ai_is_available", lambda: False)
    url = "https://www.youtube.com/watch?v=quickDubTwice"

    first = client.post("/api/quick-dub", json={"url": url}).json()
    # noop run_job kết thúc ngay nên watchdog đã đánh dấu job lỗi — giả lập
    # job thật vẫn đang chạy.
    main.jobs[first["job"]["id"]].status = "dubbing"
    second = client.post("/api/quick-dub", json={"url": url}).json()

    assert second["reused"] is True
    assert second["job"]["id"] == first["job"]["id"]


def test_finished_job_does_not_block_a_new_click(monkeypatch):
    _noop_run_job(monkeypatch)
    monkeypatch.setattr(quick_dub, "ai_is_available", lambda: False)
    url = "https://www.youtube.com/watch?v=quickDubAgain"

    first = client.post("/api/quick-dub", json={"url": url}).json()
    main.jobs[first["job"]["id"]].status = "error"
    second = client.post("/api/quick-dub", json={"url": url}).json()

    assert second["reused"] is False
    assert second["job"]["id"] != first["job"]["id"]


def test_quick_dub_rejects_non_http_url(monkeypatch):
    _noop_run_job(monkeypatch)

    response = client.post("/api/quick-dub", json={"url": "chrome://extensions"})

    assert response.status_code == 400


def test_cookies_are_only_stored_for_platforms_that_need_login(monkeypatch):
    _noop_run_job(monkeypatch)
    monkeypatch.setattr(quick_dub, "ai_is_available", lambda: False)
    synced = []

    async def fake_sync(payload):
        synced.append(payload.url)
        return {"status": "ok"}

    monkeypatch.setattr(main, "sync_cookies_from_extension", fake_sync)
    cookie = {"domain": ".example.org", "name": "sid", "value": "x"}

    client.post(
        "/api/quick-dub",
        json={"url": "https://www.youtube.com/watch?v=quickDubCookie", "cookies": [cookie]},
    )

    assert synced == []


def test_status_reports_nothing_for_unknown_url():
    response = client.get("/api/quick-dub/status", params={"url": "https://example.org/never-dubbed"})

    assert response.status_code == 200
    assert response.json() == {"job": None}


def test_status_returns_latest_job_for_url(monkeypatch):
    _noop_run_job(monkeypatch)
    monkeypatch.setattr(quick_dub, "ai_is_available", lambda: False)
    url = "https://www.youtube.com/watch?v=quickDubStatus"
    created = client.post("/api/quick-dub", json={"url": url}).json()

    status = client.get("/api/quick-dub/status", params={"url": url}).json()

    assert status["job"]["id"] == created["job"]["id"]
