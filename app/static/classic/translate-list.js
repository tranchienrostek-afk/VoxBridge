// Dịch theo DANH SÁCH video / module Coursera hoặc DeepLearning.AI (thẻ #translateListCard).
// Bước 1: danh sách link → POST /api/translate-batch/export-urls → MỘT file [n].
// Bước 2: dán/chọn file bản dịch → POST /api/translate-batch/{id}/import → server
// lồng tiếng tuần tự từng video; tiến độ hiện ở thẻ "Tiến độ dịch theo lô"
// (app.js, dùng chung với dịch cả khóa LinkedIn).
// Phần thuần (không DOM) được export kiểu UMD để `node --test` require trực tiếp.
(function (root, factory) {
    const api = factory();
    if (typeof module === 'object' && module.exports) module.exports = api;
    if (typeof document !== 'undefined') api.mount(root);
}(typeof window !== 'undefined' ? window : globalThis, function () {
    'use strict';

    const URL_RE = /https?:\/\/[^\s<>"']+/gi;

    /** Mọi link http(s) trong văn bản dán tự do, bỏ trùng, giữ thứ tự. */
    function parseUrlLines(text) {
        const found = String(text || '').match(URL_RE) || [];
        const seen = new Set();
        const out = [];
        for (const raw of found) {
            const url = raw.replace(/[),;.]+$/, '');
            if (seen.has(url)) continue;
            seen.add(url);
            out.push(url);
        }
        return out;
    }

    /** Thêm các link mới vào cuối danh sách hiện có (không lặp lại link đã có). */
    function appendUrls(currentText, urls) {
        const existing = parseUrlLines(currentText);
        const merged = existing.concat(urls.filter((u) => !existing.includes(u)));
        return merged.join('\n');
    }

    /** Các bài trong mục lục, phẳng, kèm nhãn module/lesson để dựng tên lô. */
    function flattenOutline(outline) {
        const rows = [];
        (outline && outline.modules || []).forEach((module) => {
            (module.lessons || []).forEach((lesson) => {
                (lesson.lectures || []).forEach((lecture) => {
                    rows.push({ ...lecture, module: module.name, moduleNumber: module.number, lesson: lesson.name });
                });
            });
        });
        return rows;
    }

    /** Tên lô gợi ý từ các bài được chọn: "Module 2 · Physician Payment". */
    function suggestTitle(rows) {
        if (!rows.length) return '';
        const lessons = [...new Set(rows.map((r) => r.lesson))];
        const modules = [...new Set(rows.map((r) => r.moduleNumber))];
        const head = modules.length === 1 ? `Module ${modules[0]}` : `Module ${modules.join(', ')}`;
        return lessons.length === 1 ? `${head} · ${lessons[0]}` : head;
    }

    /** Link đầu tiên trong danh sách có thể lấy mục lục (Coursera / DeepLearning.AI). */
    function findOutlineUrl(urls) {
        return (urls || []).find((u) => /(^|[./])(coursera\.org|deeplearning\.ai)\//i.test(u)) || '';
    }

    function chatgptBatchUrl(batchId) {
        return `https://chatgpt.com/#dub-batch=${encodeURIComponent(batchId)}`;
    }

    const MISSING_BLOCK_RATIO = 0.2;   // khớp _MISSING_LECTURE_HARD_CAP_RATIO phía server

    /**
     * Tóm tắt trạng thái lô cho bảng xử lý tại chỗ.
     * pct tính cả phần đang chạy của video hiện tại (current_progress 0–100).
     * @param {{lectures?: Array<{status?: string, current_progress?: number}>}} state
     */
    function summarizeRun(state) {
        const lectures = (state && state.lectures) || [];
        const total = lectures.length;
        const by = (s) => lectures.filter((l) => (l.status || 'pending') === s).length;
        const done = by('done');
        const error = by('error');
        const running = by('running');
        const pending = total - done - error - running;
        const current = lectures.find((l) => l.status === 'running') || null;
        const partial = current ? Math.min(100, Math.max(0, Number(current.current_progress) || 0)) / 100 : 0;
        const pct = total ? Math.min(100, Math.round(((done + error + partial) / total) * 100)) : 0;
        const finished = total > 0 && pending === 0 && running === 0;
        return { total, done, error, running, pending, current, pct, finished, idle: !finished && running === 0 };
    }

    /** Độ phủ bản dịch từng video (từ báo cáo import) + cờ video nào chặn cả lô. */
    function coverageRows(report) {
        return (report || []).map((r) => {
            const expected = Number(r.expected) || 0;
            const provided = Number(r.provided) || 0;
            const missing = Math.max(0, Number(r.missing) || expected - provided);
            return {
                title: r.title || r.lecture_id || 'Video',
                expected, provided, missing,
                ratio: expected ? provided / expected : 1,
                blocked: expected > 0 && missing > expected * MISSING_BLOCK_RATIO,
            };
        });
    }

    function mount() {
        const $ = (id) => document.getElementById(id);
        const card = $('translateListCard');
        if (!card) return;

        const el = {
            outlineUrl: $('translateListOutlineUrl'),
            outlineBtn: $('translateListOutlineBtn'),
            outlineStatus: $('translateListOutlineStatus'),
            outline: $('translateListOutline'),
            outlineActions: $('translateListOutlineActions'),
            addSelectedBtn: $('translateListAddSelectedBtn'),
            urls: $('translateListUrls'),
            count: $('translateListCount'),
            title: $('translateListTitle'),
            exportBtn: $('translateListExportBtn'),
            exportStatus: $('translateListExportStatus'),
            exportOutput: $('translateListExportOutput'),
            exportActions: $('translateListExportActions'),
            copyBtn: $('translateListCopyBtn'),
            downloadBtn: $('translateListDownloadBtn'),
            chatgptBtn: $('translateListChatgptBtn'),
            chatgptHint: $('translateListChatgptHint'),
            importInput: $('translateListImportInput'),
            importFile: $('translateListImportFile'),
            importFileBtn: $('translateListImportFileBtn'),
            importBtn: $('translateListImportBtn'),
            importStatus: $('translateListImportStatus'),
            run: $('translateListRun'),
            runRing: $('translateListRunRing'),
            runPct: $('translateListRunPct'),
            runPhase: $('translateListRunPhase'),
            runSub: $('translateListRunSub'),
            runNow: $('translateListRunNow'),
            runNowTitle: $('translateListRunNowTitle'),
            runNowMsg: $('translateListRunNowMsg'),
            runNowBar: $('translateListRunNowBar'),
            runList: $('translateListRunList'),
            runResumeBtn: $('translateListRunResumeBtn'),
            runCancelBtn: $('translateListRunCancelBtn'),
        };
        const titles = new Map();   // url -> tên bài (từ mục lục) gửi kèm khi xuất
        let outlineRows = [];
        let batchId = null;
        let exportFilename = 'transcript.txt';

        const esc = (v) => (typeof escapeHtml === 'function' ? escapeHtml(v) : String(v ?? ''));
        const say = (node, msg) => { if (node) node.textContent = msg || ''; };
        const notify = (msg) => { if (typeof toast === 'function') toast(msg); };
        const fieldValue = (id) => { const f = $(id); return f ? f.value : ''; };

        function refreshCount() {
            say(el.count, `${parseUrlLines(el.urls.value).length} video`);
        }

        function renderOutline(outline) {
            outlineRows = flattenOutline(outline);
            let index = 0;
            el.outline.innerHTML = (outline.modules || []).map((module) => {
                const lessons = (module.lessons || []).map((lesson) => {
                    const items = (lesson.lectures || []).map((lecture) => {
                        const i = index++;
                        const done = lecture.already_done
                            ? '<span class="tl-done-badge">✅ đã lồng tiếng</span>' : '';
                        return `<li><label class="tl-lecture${lecture.already_done ? ' is-done' : ''}">
                            <input type="checkbox" data-tl-row="${i}" data-tl-done="${lecture.already_done ? 1 : 0}">
                            <span>${esc(lecture.title)}</span>${done}</label></li>`;
                    }).join('');
                    return `<fieldset class="tl-lesson"><legend><label>
                        <input type="checkbox" data-tl-lesson> ${esc(lesson.name)}</label></legend>
                        <ul>${items}</ul></fieldset>`;
                }).join('');
                return `<details class="tl-module"><summary>Module ${esc(module.number)} · ${esc(module.name)}</summary>${lessons}</details>`;
            }).join('');
            el.outline.classList.remove('hidden');
            el.outlineActions.classList.remove('hidden');
        }

        async function loadOutline() {
            const url = (el.outlineUrl.value || '').trim() || findOutlineUrl(parseUrlLines(el.urls.value));
            if (!url) { say(el.outlineStatus, 'Dán link khóa hoặc một bài của khóa Coursera / DeepLearning.AI trước đã.'); return; }
            el.outlineBtn.disabled = true;
            say(el.outlineStatus, '⏳ Đang lấy mục lục khóa học...');
            try {
                const response = await fetch(`/api/course-outline?url=${encodeURIComponent(url)}`);
                const data = await response.json().catch(() => ({}));
                if (!response.ok) throw new Error(data.detail || 'Không lấy được mục lục.');
                renderOutline(data);
                const total = outlineRows.length;
                const done = outlineRows.filter((r) => r.already_done).length;
                say(el.outlineStatus, `✅ ${data.modules.length} module, ${total} video (${done} đã lồng tiếng). Mở module, tick bài hoặc cả lesson rồi bấm "Thêm".`);
            } catch (err) {
                say(el.outlineStatus, `❌ ${err.message}`);
            } finally {
                el.outlineBtn.disabled = false;
            }
        }

        function addSelected() {
            const rows = [...el.outline.querySelectorAll('input[data-tl-row]:checked')]
                .map((box) => outlineRows[Number(box.dataset.tlRow)]).filter(Boolean);
            if (!rows.length) { say(el.outlineStatus, 'Chưa tick video nào.'); return; }
            rows.forEach((row) => titles.set(row.url, row.title));
            el.urls.value = appendUrls(el.urls.value, rows.map((r) => r.url));
            if (!el.title.value.trim()) el.title.value = suggestTitle(rows);
            refreshCount();
            say(el.outlineStatus, `➕ Đã thêm ${rows.length} video vào danh sách.`);
        }

        async function exportBatch() {
            const urls = parseUrlLines(el.urls.value);
            if (!urls.length) { say(el.exportStatus, 'Dán ít nhất một link video.'); return; }
            el.exportBtn.disabled = true;
            say(el.exportStatus, `⏳ Đang tải phụ đề ${urls.length} video và gom thành một file...`);
            try {
                const response = await fetch('/api/translate-batch/export-urls', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        items: urls.map((url) => ({ url, title: titles.get(url) || '' })),
                        title: el.title.value.trim(),
                        tts_engine: fieldValue('ttsEngineSelect'),
                        voice: fieldValue('voiceSelect'),
                        content_mode: fieldValue('contentModeSelect'),
                        cookie_ref: (typeof currentCookieRef !== 'undefined' && currentCookieRef) || null,
                    }),
                });
                const data = await response.json().catch(() => ({}));
                if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Xuất file thất bại.');
                batchId = data.course_id;
                exportFilename = data.export_filename || exportFilename;
                // Bước 3 (sketchnote-lecture.js) tự chọn lô vừa xuất.
                document.dispatchEvent(new CustomEvent('translate-list:batch', { detail: { batchId } }));
                el.exportOutput.value = data.export_text;
                el.exportOutput.classList.remove('hidden');
                el.exportActions.classList.remove('hidden');
                const missing = (data.lectures || []).filter((l) => !l.segment_count).map((l) => l.title);
                const done = (data.lectures || []).filter((l) => l.status === 'done').length;
                say(el.exportStatus,
                    `✅ ${data.total_segments} câu của ${data.total_lectures} video — tải file hoặc copy, dịch, rồi nhập ở Bước 2.` +
                    (done ? ` ${done} video đã xong từ lần trước sẽ được bỏ qua.` : '') +
                    (missing.length ? `\n⚠️ Không lấy được phụ đề: ${missing.join(', ')} (khi chạy sẽ tự nhận diện giọng nói và dịch tự động bằng Google, không dùng file dịch).` : ''));
                notify('Đã xuất file phụ đề gộp!');
                // Xuất lại một lô đang chạy dở → hiện luôn bảng tiến độ tại chỗ.
                if ((data.lectures || []).some((l) => l.status === 'running')) startTracking();
            } catch (err) {
                say(el.exportStatus, `❌ ${err.message}`);
            } finally {
                el.exportBtn.disabled = false;
            }
        }

        function downloadExport() {
            const blob = new Blob([el.exportOutput.value], { type: 'text/plain;charset=utf-8' });
            const href = URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = href;
            a.download = exportFilename;
            document.body.appendChild(a);
            a.click();
            a.remove();
            URL.revokeObjectURL(href);
        }

        async function copyExport() {
            try {
                await navigator.clipboard.writeText(el.exportOutput.value);
                say(el.copyBtn, '✅ Đã copy!');
                setTimeout(() => say(el.copyBtn, '📋 Copy'), 2000);
            } catch {
                el.exportOutput.focus();
                el.exportOutput.select();
            }
        }

        // ── Bảng xử lý tại chỗ (#translateListRun) ─────────────────────────
        const RING_C = 2 * Math.PI * 26;
        const POLL_MS = 2500;
        const IDLE_POLLS_BEFORE_STALL = 4;   // ~10s không video nào chạy → coi là tạm dừng
        const STATUS_LABEL = { pending: 'Chờ', done: 'Xong', error: 'Lỗi' };
        let pollTimer = null;
        let pollToken = 0;
        let idlePolls = 0;
        let lastSignature = '';
        let lastCurrentId = null;
        let userStopped = false;

        const show = (node, on) => { if (node) node.classList.toggle('hidden', !on); };
        const refreshBatchList = () => {
            if (typeof loadLinkedInTranslateCourses === 'function') loadLinkedInTranslateCourses();
        };

        function setRunState(state) { el.run.dataset.state = state; }

        function setRing(pct, label = `${pct}%`) {
            el.runRing.style.strokeDashoffset = String(RING_C * (1 - Math.min(100, Math.max(0, pct)) / 100));
            say(el.runPct, label);
        }

        function setButtonBusy(busy) {
            el.importBtn.disabled = busy;
            el.importBtn.classList.toggle('is-loading', busy);
            el.importBtn.setAttribute('aria-busy', busy ? 'true' : 'false');
        }

        function openRun() {
            el.run.classList.remove('hidden');
            el.run.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        }

        /** Hiệu ứng xuất hiện so le chỉ chạy ở lần vẽ đầu, không nháy lại mỗi lần poll. */
        function playEnter() {
            el.runList.classList.add('is-fresh');
            setTimeout(() => el.runList.classList.remove('is-fresh'), 1200);
        }

        function renderCoverage(rows) {
            el.runList.innerHTML = rows.map((r, i) => `
                <li class="tl-run-item ${r.blocked ? 'is-error' : 'is-done'}" style="--i:${i}">
                    <span class="tl-run-dot" aria-hidden="true"></span>
                    <span class="tl-run-title">${esc(r.title)}</span>
                    <span class="tl-run-cov" title="${r.provided}/${r.expected} dòng">
                        <span class="tl-run-cov-bar"><span style="width:${Math.round(r.ratio * 100)}%"></span></span>
                        ${r.provided}/${r.expected}
                    </span>
                </li>`).join('');
            playEnter();
        }

        function renderLectures(lectures) {
            const signature = lectures.map((l) => `${l.status}:${Math.round(l.current_progress || 0)}:${l.error || ''}`).join('|');
            if (signature === lastSignature) return;
            const first = !lastSignature;
            lastSignature = signature;
            el.runList.innerHTML = lectures.map((l, i) => {
                const status = l.status || 'pending';
                const badge = status === 'running'
                    ? `${Math.round(Number(l.current_progress) || 0)}%`
                    : (STATUS_LABEL[status] || status);
                return `<li class="tl-run-item is-${esc(status)}" style="--i:${i}"${status === 'running' ? ' data-current' : ''}>
                    <span class="tl-run-dot" aria-hidden="true"></span>
                    <span class="tl-run-title">${esc(l.title || l.lecture_id || 'Video')}</span>
                    <span class="tl-run-badge">${esc(badge)}</span>
                    ${l.error ? `<span class="tl-run-err">${esc(l.error)}</span>` : ''}
                </li>`;
            }).join('');
            if (first) playEnter();
        }

        /** Cuộn danh sách (không cuộn cả trang) tới video đang chạy, chỉ khi đổi video. */
        function followCurrent(current) {
            const id = current ? current.lecture_id : null;
            if (!id || id === lastCurrentId) return;
            lastCurrentId = id;
            const row = el.runList.querySelector('[data-current]');
            if (row) el.runList.scrollTo({ top: Math.max(0, row.offsetTop - el.runList.clientHeight / 2), behavior: 'smooth' });
        }

        function renderRun(state) {
            const lectures = state.lectures || [];
            const s = summarizeRun(state);
            setRing(s.pct);
            say(el.runSub, [
                `${s.done}/${s.total} video xong`,
                s.running ? 'đang chạy 1' : '',
                s.pending ? `${s.pending} chờ` : '',
                s.error ? `${s.error} lỗi` : '',
            ].filter(Boolean).join(' · '));
            renderLectures(lectures);

            if (s.finished) {
                setRunState(s.error ? 'partial' : 'done');
                say(el.runPhase, s.error
                    ? `Xong ${s.done}/${s.total} video — ${s.error} video lỗi`
                    : `🎉 Đã lồng tiếng xong cả ${s.total} video`);
                show(el.runNow, false);
                show(el.runCancelBtn, false);
                show(el.runResumeBtn, s.error > 0);
                return s;
            }
            if (s.current) {
                idlePolls = 0;
                setRunState('running');
                say(el.runPhase, `Đang lồng tiếng video ${lectures.indexOf(s.current) + 1}/${s.total}`);
                say(el.runNowTitle, s.current.title || s.current.lecture_id || 'Video');
                say(el.runNowMsg, s.current.current_message || 'Đang xử lý…');
                el.runNowBar.style.transform = `scaleX(${Math.min(100, Math.max(0, Number(s.current.current_progress) || 0)) / 100})`;
                show(el.runNow, true);
                show(el.runCancelBtn, true);
                show(el.runResumeBtn, false);
                followCurrent(s.current);
                return s;
            }
            idlePolls += 1;
            show(el.runNow, false);
            const stalled = userStopped || idlePolls >= IDLE_POLLS_BEFORE_STALL;
            setRunState(stalled ? 'stalled' : 'starting');
            say(el.runPhase, userStopped
                ? '⏸ Đã dừng lô — bấm "Tiếp tục" để chạy nốt các video còn lại'
                : stalled
                    ? '⏸ Lô đang tạm dừng (có thể server vừa khởi động lại)'
                    : 'Bản dịch hợp lệ — đang khởi động lô…');
            show(el.runCancelBtn, !stalled);
            show(el.runResumeBtn, stalled);
            return s;
        }

        async function pollRun(token) {
            if (token !== pollToken || !batchId) return;
            try {
                const response = await fetch(`/api/linkedin-learning/translate-batch/${encodeURIComponent(batchId)}`);
                const data = await response.json().catch(() => ({}));
                if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Không đọc được tiến độ lô.');
                if (token !== pollToken) return;
                if (renderRun(data).finished) {
                    notify('Lô lồng tiếng đã chạy xong!');
                    refreshBatchList();
                    return;
                }
            } catch (err) {
                if (token !== pollToken) return;
                say(el.runSub, `⚠️ ${err.message} — đang thử lại…`);
            }
            pollTimer = setTimeout(() => pollRun(token), POLL_MS);
        }

        function stopTracking() {
            pollToken += 1;
            clearTimeout(pollTimer);
        }

        function startTracking() {
            stopTracking();
            idlePolls = 0;
            lastSignature = '';
            lastCurrentId = null;
            openRun();
            pollRun(pollToken);
        }

        function resetRun(phase, sub) {
            stopTracking();
            userStopped = false;
            lastSignature = '';
            el.runList.innerHTML = '';
            show(el.runNow, false);
            show(el.runCancelBtn, false);
            show(el.runResumeBtn, false);
            setRing(0, '');
            say(el.runPhase, phase);
            say(el.runSub, sub || '');
        }

        async function importBatch() {
            if (!batchId) { say(el.importStatus, 'Bấm "Xuất file phụ đề gộp" ở Bước 1 trước (xuất lại cùng danh sách không mất tiến độ).'); return; }
            const translation = (el.importInput.value || '').trim();
            if (!translation) { say(el.importStatus, 'Dán bản dịch hoặc chọn file bản dịch trước đã.'); return; }
            say(el.importStatus, '');
            setButtonBusy(true);
            resetRun('Đang đối chiếu bản dịch với từng video…', `${translation.split('\n').filter((l) => l.trim()).length} dòng bản dịch`);
            setRunState('checking');
            openRun();
            try {
                const response = await fetch(`/api/translate-batch/${encodeURIComponent(batchId)}/import`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ translation }),
                });
                const data = await response.json().catch(() => ({}));
                if (response.status === 422) {
                    const rows = coverageRows((data.detail || {}).lectures);
                    const blocked = rows.filter((r) => r.blocked).length;
                    const provided = rows.reduce((a, r) => a + r.provided, 0);
                    const expected = rows.reduce((a, r) => a + r.expected, 0);
                    setRunState('blocked');
                    setRing(expected ? Math.round((provided / expected) * 100) : 0);
                    say(el.runPhase, '❌ Bản dịch thiếu quá nhiều dòng — chưa lồng tiếng video nào');
                    say(el.runSub, `${blocked} video thiếu hơn 20% số dòng (tô đỏ). Sửa bản dịch rồi bấm Nhập lại.`);
                    renderCoverage(rows);
                    return;
                }
                if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Nhập bản dịch thất bại.');
                setRunState('starting');
                say(el.runPhase, data.status === 'already_running'
                    ? 'Lô đang chạy — đã cập nhật bản dịch'
                    : 'Bản dịch hợp lệ — đang khởi động lô…');
                notify('Đã bắt đầu lồng tiếng cả lô!');
                refreshBatchList();
                startTracking();
            } catch (err) {
                setRunState('error');
                say(el.runPhase, `❌ ${err.message}`);
                say(el.runSub, '');
            } finally {
                setButtonBusy(false);
            }
        }

        async function postBatchAction(action) {
            const response = await fetch(`/api/translate-batch/${encodeURIComponent(batchId)}/${action}`, { method: 'POST' });
            const data = await response.json().catch(() => ({}));
            return { response, data };
        }

        async function cancelRun() {
            if (!batchId) return;
            el.runCancelBtn.disabled = true;
            say(el.runPhase, 'Đang dừng lô…');
            try {
                const { response, data } = await postBatchAction('cancel');
                if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Không dừng được lô.');
                userStopped = true;
                refreshBatchList();
            } catch (err) {
                say(el.runSub, `⚠️ ${err.message}`);
            } finally {
                el.runCancelBtn.disabled = false;
            }
        }

        async function resumeRun() {
            if (!batchId) return;
            el.runResumeBtn.disabled = true;
            try {
                const { response, data } = await postBatchAction('resume');
                // 409 = lô vẫn đang chạy → chỉ cần theo dõi tiếp.
                if (!response.ok && response.status !== 409) {
                    throw new Error(typeof data.detail === 'string' ? data.detail : 'Không tiếp tục được lô.');
                }
                userStopped = false;
                setRunState('starting');
                say(el.runPhase, 'Đang tiếp tục lô…');
                show(el.runResumeBtn, false);
                refreshBatchList();
                startTracking();
            } catch (err) {
                say(el.runSub, `⚠️ ${err.message}`);
            } finally {
                el.runResumeBtn.disabled = false;
            }
        }

        el.urls.addEventListener('input', refreshCount);
        el.outlineBtn.addEventListener('click', loadOutline);
        el.addSelectedBtn.addEventListener('click', addSelected);
        el.outline.addEventListener('change', (event) => {
            const box = event.target;
            if (!box.matches('input[data-tl-lesson]')) return;
            // Tick cả lesson = chọn mọi video CHƯA lồng tiếng (bài đã xong vẫn tick tay được).
            box.closest('fieldset').querySelectorAll('input[data-tl-row]').forEach((row) => {
                row.checked = box.checked && row.dataset.tlDone !== '1';
            });
        });
        el.exportBtn.addEventListener('click', exportBatch);
        el.copyBtn.addEventListener('click', copyExport);
        el.downloadBtn.addEventListener('click', downloadExport);
        el.chatgptBtn.addEventListener('click', () => {
            if (!batchId) return;
            // Extension đọc #dub-batch=<id> trên chatgpt.com và tự lấy các đợt từ server.
            window.open(chatgptBatchUrl(batchId), '_blank', 'noopener');
            el.chatgptHint.classList.remove('hidden');
        });
        el.importBtn.addEventListener('click', importBatch);
        el.runCancelBtn.addEventListener('click', cancelRun);
        el.runResumeBtn.addEventListener('click', resumeRun);
        el.importFileBtn.addEventListener('click', () => el.importFile.click());
        el.importFile.addEventListener('change', async () => {
            const file = el.importFile.files && el.importFile.files[0];
            if (!file) return;
            el.importInput.value = await file.text();
            say(el.importStatus, `📂 Đã nạp ${file.name} — bấm "Nhập & bắt đầu".`);
            el.importFile.value = '';
        });
        refreshCount();
    }

    return {
        parseUrlLines, appendUrls, flattenOutline, suggestTitle, findOutlineUrl, chatgptBatchUrl,
        summarizeRun, coverageRows, mount,
    };
}));
