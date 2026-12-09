// Logic thuần cho "⭐ đánh dấu đoạn hay → 🎬 video trình bày" (highlight-panel.js).
// UMD như sync-controller.js để node --test require() được.
(function initHighlightCore(root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.UdemyHighlightCore = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, () => {
  const STAR_PREFIX = 'highlight:stars:';
  const MAX_STARS = 200;

  function starKey(syncId) {
    return `${STAR_PREFIX}${syncId}`;
  }

  function formatTime(seconds) {
    const total = Math.max(0, Math.floor(Number(seconds) || 0));
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = String(total % 60).padStart(2, '0');
    return h ? `${h}:${String(m).padStart(2, '0')}:${s}` : `${m}:${s}`;
  }

  // Đoạn chứa t; rơi vào khe giữa hai đoạn -> đoạn ngay trước (giống server).
  function sectionForTime(sections, t) {
    let best = null;
    for (const sec of sections || []) {
      if (sec.start <= t) best = sec.index;
      if (sec.start <= t && t < sec.end) return sec.index;
    }
    return best;
  }

  function addStar(stars, t) {
    const time = Math.round(Number(t) * 10) / 10;
    if (!Number.isFinite(time) || time < 0) return stars || [];
    const list = (stars || []).filter((x) => Math.abs(x - time) >= 1);
    return [...list, time].sort((a, b) => a - b).slice(-MAX_STARS);
  }

  // Gộp mốc ⭐ đã lưu với mốc vừa bấm trong lúc đang tải (không mất cú bấm nào).
  function addStarsFrom(saved, fresh) {
    return (fresh || []).reduce((acc, t) => addStar(acc, t), Array.isArray(saved) ? saved.filter(Number.isFinite) : []);
  }

  function starredSections(sections, stars) {
    const set = new Set();
    for (const t of stars || []) {
      const idx = sectionForTime(sections, t);
      if (idx !== null) set.add(idx);
    }
    return [...set].sort((a, b) => a - b);
  }

  function toggle(selected, index) {
    const set = new Set(selected || []);
    if (set.has(index)) set.delete(index);
    else set.add(index);
    return [...set].sort((a, b) => a - b);
  }

  function summarize(sections, selected) {
    const chosen = new Set(selected || []);
    const seconds = (sections || [])
      .filter((s) => chosen.has(s.index))
      .reduce((sum, s) => sum + Math.max(0, s.end - s.start), 0);
    const count = chosen.size;
    return {
      count,
      seconds,
      label: count ? `${count} đoạn · ${formatTime(seconds)}` : 'Chưa chọn đoạn nào',
    };
  }

  // manifest hoàn tất = mọi câu đã lồng xong (manifest cũ không có bộ đếm = xong).
  function isDubComplete(manifest) {
    if (!manifest || !manifest.sync_id) return false;
    const total = manifest.segments_total;
    const ready = manifest.segments_ready;
    if (total === undefined || total === null || ready === undefined || ready === null) return true;
    return Number(ready) >= Number(total);
  }

  // Trạng thái job -> chữ + nút cho hộp thoại.
  function describeJob(job) {
    if (!job || !job.status) return { text: '', busy: false, done: false };
    if (job.status === 'running') return { text: `⏳ ${job.message || 'Đang tạo...'}`, busy: true, done: false };
    if (job.status === 'done') return { text: `✅ ${job.message || 'Đã tạo xong.'}`, busy: false, done: true };
    if (job.status === 'awaiting_claude') {
      return { text: `📋 ${job.message || 'Dán prompt vào Claude Code.'}`, busy: false, done: false, prompt: job.prompt || '' };
    }
    return { text: `❌ ${job.message || job.detail || 'Lỗi.'}`, busy: false, done: false };
  }

  return {
    STAR_PREFIX, MAX_STARS, starKey, formatTime, sectionForTime, addStar, addStarsFrom,
    starredSections, toggle, summarize, isDubComplete, describeJob,
  };
});
