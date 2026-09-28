import os
import json
import asyncio
import subprocess
from typing import Optional, List, Dict, Any
from pydub import AudioSegment

from app.downloader import download_subtitles_only, is_youtube_url, is_facebook_url, rewrite_url
from app.dub_helpers import parse_subtitle_file, translate_text_google, transcribe_audio, list_preset_voices, prepare_clone_reference, set_clone_voice
from app.dubbing import synthesize_tts_parallel, _job_scoped_voice_name

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FFMPEG_EXE = os.path.join(BASE_DIR, "ffmpeg.exe")
if not os.path.exists(FFMPEG_EXE):
    FFMPEG_EXE = os.path.join(BASE_DIR, "ffmpeg")
if not os.path.exists(FFMPEG_EXE):
    FFMPEG_EXE = "ffmpeg"

def find_optimal_speech_window(subtitle_path: str) -> tuple[float, float]:
    """
    Parses a subtitle file (VTT/SRT) and calculates the optimal 12-15s continuous speech window.
    Returns (start_time, end_time) of the optimal window.
    """
    import re
    from app.dub_helpers import parse_subtitle_file

    try:
        segments = parse_subtitle_file(subtitle_path)
    except Exception as e:
        print(f"[PREVIEW OPT] Failed to parse subtitle file: {e}", flush=True)
        return 10.0, 25.0

    if not segments:
        return 10.0, 25.0

    # 1. Filter segments:
    # Skip first 60 seconds (intro) and last 60 seconds (outro) if the video is long enough
    video_dur = segments[-1]["end"]
    skip_start = 60.0 if video_dur > 180.0 else 10.0
    skip_end = video_dur - 60.0 if video_dur > 180.0 else video_dur - 10.0

    filtered = []
    garbage_words = ["music", "applause", "laughter", "cheering", "giggle", "chuckle", "snicker", "cough", "sigh"]
    garbage_pattern = re.compile(rf"\[({ '|'.join(garbage_words) })\]|\(({ '|'.join(garbage_words) })\)", re.IGNORECASE)

    for seg in segments:
        start = seg["start"]
        end = seg["end"]
        text = seg["text"].strip()

        # Skip if outside range
        if start < skip_start or end > skip_end:
            continue

        # Skip noise markers
        if not text or garbage_pattern.search(text):
            continue

        filtered.append({
            "start": start,
            "end": end,
            "text": text,
            "duration": end - start
        })

    if not filtered:
        return 10.0, 25.0

    # 2. Group continuous segments (gap < 0.8s)
    groups = []
    current_group = []

    for seg in filtered:
        if not current_group:
            current_group.append(seg)
        else:
            prev = current_group[-1]
            gap = seg["start"] - prev["end"]
            if gap < 0.8:
                current_group.append(seg)
            else:
                groups.append(current_group)
                current_group = [seg]
    if current_group:
        groups.append(current_group)

    # 3. Score windows
    # We want a window length between 10.0 and 16.0 seconds.
    candidates = []

    for gp in groups:
        gp_start = gp[0]["start"]
        gp_end = gp[-1]["end"]
        gp_dur = gp_end - gp_start

        if gp_dur < 10.0:
            continue

        # If duration is within 10-18s, we treat the whole group as a candidate
        if gp_dur <= 18.0:
            text_all = " ".join([s["text"] for s in gp])
            candidates.append((gp_start, gp_end, text_all))
        else:
            # Slide a window of 12.0s over this group
            step = 2.0
            win_size = 12.0
            curr_t = gp_start
            while curr_t + win_size <= gp_end:
                t_end = curr_t + win_size
                # Find all segments within [curr_t, t_end]
                sub_segs = [s for s in gp if s["start"] >= curr_t - 0.5 and s["end"] <= t_end + 0.5]
                if sub_segs:
                    text_all = " ".join([s["text"] for s in sub_segs])
                    candidates.append((curr_t, t_end, text_all))
                curr_t += step

    if not candidates:
        if groups:
            longest_gp = max(groups, key=lambda g: g[-1]["end"] - g[0]["start"])
            g_start = longest_gp[0]["start"]
            g_end = longest_gp[-1]["end"]
            if g_end - g_start > 30.0:
                g_end = g_start + 15.0
            return g_start, g_end
        return 10.0, 25.0

    # 4. Rank candidates based on character density (words spoken flow)
    best_candidate = None
    best_score = -999999.0

    for c_start, c_end, c_text in candidates:
        dur = c_end - c_start
        char_count = len(c_text)
        density = char_count / dur  # chars/second

        # Penalize if density is outside [10, 22] range (too slow or too fast)
        if density < 8.0 or density > 24.0:
            score = -100.0
        else:
            # We want density close to 15 chars/sec
            score = 100.0 - abs(density - 15.0) * 5.0
        
        # Prefer slightly longer samples up to 14 seconds
        score += dur * 2.0

        if score > best_score:
            best_score = score
            best_candidate = (c_start, c_end)

    if best_candidate:
        print(f"[PREVIEW OPT] Selected optimal speech window: {best_candidate[0]:.2f}s - {best_candidate[1]:.2f}s (score={best_score:.2f})", flush=True)
        return best_candidate

    return 10.0, 25.0

async def init_preview_session(
    url: str,
    work_dir: str,
    cookies_file: Optional[str] = None,
    browser_name: Optional[str] = None,
    user_agent: Optional[str] = None,
    find_optimal: bool = False,
) -> Dict[str, Any]:
    os.makedirs(work_dir, exist_ok=True)
    from app.sources import resolve_profile
    source = resolve_profile(url).name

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

    opt_start = 0.0
    opt_end = 15.0
    segments = []

    if sub_file:
        try:
            if find_optimal:
                opt_start, opt_end = find_optimal_speech_window(sub_file)
                raw_segs = parse_subtitle_file(sub_file)
                segments = [s for s in raw_segs if s["start"] >= opt_start - 0.5 and s["end"] <= opt_end + 0.5]
                if len(segments) > 4:
                    segments = segments[:4]
            else:
                raw_segs = parse_subtitle_file(sub_file)
                if raw_segs:
                    segments = raw_segs[:2]
                    opt_end = segments[-1]["end"]
        except Exception as e:
            print(f"[PREVIEW] Subtitle parsing failed: {e}", flush=True)

    if not segments and find_optimal:
        opt_start = 100.0
        opt_end = 130.0

    # Step 2: Download targeted section audio
    print(f"[PREVIEW] Downloading audio section from {opt_start}s to {opt_end}s...", flush=True)
    temp_audio_path = await download_preview_audio(
        url=url,
        work_dir=work_dir,
        start_time=opt_start,
        end_time=opt_end,
        cookies_file=cookies_file,
        browser_name=browser_name,
        user_agent=user_agent,
        source=source
    )

    if not temp_audio_path or not os.path.exists(temp_audio_path):
        raise RuntimeError("Không thể tải âm thanh từ video để nghe thử.")

    # Convert to standard WAV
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
            for s in raw_segs:
                s["start"] += opt_start
                s["end"] += opt_start
            if raw_segs:
                segments = raw_segs[:2]
        except Exception as e:
            print(f"[PREVIEW] Whisper transcription failed: {e}", flush=True)

    if not segments:
        segments = [{"start": opt_start, "end": opt_start + 5.0, "text": "Hello, welcome to this video."}]

    # Step 4: Crop the audio clip to match segments
    start_time = segments[0]["start"] - opt_start
    end_time = segments[-1]["end"] - opt_start
    
    original_wav_path = os.path.join(work_dir, "original.wav")
    try:
        sound = AudioSegment.from_wav(wav_path)
        clip_start_ms = max(0, int(start_time * 1000))
        clip_end_ms = min(len(sound), int(end_time * 1000))
        cropped = sound[clip_start_ms:clip_end_ms]
        cropped.export(original_wav_path, format="wav")
    except Exception as e:
        print(f"[PREVIEW] Cropping audio failed: {e}, copying full", flush=True)
        import shutil
        shutil.copy2(wav_path, original_wav_path)

    # Step 5: Translate to Vietnamese
    from deep_translator import GoogleTranslator
    translator = GoogleTranslator(source="auto", target="vi")
    for seg in segments:
        try:
            seg["translation"] = translate_text_google(translator, seg["text"])
        except Exception:
            seg["translation"] = seg["text"]

    # Save preview metadata
    metadata = {
        "url": url,
        "segments": segments,
        "start_time": segments[0]["start"],
        "end_time": segments[-1]["end"]
    }
    with open(os.path.join(work_dir, "metadata.json"), "w", encoding="utf-8") as f:
        json.dump(metadata, f, ensure_ascii=False, indent=2)

    return {
        "segments": segments,
        "duration": segments[-1]["end"] - segments[0]["start"]
    }

async def download_preview_audio(
    url: str,
    work_dir: str,
    end_time: float,
    start_time: float = 0.0,
    cookies_file: Optional[str] = None,
    browser_name: Optional[str] = None,
    user_agent: Optional[str] = None,
    source: str = "youtube"
) -> Optional[str]:
    from app.sources import resolve_profile
    profile = resolve_profile(url, source)
    clean_url = profile.rewrite_url(url)
    section_str = f"*{int(start_time)}-{int(end_time + 2)}"

    cmd = [
        "yt-dlp",
        "-f", "18/ba/b",
        "--download-sections", section_str,
        "-x", "--audio-format", "wav",
        "--ffmpeg-location", os.path.dirname(FFMPEG_EXE),
        "-o", os.path.join(work_dir, "temp_full.%(ext)s")
    ]
    if profile.extra_args:
        cmd.extend(profile.extra_args)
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
