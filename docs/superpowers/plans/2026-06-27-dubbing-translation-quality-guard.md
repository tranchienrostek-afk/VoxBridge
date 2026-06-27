# Dubbing Translation Quality Guard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Stop bad translation text from entering TTS by detecting English leakage, unchanged EN-as-VI text, and over-budget Vietnamese before synthesis.

**Architecture:** Add deterministic translation-quality helpers to `app/ai_director.py`, then integrate the guard into the `ai_auto` path in `app/main.py`. The guard stays text-only, fail-open, and testable without audio, TTS, or network.

**Tech Stack:** Python 3.11, pytest, pytest-asyncio, existing `app.ai_director`, existing `app.main` orchestration.

---

## File Structure

- Modify `app/ai_director.py`
  - Add `drama` to `_VALID_MODES`.
  - Lower `DEFAULT_TARGET_RATE` for speakable Vietnamese.
  - Add public `translation_budget`.
  - Add deterministic quality checks and issue dictionaries.
  - Add async repair/orchestration wrapper using existing `_retranslate` and `judge_and_refine`.
- Modify `app/main.py`
  - Replace `judge_and_refine(...)` in the `ai_auto` branch with `guard_and_refine_translations(...)`.
  - Surface finding counts in progress logs only; no runtime blocking.
- Create `tests/test_translation_quality.py`
  - Unit tests for deterministic checks.
  - Async tests for fail-open repair and targeted repair.
  - Integration-style test for `_validate_config` accepting `drama`.

---

### Task 1: Deterministic Translation Quality Checks

**Files:**
- Create: `tests/test_translation_quality.py`
- Modify: `app/ai_director.py`

- [ ] **Step 1: Write failing tests for budget, identical EN/VI, mixed English, coding whitelist, and good translations**

Add this file:

```python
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
```

- [ ] **Step 2: Run tests and verify they fail because helpers do not exist**

Run:

```bash
python -m pytest tests/test_translation_quality.py -q
```

Expected: FAIL with `AttributeError: module 'app.ai_director' has no attribute 'translation_budget'`.

- [ ] **Step 3: Implement minimal deterministic helpers**

In `app/ai_director.py`:

```python
import re
import unicodedata
```

Change:

```python
_VALID_MODES = {"default", "education", "coding", "documentary"}
DEFAULT_TARGET_RATE = 5.5
```

to:

```python
_VALID_MODES = {"default", "education", "coding", "documentary", "drama"}
DEFAULT_TARGET_RATE = 4.8
```

Add near `_budget`:

```python
_TECHNICAL_ENGLISH_TERMS = {
    "api", "react", "docker", "git", "commit", "branch", "class", "function",
    "server", "frontend", "backend", "cloud", "debug", "test", "build",
    "deploy", "endpoint", "framework", "repository", "dependency", "agent",
    "prompt", "claude", "code",
}

_COMMON_ALLOWED_ENGLISH = {"caillou"}


def translation_budget(seg: dict, target_rate: float = DEFAULT_TARGET_RATE) -> int:
    return _budget(seg, target_rate)


def _strip_accents(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def _word_tokens(text: str) -> list[str]:
    return re.findall(r"[A-Za-zÀ-ỹ0-9_+-]+", (text or "").lower())


def _latin_words(text: str) -> list[str]:
    return re.findall(r"\b[A-Za-z][A-Za-z0-9_+-]*\b", text or "")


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


def _allowed_english_words(content_mode: str) -> set[str]:
    allowed = set(_COMMON_ALLOWED_ENGLISH)
    if content_mode == "coding":
        allowed.update(_TECHNICAL_ENGLISH_TERMS)
    return allowed


def _has_english_leakage(text: str, content_mode: str) -> bool:
    words = [w.lower() for w in _latin_words(text)]
    if not words:
        return False
    allowed = _allowed_english_words(content_mode)
    leaked = [w for w in words if w not in allowed and len(w) > 1]
    if content_mode == "coding":
        return False
    return len(leaked) >= 2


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
        if _has_english_leakage(vi, content_mode):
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
```

- [ ] **Step 4: Run tests and verify Task 1 passes**

Run:

```bash
python -m pytest tests/test_translation_quality.py -q
```

Expected: PASS for the six Task 1 tests.

- [ ] **Step 5: Commit Task 1**

```bash
git add app/ai_director.py tests/test_translation_quality.py
git commit -m "feat: add translation quality checks"
```

---

### Task 2: AI Repair Wrapper and Fail-Open Behavior

**Files:**
- Modify: `tests/test_translation_quality.py`
- Modify: `app/ai_director.py`

- [ ] **Step 1: Add failing async tests for targeted repair and fail-open behavior**

Append:

```python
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
```

- [ ] **Step 2: Run the new tests and verify they fail**

Run:

```bash
python -m pytest tests/test_translation_quality.py::test_repair_translation_issues_only_sends_flagged_indices tests/test_translation_quality.py::test_repair_translation_issues_failopen_on_ai_error -q
```

Expected: FAIL with `AttributeError` for `repair_translation_issues`.

- [ ] **Step 3: Implement `repair_translation_issues`**

Add to `app/ai_director.py` after `find_translation_quality_issues`:

```python
async def repair_translation_issues(
    segments: list[dict],
    translations: list[str],
    issues: list[dict],
    content_mode: str = "default",
    target_rate: float = DEFAULT_TARGET_RATE,
) -> list[str]:
    if not issues:
        return translations

    flagged = sorted({int(issue["idx"]) for issue in issues if "idx" in issue})
    if not flagged:
        return translations

    issue_by_idx: dict[int, list[str]] = {}
    for issue in issues:
        try:
            idx = int(issue["idx"])
        except (KeyError, TypeError, ValueError):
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
    for idx, vi in fixes.items():
        if 0 <= idx < len(repaired) and vi and vi.strip():
            repaired[idx] = vi.strip()
    return repaired
```

- [ ] **Step 4: Run Task 2 tests and verify they pass**

Run:

```bash
python -m pytest tests/test_translation_quality.py -q
```

Expected: PASS for Task 1 and Task 2 tests.

- [ ] **Step 5: Commit Task 2**

```bash
git add app/ai_director.py tests/test_translation_quality.py
git commit -m "feat: repair flagged translations before tts"
```

---

### Task 3: Guard Wrapper Around Existing Judge

**Files:**
- Modify: `tests/test_translation_quality.py`
- Modify: `app/ai_director.py`

- [ ] **Step 1: Add failing tests for guard orchestration**

Append:

```python
@pytest.mark.asyncio
async def test_guard_and_refine_translations_repairs_then_judges(monkeypatch):
    calls = []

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
```

- [ ] **Step 2: Run tests and verify they fail**

Run:

```bash
python -m pytest tests/test_translation_quality.py::test_guard_and_refine_translations_repairs_then_judges tests/test_translation_quality.py::test_guard_and_refine_translations_falls_open_when_ai_unavailable -q
```

Expected: FAIL with `AttributeError` for `guard_and_refine_translations`.

- [ ] **Step 3: Implement `guard_and_refine_translations`**

Add:

```python
async def guard_and_refine_translations(
    segments: list[dict],
    translations: list[str],
    content_mode: str = "default",
    target_rate: float = DEFAULT_TARGET_RATE,
) -> list[str]:
    if not segments or not translations:
        return translations

    issues = find_translation_quality_issues(segments, translations, content_mode, target_rate)
    repaired = translations
    if issues and ai_client.is_available():
        repaired = await repair_translation_issues(
            segments, translations, issues, content_mode, target_rate
        )

    if not ai_client.is_available():
        return repaired
    return await judge_and_refine(segments, repaired, content_mode, target_rate)
```

- [ ] **Step 4: Add and run config test for `drama`**

Append:

```python
def test_validate_config_accepts_drama_mode():
    cfg = ai_director._validate_config(
        {"content_mode": "drama", "tts_engine": "vieneu", "voice": None},
        voice_names=set(),
    )

    assert cfg["content_mode"] == "drama"
```

Run:

```bash
python -m pytest tests/test_translation_quality.py -q
```

Expected: PASS.

- [ ] **Step 5: Commit Task 3**

```bash
git add app/ai_director.py tests/test_translation_quality.py
git commit -m "feat: guard and refine translations before synthesis"
```

---

### Task 4: Pipeline Integration

**Files:**
- Modify: `app/main.py`
- Modify: `tests/test_translation_quality.py`

- [ ] **Step 1: Add a lightweight source-level integration test**

Append:

```python
def test_ai_auto_path_uses_translation_guard():
    source = open("app/main.py", "r", encoding="utf-8").read()

    assert "guard_and_refine_translations" in source
    assert "trans = await _ai_director.guard_and_refine_translations(segs, trans, content_for_trans)" in source
```

- [ ] **Step 2: Run the integration test and verify it fails**

Run:

```bash
python -m pytest tests/test_translation_quality.py::test_ai_auto_path_uses_translation_guard -q
```

Expected: FAIL because `app/main.py` still calls `judge_and_refine`.

- [ ] **Step 3: Replace the direct judge call in `app/main.py`**

Change:

```python
job.update("translating", 60, "⚖️ AI giám khảo độ tự nhiên bản dịch...")
trans = await _ai_director.judge_and_refine(segs, trans, content_for_trans)
```

to:

```python
job.update("translating", 60, "⚖️ AI kiểm bản dịch trước TTS...")
trans = await _ai_director.guard_and_refine_translations(segs, trans, content_for_trans)
```

- [ ] **Step 4: Run translation quality tests**

Run:

```bash
python -m pytest tests/test_translation_quality.py -q
```

Expected: PASS.

- [ ] **Step 5: Run related regression tests**

Run:

```bash
python -m pytest tests/test_fit_refine.py tests/test_multi_voice_pipeline.py tests/test_voice_cast.py -q
```

Expected: PASS.

- [ ] **Step 6: Commit Task 4**

```bash
git add app/main.py tests/test_translation_quality.py
git commit -m "feat: use translation guard in ai auto pipeline"
```

---

### Task 5: Final Verification and Review Prep

**Files:**
- Modify: `.ccg/tasks/develop-dubbing-quality-validation/review.md`

- [ ] **Step 1: Run focused test suite**

Run:

```bash
python -m pytest tests/test_translation_quality.py tests/test_fit_refine.py tests/test_multi_voice_pipeline.py tests/test_voice_cast.py tests/test_quality_metrics.py -q
```

Expected: PASS.

- [ ] **Step 2: Inspect diff**

Run:

```bash
git diff --stat HEAD~4..HEAD
git diff HEAD~4..HEAD -- app/ai_director.py app/main.py tests/test_translation_quality.py
```

Expected: only translation guard, AI auto integration, and tests changed.

- [ ] **Step 3: Run CCG dual-model review because this is M complexity and behavior changed**

Use the existing CCG reviewer template against `git diff HEAD~4..HEAD`. Save combined findings to `.ccg/tasks/develop-dubbing-quality-validation/review.md`.

- [ ] **Step 4: Fix any Critical review findings**

If reviewers report Critical issues, write a failing test for each issue, fix it, rerun focused tests, and commit.

- [ ] **Step 5: Archive CCG task**

Update `.ccg/tasks/develop-dubbing-quality-validation/task.json` to `completed`, move the task into `.ccg/tasks/archive/2026-06/develop-dubbing-quality-validation`, force-add the ignored `.ccg` task folder, and commit:

```bash
git add -f .ccg/tasks/archive/2026-06/develop-dubbing-quality-validation
git commit -m "chore: archive ccg task develop-dubbing-quality-validation"
```

---

## Self-Review

- Spec coverage: every spec requirement maps to Task 1 through Task 4. Fail-open behavior is covered in Task 2 and Task 3. Pipeline integration is covered in Task 4.
- Marker scan: no unfinished-marker steps are present.
- Type consistency: helpers consistently use `segments: list[dict]`, `translations: list[str]`, `content_mode: str`, issue dictionaries with `idx`, `code`, `severity`, and `message`.
