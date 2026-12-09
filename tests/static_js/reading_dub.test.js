const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const rd = require('../../app/static/reading-dub.js');

const READING = 'https://www.coursera.org/learn/fundamentals-of-ai-agents-using-rag-and-langchain/supplement/e134Q/specialization-overview';
const WIDGET = 'https://www.coursera.org/learn/introduction-to-systems-architecture/ungradedWidget/cJRFI/storyline-solving-retail-bottlenecks-with-systems-architecture-tools';

test('isReadingUrl nhận link /supplement/ của Coursera', () => {
    assert.equal(rd.isReadingUrl(READING), true);
    assert.equal(rd.isReadingUrl(`  ${READING}  `), true);
});

test('isReadingUrl nhận link widget tương tác /ungradedWidget/ (Storyline)', () => {
    assert.equal(rd.isReadingUrl(WIDGET), true);
    assert.equal(rd.readingKind(WIDGET), 'coursera');
});

test('isReadingUrl từ chối bài video, host khác, chuỗi rác', () => {
    assert.equal(rd.isReadingUrl(READING.replace('/supplement/', '/lecture/')), false);
    assert.equal(rd.isReadingUrl('https://evil.com/learn/x/supplement/abc/y'), false);
    assert.equal(rd.isReadingUrl('https://notcoursera.org/learn/x/supplement/abc'), false);
    assert.equal(rd.isReadingUrl('đang gõ dở'), false);
    assert.equal(rd.isReadingUrl(''), false);
});

test('describeState theo từng trạng thái', () => {
    assert.match(rd.describeState({ status: 'dubbing', progress: { done: 3, total: 10 } }), /3\/10/);
    assert.match(rd.describeState({ status: 'done', duration_s: 125, failed_cues: [] }), /2:05/);
    assert.match(rd.describeState({ status: 'done', duration_s: 60, failed_cues: [4, 7] }), /2 câu/);
    assert.match(rd.describeState({ status: 'error', error: 'TTS hỏng' }), /TTS hỏng/);
    assert.match(rd.describeState({ status: 'interrupted' }), /đọc lại/);
    assert.equal(rd.describeState({ status: 'exported' }), '');
});

test('mediaLabel không lặp đuôi file', () => {
    assert.equal(rd.mediaLabel({ name: 'talk.mp3', extension: 'mp3', type_name: 'audio' }), '🎧 talk.mp3');
    assert.equal(rd.mediaLabel({ name: 'clip', extension: 'mp4', type_name: 'video' }), '🎬 clip.mp4');
});

test('mọi phần tử JS tra cứu đều có trong index.html, script đã được nạp', () => {
    const js = fs.readFileSync(path.join(__dirname, '../../app/static/reading-dub.js'), 'utf8');
    const html = fs.readFileSync(path.join(__dirname, '../../app/static/index.html'), 'utf8');
    const ids = [...js.matchAll(/\$\('(\w+)'\)/g)].map((m) => m[1]);
    assert.ok(ids.length >= 15);
    for (const id of ids) assert.ok(html.includes(`id="${id}"`), `thiếu #${id} trong index.html`);
    assert.ok(html.includes('/static/reading-dub.js'));
    // Mọi nút đều có handler (bài học từ thẻ dịch theo danh sách).
    const buttons = [...js.matchAll(/^\s+(\w+Btn): \$\(/gm)].map((m) => m[1]);
    for (const b of buttons) assert.ok(js.includes(`els.${b}.addEventListener('click'`), `nút ${b} chưa có handler`);
});

test('isWebPageUrl: trang web chữ = http(s) không thuộc nền tảng video nào', () => {
    const ARTICLE = 'https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents';
    assert.equal(rd.isWebPageUrl(ARTICLE), true);
    assert.equal(rd.isWebPageUrl(`  ${ARTICLE}#introduction `), true);
    assert.equal(rd.isWebPageUrl('https://www.youtube.com/watch?v=abc'), false);
    assert.equal(rd.isWebPageUrl('https://youtu.be/abc'), false);
    assert.equal(rd.isWebPageUrl('https://www.udemy.com/course/x/learn/lecture/1'), false);
    assert.equal(rd.isWebPageUrl(READING), false); // Coursera có nhánh riêng
    assert.equal(rd.isWebPageUrl('ftp://example.com/a'), false);
    assert.equal(rd.isWebPageUrl('http://localhost/x'), false);
    assert.equal(rd.isWebPageUrl('đang gõ dở'), false);
});

test('readingKind chọn đúng tiêu đề/gợi ý của khung', () => {
    assert.equal(rd.readingKind(READING), 'coursera');
    assert.equal(rd.readingKind('https://www.anthropic.com/engineering/x'), 'web');
    assert.equal(rd.readingKind('https://www.youtube.com/watch?v=abc'), null);
    assert.equal(rd.readingKind(''), null);
    assert.match(rd.PANEL_COPY.web.title, /Trang web chữ/);
    assert.match(rd.PANEL_COPY.coursera.title, /Coursera/);
});

test('nextCuePosition: phát theo thứ tự, chờ dòng chưa dịch, bỏ dòng rỗng', () => {
    const plan = [2, 0, 1, null, 1];
    assert.deepEqual(rd.nextCuePosition(plan, -1, 0), { line: 0, pos: 0 });
    assert.deepEqual(rd.nextCuePosition(plan, 0, 0), { line: 0, pos: 1 });
    assert.deepEqual(rd.nextCuePosition(plan, 0, 1), { line: 2, pos: 0 }); // dòng 1 rỗng
    assert.equal(rd.nextCuePosition(plan, 2, 0), 'wait'); // dòng 3 chưa dịch
    assert.equal(rd.nextCuePosition(plan, 4, 0), 'end');
    assert.equal(rd.nextCuePosition([], -1, 0), 'end');
});

test('nextCuePosition: nhảy tới dòng L = (L - 1, Infinity)', () => {
    const plan = [3, 2, 1];
    assert.deepEqual(rd.nextCuePosition(plan, 0, Infinity), { line: 1, pos: 0 });
    assert.deepEqual(rd.nextCuePosition(plan, -1, Infinity), { line: 0, pos: 0 });
    assert.deepEqual(rd.nextCuePosition([null, 1], 0, Infinity), { line: 1, pos: 0 });
});

test('describeState khi đang đọc ngay', () => {
    const s = rd.describeState({ status: 'live', live: { translated: 10, total_lines: 200, cues: [{}, {}, {}], first_audio_s: 7.5 } });
    assert.match(s, /10\/200/);
    assert.match(s, /3 câu/);
    assert.match(s, /7\.5s/);
});

test('readyAhead đếm câu đã có liền nhau, bỏ câu lỗi, dừng ở câu chưa có', () => {
    const plan = [1, 2, 1, null];
    const ready = new Set(['0:0', '1:0', '2:0']);
    const failed = new Set(['1:1']);
    const r = (k) => ready.has(k);
    const f = (k) => failed.has(k);
    assert.deepEqual(rd.readyAhead(plan, r, f, -1, 0, 3), { count: 3, end: false });
    assert.deepEqual(rd.readyAhead(plan, r, f, 0, 0, 5), { count: 2, end: false }); // dòng 3 chưa dịch
    assert.deepEqual(rd.readyAhead([1, 1], (k) => k === '0:0', f, -1, 0, 5), { count: 1, end: false });
    assert.deepEqual(rd.readyAhead([1, 1], () => true, f, -1, 0, 5), { count: 2, end: true });
});
