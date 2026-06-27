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
