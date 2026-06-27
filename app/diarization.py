"""Text-based speaker diarization hints for AI Voice Casting.

Analyzes transcripts and translations to infer speaker turns before AI casting.
"""

from __future__ import annotations
import re


def infer_speakers_from_text(segments: list[dict]) -> list[dict]:
    """Analyzes segment texts (English or translated) to infer speaker turns.
    
    Returns a list of dicts with:
      - turn_idx: int
      - speaker: str ("speaker_A", "speaker_B", or custom name if bracketed/labeled)
      - confidence: float (0.0 to 1.0)
    """
    inferred = []
    current_speaker = "speaker_A"
    prev_end = 0.0
    
    for i, seg in enumerate(segments):
        text = seg.get("text", "").strip()
        start = float(seg.get("start", 0.0))
        
        # Check explicit labels:
        # 1. Bracketed/Parenthesized: [Speaker Name] or (Speaker Name)
        # 2. Colon-prefixed: "Speaker Name: ..." or "- Speaker Name: ..."
        match_bracket = re.match(r'^\[([^\]]+)\]\s*(.*)', text)
        match_paren = re.match(r'^\(([^)]+)\)\s*(.*)', text)
        match_colon = re.match(r'^([A-Z][a-zA-Z\s_]{1,20}):\s*(.*)', text)
        match_dash_colon = re.match(r'^-\s*([A-Z][a-zA-Z\s_]{1,20}):\s*(.*)', text)
        
        speaker_detected = None
        confidence = 0.3
        
        if match_bracket:
            speaker_detected = match_bracket.group(1).strip()
            confidence = 0.9
        elif match_paren:
            speaker_detected = match_paren.group(1).strip()
            confidence = 0.7
        elif match_dash_colon:
            speaker_detected = match_dash_colon.group(1).strip()
            confidence = 0.9
        elif match_colon:
            # Avoid matching words like "Note: ..." or "Warning: ..."
            speaker_candidate = match_colon.group(1).strip()
            if speaker_candidate.lower() not in ("note", "warning", "tip", "important", "caution"):
                speaker_detected = speaker_candidate
                confidence = 0.8
        
        if speaker_detected:
            current_speaker = speaker_detected.lower().replace(" ", "_")
        elif text.startswith("-"):
            # Alternating speaker detection when dialogue dashes are used
            if i > 0 and segments[i-1].get("text", "").strip().startswith("-"):
                # Toggle speaker
                current_speaker = "speaker_B" if current_speaker == "speaker_A" else "speaker_A"
            else:
                current_speaker = "speaker_A"
            speaker_detected = current_speaker
            confidence = 0.5
        else:
            # Time gap-based speaker switch check (if speaker is silent for >3s, keep speaker or reset)
            if i > 0 and (start - prev_end) > 3.0:
                pass
            speaker_detected = current_speaker
            confidence = 0.3
            
        prev_end = float(seg.get("end", 0.0))
        inferred.append({
            "turn_idx": i,
            "speaker": speaker_detected.lower().replace(" ", "_") if speaker_detected else "unknown",
            "confidence": confidence
        })
        
    return inferred
