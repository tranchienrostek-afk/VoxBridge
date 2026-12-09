"""Giám sát hiệu năng lồng tiếng: CPU/RAM hệ thống + tốc độ TTS của từng job.

Tốc độ đo bằng "×thời gian thực" = số giây VIDEO đã lồng tiếng xong trên mỗi
giây đồng hồ (1.0× = lồng 1 phút video mất 1 phút). ETA tính từ số giây video
còn lại chia tốc độ GẦN ĐÂY — không ngoại suy từ % tiến độ, vì % đó gồm cả
thời gian chờ dán bản dịch (ETA cũ báo "4-5 phút" khi thực tế còn ~25 phút).

Lấy mẫu CPU/RAM chạy trên một thread nền riêng: event loop của server bị TTS
làm trễ hàng giây, sampler đặt trên loop sẽ lấy mẫu lệch đúng lúc cần nhất.
Job hiện tại được nhận diện qua ContextVar (đặt ở đầu run_job /
run_live_sync_job), nên synthesize_tts_parallel không phải nhận thêm tham số.
"""
from __future__ import annotations

import contextvars
import math
import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

CURRENT_JOB: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "perf_monitor_job_id", default=None
)

SAMPLE_INTERVAL_S = 2.0
SAMPLE_HISTORY = 1800            # 1h ở 2s/mẫu
RECENT_WINDOW_S = 120.0          # cửa sổ tốc độ "gần đây" cho ETA/cảnh báo
SERIES_BUCKET_S = 30.0
MIN_PARTIAL_BUCKET_S = 10.0
MIN_EVENTS_FOR_ETA = 3

SLOW_SPEED_X = 1.0               # chậm hơn thời gian thực
STALL_S = 90.0                   # không câu nào xong trong khoảng này
SLOWDOWN_RATIO = 0.6             # tốc độ gần đây < 60% tốc độ đầu phiên
BASELINE_S = 120.0
RAM_FREE_WARN_GB = 3.0           # dưới mức này code tự giảm số luồng TTS
RAM_FREE_DANGER_GB = 1.5         # gần mức từng gây WinError 1455
CPU_SATURATED_PCT = 95.0
CPU_IDLE_PCT = 50.0
CPU_WINDOW_S = 60.0
LOOP_LAG_WARN_MS = 3000.0


@dataclass(frozen=True)
class CueEvent:
    t: float          # time.time() lúc câu xong
    audio_s: float    # độ dài câu trên dòng thời gian video


@dataclass
class JobTts:
    started: float
    total_cues: int
    total_audio_s: float
    events: list = field(default_factory=list)
    finished: Optional[float] = None


@dataclass(frozen=True)
class SystemSample:
    t: float
    cpu_pct: float
    ram_pct: float
    ram_free_gb: float
    ram_total_gb: float
    proc_rss_gb: float


# ------------------------------------------------------------------ pure math

def _audio_done(state: JobTts) -> float:
    return sum(e.audio_s for e in state.events)


def recent_speed_x(state: JobTts, now: float, window_s: float = RECENT_WINDOW_S) -> Optional[float]:
    """Giây video lồng xong / giây đồng hồ trong `window_s` gần nhất."""
    end = state.finished if state.finished is not None else now
    span = min(window_s, end - state.started)
    if span <= 0:
        return None
    cutoff = end - window_s
    audio = sum(e.audio_s for e in state.events if e.t > cutoff)
    return audio / span


def average_speed_x(state: JobTts, now: float) -> Optional[float]:
    end = state.finished if state.finished is not None else now
    span = end - state.started
    if span <= 0 or not state.events:
        return None
    return _audio_done(state) / span


def estimate_eta_s(state: JobTts, now: float) -> Optional[float]:
    """Giây còn lại tới khi TTS xong, theo tốc độ gần đây."""
    if state.finished is not None:
        return 0
    if len(state.events) < MIN_EVENTS_FOR_ETA:
        return None
    if len(state.events) >= state.total_cues:
        return 0
    speed = recent_speed_x(state, now)
    if not speed:
        speed = average_speed_x(state, now)
    if not speed:
        return None
    remaining_audio = max(0.0, state.total_audio_s - _audio_done(state))
    if state.total_audio_s <= 0:
        # Không có độ dài câu -> quy về số câu.
        cue_rate = len(state.events) / max(1e-6, now - state.started)
        return (state.total_cues - len(state.events)) / cue_rate
    return remaining_audio / speed


def speed_series(state: JobTts, now: float, bucket_s: float = SERIES_BUCKET_S) -> list:
    """Chuỗi đồ thị: mỗi điểm là tốc độ trong một khoảng `bucket_s`."""
    end = state.finished if state.finished is not None else now
    elapsed = end - state.started
    if elapsed <= 0:
        return []
    n_full = int(elapsed // bucket_s)
    tail = elapsed - n_full * bucket_s
    n = n_full + (1 if tail >= MIN_PARTIAL_BUCKET_S else 0)
    audio = [0.0] * n
    cues = [0] * n
    for e in state.events:
        k = max(0, math.ceil((e.t - state.started) / bucket_s) - 1)
        if k < n:
            audio[k] += e.audio_s
            cues[k] += 1
    out = []
    for k in range(n):
        width = bucket_s if k < n_full else tail
        out.append({
            "t": k * bucket_s + width,
            "speed_x": audio[k] / width,
            "cues_per_min": cues[k] * 60.0 / width,
        })
    return out


def _avg_cpu(samples: list, now: float, window_s: float) -> Optional[float]:
    vals = [s.cpu_pct for s in samples if s.t > now - window_s]
    return sum(vals) / len(vals) if vals else None


def _fmt_x(v: float) -> str:
    return f"{v:.2f}".replace(".", ",") + "×"


def evaluate_warnings(
    state: Optional[JobTts],
    samples: list,
    now: float,
    concurrent_tts_jobs: int = 1,
    loop_lag_ms: float = 0.0,
) -> list:
    """Danh sách cảnh báo {level: info|warn|danger, code, message}."""
    out: list = []
    running = state is not None and state.finished is None

    if running:
        elapsed = now - state.started
        last = state.events[-1].t if state.events else state.started
        idle = now - last
        if idle > STALL_S:
            out.append({
                "level": "danger", "code": "stall",
                "message": f"Không có câu nào xong trong {int(idle)} giây — TTS có thể đang treo.",
            })
        speed = recent_speed_x(state, now)
        if speed is not None and len(state.events) >= MIN_EVENTS_FOR_ETA and elapsed >= 30 and speed < SLOW_SPEED_X:
            if speed > 0:
                per_min = f"{1.0 / speed:.1f}".replace(".", ",")
                message = (
                    f"Đang chậm hơn thời gian thực: {_fmt_x(speed)} — "
                    f"1 phút video cần ~{per_min} phút lồng tiếng."
                )
            else:
                message = "Tốc độ lồng tiếng đang bằng 0."
            out.append({"level": "warn", "code": "slow", "message": message})
        if elapsed >= 2 * BASELINE_S:
            base_state = JobTts(state.started, state.total_cues, state.total_audio_s,
                                [e for e in state.events if e.t <= state.started + BASELINE_S])
            baseline = recent_speed_x(base_state, state.started + BASELINE_S, BASELINE_S)
            if baseline and speed is not None and speed < SLOWDOWN_RATIO * baseline:
                drop = int(round(100 * (1 - speed / baseline)))
                out.append({
                    "level": "warn", "code": "slowdown",
                    "message": f"Tốc độ giảm {drop}% so với đầu phiên ({_fmt_x(baseline)} → {_fmt_x(speed)}).",
                })
        if concurrent_tts_jobs > 1:
            out.append({
                "level": "warn", "code": "concurrent",
                "message": f"{concurrent_tts_jobs} job đang TTS cùng lúc — chia nhau CPU, mỗi job chậm đi.",
            })

    latest = samples[-1] if samples else None
    if latest is not None:
        if latest.ram_free_gb < RAM_FREE_DANGER_GB:
            out.append({
                "level": "danger", "code": "ram",
                "message": f"RAM trống chỉ còn {latest.ram_free_gb:.1f} GB — nguy cơ lỗi hết bộ nhớ, nên đóng bớt ứng dụng.",
            })
        elif latest.ram_free_gb < RAM_FREE_WARN_GB:
            out.append({
                "level": "warn", "code": "ram",
                "message": f"RAM trống {latest.ram_free_gb:.1f} GB — dưới 3 GB máy chủ tự giảm số luồng TTS.",
            })
    if running:
        cpu = _avg_cpu(samples, now, CPU_WINDOW_S)
        if cpu is not None and cpu >= CPU_SATURATED_PCT:
            out.append({
                "level": "info", "code": "cpu_saturated",
                "message": f"CPU đã bão hòa ({cpu:.0f}%) — thêm luồng TTS sẽ không nhanh hơn.",
            })
        elif cpu is not None and cpu < CPU_IDLE_PCT:
            out.append({
                "level": "info", "code": "cpu_idle",
                "message": f"CPU còn dư ({cpu:.0f}%) — có thể tăng số luồng TTS trong Cài đặt.",
            })
    if loop_lag_ms >= LOOP_LAG_WARN_MS:
        out.append({
            "level": "warn", "code": "loop_lag",
            "message": f"Máy chủ phản hồi trễ {loop_lag_ms / 1000:.1f}s — giao diện/extension cập nhật chậm.",
        })
    return out


# ------------------------------------------------------------------ tracker

class PerfTracker:
    """Sổ ghi tiến độ TTS theo job (thread-safe, giữ tối đa `max_jobs`)."""

    def __init__(self, max_jobs: int = 20) -> None:
        self._jobs: dict[str, JobTts] = {}
        self._lock = threading.Lock()
        self._max_jobs = max_jobs

    def tts_started(self, job_id: str, cue_durations_s: list) -> None:
        durations = [max(0.0, float(d)) for d in cue_durations_s]
        with self._lock:
            self._jobs[job_id] = JobTts(time.time(), len(durations), sum(durations))
            self._evict()

    def cue_done(self, job_id: str, audio_s: float) -> None:
        with self._lock:
            state = self._jobs.get(job_id)
            if state is not None and state.finished is None:
                state.events.append(CueEvent(time.time(), max(0.0, float(audio_s))))

    def tts_finished(self, job_id: str) -> None:
        with self._lock:
            state = self._jobs.get(job_id)
            if state is not None and state.finished is None:
                state.finished = time.time()

    # Biến thể đọc job từ ContextVar — no-op khi không chạy trong một job.
    def note_tts_started(self, cue_durations_s: list) -> None:
        job_id = CURRENT_JOB.get()
        if job_id:
            self.tts_started(job_id, cue_durations_s)

    def note_cue_done(self, audio_s: float) -> None:
        job_id = CURRENT_JOB.get()
        if job_id:
            self.cue_done(job_id, audio_s)

    def note_tts_finished(self) -> None:
        job_id = CURRENT_JOB.get()
        if job_id:
            self.tts_finished(job_id)

    def known_jobs(self) -> list:
        with self._lock:
            return list(self._jobs)

    def active_tts_jobs(self) -> int:
        with self._lock:
            return sum(1 for s in self._jobs.values() if s.finished is None)

    def _evict(self) -> None:
        while len(self._jobs) > self._max_jobs:
            done = [(s.finished, k) for k, s in self._jobs.items() if s.finished is not None]
            victim = min(done)[1] if done else min(self._jobs.items(), key=lambda kv: kv[1].started)[0]
            del self._jobs[victim]

    def _copy(self, job_id: str) -> Optional[JobTts]:
        with self._lock:
            s = self._jobs.get(job_id)
            if s is None:
                return None
            return JobTts(s.started, s.total_cues, s.total_audio_s, list(s.events), s.finished)

    def job_eta_s(self, job_id: str) -> Optional[float]:
        state = self._copy(job_id)
        return None if state is None else estimate_eta_s(state, time.time())

    def job_snapshot(
        self,
        job_id: str,
        now: Optional[float] = None,
        samples: Optional[list] = None,
        loop_lag_ms: float = 0.0,
    ) -> dict:
        now = time.time() if now is None else now
        state = self._copy(job_id)
        samples = samples or []
        tts = None
        phase = "waiting"
        if state is not None:
            phase = "done" if state.finished is not None else "tts"
            eta = estimate_eta_s(state, now)
            end = state.finished if state.finished is not None else now
            tts = {
                "started_at": state.started,
                "finished_at": state.finished,
                "elapsed_s": end - state.started,
                "done": len(state.events),
                "total": state.total_cues,
                "audio_done_s": _audio_done(state),
                "audio_total_s": state.total_audio_s,
                "speed_x_recent": recent_speed_x(state, now),
                "speed_x_avg": average_speed_x(state, now),
                "eta_s": eta,
                "eta_at": (now + eta) if eta is not None else None,
                "series": speed_series(state, now),
            }
        return {
            "job_id": job_id,
            "phase": phase,
            "tts": tts,
            "warnings": evaluate_warnings(
                state, samples, now,
                concurrent_tts_jobs=self.active_tts_jobs(),
                loop_lag_ms=loop_lag_ms,
            ),
        }


# ------------------------------------------------------------------ sampler

class SystemSampler:
    """Lấy mẫu CPU/RAM trên thread nền (không phụ thuộc event loop)."""

    def __init__(self, interval_s: float = SAMPLE_INTERVAL_S, history: int = SAMPLE_HISTORY) -> None:
        self._interval = interval_s
        self._samples: deque = deque(maxlen=history)
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self.after_sample = None  # callable() chạy trên thread này sau mỗi mẫu

    def start(self) -> bool:
        try:
            import psutil  # noqa: F401
        except ImportError:
            print("[WARN] perf_monitor: thiếu psutil — không giám sát được CPU/RAM.", flush=True)
            return False
        if self._thread and self._thread.is_alive():
            return True
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="perf-sampler", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        import psutil

        proc = psutil.Process(os.getpid())
        psutil.cpu_percent(interval=None)  # mồi: lần gọi đầu luôn trả 0
        while not self._stop.wait(self._interval):
            try:
                vm = psutil.virtual_memory()
                sample = SystemSample(
                    t=time.time(),
                    cpu_pct=psutil.cpu_percent(interval=None),
                    ram_pct=vm.percent,
                    ram_free_gb=vm.available / 1024 ** 3,
                    ram_total_gb=vm.total / 1024 ** 3,
                    proc_rss_gb=proc.memory_info().rss / 1024 ** 3,
                )
            except Exception as exc:  # psutil lỗi tạm thời — bỏ mẫu, không chết thread
                print(f"[WARN] perf_monitor: lấy mẫu lỗi: {exc}", flush=True)
                continue
            with self._lock:
                self._samples.append(sample)
            if self.after_sample is not None:
                try:
                    self.after_sample()
                except Exception as exc:
                    print(f"[WARN] perf_monitor: ghi file số đo lỗi: {exc}", flush=True)

    def samples(self, since: Optional[float] = None) -> list:
        with self._lock:
            data = list(self._samples)
        if since is not None:
            data = [s for s in data if s.t >= since]
        return data


def downsample(samples: list, max_points: int = 300) -> list:
    """Giảm số điểm gửi xuống trình duyệt, giữ đều theo thời gian."""
    if len(samples) <= max_points:
        return list(samples)
    step = len(samples) / max_points
    return [samples[int(i * step)] for i in range(max_points - 1)] + [samples[-1]]


tracker = PerfTracker()
sampler = SystemSampler()


def build_perf_payload(job_id: Optional[str], loop_lag_ms: float = 0.0, history_s: float = 900.0) -> dict:
    """Payload cho GET /api/jobs/{id}/perf: job + chuỗi CPU/RAM + cảnh báo."""
    now = time.time()
    all_samples = sampler.samples()
    snap = tracker.job_snapshot(job_id or "", now=now, samples=all_samples, loop_lag_ms=loop_lag_ms)
    since = now - history_s
    if snap["tts"]:
        since = min(since, snap["tts"]["started_at"] - 60.0)
    window = downsample([s for s in all_samples if s.t >= since])
    latest = all_samples[-1] if all_samples else None
    snap["system"] = {
        "available": latest is not None,
        "cpu_count": os.cpu_count(),
        "latest": None if latest is None else {
            "cpu_pct": latest.cpu_pct,
            "ram_pct": latest.ram_pct,
            "ram_free_gb": latest.ram_free_gb,
            "ram_total_gb": latest.ram_total_gb,
            "proc_rss_gb": latest.proc_rss_gb,
        },
        "series": [
            {"t": s.t, "cpu_pct": s.cpu_pct, "ram_pct": s.ram_pct} for s in window
        ],
        "loop_lag_ms": loop_lag_ms,
    }
    snap["now"] = now
    return snap


# ------------------------------------------------------------------ publishing
# Khi TTS chạy, event loop của server trễ nhiều giây (đo: 4,3s) nên GET /perf
# trên cổng chính quá hạn liên tục và panel đứng ở số cũ. Thread lấy mẫu ghi
# snapshot ra output/perf/<job>.json mỗi 2s; delivery sidecar (tiến trình
# riêng, không bị TTS chiếm) phục vụ file đó.

PUBLISH_KEEP_FINISHED_S = 120.0
_JOB_ID_SAFE = __import__("re").compile(r"^[A-Za-z0-9_-]{1,64}$")


def perf_file_path(output_dir: str, job_id: str) -> Optional[str]:
    if not _JOB_ID_SAFE.match(job_id or ""):
        return None
    return os.path.join(output_dir, "perf", f"{job_id}.json")


def publish_snapshots(output_dir: str, loop_lag_ms_getter=lambda: 0.0) -> int:
    """Ghi snapshot của các job đang TTS (hoặc vừa xong) ra file. Trả số file."""
    import json

    now = time.time()
    written = 0
    for job_id in tracker.known_jobs():
        state = tracker._copy(job_id)
        if state is None or (state.finished is not None and now - state.finished > PUBLISH_KEEP_FINISHED_S):
            continue
        path = perf_file_path(output_dir, job_id)
        if path is None:
            continue
        payload = build_perf_payload(job_id, loop_lag_ms=float(loop_lag_ms_getter() or 0.0))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.{threading.get_ident()}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
        os.replace(tmp, path)
        written += 1
    return written


def start(output_dir: str, loop_lag_ms_getter=lambda: 0.0) -> bool:
    sampler.after_sample = lambda: publish_snapshots(output_dir, loop_lag_ms_getter)
    return sampler.start()
