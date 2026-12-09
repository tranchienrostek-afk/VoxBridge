"""Lồng tiếng lại một bản live sync bằng giọng ElevenLabs có sẵn (KHÔNG clone người thật).

Dùng bản dịch sẵn có trong manifest, tạo giọng bằng ElevenLabs (model eleven_v3,
có tiếng Việt), khớp thời gian bằng helper của dự án, rồi dựng mp4 với phụ đề
Việt đặt cao để không đè chữ gốc ở đáy khung hình.

  python validation/redub_elevenlabs.py list                          # giọng nam tiếng Việt
  python validation/redub_elevenlabs.py sample --voice-id ID [--n 3]  # nghe thử vài câu
  python validation/redub_elevenlabs.py full   --voice-id ID          # lồng cả bài + dựng mp4

Khoá API: biến môi trường ELEVENLABS_API_KEY hoặc dòng ELEVENLABS_API_KEY=... trong .env.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

FFMPEG = os.path.join(ROOT, "ffmpeg.exe")
OUT_DIR = os.path.join(ROOT, "output")
WORK = os.path.join(OUT_DIR, "elevenlabs_work")
API = "https://api.elevenlabs.io"
MODEL = os.environ.get("ELEVENLABS_MODEL", "eleven_v3")
MAX_GAP_S = 0.45          # gộp câu liền nhau để giọng liền mạch
MAX_GROUP_S = 11.0
SUB_MARGIN_V_RATIO = 0.20  # phụ đề Việt cao 20% khung hình


def api_key() -> str:
    key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    env_path = os.path.join(ROOT, ".env")
    if not key and os.path.isfile(env_path):
        with open(env_path, encoding="utf-8") as fh:
            for line in fh:
                m = re.match(r"\s*ELEVENLABS_API_KEY\s*=\s*(.+)", line)
                if m:
                    key = m.group(1).strip().strip('"').strip("'")
    if not key:
        sys.exit("Thiếu ELEVENLABS_API_KEY (thêm dòng ELEVENLABS_API_KEY=... vào .env).")
    return key


def _request(method: str, path: str, body: dict | None = None, accept: str = "application/json") -> bytes:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={
        "xi-api-key": api_key(), "Content-Type": "application/json", "Accept": accept,
    })
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "ignore")[:400]
        raise RuntimeError(f"ElevenLabs HTTP {exc.code}: {detail}") from None


def list_voices() -> None:
    mine = json.loads(_request("GET", "/v1/voices"))
    print("== Giọng trong tài khoản ==")
    for v in mine.get("voices", []):
        labels = v.get("labels") or {}
        print(f"  {v['voice_id']}  {v['name']}  {labels.get('gender', '')} {labels.get('language', '')} {labels.get('accent', '')}")
    q = urllib.parse.urlencode({"language": "vi", "gender": "male", "page_size": 30})
    shared = json.loads(_request("GET", f"/v1/shared-voices?{q}"))
    print("\n== Thư viện chung: nam, tiếng Việt ==")
    for v in shared.get("voices", []):
        desc = (v.get("description") or "").replace("\n", " ")[:80]
        print(f"  {v['voice_id']}  {v['name']}  [{v.get('age', '')}, {v.get('use_case', '')}] {desc}")


def load_groups(sync_id: str) -> tuple[dict, list[dict]]:
    from app import live_sync
    manifest = live_sync.load_manifest(OUT_DIR, sync_id)
    if not manifest:
        sys.exit(f"Không thấy manifest {sync_id}")
    groups: list[dict] = []
    for s in manifest["segments"]:
        text = (s.get("translation") or "").strip()
        if not text:
            continue
        start, end = float(s["start"]), float(s["end"])
        g = groups[-1] if groups else None
        if g and start - g["end"] <= MAX_GAP_S and end - g["start"] <= MAX_GROUP_S:
            g["end"] = end
            g["text"] += " " + text
        else:
            groups.append({"start": start, "end": end, "text": text})
    return manifest, groups


MP3_DIR: str | None = None  # --mp3-dir: dùng file el_NNN.mp3 tạo sẵn trên web, không gọi API


def tts(text: str, voice_id: str, index: int | None = None) -> str:
    """Tạo giọng (có cache theo nội dung) → WAV 24 kHz mono."""
    os.makedirs(WORK, exist_ok=True)
    digest = hashlib.sha1(f"{voice_id}|{MODEL}|{text}".encode()).hexdigest()[:16]
    mp3 = os.path.join(WORK, f"{digest}.mp3")
    if MP3_DIR is not None:
        src = os.path.join(MP3_DIR, f"el_{index:03d}.mp3")
        if not os.path.isfile(src):
            sys.exit(f"Thiếu file {src}")
        mp3 = src
    elif not os.path.isfile(mp3):
        audio = _request("POST", f"/v1/text-to-speech/{voice_id}?output_format=mp3_44100_128",
                         {"text": text, "model_id": MODEL, "language_code": "vi"}, accept="audio/mpeg")
        with open(mp3, "wb") as fh:
            fh.write(audio)
    wav = os.path.join(WORK, os.path.basename(mp3)[:-4] + ".wav")
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", mp3, "-ac", "1", "-ar", "24000", wav], check=True)
    return wav


def sample(sync_id: str, voice_id: str, n: int) -> None:
    _, groups = load_groups(sync_id)
    parts = [tts(g["text"], voice_id) for g in groups[:n]]
    lst = os.path.join(WORK, "sample.txt")
    with open(lst, "w", encoding="utf-8") as fh:
        fh.writelines(f"file '{os.path.basename(p)}'\n" for p in parts)
    out = os.path.join(OUT_DIR, f"elevenlabs_sample_{voice_id}.mp3")
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst, out],
                   check=True, cwd=WORK)
    print("SAMPLE", out)


def full(sync_id: str, source_url: str, voice_id: str) -> None:
    from pydub import AudioSegment

    from app import cache as video_cache
    from app.dub_helpers import check_and_stretch, overlay_segments
    from app.subtitle_renderer import probe_video_size
    from app.youtube_publish import build_render_command_from_live_sync, build_small_subtitle_ass, cues_from_manifest

    manifest, groups = load_groups(sync_id)
    results = []
    for i, g in enumerate(groups):
        wav = tts(g["text"], voice_id, i)
        # Cho câu dùng cả khoảng lặng tới câu kế tiếp (chừa 150ms), để giọng
        # đọc chậm rãi không phải tua nhanh quá mức.
        next_start = groups[i + 1]["start"] if i + 1 < len(groups) else float(manifest["duration_seconds"])
        slot_ms = int(max(g["end"] - g["start"], next_start - g["start"] - 0.15) * 1000)
        fit = check_and_stretch(wav, slot_ms, FFMPEG)
        if fit is None:
            print(f"[WARN] câu {i + 1}: khớp thời gian lỗi, bỏ qua")
            continue
        print(f"câu {i + 1}/{len(groups)}: tempo cần {fit[2]:.2f}, dùng {fit[3]:.2f}", flush=True)
        results.append((int(g["start"] * 1000), slot_ms, wav))

    total_ms = int(float(manifest["duration_seconds"]) * 1000) + 1000
    track, *_ = overlay_segments(AudioSegment.silent(duration=total_ms, frame_rate=24000), results,
                                 keep_selected_wav=True)
    vi_audio = os.path.join(WORK, f"{sync_id}_{voice_id}.wav")
    track.export(vi_audio, format="wav")

    src = video_cache.get_cached_video(source_url, os.path.join(ROOT, "downloads"))
    if not src:
        sys.exit("Không thấy video gốc trong cache (hãy dựng bản _youtube.mp4 trước).")
    width, height = probe_video_size(FFMPEG, src)
    ass = build_small_subtitle_ass(cues_from_manifest(manifest), width, height)
    margin = str(round(height * SUB_MARGIN_V_RATIO))
    ass = re.sub(r"^(Style: Default,(?:[^,]*,){20})\d+", lambda m: m.group(1) + margin, ass, flags=re.M)
    with open(os.path.join(WORK, "sub.ass"), "w", encoding="utf-8-sig") as fh:
        fh.write(ass)
    out = os.path.join(OUT_DIR, f"livesync_{sync_id}_elevenlabs.mp4")
    cmd = build_render_command_from_live_sync(FFMPEG, src, vi_audio, "sub.ass", out)
    subprocess.run(cmd, check=True, cwd=WORK, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print("DONE", out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["list", "sample", "full"])
    ap.add_argument("--voice-id")
    ap.add_argument("--n", type=int, default=3)
    ap.add_argument("--sync-id", default="fb_1108772172052484_91570c49d39be280")
    ap.add_argument("--source-url", default="https://www.facebook.com/reel/1108772172052484")
    ap.add_argument("--mp3-dir", help="thư mục chứa el_000.mp3… tạo trên web ElevenLabs")
    a = ap.parse_args()
    MP3_DIR = a.mp3_dir
    if a.mode == "list":
        list_voices()
    elif not a.voice_id:
        sys.exit("Cần --voice-id")
    elif a.mode == "sample":
        sample(a.sync_id, a.voice_id, a.n)
    else:
        full(a.sync_id, a.source_url, a.voice_id)
