// Bước 3 của thẻ "Dịch theo danh sách video / module": ảnh sketchnote từng
// video + video bài giảng (giọng Việt đã lồng + camera chạy trên ảnh).
//  - "Vẽ sketchnote bằng ChatGPT" mở https://chatgpt.com/#dub-sketch=<id>;
//    extension (chatgpt-sketchnote.js) vẽ từng ảnh rồi gửi về server.
//  - 📤 trên từng bài: tự tải ảnh lên (ảnh tự vẽ / ảnh ChatGPT tải tay).
//  - "Tạo video bài giảng": server ghi brief.json, trả prompt để dán vào
//    Claude Code; Claude dựng video theo skill sketchnote-lecture-video.
// Phần thuần export kiểu UMD cho node --test.
(function (root, factory) {
    const api = factory();
    if (typeof module === 'object' && module.exports) module.exports = api;
    if (typeof document !== 'undefined') api.mount();
}(typeof window !== 'undefined' ? window : globalThis, function () {
    'use strict';

    const AUTO_REFRESH_MS = 20000;
    const MAX_UPLOAD_BYTES = 20 * 1024 * 1024;

    function chatgptSketchUrl(batchId) {
        return `https://chatgpt.com/#dub-sketch=${encodeURIComponent(batchId)}`;
    }

    /** Lô theo danh sách link (id "list-…"), mới nhất trước. */
    function listBatchOptions(courses) {
        return (courses || [])
            .filter((c) => String(c.course_id || '').startsWith('list-'))
            .sort((a, b) => String(b.updated_at || '').localeCompare(String(a.updated_at || '')))
            .map((c) => ({ id: c.course_id, label: `${c.course_title || c.course_id} — ${c.done || 0}/${c.total_videos || 0} video xong` }));
    }

    function summarize(lectures) {
        const rows = lectures || [];
        return {
            total: rows.length,
            images: rows.filter((l) => l.has_image).length,
            dubbed: rows.filter((l) => l.dubbed).length,
            ready: rows.filter((l) => l.has_image && l.dubbed).length,
            videos: rows.filter((l) => l.has_video).length,
        };
    }

    function mount() {
        const $ = (id) => document.getElementById(id);
        const section = $('sketchLectureSection');
        if (!section) return;
        const el = {
            select: $('sketchBatchSelect'),
            refreshBtn: $('sketchRefreshBtn'),
            chatgptBtn: $('sketchChatgptBtn'),
            chatgptHint: $('sketchChatgptHint'),
            briefBtn: $('sketchBriefBtn'),
            status: $('sketchStatus'),
            grid: $('sketchGrid'),
            file: $('sketchUploadFile'),
            promptBox: $('sketchPromptBox'),
            prompt: $('sketchPromptOutput'),
            promptCopyBtn: $('sketchPromptCopyBtn'),
        };
        const esc = (v) => (typeof escapeHtml === 'function' ? escapeHtml(v) : String(v ?? '').replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`));
        const say = (msg) => { el.status.textContent = msg || ''; };
        const batchId = () => el.select.value || null;
        const base = () => `/api/translate-batch/${encodeURIComponent(batchId())}`;
        let uploadOrder = null;
        let timer = null;
        let last = null;

        async function loadBatches(selectId) {
            try {
                const response = await fetch('/api/translate-batch');
                const data = await response.json();
                const options = listBatchOptions(data.courses);
                const keep = selectId || el.select.value;
                el.select.innerHTML = options.length
                    ? options.map((o) => `<option value="${esc(o.id)}">${esc(o.label)}</option>`).join('')
                    : '<option value="">— Chưa có lô nào: xuất danh sách ở Bước 1 trước —</option>';
                if (keep && options.some((o) => o.id === keep)) el.select.value = keep;
                await loadSketches();
            } catch (err) {
                say(`❌ Không tải được danh sách lô: ${err.message}`);
            }
        }

        function card(lecture) {
            const id = batchId();
            const img = lecture.has_image
                ? `<a href="${base()}/sketchnotes/${lecture.order}/image" target="_blank" rel="noopener">
                     <img loading="lazy" alt="Sketchnote bài ${lecture.order}" src="${base()}/sketchnotes/${lecture.order}/image?v=${lecture.image_version}"></a>`
                : '<div class="sketch-empty">Chưa có ảnh</div>';
            const video = lecture.has_video
                ? `<a class="btn-ghost" href="${base()}/sketchnotes/${lecture.order}/video" target="_blank" rel="noopener">Xem video</a>` : '';
            return `<figure class="sketch-card" data-batch="${esc(id)}">
                ${img}
                <figcaption><b>${lecture.order}.</b> ${esc(lecture.title || '')}
                  <span class="sketch-badges">${lecture.dubbed ? 'đã lồng tiếng' : 'chưa lồng tiếng'}</span></figcaption>
                <div class="sketch-actions">
                  <button type="button" class="btn-ghost" data-sketch-upload="${lecture.order}" title="Tải ảnh của bạn lên cho bài này">Tải ảnh lên</button>
                  <button type="button" class="btn-ghost" data-sketch-prompt="${lecture.order}" title="Sao chép câu lệnh vẽ sketchnote để tự dán vào ChatGPT/Gemini">Chép câu lệnh</button>
                  ${video}
                </div></figure>`;
        }

        async function loadSketches() {
            if (!batchId()) { el.grid.innerHTML = ''; say(''); return; }
            try {
                const response = await fetch(`${base()}/sketchnotes`);
                const data = await response.json().catch(() => ({}));
                if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `HTTP ${response.status}`);
                last = data;
                el.grid.innerHTML = data.lectures.map(card).join('');
                const s = summarize(data.lectures);
                say(`🖼 ${s.images}/${s.total} ảnh · 🔊 ${s.dubbed}/${s.total} đã lồng tiếng · 🎬 ${s.videos} video bài giảng`
                    + (data.has_module_video ? ' · có video toàn bộ' : ''));
                el.briefBtn.disabled = s.ready === 0;
                scheduleRefresh(s.images < s.total);
            } catch (err) {
                say(`❌ ${err.message}`);
            }
        }

        function scheduleRefresh(needed) {
            clearTimeout(timer);
            if (needed) timer = setTimeout(() => { if (!document.hidden) loadSketches(); else scheduleRefresh(true); }, AUTO_REFRESH_MS);
        }

        async function uploadFile(file) {
            if (!file || uploadOrder == null) return;
            if (file.size > MAX_UPLOAD_BYTES) { say('❌ Ảnh quá lớn (tối đa 20MB).'); return; }
            const dataUrl = await new Promise((resolve, reject) => {
                const reader = new FileReader();
                reader.onload = () => resolve(reader.result);
                reader.onerror = () => reject(reader.error);
                reader.readAsDataURL(file);
            });
            say(`⏳ Đang tải ảnh cho bài ${uploadOrder}…`);
            const response = await fetch(`${base()}/sketchnotes/${uploadOrder}`, {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ image: dataUrl }),
            });
            const data = await response.json().catch(() => ({}));
            if (!response.ok) { say(`❌ ${typeof data.detail === 'string' ? data.detail : 'Tải ảnh thất bại.'}`); return; }
            await loadSketches();
        }

        async function copyText(text, button, label) {
            try {
                await navigator.clipboard.writeText(text);
                if (button) { button.textContent = 'Đã chép'; setTimeout(() => { button.textContent = label; }, 2000); }
            } catch {
                el.prompt.value = text;
                el.promptBox.classList.remove('hidden');
                el.prompt.select();
            }
        }

        async function makeBrief() {
            el.briefBtn.disabled = true;
            say('⏳ Đang chuẩn bị brief cho Claude Code…');
            try {
                const response = await fetch(`${base()}/lecture-video-brief`, { method: 'POST' });
                const data = await response.json().catch(() => ({}));
                if (!response.ok) {
                    const detail = data.detail || {};
                    throw new Error(typeof detail === 'string' ? detail : detail.message || 'Không tạo được brief.');
                }
                el.prompt.value = data.prompt;
                el.promptBox.classList.remove('hidden');
                say(`✅ ${data.ready.length} bài sẵn sàng dựng video${data.skipped.length ? `, bỏ qua ${data.skipped.length} bài (thiếu ảnh hoặc chưa lồng tiếng)` : ''}. Copy prompt bên dưới và dán vào Claude Code.`);
            } catch (err) {
                say(`❌ ${err.message}`);
            } finally {
                el.briefBtn.disabled = false;
            }
        }

        el.select.addEventListener('change', loadSketches);
        el.refreshBtn.addEventListener('click', () => loadBatches());
        el.chatgptBtn.addEventListener('click', () => {
            if (!batchId()) { say('Chọn một lô trước (hoặc xuất danh sách ở Bước 1).'); return; }
            window.open(chatgptSketchUrl(batchId()), '_blank', 'noopener');
            el.chatgptHint.classList.remove('hidden');
            scheduleRefresh(true);
        });
        el.briefBtn.addEventListener('click', makeBrief);
        el.promptCopyBtn.addEventListener('click', () => copyText(el.prompt.value, el.promptCopyBtn, '📋 Copy prompt cho Claude Code'));
        el.grid.addEventListener('click', (event) => {
            const upload = event.target.closest('[data-sketch-upload]');
            if (upload) { uploadOrder = Number(upload.dataset.sketchUpload); el.file.click(); return; }
            const prompt = event.target.closest('[data-sketch-prompt]');
            if (prompt && last) {
                const lecture = last.lectures.find((l) => l.order === Number(prompt.dataset.sketchPrompt));
                if (lecture) copyText(lecture.prompt, prompt, '📋 Prompt');
            }
        });
        el.file.addEventListener('change', async () => {
            const file = el.file.files && el.file.files[0];
            el.file.value = '';
            try { await uploadFile(file); } catch (err) { say(`❌ ${err.message}`); }
        });
        document.addEventListener('translate-list:batch', (event) => loadBatches(event.detail && event.detail.batchId));
        loadBatches();
    }

    return { chatgptSketchUrl, listBatchOptions, summarize, mount };
}));
