// Dieu khien giao dien chatgpt.com — dung chung cho "Dich lo" (chatgpt-bridge.js)
// va "Ve sketchnote" (chatgpt-sketchnote.js).
//
// MOI selector DOM cua ChatGPT nam trong SELECTORS — ChatGPT doi giao dien thi
// chi sua o day. Chua kiem chung tren giao dien that (Cloudflare chan trinh
// duyet an), nen moi buoc deu bao loi ro rang thay vi doan.
(() => {
  if (globalThis.UdemyChatgptDom) return;

  const SELECTORS = {
    composer: ['#prompt-textarea', 'div[contenteditable="true"][id*="prompt"]', 'textarea[name="prompt-textarea"]', 'main div[contenteditable="true"]'],
    send: ['button[data-testid="send-button"]', '#composer-submit-button', 'button[aria-label*="Send" i]', 'button[aria-label*="Gửi"]'],
    stop: ['button[data-testid="stop-button"]', 'button[aria-label*="Stop" i]', 'button[aria-label*="Dừng"]'],
    newChat: ['a[data-testid="create-new-chat-button"]', 'button[data-testid="create-new-chat-button"]',
      'a[aria-label*="New chat" i]', 'button[aria-label*="New chat" i]', 'a[aria-label*="Đoạn chat mới"]',
      'button[aria-label*="Đoạn chat mới"]', 'nav a[href="/"]'],
    assistant: '[data-message-author-role="assistant"]',
    // Giao dien 2026-10 (kiem tren chatgpt.com that): khong con author-role; moi tin
    // tra loi la mot khoi co message-id, tin nguoi dung nam trong user-message-bubble.
    message: '[data-chatgpt-selection-message-id]',
    userBubble: '[data-user-message-bubble]',
    turnState: '[data-talvt-turn-state]',
    images: 'main img',
    continueTexts: ['continue generating', 'tiếp tục tạo'],
    minImageSide: 400,
  };
  const TIMING = {
    replyStartMs: 90_000,      // tu luc gui toi khi co tin nhan tra loi moi
    replyTotalMs: 12 * 60_000, // mot cau tra loi (mo hinh suy luan co the lau)
    stableMs: 4_000,           // text dung yen bao lau thi coi la xong
    pollMs: 1_000,
    imageTotalMs: 8 * 60_000,  // ve mot anh (gio cao diem co the 3-5 phut)
    imageStableMs: 6_000,      // anh khong doi src + het "dang tao" bao lau thi coi la xong
    noImageGraceMs: 25_000,    // tra loi bang chu xong ma van khong co anh -> bao loi
  };

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const first = (list) => {
    for (const sel of list) {
      const node = document.querySelector(sel);
      if (node) return node;
    }
    return null;
  };
  const assistantNodes = () => {
    const legacy = document.querySelectorAll(SELECTORS.assistant);
    if (legacy.length) return Array.from(legacy);
    return Array.from(document.querySelectorAll(SELECTORS.message))
      .filter((node) => !node.closest(SELECTORS.userBubble));
  };
  const messageKey = (node) => node.getAttribute('data-chatgpt-selection-message-id')
    || node.getAttribute('data-message-id') || '';
  // Cuoc chat dai bi "ao hoa" (luot cu bi go khoi DOM) -> dem so tin khong tang
  // deu; nhan tin moi bang message-id chua co trong anh chup truoc khi gui.
  const assistantKeys = () => new Set(assistantNodes().map(messageKey).filter(Boolean));
  const hasFreshReply = (before) => (typeof before === 'number'
    ? assistantNodes().length > before
    : assistantNodes().some((node) => messageKey(node) && !before.has(messageKey(node))));
  const turnStillRunning = () => {
    const states = document.querySelectorAll(SELECTORS.turnState);
    const last = states[states.length - 1];
    return Boolean(last) && last.getAttribute('data-talvt-turn-state') !== 'complete';
  };
  const isGenerating = () => Boolean(first(SELECTORS.stop)) || turnStillRunning();
  const lastAssistantText = () => {
    const nodes = assistantNodes();
    return nodes.length ? nodes[nodes.length - 1].innerText || '' : '';
  };

  function composerText(node) {
    return node.tagName === 'TEXTAREA' ? node.value : node.innerText;
  }

  // Du dau VA du cuoi — kiem chu khong bi cat giua chung.
  function looksFilled(node, text) {
    const got = composerText(node).replace(/\s+/g, ' ');
    const flat = text.replace(/\s+/g, ' ').trim();
    return got.includes(flat.slice(0, 40)) && got.includes(flat.slice(-30));
  }

  async function fillComposer(text) {
    const node = first(SELECTORS.composer);
    if (!node) throw new Error('Không thấy ô chat của ChatGPT (chưa đăng nhập, hoặc ChatGPT đổi giao diện).');
    node.focus();
    if (node.tagName === 'TEXTAREA') {
      const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
      setter.call(node, text);
      node.dispatchEvent(new Event('input', { bubbles: true }));
    } else {
      // Go chu (insertText) truoc: dan (paste) mot doan dai co the bi ChatGPT
      // bien thanh file dinh kem thay vi chu trong o chat.
      document.execCommand('selectAll', false, null);
      document.execCommand('insertText', false, text);
      await sleep(400);
      if (!looksFilled(node, text)) {
        document.execCommand('selectAll', false, null);
        document.execCommand('delete', false, null);
        const data = new DataTransfer();
        data.setData('text/plain', text);
        node.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
      }
    }
    await sleep(500);
    if (!looksFilled(node, text)) throw new Error('Không điền được nội dung vào ô chat ChatGPT (giao diện có thể đã đổi).');
    return node;
  }

  async function clickSend(composer) {
    const deadline = Date.now() + 15_000;
    while (Date.now() < deadline) {
      const button = first(SELECTORS.send);
      if (button && !button.disabled) {
        button.click();
        return;
      }
      await sleep(400);
    }
    composer.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true }));
  }

  function findContinueButton() {
    return Array.from(document.querySelectorAll('button')).find((b) => {
      const label = (b.innerText || '').trim().toLowerCase();
      return label && SELECTORS.continueTexts.includes(label);
    }) || null;
  }

  // `before`: so tin tra loi (kieu cu) hoac Set message-id chup truoc khi gui.
  async function waitForReply(before, shouldStop) {
    const startedAt = Date.now();
    while (!hasFreshReply(before)) {
      if (shouldStop()) throw new Error('Đã tạm dừng.');
      // Giao dien moi chi gan message-id khi tra loi XONG; luc dang viet chi co
      // turn-state "in_progress" -> chua duoc coi la "khong tra loi".
      if (Date.now() - startedAt > TIMING.replyStartMs && !turnStillRunning()) {
        throw new Error('ChatGPT không trả lời (có thể hết lượt dùng, mất mạng hoặc cần xác minh). Kiểm tra tab rồi bấm "Tiếp tục".');
      }
      await sleep(TIMING.pollMs);
    }
    let lastText = '';
    let stableSince = Date.now();
    while (Date.now() - startedAt < TIMING.replyTotalMs) {
      await sleep(TIMING.pollMs);
      const text = lastAssistantText();
      if (text !== lastText) {
        lastText = text;
        stableSince = Date.now();
        continue;
      }
      // Text rong = con dang "suy nghi": khong bao gio coi la xong (neu selector nut Dung
      // het dung, khong duoc gui loi hoi lai chong len luc ChatGPT con dang tra loi).
      if (!text.trim() || isGenerating() || Date.now() - stableSince < TIMING.stableMs) continue;
      const more = findContinueButton();
      if (more) {
        more.click();
        stableSince = Date.now();
        continue;
      }
      return lastText;
    }
    throw new Error('ChatGPT trả lời quá lâu (quá 12 phút cho một đợt).');
  }

  async function ask(prompt, shouldStop) {
    const before = assistantKeys();
    const composer = await fillComposer(prompt);
    await clickSend(composer);
    return waitForReply(before, shouldStop);
  }

  // Mo doan chat moi (SPA, khong tai lai trang) de moi anh co ngu canh rieng.
  // Khong thay nut -> tiep tuc trong doan chat hien tai (van chay duoc).
  async function startNewChat() {
    const button = first(SELECTORS.newChat);
    if (!button) return false;
    button.click();
    const deadline = Date.now() + 10_000;
    while (Date.now() < deadline) {
      await sleep(500);
      if (!assistantNodes().length && first(SELECTORS.composer)) return true;
    }
    return false;
  }

  function largeImages() {
    return Array.from(document.querySelectorAll(SELECTORS.images)).filter((img) => img.complete
      && Math.min(img.naturalWidth, img.naturalHeight) >= SELECTORS.minImageSide
      && (img.currentSrc || img.src));
  }

  function snapshotImages() {
    return new Set(largeImages().map((img) => img.currentSrc || img.src));
  }

  // Cho anh MOI (src chua co trong `before`) ve xong: het trang thai "dang tao"
  // va src dung yen imageStableMs (ChatGPT hien anh mo dan truoc khi xong).
  async function waitForImage(before, assistantBefore, shouldStop) {
    const startedAt = Date.now();
    let lastSrc = '';
    let stableSince = Date.now();
    let textDoneSince = 0;
    while (Date.now() - startedAt < TIMING.imageTotalMs) {
      if (shouldStop()) throw new Error('Đã tạm dừng.');
      await sleep(TIMING.pollMs);
      const fresh = largeImages().filter((img) => !before.has(img.currentSrc || img.src));
      const img = fresh[fresh.length - 1] || null;
      const src = img ? img.currentSrc || img.src : '';
      if (src !== lastSrc) {
        lastSrc = src;
        stableSince = Date.now();
      }
      if (img && !isGenerating() && Date.now() - stableSince >= TIMING.imageStableMs) return img;
      const replied = assistantNodes().length > assistantBefore && lastAssistantText().trim();
      if (!img && replied && !isGenerating()) {
        textDoneSince = textDoneSince || Date.now();
        if (Date.now() - textDoneSince > TIMING.noImageGraceMs) {
          const excerpt = lastAssistantText().trim().slice(0, 220);
          throw new Error(`ChatGPT trả lời bằng chữ, không vẽ ảnh: "${excerpt}"`);
        }
      } else {
        textDoneSince = 0;
      }
      if (!img && !replied && Date.now() - startedAt > TIMING.replyStartMs * 2) {
        throw new Error('ChatGPT không phản hồi (có thể hết lượt tạo ảnh hoặc cần xác minh).');
      }
    }
    throw new Error('Vẽ ảnh quá lâu (quá 8 phút).');
  }

  function blobToDataUrl(blob) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(blob);
    });
  }

  // Lay anh ve dang data URL: fetch cung trang (cookie dang nhap) -> ve canvas
  // -> nho background tai (anh nam o mien khac, vd files.oaiusercontent.com).
  async function imageToDataUrl(img) {
    const src = img.currentSrc || img.src;
    try {
      const response = await fetch(src, { credentials: 'include' });
      if (response.ok) {
        const blob = await response.blob();
        if (blob.type.startsWith('image/')) return blobToDataUrl(blob);
      }
    } catch { /* thu cach khac */ }
    try {
      const canvas = document.createElement('canvas');
      canvas.width = img.naturalWidth;
      canvas.height = img.naturalHeight;
      canvas.getContext('2d').drawImage(img, 0, 0);
      return canvas.toDataURL('image/png');
    } catch { /* canvas bi "tainted" boi anh khac mien */ }
    const result = await chrome.runtime.sendMessage({ type: 'chatgpt-fetch-image', url: src }).catch(() => null);
    if (result && result.dataUrl) return result.dataUrl;
    throw new Error(`Không tải được ảnh từ ChatGPT${result && result.error ? `: ${result.error}` : ''}.`);
  }

  function latestImage() {
    const all = largeImages();
    return all[all.length - 1] || null;
  }

  globalThis.UdemyChatgptDom = {
    SELECTORS,
    TIMING,
    sleep,
    assistantNodes,
    isGenerating,
    fillComposer,
    clickSend,
    waitForReply,
    ask,
    startNewChat,
    snapshotImages,
    waitForImage,
    imageToDataUrl,
    latestImage,
  };
})();
