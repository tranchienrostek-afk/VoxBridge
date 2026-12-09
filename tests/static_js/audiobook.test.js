const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const staticPath = path.join(__dirname, '../../app/static');
const html = fs.readFileSync(path.join(staticPath, 'index.html'), 'utf8');
const storageKey = 'udemy-dubber:audiobook-job';

function dashboard(responses, savedId) {
    const script = fs.readFileSync(path.join(staticPath, 'audiobook.js'), 'utf8');
    const elements = new Map();
    for (const [, id] of html.matchAll(/id="(audiobook\w+)"/g)) {
        const handlers = new Map();
        const classes = new Set();
        elements.set(id, {
            dataset: {}, value: '', files: [], options: [{}],
            classList: {
                toggle: (name, enabled) => enabled ? classes.add(name) : classes.delete(name),
                contains: (name) => classes.has(name),
            },
            addEventListener: (type, handler) => handlers.set(type, handler),
            emit: (type) => handlers.get(type)({ preventDefault() {} }),
            appendChild() {}, removeAttribute(name) { delete this[name]; }, load() {},
        });
    }
    const el = (name) => elements.get(`audiobook${name}`);
    el('Format').value = 'markdown';
    const calls = [];
    const timers = [];
    const storage = new Map(savedId ? [[storageKey, savedId]] : []);
    vm.runInNewContext(script, {
        document: { getElementById: (id) => elements.get(id), createElement: () => ({}) },
        fetch: async (url, options) => {
            calls.push([url, options]);
            assert.ok(responses.length, `unexpected request ${url}`);
            const [status, data] = responses.shift();
            return { ok: status < 400, status, json: async () => data };
        },
        localStorage: {
            getItem: (key) => storage.get(key),
            setItem: (key, value) => storage.set(key, value),
            removeItem: (key) => storage.delete(key),
        },
        setTimeout: (callback) => timers.push(callback),
        FormData,
    });
    return { el, calls, storage, nextPoll: () => timers.shift()() };
}

const voices = [200, { voices: [{ name: 'Ngọc Linh', is_default: true }] }];
const job = (status, extra = {}) => ({ id: 'book1', status, completed_cues: 3, total_cues: 5, ...extra });
const tick = () => new Promise(setImmediate);

test('tab, form, live status, and player are present in the dashboard', () => {
    assert.match(html, /data-tab="audiobook" aria-controls="panel-audiobook"/);
    assert.match(html, /id="audiobookStatus"[^>]+role="status"/);
    assert.match(html, /<track id="audiobookCaptions" kind="subtitles" srclang="vi"/);
    assert.match(html, /\/static\/audiobook\.js/);
});

test('submits pasted Markdown and enables the player only after completion', async () => {
    const { el, calls, storage, nextPoll } = dashboard([
        voices, [202, job('queued')], [200, job('synthesizing')], [200, job('rendering')],
        [200, job('completed', { completed_cues: 5, title: '<Tên sách>' })],
    ]);
    await tick();
    assert.equal(calls[0][0], '/api/voices');
    assert.equal(el('Preset').value, 'Ngọc Linh');
    el('Text').value = '# Lời tác giả\n\nNội dung.';
    await el('Form').emit('submit');
    const [url, options] = calls[1];
    assert.equal(url, '/api/audiobooks');
    assert.equal(options.method, 'POST');
    assert.equal(options.body.get('text'), '# Lời tác giả\n\nNội dung.');
    assert.equal(options.body.get('format'), 'markdown');
    assert.equal(options.body.has('document'), false);
    assert.equal(storage.get(storageKey), 'book1');
    assert.equal(el('Video').src, undefined);

    await nextPoll();
    assert.match(el('Status').textContent, /3\/5/);
    await nextPoll();
    assert.match(el('Status').textContent, /Đang dựng video/);
    assert.equal(el('Video').src, undefined);
    assert.equal(el('Result').classList.contains('hidden'), true);
    await nextPoll();
    assert.equal(el('Result').classList.contains('hidden'), false);
    assert.equal(el('ResultTitle').textContent, '<Tên sách>');
    assert.equal(el('Video').src, '/api/audiobooks/book1/artifacts/video');
    assert.equal(el('Captions').src, '/api/audiobooks/book1/artifacts/captions');
    assert.equal(el('DownloadAudio').href, '/api/audiobooks/book1/artifacts/audio?download=1');
});

test('uploads only the selected source and displays the server validation message', async () => {
    const { el, calls } = dashboard([voices, [422, { detail: 'Tệp phải dùng UTF-8.' }]]);
    await tick();
    el('Text').value = 'Nội dung đã dán';
    el('UseFile').checked = true;
    el('UseFile').emit('change');
    el('Document').files = [new File(['texte'], 'book.md')];
    el('Cover').files = [new File(['cover'], 'cover.png')];
    await el('Form').emit('submit');
    const data = calls[1][1].body;
    assert.equal(data.get('document').name, 'book.md');
    assert.equal(data.get('cover').name, 'cover.png');
    assert.equal(data.has('text'), false);
    assert.equal(data.has('format'), false);
    assert.equal(el('FormError').textContent, 'Tệp phải dùng UTF-8.');
});

test('restores the previous job, resumes from interrupted state, and keeps polling', async () => {
    const { el, calls, nextPoll } = dashboard([
        voices, [200, job('interrupted')], [202, job('queued')], [200, job('synthesizing')],
    ], 'book1');
    await tick();
    assert.match(el('Status').textContent, /gián đoạn/);
    await el('Resume').emit('click');
    assert.equal(calls[1][0], '/api/audiobooks/book1');
    assert.equal(calls[2][0], '/api/audiobooks/book1/resume');
    assert.equal(calls[2][1].method, 'POST');
    await nextPoll();
    assert.match(el('Status').textContent, /3\/5/);
});

test('offers only built-in voices and skips built-in names shadowed by a custom voice', async () => {
    const { el } = dashboard([[200, { voices: [
        { name: 'Ngọc Linh', is_default: true },
        { name: 'Ngọc Linh', is_custom: true },
        { name: 'Tùy chỉnh', is_custom: true },
        { name: 'Bảo Trung' },
    ] }]]);
    await tick();
    assert.equal(el('Preset').value, 'Bảo Trung');
    assert.equal(el('Submit').disabled, false);
});

test('recovers status if another tab resumes the same job', async () => {
    const { el, nextPoll } = dashboard([
        voices, [200, job('failed')], [409, {}], [503, {}], [200, job('synthesizing')],
    ], 'book1');
    await tick();
    await el('Resume').emit('click');
    assert.equal(el('Resume').classList.contains('hidden'), true);
    assert.equal(el('Submit').disabled, true);
    await nextPoll();
    assert.match(el('Status').textContent, /Đang tạo giọng đọc/);
});

test('clears an unavailable saved job and re-enables creation', async () => {
    const { el, storage } = dashboard([voices, [404, {}]], 'missing');
    await tick();
    assert.equal(storage.has(storageKey), false);
    assert.equal(el('Submit').disabled, false);
    assert.equal(el('Video').src, undefined);
    assert.match(el('Status').textContent, /Không tìm thấy/);
});
