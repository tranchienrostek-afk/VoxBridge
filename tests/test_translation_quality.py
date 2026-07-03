import pytest

from app import ai_director


def test_translation_budget_uses_speakable_vietnamese_rate():
    seg = {"start": 0.0, "end": 3.0, "text": "This is a compact sentence"}

    assert ai_director.translation_budget(seg) == round(3.0 * ai_director.DEFAULT_TARGET_RATE)
    assert ai_director.translation_budget(seg) < 17


def test_build_speakability_rewrite_items_flags_long_lines():
    segments = [{"start": 0.0, "end": 1.0, "text": "Welcome to the course"}]
    translations = ["chao mung ban den voi khoa hoc rat thu vi va huu ich nay"]

    items = ai_director.build_speakability_rewrite_items(segments, translations, "default")

    assert len(items) == 1
    assert items[0]["idx"] == 0
    assert items[0]["reason"] == "speakability_short"
    assert items[0]["budget"] < len(translations[0].split())


def test_build_speakability_rewrite_items_keeps_good_lines():
    segments = [{"start": 0.0, "end": 3.0, "text": "Welcome"}]
    translations = ["chao ban"]

    assert ai_director.build_speakability_rewrite_items(segments, translations, "default") == []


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


def test_find_translation_quality_issues_allows_default_common_tech_terms():
    segments = [{"start": 0.0, "end": 3.0, "text": "Connect the API server through the cloud"}]
    translations = ["Kết nối API server qua cloud"]

    issues = ai_director.find_translation_quality_issues(segments, translations, "default")

    assert [issue["code"] for issue in issues] == []


def test_find_translation_quality_issues_allows_coding_terms():
    segments = [{"start": 0.0, "end": 3.0, "text": "Commit the React Docker API changes"}]
    translations = ["Commit thay đổi React Docker API vào branch chính"]

    issues = ai_director.find_translation_quality_issues(segments, translations, "coding")

    assert issues == []


def test_find_translation_quality_issues_flags_nontechnical_english_in_coding():
    segments = [{"start": 0.0, "end": 3.0, "text": "Click the save button"}]
    translations = ["Please click save trong app"]

    issues = ai_director.find_translation_quality_issues(segments, translations, "coding")

    assert [issue["code"] for issue in issues] == ["english_leakage"]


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


def test_find_translation_quality_issues_allows_drama_proper_names_from_source():
    segments = [{"start": 0.0, "end": 2.0, "text": "John and Mary need help"}]
    translations = ["John và Mary cần giúp đỡ"]

    issues = ai_director.find_translation_quality_issues(segments, translations, "drama")

    assert issues == []


def test_allowed_english_words_include_leading_source_proper_name():
    allowed = ai_director._allowed_english_words("drama", "John and Mary need help")

    assert {"john", "mary"} <= allowed


def test_find_translation_quality_issues_allows_vietnamese_pronouns_in_drama():
    segments = [{"start": 0.0, "end": 2.0, "text": "Let's go"}]
    translations = ["Anh em mình đi thôi"]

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
async def test_repair_translation_issues_ignores_malformed_indices(monkeypatch):
    async def fake_retranslate(items, content_mode, extra_guidance):
        raise AssertionError("malformed issues should not call AI")

    monkeypatch.setattr(ai_director, "_retranslate", fake_retranslate)

    segments = [{"start": 0.0, "end": 2.0, "text": "Hello world"}]
    translations = ["Xin chào"]

    repaired = await ai_director.repair_translation_issues(
        segments, translations, [{"idx": "not-a-number", "code": "english_leakage"}], "default"
    )

    assert repaired == translations


@pytest.mark.asyncio
async def test_repair_translation_issues_extends_short_translation_list(monkeypatch):
    async def fake_retranslate(items, content_mode, extra_guidance):
        return {1: "Tạm biệt"}

    monkeypatch.setattr(ai_director, "_retranslate", fake_retranslate)

    segments = [
        {"start": 0.0, "end": 2.0, "text": "Hello world"},
        {"start": 2.0, "end": 4.0, "text": "Goodbye"},
    ]
    translations = ["Xin chào"]
    issues = ai_director.find_translation_quality_issues(segments, translations, "default")

    repaired = await ai_director.repair_translation_issues(segments, translations, issues, "default")

    assert repaired == ["Xin chào", "Tạm biệt"]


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
async def test_guard_and_refine_translations_returns_repaired_when_judge_fails(monkeypatch):
    monkeypatch.setattr(ai_director.ai_client, "is_available", lambda: True)

    async def fake_repair(segments, translations, issues, content_mode, target_rate=ai_director.DEFAULT_TARGET_RATE):
        return ["Caillou đã tận hưởng kỳ nghỉ hè dài"]

    async def fake_judge(segments, translations, content_mode="default", target_rate=ai_director.DEFAULT_TARGET_RATE, max_flagged=40):
        raise RuntimeError("judge unavailable")

    monkeypatch.setattr(ai_director, "repair_translation_issues", fake_repair)
    monkeypatch.setattr(ai_director, "judge_and_refine", fake_judge)

    segments = [{"start": 0.0, "end": 3.0, "text": "Caillou had enjoyed a long summer break"}]
    translations = ["Caillou had enjoyed a long summer break"]

    refined = await ai_director.guard_and_refine_translations(segments, translations, "default")

    assert refined == ["Caillou đã tận hưởng kỳ nghỉ hè dài"]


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


def test_translate_system_keeps_parse_contract_and_adds_quality_rules():
    prompt = ai_director._translate_system("coding").lower()

    assert "[n]" in prompt
    assert "≤k" in prompt
    assert "chỉ in ra" in prompt
    assert "asr" in prompt
    assert "nghe nhầm" in prompt
    assert "nhất quán thuật ngữ" in prompt
    assert "không thêm kiến thức" in prompt
    assert "đọc thành tiếng" in prompt
    assert "tts" in prompt


@pytest.mark.asyncio
async def test_acquire_guarded_translations_behavior(monkeypatch):
    from app.main import acquire_guarded_translations, Job
    from app import cache as _vcache
    from app import ai_director as _ai_director
    
    # Mock Job
    job = Job(job_id="test_job", url="http://example.com")
    job.use_cache = True
    job.download_url = "http://example.com"
    job.progress = 50
    job.metrics = {}
    
    segments = [{"start": 0.0, "end": 2.0, "text": "Hello"}]
    
    # Track calls to guard_and_refine_translations
    guard_calls = []
    async def mock_guard(segs, trans, mode, target_rate=4.8, run_judge=True):
        guard_calls.append((trans, mode, run_judge))
        return [t + "_guarded" for t in trans]
        
    monkeypatch.setattr(_ai_director, "guard_and_refine_translations", mock_guard)
    monkeypatch.setattr(_ai_director, "find_translation_quality_issues", lambda segs, trans, mode, target_rate=4.8: [])
    
    # 1. Test cache hit path -> run_judge should be False
    monkeypatch.setattr(_vcache, "get_cached_translations", lambda url, mode, cache_dir: ["Cached Translation"])
    monkeypatch.setattr(_vcache, "save_translations_cache", lambda *args: None)
    
    res = await acquire_guarded_translations(job, segments, "default", ai_mode=False)
    assert res == ["Cached Translation_guarded"]
    assert len(guard_calls) == 1
    assert guard_calls[0] == (["Cached Translation"], "default", False)
    
    guard_calls.clear()
    
    # 2. Test cache miss + Google Translate path (ai_mode=False) -> run_judge should be True, and guard should be called
    monkeypatch.setattr(_vcache, "get_cached_translations", lambda url, mode, cache_dir: None)
    
    async def mock_translate_concurrently(segs, j, base, r_pct, content_mode=None):
        return ["Google Translation"]
        
    monkeypatch.setattr("app.main.translate_segments_concurrently", mock_translate_concurrently)
    
    res = await acquire_guarded_translations(job, segments, "default", ai_mode=False)
    assert res == ["Google Translation_guarded"]
    assert len(guard_calls) == 1
    assert guard_calls[0] == (["Google Translation"], "default", True)
    
    guard_calls.clear()
    
    # 3. Test cache miss + AI mode (ai_mode=True) -> uses translate_segments_ai
    async def mock_translate_ai(segs, mode, run_dir=None):
        return ["AI Translation"]
    monkeypatch.setattr(_ai_director, "translate_segments_ai", mock_translate_ai)
    
    res = await acquire_guarded_translations(job, segments, "default", ai_mode=True)
    assert res == ["AI Translation_guarded"]
    assert len(guard_calls) == 1
    assert guard_calls[0] == (["AI Translation"], "default", True)
    
    guard_calls.clear()
    
    # 4. Test fail-open when AI is unavailable during translate_segments_ai -> falls back to Google
    async def mock_translate_ai_none(*args, **kwargs):
        return None
    monkeypatch.setattr(_ai_director, "translate_segments_ai", mock_translate_ai_none)
    
    async def mock_google_fallback(segs, mode):
        return ["Fallback Google Translation"]
    monkeypatch.setattr("app.main._translate_google_fallback", mock_google_fallback)
    
    res = await acquire_guarded_translations(job, segments, "default", ai_mode=True)
    assert res == ["Fallback Google Translation_guarded"]
    assert len(guard_calls) == 1
    assert guard_calls[0] == (["Fallback Google Translation"], "default", True)
