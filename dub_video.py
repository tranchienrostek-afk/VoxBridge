import dataclasses
import os
import sys
import glob
import subprocess
import asyncio
import argparse
import threading
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
from pydub import AudioSegment

# Shared helpers (same logic as app/dubbing.py).
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from app.dub_helpers import (
    _vieneu_stretch_worker_count,
    _vieneu_worker_count,
    build_segments_from_words,
    check_and_stretch,
    export_transcript_en,
    load_transcript_vi,
    merge_short_segments,
    overlay_segments,
    parse_numbered_lines,
    split_long_segments,
    synthesize_and_fit,
    synthesize_tts,
    transcribe_audio,
    translate_text_google,
    warm_vieneu_pool,
    force_thread_pool,
    prepare_clone_reference,
    set_clone_voice,
    list_preset_voices,
    apply_tech_glossary,
    write_prompt_dich,
    write_bilingual_srt,
    find_subtitle_file,
    parse_subtitle_file,
    DUBBED_SAMPLE_RATE,
    MAX_TEMPO,
    SIDECHAIN_FILTER,
)
from app.run_context import create_run_dir, cleanup_run_dir
from app import prosody


# Color codes
class Color:
    HEADER = '\033[95m'
    BLUE = '\033[94m'
    GREEN = '\033[92m'
    WARNING = '\033[93m'
    FAIL = '\033[91m'
    END = '\033[0m'
    BOLD = '\033[1m'

def log_info(msg):
    print(f"{Color.BLUE}[INFO]{Color.END} {msg}")

def log_success(msg):
    print(f"{Color.GREEN}[SUCCESS]{Color.END} {Color.BOLD}{msg}{Color.END}")

def log_warn(msg):
    print(f"{Color.WARNING}[WARNING]{Color.END} {msg}")

def log_error(msg):
    print(f"{Color.FAIL}[ERROR]{Color.END} {msg}")


async def _process_segment_cli(idx, segment, translated_text, ffmpeg_exe, work_dir, stretch_sem, total_segments, prosody_ctx=None, voice_name=None):
    """CLI wrapper around the shared synthesize_and_fit helper."""
    result = await synthesize_and_fit(
        idx,
        segment,
        translated_text,
        ffmpeg_exe,
        work_dir,
        stretch_sem,
        prosody_ctx=prosody_ctx,
        voice_name=voice_name,
    )
    if result:
        text = segment["text"].strip()
        print(f"[{idx+1}/{total_segments}] Đã tổng hợp xong giọng nói.")
        print(f"   EN: \"{text}\"")
        print(f"   VI: \"{translated_text}\"")
    return result


def process_dubbing(video_path, output_path, auto_translate=False, resume=False,
                    emphasis_strength=None, clone_voice=False,
                    voice=None, content_mode="default"):
    ffmpeg_exe = os.path.join(BASE_DIR, "ffmpeg.exe")
    if not os.path.exists(ffmpeg_exe):
        ffmpeg_exe = "ffmpeg"  # Fallback to path

    # Each run gets its own isolated directory for all intermediate files.
    work_dir = create_run_dir(BASE_DIR)
    log_info(f"Run directory: {work_dir}")

    temp_audio = os.path.join(work_dir, "temp_original_audio.wav")
    temp_dubbed = os.path.join(work_dir, "temp_vietnamese_audio.wav")
    transcript_en_path = os.path.join(work_dir, "transcript_en.txt")
    transcript_vi_path = os.path.join(work_dir, "transcript_vi.txt")
    prompt_dich_path = os.path.join(work_dir, "PROMPT_DICH.txt")

    segments = None
    _t0 = time.time()

    # ─── Resume mode: skip transcription if transcript_en.txt exists ───
    if resume and os.path.exists(transcript_en_path):
        log_info("Chế độ --resume: đọc transcript_en.txt đã có.")
        # We need to re-parse segments from transcript_en.txt
        # But we also need timing info, so we still need to transcribe.
        # Actually resume means: transcript is ready, skip to TTS.
        # We still need original audio for timing.
        log_warn("Resume cần transcribe lại để lấy timing. Đang transcribe...")
        resume = False  # Fall through to normal flow

    # 1. Extract audio from video
    log_info("Đang trích xuất âm thanh từ video...")
    cmd_extract = [
        ffmpeg_exe, "-i", video_path,
        "-vn", "-acodec", "pcm_s16le", "-ar", str(DUBBED_SAMPLE_RATE), "-ac", "1",
        "-y", temp_audio
    ]
    subprocess.run(cmd_extract, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    if not os.path.exists(temp_audio):
        log_error("Không thể trích xuất âm thanh từ video.")
        return False

    # Pre-import faster_whisper/huggingface_hub before starting the VieNeu warm
    # thread — both packages import huggingface_hub internally; concurrent first
    # imports cause a circular-import race on huggingface_hub.utils._xet.
    try:
        import faster_whisper  # noqa: F401
    except Exception:
        pass

    # Start warming the VieNeu engine pool now, in the background.
    # The ~80s ONNX build will overlap with transcription + translation.
    if clone_voice or voice:
        force_thread_pool()  # clone/voice-preset cần thread pool (address space chung)
    _warm_thread = threading.Thread(target=warm_vieneu_pool, daemon=True, name="vieneu-warm")
    _warm_thread.start()

    # 2. Transcribe English audio using Whisper (or subtitle bypass)
    import re
    video_id = None
    if video_path:
        match = re.search(r"\[([^\]]+)\]\.\w+$", os.path.basename(video_path))
        if match:
            video_id = match.group(1)

    sub_dir = os.path.dirname(video_path) or os.getcwd()
    sub_file = find_subtitle_file(sub_dir, video_id=video_id)
    segments = []

    if sub_file:
        log_info(f"Tìm thấy phụ đề tiếng Anh: {sub_file}. Đang phân tích...")
        segments = parse_subtitle_file(sub_file)

    if segments:
        log_success(f"Đã tải {len(segments)} phân đoạn từ file phụ đề (bỏ qua nhận diện giọng nói).")
    else:
        from app.dub_helpers import resolve_whisper_language
        log_info("Đang nhận diện giọng nói (faster-whisper/small)...")
        _tw = time.time()
        lang_param = resolve_whisper_language(None)
        result = transcribe_audio(temp_audio, "small", language=lang_param)
        log_info(f"Nhận diện xong trong {time.time() - _tw:.1f}s")

        segments = build_segments_from_words(result)
        log_info(f"Đã xây dựng {len(segments)} phân đoạn từ phiên âm.")

    segments = split_long_segments(segments, max_ms=12_000)
    segments = merge_short_segments(segments)
    log_info(f"Sau tách segment dài + gộp ngắn: {len(segments)} phân đoạn.")

    # ─── Manual translation workflow ───
    if not auto_translate:
        # Export EN transcript + prompt template
        export_transcript_en(segments, transcript_en_path)
        write_prompt_dich(prompt_dich_path, mode=content_mode)

        log_info(f"Đã ghi {len(segments)} câu vào {transcript_en_path}")
        log_info(f"Đã ghi prompt dịch vào {prompt_dich_path}")
        print()
        print(f"{Color.HEADER}{Color.BOLD}═══════════════════════════════════════════════════{Color.END}")
        print(f"{Color.GREEN}{Color.BOLD}  BƯỚC DỊCH THỦ CÔNG{Color.END}")
        print(f"{Color.HEADER}{Color.BOLD}═══════════════════════════════════════════════════{Color.END}")
        print()
        print(f"  1. Mở file {Color.BOLD}{transcript_en_path}{Color.END}")
        print(f"  2. Copy toàn bộ nội dung")
        print(f"  3. Mở Claude (claude.ai) hoặc ChatGPT")
        print(f"  4. Dán nội dung file {Color.BOLD}{prompt_dich_path}{Color.END} trước")
        print(f"  5. Dán nội dung {transcript_en_path} sau")
        print(f"  6. Copy kết quả dịch vào file {Color.BOLD}{transcript_vi_path}{Color.END}")
        print()
        print(f"  Mỗi dòng phải có dạng: [1] Câu dịch tiếng Việt")
        print()

        if os.path.exists(transcript_vi_path):
            log_info(f"Đã thấy {transcript_vi_path}. Nhấn Enter để tiếp tục hoặc sửa file trước.")
        else:
            log_info(f"Hãy tạo file {transcript_vi_path} rồi nhấn Enter để tiếp tục.")

        input(f"\n{Color.BOLD}  ▶ Nhấn Enter khi đã sẵn sàng...{Color.END}\n")

        if not os.path.exists(transcript_vi_path):
            log_error(f"Không tìm thấy {transcript_vi_path}!")
            log_info("Chuyển sang Google Translate tự động...")
            auto_translate = True

    # ─── Get translations + TTS ───
    # work_dir already set above via create_run_dir()
    sound = AudioSegment.from_wav(temp_audio)
    dubbed_audio = AudioSegment.silent(duration=len(sound), frame_rate=DUBBED_SAMPLE_RATE)

    # Áp giọng: clone (cần audio) ưu tiên trên preset.
    if clone_voice:
        _warm_thread.join()  # đảm bảo pool sẵn sàng trước khi encode ref
        ref_path = prepare_clone_reference(temp_audio, segments, work_dir)
        if ref_path:
            set_clone_voice(ref_path)
        else:
            log_warn("Không thể trích âm mẫu; dùng giọng preset.")
    elif voice:
        _warm_thread.join()
        if voice not in {v["name"] for v in list_preset_voices()}:
            log_warn(f"Không tìm thấy giọng '{voice}'; dùng giọng mặc định.")
            voice = None
        else:
            log_info(f"Using job-scoped preset voice: {voice}")

    # Prosody matching: âm VI bám cường độ + nhịp của âm EN gốc (bỏ qua cao độ).
    prosody_cfg = prosody.ProsodyConfig.from_env()
    if emphasis_strength is not None:
        prosody_cfg = dataclasses.replace(prosody_cfg, emphasis_strength=float(emphasis_strength))
    prosody_ctx = prosody.build_context(temp_audio, segments, prosody_cfg)
    if prosody_ctx is not None:
        log_info("Đã bật khớp prosody (cường độ + nhịp) theo âm tiếng Anh gốc.")

    _t_translate = time.time() - _t0
    _t_tts_start = time.time()

    if auto_translate:
        log_info("Chế độ --auto: đang dịch bằng Google Translate...")
        from deep_translator import GoogleTranslator
        translator = GoogleTranslator(source='en', target='vi')
        translations = []
        for i, seg in enumerate(segments):
            t = translate_text_google(translator, seg["text"])
            if content_mode == "coding":
                t = apply_tech_glossary(t)
            translations.append(t)
            if (i + 1) % 10 == 0:
                log_info(f"  Đã dịch {i+1}/{len(segments)} câu")
        log_info(f"  Dịch xong {len(translations)} câu.")

        log_info("Đang tổng hợp giọng nói song song (pool đã ấm)...")

        async def run_auto_pipeline():
            n_workers = _vieneu_worker_count()
            # outer_sem caps total active TTS+stretch coroutines; 2× workers keeps
            # engines fed without flooding the event loop with 50+ concurrent futures.
            outer_sem = asyncio.Semaphore(n_workers * 2)
            stretch_sem = asyncio.Semaphore(_vieneu_stretch_worker_count(n_workers))

            async def process_one(idx, seg):
                async with outer_sem:
                    return await _process_segment_cli(
                        idx, seg, translations[idx] if idx < len(translations) else "",
                        ffmpeg_exe, work_dir, stretch_sem, len(segments), prosody_ctx,
                        voice_name=voice if (voice and not clone_voice) else None,
                    )

            return await asyncio.gather(*[process_one(idx, seg) for idx, seg in enumerate(segments)])

        results = asyncio.run(run_auto_pipeline())
    else:
        log_info(f"Đang đọc bản dịch từ {transcript_vi_path}...")
        from deep_translator import GoogleTranslator
        translator = GoogleTranslator(source='en', target='vi')
        translations = load_transcript_vi(
            transcript_vi_path, len(segments),
            google_translator=translator, segments=segments,
        )
        matched = sum(1 for t in translations if t)
        log_info(f"  Đã đọc {matched}/{len(segments)} câu dịch (thiếu → fallback Google).")

        log_info("Đang tổng hợp giọng nói song song...")

        async def run_manual_pipeline():
            n_workers = _vieneu_worker_count()
            outer_sem = asyncio.Semaphore(n_workers * 2)
            stretch_sem = asyncio.Semaphore(_vieneu_stretch_worker_count(n_workers))

            async def process_one(idx, seg):
                async with outer_sem:
                    return await _process_segment_cli(
                        idx, seg, translations[idx] if idx < len(translations) else "",
                        ffmpeg_exe, work_dir, stretch_sem, len(segments), prosody_ctx,
                        voice_name=voice if (voice and not clone_voice) else None,
                    )

            return await asyncio.gather(*[process_one(idx, seg) for idx, seg in enumerate(segments)])

        results = asyncio.run(run_manual_pipeline())

    _t_tts = time.time() - _t_tts_start
    log_info(f"[TIMING] TTS song song: {_t_tts:.1f}s cho {len(segments)} câu")
    # 4. Overlay with anti-drift logic
    log_info("Đang ghép các phân đoạn âm thanh tiếng Việt vào bản thu âm chính...")

    valid_results = []
    for idx, res in enumerate(results):
        if res is None:
            continue
        start_ms_r, orig_dur_r, wav_path_r = res[0], res[1], res[2]
        onset_r = res[3] if len(res) > 3 else 0.0
        if not wav_path_r or not os.path.exists(wav_path_r):
            continue
        valid_results.append((start_ms_r, orig_dur_r, wav_path_r, onset_r, None, idx))

    valid_results.sort(key=lambda x: x[0])

    dubbed_audio, count, overlap_shifts, placements = overlay_segments(dubbed_audio, valid_results)

    # Detect tail overflow: TTS at end of video extended past original duration.
    _video_dur_ms = len(sound)
    _tail_overflow_ms = max(0, len(dubbed_audio) - _video_dur_ms)
    if _tail_overflow_ms > 0:
        log_warn(f"Speech tràn {_tail_overflow_ms}ms qua cuối video — sẽ mở rộng video bằng freeze frame.")

    # Update segment timestamps with the actual audio timestamps
    for placement in placements:
        idx = placement["idx"]
        if idx is not None and idx < len(segments):
            segments[idx]["start"] = placement["start_ms"] / 1000.0
            segments[idx]["end"] = placement["end_ms"] / 1000.0

    log_info(f"Đã ghép thành công {count} phân đoạn âm thanh vào bản thu âm.")
    if overlap_shifts > 0:
        log_warn(f"Đã dịch chuyển {overlap_shifts} phân đoạn để tránh chồng chéo âm thanh.")

    # Export full Vietnamese audio track
    dubbed_audio.export(temp_dubbed, format="wav")

    # 5. Mix audio back to video with sidechain ducking
    log_info("Đang ghép phụ âm tiếng Việt và nhạc nền vào video (sidechain ducking ~45%)...")
    if _tail_overflow_ms > 0:
        # Overflow path (3-step, no full re-encode):
        # 1. Normal merge at original video duration (fast, stream-copy).
        # 2. Create a short tail clip (freeze frame + overflow audio).
        # 3. Concat merged + tail with -c copy.
        _overflow_s = _tail_overflow_ms / 1000.0

        _temp_merged = output_path + ".merged_main.mp4"
        _temp_overflow_audio = output_path + ".overflow_audio.wav"
        _temp_last_frame = output_path + ".last_frame.jpg"
        _temp_tail = output_path + ".tail.mp4"
        _temp_concat_list = output_path + ".concat_list.txt"

        # Step 1: normal merge at original duration (fast, stream-copy)
        subprocess.run([
            ffmpeg_exe, "-i", video_path, "-i", temp_dubbed,
            "-filter_complex", SIDECHAIN_FILTER,
            "-map", "0:v", "-map", "[a]",
            "-c:v", "copy", "-y", _temp_merged,
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        # Step 2a: export overflow audio slice
        _overflow_seg = AudioSegment.from_file(temp_dubbed)[_video_dur_ms:]
        _overflow_seg.export(_temp_overflow_audio, format="wav")

        # Step 2b: extract last video frame, then create freeze-frame tail clip
        subprocess.run([
            ffmpeg_exe, "-sseof", "-1", "-i", video_path,
            "-vframes", "1", "-y", _temp_last_frame,
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run([
            ffmpeg_exe,
            "-loop", "1", "-framerate", "30", "-i", _temp_last_frame,
            "-i", _temp_overflow_audio,
            "-c:v", "libx264", "-crf", "18", "-preset", "ultrafast",
            "-c:a", "aac", "-b:a", "128k",
            "-t", f"{_overflow_s:.3f}",
            "-map", "0:v", "-map", "1:a",
            "-y", _temp_tail,
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        # Step 3: concat main + tail
        with open(_temp_concat_list, "w") as _f:
            _f.write(f"file '{_temp_merged.replace(os.sep, '/')}'\n")
            _f.write(f"file '{_temp_tail.replace(os.sep, '/')}'\n")
        subprocess.run([
            ffmpeg_exe, "-f", "concat", "-safe", "0",
            "-i", _temp_concat_list,
            "-c", "copy", "-y", output_path,
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        for _tf in [_temp_merged, _temp_overflow_audio, _temp_last_frame, _temp_tail, _temp_concat_list]:
            try:
                os.remove(_tf)
            except Exception:
                pass
    else:
        # Fast path: no overflow, stream-copy video unchanged.
        subprocess.run([
            ffmpeg_exe, "-i", video_path, "-i", temp_dubbed,
            "-filter_complex", SIDECHAIN_FILTER,
            "-map", "0:v", "-map", "[a]",
            "-c:v", "copy", "-y", output_path,
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    _total = time.time() - _t0
    if os.path.exists(output_path):
        log_success(f"Dịch giọng video thành công! Đầu ra tại: {output_path}")
        log_info(f"[TIMING] Tổng: {_total:.1f}s | Phiên âm: {_t_translate:.1f}s | TTS+stretch: {_t_tts:.1f}s")
        # Xuất phụ đề song ngữ EN+VI cạnh video output
        srt_path = output_path.rsplit(".", 1)[0] + ".srt"
        try:
            write_bilingual_srt(srt_path, segments, translations)
            log_info(f"Đã xuất phụ đề song ngữ: {srt_path}")
        except Exception as _e:
            log_warn(f"Không thể xuất .srt: {_e}")
        cleanup_run_dir(work_dir)
        return True
    else:
        log_error("Ghép video thất bại.")
        log_warn(f"Giữ lại run directory để debug: {work_dir}")
        return False

def main():
    parser = argparse.ArgumentParser(description="Udemy English → Vietnamese Video Dubber")
    parser.add_argument("--auto", action="store_true",
                        help="Dùng Google Translate tự động (không dịch tay)")
    parser.add_argument("--resume", action="store_true",
                        help="Tiếp tục từ transcript_en.txt đã có")
    parser.add_argument("--emphasis", type=float, default=None, metavar="FLOAT",
                        help="Độ nhấn nhá (0.0–1.0); mặc định 0.5 từ env")
    parser.add_argument("--clone-voice", action="store_true",
                        help="Clone âm sắc giọng người nói gốc (~12s zero-shot, chỉ VieNeu)")
    parser.add_argument("--voice", type=str, default=None, metavar="TÊN",
                        help="Chọn giọng preset VieNeu (vd: 'Trọng Hữu'); bỏ qua → dùng mặc định")
    parser.add_argument("--mode", type=str, default="default",
                        choices=["default", "education", "coding", "documentary"],
                        help="Chế độ nội dung: default/education/coding/documentary")
    args = parser.parse_args()

    print(f"\n{Color.HEADER}{Color.BOLD}=== UDEMY ENGLISH TO VIETNAMESE VIDEO DUBBER ==={Color.END}\n")

    # Find MP4 files in directory
    mp4_files = glob.glob("*.mp4")
    # Exclude dubbed files to avoid loop
    mp4_files = [f for f in mp4_files if not f.endswith("_vi.mp4")]

    if not mp4_files:
        log_error("Không tìm thấy file video .mp4 nào trong thư mục!")
        return

    if len(mp4_files) == 1:
        selected_video = mp4_files[0]
        log_info(f"Tự động chọn video duy nhất: {selected_video}")
    else:
        print("Danh sách video hiện có:")
        for idx, f in enumerate(mp4_files):
            print(f"  [{idx + 1}] {f}")

        choice = input("\nChọn số thứ tự video cần dịch (hoặc ấn Enter để chọn video đầu tiên): ").strip()
        if not choice:
            selected_video = mp4_files[0]
        else:
            try:
                selected_video = mp4_files[int(choice) - 1]
            except:
                log_error("Lựa chọn không hợp lệ!")
                return

    output_video = selected_video.replace(".mp4", "_vi.mp4")

    start_time = time.time()
    process_dubbing(
        selected_video, output_video,
        auto_translate=args.auto,
        resume=args.resume,
        emphasis_strength=args.emphasis,
        clone_voice=args.clone_voice,
        voice=args.voice,
        content_mode=args.mode,
    )
    duration = time.time() - start_time
    log_info(f"Thời gian thực hiện: {int(duration // 60)} phút {int(duration % 60)} giây.")

if __name__ == "__main__":
    try:
        if hasattr(sys.stdout, 'reconfigure'):
            sys.stdout.reconfigure(encoding='utf-8')
        main()
    except KeyboardInterrupt:
        print("\nĐã hủy tiến trình bởi người dùng.")
