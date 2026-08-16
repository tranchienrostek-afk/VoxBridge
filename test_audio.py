import os
from pydub import AudioSegment
from pydub.silence import detect_nonsilent

video_path = "Introduction： Nutrition, Nutrients, Nutritional Value, & Practical Applications [44907896].mp4"
temp_audio = "temp_original_audio.wav"

def merge_segments(ranges, max_silence_ms=1000, max_duration_ms=15000):
    if not ranges:
        return []
    merged = []
    curr_start, curr_end = ranges[0]
    for next_start, next_end in ranges[1:]:
        if (next_start - curr_end <= max_silence_ms) and (next_end - curr_start <= max_duration_ms):
            curr_end = next_end
        else:
            merged.append((curr_start, curr_end))
            curr_start, curr_end = next_start, next_end
    merged.append((curr_start, curr_end))
    return [r for r in merged if (r[1] - r[0]) >= 500] # Ignore very short segments under 500ms

def main():
    if not os.path.exists(temp_audio):
        import subprocess
        subprocess.run([
            "ffmpeg.exe", "-i", video_path,
            "-vn", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1",
            "-y", temp_audio
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    sound = AudioSegment.from_wav(temp_audio)

    # Let's test with silence_thresh=-35 dB and min_silence_len=300
    raw_ranges = detect_nonsilent(sound, min_silence_len=300, silence_thresh=-35)
    print(f"Raw segments: {len(raw_ranges)}")

    merged_ranges = merge_segments(raw_ranges, max_silence_ms=1000, max_duration_ms=15000)
    print(f"Merged segments: {len(merged_ranges)}")
    for idx, (start, end) in enumerate(merged_ranges):
        print(f"  Segment {idx+1}: {start/1000}s -> {end/1000}s (Duration: {(end-start)/1000}s)")


if __name__ == "__main__":
    main()
