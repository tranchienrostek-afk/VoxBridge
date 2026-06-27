import pytest

from app import ai_director


def test_translation_budget_uses_speakable_vietnamese_rate():
    seg = {"start": 0.0, "end": 3.0, "text": "This is a compact sentence"}

    assert ai_director.translation_budget(seg) == 14
    assert ai_director.translation_budget(seg) < 17


def test_find_translation_quality_issues_flags_identical_english():
    segments = [{"start": 0.0, "end": 2.0, "text": "Caillou had enjoyed a long summer break"}]
    translations = ["Caillou had enjoyed a long summer break"]

    issues = ai_director.find_translation_quality_issues(segments, translations, "default")

    assert issues == [
        {
            "idx": 0,
            "code": "english_unchanged",
            "severity": "blocking",
            "message": "Translation is identical or nearly identical to source English.",
        }
    ]


def test_find_translation_quality_issues_flags_mixed_english_default():
    segments = [{"start": 0.0, "end": 2.0, "text": "Open the project dashboard"}]
    translations = ["Mở project dashboard lên nhé"]

    issues = ai_director.find_translation_quality_issues(segments, translations, "default")

    assert [issue["code"] for issue in issues] == ["english_leakage"]
    assert issues[0]["idx"] == 0


def test_find_translation_quality_issues_allows_coding_terms():
    segments = [{"start": 0.0, "end": 3.0, "text": "Commit the React Docker API changes"}]
    translations = ["Commit thay đổi React Docker API vào branch chính"]

    issues = ai_director.find_translation_quality_issues(segments, translations, "coding")

    assert issues == []


def test_find_translation_quality_issues_flags_over_budget_text():
    segments = [{"start": 0.0, "end": 1.0, "text": "Hello"}]
    translations = ["đây là một câu tiếng việt quá dài để đọc trong một giây"]

    issues = ai_director.find_translation_quality_issues(segments, translations, "default")

    assert any(issue["code"] == "over_budget" for issue in issues)


def test_find_translation_quality_issues_preserves_good_translation():
    segments = [{"start": 0.0, "end": 2.0, "text": "Good morning, Mom"}]
    translations = ["Chào mẹ buổi sáng"]

    issues = ai_director.find_translation_quality_issues(segments, translations, "drama")

    assert issues == []


@pytest.mark.asyncio
async def test_repair_translation_issues_only_sends_flagged_indices(monkeypatch):
    captured = {}

    async def fake_retranslate(items, content_mode, extra_guidance):
        captured["items"] = items
        captured["content_mode"] = content_mode
        captured["extra_guidance"] = extra_guidance
        return {0: "Caillou đã tận hưởng kỳ nghỉ hè dài"}

    monkeypatch.setattr(ai_director, "_retranslate", fake_retranslate)

    segments = [
        {"start": 0.0, "end": 3.0, "text": "Caillou had enjoyed a long summer break"},
        {"start": 3.0, "end": 5.0, "text": "Good morning, Mom"},
    ]
    translations = ["Caillou had enjoyed a long summer break", "Chào mẹ buổi sáng"]
    issues = ai_director.find_translation_quality_issues(segments, translations, "default")

    repaired = await ai_director.repair_translation_issues(segments, translations, issues, "default")

    assert repaired == ["Caillou đã tận hưởng kỳ nghỉ hè dài", "Chào mẹ buổi sáng"]
    assert [item["idx"] for item in captured["items"]] == [0]
    assert captured["items"][0]["current"] == "Caillou had enjoyed a long summer break"
    assert "english_unchanged" in captured["items"][0]["reason"]


@pytest.mark.asyncio
async def test_repair_translation_issues_failopen_on_ai_error(monkeypatch):
    async def fake_retranslate(items, content_mode, extra_guidance):
        raise RuntimeError("AI unavailable")

    monkeypatch.setattr(ai_director, "_retranslate", fake_retranslate)

    segments = [{"start": 0.0, "end": 2.0, "text": "Hello world"}]
    translations = ["Hello world"]
    issues = ai_director.find_translation_quality_issues(segments, translations, "default")

    repaired = await ai_director.repair_translation_issues(segments, translations, issues, "default")

    assert repaired == translations


@pytest.mark.asyncio
async def test_guard_and_refine_translations_repairs_then_judges(monkeypatch):
    calls = []
    monkeypatch.setattr(ai_director.ai_client, "is_available", lambda: True)

    async def fake_repair(segments, translations, issues, content_mode, target_rate=ai_director.DEFAULT_TARGET_RATE):
        calls.append(("repair", [issue["code"] for issue in issues]))
        fixed = list(translations)
        fixed[0] = "Caillou đã tận hưởng kỳ nghỉ hè dài"
        return fixed

    async def fake_judge(segments, translations, content_mode="default", target_rate=ai_director.DEFAULT_TARGET_RATE, max_flagged=40):
        calls.append(("judge", list(translations)))
        return translations

    monkeypatch.setattr(ai_director, "repair_translation_issues", fake_repair)
    monkeypatch.setattr(ai_director, "judge_and_refine", fake_judge)

    segments = [{"start": 0.0, "end": 3.0, "text": "Caillou had enjoyed a long summer break"}]
    translations = ["Caillou had enjoyed a long summer break"]

    refined = await ai_director.guard_and_refine_translations(segments, translations, "default")

    assert refined == ["Caillou đã tận hưởng kỳ nghỉ hè dài"]
    assert calls == [
        ("repair", ["english_unchanged"]),
        ("judge", ["Caillou đã tận hưởng kỳ nghỉ hè dài"]),
    ]


@pytest.mark.asyncio
async def test_guard_and_refine_translations_falls_open_when_ai_unavailable(monkeypatch):
    monkeypatch.setattr(ai_director.ai_client, "is_available", lambda: False)

    segments = [{"start": 0.0, "end": 2.0, "text": "Hello world"}]
    translations = ["Hello world"]

    refined = await ai_director.guard_and_refine_translations(segments, translations, "default")

    assert refined == translations


def test_validate_config_accepts_drama_mode():
    cfg = ai_director._validate_config(
        {"content_mode": "drama", "tts_engine": "vieneu", "voice": None},
        voice_names=set(),
    )

    assert cfg["content_mode"] == "drama"


def test_director_prompt_advertises_drama_mode():
    assert "default|education|coding|documentary|drama" in ai_director._DIRECTOR_SYSTEM


def test_ai_auto_path_uses_translation_guard():
    source = open("app/main.py", "r", encoding="utf-8").read()

    assert "guard_and_refine_translations" in source
    assert "trans = await _ai_director.guard_and_refine_translations(segs, trans, content_for_trans)" in source
