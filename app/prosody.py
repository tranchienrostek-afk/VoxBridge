"""
Khớp prosody EN→VI cho pipeline lồng tiếng.

Mục tiêu: làm âm tiếng Việt "bám" theo **cường độ (năng lượng)** và **nhịp
(thời điểm bắt đầu nói)** của âm tiếng Anh gốc, để lồng tiếng dính vào video.

KHÔNG đụng tới **cao độ / tần số (F0)**: tiếng Việt có thanh điệu — đường cong
cao độ mang nghĩa từ vựng (ma/mà/má/mả/mã/mạ). Sao chép F0 tiếng Anh sẽ phá
thanh điệu nên ta cố tình bỏ qua.

Thuần numpy + soundfile (đã có sẵn, không thêm dependency, chạy được cả Windows
lẫn Docker). Mọi hàm public **fail-open**: lỗi ở segment nào thì để nguyên WAV
segment đó, pipeline vẫn chạy tiếp.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional, Tuple

import numpy as np
import soundfile as sf

try:
    from numpy.lib.stride_tricks import sliding_window_view
except Exception:  # numpy quá cũ → rơi về vòng lặp
    sliding_window_view = None  # type: ignore

# ---------------------------------------------------------------------------
# Hằng số DSP
# ---------------------------------------------------------------------------

FRAME_MS = 25.0          # độ dài khung tính RMS
HOP_MS = 10.0            # bước nhảy giữa các khung
SMOOTH_MS = 30.0         # cửa sổ làm mượt gain (chống pump/tremolo)
GAIN_FLOOR = 0.5         # kẹp gain dưới (không bóp quá nhỏ)
GAIN_CEIL = 2.0          # kẹp gain trên (không khuếch đại quá lớn)
EPS = 1e-8
PEAK_LIMIT = 0.99        # trần đỉnh để tránh clip > 0 dBFS
SILENCE_DBFS = -60.0     # ngưỡng coi như im lặng
MAX_EMPHASIS_DB = 4.0    # boost tối đa (dB) khi strength=1 cho nhấn nhá đỉnh


# ---------------------------------------------------------------------------
# Cấu hình
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ProsodyConfig:
    """Cấu hình khớp prosody. Đọc từ biến môi trường qua ``from_env``."""

    enabled: bool = True
    do_energy: bool = True
    do_loudness: bool = True
    align_onset: bool = True
    energy_strength: float = 0.55
    # Default độ to per-câu cố tình bảo thủ: boost mạnh từng câu (+6 dB cũ) làm
    # vài câu "rống lên" giữa video. Giữ trần thấp để âm lượng đều, chống chói tai.
    loud_strength: float = 0.4
    max_gain_db: float = 3.0
    onset_cap_ms: float = 250.0
    emphasis: bool = True
    emphasis_strength: float = 0.3
    debug: bool = False

    @classmethod
    def from_env(cls) -> "ProsodyConfig":
        return cls(
            enabled=_env_bool("PROSODY_MATCH", True),
            do_energy=_env_bool("PROSODY_ENERGY", True),
            do_loudness=_env_bool("PROSODY_LOUDNESS", True),
            align_onset=_env_bool("PROSODY_ALIGN_ONSET", True),
            energy_strength=_env_float("PROSODY_ENERGY_STRENGTH", 0.55),
            loud_strength=_env_float("PROSODY_LOUDNESS_STRENGTH", 0.4),
            max_gain_db=_env_float("PROSODY_MAX_GAIN_DB", 3.0),
            onset_cap_ms=_env_float("PROSODY_ONSET_CAP_MS", 250.0),
            emphasis=_env_bool("PROSODY_EMPHASIS", True),
            emphasis_strength=_env_float("PROSODY_EMPHASIS_STRENGTH", 0.3),
            debug=_env_bool("PROSODY_DEBUG", False),
        )


@dataclass
class ProsodyContext:
    """Ngữ cảnh cho cả lần chạy: audio EN đã nạp + mức tham chiếu + cấu hình."""

    en: np.ndarray   # full audio tiếng Anh, mono float32
    sr: int          # sample rate của ``en``
    ref_dbfs: float  # dBFS trung vị các segment (mốc khớp độ to)
    cfg: ProsodyConfig


def _env_bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None or v.strip() == "":
        return default
    return v.strip().lower() not in ("0", "false", "no", "off")


def _env_float(name: str, default: float) -> float:
    v = os.environ.get(name)
    if v is None or v.strip() == "":
        return default
    try:
        return float(v)
    except ValueError:
        return default


# ---------------------------------------------------------------------------
# Nạp / cắt audio
# ---------------------------------------------------------------------------

_EN_CACHE: dict[str, Tuple[np.ndarray, int]] = {}


def _read_wav_mono(path: str) -> Tuple[np.ndarray, int]:
    """Đọc WAV → (mono float32 trong [-1, 1], sr)."""
    data, sr = sf.read(path, dtype="float32", always_2d=False)
    if data.ndim == 2:
        data = data.mean(axis=1)
    return np.ascontiguousarray(data, dtype=np.float32), int(sr)


def load_en_audio(path: str) -> Tuple[np.ndarray, int]:
    """Nạp full audio tiếng Anh, cache theo ``path:mtime`` (đọc 1 lần/lần chạy)."""
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0.0
    key = f"{path}:{mtime}"
    cached = _EN_CACHE.get(key)
    if cached is not None:
        return cached
    data, sr = _read_wav_mono(path)
    _EN_CACHE.clear()  # chỉ giữ file gần nhất, tránh phình bộ nhớ
    _EN_CACHE[key] = (data, sr)
    return data, sr


def slice_segment(en: np.ndarray, sr: int, start_s: float, end_s: float) -> np.ndarray:
    """Cắt một đoạn EN theo thời gian (giây), clamp về biên hợp lệ."""
    n = len(en)
    i0 = int(max(0.0, start_s) * sr)
    i1 = int(max(0.0, end_s) * sr)
    i0 = max(0, min(i0, n))
    i1 = max(0, min(i1, n))
    if i1 <= i0:
        return en[i0:i0]
    return en[i0:i1]


# ---------------------------------------------------------------------------
# Phân tích time-series: bao hình năng lượng, biên giọng nói, độ to
# ---------------------------------------------------------------------------

def energy_envelope(samples: np.ndarray, sr: int,
                    frame_ms: float = FRAME_MS, hop_ms: float = HOP_MS) -> np.ndarray:
    """Bao hình RMS theo khung (đã làm mượt nhẹ). Luôn trả mảng dài >= 1."""
    x = np.asarray(samples, dtype=np.float64)
    n = len(x)
    frame = max(1, int(sr * frame_ms / 1000.0))
    hop = max(1, int(sr * hop_ms / 1000.0))
    if n < frame:
        rms = float(np.sqrt(np.mean(x * x))) if n > 0 else 0.0
        return np.array([rms], dtype=np.float64)

    if sliding_window_view is not None:
        windows = sliding_window_view(x, frame)[::hop]
        env = np.sqrt(np.mean(windows * windows, axis=1))
    else:
        n_frames = 1 + (n - frame) // hop
        env = np.empty(n_frames, dtype=np.float64)
        for k in range(n_frames):
            seg = x[k * hop: k * hop + frame]
            env[k] = np.sqrt(np.mean(seg * seg))

    if len(env) >= 3:
        env = _moving_average(env, 3)
    return env


def _moving_average(x: np.ndarray, win: int) -> np.ndarray:
    """Trung bình trượt edge-correct, O(n) — không hụt biên như convolve zero-pad."""
    n = len(x)
    if win <= 1 or n <= 1:
        return x
    win = min(win, n)
    half = win // 2
    c = np.cumsum(np.insert(np.asarray(x, dtype=np.float64), 0, 0.0))
    idx = np.arange(n)
    lo = np.maximum(0, idx - half)
    hi = np.minimum(n, idx + half + 1)
    sums = c[hi] - c[lo]
    counts = (hi - lo).astype(np.float64)
    return sums / np.maximum(counts, 1.0)


def speech_bounds(samples: np.ndarray, sr: int) -> Tuple[float, float]:
    """(onset_s, offset_s): khung đầu/cuối vượt ngưỡng nền thích nghi."""
    x = np.asarray(samples, dtype=np.float64)
    n = len(x)
    if n == 0:
        return (0.0, 0.0)
    env = energy_envelope(x, sr)
    if len(env) <= 1:
        return (0.0, n / sr)
    med = float(np.median(env))
    peak = float(np.max(env))
    floor = max(med * 0.15, peak * 0.06, EPS)
    idx = np.where(env > floor)[0]
    if idx.size == 0:
        return (0.0, n / sr)
    hop_s = HOP_MS / 1000.0
    onset = float(idx[0]) * hop_s
    offset = min(float(idx[-1] + 1) * hop_s, n / sr)
    return (onset, offset)


def dbfs(x: np.ndarray) -> float:
    """Độ to RMS theo dBFS. Trả SILENCE_DBFS nếu im lặng/rỗng."""
    x = np.asarray(x, dtype=np.float64)
    if x.size == 0:
        return SILENCE_DBFS
    rms = float(np.sqrt(np.mean(x * x)))
    if rms < EPS:
        return SILENCE_DBFS
    return 20.0 * float(np.log10(rms))


def estimate_f0_median(
    samples: np.ndarray, sr: int,
    fmin: float = 70.0, fmax: float = 400.0,
    frame_ms: float = 40.0, hop_ms: float = 20.0,
) -> Optional[float]:
    """Median fundamental frequency (Hz) via per-frame autocorrelation.

    Pure numpy, CPU-cheap — a "lite" pitch tracker for measurement only
    (Naturalness Critic f0_continuity metric, and Phase 2 dynamics analysis).
    Skips near-silent and non-periodic (unvoiced/noise) frames. Returns
    ``None`` when there isn't enough voiced signal to estimate pitch.
    """
    x = np.asarray(samples, dtype=np.float64)
    if x.size == 0:
        return None
    frame_len = max(1, int(sr * frame_ms / 1000.0))
    hop_len = max(1, int(sr * hop_ms / 1000.0))
    min_lag = max(1, int(sr / fmax))
    max_lag = max(min_lag + 1, int(sr / fmin))
    if len(x) <= max_lag:
        return None

    f0s = []
    for start in range(0, len(x) - frame_len + 1, hop_len):
        frame = x[start:start + frame_len]
        if frame.size <= max_lag:
            continue
        frame = frame - frame.mean()
        rms = float(np.sqrt(np.mean(frame * frame)))
        if rms < 1e-4:
            continue  # silence/near-silence — skip (voiced-only estimate)
        ac = np.correlate(frame, frame, mode="full")
        ac = ac[len(ac) // 2:]
        if len(ac) <= max_lag or ac[0] <= 0:
            continue
        window = ac[min_lag:max_lag]
        if window.size == 0:
            continue
        peak_idx = int(np.argmax(window)) + min_lag
        periodicity = ac[peak_idx] / ac[0]
        if periodicity < 0.3:
            continue  # not periodic enough — likely unvoiced/noise
        f0 = sr / peak_idx
        if fmin <= f0 <= fmax:
            f0s.append(f0)

    if not f0s:
        return None
    return float(np.median(f0s))


def spectral_profile_vector(samples: np.ndarray, sr: int, n_bands: int = 13) -> Optional[np.ndarray]:
    """Cheap timbre fingerprint: log-energy across ``n_bands`` mel-spaced bands.

    Pure numpy FFT — not a true MFCC (no DCT decorrelation step), but captures
    spectral shape well enough to flag a different speaker/timbre for the
    voice-consistency naturalness metric.
    """
    x = np.asarray(samples, dtype=np.float64)
    if x.size < 256:
        return None
    windowed = x * np.hanning(len(x))
    spec = np.abs(np.fft.rfft(windowed))
    freqs = np.fft.rfftfreq(len(x), d=1.0 / sr)

    fmax = min(8000.0, sr / 2.0 - 1.0)
    fmin = 50.0
    if fmax <= fmin:
        return None

    def _hz_to_mel(f: float) -> float:
        return 2595.0 * np.log10(1.0 + f / 700.0)

    def _mel_to_hz(m: float) -> float:
        return 700.0 * (10.0 ** (m / 2595.0) - 1.0)

    mel_edges = np.linspace(_hz_to_mel(fmin), _hz_to_mel(fmax), n_bands + 2)
    hz_edges = _mel_to_hz(mel_edges)

    bands = np.zeros(n_bands, dtype=np.float64)
    for i in range(n_bands):
        lo, hi = hz_edges[i], hz_edges[i + 2]
        mask = (freqs >= lo) & (freqs < hi)
        bands[i] = float(np.sum(spec[mask] ** 2)) if np.any(mask) else 0.0

    return np.log(bands + 1e-8)


def _peak_limit(x: np.ndarray, ceil: float = PEAK_LIMIT) -> np.ndarray:
    """Chống clip: dọn NaN/Inf rồi scale xuống nếu đỉnh vượt ``ceil``."""
    x = np.nan_to_num(x, nan=0.0, posinf=0.0, neginf=0.0)
    if x.size == 0:
        return x
    peak = float(np.max(np.abs(x)))
    if peak > ceil and peak > EPS:
        x = x * (ceil / peak)
    return x


# ---------------------------------------------------------------------------
# Áp prosody lên file VI (ghi đè tại chỗ)
# ---------------------------------------------------------------------------

def transfer_energy_envelope(vi_wav_path: str, en_envelope: np.ndarray, strength: float) -> None:
    """Định hình động lực nội-câu của VI theo bao hình năng lượng EN.

    Chuẩn hoá **unit-mean** nên chỉ reshape biên độ (to/nhỏ theo nhịp nhấn nhá),
    KHÔNG đổi mức tổng (mức tổng để ``match_loudness`` lo). Ghi đè tại chỗ.
    """
    if strength <= 0.0:
        return
    try:
        vi, sr_vi = _read_wav_mono(vi_wav_path)
    except Exception:
        return
    n = len(vi)
    if n == 0:
        return

    g = np.asarray(en_envelope, dtype=np.float64)
    if g.size == 0:
        return
    mean = float(g.mean())
    if mean < EPS:
        return  # EN gần như im lặng → không định hình
    g = g / mean
    if g.size == 1:
        return  # phẳng → no-op

    # Làm mượt ở độ phân giải bao hình (rẻ) rồi mới nội suy lên độ phân giải mẫu.
    sm = max(1, int(round(SMOOTH_MS / HOP_MS)))
    if sm > 1 and g.size >= 3:
        g = _moving_average(g, sm)
    g = np.clip(g, GAIN_FLOOR, GAIN_CEIL)

    src_x = np.linspace(0.0, 1.0, num=g.size)
    dst_x = np.linspace(0.0, 1.0, num=n)
    g_up = np.interp(dst_x, src_x, g)

    g_final = (1.0 - strength) + strength * g_up
    out = _peak_limit(vi.astype(np.float64) * g_final)
    try:
        sf.write(vi_wav_path, out.astype(np.float32), sr_vi, subtype="PCM_16")
    except Exception:
        pass


def apply_emphasis_peaks(vi_wav_path: str, en_slice: np.ndarray, sr: int, strength: float) -> None:
    """Boost cục bộ Gaussian tại đỉnh năng lượng EN → vị trí tương đối trong VI.

    Không nhấn đúng từng từ (VieNeu không có emphasis API, dịch đảo trật tự),
    nhưng làm giọng bớt đều đều bằng cách boost ~1–3 đỉnh nổi bật của câu.
    Fail-open: lỗi thì để nguyên WAV.
    """
    if strength <= 0.0 or en_slice.size == 0:
        return
    try:
        env = energy_envelope(en_slice, sr)
        if env.size < 3:
            return
        mean_e = float(env.mean())
        if mean_e < EPS:
            return
        env_norm = env / mean_e

        std_e = float(env_norm.std())
        threshold = 1.0 + max(0.4, std_e * 0.75)

        above = env_norm > threshold
        n_env = len(env_norm)
        local_max = np.zeros(n_env, dtype=bool)
        local_max[1:-1] = (
            above[1:-1]
            & (env_norm[1:-1] > env_norm[:-2])
            & (env_norm[1:-1] > env_norm[2:])
        )

        peak_indices = np.where(local_max)[0]
        if len(peak_indices) == 0:
            return

        if len(peak_indices) > 3:
            heights = env_norm[peak_indices]
            top3 = np.argsort(heights)[-3:]
            peak_indices = peak_indices[top3]

        vi, sr_vi = _read_wav_mono(vi_wav_path)
        n_vi = len(vi)
        if n_vi == 0:
            return

        max_gain_linear = 10.0 ** (MAX_EMPHASIS_DB * strength / 20.0)
        bump_sigma = 0.22 * sr_vi  # ~220 ms sigma

        gain = np.ones(n_vi, dtype=np.float64)
        for idx in peak_indices:
            p = float(idx) / float(n_env - 1)
            bump_amp = min(max_gain_linear - 1.0, (float(env_norm[idx]) - 1.0) * strength)
            if bump_amp <= 0.0:
                continue
            center = int(p * (n_vi - 1))
            t = np.arange(n_vi, dtype=np.float64) - center
            gain += bump_amp * np.exp(-0.5 * (t / bump_sigma) ** 2)

        out = _peak_limit(vi.astype(np.float64) * gain)
        sf.write(vi_wav_path, out.astype(np.float32), sr_vi, subtype="PCM_16")
    except Exception as e:
        print(f"[WARN] emphasis_peaks: {e}", flush=True)


def match_loudness(vi_wav_path: str, en_segment_dbfs: float, ref_dbfs: float,
                   strength: float, max_gain_db: float) -> float:
    """Khớp độ to **tương đối**: câu EN to/nhỏ hơn mốc → VI to/nhỏ theo (có kẹp).

    Trả về gain (dB) đã áp; 0.0 nếu bỏ qua.
    """
    if en_segment_dbfs <= SILENCE_DBFS:
        return 0.0
    rel_db = en_segment_dbfs - ref_dbfs
    gain_db = float(np.clip(rel_db * strength, -max_gain_db, max_gain_db))
    if abs(gain_db) < 1e-3:
        return 0.0
    try:
        vi, sr_vi = _read_wav_mono(vi_wav_path)
    except Exception:
        return 0.0
    if len(vi) == 0:
        return 0.0
    factor = 10.0 ** (gain_db / 20.0)
    out = _peak_limit(vi.astype(np.float64) * factor)
    try:
        sf.write(vi_wav_path, out.astype(np.float32), sr_vi, subtype="PCM_16")
    except Exception:
        return 0.0
    return gain_db


def _env_corr(vi_wav_path: str, en_slice: np.ndarray, sr_en: int) -> float:
    """Tương quan Pearson giữa bao hình EN và VI (sau transfer) — chỉ để debug."""
    try:
        vi, sr_vi = _read_wav_mono(vi_wav_path)
    except Exception:
        return float("nan")
    if len(vi) == 0 or en_slice.size == 0:
        return float("nan")
    en_env = energy_envelope(en_slice, sr_en)
    vi_env = energy_envelope(vi, sr_vi)
    if len(en_env) < 3 or len(vi_env) < 3:
        return float("nan")
    L = max(len(en_env), len(vi_env))
    a = np.interp(np.linspace(0, 1, L), np.linspace(0, 1, len(en_env)), en_env)
    b = np.interp(np.linspace(0, 1, L), np.linspace(0, 1, len(vi_env)), vi_env)
    a = a - a.mean()
    b = b - b.mean()
    denom = float(np.sqrt(np.sum(a * a)) * np.sqrt(np.sum(b * b)))
    if denom < EPS:
        return float("nan")
    return float(np.sum(a * b) / denom)


# ---------------------------------------------------------------------------
# Điều phối
# ---------------------------------------------------------------------------

def build_context(en_path: str, segments: list, cfg: Optional[ProsodyConfig] = None) -> Optional[ProsodyContext]:
    """Dựng ngữ cảnh prosody cho cả lần chạy. Trả None nếu tắt hoặc đọc lỗi."""
    if cfg is None:
        cfg = ProsodyConfig.from_env()
    if not cfg.enabled or not (cfg.do_energy or cfg.do_loudness or cfg.align_onset):
        return None
    try:
        en, sr = load_en_audio(en_path)
    except Exception as e:
        print(f"[WARN] prosody: không đọc được audio EN ({e}); bỏ qua khớp prosody.", flush=True)
        return None
    if en.size == 0:
        return None

    vals: list[float] = []
    for seg in segments:
        try:
            sl = slice_segment(en, sr, float(seg["start"]), float(seg["end"]))
        except Exception:
            continue
        d = dbfs(sl)
        if d > SILENCE_DBFS:
            vals.append(d)
    ref = float(np.median(vals)) if vals else SILENCE_DBFS
    return ProsodyContext(en=en, sr=sr, ref_dbfs=ref, cfg=cfg)


def _intensity_scale(voice_directive) -> float:
    """Map a directive's ``intensity`` (0..1) to a prosody-strength multiplier.

    Deliberately asymmetric around the configured base strength: calm cues
    (intensity 0) get toned DOWN to 50% of the tuned default; climactic cues
    (intensity 1) reach the FULL tuned default, never beyond it. This keeps
    the loud/emphatic end within the already-validated safe ceiling (no risk
    of new clipping/tone damage) while still making calm passages read
    noticeably gentler — the audible "climax vs calm" difference.
    """
    intensity = float(np.clip(getattr(voice_directive, "intensity", 0.5), 0.0, 1.0))
    return 0.5 + 0.5 * intensity


def precompute_segment_gains(ctx: ProsodyContext, segments: list[dict], performance_plan=None):
    """Precompute and smooth/clamp loudness gains for all segments.

    This avoids out-of-order concurrency issues in parallel workers.
    """
    if not ctx or not ctx.cfg.do_loudness:
        return

    gains = []
    for i, seg in enumerate(segments):
        try:
            en_slice = slice_segment(ctx.en, ctx.sr, float(seg["start"]), float(seg["end"]))
        except Exception:
            gains.append(0.0)
            continue
        if en_slice.size == 0:
            gains.append(0.0)
            continue

        en_seg_dbfs = dbfs(en_slice)
        if en_seg_dbfs <= SILENCE_DBFS:
            gains.append(0.0)
            continue

        directive = performance_plan.directive_for(i) if performance_plan else None
        scale = _intensity_scale(directive) if directive is not None else 1.0

        rel_db = en_seg_dbfs - ctx.ref_dbfs
        gain_db = float(np.clip(rel_db * ctx.cfg.loud_strength, -ctx.cfg.max_gain_db * scale, ctx.cfg.max_gain_db * scale))
        gains.append(gain_db)

    from app.dub_helpers import is_cinematic_quality_enabled
    if is_cinematic_quality_enabled():
        clamped_gains = []
        running_avg = 0.0
        alpha = 0.3
        for i, g in enumerate(gains):
            if i == 0:
                clamped_gains.append(g)
                running_avg = g
            else:
                g_clamped = float(np.clip(g, running_avg - 2.0, running_avg + 2.0))
                clamped_gains.append(g_clamped)
                running_avg = alpha * g_clamped + (1 - alpha) * running_avg
        gains = clamped_gains

    ctx.segment_gains = {i: g for i, g in enumerate(gains)}


def apply_segment_prosody(
    vi_wav_path: str, segment: dict, ctx: ProsodyContext, voice_directive=None,
) -> float:
    """Áp khớp cường độ + độ to lên file VI (ghi đè). Trả ``en_onset_ms`` (>= 0).

    When *voice_directive* is given (single-voice dynamics or drama casting),
    ``energy_strength``/``emphasis_strength``/``max_gain_db`` are scaled by its
    ``intensity`` (see ``_intensity_scale``) — the SAME voice reads calmer or
    more emphatic without ever changing ``voice_name``/pitch.
    """
    cfg = ctx.cfg
    try:
        en_slice = slice_segment(ctx.en, ctx.sr, float(segment["start"]), float(segment["end"]))
    except Exception:
        return 0.0
    if en_slice.size == 0:
        return 0.0

    en_seg_dbfs = dbfs(en_slice)

    energy_strength = cfg.energy_strength
    emphasis_strength = cfg.emphasis_strength
    max_gain_db = cfg.max_gain_db
    if voice_directive is not None:
        scale = _intensity_scale(voice_directive)
        energy_strength = cfg.energy_strength * scale
        emphasis_strength = cfg.emphasis_strength * scale
        max_gain_db = cfg.max_gain_db * scale

    if cfg.do_energy:
        try:
            env = energy_envelope(en_slice, ctx.sr)
            transfer_energy_envelope(vi_wav_path, env, energy_strength)
        except Exception as e:
            print(f"[WARN] prosody energy: {e}", flush=True)

    if cfg.emphasis and emphasis_strength > 0.0:
        try:
            apply_emphasis_peaks(vi_wav_path, en_slice, ctx.sr, emphasis_strength)
        except Exception as e:
            print(f"[WARN] prosody emphasis: {e}", flush=True)

    loud_gain = 0.0
    if cfg.do_loudness:
        try:
            segment_gains = getattr(ctx, "segment_gains", None)
            segment_idx = segment.get("idx")
            if segment_gains is not None and segment_idx is not None and segment_idx in segment_gains:
                gain_db = segment_gains[segment_idx]
                if abs(gain_db) >= 1e-3:
                    try:
                        vi, sr_vi = _read_wav_mono(vi_wav_path)
                        if len(vi) > 0:
                            factor = 10.0 ** (gain_db / 20.0)
                            out = _peak_limit(vi.astype(np.float64) * factor)
                            sf.write(vi_wav_path, out.astype(np.float32), sr_vi, subtype="PCM_16")
                            loud_gain = gain_db
                    except Exception as e:
                        print(f"[WARN] prosody loudness precomputed application: {e}", flush=True)
            else:
                loud_gain = match_loudness(
                    vi_wav_path, en_seg_dbfs, ctx.ref_dbfs, cfg.loud_strength, max_gain_db
                )
        except Exception as e:
            print(f"[WARN] prosody loudness: {e}", flush=True)

    onset_ms = 0.0
    if cfg.align_onset:
        try:
            onset_s, _ = speech_bounds(en_slice, ctx.sr)
            onset_ms = max(0.0, min(onset_s * 1000.0, cfg.onset_cap_ms))
        except Exception:
            onset_ms = 0.0

    if cfg.debug:
        try:
            corr = _env_corr(vi_wav_path, en_slice, ctx.sr) if cfg.do_energy else float("nan")
            print(
                f"[PROSODY] t={float(segment.get('start', 0.0)):6.2f}s "
                f"en_dbfs={en_seg_dbfs:6.1f} rel={en_seg_dbfs - ctx.ref_dbfs:+5.1f} "
                f"loud={loud_gain:+5.1f}dB env_corr={corr:5.2f} onset={onset_ms:4.0f}ms",
                flush=True,
            )
        except Exception:
            pass

    return onset_ms


def _stretch_then_prosody(wav_path: str, orig_dur_ms: int, ffmpeg_exe: str,
                          max_tempo: float, sr: int,
                          segment: dict, ctx: Optional["ProsodyContext"],
                          voice_directive=None, active_subprocesses: Optional[list] = None):
    """check_and_stretch → (nếu có ctx) áp prosody.

    Trả ``(path, dur, onset_ms, required_tempo, applied_tempo)`` hoặc None.
    Hai giá trị tempo cuối là tín hiệu "khớp slot" để vòng lặp fit theo dõi.

    Chạy đồng bộ trong executor của caller (numpy thuần, không block event loop).
    """
    from app.dub_helpers import check_and_stretch  # lazy: tránh import vòng

    res = check_and_stretch(
        wav_path, orig_dur_ms, ffmpeg_exe, max_tempo, sr, voice_directive,
        active_subprocesses=active_subprocesses,
    )
    if res is None:
        return None
    path, dur, required_tempo, applied_tempo = res
    onset_ms = 0.0
    if ctx is not None:
        try:
            onset_ms = apply_segment_prosody(path, segment, ctx, voice_directive)
        except Exception as e:
            print(f"[WARN] prosody bỏ qua segment: {e}", flush=True)
    return (path, dur, onset_ms, required_tempo, applied_tempo)
