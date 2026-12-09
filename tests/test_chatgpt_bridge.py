"""Cầu nối "Dịch lô bằng ChatGPT": server chia file xuất thành từng đợt."""
from fastapi.testclient import TestClient

from app import chatgpt_bridge, main, routes_linkedin_translate
from app import linkedin_translate_batches as batches
from tests.test_translate_list_batch import _URL_A, _URL_B, _segments

client = TestClient(main.app)


def _lines(n_per_video, videos=2):
    lines, n = [], 0
    for v in range(videos):
        lines.append(f"<<< BÀI {v + 1}/{videos}: V{v} — dòng {n + 1}-{n + n_per_video} >>>")
        for _ in range(n_per_video):
            n += 1
            lines.append(f"[{n}] english {n}")
    return lines


def test_chunks_cover_every_line_once_and_never_end_on_a_marker():
    chunks = chatgpt_bridge.build_chunks(_lines(7), max_lines=5)

    numbers = [n for c in chunks for n in c["numbers"]]
    assert numbers == list(range(1, 15))
    assert [c["count"] for c in chunks] == [5, 5, 4]
    # Mốc của video 2 (trước câu [8]) đi cùng câu [8], không bị bỏ ở cuối đợt 1.
    assert "<<< BÀI 2/2" in chunks[1]["prompt"] and "<<< BÀI 2/2" not in chunks[0]["prompt"]
    assert chunks[0]["source"]["3"] == "english 3"
    # Mỗi đợt tự đủ hướng dẫn, nêu đúng khoảng số.
    assert "từ [11] đến [14]" in chunks[2]["prompt"] and "```text" in chunks[2]["prompt"]


def test_chunks_respect_char_budget():
    long_lines = [f"[{i}] " + "x" * 300 for i in range(1, 11)]
    chunks = chatgpt_bridge.build_chunks(long_lines, max_lines=100, max_chars=1000)
    assert all(c["count"] <= 3 for c in chunks)
    assert sum(c["count"] for c in chunks) == 10


def _export(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)

    async def fake_segment(url, *a, **k):
        return _segments(2, "A") if url == _URL_A else _segments(3, "B")

    monkeypatch.setattr(routes_linkedin_translate, "_segment_one_lecture", fake_segment)
    batch_id = client.post("/api/translate-batch/export-urls", json={"urls": [_URL_A, _URL_B]}).json()["course_id"]
    return output_dir, batch_id


def test_chatgpt_chunks_endpoint_serves_exported_lines(monkeypatch, tmp_path):
    _, batch_id = _export(monkeypatch, tmp_path)

    body = client.get(f"/api/translate-batch/{batch_id}/chatgpt-chunks").json()

    assert body["total_segments"] == 5 and body["prefill_text"] == ""
    assert [n for c in body["chunks"] for n in c["numbers"]] == [1, 2, 3, 4, 5]


def test_done_videos_are_prefilled_not_sent_to_chatgpt_again(monkeypatch, tmp_path):
    output_dir, batch_id = _export(monkeypatch, tmp_path)
    lecture_id = batches.load_translate_batch(output_dir, batch_id)["lectures"][0]["lecture_id"]
    batches.set_lecture_translation(output_dir, batch_id, lecture_id, "[1] Một.\n[2] Hai.")
    batches.set_lecture_status(output_dir, batch_id, lecture_id, "done", sync_id="s1")

    body = client.get(f"/api/translate-batch/{batch_id}/chatgpt-chunks").json()

    assert [n for c in body["chunks"] for n in c["numbers"]] == [3, 4, 5]
    assert body["prefill_text"] == "[1] Một.\n[2] Hai." and body["prefilled_count"] == 2


def test_batch_exported_before_this_feature_asks_for_reexport(monkeypatch, tmp_path):
    output_dir, batch_id = _export(monkeypatch, tmp_path)
    state = batches.load_translate_batch(output_dir, batch_id)
    state.pop("export_lines")
    batches.save_translate_batch(output_dir, state)

    response = client.get(f"/api/translate-batch/{batch_id}/chatgpt-chunks")

    assert response.status_code == 409 and "Xuất" in response.json()["detail"]
    assert client.get("/api/translate-batch/khong-co/chatgpt-chunks").status_code == 404
