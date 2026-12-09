/* ═══════════════════════════════════════════════════════════════
   ui.js — App shell layer (tabs, theme, toast, health, running-dot)
   Loaded AFTER app.js. Chỉ chứa hành vi shell mới; không đụng vào
   logic pipeline/SSE trong app.js.
   ═══════════════════════════════════════════════════════════════ */
(function () {
    'use strict';

    const TAB_STORAGE_KEY = 'udemy-dubber:ui-tab';
    const THEME_STORAGE_KEY = 'udemy-dubber:theme';
    const SIDECAR_HEALTH_URL = 'http://127.0.0.1:8898/healthz';
    const HEALTH_POLL_MS = 30000;

    // ── Tab controller ──────────────────────────────────────────
    const tabButtons = Array.from(document.querySelectorAll('.tab-btn[data-tab]'));
    const panels = {
        workspace: document.getElementById('panel-workspace'),
        audiobook: document.getElementById('panel-audiobook'),
        courses: document.getElementById('panel-courses'),
        history: document.getElementById('panel-history'),
        learning: document.getElementById('panel-learning'),
        settings: document.getElementById('panel-settings'),
    };

    // `subtab` (tuỳ chọn) mở thẳng một mục con của trang đích, ví dụ
    // goTo('courses', 'udemy'); batch-view-ui.js gắn uiShell.showSubtab.
    function goTo(name, subtab) {
        if (!panels[name]) return;
        tabButtons.forEach(btn => {
            const active = btn.dataset.tab === name;
            btn.classList.toggle('is-active', active);
            btn.setAttribute('aria-selected', active ? 'true' : 'false');
            btn.tabIndex = active ? 0 : -1;
        });
        Object.entries(panels).forEach(([key, panel]) => {
            if (panel) panel.classList.toggle('is-active', key === name);
        });
        try { localStorage.setItem(TAB_STORAGE_KEY, name); } catch (e) { /* ignore */ }
        if (subtab && window.uiShell && window.uiShell.showSubtab) window.uiShell.showSubtab(name, subtab);
    }

    tabButtons.forEach(btn => {
        btn.addEventListener('click', () => goTo(btn.dataset.tab));
    });

    // Điều hướng bàn phím theo chuẩn WAI-ARIA tabs. Thanh điều hướng nằm dọc
    // trên màn hình rộng và nằm ngang ở đáy trên điện thoại, nên nhận cả hai trục.
    const tablist = document.querySelector('.tab-nav');
    if (tablist) {
        tablist.addEventListener('keydown', (e) => {
            const idx = tabButtons.findIndex(b => b.classList.contains('is-active'));
            let next = -1;
            if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = (idx + 1) % tabButtons.length;
            else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = (idx - 1 + tabButtons.length) % tabButtons.length;
            else if (e.key === 'Home') next = 0;
            else if (e.key === 'End') next = tabButtons.length - 1;
            if (next >= 0) {
                e.preventDefault();
                goTo(tabButtons[next].dataset.tab);
                tabButtons[next].focus();
            }
        });
    }

    // Khôi phục tab đã chọn lần trước
    try {
        const saved = localStorage.getItem(TAB_STORAGE_KEY);
        if (saved && panels[saved]) goTo(saved);
    } catch (e) { /* ignore */ }

    window.uiShell = { goTo };

    // ── Running-dot: theo dõi progressCard qua MutationObserver ──
    // restoreActiveJob/showProgress un-hide progressCard; observer bắt
    // được thay đổi class mà không cần sửa các hàm frozen trong app.js.
    const progressCard = document.getElementById('progressCard');
    const runningDot = document.getElementById('tabRunningDot');
    if (progressCard && runningDot) {
        const syncDot = () => {
            const running = !progressCard.classList.contains('hidden');
            runningDot.classList.toggle('hidden', !running);
            if (running && !panels.audiobook?.classList.contains('is-active')) goTo('workspace');
        };
        new MutationObserver(syncDot).observe(progressCard, { attributes: true, attributeFilter: ['class'] });
        syncDot();
    }

    // ── Theme toggle ─────────────────────────────────────────────
    const themeBtn = document.getElementById('themeToggleBtn');
    const themeColorMeta = document.querySelector('meta[name="theme-color"]');
    const THEME_COLORS = { light: '#f4f0e8', dark: '#111512' };
    const currentTheme = () => (document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light');
    const syncThemeColor = () => {
        if (themeColorMeta) themeColorMeta.setAttribute('content', THEME_COLORS[currentTheme()]);
    };
    syncThemeColor();
    if (themeBtn) {
        themeBtn.addEventListener('click', () => {
            const next = currentTheme() === 'light' ? 'dark' : 'light';
            document.documentElement.dataset.theme = next;
            syncThemeColor();
            try { localStorage.setItem(THEME_STORAGE_KEY, next); } catch (e) { /* ignore */ }
        });
    }

    // ── Toast engine ─────────────────────────────────────────────
    const toastRegion = document.getElementById('toastRegion');

    function showToast(message, type) {
        if (!toastRegion) { alert(message); return; }
        const el = document.createElement('div');
        el.className = 'toast' + (type ? ` toast-${type}` : '');
        el.textContent = String(message == null ? '' : message);
        toastRegion.appendChild(el);
        // Giữ tối đa 4 toast trên màn hình
        while (toastRegion.children.length > 4) toastRegion.removeChild(toastRegion.firstChild);
        const ttl = type === 'error' ? 8000 : 4500;
        setTimeout(() => {
            el.classList.add('toast-leaving');
            setTimeout(() => el.remove(), 300);
        }, ttl);
    }

    window.__toast = showToast;

    // ── Health indicator (delivery sidecar, port 8898) ───────────
    const healthDot = document.getElementById('healthDot');
    const healthLabel = document.getElementById('healthLabel');
    const healthWrap = document.getElementById('healthIndicator');

    async function pollHealth() {
        if (!healthDot) return;
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 3000);
        try {
            const res = await fetch(SIDECAR_HEALTH_URL, { signal: controller.signal });
            const ok = res.ok;
            healthDot.className = 'health-dot ' + (ok ? 'ok' : 'down');
            if (healthLabel) healthLabel.textContent = ok ? 'Kênh phát sẵn sàng' : 'Kênh phát lỗi';
            if (healthWrap) healthWrap.title = ok
                ? 'Kênh phát âm thanh cho tiện ích (sidecar, cổng 8898): đang chạy'
                : 'Kênh phát âm thanh cho tiện ích (sidecar, cổng 8898): trả lời lỗi';
        } catch (e) {
            // Sidecar tắt là trạng thái bình thường — chỉ đổi màu chấm, không báo nổi
            healthDot.className = 'health-dot down';
            if (healthLabel) healthLabel.textContent = 'Kênh phát tắt';
            if (healthWrap) healthWrap.title = 'Kênh phát âm thanh (sidecar, cổng 8898) không chạy — tiện ích sẽ dùng cổng chính, chậm hơn khi máy đang lồng tiếng';
        } finally {
            clearTimeout(timer);
        }
    }

    pollHealth();
    setInterval(pollHealth, HEALTH_POLL_MS);

    // ── Ghi nhớ cấu hình gần nhất (không gồm URL/cookie/file) ────
    const CONFIG_STORAGE_KEY = 'udemy-dubber:last-config';

    const CHECKBOX_FIELDS = [
        'aiAutoCheck', 'useCacheCheck', 'createQuizCheck', 'forceRebuildLiveSyncCheck',
        'processWholeCourseCheck', 'autoTranslateCheck', 'cloneVoiceCheck',
        'multiVoiceCastCheckbox', 'subtitleAiDirectorCheck', 'subtitleShowEnglishCheck',
    ];
    const SELECT_FIELDS = [
        'ttsEngineSelect', 'voiceSelect', 'contentModeSelect', 'voiceCastModeSelect',
        'voiceCastStrictnessSelect', 'voiceFallbackSelect', 'subtitleModeSelect',
        'subtitleStyleSelect', 'subtitleEffectSelect', 'subtitlePositionSelect',
        'subtitleIntensitySelect',
    ];
    const RANGE_FIELDS = ['emphasisRange', 'subtitleFontSizeRange'];
    const COLOR_FIELDS = ['subtitlePrimaryColor', 'subtitleEmphasisColor', 'subtitleOutlineColor'];

    function readConfigSnapshot() {
        const snap = { checkboxes: {}, selects: {}, ranges: {}, colors: {} };
        CHECKBOX_FIELDS.forEach(id => {
            const el = document.getElementById(id);
            if (el) snap.checkboxes[id] = el.checked;
        });
        SELECT_FIELDS.forEach(id => {
            const el = document.getElementById(id);
            if (el && el.value) snap.selects[id] = el.value;
        });
        RANGE_FIELDS.forEach(id => {
            const el = document.getElementById(id);
            if (el) snap.ranges[id] = el.value;
        });
        COLOR_FIELDS.forEach(id => {
            const el = document.getElementById(id);
            if (el) snap.colors[id] = el.value;
        });
        const outputMode = document.querySelector('input[name="output_mode"]:checked');
        if (outputMode) snap.outputMode = outputMode.value;
        return snap;
    }

    function saveConfigSnapshot() {
        try {
            localStorage.setItem(CONFIG_STORAGE_KEY, JSON.stringify(readConfigSnapshot()));
        } catch (e) { /* ignore */ }
    }

    function applySelectValue(el, value, attemptsLeft) {
        if (!el) return;
        const hasOption = Array.from(el.options).some(o => o.value === value);
        if (hasOption) {
            el.value = value;
            el.dispatchEvent(new Event('change', { bubbles: true }));
            return;
        }
        // Các select như voiceSelect/voiceFallbackSelect nạp option bất đồng bộ
        // (loadVoices/loadTtsSettings) — thử lại vài lần trước khi bỏ qua.
        if (attemptsLeft > 0) {
            setTimeout(() => applySelectValue(el, value, attemptsLeft - 1), 300);
        }
    }

    function restoreConfigSnapshot() {
        let snap;
        try {
            const raw = localStorage.getItem(CONFIG_STORAGE_KEY);
            if (!raw) return;
            snap = JSON.parse(raw);
        } catch (e) { return; }
        if (!snap || typeof snap !== 'object') return;

        Object.entries(snap.checkboxes || {}).forEach(([id, checked]) => {
            const el = document.getElementById(id);
            if (!el || el.checked === checked) return;
            el.checked = checked;
            el.dispatchEvent(new Event('change', { bubbles: true }));
        });
        Object.entries(snap.selects || {}).forEach(([id, value]) => {
            applySelectValue(document.getElementById(id), value, 8);
        });
        Object.entries(snap.ranges || {}).forEach(([id, value]) => {
            const el = document.getElementById(id);
            if (!el) return;
            el.value = value;
            el.dispatchEvent(new Event('input', { bubbles: true }));
        });
        Object.entries(snap.colors || {}).forEach(([id, value]) => {
            const el = document.getElementById(id);
            if (el) el.value = value;
        });
        if (snap.outputMode && window.setOutputMode) {
            window.setOutputMode(snap.outputMode);
        }
    }

    // Khôi phục ngay khi shell nạp; các select động (giọng nói...) tự retry.
    restoreConfigSnapshot();

    // Lưu lại mỗi khi người dùng đổi bất kỳ trường cấu hình nào, và khi submit job.
    const configFieldIds = [...CHECKBOX_FIELDS, ...SELECT_FIELDS, ...RANGE_FIELDS, ...COLOR_FIELDS];
    configFieldIds.forEach(id => {
        const el = document.getElementById(id);
        if (el) el.addEventListener('change', saveConfigSnapshot);
    });
    document.querySelectorAll('input[name="output_mode"]').forEach(el => {
        el.addEventListener('change', saveConfigSnapshot);
    });
    const dubFormEl = document.getElementById('dubForm');
    if (dubFormEl) dubFormEl.addEventListener('submit', saveConfigSnapshot);

    // ── Modal: đóng bằng phím Escape / click nền ─────────────────
    document.addEventListener('keydown', (e) => {
        if (e.key !== 'Escape') return;
        document.querySelectorAll('.modal-backdrop:not(.hidden)').forEach(m => m.classList.add('hidden'));
    });

    document.querySelectorAll('.modal-backdrop').forEach(backdrop => {
        backdrop.addEventListener('mousedown', (e) => {
            if (e.target === backdrop) backdrop.classList.add('hidden');
        });
    });
})();
