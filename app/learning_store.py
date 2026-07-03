"""Persistence helpers for live-sync learning quiz plans and scores."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from app import live_sync


def learning_root(output_dir: str | Path) -> Path:
    return Path(output_dir).resolve() / "learning"


def quiz_dir(output_dir: str | Path, sync_id: str) -> Optional[Path]:
    if not live_sync.SYNC_ID_RE.fullmatch(sync_id or ""):
        return None
    root = learning_root(output_dir)
    path = (root / sync_id).resolve()
    try:
        path.relative_to(root)
    except ValueError:
        return None
    return path


def quiz_plan_path(output_dir: str | Path, sync_id: str) -> Optional[Path]:
    directory = quiz_dir(output_dir, sync_id)
    return directory / "quiz_plan.json" if directory else None


def attempts_path(output_dir: str | Path, sync_id: str) -> Optional[Path]:
    directory = quiz_dir(output_dir, sync_id)
    return directory / "attempts.jsonl" if directory else None


def summary_path(output_dir: str | Path, sync_id: str, learner_id: str) -> Optional[Path]:
    directory = quiz_dir(output_dir, sync_id)
    if not directory:
        return None
    safe_learner = "".join(ch for ch in (learner_id or "anonymous") if ch.isalnum() or ch in ("-", "_"))[:80]
    return directory / f"summary_{safe_learner or 'anonymous'}.json"


def save_quiz_plan(output_dir: str | Path, plan: dict[str, Any]) -> Path:
    sync_id = str(plan.get("sync_id") or "")
    path = quiz_plan_path(output_dir, sync_id)
    if path is None:
        raise ValueError("Invalid sync id")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(plan, handle, ensure_ascii=False, indent=2, sort_keys=True)
    return path


def load_quiz_plan(output_dir: str | Path, sync_id: str) -> Optional[dict[str, Any]]:
    path = quiz_plan_path(output_dir, sync_id)
    if path is None or not path.is_file():
        return None
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def append_attempt(output_dir: str | Path, sync_id: str, attempt: dict[str, Any]) -> None:
    path = attempts_path(output_dir, sync_id)
    if path is None:
        raise ValueError("Invalid sync id")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(attempt, ensure_ascii=False, sort_keys=True) + "\n")


def load_attempts(output_dir: str | Path, sync_id: str) -> list[dict[str, Any]]:
    path = attempts_path(output_dir, sync_id)
    if path is None or not path.is_file():
        return []
    attempts: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(data, dict):
                    attempts.append(data)
    except OSError:
        return []
    return attempts


def save_score_summary(output_dir: str | Path, summary: dict[str, Any]) -> Path:
    path = summary_path(output_dir, str(summary.get("sync_id") or ""), str(summary.get("learner_id") or "anonymous"))
    if path is None:
        raise ValueError("Invalid sync id")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2, sort_keys=True)
    return path


def list_score_summaries(output_dir: str | Path) -> list[dict[str, Any]]:
    root = learning_root(output_dir)
    if not root.is_dir():
        return []
    summaries: list[dict[str, Any]] = []
    for path in root.glob("*/summary_*.json"):
        try:
            with path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            summaries.append(data)
    summaries.sort(key=lambda item: item.get("completed_at") or "", reverse=True)
    return summaries
