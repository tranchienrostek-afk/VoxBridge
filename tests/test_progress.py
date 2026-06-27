from app.progress import (
    estimate_eta_seconds,
    format_duration_vi,
    parse_ytdlp_progress_line,
    sanitize_progress_message,
)


def test_parse_ytdlp_progress_line_extracts_percent_speed_and_eta():
    parsed = parse_ytdlp_progress_line(
        "[download]  45.2% of ~500.00MiB at 4.00MiB/s ETA 00:30"
    )

    assert parsed["download_percent"] == 45.2
    assert parsed["download_speed"] == "4.00MiB/s"
    assert parsed["eta_seconds"] == 30


def test_parse_ytdlp_progress_line_handles_hour_eta():
    parsed = parse_ytdlp_progress_line("[download]  5.0% at 1.00MiB/s ETA 01:02:03")

    assert parsed["eta_seconds"] == 3723


def test_estimate_eta_seconds_uses_observed_progress_rate():
    assert estimate_eta_seconds(progress=25, elapsed_seconds=60) == 180


def test_estimate_eta_seconds_ignores_terminal_or_zero_progress():
    assert estimate_eta_seconds(progress=0, elapsed_seconds=60) is None
    assert estimate_eta_seconds(progress=100, elapsed_seconds=60) == 0


def test_format_duration_vi_uses_ranges_for_long_waits():
    assert format_duration_vi(None) == "Dang uoc tinh..."
    assert format_duration_vi(75) == "Con khoang 1-2 phut"
    assert format_duration_vi(900) == "Con khoang 15-18 phut"


def test_sanitize_progress_message_redacts_cookie_file_names():
    message = r"debug --cookies C:\app\cookies\cookies_abc123.txt token=value"

    sanitized = sanitize_progress_message(message)

    assert "cookies_abc123.txt" not in sanitized
    assert "cookies_[redacted].txt" in sanitized


def test_sanitize_url_for_display_strips_userinfo_query_and_fragment():
    from app.progress import sanitize_url_for_display

    sanitized = sanitize_url_for_display("https://user:pass@fpt.udemy.com/course/a?token=secret#frag")

    assert sanitized == "https://fpt.udemy.com/course/a"
    assert "user" not in sanitized
    assert "secret" not in sanitized


def test_sanitize_progress_message_strips_embedded_url_queries():
    message = "debug https://fpt.udemy.com/course/a?token=secret#frag"

    sanitized = sanitize_progress_message(message)

    assert sanitized == "debug https://fpt.udemy.com/course/a"
    assert "secret" not in sanitized
