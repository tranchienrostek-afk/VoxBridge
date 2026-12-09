'use strict';

// Chạy: node --test tests/static_js/job_form_ui.test.js
// Nhóm "Cách dịch" chỉ là lớp trình bày: máy chủ vẫn nhận hai trường cũ
// (ai_auto, auto_translate). Kiểm tra ánh xạ hai chiều giữa ba lựa chọn và hai ô gốc.

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const ui = require(path.join('..', '..', 'app', 'static', 'job-form-ui.js'));

test('hai ô gốc quyết định lựa chọn đang hiện', () => {
    assert.equal(ui.translateModeFromFlags({ aiAuto: false, autoTranslate: false }), 'manual');
    assert.equal(ui.translateModeFromFlags({ aiAuto: false, autoTranslate: true }), 'google');
    assert.equal(ui.translateModeFromFlags({ aiAuto: true, autoTranslate: false }), 'ai');
});

test('AI thắng khi cả hai ô cùng bật (cấu hình cũ khôi phục từ localStorage)', () => {
    assert.equal(ui.translateModeFromFlags({ aiAuto: true, autoTranslate: true }), 'ai');
});

test('mỗi lựa chọn đặt đúng hai ô gốc', () => {
    assert.deepEqual(ui.flagsForTranslateMode('manual'), { aiAuto: false, autoTranslate: false });
    assert.deepEqual(ui.flagsForTranslateMode('google'), { aiAuto: false, autoTranslate: true });
});

test('chọn AI không đụng tới ô Google, giống giao diện cũ chỉ ẩn ô đó đi', () => {
    assert.deepEqual(ui.flagsForTranslateMode('ai'), { aiAuto: true, autoTranslate: null });
});

test('lựa chọn lạ rơi về "tự dịch" thay vì bật nhầm một chế độ tự động', () => {
    assert.deepEqual(ui.flagsForTranslateMode('nope'), { aiAuto: false, autoTranslate: false });
});

test('đặt cờ rồi đọc lại cho ra đúng lựa chọn ban đầu', () => {
    for (const mode of ui.TRANSLATE_MODES) {
        const flags = ui.flagsForTranslateMode(mode);
        const applied = { aiAuto: flags.aiAuto, autoTranslate: flags.autoTranslate === null ? false : flags.autoTranslate };
        assert.equal(ui.translateModeFromFlags(applied), mode);
    }
});

test('phím mũi tên đi vòng qua ba lựa chọn', () => {
    assert.equal(ui.nextTranslateMode('ai', 1), 'manual');
    assert.equal(ui.nextTranslateMode('google', 1), 'ai');
    assert.equal(ui.nextTranslateMode('ai', -1), 'google');
});

test('ô trống và link đang gõ dở không hiện nhãn nguồn', () => {
    assert.equal(ui.describeSource({ name: 'empty', label: null }, false), null);
    assert.equal(ui.describeSource({ name: 'generic', label: null }, false), null);
    assert.equal(ui.describeSource(null, false), null);
});

test('nền tảng video hiện tên nền tảng', () => {
    assert.deepEqual(ui.describeSource({ name: 'youtube', label: 'YouTube' }, false), { text: 'YouTube', kind: 'video' });
});

test('link bài đọc được gọi đúng là bài đọc, kể cả trên Coursera', () => {
    assert.deepEqual(
        ui.describeSource({ name: 'coursera', label: 'Coursera' }, true),
        { text: 'Coursera · bài đọc', kind: 'reading' },
    );
    assert.deepEqual(
        ui.describeSource({ name: 'generic', label: null }, true),
        { text: 'Trang web chữ', kind: 'reading' },
    );
});

test('tóm tắt nhóm giọng đọc phản ánh lựa chọn hiện tại', () => {
    assert.equal(
        ui.summarizeVoiceGroup({ aiAuto: false, engine: 'vieneu', engineLabel: 'VieNeu', voiceLabel: 'Ngọc Lan', cloneVoice: false, contentModeLabel: 'Giáo dục' }),
        'VieNeu · Ngọc Lan · Giáo dục',
    );
    assert.equal(
        ui.summarizeVoiceGroup({ aiAuto: false, engine: 'vieneu', engineLabel: 'VieNeu', voiceLabel: '', cloneVoice: false, contentModeLabel: '' }),
        'VieNeu · giọng mặc định',
    );
});

test('bật bắt chước giọng thì tóm tắt không còn nêu giọng có sẵn', () => {
    const summary = ui.summarizeVoiceGroup({ aiAuto: false, engine: 'vieneu', engineLabel: 'VieNeu', voiceLabel: 'Ngọc Lan', cloneVoice: true, contentModeLabel: '' });
    assert.equal(summary, 'VieNeu · bắt chước giọng gốc');
});

test('Edge TTS chỉ có một giọng nên tóm tắt không nêu giọng', () => {
    const summary = ui.summarizeVoiceGroup({ aiAuto: false, engine: 'edge_tts', engineLabel: 'Microsoft Edge TTS', voiceLabel: 'Ngọc Lan', cloneVoice: false, contentModeLabel: '' });
    assert.equal(summary, 'Microsoft Edge TTS');
});

test('khi AI tự lo, tóm tắt nói rõ AI quyết định thay vì hiện lựa chọn bị bỏ qua', () => {
    const summary = ui.summarizeVoiceGroup({ aiAuto: true, engine: 'vieneu', engineLabel: 'VieNeu', voiceLabel: 'Ngọc Lan', cloneVoice: false, contentModeLabel: 'Giáo dục' });
    assert.equal(summary, 'AI tự chọn giọng và cách đọc');
});

test('nhãn ngắn bỏ phần chú thích của option', () => {
    assert.equal(ui.shortLabel('VieNeu — chạy trên máy, tự nhiên'), 'VieNeu');
    assert.equal(ui.shortLabel('Giáo dục (bài giảng học thuật)'), 'Giáo dục');
    assert.equal(ui.shortLabel('-- Giọng mặc định --'), 'Giọng mặc định');
});
