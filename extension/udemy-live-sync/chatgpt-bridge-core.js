// Logic thuan cho cau noi "Dich lo bang ChatGPT" (chatgpt-bridge.js dung tren
// chatgpt.com). Khong dung DOM de node --test require() duoc.
//
// Luong: dashboard mo https://chatgpt.com/#dub-batch=<id> -> content script lay
// cac dot tu server (GET /api/translate-batch/<id>/chatgpt-chunks) -> gui tung
// dot vao o chat -> doc cau tra loi -> extractNumbered -> thieu dong thi hoi lai
// dung cac dong thieu -> gom het -> POST /api/translate-batch/<id>/import.
(function initChatgptBridgeCore(root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  } else {
    root.UdemyChatgptBridge = api;
  }
})(typeof self !== 'undefined' ? self : globalThis, () => {
  const HASH_KEY = 'dub-batch';
  const SKETCH_HASH_KEY = 'dub-sketch';
  const STORAGE_PREFIX = 'chatgptBridge:';
  const SKETCH_STORAGE_PREFIX = 'chatgptSketch:';
  const MAX_RETRIES_PER_CHUNK = 2;
  const MAX_SKETCH_ATTEMPTS = 2;
  const IMAGE_HOSTS = ['chatgpt.com'];
  const IMAGE_HOST_SUFFIXES = ['.oaiusercontent.com'];
  const BATCH_ID_RE = /^[A-Za-z0-9_-]{1,80}$/;
  const TOKEN_RE = /\[(\d+)\]/g;

  function parseHashParam(hash, wanted) {
    const raw = String(hash || '').replace(/^#/, '');
    for (const part of raw.split('&')) {
      const [key, value] = part.split('=');
      if (key !== wanted || !value) continue;
      let id;
      try { id = decodeURIComponent(value); } catch { return null; }
      return BATCH_ID_RE.test(id) ? id : null;
    }
    return null;
  }

  const parseBatchIdFromHash = (hash) => parseHashParam(hash, HASH_KEY);
  const parseSketchIdFromHash = (hash) => parseHashParam(hash, SKETCH_HASH_KEY);

  function storageKey(batchId) {
    return `${STORAGE_PREFIX}${batchId}`;
  }

  function sketchStorageKey(batchId) {
    return `${SKETCH_STORAGE_PREFIX}${batchId}`;
  }

  // ── Ve sketchnote ────────────────────────────────────────────────────────
  // Bai tiep theo can ve: chua co anh va chua het luot (moi luot ton mot lan
  // tao anh trong han muc cua goi ChatGPT, nen khong hoi lai vo han).
  function nextSketchTask(lectures, attempts) {
    return (lectures || []).find((lec) => !lec.has_image
      && ((attempts || {})[lec.order] || 0) < MAX_SKETCH_ATTEMPTS) || null;
  }

  function summarizeSketches(lectures) {
    const rows = lectures || [];
    return { total: rows.length, done: rows.filter((lec) => lec.has_image).length };
  }

  // Background chi tai ho anh tu may chu anh cua ChatGPT, khong phai URL bat ky.
  function isChatgptImageUrl(raw) {
    try {
      const url = new URL(String(raw || ''));
      if (url.protocol !== 'https:') return false;
      return IMAGE_HOSTS.includes(url.hostname) || IMAGE_HOST_SUFFIXES.some((s) => url.hostname.endsWith(s));
    } catch {
      return false;
    }
  }

  // Bo dinh dang markdown ChatGPT hay them quanh cau: "**", "`", gach dau dong.
  function cleanText(text) {
    return String(text || '')
      .replace(/^[\s>*`_-]+/, '')
      .replace(/[\s*`_]+$/, '')
      .trim();
  }

  // Doc cau tra loi -> {n: ban dich} CHI cho cac so n thuoc dot dang hoi
  // (`allowed`): so la ngoai dot (vd "[3]" trich dan trong cau) bi bo qua.
  // Chiu duoc ca truong hop markdown gop nhieu dong [n] thanh mot doan.
  function extractNumbered(text, allowed) {
    const allow = allowed instanceof Set ? allowed : new Set(allowed || []);
    const out = {};
    for (const line of String(text || '').split(/\r?\n/)) {
      const hits = [];
      for (const m of line.matchAll(TOKEN_RE)) {
        const n = Number(m[1]);
        if (allow.has(n)) hits.push({ n, start: m.index, end: m.index + m[0].length });
      }
      hits.forEach((hit, i) => {
        const stop = i + 1 < hits.length ? hits[i + 1].start : line.length;
        const value = cleanText(line.slice(hit.end, stop));
        if (value) out[hit.n] = value;
      });
    }
    return out;
  }

  function missingNumbers(chunk, answers) {
    return (chunk.numbers || []).filter((n) => !answers[n]);
  }

  function buildRetryPrompt(chunk, missing) {
    const lines = missing.map((n) => `[${n}] ${(chunk.source || {})[String(n)] || ''}`);
    return [
      `Còn thiếu ${missing.length} dòng. Dịch tiếp ĐÚNG các dòng sau, trả lời bằng MỘT khối code `
        + '```text, mỗi dòng dạng "[n] bản dịch", giữ nguyên số n, không giải thích:',
      '',
      ...lines,
    ].join('\n');
  }

  // Ghep ban dich da luu cua bai da xong (prefill) + cau tra loi ChatGPT,
  // sap theo n -> dung dinh dang import "[n] text".
  function mergeTranslations(prefillText, answers) {
    const all = { ...extractNumbered(prefillText, numbersIn(prefillText)), ...answers };
    return Object.keys(all)
      .map(Number)
      .sort((a, b) => a - b)
      .map((n) => `[${n}] ${all[n]}`)
      .join('\n');
  }

  function numbersIn(text) {
    return new Set([...String(text || '').matchAll(TOKEN_RE)].map((m) => Number(m[1])));
  }

  function summarize(chunks, answers) {
    let totalLines = 0;
    let translated = 0;
    let doneChunks = 0;
    for (const chunk of chunks || []) {
      const missing = missingNumbers(chunk, answers).length;
      totalLines += chunk.numbers.length;
      translated += chunk.numbers.length - missing;
      if (missing === 0) doneChunks += 1;
    }
    return { totalChunks: (chunks || []).length, doneChunks, totalLines, translated };
  }

  // Dot tiep theo can gui: dot dau tien con thieu dong VA chua het luot hoi lai.
  function nextChunk(chunks, answers, attempts) {
    return (chunks || []).find((chunk) => missingNumbers(chunk, answers).length > 0
      && ((attempts || {})[chunk.index] || 0) <= MAX_RETRIES_PER_CHUNK) || null;
  }

  return {
    HASH_KEY,
    SKETCH_HASH_KEY,
    MAX_RETRIES_PER_CHUNK,
    MAX_SKETCH_ATTEMPTS,
    parseBatchIdFromHash,
    parseSketchIdFromHash,
    storageKey,
    sketchStorageKey,
    nextSketchTask,
    summarizeSketches,
    isChatgptImageUrl,
    cleanText,
    extractNumbered,
    missingNumbers,
    buildRetryPrompt,
    mergeTranslations,
    summarize,
    nextChunk,
  };
});
