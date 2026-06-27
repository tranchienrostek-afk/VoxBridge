"""AI Casting Director for character and turn performance inference.

Runs character and turn assignments via overlapping batches, using Azure OpenAI,
and falls back to text-only diarization on failure.
"""

from __future__ import annotations
import json
from app import ai_client
from app.cinematic_models import EpisodePlan
from app.voice_models import CharacterInference, TurnInference
from app.diarization import infer_speakers_from_text

_CASTING_SYSTEM_PROMPT = """Bạn là đạo diễn lồng tiếng AI chuyên nghiệp.
Phân tích danh sách các câu thoại tiếng Anh và bản dịch tiếng Việt của chúng để:
1. Nhận diện danh sách nhân vật (characters).
2. Phân vai turn-by-turn (turns), chỉ ra nhân vật nào nói ở mỗi turn, sắc thái và phong cách diễn xuất.

RÀNG BUỘC ĐẦU RA:
- Mỗi nhân vật đề xuất phải có `character_id` viết liền không dấu, dùng gạch dưới nếu cần (ví dụ: "giang_vien", "speaker_a", "hoc_vien_b").
- Trường `gender` phải là một trong: "male", "female", "unknown".
- Trường `age_range` phải là một trong: "young", "adult", "mature", "unknown".
- Với mỗi câu thoại (turn), trường `emotion` phải là một trong: "neutral", "anger", "fear", "sarcasm", "intimacy", "whisper", "sob", "shout", "panic", "calm", "comedic".
- Trường `intensity` (độ mạnh nhẹ của cảm xúc) là float trong khoảng [0.0, 1.0].
- Trường `confidence` (độ tin cậy) là float trong khoảng [0.0, 1.0].
- Đầu ra bắt buộc phải là một JSON object hợp lệ, khớp chính xác schema sau:
{
  "characters": [
    {
      "character_id": "string",
      "name": "string",
      "aliases": ["string"],
      "gender": "male|female|unknown",
      "age_range": "young|adult|mature|unknown",
      "register": "formal|informal|neutral",
      "personality_tags": ["string"],
      "confidence": 0.0-1.0,
      "evidence_turn_indices": [number]
    }
  ],
  "turns": [
    {
      "turn_idx": number,
      "character_id": "string",
      "gender": "male|female|unknown",
      "age_range": "young|adult|mature|unknown",
      "emotion": "neutral|anger|fear|sarcasm|intimacy|whisper|sob|shout|panic|calm|comedic",
      "intensity": 0.0-1.0,
      "tone": "string",
      "register": "formal|informal|neutral",
      "confidence": 0.0-1.0,
      "evidence": "string"
    }
  ]
}
Chỉ trả về JSON thô, không bọc trong markdown code block, không giải thích."""


def _validate_and_clamp_characters(chars_raw: list[dict]) -> list[CharacterInference]:
    validated = []
    if not isinstance(chars_raw, list):
        return validated
    for c in chars_raw:
        if not isinstance(c, dict) or "character_id" not in c:
            continue
        char_id = str(c["character_id"]).strip().lower().replace(" ", "_")
        gender = str(c.get("gender", "unknown")).strip().lower()
        if gender not in ("male", "female", "unknown"):
            gender = "unknown"
        age = str(c.get("age_range", "unknown")).strip().lower()
        if age not in ("young", "adult", "mature", "unknown"):
            age = "unknown"
            
        try:
            conf = float(c.get("confidence", 0.5))
        except (ValueError, TypeError):
            conf = 0.5
            
        validated.append(CharacterInference(
            character_id=char_id,
            name=str(c.get("name", char_id)),
            aliases=[str(a) for a in c.get("aliases", [])] if isinstance(c.get("aliases"), list) else [],
            gender=gender,
            age_range=age,
            register=str(c.get("register", "neutral")),
            personality_tags=[str(t) for t in c.get("personality_tags", [])] if isinstance(c.get("personality_tags"), list) else [],
            confidence=max(0.0, min(1.0, conf)),
            evidence_turn_indices=[int(idx) for idx in c.get("evidence_turn_indices", [])] if isinstance(c.get("evidence_turn_indices"), list) else [],
        ))
    return validated


def _validate_and_clamp_turns(turns_raw: list[dict], valid_character_ids: set[str], total_turns: int) -> list[TurnInference]:
    validated = []
    if not isinstance(turns_raw, list):
        return validated
    for t in turns_raw:
        if not isinstance(t, dict) or "turn_idx" not in t:
            continue
        try:
            t_idx = int(t["turn_idx"])
        except (ValueError, TypeError):
            continue
            
        if t_idx < 0 or t_idx >= total_turns:
            continue
            
        char_id = str(t.get("character_id", "unknown")).strip().lower().replace(" ", "_")
        if char_id not in valid_character_ids:
            char_id = "unknown"
            
        gender = str(t.get("gender", "unknown")).strip().lower()
        if gender not in ("male", "female", "unknown"):
            gender = "unknown"
            
        age = str(t.get("age_range", "unknown")).strip().lower()
        if age not in ("young", "adult", "mature", "unknown"):
            age = "unknown"
            
        emotion = str(t.get("emotion", "neutral")).strip().lower()
        if emotion not in ("neutral", "anger", "fear", "sarcasm", "intimacy", "whisper", "sob", "shout", "panic", "calm", "comedic"):
            emotion = "neutral"
            
        try:
            intensity = float(t.get("intensity", 0.5))
        except (ValueError, TypeError):
            intensity = 0.5
            
        try:
            conf = float(t.get("confidence", 0.5))
        except (ValueError, TypeError):
            conf = 0.5
            
        validated.append(TurnInference(
            turn_idx=t_idx,
            character_id=char_id,
            gender=gender,
            age_range=age,
            emotion=emotion,
            intensity=max(0.0, min(1.0, intensity)),
            tone=str(t.get("tone", "neutral")),
            register=str(t.get("register", "neutral")),
            confidence=max(0.0, min(1.0, conf)),
            evidence=str(t.get("evidence", ""))
        ))
    return validated


def _fail_open_casting(episode_plan: EpisodePlan, diarization_hints: list[dict]) -> tuple[list[CharacterInference], list[TurnInference]]:
    speakers = set()
    for hint in diarization_hints:
        speakers.add(hint["speaker"])
        
    characters = []
    for spk in speakers:
        if spk == "unknown":
            continue
        characters.append(CharacterInference(
            character_id=spk,
            name=spk.replace("_", " ").title(),
            gender="unknown",
            age_range="unknown",
            register="neutral",
            confidence=0.5,
            evidence_turn_indices=[i for i, h in enumerate(diarization_hints) if h["speaker"] == spk]
        ))
    
    if not characters:
        characters.append(CharacterInference(
            character_id="speaker_a",
            name="Speaker A",
            gender="unknown",
            age_range="unknown",
            register="neutral",
            confidence=0.5,
            evidence_turn_indices=list(range(len(episode_plan.turns)))
        ))
        
    valid_char_ids = {c.character_id for c in characters}
    
    turns = []
    for i, turn in enumerate(episode_plan.turns):
        hint = diarization_hints[i]
        spk = hint["speaker"]
        if spk not in valid_char_ids:
            spk = next(iter(valid_char_ids))
            
        turns.append(TurnInference(
            turn_idx=i,
            character_id=spk,
            gender="unknown",
            age_range="unknown",
            emotion="neutral",
            intensity=0.5,
            tone="neutral",
            register="neutral",
            confidence=hint["confidence"],
            evidence="Text diarization fallback"
        ))
        
    return characters, turns


async def run_casting_director(
    episode_plan: EpisodePlan,
    translations: list[str],
    voice_profiles: list[dict],
    diarization_hints: list[dict] = None,
) -> tuple[list[CharacterInference], list[TurnInference]]:
    """Runs the AI Casting Director to infer character and turn attributes."""
    if diarization_hints is None:
        segs_raw = []
        for i, t in enumerate(episode_plan.turns):
            segs_raw.append({
                "start": t.start,
                "end": t.end,
                "text": t.text
            })
        diarization_hints = infer_speakers_from_text(segs_raw)
        
    if not ai_client.is_available() or not episode_plan.turns:
        return _fail_open_casting(episode_plan, diarization_hints)
        
    # Standardize/format voice info for LLM
    voice_lines = "\n".join(
        f"- {v['name']} ({v.get('gender', '?')}): {v.get('description', '')}".rstrip()
        for v in voice_profiles
    ) or "- Ngọc Linh (nữ): Mặc định"
    
    all_characters: dict[str, CharacterInference] = {}
    all_turns: dict[int, TurnInference] = {}
    
    n = len(episode_plan.turns)
    batch_size = 50
    overlap = 10
    start = 0
    
    while start < n:
        end = min(n, start + batch_size)
        
        # Prepare context for the batch
        batch_lines = []
        for i in range(start, end):
            turn = episode_plan.turns[i]
            vi_text = translations[i] if i < len(translations) else ""
            hint = diarization_hints[i]
            batch_lines.append(
                f"Turn {i} | Inferred Speaker: {hint['speaker']} (conf {hint['confidence']})\n"
                f"  EN: {turn.text}\n"
                f"  VI: {vi_text}"
            )
            
        # Previously known characters to maintain consistency
        known_chars_str = ""
        if all_characters:
            k_list = []
            for cid, c in all_characters.items():
                k_list.append(f"- {cid} (Tên: {c.name}, Giới tính: {c.gender}, Tuổi: {c.age_range})")
            known_chars_str = "NHÂN VẬT ĐÃ BIẾT TỪ CÁC BATCH TRƯỚC:\n" + "\n".join(k_list) + "\n\n"
            
        user_prompt = (
            f"DANH SÁCH GIỌNG CÓ SẴN:\n{voice_lines}\n\n"
            f"{known_chars_str}"
            f"CÁC CÂU THOẠI CẦN PHÂN TÍCH (Turn {start} đến {end-1}):\n"
            + "\n".join(batch_lines) + "\n\n"
            f"Hãy thực hiện phân vai và trả về JSON chính xác."
        )
        
        res = await ai_client.chat_json(_CASTING_SYSTEM_PROMPT, user_prompt)
        
        if res is None or not isinstance(res, dict):
            # Fallback for this batch
            fallback_chars, fallback_turns = _fail_open_casting(
                EpisodePlan(turns=episode_plan.turns[start:end]),
                diarization_hints[start:end]
            )
            batch_chars = fallback_chars
            batch_turns = fallback_turns
        else:
            # Parse and clamp
            batch_chars = _validate_and_clamp_characters(res.get("characters", []))
            valid_cids = {c.character_id for c in batch_chars}
            
            # If AI returned turns without characters, allow "unknown"
            valid_cids.add("unknown")
            # Also allow previously known character ids
            for cid in all_characters:
                valid_cids.add(cid)
                
            batch_turns = _validate_and_clamp_turns(res.get("turns", []), valid_cids, n)
            
        # Merge characters
        for c in batch_chars:
            cid = c.character_id
            if cid in all_characters:
                # Merge personality tags
                exist_tags = set(all_characters[cid].personality_tags)
                exist_tags.update(c.personality_tags)
                all_characters[cid].personality_tags = list(exist_tags)
                # Merge aliases
                exist_aliases = set(all_characters[cid].aliases)
                exist_aliases.update(c.aliases)
                all_characters[cid].aliases = list(exist_aliases)
                # Merge evidence turns
                exist_turns = set(all_characters[cid].evidence_turn_indices)
                exist_turns.update(c.evidence_turn_indices)
                all_characters[cid].evidence_turn_indices = sorted(list(exist_turns))
            else:
                all_characters[cid] = c
                
        # Update turns
        for t in batch_turns:
            # Overwrite or add
            all_turns[t.turn_idx] = t
            
        # Move forward
        start += (batch_size - overlap)
        if end == n:
            break
            
    # Lưới bảo vệ cuối cùng: đảm bảo mọi turn từ 0 đến n-1 đều được gán speaker
    final_turns = []
    final_characters = list(all_characters.values())
    valid_cids = {c.character_id for c in final_characters}
    
    for i in range(n):
        if i in all_turns:
            final_turns.append(all_turns[i])
        else:
            # Fill missing turn from diarization hints
            hint = diarization_hints[i]
            spk = hint["speaker"]
            if spk not in valid_cids:
                spk = next(iter(valid_cids)) if valid_cids else "speaker_a"
            final_turns.append(TurnInference(
                turn_idx=i,
                character_id=spk,
                gender="unknown",
                age_range="unknown",
                emotion="neutral",
                intensity=0.5,
                tone="neutral",
                register="neutral",
                confidence=hint["confidence"],
                evidence="Casting gap filling"
            ))
            
    return final_characters, final_turns
