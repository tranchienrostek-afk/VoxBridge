const test = require('node:test');
const assert = require('node:assert/strict');

const localFetch = require('../../extension/udemy-live-sync/local-fetch.js');

// Cap port gia lap chrome.runtime.Port: postMessage ben nay -> onMessage ben kia.
function makePortPair(name) {
  const make = () => ({
    name,
    listeners: [],
    disconnectListeners: [],
    peer: null,
    connected: true,
    onMessage: { addListener(fn) { this.owner.listeners.push(fn); } },
    onDisconnect: { addListener(fn) { this.owner.disconnectListeners.push(fn); } },
    postMessage(msg) {
      if (!this.connected) throw new Error('Attempting to use a disconnected port object');
      const copy = JSON.parse(JSON.stringify(msg));
      setImmediate(() => this.peer.listeners.forEach((fn) => fn(copy)));
    },
    disconnect() {
      if (!this.connected) return;
      this.connected = false;
      this.peer.connected = false;
      setImmediate(() => this.peer.disconnectListeners.forEach((fn) => fn()));
    },
  });
  const a = make();
  const b = make();
  a.onMessage.owner = a; a.onDisconnect.owner = a;
  b.onMessage.owner = b; b.onDisconnect.owner = b;
  a.peer = b;
  b.peer = a;
  return [a, b];
}

function makeRuntime(backgroundFetch) {
  return {
    id: 'test-extension',
    connect({ name }) {
      const [contentSide, backgroundSide] = makePortPair(name);
      localFetch.serveLocalFetchPort(backgroundSide, backgroundFetch);
      return contentSide;
    },
  };
}

test('only the local dubbing server is proxied', () => {
  assert.equal(localFetch.isLocalServerUrl('http://127.0.0.1:8898/api/live-sync/resolve'), true);
  assert.equal(localFetch.isLocalServerUrl('http://localhost:8899/x'), true);
  assert.equal(localFetch.isLocalServerUrl('https://evil.example/x'), false);
  assert.equal(localFetch.isLocalServerUrl('http://127.0.0.1.evil.example/x'), false);
});

test('base64 helpers round-trip binary data', () => {
  const bytes = new Uint8Array([0, 1, 127, 128, 254, 255]);
  assert.deepEqual(localFetch.base64ToBytes(localFetch.bytesToBase64(bytes)), bytes);
});

test('json response goes through the background port', async () => {
  const seen = [];
  const runtime = makeRuntime(async (url, init) => {
    seen.push({ url, method: init.method, body: init.body });
    return new Response(JSON.stringify({ sync_id: 'yt_abc' }), {
      status: 200,
      headers: { 'content-type': 'application/json' },
    });
  });
  const fetchViaBg = localFetch.createLocalFetch(runtime, () => { throw new Error('native used'); });

  const res = await fetchViaBg('http://127.0.0.1:8899/api/quick', { method: 'POST', body: '{"a":1}' });

  assert.equal(res.ok, true);
  assert.deepEqual(await res.json(), { sync_id: 'yt_abc' });
  assert.deepEqual(seen, [{ url: 'http://127.0.0.1:8899/api/quick', method: 'POST', body: '{"a":1}' }]);
});

test('large binary body arrives intact across several chunks', async () => {
  const size = localFetch.CHUNK_BYTES * 2 + 123;
  const payload = new Uint8Array(size).map((_, i) => i % 251);
  const runtime = makeRuntime(async () => new Response(payload, {
    status: 200,
    headers: { 'content-type': 'audio/mpeg' },
  }));
  const fetchViaBg = localFetch.createLocalFetch(runtime, null);

  const res = await fetchViaBg('http://127.0.0.1:8898/api/live-sync/x/audio');
  const blob = await res.blob();

  assert.equal(blob.type, 'audio/mpeg');
  assert.deepEqual(new Uint8Array(await blob.arrayBuffer()), payload);
});

test('404 keeps its status so resolver backoff still works', async () => {
  const runtime = makeRuntime(async () => new Response('{"detail":"nope"}', { status: 404 }));
  const res = await localFetch.createLocalFetch(runtime, null)('http://127.0.0.1:8898/api/live-sync/resolve');
  assert.equal(res.status, 404);
  assert.equal(res.ok, false);
});

test('network failure in background rejects like fetch', async () => {
  const runtime = makeRuntime(async () => { throw new TypeError('connect ECONNREFUSED'); });
  await assert.rejects(
    localFetch.createLocalFetch(runtime, null)('http://127.0.0.1:8899/x'),
    /Failed to fetch/,
  );
});

test('abort signal rejects with AbortError', async () => {
  const runtime = makeRuntime(() => new Promise(() => {}));
  const controller = new AbortController();
  const pending = localFetch.createLocalFetch(runtime, null)('http://127.0.0.1:8899/x', { signal: controller.signal });
  controller.abort();
  await assert.rejects(pending, (err) => err.name === 'AbortError');
});

test('non-local urls and dead extension context use native fetch', async () => {
  const calls = [];
  const native = async (url) => { calls.push(url); return new Response('ok'); };
  await localFetch.createLocalFetch(makeRuntime(null), native)('https://example.org/a');
  await localFetch.createLocalFetch({ id: undefined }, native)('http://127.0.0.1:8899/b');
  assert.deepEqual(calls, ['https://example.org/a', 'http://127.0.0.1:8899/b']);
});

test('background refuses to proxy other hosts', async () => {
  const [contentSide, backgroundSide] = makePortPair(localFetch.PORT_NAME);
  localFetch.serveLocalFetchPort(backgroundSide, async () => { throw new Error('must not fetch'); });
  const reply = new Promise((resolve) => contentSide.onMessage.addListener(resolve));
  contentSide.postMessage({ url: 'https://evil.example/steal' });
  assert.match((await reply).error, /blocked/);
});

test('background can restrict the proxy to the dubbing server ports', async () => {
  const fetched = [];
  const runtime = {
    id: 'test-extension',
    connect({ name }) {
      const [contentSide, backgroundSide] = makePortPair(name);
      localFetch.serveLocalFetchPort(
        backgroundSide,
        async (url) => { fetched.push(url); return new Response('ok'); },
        async (url) => ['8899', '8898'].includes(new URL(url).port),
      );
      return contentSide;
    },
  };
  const fetchViaBg = localFetch.createLocalFetch(runtime, null);

  assert.equal((await fetchViaBg('http://127.0.0.1:8898/healthz')).status, 200);
  // Script cua trang sua o Port thanh cong cua dich vu khac -> bi chan.
  await assert.rejects(fetchViaBg('http://127.0.0.1:6379/'), /blocked/);
  assert.deepEqual(fetched, ['http://127.0.0.1:8898/healthz']);
});
