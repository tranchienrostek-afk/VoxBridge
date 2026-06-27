import pytest
from unittest.mock import AsyncMock
from app.cinematic_models import EpisodePlan, DialogueTurn
from app.voice_models import CharacterInference, TurnInference
from app.casting_director import (
    _validate_and_clamp_characters,
    _validate_and_clamp_turns,
    _fail_open_casting,
    run_casting_director,
)
from app import ai_client

def test_validate_and_clamp_characters():
    raw_chars = [
        {
            "character_id": "Giang Vien ",
            "name": "Giảng viên chính",
            "aliases": ["instructor"],
            "gender": "MALE",
            "age_range": "ADULT",
            "register": "formal",
            "personality_tags": ["calm"],
            "confidence": 1.5,
            "evidence_turn_indices": [1]
        },
        {
            "character_id": "hoc_vien",
            "gender": "invalid_gender",
            "age_range": "invalid_age",
            "confidence": -0.5
        }
    ]
    
    validated = _validate_and_clamp_characters(raw_chars)
    assert len(validated) == 2
    
    c1 = validated[0]
    assert c1.character_id == "giang_vien"
    assert c1.gender == "male"
    assert c1.age_range == "adult"
    assert c1.confidence == 1.0  # Clamped to [0, 1]
    
    c2 = validated[1]
    assert c2.character_id == "hoc_vien"
    assert c2.gender == "unknown"
    assert c2.age_range == "unknown"
    assert c2.confidence == 0.0  # Clamped to [0, 1]


def test_validate_and_clamp_turns():
    raw_turns = [
        {
            "turn_idx": 0,
            "character_id": "giang_vien",
            "gender": "male",
            "age_range": "adult",
            "emotion": "ANGER",
            "intensity": 0.8,
            "confidence": 0.9,
            "evidence": "Evidence 1"
        },
        {
            "turn_idx": 1,
            "character_id": "non_existent_char",
            "emotion": "invalid_emotion",
            "intensity": 5.0,
            "confidence": -2.0
        }
    ]
    
    validated = _validate_and_clamp_turns(
        raw_turns,
        valid_character_ids={"giang_vien"},
        total_turns=2
    )
    
    assert len(validated) == 2
    t1 = validated[0]
    assert t1.turn_idx == 0
    assert t1.character_id == "giang_vien"
    assert t1.emotion == "anger"
    assert t1.intensity == 0.8
    assert t1.confidence == 0.9
    
    t2 = validated[1]
    assert t2.turn_idx == 1
    assert t2.character_id == "unknown"  # Not in valid_character_ids
    assert t2.emotion == "neutral"  # Fallback
    assert t2.intensity == 1.0  # Clamped
    assert t2.confidence == 0.0  # Clamped


def test_fail_open_casting():
    episode_plan = EpisodePlan(turns=[
        DialogueTurn(idx=0, text="Hello", start=0.0, end=1.5),
        DialogueTurn(idx=1, text="Hi", start=1.5, end=3.0)
    ])
    diarization_hints = [
        {"turn_idx": 0, "speaker": "speaker_a", "confidence": 0.8},
        {"turn_idx": 1, "speaker": "speaker_b", "confidence": 0.7}
    ]
    
    characters, turns = _fail_open_casting(episode_plan, diarization_hints)
    
    assert len(characters) == 2
    assert {c.character_id for c in characters} == {"speaker_a", "speaker_b"}
    
    assert len(turns) == 2
    assert turns[0].character_id == "speaker_a"
    assert turns[0].confidence == 0.8
    assert turns[1].character_id == "speaker_b"
    assert turns[1].confidence == 0.7


@pytest.mark.asyncio
async def test_run_casting_director_success(mocker):
    # Mock AI response
    mock_json = {
        "characters": [
            {
                "character_id": "giang_vien",
                "name": "Giảng viên",
                "gender": "male",
                "age_range": "adult",
                "confidence": 0.9,
                "evidence_turn_indices": [0]
            }
        ],
        "turns": [
            {
                "turn_idx": 0,
                "character_id": "giang_vien",
                "gender": "male",
                "age_range": "adult",
                "emotion": "calm",
                "intensity": 0.5,
                "confidence": 0.9
            }
        ]
    }
    
    mocker.patch.object(ai_client, "is_available", return_value=True)
    mocker.patch.object(ai_client, "chat_json", new_callable=AsyncMock, return_value=mock_json)
    
    episode_plan = EpisodePlan(turns=[
        DialogueTurn(idx=0, text="Hello instructor", start=0.0, end=2.0)
    ])
    
    characters, turns = await run_casting_director(
        episode_plan=episode_plan,
        translations=["Chào giảng viên"],
        voice_profiles=[{"name": "Gia Bảo", "gender": "male"}],
        diarization_hints=[{"turn_idx": 0, "speaker": "speaker_a", "confidence": 0.5}]
    )
    
    assert len(characters) == 1
    assert characters[0].character_id == "giang_vien"
    assert len(turns) == 1
    assert turns[0].character_id == "giang_vien"


@pytest.mark.asyncio
async def test_run_casting_director_fail_open(mocker):
    # Mock AI returns invalid or None response
    mocker.patch.object(ai_client, "is_available", return_value=True)
    mocker.patch.object(ai_client, "chat_json", new_callable=AsyncMock, return_value=None)
    
    episode_plan = EpisodePlan(turns=[
        DialogueTurn(idx=0, text="Hello", start=0.0, end=2.0)
    ])
    
    diarization_hints = [{"turn_idx": 0, "speaker": "speaker_a", "confidence": 0.6}]
    
    characters, turns = await run_casting_director(
        episode_plan=episode_plan,
        translations=["Chào bạn"],
        voice_profiles=[{"name": "Ngọc Linh", "gender": "female"}],
        diarization_hints=diarization_hints
    )
    
    # Should fallback to text-based diarization
    assert len(characters) == 1
    assert characters[0].character_id == "speaker_a"
    assert len(turns) == 1
    assert turns[0].character_id == "speaker_a"
    assert turns[0].confidence == 0.6
