"""One command that says whether a staged dashboard build may replace the live one.

    python -m validation.ui.stage_gate --stage scratch/ui-redesign/stage \
        --baseline temp_runs/ui/baseline_static --tests-overlay scratch/ui-redesign/tests

Checks, in order:
  1. structure contract against the baseline (ids, form fields, selectors, styled classes);
  2. colour contrast of the stage's tokens;
  3. the dashboard's own static tests (pytest + node), run against the stage.

Step 3 needs the tests to read the stage instead of `app/static`. The tests
address files relative to the repository root, so the gate builds a mirror
tree (`<mirror>/app/static` = the stage, `<mirror>/tests` = the real tests
with the overlay on top) and runs them there. Nothing under `app/` is touched.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PYTEST_FILES = ("test_static_ui.py",)
NODE_TEST_DIR = "static_js"


def _run(label: str, command: list[str], cwd: Path) -> bool:
    print(f"\n── {label} ──")
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    tail = (result.stdout + result.stderr).strip().splitlines()[-25:]
    print("\n".join(tail))
    print(f"-> {'PASS' if result.returncode == 0 else 'FAIL'} (exit {result.returncode})")
    return result.returncode == 0


def build_mirror(stage: Path, overlay: Path | None, mirror: Path) -> None:
    """Lay the stage and the tests out the way the tests expect to find them."""
    if mirror.exists():
        shutil.rmtree(mirror)
    shutil.copytree(stage, mirror / "app" / "static")
    tests = mirror / "tests"
    (tests / NODE_TEST_DIR).mkdir(parents=True)
    for name in PYTEST_FILES:
        shutil.copy2(REPO_ROOT / "tests" / name, tests / name)
    for path in (REPO_ROOT / "tests" / NODE_TEST_DIR).glob("*.test.js"):
        shutil.copy2(path, tests / NODE_TEST_DIR / path.name)
    if overlay is not None and overlay.is_dir():
        shutil.copytree(overlay, tests, dirs_exist_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--tests-overlay", type=Path, help="tests that replace or add to tests/ for this build")
    parser.add_argument("--allow-removed", default="", help="ids removed on purpose, comma-separated")
    parser.add_argument("--mirror", type=Path, default=Path("temp_runs/ui/mirror"))
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    stage = args.stage.resolve()
    mirror = args.mirror.resolve()
    build_mirror(stage, args.tests_overlay.resolve() if args.tests_overlay else None, mirror)
    node_tests = sorted(str(p.relative_to(mirror)) for p in (mirror / "tests" / NODE_TEST_DIR).glob("*.test.js"))

    results = {
        "structure contract": _run(
            "structure contract",
            [sys.executable, "validation/ui/dom_contract.py", "--baseline", str(args.baseline.resolve()),
             "--candidate", str(stage), "--allow-removed", args.allow_removed],
            REPO_ROOT,
        ),
        "colour contrast": _run(
            "colour contrast",
            [sys.executable, "-m", "validation.ui.contrast", str(stage / "css" / "tokens.css")],
            REPO_ROOT,
        ),
        "static tests (pytest)": _run(
            "static tests (pytest)",
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *(f"tests/{name}" for name in PYTEST_FILES)],
            mirror,
        ),
        "script tests (node)": _run("script tests (node)", ["node", "--test", *node_tests], mirror),
    }

    print("\n══ stage gate ══")
    for label, passed in results.items():
        print(f"{'PASS' if passed else 'FAIL'}  {label}")
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
