const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const core = require('../../extension/udemy-live-sync/chatgpt-bridge-core.js');

const EXT_DIR = path.join(__dirname, '../../extension/udemy-live-sync');
const chunk = (index, numbers) => ({
  index, numbers, source: Object.fromEntries(numbers.map((n) => [String(n), `en ${n}`])), prompt: `p${index}`,
});

test('parseBatchIdFromHash chỉ nhận id hợp lệ', () => {
  assert.equal(core.parseBatchIdFromHash('#dub-batch=list-420b8a435cfd'), 'list-420b8a435cfd');
  assert.equal(core.parseBatchIdFromHash('#x=1&dub-batch=abc_1'), 'abc_1');
  assert.equal(core.parseBatchIdFromHash('#dub-batch=../../etc'), null);
  assert.equal(core.parseBatchIdFromHash('#dub-batch=%E0%A4%A'), null);
  assert.equal(core.parseBatchIdFromHash(''), null);
});

test('extractNumbered đọc khối code ChatGPT, bỏ dòng thừa và số ngoài đợt', () => {
  const reply = 'text\nCopy code\n[11] Xin chào các bạn.\n**[12]** Hôm nay ta học `capitation`.\n[99] câu lạ\n';
  assert.deepEqual(core.extractNumbered(reply, new Set([11, 12, 13])), {
    11: 'Xin chào các bạn.',
    12: 'Hôm nay ta học `capitation`.',
  });
});

test('extractNumbered tách được nhiều [n] bị markdown gộp vào một dòng', () => {
  const reply = '[1] Một. [2] Hai, theo nghiên cứu [7]. [3] Ba.';
  assert.deepEqual(core.extractNumbered(reply, [1, 2, 3]), { 1: 'Một.', 2: 'Hai, theo nghiên cứu [7].', 3: 'Ba.' });
});

test('nextChunk hỏi lại đợt thiếu dòng tối đa MAX_RETRIES lần rồi bỏ qua', () => {
  const chunks = [chunk(0, [1, 2]), chunk(1, [3])];
  const answers = { 1: 'a' };
  assert.equal(core.nextChunk(chunks, answers, {}).index, 0);
  assert.deepEqual(core.missingNumbers(chunks[0], answers), [2]);
  const exhausted = { 0: core.MAX_RETRIES_PER_CHUNK + 1 };
  assert.equal(core.nextChunk(chunks, answers, exhausted).index, 1);
  assert.equal(core.nextChunk(chunks, { 1: 'a', 2: 'b', 3: 'c' }, {}), null);
});

test('buildRetryPrompt chỉ gửi lại đúng các dòng thiếu kèm câu gốc', () => {
  const prompt = core.buildRetryPrompt(chunk(0, [4, 5, 6]), [5]);
  assert.match(prompt, /\[5\] en 5/);
  assert.doesNotMatch(prompt, /\[4\]/);
});

test('mergeTranslations ghép bản dịch giữ lại + câu trả lời theo thứ tự số', () => {
  assert.equal(core.mergeTranslations('[1] cũ một\n[2] cũ hai', { 4: 'bốn', 3: 'ba' }),
    '[1] cũ một\n[2] cũ hai\n[3] ba\n[4] bốn');
  assert.deepEqual(core.summarize([chunk(0, [3, 4]), chunk(1, [5])], { 3: 'x', 4: 'y' }),
    { totalChunks: 2, doneChunks: 1, totalLines: 3, translated: 2 });
});

test('manifest nạp cầu nối CHỈ trên chatgpt.com, không nạp content.js live sync ở đó', () => {
  const manifest = JSON.parse(fs.readFileSync(path.join(EXT_DIR, 'manifest.json'), 'utf8'));
  assert.ok(manifest.host_permissions.includes('https://chatgpt.com/*'));
  const entry = manifest.content_scripts.find((c) => c.matches.includes('https://chatgpt.com/*'));
  assert.deepEqual(entry.js, ['quick-dub.js', 'local-fetch.js', 'chatgpt-bridge-core.js', 'chatgpt-dom.js',
    'chatgpt-bridge.js', 'chatgpt-sketchnote.js']);
  assert.ok(!manifest.content_scripts[0].matches.includes('https://chatgpt.com/*'));
  entry.js.forEach((file) => assert.ok(fs.existsSync(path.join(EXT_DIR, file)), file));
});

test('cầu nối không tự chạy khi chỉ mở link: chỉ nút Bắt đầu gọi runLoop', () => {
  const js = fs.readFileSync(path.join(EXT_DIR, 'chatgpt-bridge.js'), 'utf8');
  const calls = [...js.matchAll(/(?<!function )runLoop\(\)/g)].length;
  assert.equal(calls, 1);
  assert.match(js, /act\('start'\)\.addEventListener\('click', \(\) => runLoop\(\)\)/);
});

test('sketchnote: hash riêng, bài kế tiếp bỏ bài đã có ảnh và bài hết lượt', () => {
  assert.equal(core.parseSketchIdFromHash('#dub-sketch=list-7b93432fada1'), 'list-7b93432fada1');
  assert.equal(core.parseSketchIdFromHash('#dub-batch=list-1'), null);
  assert.equal(core.parseBatchIdFromHash('#dub-sketch=list-1'), null);
  const lectures = [{ order: 1, has_image: true }, { order: 2, has_image: false }, { order: 3, has_image: false }];
  assert.equal(core.nextSketchTask(lectures, {}).order, 2);
  assert.equal(core.nextSketchTask(lectures, { 2: core.MAX_SKETCH_ATTEMPTS }).order, 3);
  assert.equal(core.nextSketchTask(lectures, { 2: 9, 3: 9 }), null);
  assert.deepEqual(core.summarizeSketches(lectures), { total: 3, done: 1 });
});

test('background chỉ tải hộ ảnh từ máy chủ ảnh ChatGPT, theo yêu cầu từ tab chatgpt.com', () => {
  assert.ok(core.isChatgptImageUrl('https://chatgpt.com/backend-api/estuary/content?id=file_1'));
  assert.ok(core.isChatgptImageUrl('https://files.oaiusercontent.com/file-abc?se=1'));
  for (const bad of ['http://chatgpt.com/x', 'https://evil.com/?u=chatgpt.com', 'https://oaiusercontent.com.evil.io/x',
    'http://127.0.0.1:8899/api', 'javascript:alert(1)']) {
    assert.equal(core.isChatgptImageUrl(bad), false, bad);
  }
  const bg = fs.readFileSync(path.join(EXT_DIR, 'background.js'), 'utf8');
  assert.match(bg, /fromHost !== 'chatgpt\.com' \|\| !Bridge\.isChatgptImageUrl\(url\)/);
  assert.match(bg, /importScripts\([^)]*'chatgpt-bridge-core\.js'\)/);
  const manifest = JSON.parse(fs.readFileSync(path.join(EXT_DIR, 'manifest.json'), 'utf8'));
  assert.ok(manifest.host_permissions.includes('https://*.oaiusercontent.com/*'));
});

test('vẽ sketchnote không tự chạy khi chỉ mở link: chỉ nút Bắt đầu / Vẽ lại gọi runLoop', () => {
  const js = fs.readFileSync(path.join(EXT_DIR, 'chatgpt-sketchnote.js'), 'utf8');
  const calls = [...js.matchAll(/(?<!function )runLoop\(\)/g)].length;
  assert.equal(calls, 2);
  assert.match(js, /act\('start'\)\.addEventListener\('click', \(\) => runLoop\(\)\)/);
  const boot = js.slice(js.indexOf('async function boot()'), js.indexOf("window.addEventListener('hashchange'"));
  assert.doesNotMatch(boot, /runLoop|drawOne/);
});

test('hai content script ChatGPT dùng chung bộ điều khiển DOM (một chỗ sửa selector)', () => {
  const bridge = fs.readFileSync(path.join(EXT_DIR, 'chatgpt-bridge.js'), 'utf8');
  const sketch = fs.readFileSync(path.join(EXT_DIR, 'chatgpt-sketchnote.js'), 'utf8');
  for (const js of [bridge, sketch]) {
    assert.match(js, /globalThis\.UdemyChatgptDom/);
    assert.doesNotMatch(js, /const SELECTORS = \{/);
  }
  const dom = fs.readFileSync(path.join(EXT_DIR, 'chatgpt-dom.js'), 'utf8');
  assert.match(dom, /const SELECTORS = \{/);
  assert.match(dom, /waitForImage/);
});
