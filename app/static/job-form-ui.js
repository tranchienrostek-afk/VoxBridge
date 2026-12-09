/*
 * job-form-ui.js — hành vi trình bày của biểu mẫu lồng tiếng.
 *
 * Nạp SAU app.js và ui.js. Không tự gửi gì lên máy chủ: app.js vẫn đọc
 * #aiAutoCheck và #autoTranslateCheck khi tạo việc. Ở đây chỉ có ba thứ:
 *   1. Nhóm "Cách dịch" ba lựa chọn, điều khiển hai ô đánh dấu gốc.
 *   2. Nhãn nguồn hiện trong ô link (Udemy, YouTube, bài đọc…).
 *   3. Dòng tóm tắt lựa chọn hiện tại của nhóm "Giọng đọc & phong cách".
 *
 * Phần thuần (không DOM) export kiểu UMD để `node --test` require trực tiếp.
 */
(function initJobFormUi(root, factory) {
    const api = factory();
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
    root.VDJobFormUi = api;
    if (typeof document !== 'undefined') api.mount(document, root);
})(typeof globalThis !== 'undefined' ? globalThis : window, function factory() {
    'use strict';

    const TRANSLATE_MODES = ['ai', 'manual', 'google'];

    /** Hai ô đánh dấu gốc -> lựa chọn đang hiện. "AI tự lo" thắng khi cả hai cùng bật. */
    function translateModeFromFlags(flags) {
        if (flags && flags.aiAuto) return 'ai';
        return flags && flags.autoTranslate ? 'google' : 'manual';
    }

    /**
     * Lựa chọn -> giá trị cần đặt cho hai ô gốc. `null` nghĩa là giữ nguyên:
     * khi chọn AI, giao diện cũ cũng không đụng tới ô Google (nó chỉ bị ẩn).
     */
    function flagsForTranslateMode(mode) {
        if (mode === 'ai') return { aiAuto: true, autoTranslate: null };
        if (mode === 'google') return { aiAuto: false, autoTranslate: true };
        return { aiAuto: false, autoTranslate: false };
    }

    /** Lựa chọn kế tiếp khi bấm phím mũi tên trong nhóm (đi vòng). */
    function nextTranslateMode(mode, step) {
        const index = Math.max(0, TRANSLATE_MODES.indexOf(mode));
        const count = TRANSLATE_MODES.length;
        return TRANSLATE_MODES[(index + step + count) % count];
    }

    /**
     * Nhãn nguồn cho ô link. `platform` là kết quả detectPlatform();
     * `isReading` = khung bài đọc đang hiện cho link này.
     * Trả về null khi chưa có gì đáng hiện (ô trống, link đang gõ dở).
     */
    function describeSource(platform, isReading) {
        if (!platform || platform.name === 'empty') return null;
        if (isReading) {
            return {
                text: platform.label ? `${platform.label} · bài đọc` : 'Trang web chữ',
                kind: 'reading',
            };
        }
        if (!platform.label) return null;
        return { text: platform.label, kind: 'video' };
    }

    /** Dòng tóm tắt cho nhóm gập giọng đọc, ghép từ các nhãn đang chọn. */
    function summarizeVoiceGroup(state) {
        if (state.aiAuto) return 'AI tự chọn giọng và cách đọc';
        const parts = [state.engineLabel];
        if (state.engine === 'vieneu') {
            parts.push(state.cloneVoice ? 'bắt chước giọng gốc' : (state.voiceLabel || 'giọng mặc định'));
        }
        if (state.contentModeLabel) parts.push(state.contentModeLabel);
        return parts.filter(Boolean).join(' · ');
    }

    /** Bỏ phần chú thích trong ngoặc và sau dấu gạch dài của nhãn <option>. */
    function shortLabel(text) {
        return String(text || '').split(/\s[—(]/)[0].replace(/^-+\s*|\s*-+$/g, '').trim();
    }

    function selectedText(select) {
        if (!select || select.selectedIndex < 0) return '';
        return shortLabel(select.options[select.selectedIndex].textContent);
    }

    function mountTranslateMode(doc) {
        const group = doc.getElementById('translateModeGroup');
        const aiAuto = doc.getElementById('aiAutoCheck');
        const autoTranslate = doc.getElementById('autoTranslateCheck');
        if (!group || !aiAuto || !autoTranslate) return;
        const choices = Array.from(group.querySelectorAll('[data-translate-mode]'));

        const currentMode = () => translateModeFromFlags({ aiAuto: aiAuto.checked, autoTranslate: autoTranslate.checked });

        function render() {
            const mode = currentMode();
            choices.forEach((choice) => {
                const active = choice.dataset.translateMode === mode;
                choice.setAttribute('aria-checked', active ? 'true' : 'false');
                choice.tabIndex = active ? 0 : -1;
            });
        }

        function setCheckbox(box, value) {
            if (value === null || box.checked === value) return;
            box.checked = value;
            box.dispatchEvent(new Event('change', { bubbles: true }));
        }

        function choose(mode, focus) {
            const flags = flagsForTranslateMode(mode);
            setCheckbox(aiAuto, flags.aiAuto);
            setCheckbox(autoTranslate, flags.autoTranslate);
            render();
            if (focus) {
                const target = choices.find((choice) => choice.dataset.translateMode === mode);
                if (target) target.focus();
            }
        }

        choices.forEach((choice) => {
            choice.addEventListener('click', () => choose(choice.dataset.translateMode, false));
        });
        group.addEventListener('keydown', (event) => {
            const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
            if (!step) return;
            event.preventDefault();
            choose(nextTranslateMode(currentMode(), step), true);
        });
        // ui.js khôi phục cấu hình lần trước bằng cách đặt ô gốc rồi bắn "change".
        aiAuto.addEventListener('change', render);
        autoTranslate.addEventListener('change', render);
        render();
    }

    function mountSourceChip(doc, root) {
        const chip = doc.getElementById('platformChip');
        const urlInput = doc.getElementById('urlInput');
        const readingPanel = doc.getElementById('readingPanel');
        const platforms = root.VDPlatforms;
        if (!chip || !urlInput || !platforms) return;

        function render() {
            const isReading = Boolean(readingPanel) && !readingPanel.classList.contains('hidden');
            const source = describeSource(platforms.detectPlatform(urlInput.value), isReading);
            chip.classList.toggle('hidden', !source);
            if (!source) return;
            chip.textContent = source.text;
            chip.dataset.kind = source.kind;
        }

        urlInput.addEventListener('input', render);
        urlInput.addEventListener('change', render);
        // reading-dub.js bật/tắt khung bài đọc sau sự kiện input, và app.js có thể gán lại ô link
        // mà không bắn sự kiện: đọc lại mỗi khi khung bài đọc đổi lớp hoặc biểu mẫu hiện ra.
        if (typeof MutationObserver !== 'undefined') {
            const observer = new MutationObserver(render);
            [readingPanel, doc.getElementById('formCard')].forEach((node) => {
                if (node) observer.observe(node, { attributes: true, attributeFilter: ['class'] });
            });
        }
        render();
    }

    function mountVoiceSummary(doc) {
        const note = doc.getElementById('voiceGroupNote');
        const engine = doc.getElementById('ttsEngineSelect');
        const voice = doc.getElementById('voiceSelect');
        const contentMode = doc.getElementById('contentModeSelect');
        const cloneVoice = doc.getElementById('cloneVoiceCheck');
        const aiAuto = doc.getElementById('aiAutoCheck');
        if (!note || !engine) return;

        function render() {
            note.textContent = summarizeVoiceGroup({
                aiAuto: Boolean(aiAuto && aiAuto.checked),
                engine: engine.value,
                engineLabel: selectedText(engine),
                voiceLabel: voice && voice.value ? selectedText(voice) : '',
                cloneVoice: Boolean(cloneVoice && cloneVoice.checked),
                contentModeLabel: contentMode && contentMode.value !== 'default' ? selectedText(contentMode) : '',
            });
        }

        [engine, voice, contentMode, cloneVoice, aiAuto].forEach((element) => {
            if (element) element.addEventListener('change', render);
        });
        // Danh sách giọng nạp bất đồng bộ (loadVoices) rồi mới có nhãn để hiện.
        if (voice && typeof MutationObserver !== 'undefined') {
            new MutationObserver(render).observe(voice, { childList: true });
        }
        render();
    }

    function mount(doc, root) {
        mountTranslateMode(doc);
        mountSourceChip(doc, root);
        mountVoiceSummary(doc);
    }

    return {
        TRANSLATE_MODES,
        translateModeFromFlags,
        flagsForTranslateMode,
        nextTranslateMode,
        describeSource,
        summarizeVoiceGroup,
        shortLabel,
        mount,
    };
});
