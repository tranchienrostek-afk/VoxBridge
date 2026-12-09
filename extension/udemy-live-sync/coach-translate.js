// Dich loi Coursera Coach sang tieng Viet ngay duoi tung doan.
//
// Trang: https://www.coursera.org/learn/<khoa>/coach/<id>/<slug>. Tin nhan cua
// Coach nam trong `[role=log] .coach-response`; tin cua nguoi dung khong thuoc
// khoi nay nen khong bi dich. Coach go tung chu nen moi doan (p, li, tieu de)
// chi duoc gui di dich khi noi dung da dung yen STABLE_MS; moi doan la mot
// request rieng, chay song song, nen doan dau hien truoc khi tin nhan ket thuc.
// Ban goc luon giu nguyen. Chi doc DOM, khong bao gio gui/sua o nhap cua nguoi dung.
(function initCoachTranslate(root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else {
    root.UdemyCoachTranslate = api;
    api.start(root);
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function factory() {
  const STABLE_MS = 350;
  const SCAN_MS = 250;
  const RETRY_MS = 3_000;
  const MAX_ATTEMPTS = 2;
  // Moi trang co mot "profile": cac doan can dich va phan tu de chen ban dich
  // sau no (anchor). Trang bai tap chen SAU `.rc-Option`, khong chen vao trong
  // <label>, de bam vao ban dich khong vo tinh chon dap an.
  const COACH_BLOCKS = ['p', 'li', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6']
    .map((tag) => `[role="log"] .coach-response ${tag}`).join(', ');
  const QUIZ_BLOCKS = '[data-testid="cml-viewer"] p, [data-testid="cml-viewer"] li';
  const PROFILES = {
    coach: { blocks: COACH_BLOCKS, anchorOf: (el) => el },
    quiz: { blocks: QUIZ_BLOCKS, anchorOf: (el) => el.closest('.rc-Option') || el },
  };
  const PORT_KEY = 'quickDub:port';
  const VI_ATTR = 'data-coach-vi';

  // Thuan: chon cac doan da dung yen du lau va chua duoc gui.
  // entries: [{ key, text, lastChangedAt, requested }]
  function pickStable(entries, now, stableMs) {
    return entries.filter((entry) =>
      !entry.requested
      && entry.text.trim().length > 0
      && now - entry.lastChangedAt >= stableMs);
  }

  function isCoachPage(pathname) {
    return /\/learn\/[^/]+\/coach\//.test(pathname || '');
  }

  function isQuizPage(pathname) {
    return /\/learn\/[^/]+\/assignment-submission\//.test(pathname || '');
  }

  function profileNameFor(pathname) {
    if (isCoachPage(pathname)) return 'coach';
    if (isQuizPage(pathname)) return 'quiz';
    return null;
  }

  // Chi dich chu nguoi dung that su thay: bo qua khoi bi thu nho/an (vd. mot
  // div 1x1 chua van ban dan cho tro ly AI nam trong de bai).
  function isVisibleBlock(el) {
    return el.offsetWidth > 2 && el.offsetHeight > 2;
  }

  function start(win) {
    if (!win.document || win.__udemyCoachTranslate) return;
    win.__udemyCoachTranslate = true;
    const LF = win.UdemyLocalFetch;
    const QD = win.UdemyQuickDub;
    if (!LF || !QD || !win.chrome || !win.chrome.runtime) return;

    const localFetch = LF.createLocalFetch(win.chrome.runtime, win.fetch.bind(win));
    const seen = new WeakMap();      // phan tu -> { text, lastChangedAt, requested, attempts }
    const done = new Map();          // van ban goc -> ban dich
    let warmed = false;

    async function postTranslate(texts) {
      const saved = await win.chrome.storage.local.get({ [PORT_KEY]: QD.DEFAULT_PORT });
      const response = await localFetch(`${QD.serverBase(saved[PORT_KEY])}/api/translate-text`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ texts }),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const body = await response.json();
      return body.translations || [];
    }

    // Lan goi AI dau tien cham (~9s), cac lan sau ~1s: goi mot cau ngan truoc.
    function warmUp() {
      if (warmed) return;
      warmed = true;
      postTranslate(['Hello']).catch(() => {});
    }

    function viNodeFor(anchor) {
      const el = anchor;
      const next = el.nextElementSibling;
      if (next && next.hasAttribute(VI_ATTR)) return next;
      const node = win.document.createElement('div');
      node.setAttribute(VI_ATTR, '');
      node.style.cssText = 'margin:2px 0 10px;padding:4px 10px;border-left:3px solid #0a7;'
        + 'color:#075;font-style:italic;white-space:pre-wrap;';
      el.insertAdjacentElement('afterend', node);
      return node;
    }

    function show(el, text, anchorOf) {
      const node = viNodeFor(anchorOf(el));
      if (node.textContent !== text) node.textContent = text;
    }

    async function translateBlock(el, record, anchorOf) {
      record.requested = true;
      record.attempts += 1;
      const source = record.text;
      show(el, 'Đang dịch…', anchorOf);
      try {
        const [translation] = await postTranslate([source]);
        if (!translation) throw new Error('empty');
        done.set(source, translation);
        if (seen.get(el) && seen.get(el).text === source) show(el, translation, anchorOf);
      } catch (err) {
        if (record.attempts < MAX_ATTEMPTS) {
          win.setTimeout(() => { record.requested = false; }, RETRY_MS);
        } else {
          show(el, '(Không dịch được đoạn này)', anchorOf);
        }
      }
    }

    function scan() {
      const profile = PROFILES[profileNameFor(win.location.pathname)];
      if (!profile) return;
      const now = Date.now();
      const pending = [];
      for (const el of win.document.querySelectorAll(profile.blocks)) {
        if (el.closest(`[${VI_ATTR}]`) || !isVisibleBlock(el)) continue;
        const text = (el.innerText || '').trim();
        let record = seen.get(el);
        if (!record) {
          record = { text, lastChangedAt: now, requested: false, attempts: 0 };
          seen.set(el, record);
        } else if (record.text !== text) {
          record.text = text;
          record.lastChangedAt = now;
          record.requested = false;
          record.attempts = 0;
        }
        const cached = done.get(text);
        if (cached !== undefined) {
          record.requested = true;
          show(el, cached, profile.anchorOf);   // React co the da xoa o ban dich: ve lai tu cache
          continue;
        }
        pending.push({ el, record, key: text, text, lastChangedAt: record.lastChangedAt,
          requested: record.requested });
      }
      for (const entry of pickStable(pending, now, STABLE_MS)) {
        warmUp();
        translateBlock(entry.el, entry.record, profile.anchorOf);
      }
    }

    win.setInterval(scan, SCAN_MS);
  }

  return { start, pickStable, isCoachPage, isQuizPage, profileNameFor, STABLE_MS };
});
