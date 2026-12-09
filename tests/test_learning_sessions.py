"""Podcast IBM Learning Sessions -> loi thoai [n] + link mp3 (app/learning_sessions.py).

Khong goi mang that: JSON mau rut gon tu API that
podcasts.skills.network/api/learning-sessions/sessions/share/nuo0alqc (2026-10-22).
"""
import json

import pytest

from app import learning_sessions as ls
from app import web_article as wa

URL = "https://learning-sessions.skills.network/view?shareId=nuo0alqc&legacy=1"
MP3 = "https://sn-core.example.com/podcasts/68cb/audio/1758-podcast.mp3?X-Amz-Signature=abc"
SESSION = {
    "title": "Considerations for Making an  Effective Architecture",
    "personas": [
        {"id": "s:persona:0", "name": "Alistair Finch", "role": "Host"},
        {"id": "s:persona:1", "name": "Alice Cook", "role": "Expert"},
    ],
    "phases": [{
        "title": "Considerations for Making an Effective Architecture",
        "segments": [
            {"script": {"persona": "s:persona:0", "translations": {
                "en": {"text": "Hello and welcome back to\n\"Systems Architecture Unpacked\"!"},
                "id": {"text": "Halo dan selamat datang kembali"}}}},
            {"script": {"persona": "s:persona:1", "translations": {"en": {"text": "Thanks, Alistair."}}}},
            {"script": {"persona": "s:persona:1", "translations": {"id": {"text": "Tidak ada bahasa Inggris"}}}},
        ],
    }],
    "assets": {"translations": {"en": {"mp3Url": MP3}, "id": {"mp3Url": "https://x/id.mp3"}}},
}


def test_parse_share_id():
    assert ls.parse_share_id(URL) == "nuo0alqc"
    assert ls.parse_share_id("https://learning-sessions.skills.network/view?legacy=1") is None
    assert ls.parse_share_id("https://example.com/view?shareId=nuo0alqc") is None
    assert ls.parse_share_id("https://learning-sessions.skills.network/view?shareId=../../x") is None


def test_session_lines_have_speaker_and_skip_missing_language():
    lines = ls.session_lines(SESSION)
    assert [(line.kind, line.text) for line in lines] == [
        ("para", 'Alistair Finch: Hello and welcome back to "Systems Architecture Unpacked"!'),
        ("para", "Alice Cook: Thanks, Alistair."),
    ]


def test_phase_titles_only_when_several_phases():
    two = {**SESSION, "phases": SESSION["phases"] * 2}
    assert ls.session_lines(two)[0].kind == "heading"


def test_session_media_is_the_english_mp3_named_after_title():
    (media,) = ls.session_media(SESSION)
    assert (media.name, media.type_name, media.url) == (
        "Considerations for Making an Effective Architecture_en.mp3", "audio", MP3)
    assert ls.session_media({"assets": {}}) == ()


def test_fetch_session_rejects_unknown_share():
    with pytest.raises(ls.LearningSessionError):
        ls.fetch_session("nope1234", lambda url: json.dumps({"message": "Not found"}))
    with pytest.raises(ls.LearningSessionError):
        ls.fetch_session("nope1234", lambda url: "<html>")


def test_fetch_article_uses_api_not_the_empty_spa(monkeypatch):
    fetched = []

    def fake_fetch_html(url, user_agent=None):
        fetched.append(url)
        return json.dumps(SESSION), url

    monkeypatch.setattr(wa, "fetch_html", fake_fetch_html)
    article = wa.fetch_article_sync(URL)
    assert fetched == [ls.API_BASE + "nuo0alqc"]
    assert article.title == "Considerations for Making an Effective Architecture"
    assert article.lines[0].kind == "heading"
    assert len(article.lines) == 3
    assert article.media[0].url == MP3
