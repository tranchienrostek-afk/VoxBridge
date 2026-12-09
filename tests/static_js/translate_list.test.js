const test = require('node:test');
const assert = require('node:assert/strict');
const tl = require('../../app/static/translate-list.js');

test('parseUrlLines lấy mọi link trong văn bản dán tự do, bỏ trùng, giữ thứ tự', () => {
    const text = 'Bài 1: https://a.org/x,\nhttps://b.org/y\n  https://a.org/x\nrác https://c.org/z.';
    assert.deepEqual(tl.parseUrlLines(text), ['https://a.org/x', 'https://b.org/y', 'https://c.org/z']);
    assert.deepEqual(tl.parseUrlLines(''), []);
});

test('appendUrls chỉ thêm link chưa có vào cuối', () => {
    assert.equal(tl.appendUrls('https://a.org/x', ['https://a.org/x', 'https://b.org/y']), 'https://a.org/x\nhttps://b.org/y');
});

test('flattenOutline + suggestTitle đặt tên lô theo module/lesson', () => {
    const rows = tl.flattenOutline({ modules: [{ number: 2, name: 'M2', lessons: [
        { name: 'Physician Payment', lectures: [{ url: 'u1', title: 't1' }, { url: 'u2', title: 't2' }] },
    ] }] });
    assert.equal(rows.length, 2);
    assert.equal(rows[0].lesson, 'Physician Payment');
    assert.equal(tl.suggestTitle(rows), 'Module 2 · Physician Payment');
    assert.equal(tl.suggestTitle([]), '');
});

test('findOutlineUrl chọn link Coursera hoặc DeepLearning.AI đầu tiên để lấy mục lục', () => {
    const yt = 'https://www.youtube.com/watch?v=x';
    const dl = 'https://learn.deeplearning.ai/courses/agentic-ai/lesson/a/welcome';
    const cs = 'https://www.coursera.org/learn/intro/lecture/i2/fee';
    assert.equal(tl.findOutlineUrl([yt, dl, cs]), dl);
    assert.equal(tl.findOutlineUrl([yt, cs]), cs);
    assert.equal(tl.findOutlineUrl([yt, 'https://notdeeplearning.ai.evil.com/x']), '');
    assert.equal(tl.findOutlineUrl([]), '');
});

test('summarizeRun tính % tổng gồm cả phần đang chạy của video hiện tại', () => {
    const s = tl.summarizeRun({ lectures: [
        { lecture_id: 'a', status: 'done' },
        { lecture_id: 'b', status: 'running', current_progress: 50 },
        { lecture_id: 'c', status: 'pending' },
        { lecture_id: 'd' },
    ] });
    assert.equal(s.total, 4);
    assert.equal(s.done, 1);
    assert.equal(s.pending, 2);
    assert.equal(s.current.lecture_id, 'b');
    assert.equal(s.pct, 38);           // (1 + 0.5) / 4
    assert.equal(s.finished, false);
    assert.equal(s.idle, false);
});

test('summarizeRun: hết pending/running là xong (kể cả có lỗi); không gì chạy mà còn chờ là idle', () => {
    const fin = tl.summarizeRun({ lectures: [{ status: 'done' }, { status: 'error' }] });
    assert.equal(fin.finished, true);
    assert.equal(fin.pct, 100);
    assert.equal(fin.error, 1);
    const idle = tl.summarizeRun({ lectures: [{ status: 'done' }, { status: 'pending' }] });
    assert.equal(idle.idle, true);
    assert.equal(idle.finished, false);
    assert.deepEqual(
        { total: tl.summarizeRun({}).total, finished: tl.summarizeRun(null).finished },
        { total: 0, finished: false });
    // current_progress rác không làm % vượt khung
    assert.equal(tl.summarizeRun({ lectures: [{ status: 'running', current_progress: 900 }] }).pct, 100);
});

test('coverageRows đánh dấu video thiếu hơn 20% dòng (khớp ngưỡng server)', () => {
    const rows = tl.coverageRows([
        { title: 'A', expected: 10, provided: 8, missing: 2 },
        { title: 'B', expected: 10, provided: 7, missing: 3 },
        { title: 'C', expected: 0, provided: 0, missing: 0 },
    ]);
    assert.deepEqual(rows.map((r) => r.blocked), [false, true, false]);
    assert.equal(rows[1].ratio, 0.7);
    assert.equal(rows[2].ratio, 1);
});

test('mọi nút trong thẻ đều được gắn sự kiện và mọi id đều có trong index.html', () => {
    const fs = require('node:fs');
    const path = require('node:path');
    const js = fs.readFileSync(path.join(__dirname, '../../app/static/translate-list.js'), 'utf8');
    const html = fs.readFileSync(path.join(__dirname, '../../app/static/index.html'), 'utf8');
    const ids = [...js.matchAll(/\$\('(translateList\w+)'\)/g)].map((m) => m[1]);
    assert.ok(ids.length > 15);
    ids.forEach((id) => assert.ok(html.includes(`id="${id}"`), `index.html thiếu #${id}`));
    // Bài học thật: nút "Nhập & bắt đầu" từng không gắn click nên bấm không có tác dụng.
    const buttons = [...js.matchAll(/^\s+(\w+Btn): \$\(/gm)].map((m) => m[1]);
    buttons.forEach((key) => assert.ok(js.includes(`el.${key}.addEventListener('click'`), `${key} chưa gắn click`));
    assert.ok(html.includes('/static/translate-list.js'));
});
