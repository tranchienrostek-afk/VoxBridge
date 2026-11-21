importScripts('quick-dub.js', 'local-fetch.js', 'viewer-prefs.js', 'chatgpt-bridge-core.js');

const QD = self.UdemyQuickDub;
const LF = self.UdemyLocalFetch;
const Prefs = self.UdemyViewerPrefs;
const Bridge = self.UdemyChatgptBridge;
const PENDING_KEY = 'quickDub:pending';
const PORT_KEY = 'quickDub:port';
const POLL_ALARM = 'quick-dub-poll';
const START_COMMAND = 'quick-dub-start';
const MENU_DUB_PAGE = 'quick-dub-page';
const MENU_DUB_LINK = 'quick-dub-link';
const MENU_OPEN_PANEL = 'open-live-sync-panel';
const PANEL_FILES = ['sync-controller.js', 'local-fetch.js', 'viewer-prefs.js', 'content.js', 'highlight-core.js', 'highlight-panel.js'];
// Cho content script vua nap dang ky listener truoc khi bao "quick-dub:started".
const PANEL_BOOT_DELAY_MS = 400;

// ── Loi vao: popup (nut lon), phim tat Alt+Shift+D, menu chuot phai ────────
chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({ id: MENU_DUB_PAGE, title: 'Lồng tiếng Việt video trang này', contexts: ['page', 'video'] });
    chrome.contextMenus.create({ id: MENU_DUB_LINK, title: 'Lồng tiếng Việt video ở link này', contexts: ['link'] });
    chrome.contextMenus.create({ id: MENU_OPEN_PANEL, title: 'Mở bảng Live Sync trên trang này', contexts: ['action'] });
  });
});

// Nap lai/cap nhat extension lam moi tab dang mo thanh "mo coi": bom lai bang
// vao cac tab thuoc trang duoc phep de khong ai phai F5.
async function reinjectOpenTabs() {
  const matches = (chrome.runtime.getManifest().content_scripts || [])[0]?.matches || [];
  let tabs = [];
  try {
    tabs = await chrome.tabs.query({ url: matches });
  } catch {
    return;
  }
  await Promise.all(tabs.filter((tab) => tab.id && !tab.discarded).map((tab) => injectPanel(tab.id)));
}
chrome.runtime.onInstalled.addListener(() => { reinjectOpenTabs(); });
chrome.runtime.onStartup.addListener(() => { reinjectOpenTabs(); });

chrome.commands.onCommand.addListener(async (command, tab) => {
  if (command !== START_COMMAND) return;
  const target = tab || (await chrome.tabs.query({ active: true, currentWindow: true }))[0];
  if (target) startQuickDub(target.id, target.url);
});

chrome.contextMenus.onClicked.addListener((info, tab) => {
  const tabId = tab && tab.id;
  if (info.menuItemId === MENU_DUB_PAGE) startQuickDub(tabId, (tab && tab.url) || info.pageUrl);
  if (info.menuItemId === MENU_DUB_LINK) startQuickDub(tabId, info.linkUrl, { fromLink: true });
  if (info.menuItemId === MENU_OPEN_PANEL && tabId) injectPanel(tabId);
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === POLL_ALARM) pollPendingJobs();
});

chrome.notifications.onClicked.addListener((notificationId) => {
  if (notificationId.startsWith('http')) chrome.tabs.create({ url: notificationId });
  chrome.notifications.clear(notificationId);
});

// Cau noi cho content script goi server tren may (xem local-fetch.js).
chrome.runtime.onConnect.addListener((port) => {
  LF.serveLocalFetchPort(port, fetch, isDubbingServerUrl);
});

// Chi dung cong server long tieng va cong sidecar (cong - 1), khong phai bat
// ky dich vu nao tren 127.0.0.1.
async function isDubbingServerUrl(raw) {
  const saved = await chrome.storage.local.get({ [PORT_KEY]: QD.DEFAULT_PORT });
  const main = Number(new URL(QD.serverBase(saved[PORT_KEY])).port);
  return QD.allowedServerPorts(main).includes(Number(new URL(raw).port));
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message.type === 'get_cookies') {
    chrome.cookies.getAll({ url: message.url }, (cookies) => {
      sendResponse({ cookies: cookies || [] });
    });
    return true; // Keep message channel open for async sendResponse
  }
  if (message.type === 'quick-dub:start') {
    startQuickDub(message.tabId, message.url, { fromPopup: true }).then(sendResponse);
    return true;
  }
  if (message.type === 'chatgpt-fetch-image') {
    fetchChatgptImage(message.url, sender).then(sendResponse);
    return true;
  }
  return false;
});

// Anh sketchnote ChatGPT ve co the nam o mien khac (files.oaiusercontent.com):
// content script khong fetch/ve canvas duoc -> background tai ho. Chi nhan yeu
// cau tu tab chatgpt.com va chi tai tu may chu anh cua ChatGPT.
const MAX_SKETCH_IMAGE_BYTES = 20 * 1024 * 1024;

async function fetchChatgptImage(url, sender) {
  let fromHost = '';
  try { fromHost = new URL(sender && sender.url).hostname; } catch { /* khong co url */ }
  if (fromHost !== 'chatgpt.com' || !Bridge.isChatgptImageUrl(url)) return { error: 'blocked' };
  try {
    const response = await fetch(url, { credentials: 'include' });
    if (!response.ok) return { error: `HTTP ${response.status}` };
    const blob = await response.blob();
    if (!blob.type.startsWith('image/')) return { error: 'không phải ảnh' };
    if (blob.size > MAX_SKETCH_IMAGE_BYTES) return { error: 'ảnh quá lớn' };
    const bytes = new Uint8Array(await blob.arrayBuffer());
    return { dataUrl: `data:${blob.type};base64,${LF.bytesToBase64(bytes)}` };
  } catch (err) {
    return { error: String((err && err.message) || err) };
  }
}

async function injectPanel(tabId) {
  try {
    await chrome.scripting.insertCSS({ target: { tabId }, files: ['panel.css'] });
    await chrome.scripting.executeScript({ target: { tabId }, files: PANEL_FILES });
    return true;
  } catch (err) {
    console.error('Panel injection failed:', err);
    return false;
  }
}

// Trang da co bang Live Sync (tu manifest hoac lan bam truoc) thi khong nap lai.
async function ensurePanel(tabId) {
  try {
    const reply = await chrome.tabs.sendMessage(tabId, { type: 'live-sync:ping' });
    if (reply && reply.ok && reply.panel !== false) return true;
  } catch {
    // Chua co content script tren trang nay.
  }
  const injected = await injectPanel(tabId);
  if (injected) await new Promise((resolve) => setTimeout(resolve, PANEL_BOOT_DELAY_MS));
  return injected;
}

async function serverBaseUrl() {
  const saved = await chrome.storage.local.get({ [PORT_KEY]: QD.DEFAULT_PORT });
  return QD.serverBase(saved[PORT_KEY]);
}

async function readPrefs() {
  const saved = await chrome.storage.local.get({ [Prefs.PREFS_KEY]: null });
  return Prefs.normalizePrefs(saved[Prefs.PREFS_KEY]);
}

function notify(message, { title = 'Lồng tiếng Việt', id = '' } = {}) {
  chrome.notifications.create(id, {
    type: 'basic',
    iconUrl: 'icons/icon128.png',
    title,
    message,
  });
}

function setBadge(tabId, badge) {
  const target = tabId ? { tabId } : {};
  chrome.action.setBadgeText({ ...target, text: badge.text }).catch(() => {});
  chrome.action.setBadgeBackgroundColor({ ...target, color: badge.color }).catch(() => {});
}

async function readCookies(url) {
  if (!QD.needsCookies(url)) return null;
  try {
    return await chrome.cookies.getAll({ url });
  } catch {
    return null;
  }
}

// Tra ve { ok, message?, job? } cho popup; loi vao khac (phim tat, menu) thi
// khong co giao dien nen bao bang notification.
async function startQuickDub(tabId, url, options = {}) {
  const fail = (message, title) => {
    setBadge(tabId, { text: '!', color: '#dc2626' });
    if (!options.fromPopup) notify(message, { title });
    return { ok: false, message };
  };

  if (!QD.isDubbableUrl(url)) {
    return fail('Hãy mở trang có video (YouTube, Udemy, Coursera...) rồi bấm lại.', 'Không có video');
  }

  setBadge(tabId, { text: '...', color: '#2563eb' });
  const [base, prefs, cookies] = await Promise.all([serverBaseUrl(), readPrefs(), readCookies(url)]);
  let response;
  try {
    response = await fetch(`${base}/api/quick-dub`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url, cookies, voice_gender: prefs.voiceGender }),
    });
  } catch {
    return fail('Chưa bật chương trình lồng tiếng trên máy. Hãy mở start.bat rồi bấm lại.', 'Không kết nối được');
  }

  const body = await response.json().catch(() => null);
  if (!response.ok || !body || !body.job) {
    return fail(QD.errorDetail(body, response.status), 'Không lồng tiếng được');
  }

  const job = body.job;
  setBadge(tabId, QD.badgeForJob(job));
  if (!options.fromPopup) notify(QD.startedMessage(body.output_mode, body.reused));
  if (body.output_mode === 'live_sync' && tabId && !options.fromLink) {
    // Trang la (khong nam trong content_scripts) chua co bang phat — nap vao.
    if (await ensurePanel(tabId)) {
      chrome.tabs.sendMessage(tabId, { type: 'quick-dub:started', jobId: job.id }).catch(() => {});
    }
  }
  await trackJob(job.id, { tabId, outputMode: body.output_mode });
  return { ok: true, job, outputMode: body.output_mode, reused: body.reused };
}

async function readPending() {
  const saved = await chrome.storage.local.get({ [PENDING_KEY]: {} });
  return saved[PENDING_KEY] || {};
}

async function trackJob(jobId, info) {
  const pending = await readPending();
  await chrome.storage.local.set({ [PENDING_KEY]: { ...pending, [jobId]: info } });
  // Service worker MV3 co the bi tat bat ky luc nao; alarm danh thuc lai de
  // tiep tuc theo doi (chu ky toi thieu Chrome cho phep la 30s).
  chrome.alarms.create(POLL_ALARM, { periodInMinutes: 0.5 });
}

async function pollPendingJobs() {
  const pending = await readPending();
  const ids = Object.keys(pending);
  if (!ids.length) {
    chrome.alarms.clear(POLL_ALARM);
    return;
  }

  const base = await serverBaseUrl();
  const remaining = { ...pending };
  for (const jobId of ids) {
    const outcome = await pollJob(base, jobId, pending[jobId]);
    if (outcome === 'finished') delete remaining[jobId];
  }
  await chrome.storage.local.set({ [PENDING_KEY]: remaining });
}

async function pollJob(base, jobId, info) {
  let job;
  try {
    const response = await fetch(`${base}/api/jobs/${encodeURIComponent(jobId)}`);
    if (response.status === 404) {
      setBadge(info.tabId, { text: '!', color: '#dc2626' });
      notify('Chương trình lồng tiếng đã khởi động lại nên mất tiến trình. Hãy bấm lại.', { title: 'Mất tiến trình' });
      return 'finished';
    }
    if (!response.ok) return 'pending';
    job = await response.json();
  } catch {
    return 'pending'; // Server tam tat / dang ban TTS — thu lai o luot sau.
  }

  setBadge(info.tabId, QD.badgeForJob(job));
  if (!QD.isTerminal(job)) return 'pending';

  if (job.status === 'error') {
    notify(job.error || 'Có lỗi khi lồng tiếng. Mở dashboard để xem chi tiết.', { title: 'Lồng tiếng thất bại' });
  } else if (info.outputMode === 'live_sync') {
    notify('Đã lồng tiếng xong toàn bộ video.');
  } else {
    const url = QD.resultUrl(base, job);
    if (url) {
      chrome.tabs.create({ url, active: false });
      notify('Video tiếng Việt đã xong và được mở ở tab mới. Bấm vào đây để xem.', { id: url });
    } else {
      notify('Đã lồng tiếng xong. Mở dashboard để tải video.');
    }
  }
  return 'finished';
}
