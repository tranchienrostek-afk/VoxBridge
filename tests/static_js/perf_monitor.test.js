// node --test tests/static_js/perf_monitor.test.js
const test = require('node:test');
const assert = require('node:assert/strict');
const PM = require('../../app/static/perf-monitor.js');

test('formats speed as Vietnamese decimal with × sign', () => {
    assert.equal(PM.formatSpeedX(1.354), '1,35×');
    assert.equal(PM.formatSpeedX(null), '—');
});

test('formats remaining time for humans', () => {
    assert.equal(PM.formatRemaining(null), 'đang ước tính…');
    assert.equal(PM.formatRemaining(0), 'sắp xong');
    assert.equal(PM.formatRemaining(40), 'còn < 1 phút');
    assert.equal(PM.formatRemaining(14 * 60 + 5), 'còn ~15 phút');
    assert.equal(PM.formatRemaining(2 * 3600 + 10 * 60), 'còn ~2 giờ 10 phút');
});

test('formats GB with comma decimal', () => {
    assert.equal(PM.formatGb(3.71), '3,7 GB');
});

test('speed level: below realtime is a warning', () => {
    assert.equal(PM.speedLevel(1.4), 'ok');
    assert.equal(PM.speedLevel(0.8), 'warn');
    assert.equal(PM.speedLevel(0.4), 'danger');
    assert.equal(PM.speedLevel(null), 'muted');
});

test('usage level thresholds for CPU/RAM meters', () => {
    assert.equal(PM.usageLevel(50), 'ok');
    assert.equal(PM.usageLevel(80), 'warn');
    assert.equal(PM.usageLevel(95), 'danger');
});

test('chart model aligns CPU samples to TTS start', () => {
    const perf = {
        now: 1300,
        tts: { started_at: 1000, finished_at: null, series: [{ t: 30, speed_x: 1.2 }, { t: 60, speed_x: 1.5 }] },
        system: { series: [{ t: 990, cpu_pct: 40, ram_pct: 60 }, { t: 1030, cpu_pct: 80, ram_pct: 61 }] },
    };
    const m = PM.buildChartModel(perf);
    assert.equal(m.xMax, 300);
    assert.deepEqual(m.speed.map((p) => p.x), [30, 60]);
    // mẫu trước lúc TTS bắt đầu bị cắt bỏ
    assert.deepEqual(m.cpu, [{ x: 30, y: 80 }]);
    assert.ok(m.speedMax >= 2);
});

test('chart model without TTS shows the last window of system samples', () => {
    const perf = {
        now: 2000,
        tts: null,
        system: { series: [{ t: 1100, cpu_pct: 10, ram_pct: 50 }, { t: 1990, cpu_pct: 20, ram_pct: 50 }] },
    };
    const m = PM.buildChartModel(perf, { windowS: 600 });
    assert.equal(m.speed.length, 0);
    assert.deepEqual(m.cpu.map((p) => p.y), [20]);
    assert.equal(m.xMax, 600);
});

test('toPixels maps data space into the plot box', () => {
    const pts = PM.toPixels([{ x: 0, y: 0 }, { x: 10, y: 2 }], { xMax: 10, yMax: 2, left: 10, top: 5, width: 100, height: 50 });
    assert.deepEqual(pts, [[10, 55], [110, 5]]);
});
