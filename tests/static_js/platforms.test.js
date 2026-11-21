'use strict';

// Luoi an toan thuc su cho app/static/platforms.js — khac voi tests/test_static_ui.py
// (doc file nhu text va assert bang regex), file nay require() va CHAY that ham
// detectPlatform() tren cac URL mau. Chay: node --test tests/static_js/platforms.test.js

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const { PLATFORMS, GENERIC, EMPTY, detectPlatform, isKnown } = require(
    path.join('..', '..', 'app', 'static', 'platforms.js')
);

test('nhan dien tung nen tang tu URL that', () => {
    const cases = [
        ['https://www.udemy.com/course/x/learn/lecture/123', 'udemy'],
        ['https://fpt.udemy.com/course/x/learn/lecture/123', 'udemy'],
        ['https://www.youtube.com/watch?v=abc123', 'youtube'],
        ['https://youtu.be/abc123', 'youtube'],
        ['https://www.facebook.com/watch/?v=123', 'facebook'],
        ['https://fb.watch/abc123/', 'facebook'],
        ['https://www.instagram.com/reel/abc123/', 'instagram'],
        ['https://www.linkedin.com/learning/some-course/some-lesson', 'linkedin'],
        ['https://www.linkedin.com/learning-login/share?redirect=x', 'linkedin'],
        [
            'https://www.coursera.org/learn/develop-generative-ai-applications-get-started/lecture/qWIsr/course-introduction',
            'coursera',
        ],
    ];
    for (const [url, expected] of cases) {
        assert.equal(detectPlatform(url).name, expected, `URL: ${url}`);
    }
});

test('rong va dang go do -> empty, khong phai generic', () => {
    assert.equal(detectPlatform('').name, 'empty');
    assert.equal(detectPlatform('   ').name, 'empty');
    assert.equal(detectPlatform(undefined).name, 'empty');
    assert.equal(detectPlatform(null).name, 'empty');
});

test('URL khong khop nen tang nao -> generic, KHONG bi ep ve udemy', () => {
    assert.equal(detectPlatform('https://example.com/x').name, 'generic');
    assert.equal(detectPlatform('https://www.anthropic.com/engineering/x').name, 'generic');
    // deeplearning.ai co nen tang rieng tu 2026-10-17 (app/deeplearning_ai.py)
    assert.equal(detectPlatform('https://learn.deeplearning.ai/courses/x/lesson/y/z').name, 'deeplearning_ai');
    assert.equal(detectPlatform('https://notdeeplearning.ai/x').name, 'generic');
});

test('khong false-positive tren host gan giong', () => {
    // notcoursera.org khong duoc khop nham thanh coursera
    assert.equal(detectPlatform('https://notcoursera.org/learn/x').name, 'generic');
    // linkedin.com nhung KHONG phai /learning/ -> khong duoc coi la 'linkedin'
    assert.equal(
        detectPlatform('https://www.linkedin.com/posts/activity-123').name,
        'generic'
    );
    // fake-udemy.com khong duoc khop nham thanh udemy (regex neo tien to domain)
    assert.equal(detectPlatform('https://fake-udemy.com/x').name, 'generic');
});

test('coursera va cac nen tang khong can cookie: khong header, khong latestKey', () => {
    for (const name of ['youtube', 'facebook', 'coursera']) {
        const p = PLATFORMS.find((x) => x.name === name);
        assert.equal(p.cookieHeaderId, null, `${name} khong duoc co cookie header`);
        assert.equal(p.latestKey, null, `${name} khong duoc goi /api/cookies/latest`);
    }
});

test('chi udemy/instagram/linkedin co cookie header rieng', () => {
    const withHeader = PLATFORMS.filter((p) => p.cookieHeaderId !== null).map((p) => p.name);
    assert.deepEqual(withHeader.sort(), ['instagram', 'linkedin', 'udemy']);
});

test('supportsLiveSync bat cho dung cac nen tang extension co trong manifest', () => {
    // Phai khop content_scripts.matches cua extension/udemy-live-sync/manifest.json.
    // Coursera duoc bat tu 2026-09-18: manifest da liet ke coursera.org va
    // content.js da co profile rieng — co lech giua hai ben, nguoi dung thay
    // "extension khong bat duoc video" ma khong hieu vi sao.
    const liveSync = PLATFORMS.filter((p) => p.supportsLiveSync).map((p) => p.name);
    assert.deepEqual(liveSync.sort(), ['coursera', 'deeplearning_ai', 'udemy', 'youtube']);
});

test('supportsCourseBatch chi bat cho udemy', () => {
    const batch = PLATFORMS.filter((p) => p.supportsCourseBatch).map((p) => p.name);
    assert.deepEqual(batch, ['udemy']);
});

test('clipboardAutofill chi bat cho udemy', () => {
    const auto = PLATFORMS.filter((p) => p.clipboardAutofill).map((p) => p.name);
    assert.deepEqual(auto, ['udemy']);
});

test('coursera KHONG bat preview/audition — backend chua noi voi resolver rieng', () => {
    // app/preview.py::download_preview_audio goi thang yt-dlp tren URL goc,
    // khong di qua app/coursera.py — bat preview se ra loi 500 moi lan.
    // Phat hien bang kiem tra tren trinh duyet that (khong phai text-assertion),
    // sau khi ban dau lo dinh bat true. Xem ghi chu trong platforms.js.
    const p = PLATFORMS.find((x) => x.name === 'coursera');
    assert.equal(p.supportsPreview, false);
});

test('isKnown() phan biet dung generic/empty voi nen tang that', () => {
    assert.equal(isKnown(GENERIC), false);
    assert.equal(isKnown(EMPTY), false);
    assert.equal(isKnown(detectPlatform('https://www.udemy.com/course/x/learn/lecture/1')), true);
    assert.equal(isKnown(detectPlatform('https://www.coursera.org/learn/c/lecture/i/x')), true);
});

test('moi nen tang deu co du truong bat buoc (chong quen truong khi them moi)', () => {
    const requiredKeys = [
        'name',
        'test',
        'cookieHeaderId',
        'latestKey',
        'label',
        'cookieStatus',
        'supportsLiveSync',
        'supportsPreview',
        'supportsCourseBatch',
        'clipboardAutofill',
    ];
    for (const p of PLATFORMS) {
        for (const key of requiredKeys) {
            assert.ok(Object.prototype.hasOwnProperty.call(p, key), `${p.name} thieu truong ${key}`);
        }
        assert.equal(typeof p.test, 'function');
        assert.ok(p.cookieStatus && typeof p.cookieStatus.text === 'string');
        assert.ok(['idle', 'success', 'warning'].includes(p.cookieStatus.tone));
    }
});
