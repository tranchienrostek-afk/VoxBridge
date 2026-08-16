import os
import pytest
import numpy as np
from unittest.mock import MagicMock, patch
from app.downloader import download_audio_only, YOUTUBE_AUDIO_FORMAT, UDEMY_AUDIO_FORMAT
from app.dub_helpers import write_source_vtt, parse_subtitle_file, generated_subtitle_path, find_subtitle_file

def test_write_source_vtt_roundtrip(tmp_path):
    vtt_path = tmp_path / "test.vtt"
    
    segments = [
        {"start": 0.5, "end": 4.25, "text": "Hello World!"},
        {"start": 5.0, "end": 10.123, "text": "This is a test subtitle block."},
        {"start": 3605.5, "end": 3610.0, "text": "Subtitles after one hour."}
    ]
    
    write_source_vtt(segments, str(vtt_path))
    
    # Read and parse back
    parsed = parse_subtitle_file(str(vtt_path))
    
    assert len(parsed) == len(segments)
    for p, s in zip(parsed, segments):
        assert abs(p["start"] - s["start"]) < 0.002
        assert abs(p["end"] - s["end"]) < 0.002
        assert p["text"] == s["text"]


def test_generated_subtitle_path(tmp_path):
    video_id = "test_vid_123"
    gen_path = generated_subtitle_path(str(tmp_path), video_id, lang="ja")
    
    assert os.path.basename(gen_path) == "test_vid_123.gen.ja.vtt"
    assert os.path.dirname(gen_path) == str(tmp_path)
    
    # Test that find_subtitle_file finds it as a fallback
    with open(gen_path, "w", encoding="utf-8") as f:
        f.write("WEBVTT\n\n00:00:01.000 --> 00:00:05.000\ntest\n\n")
        
    found = find_subtitle_file(str(tmp_path), video_id=video_id)
    assert found == gen_path


def test_find_subtitle_file_ignores_other_videos_in_same_directory(tmp_path):
    """Regression test: glob treats `[...]` as a character class, so an
    unescaped f"*[{video_id}]*..." pattern used to match ANY filename sharing
    a single character with the id — i.e. almost every file — instead of the
    literal "[video_id]" substring yt-dlp writes. This let a job return a
    completely unrelated video's subtitle whenever its download directory
    held captions for more than one video (e.g. a playlist URL fetched more
    than the single requested video's subtitles)."""
    target_id = "_HfdncCbMOE"
    other_id = "l82PxsKHxYc"

    target_file = tmp_path / f"Target Lecture [{target_id}].en.vtt"
    other_file = tmp_path / f"Other Lecture [{other_id}].en.vtt"
    target_file.write_text("WEBVTT\n\n00:00:01.000 --> 00:00:05.000\ncorrect video\n\n", encoding="utf-8")
    other_file.write_text("WEBVTT\n\n00:00:01.000 --> 00:00:05.000\nwrong video\n\n", encoding="utf-8")

    found = find_subtitle_file(str(tmp_path), video_id=target_id)
    assert found is not None
    assert os.path.basename(found) == os.path.basename(str(target_file))

    found_other = find_subtitle_file(str(tmp_path), video_id=other_id)
    assert found_other is not None
    assert os.path.basename(found_other) == os.path.basename(str(other_file))


@pytest.mark.asyncio
async def test_download_audio_only_youtube(tmp_path):
    url = "https://www.youtube.com/watch?v=yIe9HeYgWqg"
    
    # Mock subprocess.Popen and the tracked ffmpeg conversion wrapper.
    mock_proc = MagicMock()
    mock_proc.stdout = [b"[download] Destination: test.audio.webm", b"[download] 100% of 1.00MiB"]
    mock_proc.returncode = 0
    
    mock_conv_res = MagicMock()
    mock_conv_res.returncode = 0
    
    def mock_run_side_effect(args, **kwargs):
        out_file = args[-1]
        with open(out_file, "w") as f:
            f.write("dummy wav data")
        return mock_conv_res

    # Setup dummy downloaded file so downloader finds it
    downloaded_file = tmp_path / "Lara Boyd [yIe9HeYgWqg].audio.webm"
    with open(downloaded_file, "w") as f:
        f.write("dummy audio data")
        
    with patch("subprocess.Popen", return_value=mock_proc) as mock_popen, \
         patch("app.dub_helpers.run_subprocess_tracked", side_effect=mock_run_side_effect) as mock_run:
         
        res = await download_audio_only(
            url=url,
            output_dir=str(tmp_path),
            ffmpeg_path="ffmpeg",
            source="youtube"
        )
        
        # Verify Popen args
        popen_args = mock_popen.call_args[0][0]
        assert "yt-dlp" in popen_args
        assert YOUTUBE_AUDIO_FORMAT in popen_args
        assert "youtube:player-client=android" in popen_args
        
        # Verify ffmpeg conversion call
        run_args = mock_run.call_args[0][0]
        assert "ffmpeg" in run_args
        assert "-ar" in run_args
        assert "16000" in run_args
        assert "-ac" in run_args
        assert "1" in run_args
        
        # Verify returned WAV path
        assert res is not None
        assert res.endswith(".audio.wav")
        assert os.path.exists(res)
        # Original webm should have been cleaned up
        assert not os.path.exists(downloaded_file)


@pytest.mark.asyncio
async def test_download_audio_only_tracks_ffmpeg_conversion_for_cancel(tmp_path):
    url = "https://www.youtube.com/watch?v=yIe9HeYgWqg"
    active_subprocesses = []

    mock_proc = MagicMock()
    mock_proc.stdout = [b"[download] Destination: test.audio.webm", b"[download] 100% of 1.00MiB"]
    mock_proc.returncode = 0

    downloaded_file = tmp_path / "Lara Boyd [yIe9HeYgWqg].audio.webm"
    downloaded_file.write_text("dummy audio data", encoding="utf-8")

    seen_active_lists = []

    def fake_tracked_run(args, *, active_subprocesses=None, **kwargs):
        seen_active_lists.append(active_subprocesses)
        out_file = args[-1]
        with open(out_file, "w", encoding="utf-8") as handle:
            handle.write("dummy wav data")
        result = MagicMock()
        result.returncode = 0
        return result

    with patch("subprocess.Popen", return_value=mock_proc), \
         patch("app.dub_helpers.run_subprocess_tracked", side_effect=fake_tracked_run):
        res = await download_audio_only(
            url=url,
            output_dir=str(tmp_path),
            ffmpeg_path="ffmpeg",
            source="youtube",
            active_subprocesses=active_subprocesses,
        )

    assert res is not None
    assert seen_active_lists[-1] is active_subprocesses


@pytest.mark.asyncio
async def test_download_audio_only_local_file_skips_yt_dlp(tmp_path):
    local_video = tmp_path / "My Recording.mp4"
    local_video.write_bytes(b"fake video bytes")

    def fake_tracked_run(args, **kwargs):
        out_file = args[-1]
        with open(out_file, "w", encoding="utf-8") as handle:
            handle.write("dummy wav data")
        result = MagicMock()
        result.returncode = 0
        return result

    with patch("subprocess.Popen") as mock_popen, \
         patch("app.dub_helpers.run_subprocess_tracked", side_effect=fake_tracked_run):
        res = await download_audio_only(
            url=str(local_video),
            output_dir=str(tmp_path),
            ffmpeg_path="ffmpeg",
            source="local",
        )

    mock_popen.assert_not_called()
    assert res is not None
    assert res.endswith(".audio.wav")
    assert os.path.exists(res)
