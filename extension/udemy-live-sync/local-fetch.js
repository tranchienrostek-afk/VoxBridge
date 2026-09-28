// Goi server long tieng tren may (127.0.0.1) THONG QUA background cua extension.
//
// Tu Chrome 85, fetch trong content script bi tinh CORS theo origin cua TRANG
// dang xem: tren trang la (khong nam trong cors_origin_regex cua server) moi
// request toi 127.0.0.1 bi chan ("Failed to fetch"). Service worker cua
// extension co host_permissions nen khong bi chan — content script mo mot
// port, background fetch ho roi tra body ve theo tung khuc base64 (tin nhan
// extension la JSON, khong truyen duoc ArrayBuffer; chia khuc de file audio
// hang chuc MB khong cham gioi han 64MB/tin nhan).
//
// UMD: content script (globalThis.UdemyLocalFetch), background (importScripts)
// va node --test deu dung chung mot ban.
(function initLocalFetch(root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  } else {
    root.UdemyLocalFetch = api;
  }
})(typeof self !== 'undefined' ? self : globalThis, () => {
  const PORT_NAME = 'local-server-fetch';
  const CHUNK_BYTES = 512 * 1024;
  const NULL_BODY_STATUSES = new Set([101, 204, 205, 304]);

  function isLocalServerUrl(raw) {
    try {
      const url = new URL(String(raw || ''));
      return url.protocol === 'http:' && ['127.0.0.1', 'localhost'].includes(url.hostname);
    } catch {
      return false;
    }
  }

  function bytesToBase64(bytes) {
    let binary = '';
    const step = 0x8000;
    for (let i = 0; i < bytes.length; i += step) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + step));
    }
    return btoa(binary);
  }

  function base64ToBytes(b64) {
    const binary = atob(b64);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
    return bytes;
  }

  function plainHeaders(headers) {
    if (!headers) return undefined;
    if (typeof headers.forEach === 'function' && !Array.isArray(headers)) {
      const out = {};
      headers.forEach((value, key) => { out[key] = value; });
      return out;
    }
    return { ...headers };
  }

  function abortError() {
    const err = new Error('The operation was aborted.');
    err.name = 'AbortError';
    return err;
  }

  // ── Phia content script ─────────────────────────────────────────────────
  // Tra ve ham giong fetch(): URL server tren may di qua background, URL khac
  // (hoac khi context extension da chet) dung fetch goc.
  function createLocalFetch(runtime, nativeFetch) {
    return function localFetch(url, init = {}) {
      if (!isLocalServerUrl(url) || !runtime || !runtime.id) {
        return nativeFetch(url, init);
      }
      return new Promise((resolve, reject) => {
        const signal = init.signal;
        if (signal && signal.aborted) {
          reject(abortError());
          return;
        }
        let port;
        try {
          port = runtime.connect({ name: PORT_NAME });
        } catch (err) {
          reject(err);
          return;
        }
        // Giong fetch that: Promise resolve ngay khi co status/header (meta),
        // body chay tiep qua ReadableStream. Nho vay timeout "first byte" cua
        // fetchFirstByte() khong tinh ca thoi gian tai file audio nang.
        let headersReceived = false;
        let closed = false;
        let streamController = null;
        const body = new ReadableStream({
          start(controller) { streamController = controller; },
          cancel() { cleanup(); },
        });
        const cleanup = () => {
          if (closed) return;
          closed = true;
          if (signal) signal.removeEventListener('abort', onAbort);
          try { port.disconnect(); } catch { /* da dong */ }
        };
        const fail = (err) => {
          if (closed) return;
          if (headersReceived) {
            try { streamController.error(err); } catch { /* stream da dong */ }
          } else {
            reject(err);
          }
          cleanup();
        };
        const onAbort = () => fail(abortError());
        if (signal) signal.addEventListener('abort', onAbort);

        port.onMessage.addListener((msg) => {
          if (!msg || closed) return;
          if (msg.error) {
            fail(new TypeError(`Failed to fetch (${msg.error})`));
          } else if (msg.meta) {
            headersReceived = true;
            const meta = msg.meta;
            const headers = meta.contentType ? { 'content-type': meta.contentType } : {};
            const responseBody = NULL_BODY_STATUSES.has(meta.status) ? null : body;
            resolve(new Response(responseBody, { status: meta.status, statusText: meta.statusText || '', headers }));
          } else if (msg.chunk) {
            streamController.enqueue(base64ToBytes(msg.chunk));
          } else if (msg.done) {
            try { streamController.close(); } catch { /* stream da dong */ }
            cleanup();
          }
        });
        port.onDisconnect.addListener(() => {
          fail(new TypeError('Failed to fetch (background disconnected)'));
        });
        port.postMessage({
          url: String(url),
          method: init.method || 'GET',
          headers: plainHeaders(init.headers),
          body: typeof init.body === 'string' ? init.body : undefined,
        });
      });
    };
  }

  // ── Phia background ─────────────────────────────────────────────────────
  // allowUrl(url) -> bool | Promise<bool>: background gioi han them theo CONG.
  // Bang Live Sync nam chung DOM voi trang, nen script cua trang sua duoc o
  // "Port" — khong co kiem tra nay, trang la co the dung extension goi toi bat
  // ky dich vu nao khac dang chay tren 127.0.0.1.
  function serveLocalFetchPort(port, fetchImpl, allowUrl) {
    if (!port || port.name !== PORT_NAME) return false;
    const controller = new AbortController();
    let open = true;
    port.onDisconnect.addListener(() => {
      open = false;
      controller.abort();
    });
    const send = (msg) => {
      if (!open) return false;
      try {
        port.postMessage(msg);
        return true;
      } catch {
        open = false;
        return false;
      }
    };

    port.onMessage.addListener(async (req) => {
      const allowed = req && isLocalServerUrl(req.url)
        && (!allowUrl || await Promise.resolve(allowUrl(req.url)).catch(() => false));
      if (!allowed) {
        send({ error: 'blocked: only the local dubbing server is allowed' });
        return;
      }
      try {
        const response = await fetchImpl(req.url, {
          method: req.method || 'GET',
          headers: req.headers,
          body: req.body,
          signal: controller.signal,
        });
        send({
          meta: {
            status: response.status,
            statusText: response.statusText,
            contentType: response.headers.get('content-type') || '',
          },
        });
        // Chuyen tiep tung khuc ngay khi nhan, khong giu ca file audio trong RAM.
        if (response.body && typeof response.body.getReader === 'function') {
          const reader = response.body.getReader();
          for (;;) {
            const { done, value } = await reader.read();
            if (done) break;
            for (let i = 0; i < value.length; i += CHUNK_BYTES) {
              if (!send({ chunk: bytesToBase64(value.subarray(i, i + CHUNK_BYTES)) })) {
                reader.cancel().catch(() => {});
                return;
              }
            }
          }
        }
        send({ done: true });
      } catch (err) {
        send({ error: (err && err.message) || 'network error' });
      }
    });
    return true;
  }

  return {
    PORT_NAME,
    CHUNK_BYTES,
    isLocalServerUrl,
    bytesToBase64,
    base64ToBytes,
    createLocalFetch,
    serveLocalFetchPort,
  };
});
