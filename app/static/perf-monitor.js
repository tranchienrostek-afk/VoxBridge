/*
 * Panel "📊 Giám sát hiệu năng" trong màn Đang xử lý: CPU/RAM, tốc độ lồng
 * tiếng (×thời gian thực) theo thời gian, giờ xong dự kiến, cảnh báo.
 * Dữ liệu từ GET /api/jobs/{id}/perf (app/perf_monitor.py), poll mỗi 3s.
 *
 * UMD như platforms.js: phần tính toán/định dạng là hàm thuần để
 * `node --test tests/static_js/perf_monitor.test.js` require() được; phần DOM
 * chỉ chạy trên trình duyệt (window.VDPerfMonitor).
 */
(function initVDPerfMonitor(root, factory) {
    const api = factory();
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    }
    root.VDPerfMonitor = api;
})(typeof globalThis !== 'undefined' ? globalThis : window, function factory() {
    const POLL_MS = 3000;
    const FETCH_TIMEOUT_MS = 20000;
    const SIDECAR_BASE = 'http://127.0.0.1:8898';
    const SIDECAR_TIMEOUT_MS = 3000;
    const SYSTEM_WINDOW_S = 600;

    const comma = (s) => String(s).replace('.', ',');

    function formatSpeedX(v) {
        if (v === null || v === undefined || !Number.isFinite(v)) return '—';
        return `${comma(v.toFixed(2))}×`;
    }

    function formatGb(v) {
        return `${comma(Number(v || 0).toFixed(1))} GB`;
    }

    function formatRemaining(sec) {
        if (sec === null || sec === undefined || !Number.isFinite(sec)) return 'đang ước tính…';
        if (sec <= 0) return 'sắp xong';
        if (sec < 60) return 'còn < 1 phút';
        const totalMin = Math.ceil(sec / 60);
        if (totalMin < 60) return `còn ~${totalMin} phút`;
        const h = Math.floor(totalMin / 60);
        const m = totalMin % 60;
        return m ? `còn ~${h} giờ ${m} phút` : `còn ~${h} giờ`;
    }

    function formatClock(epochSec) {
        if (!epochSec) return '—';
        const d = new Date(epochSec * 1000);
        return d.toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' });
    }

    function formatVideoTime(sec) {
        const s = Math.max(0, Math.round(sec || 0));
        const h = Math.floor(s / 3600);
        const m = Math.floor((s % 3600) / 60);
        const r = String(s % 60).padStart(2, '0');
        return h ? `${h}:${String(m).padStart(2, '0')}:${r}` : `${m}:${r}`;
    }

    function speedLevel(v) {
        if (v === null || v === undefined || !Number.isFinite(v)) return 'muted';
        if (v >= 1) return 'ok';
        if (v >= 0.6) return 'warn';
        return 'danger';
    }

    function usageLevel(pct) {
        if (pct >= 90) return 'danger';
        if (pct >= 75) return 'warn';
        return 'ok';
    }

    // Trục x = giây kể từ lúc TTS bắt đầu (hoặc cửa sổ gần nhất khi chưa TTS).
    function buildChartModel(perf, opts) {
        const windowS = (opts && opts.windowS) || SYSTEM_WINDOW_S;
        const now = perf.now;
        const tts = perf.tts;
        const sys = (perf.system && perf.system.series) || [];
        let origin;
        let xMax;
        let speed = [];
        if (tts) {
            origin = tts.started_at;
            const end = tts.finished_at || now;
            xMax = Math.max(60, end - origin);
            speed = (tts.series || []).map((p) => ({ x: p.t, y: p.speed_x }));
        } else {
            origin = now - windowS;
            xMax = windowS;
        }
        const inRange = sys.filter((s) => s.t >= origin && s.t - origin <= xMax);
        const cpu = inRange.map((s) => ({ x: s.t - origin, y: s.cpu_pct }));
        const ram = inRange.map((s) => ({ x: s.t - origin, y: s.ram_pct }));
        const peak = speed.reduce((m, p) => Math.max(m, p.y), 0);
        const speedMax = Math.max(2, Math.ceil(peak * 1.2 * 2) / 2);
        return { xMax, speed, cpu, ram, speedMax };
    }

    function toPixels(points, box) {
        return points.map((p) => [
            box.left + (p.x / box.xMax) * box.width,
            box.top + box.height - (Math.min(p.y, box.yMax) / box.yMax) * box.height,
        ]);
    }

    // ------------------------------------------------------------ DOM part

    function cssVar(name, fallback) {
        const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
        return v || fallback;
    }

    function drawChart(canvas, model) {
        const dpr = window.devicePixelRatio || 1;
        const cssW = canvas.clientWidth || 600;
        const cssH = canvas.clientHeight || 180;
        canvas.width = Math.round(cssW * dpr);
        canvas.height = Math.round(cssH * dpr);
        const ctx = canvas.getContext('2d');
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, cssW, cssH);

        const box = { left: 40, top: 10, width: cssW - 80, height: cssH - 34 };
        const grid = cssVar('--border-1', 'rgba(140,148,200,0.14)');
        const muted = cssVar('--text-3', '#707698');
        const brand = cssVar('--brand', '#7c6cf0');
        const info = cssVar('--info', '#60a5fa');
        const warn = cssVar('--warn', '#fbbf24');
        ctx.font = '11px system-ui, sans-serif';
        ctx.fillStyle = muted;
        ctx.lineWidth = 1;

        // Lưới ngang + nhãn trục trái (tốc độ) / phải (%)
        for (let i = 0; i <= 4; i += 1) {
            const y = box.top + (box.height * i) / 4;
            ctx.strokeStyle = grid;
            ctx.beginPath();
            ctx.moveTo(box.left, y);
            ctx.lineTo(box.left + box.width, y);
            ctx.stroke();
            ctx.textAlign = 'right';
            ctx.fillText(`${comma((model.speedMax * (4 - i)) / 4)}×`, box.left - 6, y + 4);
            ctx.textAlign = 'left';
            ctx.fillText(`${25 * (4 - i)}%`, box.left + box.width + 6, y + 4);
        }
        // Nhãn trục thời gian (phút)
        ctx.textAlign = 'center';
        const totalMin = model.xMax / 60;
        const stepMin = totalMin <= 10 ? 1 : totalMin <= 30 ? 5 : totalMin <= 90 ? 10 : 30;
        for (let m = 0; m <= totalMin; m += stepMin) {
            const x = box.left + ((m * 60) / model.xMax) * box.width;
            ctx.fillText(`${m}′`, x, box.top + box.height + 16);
        }

        // Mốc 1,0× = thời gian thực
        const yRealtime = box.top + box.height - (1 / model.speedMax) * box.height;
        ctx.setLineDash([5, 4]);
        ctx.strokeStyle = warn;
        ctx.beginPath();
        ctx.moveTo(box.left, yRealtime);
        ctx.lineTo(box.left + box.width, yRealtime);
        ctx.stroke();
        ctx.setLineDash([]);

        const line = (pts, color, yMax, width, fill) => {
            if (pts.length < 1) return;
            const px = toPixels(pts, { ...box, xMax: model.xMax, yMax });
            ctx.strokeStyle = color;
            ctx.lineWidth = width;
            ctx.beginPath();
            px.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
            ctx.stroke();
            if (fill && px.length > 1) {
                ctx.lineTo(px[px.length - 1][0], box.top + box.height);
                ctx.lineTo(px[0][0], box.top + box.height);
                ctx.closePath();
                ctx.globalAlpha = 0.12;
                ctx.fillStyle = color;
                ctx.fill();
                ctx.globalAlpha = 1;
            }
            if (px.length === 1) {
                ctx.fillStyle = color;
                ctx.beginPath();
                ctx.arc(px[0][0], px[0][1], 3, 0, Math.PI * 2);
                ctx.fill();
            }
        };
        line(model.ram, muted, 100, 1, false);
        line(model.cpu, info, 100, 1.5, false);
        line(model.speed, brand, model.speedMax, 2.5, true);
        ctx.lineWidth = 1;
    }

    function el(id) {
        return document.getElementById(id);
    }

    function setMeter(id, pct, level) {
        const m = el(id);
        if (!m) return;
        m.style.width = `${Math.max(0, Math.min(100, pct))}%`;
        m.dataset.level = level;
    }

    function setLevel(id, level) {
        const node = el(id);
        if (node) node.dataset.level = level;
    }

    function render(perf) {
        const sys = perf.system || {};
        const latest = sys.latest;
        const tts = perf.tts;

        if (latest) {
            el('perfCpu').textContent = `${Math.round(latest.cpu_pct)}%`;
            el('perfCpuSub').textContent = `${sys.cpu_count || '?'} luồng CPU`;
            setMeter('perfCpuMeter', latest.cpu_pct, usageLevel(latest.cpu_pct));
            const used = latest.ram_total_gb - latest.ram_free_gb;
            el('perfRam').textContent = `${comma(used.toFixed(1))}/${formatGb(latest.ram_total_gb)}`;
            el('perfRamSub').textContent = `Trống ${formatGb(latest.ram_free_gb)} · server ${formatGb(latest.proc_rss_gb)}`;
            setMeter('perfRamMeter', latest.ram_pct, usageLevel(latest.ram_pct));
        } else {
            el('perfCpu').textContent = '—';
            el('perfCpuSub').textContent = 'chưa có số đo (thiếu psutil?)';
            el('perfRam').textContent = '—';
            el('perfRamSub').textContent = '';
        }

        if (tts) {
            el('perfSpeed').textContent = formatSpeedX(tts.speed_x_recent);
            setLevel('perfSpeed', speedLevel(tts.speed_x_recent));
            const recentCpm = (tts.series || []).length ? tts.series[tts.series.length - 1].cues_per_min : null;
            el('perfSpeedSub').textContent =
                `TB ${formatSpeedX(tts.speed_x_avg)}` +
                (recentCpm !== null ? ` · ${comma(recentCpm.toFixed(1))} câu/phút` : '');
            el('perfDone').textContent = `${tts.done}/${tts.total} câu`;
            el('perfDoneSub').textContent =
                `${formatVideoTime(tts.audio_done_s)} / ${formatVideoTime(tts.audio_total_s)} video · đã chạy ${formatVideoTime(tts.elapsed_s)}`;
            setMeter('perfDoneMeter', tts.total ? (100 * tts.done) / tts.total : 0, 'ok');
            if (perf.phase === 'done') {
                el('perfEta').textContent = formatClock(tts.finished_at);
                el('perfEtaSub').textContent = `TTS xong sau ${formatVideoTime(tts.elapsed_s)}`;
            } else {
                el('perfEta').textContent = formatClock(tts.eta_at);
                el('perfEtaSub').textContent = formatRemaining(tts.eta_s);
            }
        } else {
            el('perfSpeed').textContent = '—';
            setLevel('perfSpeed', 'muted');
            el('perfSpeedSub').textContent = 'chưa tới bước TTS';
            el('perfDone').textContent = '—';
            el('perfDoneSub').textContent = '';
            setMeter('perfDoneMeter', 0, 'ok');
            el('perfEta').textContent = '—';
            el('perfEtaSub').textContent = 'tính khi TTS chạy';
        }

        const phaseLabel = { waiting: 'Chờ TTS', tts: 'Đang TTS', done: 'TTS xong' }[perf.phase] || '';
        el('perfPhase').textContent = phaseLabel;
        el('perfPhase').dataset.phase = perf.phase || '';

        const list = el('perfWarnings');
        list.innerHTML = '';
        (perf.warnings || []).forEach((w) => {
            const li = document.createElement('li');
            li.className = 'perf-warning';
            li.dataset.level = w.level;
            const icon = { danger: '⛔', warn: '⚠️', info: 'ℹ️' }[w.level] || '•';
            li.textContent = `${icon} ${w.message}`;
            list.appendChild(li);
        });
        list.classList.toggle('hidden', !(perf.warnings || []).length);

        lastModel = buildChartModel(perf);
        drawChart(el('perfChart'), lastModel);
    }

    let timer = null;
    let jobId = null;
    let inFlight = false;
    let lastModel = null;

    async function fetchJson(url, timeoutMs) {
        const ctrl = new AbortController();
        const to = setTimeout(() => ctrl.abort(), timeoutMs);
        try {
            const res = await fetch(url, { signal: ctrl.signal, cache: 'no-store' });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            return await res.json();
        } finally {
            clearTimeout(to);
        }
    }

    // Khi đang TTS, cổng chính trả lời trễ nhiều giây (event loop bị TTS
    // chiếm) → đọc snapshot do server ghi mỗi 2s qua delivery sidecar (tiến
    // trình riêng). Sidecar chưa có file (job chưa tới TTS) → hỏi cổng chính.
    async function loadPerf(forJob) {
        const id = encodeURIComponent(forJob);
        try {
            return await fetchJson(`${SIDECAR_BASE}/api/perf/${id}`, SIDECAR_TIMEOUT_MS);
        } catch (err) {
            return fetchJson(`/api/jobs/${id}/perf`, FETCH_TIMEOUT_MS);
        }
    }

    async function tick() {
        if (!jobId || inFlight) return;
        inFlight = true;
        const forJob = jobId;
        try {
            const perf = await loadPerf(forJob);
            if (forJob === jobId) {
                render(perf);
                el('perfStale').classList.add('hidden');
            }
        } catch (err) {
            // Cả hai nguồn đều không trả lời kịp — giữ số cũ, báo nhẹ.
            if (forJob === jobId) el('perfStale').classList.remove('hidden');
        } finally {
            inFlight = false;
        }
    }

    function start(id) {
        stop();
        jobId = id;
        const panel = el('perfPanel');
        if (!panel) return;
        panel.classList.remove('hidden');
        tick();
        timer = setInterval(tick, POLL_MS);
    }

    // Job xong: lấy số đo cuối rồi dừng poll, panel vẫn hiện để xem lại.
    function finish() {
        if (timer) clearInterval(timer);
        timer = null;
        tick();
    }

    function stop() {
        if (timer) clearInterval(timer);
        timer = null;
        jobId = null;
        const panel = typeof document !== 'undefined' ? el('perfPanel') : null;
        if (panel) panel.classList.add('hidden');
    }

    if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
        window.addEventListener('resize', () => {
            if (lastModel && el('perfChart')) drawChart(el('perfChart'), lastModel);
        });
    }

    return {
        formatSpeedX,
        formatGb,
        formatRemaining,
        formatClock,
        formatVideoTime,
        speedLevel,
        usageLevel,
        buildChartModel,
        toPixels,
        start,
        finish,
        stop,
    };
});
