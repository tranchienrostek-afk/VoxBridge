"""Dịch theo danh sách link / module Coursera — một file xuất, một file nhập."""
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import coursera, linkedin_translate_batch, main, routes_linkedin_translate, routes_translate_list
from app import linkedin_translate_batches as batches

client = TestClient(main.app)

_C = "https://www.coursera.org/learn/intro-to-healthcare/lecture"
_URL_A = f"{_C}/ysgBK/capitation-payment-systems-overview-and-structure"
_URL_B = f"{_C}/AU5P8/capitation-payment-systems-scope-of-capitation"
_YT_1 = "https://www.youtube.com/watch?v=aaaaaaaaaaa"
_YT_2 = "https://www.youtube.com/watch?v=bbbbbbbbbbb"


def _segments(n, tag):
    # >= 6 từ/câu và cách nhau > 900ms để merge_short/pack_segments (chạy thật) không gộp.
    return [
        {"start": i * 5.0, "end": i * 5.0 + 3.5, "text": f"{tag} sentence number {i} for testing here."}
        for i in range(n)
    ]


# ── Mục lục Coursera ─────────────────────────────────────────────────────

def _materials():
    return {
        "elements": [{"id": "COURSE1", "moduleIds": ["m1", "m2"]}],
        "linked": {
            "onDemandCourseMaterialModules.v1": [
                {"id": "m1", "name": "Module One", "lessonIds": ["l1"]},
                {"id": "m2", "name": "Module Two", "lessonIds": ["l2", "l3"]},
            ],
            "onDemandCourseMaterialLessons.v1": [
                {"id": "l1", "name": "Intro", "itemIds": ["i1", "q1"]},
                {"id": "l2", "name": "Physician Payment", "itemIds": ["i2", "locked", "i3", "s1"]},
                {"id": "l3", "name": "Readings only", "itemIds": ["s2"]},
            ],
            "onDemandCourseMaterialItems.v2": [
                {"id": "i1", "name": "Hello", "slug": "hello", "contentSummary": {"typeName": "lecture"}},
                {"id": "q1", "name": "Quiz", "slug": "quiz", "contentSummary": {"typeName": "exam"}},
                {"id": "i2", "name": "Fee", "slug": "fee", "contentSummary": {"typeName": "lecture"}},
                {"id": "i3", "name": "Codes", "slug": "codes", "contentSummary": {"typeName": "lecture"}},
                {"id": "s1", "name": "Guide", "slug": "guide", "contentSummary": {"typeName": "supplement"}},
                {"id": "s2", "name": "Read", "slug": "read", "contentSummary": {"typeName": "supplement"}},
            ],
        },
    }


def test_outline_keeps_only_video_lectures_in_course_order():
    outline = coursera.parse_course_outline(_materials(), "intro-to-healthcare")

    assert [m["name"] for m in outline["modules"]] == ["Module One", "Module Two"]
    module_two = outline["modules"][1]
    # Lesson chỉ có bài đọc bị bỏ; item khóa (API không trả chi tiết) bị bỏ im lặng.
    assert [l["name"] for l in module_two["lessons"]] == ["Physician Payment"]
    lectures = module_two["lessons"][0]["lectures"]
    assert [x["item_id"] for x in lectures] == ["i2", "i3"]
    assert lectures[0]["url"] == "https://www.coursera.org/learn/intro-to-healthcare/lecture/i2/fee"


def test_outline_endpoint_flags_lectures_already_dubbed(monkeypatch):
    async def fake_outline(url):
        return coursera.parse_course_outline(_materials(), "intro-to-healthcare")

    monkeypatch.setattr(coursera, "fetch_course_outline", fake_outline)
    monkeypatch.setattr(routes_translate_list, "_done_urls",
                        lambda _d: {"https://www.coursera.org/learn/intro-to-healthcare/lecture/i2/fee"})

    response = client.get("/api/coursera/outline", params={"url": _URL_A})

    assert response.status_code == 200
    lectures = response.json()["modules"][1]["lessons"][0]["lectures"]
    assert [x["already_done"] for x in lectures] == [True, False]


def test_outline_endpoint_rejects_non_coursera_url():
    assert client.get("/api/coursera/outline", params={"url": _YT_1}).status_code == 400


# ── Danh sách link ───────────────────────────────────────────────────────

def test_parse_items_accepts_free_text_and_dedupes_keeping_order():
    text = f"Bài 1: {_URL_A}\n{_URL_B}?utm=x\n{_URL_A}\n{_YT_1}\n{_YT_2}\n"
    items = routes_translate_list.parse_batch_items({"urls": text})

    # Hai video YouTube khác id KHÔNG bị coi là trùng dù cùng path /watch.
    assert [i["url"] for i in items] == [_URL_A, f"{_URL_B}?utm=x", _YT_1, _YT_2]


def test_parse_items_rejects_empty_and_oversized_lists():
    with pytest.raises(HTTPException):
        routes_translate_list.parse_batch_items({"urls": "khong co link"})
    too_many = [f"https://www.youtube.com/watch?v=v{i:010d}" for i in range(61)]
    with pytest.raises(HTTPException) as exc:
        routes_translate_list.parse_batch_items({"urls": too_many})
    assert "60" in str(exc.value.detail)


def test_export_urls_numbers_continuously_and_records_source_per_video(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)
    seen = []

    async def fake_segment(url, cookies_file, user_agent, ffmpeg, source="linkedin_learning"):
        seen.append((url, source, cookies_file))
        return {_URL_A: _segments(2, "A"), _YT_1: _segments(3, "Y")}.get(url, [])

    monkeypatch.setattr(routes_linkedin_translate, "_segment_one_lecture", fake_segment)

    response = client.post("/api/translate-batch/export-urls", json={
        "items": [{"url": _URL_A, "title": "Capitation overview"}],
        "urls": f"{_URL_B}\n{_YT_1}",
        "title": "Module 2",
    })

    assert response.status_code == 200
    body = response.json()
    assert body["total_lectures"] == 3 and body["total_segments"] == 5
    text = body["export_text"]
    assert "<<< BÀI 1/3: Capitation overview — dòng 1-2 (2 dòng) >>>" in text
    assert "[3] Y sentence number 0" in text and "[5] Y sentence number 2" in text
    # Video không có phụ đề vẫn nằm trong lô (0 dòng) nhưng không có mốc trong file.
    assert "BÀI 2/3" not in text
    assert {s for _, s, _ in seen} == {"coursera", "youtube"}

    state = batches.load_translate_batch(output_dir, body["course_id"])
    assert body["course_id"].startswith("list-")
    assert [l["source"] for l in state["lectures"]] == ["coursera", "coursera", "youtube"]
    assert [(l["global_start_index"], l["global_end_index"]) for l in state["lectures"]] == [(1, 2), (3, 2), (3, 5)]


def test_import_slices_one_file_back_per_video_and_starts_batch(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)

    async def fake_segment(url, *a, **k):
        return _segments(2, "A") if url == _URL_A else _segments(1, "B")

    started = []

    async def fake_run(out_dir, base_dir, course_id, cookie_refs):
        started.append(course_id)

    monkeypatch.setattr(routes_linkedin_translate, "_segment_one_lecture", fake_segment)
    monkeypatch.setattr(linkedin_translate_batch, "run_lecture_translate_batch", fake_run)

    batch_id = client.post("/api/translate-batch/export-urls", json={"urls": [_URL_A, _URL_B]}).json()["course_id"]
    translation = "<<< BÀI 1/2 >>>\n[1] Một.\n[2] Hai.\n<<< BÀI 2/2 >>>\n[3] Ba.\n"
    response = client.post(f"/api/translate-batch/{batch_id}/import", json={"translation": translation})

    assert response.status_code == 200 and response.json()["status"] == "started"
    state = batches.load_translate_batch(output_dir, batch_id)
    assert state["lectures"][0]["translation_text"] == "[1] Một.\n[2] Hai."
    assert state["lectures"][1]["translation_text"] == "[1] Ba."


def test_reexport_same_list_keeps_videos_already_done(monkeypatch, tmp_path):
    output_dir = str(tmp_path / "output")
    monkeypatch.setattr(main, "OUTPUT_DIR", output_dir)

    async def fake_segment(url, *a, **k):
        return _segments(2, "A")

    monkeypatch.setattr(routes_linkedin_translate, "_segment_one_lecture", fake_segment)
    batch_id = client.post("/api/translate-batch/export-urls", json={"urls": [_URL_A, _URL_B]}).json()["course_id"]
    lecture_id = batches.load_translate_batch(output_dir, batch_id)["lectures"][0]["lecture_id"]
    batches.set_lecture_status(output_dir, batch_id, lecture_id, "done", sync_id="sync-a")

    client.post("/api/translate-batch/export-urls", json={"urls": [_URL_A, _URL_B]})

    lectures = batches.load_translate_batch(output_dir, batch_id)["lectures"]
    assert [(l["status"], l["sync_id"]) for l in lectures] == [("done", "sync-a"), ("pending", None)]


# ── Orchestrator dùng nguồn của từng video ──────────────────────────────

def test_synthetic_job_uses_each_lectures_own_source_and_no_foreign_cookie(tmp_path):
    udemy_cookie = tmp_path / "udemy.txt"
    udemy_cookie.write_text(
        "# Netscape HTTP Cookie File\n.udemy.com\tTRUE\t/\tTRUE\t9999999999\taccess_token\tx\n",
        encoding="utf-8",
    )
    state = batches.new_translate_batch_state(
        course_id="list-x", course_url=_URL_A, course_title="t", cookie_ref="udemy-ref",
        settings=routes_linkedin_translate.batch_settings(None, None, None, None),
        lectures=[], total_segments=0,
    )
    lecture = {"lecture_id": "c1", "url": _URL_A, "source": "coursera", "segment_count": 3}

    job = linkedin_translate_batch._synthetic_job_for_lecture(
        state, lecture, {"udemy-ref": {"path": str(udemy_cookie), "user_agent": "UA"}},
    )

    assert job.source == "coursera"
    assert job.id == "list-translate-list-x-c1"
    assert job.cookies_file is None  # cookie Udemy không được lọt sang bài Coursera
    assert job.ai_auto is False and job.auto_translate is False


def test_old_linkedin_lectures_without_source_still_run_as_linkedin():
    assert linkedin_translate_batch.lecture_source({"lecture_id": "1"}) == "linkedin_learning"


def test_imported_translation_lookup_distinguishes_youtube_videos(tmp_path):
    output_dir = str(tmp_path)
    lecture = {
        "lecture_id": "yt1", "title": "t", "order": 1, "url": _YT_1, "source": "youtube",
        "global_start_index": 1, "global_end_index": 1, "segment_count": 1, "status": "pending",
        "translation_text": "[1] Xin chào.",
    }
    state = batches.new_translate_batch_state("list-y", _YT_1, "t", None, {}, [lecture], 1)
    batches.save_translate_batch(output_dir, state)

    assert batches.find_imported_lecture_translation(output_dir, _YT_1 + "&t=10")["lecture_id"] == "yt1"
    assert batches.find_imported_lecture_translation(output_dir, _YT_2) is None


def test_done_urls_include_videos_finished_through_a_batch(monkeypatch, tmp_path):
    output_dir = str(tmp_path)
    monkeypatch.setattr("app.jobs_store.load_jobs_index", lambda _d: {})
    lecture = {"lecture_id": "a", "title": "t", "order": 1, "url": _URL_A + "?x=1", "source": "coursera",
               "global_start_index": 1, "global_end_index": 1, "segment_count": 1, "status": "done"}
    batches.save_translate_batch(output_dir, batches.new_translate_batch_state("list-z", _URL_A, "t", None, {}, [lecture], 1))

    # Có cả URL đã làm sạch lẫn khóa id bài (để khớp link khác slug/encode).
    assert routes_translate_list._done_urls(output_dir) == routes_translate_list._done_keys(_URL_A)
    assert _URL_A in routes_translate_list._done_urls(output_dir)


def test_facebook_watch_links_with_different_ids_are_not_merged():
    items = routes_translate_list.parse_batch_items({"urls": [
        "https://www.facebook.com/watch/?v=111111111", "https://www.facebook.com/watch/?v=222222222",
    ]})
    assert len(items) == 2


def test_video_without_exported_subtitles_runs_auto_translate_not_silent():
    state = batches.new_translate_batch_state("list-x", _URL_A, "t", None,
                                              routes_linkedin_translate.batch_settings(None, None, None, None), [], 0)
    job = linkedin_translate_batch._synthetic_job_for_lecture(
        state, {"lecture_id": "c1", "url": _URL_A, "source": "coursera", "segment_count": 0}, {})
    assert job.auto_translate is True
    job = linkedin_translate_batch._synthetic_job_for_lecture(
        state, {"lecture_id": "c1", "url": _URL_A, "source": "coursera", "segment_count": 5}, {})
    assert job.auto_translate is False


def test_reexport_is_refused_while_that_batch_is_running(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", str(tmp_path))
    batch_id = routes_translate_list.batch_id_for([{"url": _URL_A}])
    monkeypatch.setattr(linkedin_translate_batch, "running_translate_batches", {batch_id})

    response = client.post("/api/translate-batch/export-urls", json={"urls": [_URL_A]})

    assert response.status_code == 409


# ── Mục lục chung (Coursera + DeepLearning.AI) ──────────────────────────

_DL_URL = "https://learn.deeplearning.ai/courses/agentic-ai/lesson/b/lab-1%3A-build"


def _dl_outline():
    return {"course_slug": "agentic-ai", "course_id": 7, "course_title": "Agentic AI", "modules": [
        {"number": 1, "name": "Intro", "lessons": [{"name": "Intro", "lectures": [
            {"item_id": "a", "title": "Welcome", "url": "https://learn.deeplearning.ai/courses/agentic-ai/lesson/a/welcome"},
            {"item_id": "b", "title": "Lab 1", "url": _DL_URL},
        ]}]},
    ]}


def test_course_outline_dispatches_deeplearning_ai_and_matches_done_by_lesson_id(monkeypatch):
    from app import deeplearning_ai

    async def fake_outline(url):
        return _dl_outline()

    monkeypatch.setattr(deeplearning_ai, "fetch_course_outline", fake_outline)
    # Lịch sử lưu link không slug, dạng ":" thay vì "%3A" — vẫn là cùng bài b.
    done = routes_translate_list._done_keys("https://learn.deeplearning.ai/courses/agentic-ai/lesson/b/lab-1:-build?x=1")
    monkeypatch.setattr(routes_translate_list, "_done_urls", lambda _d: done)

    response = client.get("/api/course-outline", params={"url": "https://learn.deeplearning.ai/courses/agentic-ai"})

    assert response.status_code == 200
    lectures = response.json()["modules"][0]["lessons"][0]["lectures"]
    assert [x["already_done"] for x in lectures] == [False, True]


def test_course_outline_dispatches_coursera(monkeypatch):
    async def fake_outline(url):
        return coursera.parse_course_outline(_materials(), "intro-to-healthcare")

    monkeypatch.setattr(coursera, "fetch_course_outline", fake_outline)
    monkeypatch.setattr(routes_translate_list, "_done_urls", lambda _d: set())

    response = client.get("/api/course-outline", params={"url": _URL_A})

    assert response.status_code == 200
    assert [m["name"] for m in response.json()["modules"]] == ["Module One", "Module Two"]


def test_course_outline_rejects_unsupported_url_and_maps_source_error(monkeypatch):
    from app import deeplearning_ai

    assert client.get("/api/course-outline", params={"url": _YT_1}).status_code == 400

    async def broken(url):
        raise deeplearning_ai.DeepLearningAIError("Trang không có mục lục khóa học.")

    monkeypatch.setattr(deeplearning_ai, "fetch_course_outline", broken)
    response = client.get("/api/course-outline", params={"url": _DL_URL})
    assert response.status_code == 502 and "mục lục" in response.json()["detail"]
