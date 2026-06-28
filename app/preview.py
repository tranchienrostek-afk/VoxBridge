import os
import json
import asyncio
import subprocess
from typing import Optional, List, Dict, Any
from pydub import AudioSegment

from app.downloader import download_subtitles_only, is_youtube_url, rewrite_url
from app.dub_helpers import parse_subtitle_file, translate_text_google, transcribe_audio, list_preset_voices, prepare_clone_reference, set_clone_voice
from app.dubbing import synthesize_tts_parallel, _job_scoped_voice_name

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FFMPEG_EXE = os.path.join(BASE_DIR, "ffmpeg.exe")
if not os.path.exists(FFMPEG_EXE):
    FFMPEG_EXE = os.path.join(BASE_DIR, "ffmpeg")
if not os.path.exists(FFMPEG_EXE):
    FFMPEG_EXE = "ffmpeg"

async def init_preview_session(
    url: str,
    work_dir: str,
    cookies_file: Optional[str] = None,
    browser_name: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> Dict[str, Any]:
    """
    1. Downloads subtitles or transcribes a short section of the video.
    2. Extracts the first 2 sentences.
    3. Translates them to Vietnamese.
    4. Slices and saves the original audio clip.
    5. Saves metadata.json in work_dir.
    """
    os.makedirs(work_dir, exist_ok=True)
    source = "youtube" if is_youtube_url(url) else "udemy"

    # Step 1: Try downloading subtitles
    sub_file = None
    try:
        sub_file = await download_subtitles_only(
            url=url,
            output_dir=work_dir,
            ffmpeg_path=FFMPEG_EXE,
            cookies_file=cookies_file,
            browser_name=browser_name,
            user_agent=user_agent,
            source=source
        )
    except Exception as e:
        print(f"[PREVIEW] Subtitle download failed: {e}", flush=True)

    segments = []
    if sub_file:
        try:
            raw_segs = parse_subtitle_file(sub_file)
            if raw_segs:
                segments = raw_segs[:2]
        except Exception as e:
            print(f"[PREVIEW] Subtitle parsing failed: {e}", flush=True)

    # Step 2: If subtitles not found or empty, download a 20s audio clip and run Whisper
    download_end_time = 15.0
    if segments:
        download_end_time = segments[-1]["end"]

    # Download section audio
    print(f"[PREVIEW] Downloading audio section up to {download_end_time + 2}s...", flush=True)
    temp_audio_path = await download_preview_audio(
        url=url,
        work_dir=work_dir,
        end_time=download_end_time,
        cookies_file=cookies_file,
        browser_name=browser_name,
        user_agent=user_agent,
        source=source
    )

    if not temp_audio_path or not os.path.exists(temp_audio_path):
        raise RuntimeError("Không thể tải âm thanh từ video để nghe thử.")

    # Convert to standard WAV if not already
    wav_path = os.path.join(work_dir, "temp_standard.wav")
    cmd_convert = [
        FFMPEG_EXE, "-i", temp_audio_path,
        "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1",
        "-y", wav_path
    ]
    subprocess.run(cmd_convert, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if not os.path.exists(wav_path):
        wav_path = temp_audio_path

    # Step 3: Run Whisper on temp_standard.wav if we didn't have subtitles
    if not segments:
        print("[PREVIEW] Running Whisper on audio slice...", flush=True)
        loop = asyncio.get_running_loop()
        try:
            whisper_result = await loop.run_in_executor(
                None, transcribe_audio, wav_path, "tiny", "en"
            )
            raw_segs = whisper_result.get("segments", [])
            if raw_segs:
                segments = raw_segs[:2]
        except Exception as e:
            print(f"[PREVIEW] Whisper transcription failed: {e}", flush=True)

    if not segments:
        # Fallback empty segments if everything failed
        segments = [{"start": 0.0, "end": 5.0, "text": "Hello, welcome to this video."}]

    # Step 4: Crop the audio clip to match segments
    start_time = segments[0]["start"]
    end_time = segments[-1]["end"]
    
    original_wav_path = os.path.join(work_dir, "original.wav")
    try:
        sound = AudioSegment.from_wav(wav_path)
        cropped = sound[int(start_time * 1000):int(end_time * 1000)]
        cropped.export(original_wav_path, format="wav")
    except Exception as e:
        print(f"[PREVIEW] Cropping audio failed: {e}, copying full", flush=True)
        import shutil
        shutil.copy2(wav_path, original_wav_path)

    # Step 5: Translate to Vietnamese
    from deep_translator import GoogleTranslator
    translator = GoogleTranslator(source="en", target="vi")
    for seg in segments:
        try:
            seg["translation"] = translate_text_google(translator, seg["text"])
        except Exception:
            seg["translation"] = seg["text"]

    # Save preview metadata
    metadata = {
        "url": url,
        "segments": segments,
        "start_time": start_time,
        "end_time": end_time
    }
    with open(os.path.join(work_dir, "metadata.json"), "w", encoding="utf-8") as f:
        json.dump(metadata, f, ensure_ascii=False, indent=2)

    return {
        "segments": segments,
        "duration": end_time - start_time
    }

async def download_preview_audio(
    url: str,
    work_dir: str,
    end_time: float,
    cookies_file: Optional[str] = None,
    browser_name: Optional[str] = None,
    user_agent: Optional[str] = None,
    source: str = "youtube"
) -> Optional[str]:
    is_youtube = source == "youtube" or is_youtube_url(url)
    clean_url = url if is_youtube else rewrite_url(url)
    section_str = f"*0-{int(end_time + 2)}"

    cmd = [
        "yt-dlp",
        "-f", "18/ba/b",
        "--download-sections", section_str,
        "-x", "--audio-format", "wav",
        "--ffmpeg-location", os.path.dirname(FFMPEG_EXE),
        "-o", os.path.join(work_dir, "temp_full.%(ext)s")
    ]
    if is_youtube:
        cmd.extend(["--extractor-args", "youtube:player-client=android"])
    if user_agent:
        cmd.extend(["--user-agent", user_agent])
    if browser_name:
        cmd.extend(["--cookies-from-browser", browser_name])
    elif cookies_file:
        cmd.extend(["--cookies", cookies_file])

    cmd.append(clean_url)

    loop = asyncio.get_running_loop()
    def _run():
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            print(f"[PREVIEW ytdlp error] code={proc.returncode}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}", flush=True)
        return proc.returncode

    returncode = await loop.run_in_executor(None, _run)
    if returncode != 0:
        return None

    expected_path = os.path.join(work_dir, "temp_full.wav")
    if os.path.exists(expected_path):
        return expected_path

    for f in os.listdir(work_dir):
        if f.startswith("temp_full") and f.endswith(".wav"):
            return os.path.join(work_dir, f)

    return None

async def synthesize_preview(
    work_dir: str,
    voice_name: str,
    tts_engine: str = "vieneu",
    clone_voice: bool = False
) -> str:
    """
    Synthesizes the preview sentences and returns the file path.
    """
    metadata_path = os.path.join(work_dir, "metadata.json")
    if not os.path.exists(metadata_path):
        raise FileNotFoundError("Phiên làm việc thử giọng không tồn tại.")

    with open(metadata_path, encoding="utf-8") as f:
        metadata = json.load(f)

    segments = metadata["segments"]
    translations = [seg["translation"] for seg in segments]

    # Clean segments format (relative to start time)
    start_time = metadata["start_time"]
    rel_segments = []
    for seg in segments:
        rel_segments.append({
            "start": seg["start"] - start_time,
            "end": seg["end"] - start_time,
            "text": seg["text"]
        })

    # Prepare clone voice if needed
    if clone_voice and tts_engine == "vieneu":
        original_wav = os.path.join(work_dir, "original.wav")
        # Ensure we use thread pool for clone
        from app.dub_helpers import force_thread_pool, warm_vieneu_pool
        force_thread_pool()
        loop = asyncio.get_running_loop()
        ref_path = await loop.run_in_executor(
            None, prepare_clone_reference, original_wav, rel_segments, work_dir
        )
        if ref_path:
            await loop.run_in_executor(None, set_clone_voice, ref_path)

    # Determine voice name key
    single_voice_name = _job_scoped_voice_name(
        voice_name if not clone_voice else None,
        tts_engine,
        performance_plan=None,
        clone_voice=clone_voice
    )

    results = await synthesize_tts_parallel(
        segments=rel_segments,
        translations=translations,
        ffmpeg_exe=FFMPEG_EXE,
        work_dir=work_dir,
        engine=tts_engine,
        voice_name=single_voice_name,
    )

    # Merge the results to a single wav
    # each result is (start_ms, dur, path, onset_ms, fit)
    output_filename = f"preview_{voice_name}.wav" if not clone_voice else "preview_cloned.wav"
    output_path = os.path.join(work_dir, output_filename)

    # Build silent audio of same duration
    duration_ms = int((metadata["end_time"] - start_time) * 1000)
    final_audio = AudioSegment.silent(duration=duration_ms, frame_rate=24000)

    for i, res in enumerate(results):
        if not res:
            continue
        start_ms, dur, wav_file, onset_ms, _ = res
        if wav_file and os.path.exists(wav_file):
            seg_sound = AudioSegment.from_wav(wav_file)
            final_audio = final_audio.overlay(seg_sound, position=start_ms)

    final_audio.export(output_path, format="wav")
    return output_path
