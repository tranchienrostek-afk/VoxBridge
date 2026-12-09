import io
import struct
import wave

import pytest
from PIL import Image


def write_wav(path, rate, *, silence=0, signal=0, channels=1):
    with wave.open(str(path), "wb") as wav:
        wav.setparams((channels, 2, rate, 0, "NONE", "not compressed"))
        wav.writeframes(b"\0\0" * silence * channels)
        # Square wave with a period of 32 samples and a nonzero center section.
        wav.writeframes(b"".join(
            struct.pack("<h", 4000 if index % 32 < 16 else -4000) * channels
            for index in range(signal)
        ))
        wav.writeframes(b"\0\0" * silence * channels)


def image_bytes(format, size=(100, 200)):
    data = io.BytesIO()
    Image.new("RGB", size, "#bb6644").save(data, format=format)
    return data.getvalue()


def test_validate_audio_checks_for_signal_and_valid_wav(tmp_path):
    from app.audiobook_media import validate_audio

    source = tmp_path / "cue.wav"
    assert not validate_audio(source)
    source.write_bytes(b"invalid")
    assert not validate_audio(source)
    write_wav(source, 16000, silence=320)
    assert not validate_audio(source)
    write_wav(source, 16000, silence=320, signal=320)
    assert validate_audio(source)
    source.write_bytes(source.read_bytes()[:-100])
    assert not validate_audio(source)


@pytest.mark.parametrize("format", ["PNG", "JPEG"])
def test_normalize_cover_letterboxes_uploaded_image(tmp_path, format):
    from app.audiobook_media import normalize_cover

    cover = tmp_path / "cover.png"
    normalize_cover(image_bytes(format), cover)
    with Image.open(cover) as image:
        assert image.size == (1280, 720)
        assert image.getpixel((0, 360)) != image.getpixel((640, 360))
        assert image.getpixel((0, 360)) == image.getpixel((1279, 360))
        assert image.getpixel((461, 360)) == image.getpixel((640, 360)) == image.getpixel((819, 360))


def test_normalize_cover_rejects_invalid_format_and_pixel_count(tmp_path):
    from app.audiobook_media import normalize_cover

    cover = tmp_path / "cover.png"
    for data in (b"invalid", image_bytes("GIF"), image_bytes("PNG", (4900, 4900))):
        with pytest.raises(ValueError):
            normalize_cover(data, cover)
        assert not cover.exists()


@pytest.fixture
def binaries():
    from app.audiobook_media import _resolve_binary

    try:
        return _resolve_binary("ffmpeg"), _resolve_binary("ffprobe")
    except RuntimeError as exc:
        pytest.skip(str(exc))


def test_render_media_keeps_video_audio_and_captions_aligned(tmp_path, binaries):
    from app.audiobook_media import _probe, normalize_cover, render_media

    cue_dir = tmp_path / "cues"
    cue_dir.mkdir()
    write_wav(cue_dir / "00000.wav", 24000, silence=4800, signal=9600)
    write_wav(cue_dir / "00001.wav", 16000, signal=4000, channels=2)
    cover = tmp_path / "cover.png"
    normalize_cover(image_bytes("JPEG"), cover)
    text = "Ngày ấy, lời kể bắt đầu với một câu chuyện thật dài và nhiều chi tiết. " * 3
    render_media(tmp_path, [
        {"text": text, "pause_after_ms": 200},
        {"text": "Đoạn cuối <đủ> & trọn.", "pause_after_ms": 80},
    ], "Lời tác giả", cover)

    _, ffprobe = binaries
    mp4 = _probe(ffprobe, tmp_path / "video.mp4")
    mp3 = _probe(ffprobe, tmp_path / "audio.mp3")
    video, audio = mp4["streams"]
    assert (video["codec_name"], video["pix_fmt"]) == ("h264", "yuv420p")
    assert (video["width"], video["height"]) == (1280, 720)
    assert audio["codec_name"] == "aac"
    audio_duration = float(mp3["format"]["duration"])
    video_duration = float(mp4["format"]["duration"])
    assert audio_duration == pytest.approx(1.03, abs=0.07)
    assert abs(video_duration - audio_duration) <= 0.25
    assert float(video["duration"]) >= 0.950

    output = (tmp_path / "captions.vtt").read_text(encoding="utf-8")
    segments = output.strip().split("\n\n")[1:]
    assert len(segments) > 2
    for segment in segments:
        lines = segment.splitlines()[1:]
        assert 1 <= len(lines) <= 2
        assert all(len(line) <= 42 for line in lines)
    assert segments[0].startswith("00:00:00.000 --> ")
    assert " --> 00:00:00.500" in segments[-2]
    assert segments[-1].startswith("00:00:00.700 --> 00:00:00.950\n")
    assert segments[-1].endswith("Đoạn cuối &lt;đủ&gt; &amp; trọn.")


def test_render_media_uses_default_cover_when_omitted(tmp_path, binaries):
    from app.audiobook_media import _probe, render_media

    cue_dir = tmp_path / "cues"
    cue_dir.mkdir()
    write_wav(cue_dir / "00000.wav", 24000, signal=6000)
    render_media(tmp_path, [{"text": "Lời tác giả", "pause_after_ms": 0}], "Lời tác giả", None)
    assert _probe(binaries[1], tmp_path / "video.mp4")["streams"][0]["width"] == 1280


def test_render_failure_does_not_publish_artifacts(tmp_path, binaries, monkeypatch):
    from app import audiobook_media

    cue_dir = tmp_path / "cues"
    cue_dir.mkdir()
    write_wav(cue_dir / "00000.wav", 24000, signal=6000)
    # Run real FFmpeg but make the video encoder fail after the MP3 is staged.
    run = audiobook_media._run

    def fail_encoder(executable, args):
        if "libx264" in args:
            args[args.index("libx264")] = "missing-encoder"
        return run(executable, args)

    monkeypatch.setattr(audiobook_media, "_run", fail_encoder)
    with pytest.raises(RuntimeError, match="FFmpeg"):
        audiobook_media.render_media(tmp_path, [{"text": "Lời kể", "pause_after_ms": 0}], "Lời kể", None)
    assert sorted(path.name for path in tmp_path.iterdir()) == ["cues"]
