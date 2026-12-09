// Bài ĐỌC Coursera (/learn/<khóa>/supplement/<id>/...), widget tương tác
// (/learn/<khóa>/ungradedWidget/<id>/..., Storyline) hoặc trang web CHỮ (link không
// thuộc nền tảng video nào: không video, không phụ đề, không mp3) — khung #readingPanel.
// Bước 1: POST /api/reading/export → chữ tiếng Anh dạng [n] (+ link media nhúng nếu có).
// Bước 2: dán/chọn file bản dịch → POST /api/reading/{id}/dub → server đọc bằng
// VieNeu thành MỘT file mp3; poll GET /api/reading/{id} tới khi xong.
// "⚡ Đọc ngay": POST /api/reading/{id}/live → server tự dịch theo lô nhỏ + đọc từng câu;
// trình phát ở đây phát câu nào xong là phát, chưa có thì chờ (giống live sync video).
// Phần thuần (không DOM) export kiểu UMD để `node --test` require trực tiếp.
(function (root, factory) {
    const api = factory();
    if (typeof module === 'object' && module.exports) module.exports = api;
    if (typeof document !== 'undefined') api.mount(root);
}(typeof window !== 'undefined' ? window : globalThis, function () {
    'use strict';

    const READING_RE = /\/learn\/[^/?#]+\/(?:supplement|ungradedWidget)\/[^/?#]+/i;
    const POLL_MS = 2000;
    const LIVE_POLL_MS = 1500;
    // Hết câu giữa chừng (TTS chậm hơn tốc độ nghe) -> chờ dồn đủ ngần này câu
    // liền nhau rồi mới phát tiếp, thay vì giật từng câu một.
    const RESUME_BUFFER = 3;

    function platformsApi() {
        if (typeof globalThis !== 'undefined' && globalThis.VDPlatforms) return globalThis.VDPlatforms;
        if (typeof require === 'function') {
            try { return require('./platforms.js'); } catch (_) { /* trình duyệt không có require */ }
        }
        return null;
    }

    /** Trang web chữ? http(s), tên miền thật, KHÔNG khớp nền tảng video nào
     *  (cùng luật với app/web_article.py::is_web_page_url). */
    function isWebPageUrl(url) {
        let parsed;
        try {
            parsed = new URL(String(url || '').trim());
        } catch (_) {
            return false;
        }
        if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return false;
        if (!parsed.hostname.includes('.')) return false;
        const platforms = platformsApi();
        return Boolean(platforms) && platforms.detectPlatform(parsed.href).name === 'generic';
    }

    /** 'coursera' | 'web' | null — khung bài đọc hiện cho link nào. */
    function readingKind(url) {
        if (isReadingUrl(url)) return 'coursera';
        return isWebPageUrl(url) ? 'web' : null;
    }

    const PANEL_COPY = {
        coursera: {
            title: 'Bài đọc Coursera · Bước 1 · Lấy chữ để dịch',
            hint: 'Link này là bài đọc hoặc bài tương tác (Storyline), không có video. '
                + 'Lấy chữ tiếng Anh (dòng [n]) để dịch; bài nào có nhúng audio/video thì link tải hiện ở đây. '
                + 'Bài tương tác cần phiên đăng nhập Coursera: nếu báo 403, mở Coursera trên trình duyệt rồi đồng bộ cookies qua tiện ích.',
        },
        web: {
            title: 'Trang web chữ · Bước 1 · Lấy chữ của trang',
            hint: 'Link này không thuộc nền tảng video quen thuộc. "Đọc ngay" tự dịch chữ của trang và đọc dần, câu nào xong nghe luôn. Hoặc lấy chữ thành các dòng [n] tiếng Anh để tự dịch '
                + 'rồi đọc thành mp3. Nếu đây là link video, bỏ qua khung này và bấm "Bắt đầu lồng tiếng" ở dưới.',
        },
    };

    /** Link bài đọc Coursera? Cùng luật với app/sources.py::parse_coursera_supplement. */
    function isReadingUrl(url) {
        let parsed;
        try {
            parsed = new URL(String(url || '').trim());
        } catch (_) {
            return false;
        }
        const host = parsed.hostname.toLowerCase();
        if (host !== 'coursera.org' && !host.endsWith('.coursera.org')) return false;
        return READING_RE.test(parsed.pathname);
    }

    /** Câu kế tiếp sau câu (line, pos) theo thứ tự bài.
     *  plan[i]: null = dòng chưa dịch, k = số câu của dòng (0 = dòng bỏ qua).
     *  Trả {line, pos} | 'wait' (dòng kế chưa dịch) | 'end'. Bắt đầu bài: line = -1.
     *  Nhảy tới dòng L: nextCuePosition(plan, L - 1, Infinity). */
    function nextCuePosition(plan, line, pos) {
        if (line >= 0 && line < plan.length && plan[line] != null && pos + 1 < plan[line]) {
            return { line, pos: pos + 1 };
        }
        for (let l = Math.max(line + 1, 0); l < plan.length; l++) {
            if (plan[l] == null) return 'wait';
            if (plan[l] > 0) return { line: l, pos: 0 };
        }
        return 'end';
    }

    /** Số câu ĐÃ CÓ liền nhau tính từ câu kế sau (line, pos) (bỏ qua câu lỗi), tối đa `limit`.
     *  end = true khi chuỗi đó chạm hết bài (không còn gì để chờ). Thuần.
     *  isReady(key) / isFailed(key) với key = "line:pos". */
    function readyAhead(plan, isReady, isFailed, line, pos, limit) {
        let count = 0;
        let cur = { line, pos };
        while (count < limit) {
            const next = nextCuePosition(plan, cur.line, cur.pos);
            if (next === 'end') return { count, end: true };
            if (next === 'wait') return { count, end: false };
            const key = `${next.line}:${next.pos}`;
            if (!isFailed(key)) {
                if (!isReady(key)) return { count, end: false };
                count++;
            }
            cur = next;
        }
        return { count, end: false };
    }

    /** Một dòng trạng thái tiếng Việt cho state từ server. */
    function describeState(state) {
        if (!state) return '';
        const p = state.progress || { done: 0, total: 0 };
        switch (state.status) {
            case 'dubbing':
                return `🎙 Đang đọc ${p.done}/${p.total} câu…`;
            case 'live': {
                const l = state.live || {};
                const first = l.first_audio_s != null ? ` · câu đầu có tiếng sau ${l.first_audio_s}s` : '';
                return `⚡ Đang dịch ${l.translated || 0}/${l.total_lines || 0} dòng · đã đọc ${(l.cues || []).length} câu${first}`;
            }
            case 'done': {
                const mins = state.duration_s ? ` (${Math.floor(state.duration_s / 60)}:${String(Math.round(state.duration_s % 60)).padStart(2, '0')})` : '';
                const skipped = (state.failed_cues || []).length;
                return `✅ Xong${mins}.` + (skipped ? ` ${skipped} câu đọc lỗi đã bỏ qua.` : '');
            }
            case 'error':
                return `❌ Lỗi: ${state.error || 'không rõ'}`;
            case 'interrupted':
                return '⚠️ Lần đọc trước bị dừng giữa chừng (server khởi động lại). Bấm đọc lại.';
            default:
                return '';
        }
    }

    function mediaLabel(m) {
        const ext = m.extension ? `.${m.extension}` : '';
        return `${m.type_name === 'video' ? '🎬' : '🎧'} ${m.name}${m.name.endsWith(ext) ? '' : ext}`;
    }

    function mount() {
        const $ = (id) => document.getElementById(id);
        const panel = $('readingPanel');
        const urlInput = $('urlInput');
        if (!panel || !urlInput) return;

        const els = {
            panelTitle: $('readingPanelTitle'),
            panelHint: $('readingPanelHint'),
            exportBtn: $('readingExportBtn'),
            liveBtn: $('readingLiveBtn'),
            livePlayer: $('readingLivePlayer'),
            liveNow: $('readingLiveNow'),
            livePrevBtn: $('readingLivePrevBtn'),
            livePlayBtn: $('readingLivePlayBtn'),
            liveNextBtn: $('readingLiveNextBtn'),
            liveAudio: $('readingLiveAudio'),
            liveLines: $('readingLiveLines'),
            exportStatus: $('readingExportStatus'),
            mediaList: $('readingMediaList'),
            exportOutput: $('readingExportOutput'),
            exportActions: $('readingExportActions'),
            copyBtn: $('readingCopyBtn'),
            downloadTxtBtn: $('readingDownloadTxtBtn'),
            downloadMdBtn: $('readingDownloadMdBtn'),
            importInput: $('readingImportInput'),
            importFile: $('readingImportFile'),
            importFileBtn: $('readingImportFileBtn'),
            dubBtn: $('readingDubBtn'),
            dubStatus: $('readingDubStatus'),
            result: $('readingResult'),
            audio: $('readingAudio'),
            downloadLink: $('readingDownloadLink'),
        };
        let current = null; // state server trả về cho link đang mở
        let exportFilename = 'bai_doc_en.txt';
        let exportMarkdown = ''; // chỉ bài Storyline có: bản đọc theo slide
        let exportMarkdownFilename = 'bai_doc_en.md';
        let pollTimer = null;
        // Trình phát đọc ngay. after = câu vừa phát xong (vị trí ngay trước câu sẽ phát).
        const live = {
            snapshot: null, ready: new Map(), failed: new Set(), enLines: [],
            after: { line: -1, pos: 0 }, current: null, wantPlay: false, pauseTimer: null,
            hasPlayed: false, stalled: false,
        };
        const liveKey = (line, pos) => `${line}:${pos}`;

        function setText(el, text) { if (el) el.textContent = text || ''; }

        function resetFor(url) {
            if (current && current.url === url) return;
            current = null;
            clearTimeout(pollTimer);
            setText(els.exportStatus, '');
            setText(els.dubStatus, '');
            els.exportOutput.value = '';
            els.exportOutput.classList.add('hidden');
            els.exportActions.classList.add('hidden');
            els.mediaList.classList.add('hidden');
            els.mediaList.replaceChildren();
            els.result.classList.add('hidden');
            resetLive();
        }

        function resetLive() {
            live.snapshot = null;
            live.ready = new Map();
            live.failed = new Set();
            live.after = { line: -1, pos: 0 };
            live.current = null;
            live.wantPlay = false;
            live.hasPlayed = false;
            live.stalled = false;
            clearTimeout(live.pauseTimer);
            els.liveAudio.pause();
            els.liveAudio.removeAttribute('src');
            els.livePlayer.classList.add('hidden');
            els.liveLines.replaceChildren();
        }

        function parseEnLines(exportText) {
            const out = [];
            String(exportText || '').split('\n').forEach((row) => {
                const m = /^\[(\d+)\]\s?(.*)$/.exec(row);
                if (m) out[Number(m[1]) - 1] = m[2];
            });
            return out;
        }

        function buildLineList() {
            els.liveLines.replaceChildren();
            const count = Math.max(live.enLines.length, (live.snapshot && live.snapshot.plan.length) || 0);
            for (let i = 0; i < count; i++) {
                const li = document.createElement('li');
                li.dataset.line = String(i);
                const vi = document.createElement('div');
                vi.className = 'reading-live-vi';
                const enEl = document.createElement('div');
                enEl.className = 'reading-live-en';
                enEl.textContent = live.enLines[i] || '';
                li.append(vi, enEl);
                li.addEventListener('click', () => jumpTo(i));
                els.liveLines.appendChild(li);
            }
        }

        function viTextOf(line) {
            const k = live.snapshot && live.snapshot.plan[line];
            if (!k) return '';
            const parts = [];
            for (let p = 0; p < k; p++) {
                const cue = live.ready.get(liveKey(line, p));
                if (cue) parts.push(cue.text);
            }
            return parts.join(' ');
        }

        function renderLines() {
            const plan = (live.snapshot && live.snapshot.plan) || [];
            Array.from(els.liveLines.children).forEach((li) => {
                const line = Number(li.dataset.line);
                const k = plan[line];
                let readyCount = 0;
                for (let p = 0; p < (k || 0); p++) if (live.ready.has(liveKey(line, p))) readyCount++;
                li.classList.toggle('is-translated', k != null);
                li.classList.toggle('is-ready', k != null && readyCount === k);
                li.classList.toggle('is-current', Boolean(live.current) && live.current.line === line);
                const vi = viTextOf(line);
                if (li.firstChild.textContent !== vi) li.firstChild.textContent = vi;
            });
        }

        function setNow(text) { setText(els.liveNow, text); }

        function applySnapshot(snap) {
            const first = !live.snapshot;
            live.snapshot = snap;
            live.ready = new Map((snap.cues || []).map((c) => [liveKey(c.line, c.pos), c]));
            live.failed = new Set((snap.failed || []).map(([l, p]) => liveKey(l, p)));
            els.livePlayer.classList.remove('hidden');
            if (first || els.liveLines.children.length !== snap.plan.length) buildLineList();
            renderLines();
            if (live.wantPlay && !live.current) tryPlay();
        }

        function tryPlay() {
            clearTimeout(live.pauseTimer);
            if (!live.snapshot || !live.wantPlay) return;
            for (;;) {
                const next = nextCuePosition(live.snapshot.plan, live.after.line, live.after.pos);
                if (next === 'end') {
                    live.current = null;
                    if (live.snapshot.done) {
                        live.wantPlay = false;
                        syncPlayButton();
                    }
                    setNow(live.snapshot.done ? '✅ Đã đọc hết bài.' : '⏳ Đang chờ câu tiếp theo…');
                    renderLines();
                    return;
                }
                if (next === 'wait') {
                    live.current = null;
                    live.stalled = live.hasPlayed;
                    setNow('⏳ Đang dịch đoạn tiếp theo…');
                    return;
                }
                const key = liveKey(next.line, next.pos);
                if (live.failed.has(key)) {
                    live.after = next; // câu đọc lỗi: bỏ qua, đọc câu sau
                    continue;
                }
                const cue = live.ready.get(key);
                if (!cue) {
                    live.current = null;
                    live.stalled = live.hasPlayed;
                    setNow('⏳ Đang đọc câu tiếp theo…');
                    return;
                }
                if (live.stalled) {
                    const ahead = readyAhead(live.snapshot.plan, (k) => live.ready.has(k), (k) => live.failed.has(k),
                        live.after.line, live.after.pos, RESUME_BUFFER);
                    if (ahead.count < RESUME_BUFFER && !ahead.end && !live.snapshot.done) {
                        live.current = null;
                        setNow(`⏳ Đọc trước vài câu để nghe liền mạch… (${ahead.count}/${RESUME_BUFFER})`);
                        return;
                    }
                    live.stalled = false;
                }
                live.hasPlayed = true;
                live.current = next;
                els.liveAudio.src = cue.url;
                els.liveAudio.play().catch(() => {
                    live.wantPlay = false;
                    syncPlayButton();
                    setNow('▶ Bấm "Phát" để nghe (trình duyệt chặn tự phát).');
                });
                setNow(cue.text);
                renderLines();
                const li = els.liveLines.children[next.line];
                if (li && li.scrollIntoView) li.scrollIntoView({ block: 'nearest' });
                return;
            }
        }

        function syncPlayButton() {
            els.livePlayBtn.textContent = live.wantPlay ? 'Tạm dừng' : 'Phát tiếp';
        }

        function jumpTo(line) {
            if (!live.snapshot) return;
            const max = live.snapshot.plan.length - 1;
            const target = Math.max(0, Math.min(line, max));
            els.liveAudio.pause();
            live.current = null;
            live.after = { line: target - 1, pos: Infinity };
            live.wantPlay = true;
            live.stalled = false; // người nghe chủ động nhảy: phát ngay câu có sẵn
            syncPlayButton();
            if (current && !live.snapshot.done) {
                fetch(`/api/reading/${encodeURIComponent(current.reading_id)}/seek`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ line: target }),
                }).catch(() => { /* chỉ là gợi ý ưu tiên */ });
            }
            tryPlay();
        }

        function togglePlay() {
            if (!live.snapshot) return;
            live.wantPlay = !live.wantPlay;
            syncPlayButton();
            if (!live.wantPlay) {
                clearTimeout(live.pauseTimer);
                els.liveAudio.pause();
            } else if (live.current && els.liveAudio.src && !els.liveAudio.ended) {
                els.liveAudio.play().catch(() => {});
            } else {
                live.current = null;
                tryPlay();
            }
        }

        function onCueEnded() {
            if (!live.current) return;
            const cue = live.ready.get(liveKey(live.current.line, live.current.pos));
            live.after = live.current;
            live.current = null;
            live.pauseTimer = setTimeout(tryPlay, cue ? cue.pause_ms : 0);
        }

        function syncPanel() {
            const url = urlInput.value.trim();
            const kind = readingKind(url);
            panel.classList.toggle('hidden', !kind);
            // Bài đọc Coursera không lồng tiếng như video được: CSS dựa vào data-kind để ẩn
            // các bước chỉ dành cho video. Trang web chữ thì vẫn có thể là link video.
            if (kind) panel.dataset.kind = kind; else delete panel.dataset.kind;
            if (!kind) return;
            setText(els.panelTitle, PANEL_COPY[kind].title);
            setText(els.panelHint, PANEL_COPY[kind].hint);
            resetFor(url);
        }

        function renderMedia(media) {
            els.mediaList.replaceChildren();
            (media || []).forEach((m) => {
                const li = document.createElement('li');
                const a = document.createElement('a');
                a.href = m.url;
                a.target = '_blank';
                a.rel = 'noopener';
                a.download = m.name;
                a.textContent = mediaLabel(m);
                li.appendChild(a);
                els.mediaList.appendChild(li);
            });
            els.mediaList.classList.toggle('hidden', !(media || []).length);
        }

        function renderState(state) {
            current = { ...(current || {}), ...state };
            setText(els.dubStatus, describeState(state));
            const busy = state.status === 'dubbing' || state.status === 'live';
            els.dubBtn.disabled = busy;
            els.liveBtn.disabled = busy;
            if (state.live) applySnapshot(state.live);
            if (state.status === 'done' && state.translation_text && !els.importInput.value.trim()) {
                els.importInput.value = state.translation_text; // bản dịch tự động, sửa được rồi đọc lại
            }
            if (state.status === 'done' && state.output_file) {
                const href = `/api/downloads/${encodeURIComponent(state.output_file)}`;
                if (els.downloadLink.getAttribute('href') !== href) {
                    els.audio.src = href;
                    els.downloadLink.href = href;
                    els.downloadLink.download = state.output_file;
                }
                els.result.classList.remove('hidden');
            } else {
                els.result.classList.add('hidden');
            }
            clearTimeout(pollTimer);
            if (state.status === 'dubbing') pollTimer = setTimeout(poll, POLL_MS);
            if (state.status === 'live') pollTimer = setTimeout(poll, LIVE_POLL_MS);
        }

        async function poll() {
            if (!current) return;
            try {
                const res = await fetch(`/api/reading/${encodeURIComponent(current.reading_id)}`);
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || res.statusText);
                renderState(data);
            } catch (err) {
                setText(els.dubStatus, `Mất kết nối server, thử lại… (${err.message})`);
                pollTimer = setTimeout(poll, POLL_MS * 2);
            }
        }

        async function onExport() {
            const url = urlInput.value.trim();
            els.exportBtn.disabled = true;
            setText(els.exportStatus, '⏳ Đang lấy nội dung trang…');
            try {
                const res = await fetch('/api/reading/export', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ url }),
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || res.statusText);
                current = { ...data, url };
                live.enLines = parseEnLines(data.export_text);
                exportFilename = data.export_filename || exportFilename;
                exportMarkdown = data.export_markdown || '';
                exportMarkdownFilename = data.export_markdown_filename || exportMarkdownFilename;
                els.downloadMdBtn.classList.toggle('hidden', !exportMarkdown);
                const mediaCount = (data.media || []).length;
                setText(els.exportStatus,
                    `📖 "${data.title}" — ${data.total_lines} dòng chữ` +
                    (mediaCount ? `, ${mediaCount} file media nhúng (tải ở dưới).` : ', không có audio/video nhúng.'));
                renderMedia(data.media);
                els.exportOutput.value = data.export_text || '';
                const hasText = Boolean(data.export_text);
                els.exportOutput.classList.toggle('hidden', !hasText);
                els.exportActions.classList.toggle('hidden', !hasText);
                renderState(data);
                return true;
            } catch (err) {
                setText(els.exportStatus, `❌ ${err.message}`);
                return false;
            } finally {
                els.exportBtn.disabled = false;
            }
        }

        async function onLive() {
            const url = urlInput.value.trim();
            els.liveBtn.disabled = true;
            if (!current || current.url !== url || !live.enLines.length) {
                if (!(await onExport())) {
                    els.liveBtn.disabled = false;
                    return;
                }
            }
            const voiceSelect = document.getElementById('voiceSelect');
            resetLive();
            live.wantPlay = true; // bấm nút = cử chỉ người dùng, trình duyệt cho tự phát tiếp
            syncPlayButton();
            setText(els.dubStatus, '⚡ Đang bắt đầu dịch + đọc…');
            try {
                const res = await fetch(`/api/reading/${encodeURIComponent(current.reading_id)}/live`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ voice: voiceSelect ? voiceSelect.value : '' }),
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || res.statusText);
                renderState(data);
                setNow('⏳ Đang dịch những dòng đầu…');
            } catch (err) {
                setText(els.dubStatus, `❌ ${err.message}`);
                els.liveBtn.disabled = false;
            }
        }

        async function onDub() {
            if (!current) {
                setText(els.dubStatus, 'Bấm "Lấy chữ tiếng Anh" ở Bước 1 trước.');
                return;
            }
            const translation = els.importInput.value;
            if (!translation.trim()) {
                setText(els.dubStatus, 'Dán bản dịch hoặc chọn file .txt trước.');
                return;
            }
            const voiceSelect = document.getElementById('voiceSelect');
            els.dubBtn.disabled = true;
            setText(els.dubStatus, '⏳ Đang gửi bản dịch…');
            try {
                const res = await fetch(`/api/reading/${encodeURIComponent(current.reading_id)}/dub`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ translation, voice: voiceSelect ? voiceSelect.value : '' }),
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || res.statusText);
                renderState(data);
            } catch (err) {
                setText(els.dubStatus, `❌ ${err.message}`);
                els.dubBtn.disabled = false;
            }
        }

        function downloadText(name, text) {
            const blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
            const a = document.createElement('a');
            a.href = URL.createObjectURL(blob);
            a.download = name;
            document.body.appendChild(a);
            a.click();
            setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 0);
        }

        urlInput.addEventListener('input', syncPanel);
        els.exportBtn.addEventListener('click', onExport);
        els.dubBtn.addEventListener('click', onDub);
        els.liveBtn.addEventListener('click', onLive);
        els.livePlayBtn.addEventListener('click', togglePlay);
        els.livePrevBtn.addEventListener('click', () => {
            const line = live.current ? live.current.line : Math.max(live.after.line, 0);
            jumpTo(line - 1);
        });
        els.liveNextBtn.addEventListener('click', () => {
            const line = live.current ? live.current.line : Math.max(live.after.line, 0);
            jumpTo(line + 1);
        });
        els.liveAudio.addEventListener('ended', onCueEnded);
        els.liveAudio.addEventListener('error', onCueEnded);
        els.copyBtn.addEventListener('click', async () => {
            try {
                await navigator.clipboard.writeText(els.exportOutput.value);
                setText(els.exportStatus, '📋 Đã copy chữ tiếng Anh.');
            } catch (_) {
                els.exportOutput.select();
            }
        });
        els.downloadTxtBtn.addEventListener('click', () => downloadText(exportFilename, els.exportOutput.value));
        els.downloadMdBtn.addEventListener('click', () => downloadText(exportMarkdownFilename, exportMarkdown));
        els.importFileBtn.addEventListener('click', () => els.importFile.click());
        els.importFile.addEventListener('change', async () => {
            const file = els.importFile.files && els.importFile.files[0];
            if (!file) return;
            els.importInput.value = await file.text();
            setText(els.dubStatus, `Đã nạp ${file.name}.`);
            els.importFile.value = '';
        });
        syncPanel();
    }

    return { isReadingUrl, isWebPageUrl, readingKind, PANEL_COPY, nextCuePosition, readyAhead, describeState, mediaLabel, mount };
}));
