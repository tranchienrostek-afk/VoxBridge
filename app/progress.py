"""
Progress parsing and ETA helpers for long dashboard jobs.
"""
from __future__ import annotations

import math
import re
from typing import Optional
from urllib.parse import urlsplit, urlunsplit


def _parse_eta_text(value: str) -> Optional[int]:
    parts = value.strip().split(":")
    if len(parts) == 2:
        minutes, seconds = parts
        return int(minutes) * 60 + int(seconds)
    if len(parts) == 3:
        hours, minutes, seconds = parts
        return int(hours) * 3600 + int(minutes) * 60 + int(seconds)
    return None


def sanitize_url_for_display(url: str) -> str:
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = None
    if not parts.scheme or not host:
        return parts.path or ""
    netloc = host
    if port:
        netloc = f"{host}:{port}"
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def parse_ytdlp_progress_line(line: str) -> dict:
    result: dict = {}
    pct_match = re.search(r"\[download\]\s+([\d.]+)%", line)
    if pct_match:
        result["download_percent"] = float(pct_match.group(1))

    speed_match = re.search(r"\bat\s+([^\s]+/s)", line)
    if speed_match:
        result["download_speed"] = speed_match.group(1)

    eta_match = re.search(r"\bETA\s+(\d{1,2}:\d{2}(?::\d{2})?)", line)
    if eta_match:
        result["eta_seconds"] = _parse_eta_text(eta_match.group(1))

    return result


def sanitize_progress_message(message: str) -> str:
    sanitized = re.sub(
        r"https?://[^\s<>)\"']+",
        lambda match: sanitize_url_for_display(match.group(0)),
        message,
    )
    sanitized = re.sub(r"cookies_[A-Za-z0-9_.-]+\.txt", "cookies_[redacted].txt", sanitized)
    sanitized = re.sub(r"(?i)(token|secret|password)=\S+", r"\1=[redacted]", sanitized)
    return sanitized


def format_download_progress_message(parsed: dict, fallback: str) -> str:
    if "download_percent" not in parsed:
        return sanitize_progress_message(fallback)

    parts = [f"Tai video {parsed['download_percent']:.1f}%"]
    if parsed.get("download_speed"):
        parts.append(f"toc do {parsed['download_speed']}")
    if parsed.get("eta_seconds") is not None:
        parts.append(format_duration_vi(parsed["eta_seconds"]))
    return " - ".join(parts)


def estimate_eta_seconds(progress: int | float, elapsed_seconds: int | float) -> Optional[int]:
    if progress >= 100:
        return 0
    if progress <= 0 or elapsed_seconds <= 0:
        return None
    remaining = elapsed_seconds * (100 - progress) / progress
    return max(0, int(round(remaining)))


def format_duration_vi(seconds: Optional[int | float]) -> str:
    if seconds is None:
        return "Dang uoc tinh..."
    if seconds <= 0:
        return "Sap hoan thanh"
    if seconds < 60:
        return "Con duoi 1 phut"

    minutes = max(1, int(math.ceil(seconds / 60)))
    if minutes <= 2:
        return "Con khoang 1-2 phut"

    upper = max(minutes + 1, int(math.ceil(minutes * 1.2)))
    return f"Con khoang {minutes}-{upper} phut"
