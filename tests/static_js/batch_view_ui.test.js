'use strict';

// Chạy: node --test tests/static_js/batch_view_ui.test.js
// Mục "Khóa học": chọn mục con và đếm lô theo trạng thái cho các nút lọc.

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const ui = require(path.join('..', '..', 'app', 'static', 'batch-view-ui.js'));

test('mở lại mục con đã lưu nếu nó còn tồn tại', () => {
    assert.equal(ui.pickSubtab(['create', 'progress', 'udemy'], 'progress'), 'progress');
});

test('mục con đã lưu không còn nữa thì mở mục đầu tiên', () => {
    assert.equal(ui.pickSubtab(['create', 'progress'], 'removed'), 'create');
    assert.equal(ui.pickSubtab(['create', 'progress'], null), 'create');
});

test('bộ lọc lạ rơi về "tất cả"', () => {
    assert.equal(ui.pickFilter('running'), 'running');
    assert.equal(ui.pickFilter('whatever'), 'all');
    assert.equal(ui.pickFilter(null), 'all');
});

test('đếm lô theo trạng thái', () => {
    const counts = ui.countBatches([
        { status: 'running', hasErrors: false },
        { status: 'running', hasErrors: false },
        { status: 'pending', hasErrors: false },
        { status: 'done', hasErrors: false },
    ]);
    assert.deepEqual(counts, { all: 4, running: 2, pending: 1, done: 1, error: 0 });
});

test('lô đã xong nhưng có bài lỗi vẫn được đếm vào "có lỗi"', () => {
    const counts = ui.countBatches([
        { status: 'done', hasErrors: true },
        { status: 'error', hasErrors: false },
        { status: 'running', hasErrors: true },
    ]);
    assert.equal(counts.error, 3);
    assert.equal(counts.done, 1);
    assert.equal(counts.running, 1);
});

test('không có lô nào thì mọi số đếm bằng 0', () => {
    assert.deepEqual(ui.countBatches([]), { all: 0, running: 0, pending: 0, done: 0, error: 0 });
});

test('đọc trạng thái từ lớp của huy hiệu, không nhầm với "status-badge" trong tên lớp đầu', () => {
    // Lỗi thật khi chụp màn hình: mọi nút lọc đều đếm 0 vì regex bắt nhầm "course-status-badge".
    assert.equal(ui.statusFromBadgeClass('course-status-badge status-running'), 'running');
    assert.equal(ui.statusFromBadgeClass('course-status-badge status-done'), 'done');
    assert.equal(ui.statusFromBadgeClass('status-error'), 'error');
});

test('huy hiệu không có lớp trạng thái được coi là đang chờ', () => {
    assert.equal(ui.statusFromBadgeClass('course-status-badge'), 'pending');
    assert.equal(ui.statusFromBadgeClass(''), 'pending');
});

test('mục con đã nằm trọn trong dải thì không cuộn', () => {
    assert.equal(ui.scrollToReveal({ left: 16, right: 374 }, { left: 30, right: 150 }), 0);
});

test('mục con khuất bên phải được cuộn vào giữa dải', () => {
    // Lỗi thật trên điện thoại: nhảy thẳng tới "Khóa Udemy" thì chỉ còn thấy mỗi biểu tượng của nó.
    const delta = ui.scrollToReveal({ left: 16, right: 374 }, { left: 350, right: 480 });
    assert.equal(delta, 220);          // 350 - 16 - (358 - 130) / 2
    assert.ok(350 - delta >= 16 && 480 - delta <= 374);
});

test('mục con khuất bên trái được cuộn ngược lại', () => {
    assert.ok(ui.scrollToReveal({ left: 16, right: 374 }, { left: -120, right: -10 }) < 0);
});

test('dải mục đang ẩn (mọi toạ độ bằng 0) thì không cuộn', () => {
    assert.equal(ui.scrollToReveal({ left: 0, right: 0 }, { left: 0, right: 0 }), 0);
});

test('trạng thái lạ chỉ tính vào tổng', () => {
    assert.deepEqual(ui.countBatches([{ status: 'cancelled', hasErrors: false }]), { all: 1, running: 0, pending: 0, done: 0, error: 0 });
});
