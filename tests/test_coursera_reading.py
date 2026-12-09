"""Bai DOC Coursera (/supplement/) -> chu tieng Anh [n] -> ban dich -> mp3 giong Viet.

Khong goi mang that: CML mau duoi day cat tu phan hoi that cua
onDemandSupplements.v1 (khoa fundamentals-of-ai-agents-using-rag-and-langchain,
2026-10-16) — doan van, tieu de, danh sach, bang, khoi code va anh nhung.
"""
import asyncio
import os
from unittest.mock import patch

import pytest
from pydub import AudioSegment

from app.coursera_reading import (
    CourseraReading,
    ReadingLine,
    build_export_text,
    cml_to_lines,
    fetch_reading_sync,
    parse_translation,
    split_for_tts,
)
from app.reading_dub import plan_cues, render_reading_mp3
from app.sources import parse_coursera_lecture, parse_coursera_supplement

SUPPLEMENT_URL = (
    "https://www.coursera.org/learn/fundamentals-of-ai-agents-using-rag-and-langchain"
    "/supplement/e134Q/specialization-overview"
)

CML = (
    '<co-content>'
    '<text variant="body1">The knowledge of generative AI is integral. This specialization focuses '
    'on <strong>LLMs</strong>.</text>'
    '<heading level="2" variant="h2semibold"><strong>Who should take this specialization?</strong></heading>'
    '<list bulletType="bullets"><li><text>One graded assessment.</text></li>'
    '<li><text>Hands-on project:  a peer-graded project.</text></li></list>'
    '<img assetId="_VNIwZfaRMCmFXjnXdF23A" />'
    '<table rows="2" columns="2"><thead><tr><th><text>AI System type</text></th>'
    '<th><text>Process</text></th></tr></thead>'
    '<tr><td><text><strong>Single LLM</strong></text></td><td><text>Input → LLM → Output</text></td></tr>'
    '</table>'
    '<code language="python">class WeatherAgent:\n    pass</code>'
    '<text variant="body1">Good luck!</text>'
    '</co-content>'
)


# --- nhan dien URL --------------------------------------------------------------

def test_parse_supplement_url():
    assert parse_coursera_supplement(SUPPLEMENT_URL) == (
        "fundamentals-of-ai-agents-using-rag-and-langchain", "e134Q",
    )


def test_supplement_url_is_not_a_lecture_and_vice_versa():
    lecture = SUPPLEMENT_URL.replace("/supplement/", "/lecture/")
    assert parse_coursera_lecture(SUPPLEMENT_URL) is None
    assert parse_coursera_supplement(lecture) is None


def test_supplement_path_on_other_host_is_ignored():
    assert parse_coursera_supplement("https://example.com/learn/x/supplement/abc/y") is None


# --- CML -> dong doc ------------------------------------------------------------

def test_cml_to_lines_keeps_reading_order_and_kinds():
    lines, asset_ids = cml_to_lines(CML)
    assert [(l.kind, l.text) for l in lines] == [
        ("para", "The knowledge of generative AI is integral. This specialization focuses on LLMs."),
        ("heading", "Who should take this specialization?"),
        ("item", "One graded assessment."),
        ("item", "Hands-on project: a peer-graded project."),
        ("row", "AI System type: Single LLM. Process: Input → LLM → Output."),
        ("para", "Good luck!"),
    ]
    assert asset_ids == ["_VNIwZfaRMCmFXjnXdF23A"]


def test_cml_code_blocks_are_not_read_aloud():
    lines, _ = cml_to_lines(CML)
    assert not any("WeatherAgent" in l.text for l in lines)


def test_cml_invalid_xml_falls_back_to_plain_text():
    lines, assets = cml_to_lines("<co-content><text>Broken & unescaped</text>")
    assert [l.text for l in lines] == ["Broken & unescaped"]
    assert assets == []


# --- chia cau cho TTS -----------------------------------------------------------

def test_split_for_tts_short_text_is_one_chunk():
    assert split_for_tts("Xin chào các bạn.") == ["Xin chào các bạn."]


def test_split_for_tts_packs_sentences_under_limit():
    text = "Câu một khá ngắn. Câu hai cũng ngắn. Câu ba dài hơn một chút nữa."
    chunks = split_for_tts(text, max_chars=40)
    assert all(len(c) <= 40 for c in chunks)
    assert " ".join(chunks) == text


def test_split_for_tts_breaks_a_sentence_without_punctuation():
    text = " ".join(["từ"] * 120)  # ~360 ky tu, khong dau cau
    chunks = split_for_tts(text, max_chars=100)
    assert all(0 < len(c) <= 100 for c in chunks)
    assert " ".join(chunks) == text


# --- xuat / nhap ban dich -------------------------------------------------------

def _reading(lines):
    return CourseraReading(
        course_slug="c", item_id="e134Q", title="Specialization Overview",
        lines=tuple(ReadingLine(text=t, kind="para") for t in lines), media=(),
    )


def test_export_text_numbers_every_line():
    text = build_export_text(_reading(["First.", "Second."]))
    assert "[1] First." in text and "[2] Second." in text


def test_parse_translation_numbered_reports_missing():
    lines, missing = parse_translation("[1] Một.\n\n[3] Ba.", expected=3)
    assert lines == ["Một.", "", "Ba."]
    assert missing == [2]


def test_parse_translation_plain_lines_when_no_numbers():
    # Ban dich tu nguon khac (vd API audio->chu cua ban, khong co [n]).
    lines, missing = parse_translation("Đoạn một.\n\n  Đoạn hai.  \n", expected=0)
    assert lines == ["Đoạn một.", "Đoạn hai."]
    assert missing == []


def test_parse_translation_numbered_without_export_keeps_order():
    lines, missing = parse_translation("[2] Hai.\n[1] Một.", expected=0)
    assert lines == ["Một.", "Hai."]
    assert missing == []


# --- goi API (gia lap) ----------------------------------------------------------

def _fake_get_json(url, cookies_file=None, user_agent=None):
    if "onDemandCourseMaterials.v2" in url:
        return {
            "elements": [{"id": "COURSE-ID"}],
            "linked": {"onDemandCourseMaterialItems.v2": [
                {"id": "e134Q", "name": "Specialization Overview"},
            ]},
        }
    if "onDemandSupplements.v1/COURSE-ID~e134Q" in url:
        return {"linked": {"openCourseAssets.v1": [
            {"typeName": "cml", "definition": {"dtdId": "supplement/1", "value": CML}},
        ]}}
    if "assets.v1" in url:
        assert "_VNIwZfaRMCmFXjnXdF23A" in url
        return {"elements": [
            {"id": "_VNIwZfaRMCmFXjnXdF23A", "typeName": "image", "fileExtension": "png",
             "name": "single-LLM-features.png", "url": {"url": "https://cdn/x.png"}},
        ]}
    raise AssertionError("unexpected url " + url)


def test_fetch_reading_sync_builds_title_lines_and_skips_images():
    with patch("app.coursera_reading._get_json", side_effect=_fake_get_json):
        reading = fetch_reading_sync(SUPPLEMENT_URL)
    assert reading.title == "Specialization Overview"
    assert reading.item_id == "e134Q"
    assert len(reading.lines) == 6
    assert reading.media == ()  # anh khong phai media de tai


def test_fetch_reading_sync_lists_embedded_audio():
    def with_audio(url, cookies_file=None, user_agent=None):
        if "assets.v1" in url:
            return {"elements": [
                {"id": "_VNIwZfaRMCmFXjnXdF23A", "typeName": "audio", "fileExtension": "mp3",
                 "name": "talk.mp3", "url": {"url": "https://cdn/talk.mp3"}},
            ]}
        return _fake_get_json(url)

    with patch("app.coursera_reading._get_json", side_effect=with_audio):
        reading = fetch_reading_sync(SUPPLEMENT_URL)
    assert [(m.name, m.url) for m in reading.media] == [("talk.mp3", "https://cdn/talk.mp3")]


def test_fetch_reading_sync_rejects_non_supplement_url():
    with pytest.raises(ValueError):
        fetch_reading_sync(SUPPLEMENT_URL.replace("/supplement/", "/lecture/"))


# --- ke hoach doc + render mp3 --------------------------------------------------

def test_plan_cues_splits_long_lines_and_pauses_longer_after_headings():
    long_para = "Câu một. " * 60
    cues = plan_cues(["Tiêu đề", long_para.strip(), "Kết."], ["heading", "para", "para"])
    assert cues[0].text == "Tiêu đề"
    assert cues[0].pause_after_ms > cues[-1].pause_after_ms or cues[-1].pause_after_ms == 0
    para_cues = [c for c in cues if c.line_index == 1]
    assert len(para_cues) > 1
    # trong cung mot doan nghi ngan hon giua hai doan
    assert para_cues[0].pause_after_ms < para_cues[-1].pause_after_ms


def test_plan_cues_skips_blank_lines():
    cues = plan_cues(["Một.", "", "Ba."], ["para", "para", "para"])
    assert [c.line_index for c in cues] == [0, 2]


def test_render_reading_mp3_concatenates_cues_in_order(tmp_path):
    import app.dub_helpers  # noqa: F401  (import gan ffmpeg cho pydub)

    calls = []

    async def fake_synth(text, outfile, **kwargs):
        calls.append((text, kwargs.get("voice_name")))
        AudioSegment.silent(duration=300).export(outfile, format="wav")
        return True

    cues = plan_cues(["Một.", "Hai."], ["para", "para"])
    out = tmp_path / "out.mp3"
    progress = []
    result = asyncio.run(render_reading_mp3(
        cues, str(out), str(tmp_path / "work"), voice="Ngọc Huyền",
        synth=fake_synth, on_progress=lambda done, total: progress.append((done, total)),
    ))
    assert out.is_file()
    assert result["failed"] == []
    assert sorted(t for t, _ in calls) == ["Hai.", "Một."]
    assert all(v == "Ngọc Huyền" for _, v in calls)
    assert progress[-1] == (2, 2)
    assert not os.path.exists(tmp_path / "work")  # file tam da don


def test_render_reading_mp3_fails_when_every_cue_fails(tmp_path):
    async def broken(text, outfile, **kwargs):
        return False

    with pytest.raises(RuntimeError):
        asyncio.run(render_reading_mp3(
            plan_cues(["Một."], ["para"]), str(tmp_path / "o.mp3"), str(tmp_path / "w"),
            voice=None, synth=broken,
        ))


# --- API -----------------------------------------------------------------------

@pytest.fixture
def api(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from app import main, routes_reading

    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path / "output"))
    monkeypatch.setattr(routes_reading, "_states", {})
    monkeypatch.setattr(routes_reading, "_tasks", {})
    monkeypatch.setattr("app.coursera_reading._get_json", _fake_get_json)
    return TestClient(main.app), routes_reading


def test_create_job_rejects_reading_url_with_pointer_to_panel(api):
    client, _ = api
    res = client.post("/api/jobs", data={"url": SUPPLEMENT_URL})
    assert res.status_code == 400
    assert "Bài đọc Coursera" in res.json()["detail"]


def test_export_endpoint_returns_numbered_text_and_persists_state(api, tmp_path):
    client, _ = api
    body = client.post("/api/reading/export", json={"url": SUPPLEMENT_URL}).json()
    assert body["title"] == "Specialization Overview"
    assert body["total_lines"] == 6 and "[6] Good luck!" in body["export_text"]
    assert body["status"] == "exported"
    assert (tmp_path / "output" / "readings" / f"{body['reading_id']}.json").is_file()
    assert client.get(f"/api/reading/{body['reading_id']}").json()["total_lines"] == 6


def test_export_endpoint_rejects_lecture_url(api):
    client, _ = api
    res = client.post("/api/reading/export", json={"url": SUPPLEMENT_URL.replace("/supplement/", "/lecture/")})
    assert res.status_code == 400


def test_dub_endpoint_blocks_translation_missing_too_many_lines(api):
    client, _ = api
    rid = client.post("/api/reading/export", json={"url": SUPPLEMENT_URL}).json()["reading_id"]
    res = client.post(f"/api/reading/{rid}/dub", json={"translation": "[1] Một.\n[2] Hai."})
    assert res.status_code == 400
    assert "Thiếu 4/6" in res.json()["detail"]


def test_dub_endpoint_starts_render_with_voice(api, monkeypatch):
    client, routes_reading = api
    seen = {}

    async def fake_run(output_dir, reading_id, cues, out_name, voice):
        seen.update(cues=len(cues), out_name=out_name, voice=voice)

    monkeypatch.setattr(routes_reading, "_run", fake_run)
    rid = client.post("/api/reading/export", json={"url": SUPPLEMENT_URL}).json()["reading_id"]
    translation = "\n".join(f"[{i}] Câu {i}." for i in range(1, 7))
    body = client.post(f"/api/reading/{rid}/dub", json={"translation": translation, "voice": "Ngọc Huyền"}).json()
    assert body["status"] in ("dubbing", "interrupted")  # tac vu gia ket thuc ngay
    assert seen == {"cues": 6, "out_name": "Specialization Overview_e134Q_vi.mp3", "voice": "Ngọc Huyền"}
