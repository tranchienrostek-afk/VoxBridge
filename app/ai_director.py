"""
AI Director + AI Translate cho chế độ "AI tự động".

- ``decide_config``: đọc transcript + danh sách giọng + metric nhịp nói → trả
  JSON cấu hình toàn pipeline (giọng, chế độ, engine, emphasis, max_tempo,
  prosody DSP). Validate + clamp server-side.
- ``translate_segments_ai``: dịch từng câu EN→VI theo **ngân sách âm tiết** suy
  từ thời lượng slot, để bản dịch không dài hơn chỗ trống ⇒ không bị nén gấp.

Mọi hàm fail-open: AI hỏng → trả None / dict rỗng; caller tự lùi về Google
Translate + cấu hình mặc định.
"""

from __future__ import annotations

import asyncio
import os
import re
from statistics import median
from typing import Optional
import unicodedata

from . import ai_client
from .dub_helpers import (
    apply_tech_glossary,
    parse_numbered_lines,
    translate_text_google,
)

_VALID_MODES = {"default", "education", "coding", "documentary", "drama"}
_VALID_ENGINES = {"vieneu", "edge_tts"}

# Tốc độ đọc tiếng Việt (âm tiết/giây) dùng để ước ngân sách độ dài câu.
DEFAULT_TARGET_RATE = 4.8

_TRANSLATE_BATCH = 50
# 24, not 12: A/B on the same 1274 cues (gpt-5.4, 2026-09-28) — pre-TTS guard
# 74-85s at 12 vs 52-55s at 24, zero 429/retries in 4 runs. If Azure starts
# throttling, lower AI_TRANSLATE_CONCURRENCY in .env.
_TRANSLATE_CONCURRENCY = max(1, int(os.environ.get("AI_TRANSLATE_CONCURRENCY", "24") or 24))
# Các lượt AI kiểm bản dịch (judge / dịch lại) cũng chia khúc + chạy song song.
# Trước đây cả video (vd 559 câu) nằm trong MỘT lời gọi → với model suy luận
# (gpt-5.x) bước kiểm mất ~3 phút, người dùng phải chờ ngần ấy mới nghe được
# câu đầu tiên của Live Sync (đo 2026-09-28).
_JUDGE_BATCH = 60


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------

def _words(text: str) -> int:
    return len((text or "").split())


def compute_metrics(segments: list[dict]) -> dict:
    """Suy các thống kê nhịp nói từ timestamp + text để feed cho AI Director."""
    n = len(segments)
    if n == 0:
        return {"segment_count": 0, "total_speech_s": 0.0, "words_per_sec": 0.0,
                "avg_segment_s": 0.0, "median_segment_s": 0.0, "total_words": 0}
    durs = [max(0.0, float(s["end"]) - float(s["start"])) for s in segments]
    total_speech = sum(durs) or 1e-6
    total_words = sum(_words(s.get("text", "")) for s in segments)
    return {
        "segment_count": n,
        "total_speech_s": round(total_speech, 1),
        "words_per_sec": round(total_words / total_speech, 2),
        "avg_segment_s": round(sum(durs) / n, 2),
        "median_segment_s": round(float(median(durs)), 2),
        "total_words": total_words,
    }


def _sample_transcript(segments: list[dict], head: int = 25, mid: int = 10) -> str:
    """Lấy mẫu transcript (đầu + giữa) để AI phán đoán chủ đề/văn phong."""
    texts = [s.get("text", "").strip() for s in segments if s.get("text", "").strip()]
    if len(texts) <= head + mid:
        return "\n".join(texts)
    start = texts[:head]
    mid_start = max(head, len(texts) // 2 - mid // 2)
    middle = texts[mid_start: mid_start + mid]
    return "\n".join(start + ["..."] + middle)


# ---------------------------------------------------------------------------
# AI Director — chọn cấu hình
# ---------------------------------------------------------------------------

_DIRECTOR_SYSTEM = (
    "Bạn là đạo diễn lồng tiếng AI cho video tiếng Anh sang tiếng Việt. "
    "Dựa trên transcript, thống kê nhịp nói và danh sách giọng có sẵn, hãy chọn "
    "bộ tham số TỐI ƯU để giọng Việt khớp nhịp giọng Anh và nghe tự nhiên.\n"
    "Chỉ trả về JSON đúng schema sau (không thêm chữ nào ngoài JSON):\n"
    "{\n"
    '  "content_mode": "default|education|coding|documentary|drama",\n'
    '  "tts_engine": "vieneu|edge_tts",   // vieneu: tự nhiên, chọn được giọng; edge_tts: nhanh, 1 giọng nữ\n'
    '  "voice": "<tên giọng trong danh sách, hoặc null cho mặc định>",\n'
    '  "clone_voice": false,              // true để clone âm sắc người nói gốc (chỉ vieneu)\n'
    '  "emphasis_strength": 0.0-1.0,      // nhấn nhá đỉnh năng lượng; 0.5 mặc định\n'
    '  "max_tempo": 1.1-1.6,              // trần tăng tốc giọng Việt để khớp slot; nói nhanh→cao hơn\n'
    '  "prosody": {\n'
    '    "energy_strength": 0.0-1.0,      // bám động lực nội-câu của giọng Anh; 0.55 mặc định\n'
    '    "loud_strength": 0.0-1.0,        // bám độ to tương đối giữa các câu; 0.6 mặc định\n'
    '    "max_gain_db": 0.0-12.0,         // trần khuếch đại độ to; 6.0 mặc định\n'
    '    "onset_cap_ms": 0.0-500.0,       // trần dịch theo thời điểm bắt đầu nói; 250 mặc định\n'
    '    "align_onset": true\n'
    "  },\n"
    '  "reasoning": "1-2 câu tiếng Việt giải thích lựa chọn"\n'
    "}\n"
    "Gợi ý: nội dung lập trình→content_mode=coding; bài giảng→education; "
    "phim tài liệu/kể chuyện→documentary; phim thoại/kịch→drama. Nhịp nói nhanh (words_per_sec cao) "
    "→ tăng max_tempo. Giọng đều đều → tăng emphasis_strength."
)


def _clamp(v, lo, hi, default):
    try:
        return max(lo, min(hi, float(v)))
    except (TypeError, ValueError):
        return default


def _validate_config(raw: dict, voice_names: set[str]) -> dict:
    """Lọc + clamp output của AI về schema an toàn. Field thiếu → bỏ (caller giữ default)."""
    cfg: dict = {}
    if not isinstance(raw, dict):
        return cfg

    mode = raw.get("content_mode")
    if mode in _VALID_MODES:
        cfg["content_mode"] = mode

    engine = raw.get("tts_engine")
    if engine in _VALID_ENGINES:
        cfg["tts_engine"] = engine

    voice = raw.get("voice")
    if isinstance(voice, str) and voice in voice_names:
        cfg["voice"] = voice
    else:
        cfg["voice"] = None  # rõ ràng: không khớp → giọng mặc định

    if isinstance(raw.get("clone_voice"), bool):
        cfg["clone_voice"] = raw["clone_voice"]

    if raw.get("emphasis_strength") is not None:
        cfg["emphasis_strength"] = _clamp(raw["emphasis_strength"], 0.0, 1.0, 0.5)

    if raw.get("max_tempo") is not None:
        cfg["max_tempo"] = _clamp(raw["max_tempo"], 1.1, 1.6, 1.5)

    prosody_raw = raw.get("prosody")
    if isinstance(prosody_raw, dict):
        p: dict = {}
        if prosody_raw.get("energy_strength") is not None:
            p["energy_strength"] = _clamp(prosody_raw["energy_strength"], 0.0, 1.0, 0.55)
        if prosody_raw.get("loud_strength") is not None:
            p["loud_strength"] = _clamp(prosody_raw["loud_strength"], 0.0, 1.0, 0.6)
        if prosody_raw.get("max_gain_db") is not None:
            p["max_gain_db"] = _clamp(prosody_raw["max_gain_db"], 0.0, 12.0, 6.0)
        if prosody_raw.get("onset_cap_ms") is not None:
            p["onset_cap_ms"] = _clamp(prosody_raw["onset_cap_ms"], 0.0, 500.0, 250.0)
        if isinstance(prosody_raw.get("align_onset"), bool):
            p["align_onset"] = prosody_raw["align_onset"]
        if p:
            cfg["prosody"] = p

    if isinstance(raw.get("reasoning"), str):
        cfg["reasoning"] = raw["reasoning"].strip()[:300]

    return cfg


def apply_user_voice_locks(cfg: dict, user_clone: bool) -> dict:
    """Lựa chọn clone giọng của người dùng luôn thắng AI Director.

    Prompt gợi ý mẫu `"clone_voice": false` nên AI hay trả false kèm một giọng
    preset; áp thẳng cfg sẽ lặng lẽ tắt clone mà người dùng đã bật. edge_tts
    không clone được nên cũng khoá engine về vieneu. Trả dict mới.
    """
    if not user_clone:
        return dict(cfg)
    return {**cfg, "clone_voice": True, "tts_engine": "vieneu"}


async def decide_config(segments: list[dict], voices: list[dict], metrics: dict) -> dict:
    """Hỏi AI Director chọn cấu hình. Trả dict đã validate (rỗng nếu AI không khả dụng)."""
    if not ai_client.is_available() or not segments:
        return {}

    voice_lines = "\n".join(
        f"- {v['name']} ({v.get('gender', '?')}): {v.get('description', '')}".rstrip()
        for v in voices
    ) or "- (không có giọng preset; dùng mặc định)"

    user = (
        f"THỐNG KÊ NHỊP NÓI:\n"
        f"- Số phân đoạn: {metrics.get('segment_count')}\n"
        f"- Tổng thời lượng nói: {metrics.get('total_speech_s')} giây\n"
        f"- Tốc độ nói: {metrics.get('words_per_sec')} từ/giây\n"
        f"- Độ dài câu trung bình: {metrics.get('avg_segment_s')} giây (median {metrics.get('median_segment_s')})\n\n"
        f"GIỌNG CÓ SẴN:\n{voice_lines}\n\n"
        f"MẪU TRANSCRIPT:\n{_sample_transcript(segments)}\n\n"
        f"Hãy trả JSON cấu hình tối ưu."
    )

    raw = await ai_client.chat_json(_DIRECTOR_SYSTEM, user)
    if raw is None:
        return {}
    voice_names = {v["name"] for v in voices}
    return _validate_config(raw, voice_names)


# ---------------------------------------------------------------------------
# AI Translate — dịch theo ngân sách âm tiết
# ---------------------------------------------------------------------------

_relationship_memory_cache = ""

def audit_transcript(segments: list[dict]) -> dict:
    """Kiểm tra tính sạch và đầy đủ của transcript đầu vào.
    
    Findings có thể có mức độ cảnh báo hoặc lỗi.
    Trả về dict: {"clean": bool, "findings": list[str]}
    """
    findings = []
    if not segments:
        findings.append("Transcript rỗng hoặc không có phân đoạn nào.")
        return {"clean": False, "findings": findings}
        
    blank_count = 0
    total_len = len(segments)
    for i, seg in enumerate(segments):
        txt = (seg.get("text") or "").strip()
        if not txt:
            blank_count += 1
            
    if blank_count > 0:
        findings.append(f"Có {blank_count}/{total_len} phân đoạn rỗng không chứa ký tự.")
        
    # Check if more than 30% are blank -> not clean
    if blank_count / total_len > 0.3:
        clean = False
    else:
        clean = len(findings) == 0
        
    return {"clean": clean, "findings": findings}


async def extract_relationship_memory(segments: list[dict], run_dir: Optional[str] = None) -> str:
    """Trích xuất mối quan hệ nhân vật và cách xưng hô cho drama từ casting artifacts."""
    from app.artifacts import load_artifact
    if not ai_client.is_available():
        return ""
        
    characters = []
    if run_dir:
        characters = load_artifact(run_dir, "character_inference") or []
        
    char_list_str = ""
    if characters:
        char_list_str = "DANH SÁCH NHÂN VẬT THOẠI:\n"
        for c in characters:
            char_list_str += f"- {c.get('character_id')}: {c.get('description', '')} (Gender: {c.get('gender', '?')})\n"
            
    dialogue_sample = _sample_transcript(segments, head=40, mid=20)
    
    system_prompt = (
        "Bạn là biên kịch và chuyên gia Việt hóa phim truyền hình/kịch.\n"
        "Nhiệm vụ của bạn là đọc danh sách nhân vật thoại và một đoạn thoại mẫu, "
        "sau đó xác định các cặp nhân vật tương tác chính, mối quan hệ giữa họ, "
        "và đề xuất CÁCH XƯNG HÔ TIẾNG VIỆT tự nhiên, nhất quán nhất (ví dụ: anh-em, tôi-cô, mày-tao, bố-con, cháu-ông).\n"
        "Chỉ liệt kê các mối quan hệ dưới dạng danh sách ngắn gọn, ví dụ:\n"
        "- Nhân vật A -> Nhân vật B: gọi là 'anh', xưng 'em'\n"
        "- Nhân vật B -> Nhân vật A: gọi là 'em', xưng 'anh'\n"
        "Không giải thích dài dòng."
    )
    
    user_prompt = (
        f"{char_list_str}\n"
        f"MẪU THOẠI TRONG PHIM:\n{dialogue_sample}\n\n"
        "Hãy xác định và xuất ra bảng quy tắc xưng hô xưng-gọi phù hợp cho tiếng Việt."
    )
    
    try:
        memory = await ai_client.chat_text(system_prompt, user_prompt)
        return (memory or "").strip()
    except Exception as e:
        print(f"[WARN] extract_relationship_memory error: {e}", flush=True)
        return ""


_MODE_GUIDANCE = {
    "default": "Dùng ngôn ngữ nói tự nhiên, tránh văn viết cứng nhắc. Thuật ngữ phổ biến giữ tiếng Anh (API, server, cloud).",
    "education": "Văn phong giảng dạy: rõ ràng, trực tiếp, dễ hiểu. Chú thích ngắn thuật ngữ chuyên ngành khi cần.",
    "coding": "GIỮ NGUYÊN tiếng Anh các thuật ngữ kỹ thuật (function, variable, class, commit, branch, merge, deploy, build, test, debug, API, endpoint, framework, repository, dependency, agent, prompt, Claude Code...) và tên công nghệ (React, Docker, Git...).",
    "documentary": "Văn phong thuyết minh phim tài liệu: truyền cảm, giàu hình ảnh, câu chủ động. Giữ nguyên tên riêng, địa danh.",
    "drama": "Thoại phim/truyền hình: tiếng Việt nói TỰ NHIÊN như người đang diễn, đúng cảm xúc của câu (giận/sợ/mỉa mai/thân mật...). Giữ ĐẠI TỪ XƯNG HÔ nhất quán theo quan hệ nhân vật (tôi/anh/em/ông/bà/mày/tao...). Ngắn gọn để khớp khẩu hình. Giữ nguyên tên riêng. Tránh văn dịch cứng, ưu tiên khẩu ngữ đời thường.",
}


def _budget(seg: dict, target_rate: float) -> int:
    dur = max(0.0, float(seg["end"]) - float(seg["start"]))
    return max(2, round(dur * target_rate))


_TECHNICAL_ENGLISH_TERMS = {
    "agent",
    "api",
    "backend",
    "branch",
    "build",
    "class",
    "claude",
    "cloud",
    "code",
    "commit",
    "debug",
    "dependency",
    "deploy",
    "docker",
    "endpoint",
    "framework",
    "frontend",
    "function",
    "git",
    "prompt",
    "react",
    "repository",
    "server",
    "test",
}

_ASCII_WORD_RE = re.compile(r"(?<![^\W\d_])[A-Za-z][A-Za-z0-9_+-]*(?![^\W\d_])")
_DEFAULT_ALLOWED_ENGLISH_TERMS = {"api", "cloud", "server"}
_COMMON_ALLOWED_ENGLISH = {"caillou"}
_VI_ASCII_WORDS = {
    "anh",
    "ba",
    "bac",
    "bo",
    "chau",
    "chi",
    "chu",
    "co",
    "con",
    "di",
    "em",
    "me",
    "minh",
    "ong",
    "tao",
    "thoi",
    "toi",
    "tui",
}


def translation_budget(seg: dict, target_rate: float = DEFAULT_TARGET_RATE) -> int:
    return _budget(seg, target_rate)


def _strip_accents(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def _word_tokens(text: str) -> list[str]:
    return re.findall(r"[A-Za-zÀ-ỹ0-9_+-]+", (text or "").lower())


def _latin_words(text: str) -> list[str]:
    return _ASCII_WORD_RE.findall(text or "")


def _is_nearly_same_text(source: str, translation: str) -> bool:
    src = _strip_accents(source).lower().strip()
    vi = _strip_accents(translation).lower().strip()
    if not src or not vi:
        return False
    if src == vi:
        return True
    src_tokens = set(_word_tokens(src))
    vi_tokens = set(_word_tokens(vi))
    if not src_tokens or not vi_tokens:
        return False
    overlap = len(src_tokens & vi_tokens) / max(1, len(src_tokens))
    return overlap >= 0.8 and len(vi_tokens) >= max(2, int(len(src_tokens) * 0.8))


def _proper_source_words(source_text: str) -> set[str]:
    allowed: set[str] = set()
    for pos, token in enumerate(_latin_words(source_text)):
        if len(token) <= 1:
            continue
        has_internal_cap = any(ch.isupper() for ch in token[1:])
        if token.isupper() or has_internal_cap or token[0].isupper():
            allowed.add(token.lower())
    return allowed


def _allowed_english_words(content_mode: str, source_text: str = "") -> set[str]:
    allowed = set(_COMMON_ALLOWED_ENGLISH)
    allowed.update(_VI_ASCII_WORDS)
    allowed.update(_proper_source_words(source_text))
    if content_mode == "default":
        allowed.update(_DEFAULT_ALLOWED_ENGLISH_TERMS)
    if content_mode == "coding":
        allowed.update(_TECHNICAL_ENGLISH_TERMS)
    return allowed


def _has_english_leakage(text: str, content_mode: str, source_text: str = "") -> bool:
    words = [w.lower() for w in _latin_words(text)]
    if not words:
        return False
    allowed = _allowed_english_words(content_mode, source_text)
    leaked = [w for w in words if w not in allowed and len(w) > 1]
    return len(leaked) >= 2


# ---------------------------------------------------------------------------
# Phase 2 — Prosody Ledger / Speakability
# Đo "đọc được không" TRƯỚC TTS. Tiếng Việt đơn âm tiết → mỗi từ = 1 âm tiết.
# speakability < 0.72 → bắt AI dịch lại ngắn/khẩu ngữ hơn trước khi tốn TTS.
# ---------------------------------------------------------------------------

_HEAVY_TONE_RE = re.compile(r'[àằầẫậèềẹẻệìịòồổởỡộùừửữựỳỷ]', re.IGNORECASE)
_PUNCT_RE = re.compile(r'[,;:.!?]')


def _count_vi_syllables(text: str) -> int:
    """Đếm âm tiết tiếng Việt (tiếng Việt đơn âm tiết → mỗi từ = 1 âm tiết)."""
    return len([w for w in re.split(r'[\s]+', (text or "").strip()) if w])


def check_speakability(
    seg: dict,
    vi_text: str,
    target_rate: float = DEFAULT_TARGET_RATE,
) -> dict:
    """Đo khả năng đọc của bản dịch VI trước khi chi phí TTS.

    Trả về dict: {score, ok, syllable_fit, pause_affordance, tone_safety,
                  emotion_breath, actual_syllables, budget_syllables, reason,
                  recommend_shorter}.
    score ≥ 0.72 → ổn; < 0.72 → nên dịch lại ngắn/khẩu ngữ hơn.
    """
    dur = max(0.0, float(seg.get("end", 0.0)) - float(seg.get("start", 0.0)))
    vi = (vi_text or "").strip()

    if not vi or dur < 0.3:
        return {"score": 1.0, "ok": True, "reason": "câu rỗng hoặc quá ngắn"}

    budget = max(2.0, dur * target_rate)
    actual = _count_vi_syllables(vi)

    # syllable_fit: vừa ngân sách → 1.0; vượt → giảm
    syllable_fit = min(1.0, budget / max(actual, 1))

    # pause_affordance: dấu câu tạo điểm nghỉ tự nhiên
    punct_count = len(_PUNCT_RE.findall(vi))
    pa = min(1.0, punct_count / max(1, actual / 4.0))
    pause_affordance = 0.6 + 0.4 * pa

    # tone_safety: tiếng Việt có thanh điệu — tỉ lệ thanh nặng cao + vượt ngân sách → rủi ro méo
    total_chars = len(vi.replace(" ", ""))
    heavy = len(_HEAVY_TONE_RE.findall(vi))
    if total_chars > 0 and syllable_fit < 1.0:
        tone_risk_factor = (heavy / total_chars) * (1.0 - syllable_fit)
        tone_safety = max(0.0, 1.0 - tone_risk_factor * 2.0)
    else:
        tone_safety = 1.0

    # emotion_breath: chuỗi từ liên tiếp không dấu nghỉ → hụt hơi
    max_run = 0
    cur = 0
    for token in re.split(r'\s+', vi):
        if _PUNCT_RE.search(token):
            max_run = max(max_run, cur)
            cur = 0
        else:
            cur += 1
    max_run = max(max_run, cur)
    emotion_breath = float(max(0.0, 1.0 - max(0, max_run - 8) / 8.0))

    score = (
        0.30 * syllable_fit
        + 0.22 * pause_affordance
        + 0.18 * tone_safety
        + 0.15 * emotion_breath
        + 0.15 * syllable_fit  # semantic_density ≈ syllable_fit (Phase 1 lite)
    )

    ok = score >= 0.72
    reason = ""
    if not ok:
        if syllable_fit < 0.75:
            reason = f"quá dài ({actual} âm tiết, ngân sách {budget:.0f})"
        elif emotion_breath < 0.5:
            reason = f"thiếu ngắt thở ({max_run} từ liên tiếp)"
        else:
            reason = f"điểm đọc thấp ({score:.2f})"

    return {
        "score": round(score, 3),
        "ok": ok,
        "syllable_fit": round(syllable_fit, 3),
        "pause_affordance": round(pause_affordance, 3),
        "tone_safety": round(tone_safety, 3),
        "emotion_breath": round(emotion_breath, 3),
        "actual_syllables": actual,
        "budget_syllables": round(budget),
        "reason": reason,
        "recommend_shorter": not ok and syllable_fit < 0.85,
    }


def build_speakability_rewrite_items(
    segments: list[dict],
    translations: list[str],
    content_mode: str = "default",
    target_rate: float = DEFAULT_TARGET_RATE,
) -> list[dict]:
    items: list[dict] = []
    for idx, seg in enumerate(segments):
        vi = (translations[idx] if idx < len(translations) else "") or ""
        spk = check_speakability(seg, vi, target_rate)
        if spk.get("recommend_shorter"):
            budget_tight = max(2, int(spk["budget_syllables"] * 0.90))
            items.append({
                "idx": idx,
                "text": seg.get("text", ""),
                "current": vi,
                "budget": budget_tight,
                "reason": "speakability_short",
            })
    return items


def find_translation_quality_issues(
    segments: list[dict],
    translations: list[str],
    content_mode: str = "default",
    target_rate: float = DEFAULT_TARGET_RATE,
) -> list[dict]:
    issues: list[dict] = []
    for idx, seg in enumerate(segments):
        en = (seg.get("text") or "").strip()
        vi = (translations[idx] if idx < len(translations) else "") or ""
        vi = vi.strip()
        if not en:
            continue
        if not vi:
            issues.append({
                "idx": idx,
                "code": "missing_translation",
                "severity": "blocking",
                "message": "Speech segment has no Vietnamese translation.",
            })
            continue
        if _is_nearly_same_text(en, vi):
            issues.append({
                "idx": idx,
                "code": "english_unchanged",
                "severity": "blocking",
                "message": "Translation is identical or nearly identical to source English.",
            })
            continue
        if _has_english_leakage(vi, content_mode, en):
            issues.append({
                "idx": idx,
                "code": "english_leakage",
                "severity": "warning",
                "message": "Translation contains accidental English leakage.",
            })
        budget = translation_budget(seg, target_rate)
        if _words(vi) > budget:
            issues.append({
                "idx": idx,
                "code": "over_budget",
                "severity": "warning",
                "message": f"Translation has {_words(vi)} words, above budget {budget}.",
            })
    return issues


async def repair_translation_issues(
    segments: list[dict],
    translations: list[str],
    issues: list[dict],
    content_mode: str = "default",
    target_rate: float = DEFAULT_TARGET_RATE,
) -> list[str]:
    if not issues:
        return translations

    def _issue_idx(issue: dict) -> int | None:
        try:
            idx = int(issue["idx"])
        except (KeyError, TypeError, ValueError):
            return None
        return idx if idx >= 0 else None

    flagged = sorted({idx for issue in issues if (idx := _issue_idx(issue)) is not None})
    if not flagged:
        return translations

    issue_by_idx: dict[int, list[str]] = {}
    for issue in issues:
        idx = _issue_idx(issue)
        if idx is None:
            continue
        issue_by_idx.setdefault(idx, []).append(str(issue.get("code", "quality_issue")))

    items = []
    for idx in flagged:
        if idx < 0 or idx >= len(segments):
            continue
        items.append({
            "idx": idx,
            "text": segments[idx].get("text", ""),
            "current": translations[idx] if idx < len(translations) else "",
            "budget": translation_budget(segments[idx], target_rate),
            "reason": ",".join(issue_by_idx.get(idx, [])),
        })
    if not items:
        return translations

    try:
        fixes = await _retranslate(
            items,
            content_mode,
            "Sửa các câu bị đánh dấu trước khi TTS: không để lẫn tiếng Anh ngoài thuật ngữ hợp lệ, "
            "không giữ nguyên câu EN, rút gọn để đọc vừa slot, vẫn tự nhiên và đúng nghĩa.",
        )
    except Exception as e:
        print(f"[AI] repair_translation_issues lỗi: {e} — giữ bản dịch cũ", flush=True)
        return translations

    if not fixes:
        return translations

    repaired = list(translations)
    if len(repaired) < len(segments):
        repaired.extend([""] * (len(segments) - len(repaired)))
    for idx, vi in fixes.items():
        if 0 <= idx < len(repaired) and vi and vi.strip():
            repaired[idx] = vi.strip()
    return repaired


async def guard_and_refine_translations(
    segments: list[dict],
    translations: list[str],
    content_mode: str = "default",
    target_rate: float = DEFAULT_TARGET_RATE,
    run_judge: bool = True,
) -> list[str]:
    """Guard bản dịch trước TTS: deterministic detect → AI repair → AI judge.

    ``run_judge=False`` bỏ lượt LLM judge (dùng cho cache hit: bản cache đã được
    judge trước khi lưu → khỏi trả phí round-trip LLM lại). Vẫn chạy deterministic
    + repair khi có issue. Fail-open: AI tắt/lỗi → giữ bản tốt nhất hiện có.
    """
    if not segments:
        return translations

    ai_available = ai_client.is_available()
    issues = find_translation_quality_issues(segments, translations, content_mode, target_rate)
    repaired = translations
    if issues and ai_available:
        repaired = await repair_translation_issues(
            segments, translations, issues, content_mode, target_rate
        )

    if not ai_available or not run_judge:
        return repaired

    # Phase 2 Speakability pre-check: retranslate câu dài quá ngân sách TRƯỚC judge
    if ai_available:
        spk_items = build_speakability_rewrite_items(
            segments, repaired, content_mode, target_rate
        )
        if spk_items:
            try:
                spk_fixes = await _retranslate(
                    spk_items,
                    content_mode,
                    "Câu này VƯỢT NGÂN SÁCH ÂM TIẾT — rút NGẮN tối đa, giữ đúng nghĩa, "
                    "thêm dấu phẩy nếu câu dài để tạo điểm nghỉ thở.",
                )
                if spk_fixes:
                    repaired_list = list(repaired)
                    while len(repaired_list) < len(segments):
                        repaired_list.append("")
                    for idx2, vi2 in spk_fixes.items():
                        if 0 <= idx2 < len(repaired_list) and vi2.strip():
                            repaired_list[idx2] = vi2.strip()
                    repaired = repaired_list
            except Exception as spk_e:
                print(f"[AI] speakability retranslate fail-open: {spk_e}", flush=True)

    try:
        return await judge_and_refine(segments, repaired, content_mode, target_rate)
    except Exception as e:
        print(f"[AI] guard judge fail-open: {e} — giữ bản dịch đã sửa", flush=True)
        return repaired


def _translate_system(content_mode: str) -> str:
    guidance = _MODE_GUIDANCE.get(content_mode, _MODE_GUIDANCE["default"])
    if content_mode == "drama" and _relationship_memory_cache:
        guidance += f"\nQuy tắc xưng hô bắt buộc giữa các nhân vật:\n{_relationship_memory_cache}"
    return (
        "Bạn là dịch giả lồng tiếng Anh→Việt chuyên nghiệp. Dịch để đọc thành tiếng "
        "khớp thời lượng video, tự nhiên như lời giảng/thoại Việt.\n"
        "Quy tắc định dạng BẮT BUỘC:\n"
        "- Giữ nguyên mã [n] ở đầu mỗi dòng.\n"
        "- Mỗi câu KHÔNG vượt quá số từ tối đa ghi trong ngoặc (≤K từ) — ưu tiên ngắn gọn, "
        "súc tích, có thể lược bỏ từ thừa miễn giữ đúng nghĩa.\n"
        "- Chỉ in ra các dòng '[n] bản dịch', tuyệt đối không thêm giải thích hay ghi chú.\n"
        "Quy tắc chất lượng:\n"
        "- Dịch theo ý, không dịch từng chữ; làm sạch lỗi ASR/transcript tự động và sửa từ nghe nhầm theo ngữ cảnh.\n"
        "- Giữ nhất quán thuật ngữ xuyên suốt khóa học; tên tool, tên file, command và thuật ngữ IT phổ biến giữ tiếng Anh khi tự nhiên.\n"
        "- Không thêm kiến thức ngoài nội dung gốc, không giải thích thay người giảng.\n"
        "- Tự đọc thành tiếng từng câu; câu nào TTS dễ đọc vấp thì viết lại ngắn, rõ, mượt.\n"
        f"- {guidance}\n"
        "- Mục tiêu cuối: bản Việt sạch, rõ, mượt, nghe được ngay."
    )


async def _translate_batch(batch: list[tuple[int, dict]], content_mode: str,
                           target_rate: float) -> dict[int, str]:
    """Dịch 1 batch (list (1-based idx, segment)) → {idx: vi}. Lỗi → {} (caller fallback)."""
    lines = [
        f"[{idx}] (≤{_budget(seg, target_rate)} từ) {seg.get('text', '').strip()}"
        for idx, seg in batch
    ]
    user = "Dịch các dòng sau:\n\n" + "\n".join(lines)
    text = await ai_client.chat_text(_translate_system(content_mode), user)
    if not text:
        return {}
    return parse_numbered_lines(text)


async def translate_segments_ai(
    segments: list[dict],
    content_mode: str = "default",
    target_rate: float = DEFAULT_TARGET_RATE,
    run_dir: Optional[str] = None,
) -> Optional[list[str]]:
    """Dịch toàn bộ segment qua AI theo ngân sách độ dài.

    Trả list cùng độ dài ``segments``; câu nào AI thiếu → fallback Google
    Translate cho riêng câu đó. Trả ``None`` nếu AI hoàn toàn không khả dụng
    (caller dùng đường dịch khác).
    """
    global _relationship_memory_cache
    if content_mode == "drama" and ai_client.is_available():
        _relationship_memory_cache = await extract_relationship_memory(segments, run_dir)
    else:
        _relationship_memory_cache = ""

    n = len(segments)
    if n == 0:
        return []
    if not ai_client.is_available():
        return None

    # Chia batch (1-based index để khớp parse_numbered_lines / phần còn lại của pipeline).
    batches: list[list[tuple[int, dict]]] = []
    for start in range(0, n, _TRANSLATE_BATCH):
        chunk = [(i + 1, segments[i]) for i in range(start, min(start + _TRANSLATE_BATCH, n))]
        batches.append(chunk)

    sem = asyncio.Semaphore(_TRANSLATE_CONCURRENCY)

    async def run(batch):
        async with sem:
            try:
                return await _translate_batch(batch, content_mode, target_rate)
            except Exception:
                return {}

    parsed_list = await asyncio.gather(*(run(b) for b in batches))
    merged: dict[int, str] = {}
    for d in parsed_list:
        merged.update(d)

    if not merged:
        return None  # AI không trả gì hữu ích → để caller fallback toàn bộ

    # Ráp kết quả; câu thiếu → Google Translate riêng lẻ.
    from deep_translator import GoogleTranslator
    loop = asyncio.get_running_loop()
    # source="auto": phu de nguon co the khong phai tieng Anh (YouTube "-orig"
    # cua ngon ngu khac), nen de Google tu nhan dien thay vi ep "en" — ep sai
    # nguon thi Google tra ve gan nhu nguyen van.
    translator = GoogleTranslator(source="auto", target="vi")

    result: list[str] = []
    for i in range(1, n + 1):
        vi = merged.get(i, "").strip()
        if not vi:
            try:
                vi = await loop.run_in_executor(
                    None, translate_text_google, translator, segments[i - 1].get("text", "")
                ) or ""
            except Exception:
                vi = ""
        if content_mode == "coding" and vi:
            vi = apply_tech_glossary(vi)
        result.append(vi)
    return result


# ---------------------------------------------------------------------------
# Vòng lặp đánh giá–tinh chỉnh: dịch lại tập con (fit / giám khảo)
# ---------------------------------------------------------------------------

async def _retranslate(items: list[dict], content_mode: str, extra_guidance: str) -> dict[int, str]:
    """Dịch lại một TẬP CON câu (chia khúc ``_TRANSLATE_BATCH``, song song).

    Trả ``{idx: vi}``. Khúc nào lỗi thì bỏ khúc đó (fail-open từng phần), các
    khúc khác vẫn được dùng.
    """
    if not items or not ai_client.is_available():
        return {}
    batches = [items[i:i + _TRANSLATE_BATCH] for i in range(0, len(items), _TRANSLATE_BATCH)]
    sem = asyncio.Semaphore(_TRANSLATE_CONCURRENCY)

    async def run(batch: list[dict]) -> dict[int, str]:
        async with sem:
            return await _retranslate_batch(batch, content_mode, extra_guidance)

    results = await asyncio.gather(*(run(b) for b in batches), return_exceptions=True)
    merged: dict[int, str] = {}
    for result in results:
        if isinstance(result, dict):
            merged.update(result)
        elif isinstance(result, BaseException):
            print(f"[AI] dịch lại một khúc lỗi ({type(result).__name__}) — bỏ qua khúc đó", flush=True)
    return merged


async def _retranslate_batch(items: list[dict], content_mode: str, extra_guidance: str) -> dict[int, str]:
    """Dịch lại một TẬP CON câu, trả ``{idx: vi}`` (idx 0-based theo caller).

    ``items``: list ``{"idx": int, "text": en, "budget": <số từ tối đa>}``.
    Đánh số cục bộ 1-based cho prompt rồi map ngược về ``idx`` gốc. Fail-open:
    AI tắt / rỗng / parse hỏng → ``{}`` (caller giữ bản cũ).
    """
    if not items or not ai_client.is_available():
        return {}

    local_to_idx: dict[int, int] = {}
    lines: list[str] = []
    for local_n, it in enumerate(items, start=1):
        local_to_idx[local_n] = it["idx"]
        budget = max(2, int(it.get("budget", 6)))
        lines.append(f"[{local_n}] (≤{budget} từ) {(it.get('text') or '').strip()}")

    system = _translate_system(content_mode) + "\n" + extra_guidance
    user = "Dịch lại các dòng sau:\n\n" + "\n".join(lines)
    text = await ai_client.chat_text(system, user)
    if not text:
        return {}

    parsed = parse_numbered_lines(text)  # {local_n: vi}
    out: dict[int, str] = {}
    for local_n, vi in parsed.items():
        idx = local_to_idx.get(local_n)
        if idx is None or not (vi or "").strip():
            continue
        v = vi.strip()
        if content_mode == "coding":
            v = apply_tech_glossary(v)
        out[idx] = v
    return out


async def retranslate_tighter(items: list[dict], content_mode: str = "default") -> dict[int, str]:
    """Dịch lại NGẮN HƠN các câu bị tràn slot (đọc gấp). Dùng cho vòng lặp fit.

    ``items``: list ``{"idx","text","budget"}`` (budget đã siết chặt hơn).
    """
    return await _retranslate(
        items,
        content_mode,
        "QUAN TRỌNG: các câu này ở vòng trước DÀI QUÁ slot nên đọc bị gấp. "
        "Hãy rút NGẮN HƠN NỮA: giữ đúng ý chính, lược từ thừa, vẫn nói tự nhiên.",
    )


_JUDGE_SYSTEM = (
    "Bạn là biên tập viên lồng tiếng Anh→Việt khó tính. Cho danh sách (EN → VI hiện tại), "
    "hãy chỉ ra các dòng VI CHƯA ĐẠT: đọc lên không tự nhiên, sai/lệch nghĩa so với EN, "
    "hoặc lủng củng. Chỉ trả JSON đúng dạng:\n"
    '{"flagged": [{"n": <số dòng>, "reason": "<lý do ngắn>"}]}\n'
    "Nếu tất cả đều ổn → {\"flagged\": []}. Tuyệt đối không in gì ngoài JSON."
)


async def judge_and_refine(
    segments: list[dict],
    translations: list[str],
    content_mode: str = "default",
    target_rate: float = DEFAULT_TARGET_RATE,
    max_flagged: int = 40,
) -> list[str]:
    """Một lượt LLM 'giám khảo' độ tự nhiên + sát nghĩa, dịch lại các câu kém.

    Text-only (không cần audio) ⇒ ở luồng AI auto chạy song song với tải video.
    Trả về list mới (bất biến). Fail-open: AI tắt / lỗi / không flag → trả
    ``translations`` nguyên trạng.
    """
    n = len(segments)
    if n == 0 or not ai_client.is_available():
        return translations

    pairs: list[tuple[int, str, str]] = []
    for i in range(n):
        vi = (translations[i] if i < len(translations) else "") or ""
        en = (segments[i].get("text", "") or "").strip()
        if en and vi.strip():
            pairs.append((i + 1, en, vi.strip()))
    if not pairs:
        return translations

    chunks = [pairs[i:i + _JUDGE_BATCH] for i in range(0, len(pairs), _JUDGE_BATCH)]
    sem = asyncio.Semaphore(_TRANSLATE_CONCURRENCY)

    async def judge_chunk(chunk: list[tuple[int, str, str]]) -> list[int]:
        allowed = {ln for ln, _, _ in chunk}
        user = "Đánh giá các dòng (EN → VI):\n\n" + "\n".join(
            f"[{ln}] EN: {en}\n     VI: {vi}" for ln, en, vi in chunk
        )
        try:
            async with sem:
                verdict = await ai_client.chat_json(_JUDGE_SYSTEM, user)
        except Exception as e:
            print(f"[AI] judge_and_refine lỗi judge một khúc: {e} — giữ bản dịch khúc đó", flush=True)
            return []
        if not isinstance(verdict, dict):
            return []
        found: list[int] = []
        for item in (verdict.get("flagged") or []):
            if not isinstance(item, dict):
                continue
            try:
                k = int(item.get("n"))
            except (TypeError, ValueError):
                continue
            if k in allowed and k not in found:
                found.append(k)
        return found

    # Khúc nào lỗi chỉ mất cờ của khúc đó; khúc khác vẫn được sửa.
    per_chunk = await asyncio.gather(*(judge_chunk(c) for c in chunks))
    flagged: list[int] = []
    for found in per_chunk:
        for k in found:
            if k not in flagged:
                flagged.append(k)
    if not flagged:
        return translations
    flagged = flagged[:max_flagged]

    items = [
        {"idx": k - 1, "text": segments[k - 1].get("text", ""), "budget": _budget(segments[k - 1], target_rate)}
        for k in flagged
    ]
    try:
        fixes = await _retranslate(
            items,
            content_mode,
            "Hãy CẢI THIỆN để đọc thành tiếng TỰ NHIÊN hơn và SÁT NGHĨA EN hơn; "
            "giữ trong ngân sách từ, đừng dịch word-by-word.",
        )
    except Exception as e:
        print(f"[AI] judge_and_refine lỗi dịch lại: {e} — giữ bản dịch cũ", flush=True)
        return translations

    if not fixes:
        return translations
    refined = list(translations)
    for idx, vi in fixes.items():
        if 0 <= idx < len(refined):
            refined[idx] = vi
    return refined
