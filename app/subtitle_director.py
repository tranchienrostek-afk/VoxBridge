"""AI Subtitle Director (Phase 5).

Calls the Azure OpenAI API to decide mood/effect/intensity per transcript,
returns a validated SubtitleEffectPlan.  All AI output is validated and
clamped — raw ASS/FFmpeg tags in the response are rejected.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Optional

from app.subtitle_models import (
    SubtitleEffectPlan,
    SubtitleEffectPreset,
    SubtitleRenderOptions,
    build_subtitle_plan,
)

# Blocklist: strings that look like raw ASS override or FFmpeg filter injection.
_INJECTION_RE = re.compile(r"\\[fnci1-9]|\\fad|\\move|\\t\(|ass=|vf=|-vf|ffmpeg", re.IGNORECASE)


def _reject_injection(text: str) -> bool:
    """Return True if the text contains suspicious ASS/FFmpeg patterns."""
    return bool(_INJECTION_RE.search(text))


def _plan_cache_key(
    segments: list[dict],
    translations: list[str],
    content_mode: str,
    options: SubtitleRenderOptions,
) -> str:
    payload = json.dumps(
        {
            "texts": [s.get("text", "") for s in segments],
            "vi": translations,
            "mode": content_mode,
            "style": options.style_preset.value,
            "effect": options.effect_preset.value,
            "intensity": options.intensity,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


_plan_cache: dict[str, dict] = {}


def _build_prompt(
    segments: list[dict],
    translations: list[str],
    content_mode: str,
    options: SubtitleRenderOptions,
    metrics: dict,
) -> str:
    preview = []
    for i, (seg, vi) in enumerate(zip(segments[:20], translations[:20])):
        dur = round(float(seg.get("end", 0)) - float(seg.get("start", 0)), 2)
        preview.append(f"[{i}] {dur}s | EN: {seg.get('text', '')} | VI: {vi}")
    preview_text = "\n".join(preview)
    total = len(segments)
    avg_dur = round(metrics.get("avg_duration_s", 0), 2)

    return f"""You are a subtitle effect director. Given transcript data, choose appropriate ASS subtitle animation effects.

Content mode: {content_mode}
Total cues: {total} | Average duration: {avg_dur}s
Base style: {options.style_preset.value} | Base effect: {options.effect_preset.value} | Intensity: {options.intensity}

Transcript preview (first 20 cues):
{preview_text}

Respond in JSON only. Schema:
{{
  "global_mood": "calm|educational|energetic|dramatic|technical|comedic",
  "rhythm": "steady|punchy|slow|fast",
  "per_cue": [
    {{
      "idx": 0,
      "effect": "fade|none|soft_pop|emphasis_pulse|glow_pulse|tiny_slide",
      "intensity": "subtle|medium|vivid",
      "highlight_terms": [],
      "mood": "calm|energetic|dramatic|...",
      "reason": "one short reason",
      "confidence": 0.0-1.0
    }}
  ]
}}

Rules:
- Only effect values from the schema. Never include raw ASS tags.
- per_cue length MUST be ≤ {max(1, int(total * 0.20))} (20% of total cues).
- Default to subtle intensity. Only use vivid for dramatic content.
- No motion effects on cues with idx where duration < 0.9s.
- Respond ONLY with valid JSON, no markdown fences."""


async def decide_subtitle_effects(
    turns_or_segments: list,
    translations: list[str],
    content_mode: str,
    options: SubtitleRenderOptions,
    metrics: dict,
) -> SubtitleEffectPlan:
    """Call AI to decide subtitle effects. Falls back to default plan on any error."""
    # Normalize to dict list.
    segments: list[dict] = []
    for item in turns_or_segments:
        if hasattr(item, "to_dict"):
            segments.append({"text": item.text, "start": item.start, "end": item.end})
        elif isinstance(item, dict):
            segments.append(item)

    cache_key = _plan_cache_key(segments, translations, content_mode, options)
    if cache_key in _plan_cache:
        cached_ai = _plan_cache[cache_key]
        return build_subtitle_plan(segments, translations, options, cached_ai)

    prompt = _build_prompt(segments, translations, content_mode, options, metrics)

    ai_plan: Optional[dict] = None
    try:
        from app import ai_director as _ai
        client = _ai._get_ai_client()
        if client is None:
            raise RuntimeError("AI client unavailable")

        response = await client.chat.completions.create(
            model=_ai._get_deployment(),
            messages=[
                {"role": "system", "content": "You are a subtitle effect director. Respond only with valid JSON."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.3,
            max_tokens=1500,
        )
        raw = response.choices[0].message.content or ""

        # Strip markdown fences if present.
        raw = re.sub(r"^```(?:json)?\s*", "", raw.strip(), flags=re.IGNORECASE)
        raw = re.sub(r"\s*```$", "", raw.strip())

        if _reject_injection(raw):
            raise ValueError("AI response contains suspicious ASS/FFmpeg patterns — rejected")

        ai_plan = json.loads(raw)
        _plan_cache[cache_key] = ai_plan

    except Exception as exc:
        print(f"[SUBTITLE_DIRECTOR] AI lỗi, dùng plan mặc định: {exc}", flush=True)

    return build_subtitle_plan(segments, translations, options, ai_plan)
