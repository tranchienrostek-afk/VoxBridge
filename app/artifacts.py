"""Lưu/đọc artifact JSON dưới mỗi run directory (Phase 1).

Mọi artifact điện ảnh (EpisodePlan, VoiceCast, QC report, takes…) được ghi vào
``<run_dir>/artifacts/<name>.json`` để QC và review về sau. Serializer đệ quy
xử lý Enum, dataclass, object có ``to_dict``, list và dict — nên truyền thẳng
model là được, không cần tự chuyển đổi.
"""

from __future__ import annotations

import json
import os
from dataclasses import fields, is_dataclass
from enum import Enum
from typing import Any, Optional


ARTIFACTS_SUBDIR = "artifacts"


def _to_jsonable(obj: Any) -> Any:
    """Chuyển đệ quy về cấu trúc JSON-hoá được (enum→value, dataclass→dict)."""
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if isinstance(obj, Enum):
        return obj.value
    to_dict = getattr(obj, "to_dict", None)
    if callable(to_dict):
        return _to_jsonable(to_dict())
    if is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: _to_jsonable(getattr(obj, f.name)) for f in fields(obj)}
    if isinstance(obj, dict):
        return {str(k): _to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_to_jsonable(v) for v in obj]
    return obj


def artifacts_dir(run_dir: str) -> str:
    """Trả (tạo nếu cần) thư mục artifacts của run."""
    d = os.path.join(run_dir, ARTIFACTS_SUBDIR)
    os.makedirs(d, exist_ok=True)
    return d


def save_artifact(run_dir: str, name: str, obj: Any) -> str:
    """Ghi *obj* thành ``<run_dir>/artifacts/<name>.json``; trả về đường dẫn."""
    payload = _to_jsonable(obj)
    path = os.path.join(artifacts_dir(run_dir), f"{name}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return path


def load_artifact(run_dir: str, name: str) -> Optional[Any]:
    """Đọc artifact JSON; trả ``None`` nếu chưa tồn tại."""
    path = os.path.join(run_dir, ARTIFACTS_SUBDIR, f"{name}.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"[WARN] Không đọc được artifact {name}: {e}", flush=True)
        return None
