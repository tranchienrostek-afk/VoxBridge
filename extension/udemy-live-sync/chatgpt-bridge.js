// "Dich lo bang ChatGPT" — content script tren chatgpt.com.
//
// Dashboard mo https://chatgpt.com/#dub-batch=<id>. Bang nho o goc phai hien
// ra, NGUOI DUNG bam "Bat dau" (khong tu chay chi vi mo link — trang khac co
// the dan link nay). Moi dot: dan prompt vao o chat cua ChatGPT, gui, cho tra
// loi xong, doc cac dong [n]; thieu dong thi hoi lai dung dong thieu. Tien do
// luu trong chrome.storage.local nen tai lai trang van tiep tuc duoc.
//
// Moi selector DOM cua ChatGPT nam trong SELECTORS cua chatgpt-dom.js — giao
// dien doi thi chi sua o do. Logic thuan (doc/ghep/kiem dong) o
// chatgpt-bridge-core.js.
(() => {
  if (window.__udemyChatgptBridge) return;
  window.__udemyChatgptBridge = true;

  const Core = globalThis.UdemyChatgptBridge;
  const LF = globalThis.UdemyLocalFetch;
  const QD = globalThis.UdemyQuickDub;
  const Dom = globalThis.UdemyChatgptDom;
  if (!Core || !LF || !QD || !Dom) return;

  const localFetch = LF.createLocalFetch(chrome.runtime, fetch.bind(window));
  const ACTIVE_KEY = 'chatgptBridge:active';
  const PORT_KEY = 'quickDub:port';

  const BETWEEN_CHUNKS_MS = 3_000;

  const state = {
    batchId: null,
    data: null,          // phan hoi chatgpt-chunks
    answers: {},         // {n: ban dich}
    attempts: {},        // {chunkIndex: so lan da gui}
    running: false,
    stopRequested: false,
    imported: false,
  };

  // ── Server tren may ──────────────────────────────────────────────────────
  async function serverBase() {
    const saved = await chrome.storage.local.get({ [PORT_KEY]: QD.DEFAULT_PORT });
    return QD.serverBase(saved[PORT_KEY]);
  }

  async function api(path, init) {
    const response = await localFetch(`${await serverBase()}${path}`, init);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = body && body.detail;
      const err = new Error(typeof detail === 'string' ? detail : (detail && detail.message) || `HTTP ${response.status}`);
      err.detail = detail;
      throw err;
    }
    return body;
  }

  // ── Luu tien do ──────────────────────────────────────────────────────────
  async function loadProgress(batchId) {
    const key = Core.storageKey(batchId);
    const saved = await chrome.storage.local.get({ [key]: null });
    return saved[key] || { answers: {}, attempts: {}, imported: false };
  }

  async function saveProgress() {
    if (!state.batchId) return;
    await chrome.storage.local.set({
      [Core.storageKey(state.batchId)]: { answers: state.answers, attempts: state.attempts, imported: state.imported },
      [ACTIVE_KEY]: state.imported ? null : state.batchId,
    });
  }

  // ── DOM cua ChatGPT (chatgpt-dom.js) ─────────────────────────────────────
  const sleep = Dom.sleep;
  const ask = (prompt) => Dom.ask(prompt, () => state.stopRequested);

  // ── Vong chay ────────────────────────────────────────────────────────────
  async function runLoop() {
    if (state.running) return;
    state.running = true;
    state.stopRequested = false;
    render();
    try {
      for (;;) {
        if (state.stopRequested) break;
        const chunk = Core.nextChunk(state.data.chunks, state.answers, state.attempts);
        if (!chunk) break;
        const tries = state.attempts[chunk.index] || 0;
        const missing = Core.missingNumbers(chunk, state.answers);
        const prompt = tries === 0 ? chunk.prompt : Core.buildRetryPrompt(chunk, missing);
        setStatus(`⏳ Đợt ${chunk.index + 1}/${state.data.chunks.length}${tries ? ` — hỏi lại ${missing.length} dòng thiếu` : ''}…`);
        const reply = await ask(prompt);
        // Chi tinh luot khi ChatGPT da tra loi — loi truoc khi gui khong ton luot hoi lai.
        state.attempts = { ...state.attempts, [chunk.index]: tries + 1 };
        const got = Core.extractNumbered(reply, new Set(missing));
        state.answers = { ...state.answers, ...got };
        await saveProgress();
        log(`Đợt ${chunk.index + 1}: nhận ${Object.keys(got).length}/${missing.length} dòng.`);
        render();
        await sleep(BETWEEN_CHUNKS_MS);
      }
      if (!state.stopRequested) await importToServer();
    } catch (err) {
      setStatus(`⚠️ ${err.message}`);
      log(`Dừng: ${err.message}`);
    } finally {
      state.running = false;
      render();
    }
  }

  async function importToServer() {
    const text = Core.mergeTranslations(state.data.prefill_text, state.answers);
    setStatus('⏳ Đang nhập bản dịch về server…');
    try {
      const result = await api(`/api/translate-batch/${encodeURIComponent(state.batchId)}/import`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ translation: text }),
      });
      state.imported = true;
      await saveProgress();
      setStatus(`✅ Đã nhập ${result.total_lectures || ''} video — server đang lồng tiếng. Xem tiến độ ở dashboard.`);
      log(result.status === 'already_running' ? 'Lô đang chạy sẵn, bản dịch đã được cập nhật.' : 'Đã bắt đầu lồng tiếng cả lô.');
    } catch (err) {
      const rows = (err.detail && err.detail.lectures) || [];
      const bad = rows.filter((r) => r.missing > 0).map((r) => `${r.title}: thiếu ${r.missing}/${r.expected}`);
      setStatus(`❌ Server từ chối: ${err.message}`);
      if (bad.length) log(bad.join('\n'));
    }
  }

  // ── Bang dieu khien ─────────────────────────────────────────────────────
  let ui = null;

  function mountPanel() {
    if (ui) return ui;
    const host = document.createElement('div');
    host.id = 'udemy-chatgpt-bridge';
    host.style.cssText = 'position:fixed;right:16px;bottom:96px;z-index:2147483647;';
    const shadow = host.attachShadow({ mode: 'open' });
    shadow.innerHTML = `
      <style>
        .box{width:320px;font:13px/1.45 'Be Vietnam Pro','Segoe UI',system-ui,sans-serif;background:#191e1b;color:#ece8dd;border:1px solid #3a443e;border-radius:14px;
             box-shadow:0 2px 0 rgba(0,0,0,.4),0 24px 60px -18px rgba(0,0,0,.8);padding:12px 14px;}
        .head{display:flex;justify-content:space-between;align-items:center;font-weight:600;margin-bottom:6px}
        .title{font-size:12px;color:#9a968a;margin-bottom:8px;word-break:break-word}
        .bar{height:6px;background:#0d110f;border-radius:3px;overflow:hidden;margin:6px 0}
        .bar i{display:block;height:100%;background:#5fcf98;width:0}
        .status{min-height:18px;white-space:pre-line}
        .log{max-height:120px;overflow:auto;font-size:11px;color:#9a968a;white-space:pre-line;margin-top:6px}
        .row{display:flex;gap:6px;margin-top:8px}
        button{flex:1;border:0;border-radius:8px;padding:7px 8px;font-weight:600;cursor:pointer;background:#a3b8ff;color:#0d1634}
        button.alt{background:#212723;color:#ece8dd;box-shadow:inset 0 0 0 1px #3a443e}
        button:disabled{opacity:.5;cursor:default}
        .x{flex:0;background:none;color:#9a968a;padding:0 4px}
      </style>
      <div class="box">
        <div class="head"><span>🤖 Dịch lô bằng ChatGPT</span><button class="x" data-act="close" title="Ẩn">✕</button></div>
        <div class="title" data-ref="title">Đang tải lô…</div>
        <div class="bar"><i data-ref="bar"></i></div>
        <div data-ref="count"></div>
        <div class="status" data-ref="status"></div>
        <div class="row">
          <button data-act="start">▶ Bắt đầu</button>
          <button class="alt" data-act="pause">⏸ Tạm dừng</button>
        </div>
        <div class="row"><button class="alt" data-act="import">📥 Nhập ngay phần đã dịch</button></div>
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
    act('pause').addEventListener('click', () => { state.stopRequested = true; setStatus('⏸ Sẽ dừng sau khi ChatGPT trả lời xong đợt hiện tại.'); });
    act('import').addEventListener('click', () => { if (!state.running) importToServer().then(render); });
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
    const s = Core.summarize(state.data.chunks, state.answers);
    ui.ref('title').textContent = `${state.data.course_title || state.batchId} — ${state.data.total_segments} câu`
      + (state.data.prefilled_count ? ` (${state.data.prefilled_count} câu của video đã xong được giữ nguyên)` : '');
    ui.ref('bar').style.width = `${s.totalLines ? Math.round((100 * s.translated) / s.totalLines) : 100}%`;
    ui.ref('count').textContent = `Đợt ${s.doneChunks}/${s.totalChunks} xong · ${s.translated}/${s.totalLines} câu đã dịch`;
    ui.act('start').disabled = state.running || state.imported;
    ui.act('start').textContent = s.translated ? '▶ Tiếp tục' : '▶ Bắt đầu';
    ui.act('pause').disabled = !state.running;
    ui.act('import').disabled = state.running || !s.translated;
  }

  async function open(batchId) {
    if (state.running || state.batchId === batchId) return;
    mountPanel();
    ui.host.style.display = '';
    state.batchId = batchId;
    try {
      const [data, progress] = await Promise.all([
        api(`/api/translate-batch/${encodeURIComponent(batchId)}/chatgpt-chunks`),
        loadProgress(batchId),
      ]);
      state.data = data;
      state.answers = progress.answers || {};
      state.attempts = progress.attempts || {};
      state.imported = Boolean(progress.imported);
      await chrome.storage.local.set({ [ACTIVE_KEY]: state.imported ? null : batchId });
      render();
      if (!data.chunks.length) setStatus('Không còn câu nào cần dịch — mọi video trong lô đã xong.');
      else if (state.imported) setStatus('✅ Lô này đã được nhập trước đó.');
      else setStatus('Bấm "Bắt đầu". Để tab này hiển thị (có thể kéo ra cửa sổ riêng) — tab bị ẩn lâu Chrome sẽ chạy chậm lại.');
    } catch (err) {
      state.batchId = null;
      ui.ref('title').textContent = batchId;
      setStatus(`❌ Không lấy được lô từ server: ${err.message}\nKiểm tra server lồng tiếng đang chạy (start.bat).`);
    }
  }

  async function boot() {
    const fromHash = Core.parseBatchIdFromHash(location.hash);
    if (fromHash) {
      open(fromHash);
      return;
    }
    // Gui tin dau tien lam ChatGPT doi URL sang /c/<id> (mat #hash); tai lai
    // trang giua chung thi mo lai bang cua lo dang lam do.
    const saved = await chrome.storage.local.get({ [ACTIVE_KEY]: null });
    if (saved[ACTIVE_KEY]) open(saved[ACTIVE_KEY]);
  }

  window.addEventListener('hashchange', () => {
    const id = Core.parseBatchIdFromHash(location.hash);
    if (id) open(id);
  });
  boot();
})();
