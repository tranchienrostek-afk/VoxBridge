import asyncio

import pytest

from app import learning_quiz


def _manifest(duration_seconds=720):
    segments = []
    step = duration_seconds / 12
    for i in range(12):
        start = round(i * step, 2)
        end = round((i + 1) * step - 1, 2)
        segments.append({
            "start": start,
            "end": end,
            "text": f"Concept {i} explains how learners apply idea {i}.",
            "translation": f"Khai niem {i} giai thich cach ap dung y {i}.",
            "ready": True,
        })
    return {
        "sync_id": "yt_learning_abc",
        "duration_seconds": duration_seconds,
        "source_url": "https://youtube.com/watch?v=learning",
        "segments": segments,
    }


def test_question_count_scales_by_video_duration():
    assert 5 <= learning_quiz.question_count_for_duration(120) <= 6
    assert 6 <= learning_quiz.question_count_for_duration(360) <= 10
    assert learning_quiz.question_count_for_duration(660) > 10


def test_fallback_plan_has_bloom_mix_final_create_and_end_cluster():
    plan = learning_quiz.build_fallback_quiz_plan("yt_learning_abc", _manifest(720))

    assert plan["sync_id"] == "yt_learning_abc"
    assert plan["question_count"] == len(plan["questions"])
    assert plan["question_count"] > 10
    assert {"single_choice", "multiple_choice", "free_text"} <= {
        question["type"] for question in plan["questions"]
    }
    assert {"remember", "understand", "apply", "analyze", "evaluate", "create"} <= {
        question["bloom"] for question in plan["questions"]
    }
    assert plan["questions"][-1]["bloom"] == "create"
    assert plan["questions"][-1]["type"] == "free_text"

    end_questions = [
        question for question in plan["questions"]
        if question["show_at_seconds"] >= 720 * 0.88
    ]
    assert len(end_questions) >= 3


def test_grade_choice_answers_and_free_text_locally():
    single = {
        "id": "q1",
        "type": "single_choice",
        "correct_choice_ids": ["b"],
        "max_score": 1,
        "explanation": "Because b is grounded in the lecture.",
        "rewind_to_seconds": 42,
    }
    multiple = {
        "id": "q2",
        "type": "multiple_choice",
        "correct_choice_ids": ["a", "c"],
        "max_score": 2,
        "explanation": "Both a and c are required.",
        "rewind_to_seconds": 50,
    }
    free_text = {
        "id": "q3",
        "type": "free_text",
        "expected_keywords": ["api", "cache"],
        "max_score": 3,
        "explanation": "A good answer mentions API and cache.",
        "rewind_to_seconds": 75,
    }

    assert learning_quiz.grade_answer_local(single, "b")["correct"] is True
    wrong = learning_quiz.grade_answer_local(single, "a")
    assert wrong["correct"] is False
    assert wrong["rewind_to_seconds"] == 42

    partial = learning_quiz.grade_answer_local(multiple, ["a"])
    assert partial["correct"] is False
    assert 0 < partial["score"] < 2

    essay = learning_quiz.grade_answer_local(free_text, "The API should use cache for speed.")
    assert essay["correct"] is True
    assert essay["score"] >= 2


@pytest.mark.asyncio
async def test_build_quiz_plan_falls_back_when_ai_is_slow(monkeypatch):
    monkeypatch.setattr(learning_quiz.ai_client, "is_available", lambda: True)

    async def slow_chat_json(_system, _user):
        await asyncio.sleep(0.05)
        return {"questions": []}

    monkeypatch.setattr(learning_quiz.ai_client, "chat_json", slow_chat_json)
    monkeypatch.setattr(learning_quiz, "AI_PLAN_TIMEOUT_SECONDS", 0.01)

    plan = await learning_quiz.build_quiz_plan("yt_learning_abc", _manifest(240))

    assert plan["generated_by"] == "fallback"
    assert plan["questions"]


def test_validate_imported_quiz_plan():
    valid_data = {
        "sync_id": "ud_123",
        "duration_seconds": 300,
        "question_count": 2,
        "questions": [
            {
                "id": "q_001",
                "type": "single_choice",
                "bloom": "remember",
                "show_at_seconds": 100,
                "anchor_start_seconds": 50,
                "anchor_end_seconds": 120,
                "prompt": "What is fast-context?",
                "explanation": "It helps find code context.",
                "rewind_to_seconds": 50,
                "max_score": 1,
                "choices": [
                    {"id": "a", "text": "A tool"},
                    {"id": "b", "text": "A framework"}
                ],
                "correct_choice_ids": ["a"]
            },
            {
                "id": "q_002",
                "type": "free_text",
                "bloom": "create",
                "show_at_seconds": 300,
                "anchor_start_seconds": 0,
                "anchor_end_seconds": 300,
                "prompt": "Explain and propose.",
                "explanation": "Summary required.",
                "rewind_to_seconds": 0,
                "max_score": 3,
                "rubric": {
                    "max_score": 3,
                    "criteria": [
                        {"name": "Summary", "score": 1.5, "description": "Good summary"},
                        {"name": "Proposal", "score": 1.5, "description": "Good proposal"}
                    ]
                }
            }
        ]
    }

    ok, msg, plan = learning_quiz.validate_imported_quiz_plan(valid_data)
    assert ok is True
    assert plan["question_count"] == 2
    assert plan["questions"][0]["correct_choice_ids"] == ["a"]

    # Invalid time logic check
    invalid_data = dict(valid_data)
    invalid_data["questions"] = [dict(valid_data["questions"][0])]
    invalid_data["questions"][0]["show_at_seconds"] = 10  # show_at < anchor_start (50)
    invalid_data["question_count"] = 1

    ok, msg, plan = learning_quiz.validate_imported_quiz_plan(invalid_data)
    assert ok is False
    assert "Vi phạm logic thời gian" in msg

    # Test auto-clamping on validation
    clamp_data = dict(valid_data)
    clamp_data["questions"] = [dict(valid_data["questions"][0])]
    clamp_data["questions"][0]["show_at_seconds"] = 400  # > duration_seconds (300)
    clamp_data["questions"][0]["anchor_start_seconds"] = 350  # > duration_seconds (300)
    clamp_data["questions"][0]["anchor_end_seconds"] = 380  # > duration_seconds (300)
    clamp_data["questions"][0]["rewind_to_seconds"] = 320  # > duration_seconds (300)
    clamp_data["question_count"] = 1

    ok, msg, plan = learning_quiz.validate_imported_quiz_plan(clamp_data)
    assert ok is True
    assert plan["questions"][0]["show_at_seconds"] == 300
    assert plan["questions"][0]["anchor_start_seconds"] == 300
    assert plan["questions"][0]["anchor_end_seconds"] == 300
    assert plan["questions"][0]["rewind_to_seconds"] == 300
