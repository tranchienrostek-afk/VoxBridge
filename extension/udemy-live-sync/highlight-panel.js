// "⭐ Đánh dấu đoạn này" + "🎬 Video trình bày" trên bài đã lồng tiếng xong.
// Lớp phủ cố định (fixed) — KHÔNG đụng vào layout/video của trang.
// Dữ liệu bài lấy qua UdemyLiveSyncBridge (content.js); logic thuần ở highlight-core.js.
(() => {
  const Core = globalThis.UdemyHighlightCore;
  const bridge = () => globalThis.UdemyLiveSyncBridge;
  if (!Core || document.getElementById('lsh-bar')) return;

  const POLL_MS = 3000;
  const ui = {
    syncId: null, sections: [], selected: [], stars: [], style: 'slides', job: null, pollTimer: null, barTimer: null,
  };

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  // ─── Thanh nút nổi ────────────────────────────────────────────────────────
  const bar = el('div', 'lsh-bar');
  bar.id = 'lsh-bar';
  bar.hidden = true;
  const starBtn = el('button', 'lsh-btn', '⭐ Đánh dấu đoạn này');
  starBtn.type = 'button';
  starBtn.title = 'Đánh dấu đoạn đang nghe là quan trọng';
  const openBtn = el('button', 'lsh-btn primary', '🎬 Video trình bày');
  openBtn.type = 'button';
  const toast = el('div', 'lsh-toast');
  toast.hidden = true;
  bar.append(starBtn, openBtn, toast);
  document.documentElement.appendChild(bar);

  // ─── Hộp thoại chọn đoạn ──────────────────────────────────────────────────
  const overlay = el('div', 'lsh-overlay');
  overlay.hidden = true;
  const card = el('div', 'lsh-card');
  const head = el('div', 'lsh-head');
  head.append(el('h2', '', '🎬 Tạo video trình bày từ đoạn đã chọn'));
  const closeBtn = el('button', 'lsh-icon', '×');
  closeBtn.type = 'button';
  closeBtn.title = 'Đóng';
  head.append(closeBtn);
  const hint = el('p', 'lsh-hint',
    'Tick đoạn muốn giữ — đoạn bạn đã ⭐ được chọn sẵn. Bấm mốc giờ để nghe lại đoạn đó. '
    + 'Video mới dùng đúng giọng Việt đã lồng của các đoạn này.');
  const tools = el('div', 'lsh-tools');
  const allBtn = el('button', 'lsh-link', 'Chọn tất cả');
  const noneBtn = el('button', 'lsh-link', 'Bỏ chọn');
  const starsOnlyBtn = el('button', 'lsh-link', 'Chỉ đoạn ⭐');
  [allBtn, noneBtn, starsOnlyBtn].forEach((b) => { b.type = 'button'; });
  tools.append(allBtn, noneBtn, starsOnlyBtn);
  const list = el('div', 'lsh-list');
  const styleBox = el('div', 'lsh-style');
  const styles = [
    ['slides', 'Slide tự động', 'Server tự dựng tới khi xong (vài phút).'],
    ['claude', 'Bản đẹp qua Claude Code', 'Nhận prompt để dán vào Claude Code; Claude thiết kế slide đẹp.'],
  ];
  for (const [value, label, desc] of styles) {
    const row = el('label', 'lsh-radio');
    const input = el('input');
    input.type = 'radio';
    input.name = 'lsh-style';
    input.value = value;
    input.checked = value === ui.style;
    input.addEventListener('change', () => { ui.style = value; });
    const text = el('span');
    text.append(el('b', '', label), el('small', '', ` — ${desc}`));
    row.append(input, text);
    styleBox.append(row);
  }
  const foot = el('div', 'lsh-foot');
  const summary = el('div', 'lsh-summary');
  const createBtn = el('button', 'lsh-btn primary', 'Tạo video');
  createBtn.type = 'button';
  foot.append(summary, createBtn);
  const status = el('div', 'lsh-status');
  const resultBox = el('div', 'lsh-result');
  card.append(head, hint, tools, list, styleBox, foot, status, resultBox);
  overlay.append(card);
  document.documentElement.appendChild(overlay);

  // ─── Trạng thái ───────────────────────────────────────────────────────────
  function currentManifest() {
    const b = bridge();
    return b ? b.current().manifest : null;
  }

  async function loadStars(syncId) {
    try {
      const got = await chrome.storage.local.get(Core.starKey(syncId));
      return Array.isArray(got[Core.starKey(syncId)]) ? got[Core.starKey(syncId)] : [];
    } catch {
      return [];
    }
  }

  async function saveStars(syncId, stars) {
    try {
      await chrome.storage.local.set({ [Core.starKey(syncId)]: stars });
    } catch { /* extension vừa tải lại: bỏ qua */ }
  }

  function showToast(text) {
    toast.textContent = text;
    toast.hidden = false;
    clearTimeout(showToast.timer);
    showToast.timer = setTimeout(() => { toast.hidden = true; }, 2500);
  }

  // Extension vừa tải lại -> script này mồ côi: gỡ UI để bản inject mới dựng lại.
  function contextAlive() {
    try {
      return Boolean(globalThis.chrome && chrome.runtime && chrome.runtime.id);
    } catch {
      return false;
    }
  }

  function teardown() {
    clearInterval(ui.barTimer);
    clearTimeout(ui.pollTimer);
    bar.remove();
    overlay.remove();
  }

  function switchLecture(syncId) {
    // Mọi thứ của bài cũ bỏ hết NGAY (đồng bộ): không để đoạn đã tick / ⭐ của bài A sang bài B.
    clearTimeout(ui.pollTimer);
    ui.syncId = syncId;
    ui.sections = [];
    ui.selected = [];
    ui.stars = [];
    ui.job = null;
    closeDialog();
    loadStars(syncId).then((stars) => {
      if (ui.syncId !== syncId) return;
      ui.stars = Core.addStarsFrom(stars, ui.stars);
      renderOpenLabel();
    });
  }

  function refreshBar() {
    if (!contextAlive()) {
      teardown();
      return;
    }
    const manifest = currentManifest();
    const ready = Core.isDubComplete(manifest);
    bar.hidden = !ready;
    if (!ready) return;
    if (manifest.sync_id !== ui.syncId) switchLecture(manifest.sync_id);
    renderOpenLabel();
  }

  function renderOpenLabel() {
    openBtn.textContent = ui.stars.length ? `🎬 Video trình bày (${ui.stars.length}⭐)` : '🎬 Video trình bày';
  }

  async function api(path, init) {
    const response = await bridge().fetchLocal(path, init);
    let body = null;
    try { body = await response.json(); } catch { /* không phải JSON */ }
    if (!response.ok) throw new Error((body && body.detail) || `Server trả ${response.status}`);
    return body;
  }

  async function ensureSections() {
    if (ui.sections.length) return ui.sections;
    const sid = ui.syncId;
    const body = await api(`/api/live-sync/${encodeURIComponent(sid)}/sections`);
    if (ui.syncId !== sid) throw new Error('Đã chuyển sang bài khác.');
    ui.sections = body.sections || [];
    return ui.sections;
  }

  // ─── Đánh dấu ─────────────────────────────────────────────────────────────
  starBtn.addEventListener('click', async () => {
    const b = bridge();
    if (!b || !ui.syncId) return;
    const t = b.current().timeSeconds;
    if (t === null) return;
    const sid = ui.syncId;
    ui.stars = Core.addStar(ui.stars, t);
    await saveStars(sid, ui.stars);
    renderOpenLabel();
    let where = '';
    try {
      const idx = Core.sectionForTime(await ensureSections(), t);
      if (idx !== null) where = ` (đoạn ${idx + 1})`;
    } catch { /* chưa lấy được danh sách đoạn: vẫn lưu mốc giờ */ }
    showToast(`Đã đánh dấu ${Core.formatTime(t)}${where}`);
  });

  // ─── Hộp thoại ────────────────────────────────────────────────────────────
  function renderList() {
    list.replaceChildren();
    const starred = new Set(Core.starredSections(ui.sections, ui.stars));
    for (const sec of ui.sections) {
      const row = el('label', 'lsh-row');
      const box = el('input');
      box.type = 'checkbox';
      box.checked = ui.selected.includes(sec.index);
      box.addEventListener('change', () => { ui.selected = Core.toggle(ui.selected, sec.index); renderSummary(); });
      const time = el('button', 'lsh-time', `${Core.formatTime(sec.start)}–${Core.formatTime(sec.end)}`);
      time.type = 'button';
      time.title = 'Nghe lại đoạn này';
      time.addEventListener('click', (event) => { event.preventDefault(); bridge().seek(sec.start); });
      const text = el('span', 'lsh-preview', `${starred.has(sec.index) ? '⭐ ' : ''}${sec.preview}`);
      row.append(box, time, text);
      list.append(row);
    }
    renderSummary();
  }

  function renderSummary() {
    const info = Core.summarize(ui.sections, ui.selected);
    summary.textContent = info.label;
    createBtn.disabled = !info.count || Boolean(ui.job && Core.describeJob(ui.job).busy);
  }

  function renderJob() {
    const view = Core.describeJob(ui.job);
    status.textContent = view.text;
    resultBox.replaceChildren();
    if (view.done && ui.job.video_file) {
      const link = el('a', 'lsh-btn primary', '▶ Mở video');
      link.href = `${bridge().baseUrl()}/api/downloads/${encodeURIComponent(ui.job.video_file)}`;
      link.target = '_blank';
      link.rel = 'noopener';
      resultBox.append(link);
    }
    if (view.prompt) {
      const area = el('textarea', 'lsh-prompt');
      area.readOnly = true;
      area.value = view.prompt;
      const copy = el('button', 'lsh-btn', '📋 Copy prompt');
      copy.type = 'button';
      copy.addEventListener('click', async () => {
        try { await navigator.clipboard.writeText(view.prompt); copy.textContent = '✅ Đã copy'; } catch { area.select(); }
      });
      resultBox.append(area, copy);
    }
    renderSummary();
  }

  async function openDialog() {
    if (!ui.syncId) {
      bar.hidden = false;
      showToast('Bài này chưa lồng tiếng xong (hoặc chưa kết nối) — đợi xong rồi bấm lại.');
      return;
    }
    overlay.hidden = false;
    status.textContent = '⏳ Đang lấy danh sách đoạn...';
    try {
      await ensureSections();
      // Giữ lựa chọn tay của lần mở trước; lần đầu = các đoạn đã ⭐.
      if (!ui.selected.length) ui.selected = Core.starredSections(ui.sections, ui.stars);
      status.textContent = '';
      renderList();
      renderJob();
    } catch (err) {
      status.textContent = `❌ ${err.message}`;
    }
  }

  function closeDialog() {
    overlay.hidden = true;
  }

  async function poll() {
    clearTimeout(ui.pollTimer);
    if (!ui.job || !Core.describeJob(ui.job).busy) return;
    const sid = ui.syncId;
    let next;
    try {
      next = await api(`/api/live-sync/${encodeURIComponent(sid)}/highlight/${ui.job.key}`);
    } catch (err) {
      next = { status: 'error', message: err.message };
    }
    if (ui.syncId !== sid) return;  // đã sang bài khác trong lúc chờ
    ui.job = next;
    renderJob();
    if (Core.describeJob(ui.job).busy) ui.pollTimer = setTimeout(poll, POLL_MS);
  }

  createBtn.addEventListener('click', async () => {
    if (!ui.selected.length) return;
    createBtn.disabled = true;
    status.textContent = '⏳ Đang gửi yêu cầu...';
    const sid = ui.syncId;
    try {
      ui.job = await api(`/api/live-sync/${encodeURIComponent(sid)}/highlight`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sections: ui.selected, style: ui.style }),
      });
    } catch (err) {
      ui.job = { status: 'error', message: err.message };
    }
    renderJob();
    poll();
  });

  allBtn.addEventListener('click', () => { ui.selected = ui.sections.map((s) => s.index); renderList(); });
  noneBtn.addEventListener('click', () => { ui.selected = []; renderList(); });
  starsOnlyBtn.addEventListener('click', () => { ui.selected = Core.starredSections(ui.sections, ui.stars); renderList(); });
  openBtn.addEventListener('click', openDialog);
  closeBtn.addEventListener('click', closeDialog);
  overlay.addEventListener('click', (event) => { if (event.target === overlay) closeDialog(); });

  if (globalThis.chrome && chrome.runtime && chrome.runtime.onMessage) {
    chrome.runtime.onMessage.addListener((message) => {
      if (message && message.type === 'highlight:open') {
        refreshBar();
        openDialog();
      }
      return false;
    });
  }

  ui.barTimer = setInterval(refreshBar, 2000);
  refreshBar();
})();
