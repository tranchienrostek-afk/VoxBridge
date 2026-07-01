import os
import sys
import argparse
import asyncio
import subprocess
import glob
import time

# Reconfigure stdout/stderr to support Unicode (Vietnamese chars) on Windows console
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

# Ensure we can import app modules
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from app.dubbing import dub_video

async def download_m3u8(url: str, output_path: str, ffmpeg_dir: str):
    print(f"[*] Starting download from: {url}")
    print(f"[*] Output will be saved to: {output_path}")
    
    cmd = [
        "yt-dlp",
        "-f", "bestvideo+bestaudio/best",
        "--merge-output-format", "mp4",
        "--ffmpeg-location", ffmpeg_dir,
        "-o", output_path,
        url
    ]
    
    import queue as _queue
    import threading
    
    line_queue = _queue.Queue()
    
    def _run_ytdlp():
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for raw_line in proc.stdout:
            line_queue.put(raw_line)
        proc.wait()
        line_queue.put(None)  # sentinel
        line_queue.put(proc.returncode)
        
    thread = threading.Thread(target=_run_ytdlp, daemon=True)
    thread.start()
    
    loop = asyncio.get_running_loop()
    while True:
        raw_line = await loop.run_in_executor(None, line_queue.get)
        if raw_line is None:
            break
        text = raw_line.decode("utf-8", errors="ignore").strip()
        if text:
            clean_text = text.split("\r")[-1].strip()
            if clean_text:
                print(f"[yt-dlp] {clean_text}")
                
    returncode = await loop.run_in_executor(None, line_queue.get)
    thread.join(timeout=5)
    
    if returncode != 0:
        raise Exception(f"yt-dlp failed with return code {returncode}")
    print("[+] Download completed successfully!")

def split_video(input_path: str, output_pattern: str, segment_time: int, ffmpeg_exe: str):
    print(f"[*] Splitting video {input_path} into {segment_time}s segments...")
    cmd = [
        ffmpeg_exe,
        "-i", input_path,
        "-f", "segment",
        "-segment_time", str(segment_time),
        "-c", "copy",
        "-map", "0",
        "-y",
        output_pattern
    ]
    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if res.returncode != 0:
        raise Exception(f"ffmpeg split failed: {res.stderr.decode('utf-8', errors='ignore')}")
    print("[+] Video splitting completed!")

def concat_videos(parts_list_path: str, output_path: str, ffmpeg_exe: str):
    print(f"[*] Concatenating videos listed in {parts_list_path} into {output_path}...")
    cmd = [
        ffmpeg_exe,
        "-f", "concat",
        "-safe", "0",
        "-i", parts_list_path,
        "-c", "copy",
        "-y",
        output_path
    ]
    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if res.returncode != 0:
        raise Exception(f"ffmpeg concat failed: {res.stderr.decode('utf-8', errors='ignore')}")
    print("[+] Video concatenation completed!")

async def main():
    parser = argparse.ArgumentParser(description="Movie Dubbing Tool (Split, Dub, Merge)")
    parser.add_argument("--url", type=str, default="https://s6.kkphimplayer6.com/20251017/ytQ15Nqq/index.m3u8", help="M3U8 Stream URL")
    parser.add_argument("--output", type=str, default="downloads/huyen_thoai_ben_cang.mp4", help="Path to save downloaded video")
    parser.add_argument("--segment-time", type=int, default=600, help="Segment time in seconds (default: 600s / 10m)")
    parser.add_argument("--whisper-model", type=str, default="small", help="Whisper model (tiny/base/small)")
    parser.add_argument("--tts-engine", type=str, default="vieneu", help="TTS Engine (vieneu/edge-tts)")
    parser.add_argument("--skip-download", action="store_true", help="Skip downloading if file already exists")
    parser.add_argument("--test-only", action="store_true", help="Run a test with only 2 segments")
    parser.add_argument("--language", type=str, default=None, help="Force transcription language (default: None for auto-detect)")
    
    args = parser.parse_args()
    
    base_dir = os.path.dirname(os.path.abspath(__file__))
    ffmpeg_exe = os.path.join(base_dir, "ffmpeg.exe")
    if not os.path.exists(ffmpeg_exe):
        ffmpeg_exe = "ffmpeg"
    
    ffmpeg_dir = os.path.dirname(ffmpeg_exe) if os.path.isabs(ffmpeg_exe) else "."
    
    # Ensure directories
    os.makedirs(os.path.dirname(args.output), exist_ok=True)
    
    work_dir = os.path.join(base_dir, "downloads", "movie_runs")
    parts_dir = os.path.join(work_dir, "parts")
    os.makedirs(parts_dir, exist_ok=True)
    
    # 1. Download
    if not args.skip_download or not os.path.exists(args.output):
        await download_m3u8(args.url, args.output, ffmpeg_dir)
    else:
        print("[*] Skipping download as file already exists.")
        
    # 2. Split
    split_pattern = os.path.join(parts_dir, "part_%03d.mp4")
    split_video(args.output, split_pattern, args.segment_time, ffmpeg_exe)
    
    # Find all split parts
    part_files = sorted(glob.glob(os.path.join(parts_dir, "part_[0-9][0-9][0-9].mp4")))
    if not part_files:
        # Check if they were already isolated in folders
        part_files = sorted(glob.glob(os.path.join(parts_dir, "part_[0-9][0-9][0-9]", "part_[0-9][0-9][0-9].mp4")))
        
    if not part_files:
        print("[-] No split parts found.")
        return
        
    if args.test_only:
        print("[*] Test mode active. Only processing the first 2 segments.")
        part_files = part_files[:2]
        
    print(f"[+] Found {len(part_files)} segments to process.")
    
    # 3. Dub each part
    async def progress_cb(stage, percent, message, meta=None):
        print(f"   [{stage}] {percent}% - {message}")

    dubbed_parts = []
    for i, part_path in enumerate(part_files):
        part_name = os.path.basename(part_path)
        
        # Isolate the segment in its own directory to prevent cross-contamination of subtitles
        segment_dir = os.path.join(parts_dir, part_name.replace(".mp4", ""))
        os.makedirs(segment_dir, exist_ok=True)
        
        target_part_path = os.path.join(segment_dir, part_name)
        if os.path.exists(part_path) and part_path != target_part_path:
            import shutil
            shutil.move(part_path, target_part_path)
            part_path = target_part_path
            
        dubbed_output_path = os.path.join(segment_dir, part_name.replace(".mp4", "_vi.mp4"))
        
        print(f"\n============================================================")
        print(f" Processing segment {i+1}/{len(part_files)}: {part_name}")
        print(f"============================================================")
        
        temp_dir = os.path.join(work_dir, f"temp_{part_name.replace('.mp4', '')}")
        os.makedirs(temp_dir, exist_ok=True)
        
        # We pass translations=[] to trigger auto-translation
        success = await dub_video(
            video_path=part_path,
            output_path=dubbed_output_path,
            ffmpeg_exe=ffmpeg_exe,
            whisper_model=args.whisper_model,
            language=args.language,
            translations=[],
            tts_engine=args.tts_engine,
            work_dir=temp_dir,
            progress_callback=progress_cb,
            content_mode="default"
        )
        
        if success and os.path.exists(dubbed_output_path):
            print(f"[+] Completed segment {part_name} -> {os.path.basename(dubbed_output_path)}")
            dubbed_parts.append(dubbed_output_path)
        else:
            print(f"[-] Failed to dub segment {part_name}")
            raise Exception(f"Failed to dub segment {part_name}")
            
    # 4. Concat dubbed parts
    concat_list_path = os.path.join(work_dir, "concat_list.txt")
    with open(concat_list_path, "w", encoding="utf-8") as f:
        for p in dubbed_parts:
            escaped_path = p.replace("\\", "/")
            f.write(f"file '{escaped_path}'\n")
            
    final_output_path = args.output.replace(".mp4", "_vi.mp4")
    concat_videos(concat_list_path, final_output_path, ffmpeg_exe)
    print(f"\n[+++] CONGRATULATIONS! Dubbed movie saved to: {final_output_path}")

if __name__ == "__main__":
    asyncio.run(main())
