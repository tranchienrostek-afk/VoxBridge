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
