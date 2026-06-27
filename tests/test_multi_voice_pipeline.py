import pytest
import asyncio
from unittest.mock import MagicMock, AsyncMock
from fastapi.testclient import TestClient

from app import main
from app.main import Job, run_casting_pipeline
from app.voice_models import (
    TurnPerformancePlan,
    VoiceCast,
    VoiceCastEntry,
    CharacterInference,
    TurnInference,
    VoiceDirective,
)

client = TestClient(main.app)

@pytest.mark.asyncio
async def test_run_casting_pipeline_auto(monkeypatch):
    # Setup mock Job
    job = Job(
        job_id="test_job_1",
        url="https://youtube.com/watch?v=123",
        multi_voice_cast=True,
        voice_cast_mode="auto",
        voice_fallback="Ngọc Linh"
    )
    job.run_dir = "dummy_run_dir"
    
    segments = [{"start": 0.0, "end": 1.0, "text": "Hello"}]
    translations = ["Xin chào"]
    
    # Mock casting director
    mock_run_casting = AsyncMock(return_value=([CharacterInference(character_id="speaker_a")], [TurnInference(turn_idx=0, character_id="speaker_a")]))
    monkeypatch.setattr("app.casting_director.run_casting_director", mock_run_casting)
    
    # Mock artifacts saving
    mock_save = MagicMock()
    monkeypatch.setattr("app.artifacts.save_artifact", mock_save)
    
    # Run pipeline
    plan = await run_casting_pipeline(job, segments, translations)
    
    assert isinstance(plan, TurnPerformancePlan)
    assert plan.directives[0].voice_name == "Đức Trí"  # Matches neutral register
    assert job.status != "awaiting_cast_review"
    assert mock_save.call_count > 0


@pytest.mark.asyncio
async def test_run_casting_pipeline_review(monkeypatch):
    # Setup mock Job
    job = Job(
        job_id="test_job_2",
        url="https://youtube.com/watch?v=123",
        multi_voice_cast=True,
        voice_cast_mode="review",
        voice_fallback="Ngọc Linh"
    )
    job.run_dir = "dummy_run_dir"
    
    segments = [{"start": 0.0, "end": 1.0, "text": "Hello"}]
    translations = ["Xin chào"]
    
    # Mock casting director
    mock_run_casting = AsyncMock(return_value=([CharacterInference(character_id="speaker_a")], [TurnInference(turn_idx=0, character_id="speaker_a")]))
    monkeypatch.setattr("app.casting_director.run_casting_director", mock_run_casting)
    
    # Mock artifacts saving/loading
    mock_save = MagicMock()
    monkeypatch.setattr("app.artifacts.save_artifact", mock_save)
    
    dummy_plan = TurnPerformancePlan(
        directives={0: VoiceDirective(turn_idx=0, voice_name="Ngọc Linh")},
        characters=[CharacterInference(character_id="speaker_a")],
        voice_cast=VoiceCast(entries=[VoiceCastEntry(character_id="speaker_a", voice_name="Ngọc Linh")])
    )
    monkeypatch.setattr("app.artifacts.load_artifact", lambda run_dir, name: dummy_plan.to_dict())
    
    # We spawn the pipeline in a task so it pauses on the Event
    pipeline_task = asyncio.create_task(run_casting_pipeline(job, segments, translations))
    
    # Wait a tiny bit to let it reach the await
    await asyncio.sleep(0.05)
    
    # Assert it is paused awaiting review
    assert job.status == "awaiting_cast_review"
    
    # Resume it
    job._resume_cast_event.set()
    
    plan = await pipeline_task
    assert isinstance(plan, TurnPerformancePlan)


def test_submit_voice_cast_endpoint(monkeypatch):
    # Setup Job in jobs dict
    job_id = "test_job_3"
    job = Job(
        job_id=job_id,
        url="https://youtube.com/watch?v=123",
        multi_voice_cast=True,
        voice_cast_mode="review",
        voice_fallback="Ngọc Linh"
    )
    job.status = "awaiting_cast_review"
    job.run_dir = "dummy_run_dir"
    
    main.jobs[job_id] = job
    
    # Mock artifact loading/saving
    mock_load = MagicMock(side_effect=lambda run_dir, name: [
        {"character_id": "speaker_a", "confidence": 0.9} if name == "character_inference" else {"turn_idx": 0, "character_id": "speaker_a", "confidence": 0.9}
    ])
    mock_save = MagicMock()
    
    monkeypatch.setattr("app.artifacts.load_artifact", mock_load)
    monkeypatch.setattr("app.artifacts.save_artifact", mock_save)
    
    # Post overrides
    response = client.post(
        f"/api/jobs/{job_id}/voice-cast",
        json={"overrides": {"speaker_a": "Gia Bảo"}}
    )
    
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert job.voice_cast_overrides == {"speaker_a": "Gia Bảo"}
    assert job._resume_cast_event.is_set()


def test_submit_job_parameters(monkeypatch):
    # Mock run_job to do nothing
    mock_run_job = AsyncMock()
    monkeypatch.setattr(main, "run_job", mock_run_job)
    
    # Create job with multi-voice parameters
    response = client.post(
        "/api/jobs",
        data={
            "url": "https://youtube.com/watch?v=123",
            "content_mode": "drama",
            "multi_voice_cast": "on",
            "voice_cast_mode": "review",
            "voice_cast_strictness": "balanced",
            "voice_fallback": "Ngọc Lan"
        }
    )
    
    assert response.status_code == 200
    job_data = response.json()
    job_id = job_data["id"]
    
    job = main.jobs[job_id]
    assert job.multi_voice_cast is True
    assert job.voice_cast_mode == "review"
    assert job.voice_cast_strictness == "balanced"
    assert job.voice_fallback == "Ngọc Lan"
