import pytest
import hashlib
from app.sources import resolve_profile
from app.cache import _video_id

def test_resolve_profile_mappings():
    # YouTube URLs
    assert resolve_profile("https://www.youtube.com/watch?v=abc123XYZ").name == "youtube"
    assert resolve_profile("https://youtu.be/abc123XYZ").name == "youtube"
    assert resolve_profile("https://music.youtube.com/watch?v=abc123XYZ").name == "youtube"

    # Udemy URLs
    assert resolve_profile("https://fpt.udemy.com/course/claude-bootcamp/learn/lecture/12345").name == "udemy"
    assert resolve_profile("https://www.udemy.com/course/x/learn/lecture/999").name == "udemy"

    # Facebook URLs
    assert resolve_profile("https://www.facebook.com/watch/?v=1328888735316372").name == "facebook"
    assert resolve_profile("https://facebook.com/reel/12345").name == "facebook"
    assert resolve_profile("https://facebook.com/videos/9999").name == "facebook"
    assert resolve_profile("https://fb.watch/someSlug").name == "facebook"

    # Generic URLs
    assert resolve_profile("https://vimeo.com/12345").name == "generic"
    assert resolve_profile("http://example.com/video.mp4").name == "generic"


def test_resolve_profile_with_explicit_source():
    assert resolve_profile("https://vimeo.com/12345", source="youtube").name == "youtube"
    assert resolve_profile("https://vimeo.com/12345", source="facebook").name == "facebook"
    assert resolve_profile("https://vimeo.com/12345", source="udemy").name == "udemy"


def test_cache_key_prefix_stability():
    # YouTube URLs
    assert _video_id("https://www.youtube.com/watch?v=abc123XYZ") == "yt_abc123XYZ"
    assert _video_id("https://youtu.be/abc123XYZ") == "yt_abc123XYZ"
    # YouTube URL without ID falls back to h_ hash
    yt_no_id = "https://www.youtube.com/watch"
    assert _video_id(yt_no_id) == "h_" + hashlib.md5(yt_no_id.encode()).hexdigest()[:10]

    # Udemy URLs
    assert _video_id("https://fpt.udemy.com/course/claude-bootcamp/learn/lecture/12345") == "ud_12345"
    # Udemy URL without ID falls back to h_ hash
    ud_no_id = "https://www.udemy.com/course/x"
    assert _video_id(ud_no_id) == "h_" + hashlib.md5(ud_no_id.encode()).hexdigest()[:10]

    # Facebook URLs
    assert _video_id("https://www.facebook.com/watch/?v=1328888735316372") == "fb_1328888735316372"
    assert _video_id("https://facebook.com/reel/12345") == "fb_12345"
    assert _video_id("https://facebook.com/videos/9999") == "fb_9999"
    # fb.watch without numeric ID falls back to fb_ prefix + hash
    fb_no_id = "https://fb.watch/someSlug"
    assert _video_id(fb_no_id) == "fb_" + hashlib.md5(fb_no_id.encode()).hexdigest()[:10]

    # Generic URLs
    generic_url = "https://vimeo.com/12345"
    assert _video_id(generic_url) == "h_" + hashlib.md5(generic_url.encode()).hexdigest()[:10]


def test_cookie_required_matrix():
    assert resolve_profile("https://www.youtube.com/watch?v=abc123XYZ").cookies_required is False
    assert resolve_profile("https://www.facebook.com/watch/?v=1328888735316372").cookies_required is False
    assert resolve_profile("https://www.udemy.com/course/x/learn/lecture/999").cookies_required is True
    assert resolve_profile("https://vimeo.com/12345").cookies_required is False


def test_resolve_profile_detects_local_file(tmp_path):
    local_video = tmp_path / "My Recording.mp4"
    local_video.write_bytes(b"fake video bytes")

    profile = resolve_profile(str(local_video))

    assert profile.name == "local"
    assert profile.cookies_required is False


def test_resolve_profile_does_not_treat_missing_path_as_local(tmp_path):
    missing_path = str(tmp_path / "does_not_exist.mp4")

    assert resolve_profile(missing_path).name == "generic"
