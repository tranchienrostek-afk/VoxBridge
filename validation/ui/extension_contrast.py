"""Colour contrast of the extension's popup and in-page panel.

    python -m validation.ui.extension_contrast

The popup carries its own copy of the dashboard tokens (an extension page cannot load the
dashboard's stylesheet) and the in-page panel a scoped copy of the dark half. This reads the
values out of the two stylesheets and checks the text/background pairs they actually use.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from validation.ui.contrast import ratio

EXT_DIR = Path("extension/udemy-live-sync")
TEXT = 4.5       # WCAG AA for body text
LARGE = 3.0      # large or bold text, and the edge of a control
_TOKEN = re.compile(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})\s*;")

POPUP_PAIRS: tuple[tuple[str, str, float], ...] = (
    ("ink", "paper", TEXT),
    ("ink-2", "paper", TEXT),
    ("ink-3", "paper", TEXT),
    ("ink-2", "surface", TEXT),
    ("ink-3", "surface", TEXT),
    ("ink-3", "surface-2", TEXT),          # the big button while it is disabled
    ("on-primary", "primary", TEXT),
    ("primary-ink", "primary-soft", TEXT),
    ("ok-ink", "ok-soft", TEXT),
    ("danger-ink", "danger-soft", TEXT),
    ("warn-ink", "warn-soft", TEXT),
    ("field-line", "surface", LARGE),
)
PANEL_PAIRS: tuple[tuple[str, str, float], ...] = (
    ("ls-ink", "ls-surface", TEXT),
    ("ls-ink-2", "ls-surface", TEXT),
    ("ls-ink-3", "ls-surface", TEXT),
    ("ls-ink-2", "ls-well", TEXT),
    ("ls-ink-3", "ls-raised", TEXT),
    ("ls-ink", "ls-raised", TEXT),
    ("ls-on-primary", "ls-primary", TEXT),
    ("ls-ink", "ls-primary-soft", TEXT),
    ("ls-primary-ink", "ls-surface", TEXT),
    ("ls-ok-ink", "ls-raised", TEXT),
    ("ls-mark", "ls-surface", TEXT),
)


def popup_themes(css: str) -> dict[str, dict[str, str]]:
    """Light values, and the dark values laid over them, as the browser would resolve them."""
    dark_start = css.index("@media (prefers-color-scheme: dark)")
    dark_end = css.index("* {", dark_start)
    light = dict(_TOKEN.findall(css[:dark_start]))
    return {"light": light, "dark": {**light, **dict(_TOKEN.findall(css[dark_start:dark_end]))}}


def check(label: str, tokens: dict[str, str], pairs: tuple[tuple[str, str, float], ...]) -> list[str]:
    failures = []
    for foreground, background, minimum in pairs:
        value = ratio(tokens[foreground], tokens[background])
        if value < minimum:
            failures.append(f"{label}: {foreground} on {background} is {value:.2f}, needs {minimum}")
    return failures


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    failures: list[str] = []
    for name, tokens in popup_themes((EXT_DIR / "popup.css").read_text(encoding="utf-8")).items():
        failures += check(f"popup {name}", tokens, POPUP_PAIRS)
    failures += check("panel", dict(_TOKEN.findall((EXT_DIR / "panel.css").read_text(encoding="utf-8"))), PANEL_PAIRS)
    checked = 2 * len(POPUP_PAIRS) + len(PANEL_PAIRS)
    print(f"{checked} pairs checked, {len(failures)} below the minimum")
    for line in failures:
        print("  FAIL " + line)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
