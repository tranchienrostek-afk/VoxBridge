import json

from fastapi.testclient import TestClient

from app import learning_quiz, main


client = TestClient(main.app)


def _write_manifest(output_dir, sync_id, duration_seconds=240):
    sync_dir = output_dir / "live_sync" / sync_id
    sync_dir.mkdir(parents=True)
    (sync_dir / "audio.mp3").write_bytes(b"audio")
    segments = [
        {
            "start": float(i * 20),
            "end": float(i * 20 + 12),
            "text": f"Backend communication concept {i}",
            "translation": f"Khai niem giao tiep backend {i}",
            "ready": True,
        }
        for i in range(max(6, duration_seconds // 40))
    ]
    manifest = {
        "sync_id": sync_id,
        "lecture_id": "learning",
        "audio_filename": "audio.mp3",
        "duration_seconds": duration_seconds,
        "source_url": "https://youtube.com/watch?v=learning",
        "segments": segments,
        "segments_total": len(segments),
        "segments_ready": len(segments),
    }
    (sync_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def test_quiz_plan_endpoint_generates_and_persists_plan(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(learning_quiz.ai_client, "is_available", lambda: False)
    _write_manifest(output_dir, "yt_learning_abc", duration_seconds=240)

    response = client.get("/api/live-sync/yt_learning_abc/quiz-plan")

    assert response.status_code == 200
    body = response.json()
    assert body["sync_id"] == "yt_learning_abc"
    assert 5 <= body["question_count"] <= 10
    assert body["questions"][-1]["bloom"] == "create"
    assert (output_dir / "learning" / "yt_learning_abc" / "quiz_plan.json").is_file()


def test_answer_endpoint_scores_and_returns_rewind_for_wrong_answer(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(learning_quiz.ai_client, "is_available", lambda: False)
    _write_manifest(output_dir, "yt_learning_abc", duration_seconds=240)
    plan = client.get("/api/live-sync/yt_learning_abc/quiz-plan").json()
    question = next(q for q in plan["questions"] if q["type"] == "single_choice")
    wrong_choice = next(
        choice["id"] for choice in question["choices"]
        if choice["id"] not in question["correct_choice_ids"]
    )

    response = client.post(
        "/api/live-sync/yt_learning_abc/quiz/answer",
        json={
            "learner_id": "learner-1",
            "question_id": question["id"],
            "answer": wrong_choice,
            "video_time_seconds": question["show_at_seconds"],
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["correct"] is False
    assert body["rewind_to_seconds"] == question["rewind_to_seconds"]
    assert body["score"] == 0


def test_complete_endpoint_saves_score_summary(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    monkeypatch.setattr(learning_quiz.ai_client, "is_available", lambda: False)
    _write_manifest(output_dir, "yt_learning_abc", duration_seconds=240)
    plan = client.get("/api/live-sync/yt_learning_abc/quiz-plan").json()
    question = plan["questions"][0]

    client.post(
        "/api/live-sync/yt_learning_abc/quiz/answer",
        json={
            "learner_id": "learner-1",
            "question_id": question["id"],
            "answer": question.get("correct_choice_ids", [""])[0],
        },
    )
    response = client.post(
        "/api/live-sync/yt_learning_abc/quiz/complete",
        json={"learner_id": "learner-1"},
    )

    assert response.status_code == 200
    summary = response.json()
    assert summary["sync_id"] == "yt_learning_abc"
    assert summary["answered_questions"] == 1
    assert summary["total_questions"] == plan["question_count"]
    assert 0 <= summary["percent"] <= 100

    scores = client.get("/api/learning/scores").json()["scores"]
    assert scores[0]["sync_id"] == "yt_learning_abc"


def test_import_quiz_endpoints(monkeypatch, tmp_path):
    output_dir = tmp_path / "output"
    monkeypatch.setattr(main, "OUTPUT_DIR", str(output_dir))
    _write_manifest(output_dir, "yt_learning_abc", duration_seconds=300)

    # Valid Quiz JSON
    quiz_data = {
        "sync_id": "yt_learning_abc",
        "duration_seconds": 300,
        "question_count": 1,
        "questions": [
            {
                "id": "q_001",
                "type": "single_choice",
                "bloom": "remember",
                "show_at_seconds": 100,
                "anchor_start_seconds": 50,
                "anchor_end_seconds": 120,
                "prompt": "Test?",
                "explanation": "Test explanation.",
                "rewind_to_seconds": 50,
                "max_score": 1,
                "choices": [
                    {"id": "a", "text": "Yes"},
                    {"id": "b", "text": "No"}
                ],
                "correct_choice_ids": ["a"]
            }
        ]
    }

    # Test POST /api/live-sync/{sync_id}/quiz/import
    response = client.post("/api/live-sync/yt_learning_abc/quiz/import", json=quiz_data)
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert (output_dir / "learning" / "yt_learning_abc" / "quiz_plan.json").is_file()

    # Test POST /api/learning/quiz/import
    # Remove file first to re-verify
    (output_dir / "learning" / "yt_learning_abc" / "quiz_plan.json").unlink()
    response = client.post("/api/learning/quiz/import", json=quiz_data)
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert (output_dir / "learning" / "yt_learning_abc" / "quiz_plan.json").is_file()

    # Test POST /api/learning/quiz/import with video_url resolution (e.g. mapping different sync_id in JSON)
    (output_dir / "learning" / "yt_learning_abc" / "quiz_plan.json").unlink()
    mismatched_quiz = dict(quiz_data)
    mismatched_quiz["sync_id"] = "different_sync_id_in_json"
    response = client.post("/api/learning/quiz/import?video_url=yt_learning_abc", json=mismatched_quiz)
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert response.json()["plan"]["sync_id"] == "yt_learning_abc"
    assert (output_dir / "learning" / "yt_learning_abc" / "quiz_plan.json").is_file()

    # Test Invalid Import
    invalid_quiz = dict(quiz_data)
    invalid_quiz["questions"] = []
    invalid_quiz["question_count"] = 0
    response = client.post("/api/learning/quiz/import", json=invalid_quiz)
    assert response.status_code == 400
    assert "Lỗi validate" in response.json()["detail"]

    # Test missing manifest check
    response = client.post("/api/learning/quiz/import", json={**quiz_data, "sync_id": "nonexistent_sync_id"})
    assert response.status_code == 400
    assert "Video này chưa được tải phụ đề" in response.json()["detail"]

    # Test importing via active job ID (manual translation phase)
    from app.main import jobs as active_jobs, Job
    mock_job = Job(
        job_id="mock_active_job_id",
        url="https://fpt.udemy.com/mock-url",
        output_mode="live_sync"
    )
    # Mock raw segments on active job
    mock_job.segments_raw = [
        {"start": 10.0, "end": 20.0, "text": "Hello"},
        {"start": 20.0, "end": 30.0, "text": "World"}
    ]
    active_jobs["mock_active_job_id"] = mock_job

    segment_quiz_data = {
        "sync_id": "mock_active_job_id",
        "duration_seconds": 100.0,
        "question_count": 1,
        "questions": [
            {
                "id": "q_001",
                "type": "single_choice",
                "bloom": "remember",
                "segment_start_index": 1,
                "segment_end_index": 2,
                "show_after_segment_index": 2,
                "prompt": "Test?",
                "choices": [
                    {"id": "a", "text": "Yes"},
                    {"id": "b", "text": "No"}
                ],
                "correct_choice_ids": ["a"]
            }
        ]
    }

    # Call import with job_id
    response = client.post("/api/live-sync/mock_active_job_id/quiz/import", json=segment_quiz_data)
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    # Verify values were correctly resolved from segment_raw
    plan = mock_job.imported_quiz
    assert plan is not None
    assert plan["questions"][0]["anchor_start_seconds"] == 10.0
    assert plan["questions"][0]["anchor_end_seconds"] == 30.0
    assert plan["questions"][0]["show_at_seconds"] == 30.0
    assert plan["questions"][0]["rewind_to_seconds"] == 10.0

    # Clean up mock job
    active_jobs.pop("mock_active_job_id", None)
