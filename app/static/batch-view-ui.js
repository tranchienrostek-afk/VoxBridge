/*
 * batch-view-ui.js — hành vi trình bày của mục "Khóa học".
 *
 * Nạp SAU app.js và ui.js. Không gọi máy chủ: app.js và translate-list.js vẫn
 * tự nạp và vẽ danh sách. Ở đây chỉ có:
 *   1. Mục con trong một trang (data-subnav / data-subtab / data-subpanel).
 *   2. Lọc thẻ lô theo trạng thái và đếm số lô mỗi trạng thái.
 *
 * Phần thuần (không DOM) export kiểu UMD để `node --test` require trực tiếp.
 */
(function initBatchViewUi(root, factory) {
    const api = factory();
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
    root.VDBatchViewUi = api;
    if (typeof document !== 'undefined') api.mount(document, root);
})(typeof globalThis !== 'undefined' ? globalThis : window, function factory() {
    'use strict';

    const SUBTAB_STORAGE_PREFIX = 'udemy-dubber:subtab:';
    const FILTER_STORAGE_KEY = 'udemy-dubber:batch-filter';
    const FILTERS = ['all', 'running', 'pending', 'done', 'error'];

    /** Mục con cần mở: lựa chọn đã lưu nếu còn tồn tại, không thì mục đầu tiên. */
    function pickSubtab(names, saved) {
        return names.includes(saved) ? saved : names[0];
    }

    /**
     * Đếm lô theo từng bộ lọc. Mỗi phần tử: { status, hasErrors }.
     * "error" gồm cả lô đang chạy/đã xong nhưng có bài lỗi — đúng với luật lọc trong batches.css.
     */
    function countBatches(batches) {
        const counts = { all: batches.length, running: 0, pending: 0, done: 0, error: 0 };
        batches.forEach((batch) => {
            if (['running', 'pending', 'done'].includes(batch.status)) counts[batch.status] += 1;
            if (batch.status === 'error' || batch.hasErrors) counts.error += 1;
        });
        return counts;
    }

    function pickFilter(saved) {
        return FILTERS.includes(saved) ? saved : 'all';
    }

    /**
     * Quãng cần cuộn ngang để mục con đang chọn nằm trong dải mục (0 nếu đã thấy đủ).
     * Hai tham số là {left, right} cùng hệ toạ độ. Màn hình hẹp thì dải mục cuộn ngang,
     * nên nhảy tới một mục bằng lệnh có thể để mục đó nằm khuất bên phải.
     */
    function scrollToReveal(strip, tab) {
        if (tab.left >= strip.left && tab.right <= strip.right) return 0;
        const spare = (strip.right - strip.left) - (tab.right - tab.left);
        return Math.round(tab.left - strip.left - spare / 2);
    }

    function readStorage(storage, key) {
        try { return storage ? storage.getItem(key) : null; } catch (error) { return null; }
    }

    function writeStorage(storage, key, value) {
        try { if (storage) storage.setItem(key, value); } catch (error) { /* chế độ riêng tư: bỏ qua */ }
    }

    function mountSubnav(doc, root, storage) {
        const controllers = {};
        doc.querySelectorAll('[data-subnav]').forEach((nav) => {
            const name = nav.dataset.subnav;
            const buttons = Array.from(nav.querySelectorAll('[data-subtab]'));
            const scope = nav.parentElement;
            const panels = Array.from(scope.querySelectorAll('[data-subpanel]'));
            const names = buttons.map((button) => button.dataset.subtab);

            function reveal() {
                const active = buttons.find((button) => button.classList.contains('is-active'));
                if (active) nav.scrollLeft += scrollToReveal(nav.getBoundingClientRect(), active.getBoundingClientRect());
            }

            function show(target) {
                if (!names.includes(target)) return;
                buttons.forEach((button) => {
                    const active = button.dataset.subtab === target;
                    button.classList.toggle('is-active', active);
                    button.setAttribute('aria-selected', active ? 'true' : 'false');
                    button.tabIndex = active ? 0 : -1;
                });
                panels.forEach((panel) => panel.classList.toggle('is-active', panel.dataset.subpanel === target));
                writeStorage(storage, SUBTAB_STORAGE_PREFIX + name, target);
                reveal();
            }

            buttons.forEach((button) => button.addEventListener('click', () => show(button.dataset.subtab)));
            nav.addEventListener('keydown', (event) => {
                const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
                if (!step) return;
                event.preventDefault();
                const index = buttons.findIndex((button) => button.classList.contains('is-active'));
                const next = buttons[(index + step + buttons.length) % buttons.length];
                show(next.dataset.subtab);
                next.focus();
            });
            show(pickSubtab(names, readStorage(storage, SUBTAB_STORAGE_PREFIX + name)));
            // Trang "Khóa học" đang ẩn thì chưa đo được vị trí: đo lại khi dải mục hiện ra hoặc đổi cỡ.
            if (typeof ResizeObserver !== 'undefined') new ResizeObserver(reveal).observe(nav);
            controllers[name] = show;
        });

        // app.js nhảy thẳng tới một mục con: uiShell.goTo('courses', 'udemy').
        if (root.uiShell) {
            root.uiShell.showSubtab = (name, target) => { if (controllers[name]) controllers[name](target); };
        }
    }

    /**
     * Trạng thái của một huy hiệu từ thuộc tính class, ví dụ
     * "course-status-badge status-running" -> "running". Tên lớp đầu cũng chứa
     * chuỗi "status-", nên chỉ nhận lớp BẮT ĐẦU bằng "status-".
     */
    function statusFromBadgeClass(className) {
        const match = /(?:^|\s)status-([a-z]+)/.exec(String(className || ''));
        return match ? match[1] : 'pending';
    }

    function readBatches(list) {
        return Array.from(list.querySelectorAll('.li-course-card')).map((card) => {
            const badge = card.querySelector('.course-status-badge');
            return {
                status: statusFromBadgeClass(badge ? badge.className : ''),
                hasErrors: Boolean(card.querySelector('.li-stat-error:not([data-zero])')),
            };
        });
    }

    function mountBatchFilters(doc, storage) {
        const list = doc.getElementById('linkedinTranslateCoursesList');
        const filters = doc.getElementById('batchFilters');
        const runningBadge = doc.getElementById('batchRunningCount');
        const emptyNote = doc.getElementById('batchFilterEmpty');
        if (!list || !filters) return;
        const chips = Array.from(filters.querySelectorAll('[data-batch-filter]'));

        function renderCounts() {
            const counts = countBatches(readBatches(list));
            chips.forEach((chip) => {
                let count = chip.querySelector('.chip-count');
                if (!count) {
                    count = doc.createElement('span');
                    count.className = 'chip-count';
                    chip.appendChild(count);
                }
                count.textContent = String(counts[chip.dataset.batchFilter] || 0);
            });
            if (runningBadge) {
                runningBadge.textContent = String(counts.running);
                runningBadge.classList.toggle('hidden', counts.running === 0);
            }
            if (emptyNote) {
                const active = list.dataset.filter || 'all';
                emptyNote.classList.toggle('hidden', counts.all === 0 || counts[active] > 0);
            }
        }

        function apply(filter) {
            list.dataset.filter = filter;
            chips.forEach((chip) => chip.classList.toggle('is-active', chip.dataset.batchFilter === filter));
            writeStorage(storage, FILTER_STORAGE_KEY, filter);
            renderCounts();
        }

        chips.forEach((chip) => chip.addEventListener('click', () => apply(chip.dataset.batchFilter)));
        // app.js vẽ lại toàn bộ danh sách mỗi 5 giây; thuộc tính data-filter nằm trên
        // khung nên không mất, chỉ cần đếm lại.
        if (typeof MutationObserver !== 'undefined') {
            new MutationObserver(renderCounts).observe(list, { childList: true });
        }
        apply(pickFilter(readStorage(storage, FILTER_STORAGE_KEY)));
    }

    function mount(doc, root) {
        let storage = null;
        try { storage = root.localStorage; } catch (error) { storage = null; }
        mountSubnav(doc, root, storage);
        mountBatchFilters(doc, storage);
    }

    return { FILTERS, pickSubtab, pickFilter, countBatches, statusFromBadgeClass, scrollToReveal, mount };
});
