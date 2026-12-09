// "Ve sketchnote bang ChatGPT" — content script tren chatgpt.com.
//
// Dashboard mo https://chatgpt.com/#dub-sketch=<id>. Bang nho hien ra, NGUOI
// DUNG bam "Bat dau" (mo link thoi khong bao gio tu gui — trang khac co the
// dan link nay). Moi video chua co anh: mo doan chat moi, gui prompt ve
// sketchnote (server soan tu loi giang), cho ChatGPT ve xong, tai anh roi
// gui ve server (POST /api/translate-batch/<id>/sketchnotes/<order>).
// Dieu khien DOM o chatgpt-dom.js, logic thuan o chatgpt-bridge-core.js.
(() => {
  if (window.__udemyChatgptSketch) return;
  window.__udemyChatgptSketch = true;

  const Core = globalThis.UdemyChatgptBridge;
  const LF = globalThis.UdemyLocalFetch;
  const QD = globalThis.UdemyQuickDub;
  const Dom = globalThis.UdemyChatgptDom;
  if (!Core || !LF || !QD || !Dom) return;

  const localFetch = LF.createLocalFetch(chrome.runtime, fetch.bind(window));
  const ACTIVE_KEY = 'chatgptSketch:active';
  const PORT_KEY = 'quickDub:port';
  const BETWEEN_IMAGES_MS = 5_000;
  const MAX_CONSECUTIVE_FAILURES = 2;
  const UPLOAD_RETRY_MS = 3_000;

  const state = {
    batchId: null,
    data: null,          // phan hoi GET /sketchnotes
    attempts: {},        // {order: so lan da gui prompt}
    current: null,       // bai dang ve
    running: false,
    stopRequested: false,
  };

  async function api(path, init) {
    const saved = await chrome.storage.local.get({ [PORT_KEY]: QD.DEFAULT_PORT });
    const response = await localFetch(`${QD.serverBase(saved[PORT_KEY])}${path}`, init);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = body && body.detail;
      throw new Error(typeof detail === 'string' ? detail : (detail && detail.message) || `HTTP ${response.status}`);
    }
    return body;
  }

  const batchPath = () => `/api/translate-batch/${encodeURIComponent(state.batchId)}`;

  async function saveProgress() {
    await chrome.storage.local.set({
      [Core.sketchStorageKey(state.batchId)]: { attempts: state.attempts },
      [ACTIVE_KEY]: state.batchId,
    });
  }

  async function uploadImage(order, img) {
    const dataUrl = await Dom.imageToDataUrl(img);
    await api(`${batchPath()}/sketchnotes/${order}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ image: dataUrl }),
    });
    state.data = {
      ...state.data,
      lectures: state.data.lectures.map((lec) => (lec.order === order ? { ...lec, has_image: true } : lec)),
    };
  }

  async function drawOne(task) {
    state.current = task;
    const tries = (state.attempts[task.order] || 0) + 1;
    setStatus(`🎨 Bài ${task.order}: ${task.title || ''}${tries > 1 ? ' (vẽ lại)' : ''} — đang gửi…`);
    await Dom.startNewChat();
    const before = Dom.snapshotImages();
    const assistantBefore = Dom.assistantNodes().length;
    const composer = await Dom.fillComposer(task.prompt);
    await Dom.clickSend(composer);
    // Tinh luot ngay khi da gui: moi lan gui ton mot luot tao anh cua ChatGPT.
    state.attempts = { ...state.attempts, [task.order]: tries };
    await saveProgress();
    setStatus(`🎨 Bài ${task.order}: ChatGPT đang vẽ (thường 1–3 phút)…`);
    const img = await Dom.waitForImage(before, assistantBefore, () => state.stopRequested);
    setStatus(`📤 Bài ${task.order}: đang gửi ảnh về server…`);
    try {
      await uploadImage(task.order, img);
    } catch (err) {
      // Anh da ve xong (da ton luot ChatGPT): thu gui lai mot lan truoc khi bo.
      log(`Bài ${task.order}: gửi ảnh lỗi (${err.message}), thử lại…`);
      await Dom.sleep(UPLOAD_RETRY_MS);
      await uploadImage(task.order, img);
    }
    log(`Bài ${task.order}: đã lưu ảnh sketchnote.`);
  }

  async function runLoop() {
    if (state.running || !state.data) return;
    state.running = true;
    state.stopRequested = false;
    render();
    let failures = 0;
    try {
      for (;;) {
        if (state.stopRequested) break;
        const task = Core.nextSketchTask(state.data.lectures, state.attempts);
        if (!task) break;
        try {
          await drawOne(task);
          failures = 0;
        } catch (err) {
          if (state.stopRequested) break;
          failures += 1;
          log(`Bài ${task.order}: ${err.message}`);
          if (failures >= MAX_CONSECUTIVE_FAILURES) {
            throw new Error(`${failures} bài liên tiếp không vẽ được — có thể đã hết lượt tạo ảnh của ChatGPT. Xem log, rồi bấm "Tiếp tục" sau.`);
          }
        }
        render();
        await Dom.sleep(BETWEEN_IMAGES_MS);
      }
      const s = Core.summarizeSketches(state.data.lectures);
      if (!state.stopRequested) {
        setStatus(s.done === s.total
          ? `✅ Đủ ${s.total} ảnh sketchnote. Quay lại dashboard (Bước 3) để tạo video bài giảng.`
          : `⚠️ Còn ${s.total - s.done} bài chưa có ảnh (đã thử ${Core.MAX_SKETCH_ATTEMPTS} lần). Tải ảnh tay ở dashboard, hoặc bấm "Vẽ lại bài lỗi".`);
      } else {
        setStatus('⏸ Đã dừng.');
      }
    } catch (err) {
      setStatus(`⚠️ ${err.message}`);
    } finally {
      state.running = false;
      state.current = null;
      render();
    }
  }

  // Cuu ho: ChatGPT ve xong nhung buoc tu dong bo lo (vd hoi lai, nguoi dung
  // tu tra loi trong chat) -> luu anh lon moi nhat tren trang cho bai dang chon.
  async function saveLatestImage() {
    const order = Number(ui.ref('pick').value);
    const img = Dom.latestImage();
    if (!img) { setStatus('Không thấy ảnh nào trên trang.'); return; }
    try {
      await uploadImage(order, img);
      setStatus(`✅ Đã lưu ảnh đang hiện cho bài ${order}.`);
      render();
    } catch (err) {
      setStatus(`❌ ${err.message}`);
    }
  }

  // ── Bang dieu khien ─────────────────────────────────────────────────────
  let ui = null;

  function mountPanel() {
    if (ui) return ui;
    const host = document.createElement('div');
    host.id = 'udemy-chatgpt-sketchnote';
    host.style.cssText = 'position:fixed;left:16px;bottom:96px;z-index:2147483647;';
    const shadow = host.attachShadow({ mode: 'open' });
    shadow.innerHTML = `
      <style>
        .box{width:330px;font:13px/1.45 'Be Vietnam Pro','Segoe UI',system-ui,sans-serif;background:#191e1b;color:#ece8dd;border:1px solid #3a443e;border-radius:14px;
             box-shadow:0 2px 0 rgba(0,0,0,.4),0 24px 60px -18px rgba(0,0,0,.8);padding:12px 14px;}
        .head{display:flex;justify-content:space-between;align-items:center;font-weight:600;margin-bottom:6px}
        .title{font-size:12px;color:#9a968a;margin-bottom:8px;word-break:break-word}
        .bar{height:6px;background:#0d110f;border-radius:3px;overflow:hidden;margin:6px 0}
        .bar i{display:block;height:100%;background:#f1d24c;width:0}
        .status{min-height:18px;white-space:pre-line}
        ul{list-style:none;margin:6px 0;padding:0;max-height:130px;overflow:auto;font-size:12px}
        li{padding:1px 0;color:#c3beb1} li.cur{color:#f1d24c}
        .log{max-height:110px;overflow:auto;font-size:11px;color:#9a968a;white-space:pre-line;margin-top:6px}
        .row{display:flex;gap:6px;margin-top:8px;align-items:center}
        button{flex:1;border:0;border-radius:8px;padding:7px 8px;font-weight:600;cursor:pointer;background:#a3b8ff;color:#0d1634}
        button.alt{background:#212723;color:#ece8dd;box-shadow:inset 0 0 0 1px #3a443e}
        button:disabled{opacity:.5;cursor:default}
        select{flex:1;background:#0d110f;color:#ece8dd;border:1px solid #3a443e;border-radius:8px;padding:5px}
        .x{flex:0;background:none;color:#9a968a;padding:0 4px}
      </style>
      <div class="box">
        <div class="head"><span>🎨 Vẽ sketchnote bằng ChatGPT</span><button class="x" data-act="close" title="Ẩn">✕</button></div>
        <div class="title" data-ref="title">Đang tải lô…</div>
        <div class="bar"><i data-ref="bar"></i></div>
        <ul data-ref="list"></ul>
        <div class="status" data-ref="status"></div>
        <div class="row">
          <button data-act="start">▶ Bắt đầu</button>
          <button class="alt" data-act="pause">⏸ Dừng</button>
        </div>
        <div class="row"><button class="alt" data-act="retry">🔁 Vẽ lại bài lỗi</button></div>
        <div class="row"><select data-ref="pick" aria-label="Bài nhận ảnh"></select>
          <button class="alt" data-act="grab" title="Lưu ảnh lớn mới nhất đang hiện trên trang cho bài đã chọn">📥 Lưu ảnh đang hiện</button></div>
        <div class="log" data-ref="log"></div>
      </div>`;
    document.documentElement.appendChild(host);
    const ref = (name) => shadow.querySelector(`[data-ref="${name}"]`);
    const act = (name) => shadow.querySelector(`[data-act="${name}"]`);
    ui = { host, ref, act };
    act('close').addEventListener('click', () => {
      host.style.display = 'none';
      state.stopRequested = true;
      chrome.storage.local.set({ [ACTIVE_KEY]: null });
    });
    act('start').addEventListener('click', () => runLoop());
    act('pause').addEventListener('click', () => { state.stopRequested = true; setStatus('⏸ Sẽ dừng sau bước hiện tại.'); });
    act('retry').addEventListener('click', async () => {
      if (state.running) return;
      state.attempts = {};
      await saveProgress();
      runLoop();
    });
    act('grab').addEventListener('click', () => { if (!state.running) saveLatestImage(); });
    return ui;
  }

  function setStatus(text) {
    if (ui) ui.ref('status').textContent = text;
  }

  function log(line) {
    if (!ui) return;
    const box = ui.ref('log');
    box.textContent = `${new Date().toLocaleTimeString()} ${line}\n${box.textContent}`.slice(0, 4000);
  }

  function render() {
    if (!ui || !state.data) return;
    const lectures = state.data.lectures;
    const s = Core.summarizeSketches(lectures);
    ui.ref('title').textContent = `${state.data.course_title || state.batchId} — ${s.done}/${s.total} ảnh`;
    ui.ref('bar').style.width = `${s.total ? Math.round((100 * s.done) / s.total) : 100}%`;
    ui.ref('list').innerHTML = '';
    lectures.forEach((lec) => {
      const li = document.createElement('li');
      const tries = state.attempts[lec.order] || 0;
      const icon = lec.has_image ? '✅' : (state.current && state.current.order === lec.order ? '🎨' : (tries ? '⚠️' : '⏳'));
      li.textContent = `${icon} ${lec.order}. ${lec.title || ''}`;
      if (state.current && state.current.order === lec.order) li.className = 'cur';
      ui.ref('list').appendChild(li);
    });
    const pick = ui.ref('pick');
    const keep = pick.value;
    pick.innerHTML = '';
    lectures.forEach((lec) => pick.appendChild(new Option(`Bài ${lec.order}`, String(lec.order))));
    pick.value = keep || String((Core.nextSketchTask(lectures, {}) || lectures[0] || {}).order || '');
    ui.act('start').disabled = state.running || s.done === s.total;
    ui.act('start').textContent = Object.keys(state.attempts).length ? '▶ Tiếp tục' : '▶ Bắt đầu';
    ui.act('pause').disabled = !state.running;
    ui.act('retry').disabled = state.running || s.done === s.total;
    ui.act('grab').disabled = state.running;
  }

  async function open(batchId) {
    if (state.running || state.batchId === batchId) return;
    mountPanel();
    ui.host.style.display = '';
    state.batchId = batchId;
    try {
      const key = Core.sketchStorageKey(batchId);
      const [data, saved] = await Promise.all([
        api(`${batchPath()}/sketchnotes`),
        chrome.storage.local.get({ [key]: null }),
      ]);
      state.data = data;
      state.attempts = (saved[key] && saved[key].attempts) || {};
      await chrome.storage.local.set({ [ACTIVE_KEY]: batchId });
      render();
      const s = Core.summarizeSketches(data.lectures);
      setStatus(s.done === s.total
        ? '✅ Mọi bài đã có ảnh sketchnote.'
        : `Bấm "Bắt đầu" để vẽ ${s.total - s.done} ảnh. Để tab này hiển thị — tab bị ẩn lâu Chrome sẽ chạy chậm lại.`);
    } catch (err) {
      state.batchId = null;
      ui.ref('title').textContent = batchId;
      setStatus(`❌ Không lấy được lô từ server: ${err.message}\nKiểm tra server lồng tiếng đang chạy (start.bat).`);
    }
  }

  async function boot() {
    const fromHash = Core.parseSketchIdFromHash(location.hash);
    if (fromHash) {
      open(fromHash);
      return;
    }
    // Mo doan chat moi / gui tin lam ChatGPT doi URL (mat #hash): tai lai trang
    // giua chung thi mo lai bang cua lo dang lam.
    const saved = await chrome.storage.local.get({ [ACTIVE_KEY]: null });
    if (saved[ACTIVE_KEY]) open(saved[ACTIVE_KEY]);
  }

  window.addEventListener('hashchange', () => {
    const id = Core.parseSketchIdFromHash(location.hash);
    if (id) open(id);
  });
  boot();
})();
