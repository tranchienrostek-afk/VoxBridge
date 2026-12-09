"""WCAG contrast check for the dashboard colour tokens, both themes.

    python -m validation.ui.contrast app/static/css/tokens.css

Each pair is (text token, background token, minimum ratio). 4.5 is the AA
minimum for body text, 3.0 for large text and for the edge of a form field.
Exit code 1 if any pair is below its minimum.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

PAIRS: tuple[tuple[str, str, float], ...] = (
    ("ink", "paper", 7.0),
    ("ink", "surface", 7.0),
    ("ink", "surface-2", 7.0),
    ("ink-2", "paper", 4.5),
    ("ink-2", "surface", 4.5),
    ("ink-2", "surface-2", 4.5),
    ("ink-3", "paper", 4.5),
    ("ink-3", "surface", 4.5),
    ("ink-3", "surface-2", 4.5),
    ("ink-3", "surface-3", 4.5),
    ("on-primary", "primary", 4.5),
    ("on-primary", "primary-hover", 4.5),
    ("primary", "paper", 4.5),
    ("primary", "surface", 4.5),
    ("primary-ink", "primary-soft", 4.5),
    ("mark-ink", "mark", 7.0),
    ("ok-ink", "ok-soft", 4.5),
    ("ok-ink", "surface", 4.5),
    ("warn-ink", "warn-soft", 4.5),
    ("warn-ink", "surface", 4.5),
    ("danger-ink", "danger-soft", 4.5),
    ("danger-ink", "surface", 4.5),
    ("log-ink", "log-bg", 7.0),
    ("log-dim", "log-bg", 4.5),
    ("field-line", "surface", 3.0),
    ("field-line", "paper", 3.0),
    ("ok", "surface", 3.0),
    ("warn", "surface", 3.0),
    ("danger", "surface", 3.0),
)
_BLOCK = re.compile(r"(:root(?:\[data-theme=\"(\w+)\"\])?)\s*\{(.*?)\}", re.DOTALL)
_TOKEN = re.compile(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})\s*;")


def _channel(value: int) -> float:
    scaled = value / 255
    return scaled / 12.92 if scaled <= 0.04045 else ((scaled + 0.055) / 1.055) ** 2.4


def luminance(hex_color: str) -> float:
    red, green, blue = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * _channel(red) + 0.7152 * _channel(green) + 0.0722 * _channel(blue)


def ratio(foreground: str, background: str) -> float:
    lighter, darker = sorted((luminance(foreground), luminance(background)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def load_themes(css: str) -> dict[str, dict[str, str]]:
    """Return {theme: {token: hex}}; the dark theme inherits unset tokens from light."""
    themes: dict[str, dict[str, str]] = {}
    for _, theme, body in _BLOCK.findall(css):
        themes.setdefault(theme or "light", {}).update(dict(_TOKEN.findall(body)))
    for name, tokens in themes.items():
        if name != "light":
            themes[name] = {**themes["light"], **tokens}
    return themes


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    sys.stdout.reconfigure(encoding="utf-8")
    themes = load_themes(Path(args[0]).read_text(encoding="utf-8"))
    failures = 0
    for theme, tokens in themes.items():
        for foreground, background, minimum in PAIRS:
            if foreground not in tokens or background not in tokens:
                print(f"[MISS] {theme}: {foreground} on {background} (token not defined)")
                failures += 1
                continue
            value = ratio(tokens[foreground], tokens[background])
            status = "ok  " if value >= minimum else "FAIL"
            if value < minimum:
                failures += 1
            print(f"[{status}] {theme:5} {foreground:11} on {background:13} {value:5.2f} (min {minimum})")
    print("CONTRAST OK" if failures == 0 else f"CONTRAST FAILURES: {failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
