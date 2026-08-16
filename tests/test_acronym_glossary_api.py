"""Tests for GET/POST /api/acronym-glossary — the user-managed acronym
pronunciation dictionary that fixes TTS mispronouncing English acronyms
(e.g. "AI" read as if it were the number 150)."""

import json

from fastapi.testclient import TestClient

from app import main


client = TestClient(main.app)


def test_get_acronym_glossary_returns_defaults_when_no_custom_file(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "BASE_DIR", str(tmp_path))

    resp = client.get("/api/acronym-glossary")

    assert resp.status_code == 200
    data = resp.json()
    entries = {e["acronym"]: e for e in data["glossary"]}
    assert entries["AI"]["phonetic"] == "êi ai"
    assert entries["AI"]["is_custom"] is False
    assert entries["CLI"]["is_custom"] is False


def test_get_acronym_glossary_flags_custom_entries(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "BASE_DIR", str(tmp_path))
    (tmp_path / "custom_acronym_glossary.json").write_text(
        json.dumps({"AI": "ây ai rieng", "API": "ây pi ai"}, ensure_ascii=False),
        encoding="utf-8",
    )

    resp = client.get("/api/acronym-glossary")

    assert resp.status_code == 200
    entries = {e["acronym"]: e for e in resp.json()["glossary"]}
    assert entries["AI"]["phonetic"] == "ây ai rieng"
    assert entries["AI"]["is_custom"] is True
    assert entries["API"]["is_custom"] is True
    assert entries["CLI"]["is_custom"] is False  # untouched default


def test_post_acronym_glossary_save_creates_new_entry(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "BASE_DIR", str(tmp_path))

    resp = client.post(
        "/api/acronym-glossary/save",
        json={"acronym": "API", "phonetic": "ây pi ai"},
    )

    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    saved = json.loads((tmp_path / "custom_acronym_glossary.json").read_text(encoding="utf-8"))
    assert saved == {"API": "ây pi ai"}


def test_post_acronym_glossary_save_overrides_existing_custom_entry(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "BASE_DIR", str(tmp_path))
    (tmp_path / "custom_acronym_glossary.json").write_text(
        json.dumps({"API": "cu"}, ensure_ascii=False), encoding="utf-8"
    )

    resp = client.post(
        "/api/acronym-glossary/save",
        json={"acronym": "API", "phonetic": "moi"},
    )

    assert resp.status_code == 200
    saved = json.loads((tmp_path / "custom_acronym_glossary.json").read_text(encoding="utf-8"))
    assert saved["API"] == "moi"


def test_post_acronym_glossary_save_rejects_empty_fields(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "BASE_DIR", str(tmp_path))

    resp = client.post("/api/acronym-glossary/save", json={"acronym": "", "phonetic": "x"})
    assert resp.status_code == 400

    resp = client.post("/api/acronym-glossary/save", json={"acronym": "AI", "phonetic": ""})
    assert resp.status_code == 400


def test_post_acronym_glossary_delete_removes_custom_entry(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "BASE_DIR", str(tmp_path))
    (tmp_path / "custom_acronym_glossary.json").write_text(
        json.dumps({"API": "ây pi ai"}, ensure_ascii=False), encoding="utf-8"
    )

    resp = client.post("/api/acronym-glossary/delete", json={"acronym": "API"})

    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
    saved = json.loads((tmp_path / "custom_acronym_glossary.json").read_text(encoding="utf-8"))
    assert "API" not in saved


def test_post_acronym_glossary_delete_404s_for_unmodified_default(monkeypatch, tmp_path):
    """A default entry ("AI") that was never overridden isn't in the custom
    file at all — deleting it 404s rather than silently no-oping, matching
    the existing /api/voices/delete convention for unknown names."""
    monkeypatch.setattr(main, "BASE_DIR", str(tmp_path))

    resp = client.post("/api/acronym-glossary/delete", json={"acronym": "AI"})

    assert resp.status_code == 404


def test_post_acronym_glossary_delete_rejects_empty_acronym(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "BASE_DIR", str(tmp_path))

    resp = client.post("/api/acronym-glossary/delete", json={"acronym": ""})

    assert resp.status_code == 400
