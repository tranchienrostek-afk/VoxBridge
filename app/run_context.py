"""
Per-run directory isolation.

Each end-to-end dubbing run gets its own unique directory under
``<project>/temp_runs/``.  All intermediate files (extracted audio,
TTS WAVs, transcripts …) live here, guaranteeing zero cross-run
contamination.
"""

import os
import shutil
import uuid
from datetime import datetime


_RUNS_ROOT_NAME = "temp_runs"


def create_run_dir(base_dir: str) -> str:
    """Create and return a unique run directory.

    Layout::

        <base_dir>/temp_runs/run_20260626_141423_a3f1b2c4/

    The directory (and parent ``temp_runs/``) is created immediately.
    """
    runs_root = os.path.join(base_dir, _RUNS_ROOT_NAME)
    os.makedirs(runs_root, exist_ok=True)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    short_id = uuid.uuid4().hex[:8]
    run_name = f"run_{stamp}_{short_id}"
    run_dir = os.path.join(runs_root, run_name)
    os.makedirs(run_dir, exist_ok=True)
    return run_dir


def cleanup_run_dir(run_dir: str, *, force: bool = False) -> None:
    """Remove *run_dir* and all its contents.

    No-op when *run_dir* does not exist or is not inside a
    ``temp_runs`` parent (safety guard).  Set *force* to bypass the
    parent-name check (useful in tests).
    """
    if not run_dir or not os.path.isdir(run_dir):
        return
    # Safety: only delete dirs whose parent is named "temp_runs".
    parent_name = os.path.basename(os.path.dirname(run_dir))
    if not force and parent_name != _RUNS_ROOT_NAME:
        return
    try:
        shutil.rmtree(run_dir)
    except Exception as exc:
        print(f"[WARN] Failed to cleanup run dir {run_dir}: {exc}", flush=True)
