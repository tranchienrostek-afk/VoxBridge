# TTS Naturalness Upgrade Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Vietnamese dubbed speech sound more human, fluent, clear, and engaging by turning existing quality signals into online synthesis decisions.

**Architecture:** Keep VieNeu as the primary engine and improve the control loop around it. Add a high-quality `cinematic` profile that enables stronger preflight, retake, and metrics behavior while preserving the existing workflow and fail-open defaults.

**Tech Stack:** Python, FastAPI, pydub, ffmpeg, VieNeu TTS, edge_tts fallback, pytest.

---

## File Structure

- Modify `app/dub_helpers.py`: quality profile helpers, worker-count behavior, TTS event recording, fit/naturalness scoring hooks.
- Modify `app/ai_director.py`: expose deterministic speakability rewrite item construction and make pre-TTS quality gating testable.
- Modify `app/dubbing.py`: enable quality-profile retakes, pass work-dir quality events, optionally run quality metrics after render.
- Modify `app/main.py`: surface quality warnings and metrics into job metrics/logs.
- Modify `start.bat`: set the high-quality profile for the normal Windows entrypoint.
- Modify `tests/test_dub_helpers.py`: worker/profile/event/retake scoring tests.
- Modify `tests/test_translation_quality.py`: speakability preflight tests.
- Modify `tests/test_fit_refine.py`: low-naturalness retake behavior tests.
- Add `tests/test_quality_profile.py`: pipeline-level quality profile behavior with mocks.

## Task 1: Quality Profile And Worker Safety

**Files:**
- Modify: `app/dub_helpers.py`
- Modify: `start.bat`
- Test: `tests/test_dub_helpers.py`

- [ ] **Step 1: Write failing tests for quality profile and worker count**

Append to `tests/test_dub_helpers.py`:

```python
def test_quality_profile_detects_cinematic(monkeypatch):
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    assert dub_helpers.tts_quality_profile() == "cinematic"
    assert dub_helpers.is_cinematic_quality_enabled()


def test_worker_count_quality_profile_can_use_more_than_one_worker(monkeypatch):
    monkeypatch.delenv("VIENEU_WORKERS", raising=False)
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    monkeypatch.setattr(dub_helpers.os, "cpu_count", lambda: 8)
    assert dub_helpers._vieneu_worker_count() == 3


def test_worker_count_env_override_still_wins(monkeypatch):
    monkeypatch.setenv("VIENEU_WORKERS", "2")
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    assert dub_helpers._vieneu_worker_count() == 2
```

- [ ] **Step 2: Run tests and verify they fail**

Run:

```powershell
python -m pytest tests/test_dub_helpers.py -q
```

Expected: the new tests fail because `tts_quality_profile` and `is_cinematic_quality_enabled` do not exist, and `_vieneu_worker_count()` still caps default fallback to 1.

- [ ] **Step 3: Implement quality profile helpers and worker behavior**

Add near constants in `app/dub_helpers.py`:

```python
QUALITY_PROFILE_BALANCED = "balanced"
QUALITY_PROFILE_CINEMATIC = "cinematic"


def tts_quality_profile() -> str:
    profile = os.environ.get("TTS_QUALITY_PROFILE", QUALITY_PROFILE_BALANCED).strip().lower()
    return profile if profile in {QUALITY_PROFILE_BALANCED, QUALITY_PROFILE_CINEMATIC} else QUALITY_PROFILE_BALANCED


def is_cinematic_quality_enabled() -> bool:
    return tts_quality_profile() == QUALITY_PROFILE_CINEMATIC
```

Update `_vieneu_worker_count()`:

```python
def _vieneu_worker_count() -> int:
    """Number of parallel TTS workers (override with VIENEU_WORKERS)."""
    env = os.environ.get("VIENEU_WORKERS")
    if env:
        try:
            n = int(env)
            if n > 0:
                return n
        except ValueError:
            pass
    cpu = os.cpu_count() or 4
    if is_cinematic_quality_enabled():
        return max(1, min(cpu // 2, 3))
    return 1
```

Update `start.bat` before worker defaults:

```bat
if not defined TTS_QUALITY_PROFILE set "TTS_QUALITY_PROFILE=cinematic"
```

- [ ] **Step 4: Run test and verify it passes**

Run:

```powershell
python -m pytest tests/test_dub_helpers.py -q
```

Expected: all `test_dub_helpers.py` tests pass.

- [ ] **Step 5: Commit**

```powershell
git add app/dub_helpers.py start.bat tests/test_dub_helpers.py
git commit -m "feat: add cinematic tts quality profile"
```

## Task 2: Speakability Preflight As A Testable Gate

**Files:**
- Modify: `app/ai_director.py`
- Test: `tests/test_translation_quality.py`

- [ ] **Step 1: Write failing tests for speakability rewrite item construction**

Append to `tests/test_translation_quality.py`:

```python
def test_build_speakability_rewrite_items_flags_long_lines():
    segments = [{"start": 0.0, "end": 1.0, "text": "Welcome to the course"}]
    translations = ["chào mừng bạn đến với khóa học rất thú vị và hữu ích này"]

    items = ai_director.build_speakability_rewrite_items(segments, translations, "default")

    assert len(items) == 1
    assert items[0]["idx"] == 0
    assert items[0]["reason"] == "speakability_short"
    assert items[0]["budget"] < len(translations[0].split())


def test_build_speakability_rewrite_items_keeps_good_lines():
    segments = [{"start": 0.0, "end": 3.0, "text": "Welcome"}]
    translations = ["chào bạn"]

    assert ai_director.build_speakability_rewrite_items(segments, translations, "default") == []
```

- [ ] **Step 2: Run tests and verify they fail**

Run:

```powershell
python -m pytest tests/test_translation_quality.py -q
```

Expected: fails because `build_speakability_rewrite_items` is missing.

- [ ] **Step 3: Implement helper and reuse it in `guard_and_refine_translations`**

Add after `check_speakability` in `app/ai_director.py`:

```python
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
```

Replace the inline `spk_items` loop in `guard_and_refine_translations` with:

```python
spk_items = build_speakability_rewrite_items(
    segments, repaired, content_mode, target_rate
)
```

- [ ] **Step 4: Run tests and verify they pass**

Run:

```powershell
python -m pytest tests/test_translation_quality.py -q
```

Expected: all translation quality tests pass.

- [ ] **Step 5: Commit**

```powershell
git add app/ai_director.py tests/test_translation_quality.py
git commit -m "feat: make tts speakability preflight explicit"
```

## Task 3: Naturalness Retake Decisions Beyond Overflow

**Files:**
- Modify: `app/dub_helpers.py`
- Modify: `app/dubbing.py`
- Test: `tests/test_fit_refine.py`
- Test: `tests/test_dub_helpers.py`

- [ ] **Step 1: Write failing tests for retake eligibility**

Append to `tests/test_dub_helpers.py`:

```python
def test_fit_needs_quality_retake_when_lite_score_low():
    fit = {"required_tempo": 1.5, "applied_tempo": 1.5, "exceeded_cap": True}
    assert dub_helpers.fit_needs_quality_retake(fit, threshold=0.55)


def test_fit_does_not_retake_good_score():
    fit = {"required_tempo": 1.0, "applied_tempo": 1.0, "exceeded_cap": False}
    assert not dub_helpers.fit_needs_quality_retake(fit, threshold=0.55)
```

Append to `tests/test_fit_refine.py`:

```python
@pytest.mark.asyncio
async def test_retake_weak_cues_enabled_by_cinematic_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    calls = []

    async def fake_synthesize_and_fit(i, seg, vi_text, *args, take_id=0, **kwargs):
        calls.append((i, take_id))
        return _res(i * 1000, False, path=str(tmp_path / f"take{i}_{take_id}.wav"))

    monkeypatch.setattr(dubbing, "synthesize_and_fit", fake_synthesize_and_fit)

    weak = _res(0, True, path=str(tmp_path / "weak.wav"))
    strong = _res(1000, False, path=str(tmp_path / "strong.wav"))
    for p in [weak[2], strong[2]]:
        tmp_path.joinpath(os.path.basename(p)).write_bytes(b"wav")

    out = await dubbing._retake_weak_cues(
        [weak, strong],
        [{"start": 0, "end": 1, "text": "a"}, {"start": 1, "end": 2, "text": "b"}],
        ["A", "B"],
        ffmpeg_exe="ffmpeg",
        work_dir=str(tmp_path),
        engine="vieneu",
        prosody_ctx=None,
        max_tempo=1.5,
    )

    assert calls == [(0, 1)]
    assert out[0][2].endswith("take0_1.wav")
    assert out[1] == strong
```

- [ ] **Step 2: Run tests and verify they fail**

Run:

```powershell
python -m pytest tests/test_dub_helpers.py tests/test_fit_refine.py -q
```

Expected: fails because `fit_needs_quality_retake` does not exist and `_retake_weak_cues` only checks `MULTITAKE`.

- [ ] **Step 3: Implement retake helper and profile gate**

Add near `score_lite_naturalness` in `app/dub_helpers.py`:

```python
def fit_needs_quality_retake(fit: Optional[dict], threshold: float = 0.55) -> bool:
    if not fit or not isinstance(fit, dict):
        return False
    return score_lite_naturalness(fit) < threshold
```

Update imports in `app/dubbing.py`:

```python
    fit_needs_quality_retake,
    is_cinematic_quality_enabled,
```

Change `_retake_weak_cues` gate:

```python
if os.environ.get("MULTITAKE", "").strip() != "1" and not is_cinematic_quality_enabled():
    return results
```

Change weak index logic:

```python
weak_indices = [
    i for i, r in enumerate(results)
    if r and len(r) > 4 and fit_needs_quality_retake(r[4], score_threshold)
]
```

- [ ] **Step 4: Run tests and verify they pass**

Run:

```powershell
python -m pytest tests/test_dub_helpers.py tests/test_fit_refine.py -q
```

Expected: all selected tests pass.

- [ ] **Step 5: Commit**

```powershell
git add app/dub_helpers.py app/dubbing.py tests/test_dub_helpers.py tests/test_fit_refine.py
git commit -m "feat: retake weak tts cues in cinematic profile"
```

## Task 4: Structured TTS Quality Events

**Files:**
- Modify: `app/dub_helpers.py`
- Modify: `app/dubbing.py`
- Modify: `app/main.py`
- Test: `tests/test_dub_helpers.py`
- Add: `tests/test_quality_profile.py`

- [ ] **Step 1: Write failing tests for quality event recording**

Append to `tests/test_dub_helpers.py`:

```python
import json


def test_record_tts_quality_event_writes_jsonl(tmp_path):
    event_path = dub_helpers.record_tts_quality_event(
        str(tmp_path),
        {"idx": 3, "event": "fallback", "engine": "edge_tts"},
    )

    assert event_path.endswith("tts_quality_events.jsonl")
    data = json.loads((tmp_path / "tts_quality_events.jsonl").read_text(encoding="utf-8").strip())
    assert data["idx"] == 3
    assert data["event"] == "fallback"


def test_summarize_tts_quality_events_counts_fallbacks(tmp_path):
    dub_helpers.record_tts_quality_event(
        str(tmp_path),
        {"idx": 1, "event": "fallback", "engine": "edge_tts"},
    )
    dub_helpers.record_tts_quality_event(
        str(tmp_path),
        {"idx": 2, "event": "retake", "engine": "vieneu"},
    )

    summary = dub_helpers.summarize_tts_quality_events(str(tmp_path))

    assert summary == {
        "tts_quality_event_count": 2,
        "tts_fallback_count": 1,
        "tts_retake_count": 1,
    }
```

Create `tests/test_quality_profile.py`:

```python
def test_quality_event_summary_is_empty_without_file(tmp_path):
    from app import dub_helpers

    assert dub_helpers.summarize_tts_quality_events(str(tmp_path)) == {
        "tts_quality_event_count": 0,
        "tts_fallback_count": 0,
        "tts_retake_count": 0,
    }


def test_dubbing_builds_quality_event_meta(tmp_path):
    from app import dub_helpers
    from app import dubbing

    dub_helpers.record_tts_quality_event(
        str(tmp_path),
        {"idx": 0, "event": "fallback", "engine": "edge_tts"},
    )

    meta = dubbing._build_quality_event_meta(str(tmp_path))

    assert meta["tts_fallback_count"] == 1
    assert meta["tts_quality_event_count"] == 1
```

- [ ] **Step 2: Run tests and verify they fail**

Run:

```powershell
python -m pytest tests/test_dub_helpers.py tests/test_quality_profile.py -q
```

Expected: fails because `record_tts_quality_event` and event loading do not exist.

- [ ] **Step 3: Implement event helpers**

Add to `app/dub_helpers.py`:

```python
def record_tts_quality_event(work_dir: str, event: dict) -> str:
    path = os.path.join(work_dir, "tts_quality_events.jsonl")
    payload = dict(event)
    payload.setdefault("time", time.time())
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=False) + "\n")
    return path


def load_tts_quality_events(work_dir: str) -> list[dict]:
    path = os.path.join(work_dir, "tts_quality_events.jsonl")
    if not os.path.exists(path):
        return []
    events: list[dict] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return events


def summarize_tts_quality_events(work_dir: str) -> dict:
    events = load_tts_quality_events(work_dir)
    return {
        "tts_quality_event_count": len(events),
        "tts_fallback_count": sum(1 for e in events if e.get("event") == "fallback"),
        "tts_retake_count": sum(1 for e in events if e.get("event") == "retake"),
    }
```

Update `synthesize_tts` signature in `app/dub_helpers.py`:

```python
async def synthesize_tts(
    text: str,
    outfile: str,
    engine: str = "vieneu",
    voice_directive: Optional["VoiceDirective"] = None,
    voice_name: Optional[str] = None,
    quality_context: Optional[dict] = None,
) -> bool:
```

In `synthesize_tts`, when VieNeu falls through to edge_tts and `_synthesize_edge_tts`
returns `True`, record:

```python
if quality_context and quality_context.get("work_dir"):
    record_tts_quality_event(
        quality_context["work_dir"],
        {
            "idx": quality_context.get("idx"),
            "event": "fallback",
            "engine": "edge_tts",
            "requested_engine": engine,
            "voice_name": voice_name or getattr(voice_directive, "voice_name", None),
        },
    )
```

Update `synthesize_and_fit` to pass:

```python
quality_context={"work_dir": work_dir, "idx": idx}
```

- [ ] **Step 4: Surface events in `dubbing.py`/`main.py`**

Add helper in `app/dubbing.py`:

```python
def _build_quality_event_meta(work_dir: str) -> dict:
    from app.dub_helpers import summarize_tts_quality_events
    return summarize_tts_quality_events(work_dir)
```

After TTS and before merge in `app/dubbing.py`, load events and emit metadata:

```python
quality_meta = _build_quality_event_meta(work_dir) if work_dir else {}
if quality_meta.get("tts_fallback_count"):
    await emit(
        "dubbing",
        86,
        f"Quality warning: {quality_meta['tts_fallback_count']} cues used fallback TTS.",
        quality_meta,
    )
```

- [ ] **Step 5: Run tests and verify they pass**

Run:

```powershell
python -m pytest tests/test_dub_helpers.py tests/test_quality_profile.py -q
```

Expected: event helper tests pass and fallback warnings are structured.

- [ ] **Step 6: Commit**

```powershell
git add app/dub_helpers.py app/dubbing.py app/main.py tests/test_dub_helpers.py tests/test_quality_profile.py
git commit -m "feat: surface tts quality events"
```

## Task 5: Quality Metrics Loop For Cinematic Runs

**Files:**
- Modify: `app/dubbing.py`
- Modify: `app/main.py`
- Add: `tests/test_quality_profile.py`

- [ ] **Step 1: Write failing test for metrics gate**

Append to `tests/test_quality_profile.py`:

```python
def test_should_run_quality_metrics_for_cinematic(monkeypatch):
    from app import dubbing

    monkeypatch.setenv("TTS_QUALITY_PROFILE", "cinematic")
    assert dubbing._should_run_quality_metrics(content_mode="education")


def test_should_run_quality_metrics_for_drama_even_without_profile(monkeypatch):
    from app import dubbing

    monkeypatch.delenv("TTS_QUALITY_PROFILE", raising=False)
    assert dubbing._should_run_quality_metrics(content_mode="drama")
```

- [ ] **Step 2: Run test and verify it fails**

Run:

```powershell
python -m pytest tests/test_quality_profile.py -q
```

Expected: fails because `_should_run_quality_metrics` is missing.

- [ ] **Step 3: Implement quality metrics gate**

Add to `app/dubbing.py`:

```python
def _should_run_quality_metrics(content_mode: str) -> bool:
    if os.environ.get("QUALITY_RUN_METRICS", "").strip() == "1":
        return True
    if content_mode == "drama":
        return True
    try:
        from app.dub_helpers import is_cinematic_quality_enabled
        return is_cinematic_quality_enabled()
    except Exception:
        return False
```

After successful merge and SRT generation, run:

```python
if work_dir and _should_run_quality_metrics(content_mode):
    try:
        from app.quality_metrics import run_all_quality_metrics
        quality_report = await loop.run_in_executor(
            None,
            lambda: run_all_quality_metrics(work_dir, ffmpeg_exe=ffmpeg_exe, whisper_model=whisper_model, run_wer=False),
        )
        await emit("done", 100, "Quality metrics ready.", {"quality_metrics": quality_report})
    except Exception as _qm_err:
        print(f"[QUALITY] metrics skipped: {_qm_err}", flush=True)
```

Keep this emit additive so existing UI consumers do not break.

- [ ] **Step 4: Run tests and verify they pass**

Run:

```powershell
python -m pytest tests/test_quality_profile.py -q
```

Expected: profile gate tests pass.

- [ ] **Step 5: Commit**

```powershell
git add app/dubbing.py tests/test_quality_profile.py
git commit -m "feat: run quality metrics for cinematic tts"
```

## Task 6: Verification And Review

**Files:**
- Modify: `.ccg/tasks/tts-naturalness-upgrade/review.md`

- [ ] **Step 1: Run focused tests**

Run:

```powershell
python -m pytest tests/test_dub_helpers.py tests/test_translation_quality.py tests/test_fit_refine.py tests/test_naturalness_director.py tests/test_quality_profile.py -q
```

Expected: all selected tests pass.

- [ ] **Step 2: Run broader app tests**

Run:

```powershell
python -m pytest tests -q
```

Expected: all tests pass. If unrelated legacy tests fail, capture exact failing tests and reason in `review.md`.

- [ ] **Step 3: Run dual-model CCG review**

Run reviewer agents against `git diff` using Codex and Claude backends. Save merged Critical/Warning/Info results to `.ccg/tasks/tts-naturalness-upgrade/review.md`.

- [ ] **Step 4: Fix Critical review findings**

If either reviewer reports Critical findings, add failing tests for the issue, fix them, rerun focused tests, and rerun dual review.

- [ ] **Step 5: Archive task**

After tests and review pass:

```powershell
git add .ccg/tasks/tts-naturalness-upgrade docs/superpowers/plans/2026-06-29-tts-naturalness-upgrade.md
git commit -m "docs: plan tts naturalness upgrade"
```

Then archive according to CCG:

```powershell
mkdir .ccg/tasks/archive/2026-06
move .ccg/tasks/tts-naturalness-upgrade .ccg/tasks/archive/2026-06/
git add .ccg/tasks/
git commit -m "chore: archive ccg task tts-naturalness-upgrade"
```

## Self-Review

- Spec coverage: the plan covers workflow preservation, naturalness preflight, reduced rushing, fallback visibility, measurable metrics, and scoped tests.
- Placeholder scan: no implementation step relies on unspecified code or unnamed files.
- Type consistency: new helper names are stable across tests and implementation snippets.
