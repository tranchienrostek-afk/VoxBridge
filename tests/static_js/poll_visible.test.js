'use strict';

// Chay: node --test tests/static_js/poll_visible.test.js
// Moi tab dashboard mo (ke ca tab nen) tung ban request vao server chinh moi 5s;
// GET /api/live-sync/artifacts trong do giu event loop 22-30s/lan (2026-11-21).

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const { pollWhileVisible } = require(
    path.join('..', '..', 'app', 'static', 'poll-visible.js')
);

function fakeDocument(state) {
    const listeners = [];
    return {
        visibilityState: state,
        addEventListener(type, fn) {
            if (type === 'visibilitychange') listeners.push(fn);
        },
        show() { this.visibilityState = 'visible'; listeners.forEach(fn => fn()); },
        hide() { this.visibilityState = 'hidden'; listeners.forEach(fn => fn()); },
    };
}

function setup(t, state) {
    t.mock.timers.enable({ apis: ['setInterval'] });
    const doc = fakeDocument(state);
    globalThis.document = doc;
    t.after(() => { delete globalThis.document; });
    return doc;
}

test('chay theo chu ky khi tab dang hien', (t) => {
    setup(t, 'visible');
    let calls = 0;
    pollWhileVisible(() => { calls += 1; }, 5000);

    t.mock.timers.tick(15000);

    assert.equal(calls, 3);
});

test('khong goi gi khi tab dang an', (t) => {
    setup(t, 'hidden');
    let calls = 0;
    pollWhileVisible(() => { calls += 1; }, 5000);

    t.mock.timers.tick(60000);

    assert.equal(calls, 0);
});

test('goi ngay mot lan khi tab hien lai, roi tiep tuc theo chu ky', (t) => {
    const doc = setup(t, 'visible');
    let calls = 0;
    pollWhileVisible(() => { calls += 1; }, 5000);
    doc.hide();
    t.mock.timers.tick(20000);
    assert.equal(calls, 0, 'an thi khong goi, ke ca su kien visibilitychange');

    doc.show();
    assert.equal(calls, 1, 'hien lai thi goi ngay, khong cho het chu ky');

    t.mock.timers.tick(5000);
    assert.equal(calls, 2);
});

test('dieu kien them (vd tab Lich su) chan ca chu ky lan lan hien lai', (t) => {
    const doc = setup(t, 'visible');
    let active = false;
    let calls = 0;
    pollWhileVisible(() => { calls += 1; }, 5000, () => active);

    t.mock.timers.tick(10000);
    doc.hide();
    doc.show();
    assert.equal(calls, 0);

    active = true;
    t.mock.timers.tick(5000);
    assert.equal(calls, 1);
});
