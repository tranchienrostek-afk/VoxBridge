(function initPopup() {
  const QD = globalThis.UdemyQuickDub;
  const Prefs = globalThis.UdemyViewerPrefs;
  const PORT_KEY = 'quickDub:port';
  const STATUS_POLL_MS = 2000;
  const SAVE_DEBOUNCE_MS = 150;

  const $ = (selector) => document.querySelector(selector);
  const els = {
    page: $('[data-page]'),
    dub: $('[data-dub]'),
    dubLabel: $('[data-dub-label]'),
    statusBox: $('[data-status-box]'),
    statusText: $('[data-status-text]'),
    statusEta: $('[data-status-eta]'),
    statusBar: $('[data-status-bar]'),
    notice: $('[data-notice]'),
    voices: Array.from(document.querySelectorAll('input[name="voice"]')),
    dubVolume: $('[data-dub-volume]'),
    dubVolumeLabel: $('[data-dub-volume-label]'),
    originalVolume: $('[data-original-volume]'),
    originalVolumeLabel: $('[data-original-volume-label]'),
    bilingual: $('[data-bilingual]'),
    size: $('[data-size]'),
    sizeLabel: $('[data-size-label]'),
    swatches: Array.from(document.querySelectorAll('[data-swatches] button')),
    colorCustom: $('[data-color-custom]'),
    bg: $('[data-bg]'),
    bgLabel: $('[data-bg-label]'),
    font: $('[data-font]'),
    weight: $('[data-weight]'),
    previewSub: $('[data-preview-sub]'),
    previewOriginal: $('[data-preview-original]'),
    reset: $('[data-reset]'),
  };

  let prefs = Prefs.normalizePrefs(null);
  let tab = null;
  let base = QD.serverBase(QD.DEFAULT_PORT);
  let saveTimer = null;
  let starting = false;

  const pct = (value) => `${Math.round(value * 100)}%`;

  function showNotice(message) {
    els.notice.hidden = !message;
    els.notice.textContent = message || '';
  }

  function renderPrefs() {
    els.voices.forEach((input) => { input.checked = input.value === prefs.voiceGender; });
    els.dubVolume.value = Math.round(prefs.dubVolume * 100);
    els.dubVolumeLabel.textContent = pct(prefs.dubVolume);
    els.originalVolume.value = Math.round(prefs.originalVolume * 100);
    els.originalVolumeLabel.textContent = pct(prefs.originalVolume);
    els.bilingual.checked = prefs.bilingual;

    const sub = prefs.subtitle;
    els.size.value = sub.size;
    els.sizeLabel.textContent = `${sub.size}px`;
    els.swatches.forEach((button) => {
      button.setAttribute('aria-pressed', String(button.dataset.color === sub.color));
    });
    els.colorCustom.value = sub.color;
    els.bg.value = Math.round(sub.bgOpacity * 100);
    els.bgLabel.textContent = pct(sub.bgOpacity);
    els.font.value = sub.font;
    els.weight.value = sub.weight;

    const vars = Prefs.subtitleCssVars(prefs);
    els.previewSub.style.color = vars['--lsv-color'];
    els.previewSub.style.background = vars['--lsv-bg'];
    els.previewSub.style.fontFamily = vars['--lsv-font'];
    els.previewSub.style.fontWeight = vars['--lsv-weight'];
    // Popup hep: xem truoc o 60% co chu that.
    els.previewSub.style.fontSize = `${Math.round(sub.size * 0.6)}px`;
    els.previewOriginal.hidden = !prefs.bilingual;
  }

  // Bang Live Sync tren trang nghe chrome.storage.onChanged, nen luu la ap dung ngay.
  function updatePrefs(patch, subtitlePatch) {
    prefs = Prefs.normalizePrefs({
      ...prefs,
      ...(patch || {}),
      subtitle: { ...prefs.subtitle, ...(subtitlePatch || {}) },
    });
    renderPrefs();
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => {
      chrome.storage.local.set({ [Prefs.PREFS_KEY]: prefs });
    }, SAVE_DEBOUNCE_MS);
  }

  function renderJob(job) {
    const view = QD.describeJob(job);
    els.statusBox.hidden = !job;
    els.statusBox.dataset.tone = view.tone;
    els.statusText.textContent = view.text;
    els.statusEta.textContent = view.eta;
    els.statusBar.style.width = `${view.progress}%`;
    els.dubLabel.textContent = view.buttonLabel;
    els.dub.disabled = starting || view.busy || !tab || !QD.isDubbableUrl(tab.url);
  }

  async function refreshStatus() {
    if (!tab || !QD.isDubbableUrl(tab.url)) return;
    try {
      const response = await fetch(`${base}/api/quick-dub/status?url=${encodeURIComponent(tab.url)}`);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const body = await response.json();
      showNotice('');
      renderJob(body.job);
    } catch {
      showNotice('Chưa bật chương trình lồng tiếng trên máy. Hãy mở start.bat rồi mở lại bảng này.');
      els.dub.disabled = true;
    }
  }

  async function startDub() {
    if (!tab) return;
    starting = true;
    els.dub.disabled = true;
    els.dubLabel.textContent = 'Đang bắt đầu…';
    showNotice('');
    try {
      const result = await chrome.runtime.sendMessage({ type: 'quick-dub:start', tabId: tab.id, url: tab.url });
      if (!result || !result.ok) {
        showNotice((result && result.message) || 'Không bắt đầu được. Thử lại sau.');
      }
      if (result && result.job) renderJob(result.job);
    } catch {
      showNotice('Extension vừa được cập nhật — hãy tải lại trang rồi thử lại.');
    } finally {
      starting = false;
      refreshStatus();
    }
  }

  function bindControls() {
    els.dub.addEventListener('click', startDub);
    els.voices.forEach((input) => input.addEventListener('change', () => {
      if (input.checked) updatePrefs({ voiceGender: input.value });
    }));
    els.dubVolume.addEventListener('input', () => updatePrefs({ dubVolume: Number(els.dubVolume.value) / 100 }));
    els.originalVolume.addEventListener('input', () => {
      updatePrefs({ originalVolume: Number(els.originalVolume.value) / 100 });
    });
    els.bilingual.addEventListener('change', () => updatePrefs({ bilingual: els.bilingual.checked }));
    els.size.addEventListener('input', () => updatePrefs(null, { size: Number(els.size.value) }));
    els.swatches.forEach((button) => button.addEventListener('click', () => {
      updatePrefs(null, { color: button.dataset.color });
    }));
    els.colorCustom.addEventListener('input', () => updatePrefs(null, { color: els.colorCustom.value }));
    els.bg.addEventListener('input', () => updatePrefs(null, { bgOpacity: Number(els.bg.value) / 100 }));
    els.font.addEventListener('change', () => updatePrefs(null, { font: els.font.value }));
    els.weight.addEventListener('change', () => updatePrefs(null, { weight: els.weight.value }));
    els.reset.addEventListener('click', () => {
      prefs = Prefs.withSubtitleDefaults(prefs);
      updatePrefs();
    });
  }

  async function init() {
    bindControls();
    const saved = await chrome.storage.local.get({ [Prefs.PREFS_KEY]: null, [PORT_KEY]: QD.DEFAULT_PORT });
    prefs = Prefs.normalizePrefs(saved[Prefs.PREFS_KEY]);
    base = QD.serverBase(saved[PORT_KEY]);
    renderPrefs();

    const [activeTab] = await chrome.tabs.query({ active: true, currentWindow: true });
    tab = activeTab || null;
    if (!tab || !QD.isDubbableUrl(tab.url)) {
      els.page.textContent = 'Trang này không có video để lồng tiếng';
      showNotice('Hãy mở trang có video (YouTube, Udemy, Coursera…) rồi bấm lại icon.');
      renderJob(null);
      els.dub.disabled = true;
      return;
    }
    els.page.textContent = tab.title || new URL(tab.url).hostname;
    els.page.title = tab.url;
    renderJob(null);
    await refreshStatus();
    setInterval(refreshStatus, STATUS_POLL_MS);
  }

  init();
})();
