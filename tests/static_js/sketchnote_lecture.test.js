const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const sk = require('../../app/static/sketchnote-lecture.js');

const STATIC = path.join(__dirname, '../../app/static');

test('link ChatGPT dùng hash riêng #dub-sketch', () => {
  assert.equal(sk.chatgptSketchUrl('list-7b93432fada1'), 'https://chatgpt.com/#dub-sketch=list-7b93432fada1');
});

test('chỉ liệt kê lô theo danh sách link, mới nhất trước', () => {
  const options = sk.listBatchOptions([
    { course_id: 'claude-code-in-action', course_title: 'LinkedIn', updated_at: '2026-10-09T10' },
    { course_id: 'list-old', course_title: 'Cũ', done: 1, total_videos: 2, updated_at: '2026-10-01' },
    { course_id: 'list-new', course_title: 'Mới', done: 5, total_videos: 5, updated_at: '2026-10-09' },
  ]);
  assert.deepEqual(options.map((o) => o.id), ['list-new', 'list-old']);
  assert.match(options[0].label, /Mới — 5\/5 video xong/);
});

test('đếm ảnh / lồng tiếng / sẵn sàng dựng video', () => {
  assert.deepEqual(sk.summarize([
    { has_image: true, dubbed: true, has_video: true },
    { has_image: true, dubbed: false },
    { has_image: false, dubbed: true },
  ]), { total: 3, images: 2, dubbed: 2, ready: 1, videos: 1 });
});

test('mọi nút của Bước 3 đều có trong HTML và được gắn sự kiện', () => {
  const html = fs.readFileSync(path.join(STATIC, 'index.html'), 'utf8');
  const js = fs.readFileSync(path.join(STATIC, 'sketchnote-lecture.js'), 'utf8');
  const section = html.slice(html.indexOf('id="sketchLectureSection"'));
  const ids = [...section.slice(0, section.indexOf('</div>\n        </div>')).matchAll(/id="(sketch\w+Btn)"/g)].map((m) => m[1]);
  assert.deepEqual(ids.sort(), ['sketchBriefBtn', 'sketchChatgptBtn', 'sketchPromptCopyBtn', 'sketchRefreshBtn']);
  for (const id of ids) {
    const key = id.replace(/^sketch/, '').replace(/^./, (c) => c.toLowerCase());
    assert.ok(js.includes(`$('${id}')`), id);
    assert.ok(js.includes(`el.${key}.addEventListener('click'`), id);
  }
  assert.match(html, /<script src="\/static\/sketchnote-lecture\.js\?v=\w+"><\/script>/);
  const tl = fs.readFileSync(path.join(STATIC, 'translate-list.js'), 'utf8');
  assert.match(tl, /new CustomEvent\('translate-list:batch'/);
  assert.match(js, /addEventListener\('translate-list:batch'/);
});
