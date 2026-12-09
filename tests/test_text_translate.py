import asyncio

import pytest
from fastapi.testclient import TestClient

from app import routes_text_translate as rtt
from app.main import app


@pytest.fixture(autouse=True)
def _clean_cache():
    rtt._cache.clear()
    yield
    rtt._cache.clear()


def test_translate_one_uses_ai_then_caches(monkeypatch):
    calls = []
    models = []

    async def fake_chat(system, user, model=None):
        calls.append(user)
        models.append(model)
        return "Xin chào"

    monkeypatch.setattr(rtt.ai_client, "is_available", lambda: True)
    monkeypatch.setattr(rtt.ai_client, "chat_text", fake_chat)

    assert asyncio.run(rtt.translate_one("Hello")) == "Xin chào"
    assert asyncio.run(rtt.translate_one("Hello")) == "Xin chào"
    assert calls == ["Hello"]
    assert models == [rtt.TRANSLATE_MODEL]
    assert rtt.TRANSLATE_MODEL == "gpt-5.4-mini"


def test_strip_added_markup_only_removes_what_source_lacks():
    assert rtt.strip_added_markup("An open-ended rectangle", "Một hình chữ nhật hở##") == "Một hình chữ nhật hở"
    assert rtt.strip_added_markup("What is a data store?", "**Kho dữ liệu** là gì?") == "Kho dữ liệu là gì?"
    assert rtt.strip_added_markup("Use **bold** here", "Dùng **đậm** ở đây") == "Dùng **đậm** ở đây"


def test_translate_one_falls_back_to_google_when_ai_fails(monkeypatch):
    async def fake_chat(system, user, model=None):
        return None

    monkeypatch.setattr(rtt.ai_client, "is_available", lambda: True)
    monkeypatch.setattr(rtt.ai_client, "chat_text", fake_chat)
    monkeypatch.setattr(rtt, "_google_translate", lambda text: "Bản Google")

    assert asyncio.run(rtt.translate_one("Hello")) == "Bản Google"


def test_translate_one_returns_none_when_everything_fails(monkeypatch):
    monkeypatch.setattr(rtt.ai_client, "is_available", lambda: False)
    monkeypatch.setattr(rtt, "_google_translate", lambda text: None)

    assert asyncio.run(rtt.translate_one("Hello")) is None
    assert rtt._cache == {}


def test_blank_text_is_returned_empty_without_calls(monkeypatch):
    monkeypatch.setattr(rtt.ai_client, "is_available", lambda: pytest.fail("no call expected"))
    assert asyncio.run(rtt.translate_one("   ")) == ""


def test_endpoint_translates_in_order_and_rejects_oversize(monkeypatch):
    async def fake_chat(system, user, model=None):
        return f"VI:{user}"

    monkeypatch.setattr(rtt.ai_client, "is_available", lambda: True)
    monkeypatch.setattr(rtt.ai_client, "chat_text", fake_chat)

    client = TestClient(app)
    ok = client.post("/api/translate-text", json={"texts": ["a", "b", "c"]})
    assert ok.status_code == 200
    assert ok.json() == {"translations": ["VI:a", "VI:b", "VI:c"]}

    too_long = client.post("/api/translate-text", json={"texts": ["x" * (rtt.MAX_CHARS + 1)]})
    assert too_long.status_code == 422
    too_many = client.post("/api/translate-text", json={"texts": ["x"] * (rtt.MAX_TEXTS + 1)})
    assert too_many.status_code == 422
