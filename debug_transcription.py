import os
from pydub import AudioSegment
from pydub.silence import detect_nonsilent
import speech_recognition as sr

video_path = "Introduction： Nutrition, Nutrients, Nutritional Value, & Practical Applications [44907896].mp4"
temp_audio = "temp_original_audio.wav"

if not os.path.exists(temp_audio):
    import subprocess
    subprocess.run([
        "ffmpeg.exe", "-i", video_path,
        "-vn", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1",
        "-y", temp_audio
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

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
    return [r for r in merged if (r[1] - r[0]) >= 500]

sound = AudioSegment.from_wav(temp_audio)
raw_ranges = detect_nonsilent(sound, min_silence_len=300, silence_thresh=-35)
merged_ranges = merge_segments(raw_ranges, max_silence_ms=1000, max_duration_ms=15000)

recognizer = sr.Recognizer()

for idx, (start, end) in enumerate(merged_ranges):
    chunk = sound[start:end]
    temp_chunk_wav = f"temp_debug_{idx}.wav"
    chunk.export(temp_chunk_wav, format="wav")
    
    text = ""
    err_msg = ""
    with sr.AudioFile(temp_chunk_wav) as source:
        audio = recognizer.record(source)
    try:
        text = recognizer.recognize_google(audio, language="en-US")
    except sr.UnknownValueError:
        err_msg = "UnknownValueError (Speech not recognized)"
    except sr.RequestError as e:
        err_msg = f"RequestError: {e}"
        
    print(f"Segment {idx+1} ({start/1000}s -> {end/1000}s):")
    if text:
        print(f"  Transcription: \"{text}\"")
    else:
        print(f"  Error: {err_msg}")
        
    if os.path.exists(temp_chunk_wav):
        os.remove(temp_chunk_wav)
