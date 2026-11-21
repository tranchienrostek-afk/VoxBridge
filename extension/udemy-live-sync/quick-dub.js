// Logic thuan cho nut "Long tieng 1 cham" (background.js dung qua
// importScripts). UMD giong sync-controller.js de node --test require() duoc.
(function initQuickDub(root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  } else {
    root.UdemyQuickDub = api;
  }
})(typeof self !== 'undefined' ? self : globalThis, () => {
  const DEFAULT_PORT = 8899;

  // Khop app/quick_dub.py::COOKIE_SOURCES — chi gui cookies cho nen tang can
  // dang nhap, khong bao gio gui cookies cua trang bat ky.
  const COOKIE_HOSTS = ['udemy.com', 'linkedin.com', 'instagram.com'];

  const TERMINAL = new Set(['done', 'error']);

  function parseUrl(raw) {
    try {
      return new URL(String(raw || ''));
    } catch {
      return null;
    }
  }

  function isDubbableUrl(raw) {
    const url = parseUrl(raw);
    if (!url || !/^https?:$/.test(url.protocol)) return false;
    // Trang cua chinh server (dashboard, file ket qua) khong phai video can long tieng.
    return !['127.0.0.1', 'localhost'].includes(url.hostname);
  }

  function hostMatches(host, domain) {
    return host === domain || host.endsWith(`.${domain}`);
  }

  function needsCookies(raw) {
    const url = parseUrl(raw);
    if (!url) return false;
    const host = url.hostname.toLowerCase();
    return COOKIE_HOSTS.some((domain) => hostMatches(host, domain));
  }

  function serverBase(port) {
    const n = Number(port);
    const safe = Number.isInteger(n) && n > 0 && n < 65536 ? n : DEFAULT_PORT;
    return `http://127.0.0.1:${safe}`;
  }

  // Server chinh + sidecar giao audio (cong chinh - 1, xem delivery_sidecar.py).
  function allowedServerPorts(mainPort) {
    const n = Number(mainPort);
    const main = Number.isInteger(n) && n > 1 && n < 65536 ? n : DEFAULT_PORT;
    return [main, main - 1];
  }

  function isTerminal(job) {
    return Boolean(job && TERMINAL.has(job.status));
  }

  // Huy hieu tren icon: toi da ~4 ky tu moi hien du.
  function badgeForJob(job) {
    if (!job) return { text: '', color: '#6b7280' };
    if (job.status === 'done') return { text: 'Xong', color: '#16a34a' };
    if (job.status === 'error') return { text: '!', color: '#dc2626' };
    const progress = Math.max(0, Math.min(99, Math.round(Number(job.progress) || 0)));
    return { text: `${progress}%`, color: '#2563eb' };
  }

  function resultUrl(base, job) {
    if (!job || !job.output_file) return '';
    return `${base}/api/downloads/${encodeURIComponent(job.output_file)}`;
  }

  // FastAPI tra loi { detail: "..." } (chuoi) hoac { detail: [ {msg} ] } (validation).
  function errorDetail(body, status) {
    const detail = body && body.detail;
    if (typeof detail === 'string' && detail.trim()) return detail.trim();
    if (Array.isArray(detail) && detail.length && detail[0] && detail[0].msg) {
      return String(detail[0].msg);
    }
    return `Server trả lỗi ${status}.`;
  }

  function startedMessage(outputMode, reused) {
    const prefix = reused ? 'Video này đang được lồng tiếng rồi. ' : 'Đã bắt đầu lồng tiếng. ';
    if (outputMode === 'live_sync') {
      return `${prefix}Cứ để tab mở — giọng Việt sẽ tự phát ngay trên video khi sẵn sàng.`;
    }
    return `${prefix}Khi xong, video tiếng Việt sẽ tự mở ở tab mới.`;
  }

  const STAGE_LABELS = {
    queued: 'Đang xếp hàng',
    downloading: 'Đang tải video',
    transcribing: 'Đang nghe lời thoại',
    awaiting_translation: 'Đang chờ bản dịch',
    translating: 'Đang dịch sang tiếng Việt',
    dubbing: 'Đang đọc tiếng Việt',
    merging: 'Đang ghép âm thanh',
    rendering_subtitles: 'Đang làm phụ đề',
    rendering_presentation: 'Đang làm bài trình bày',
  };

  // Live sync bat dau TTS o 56%; dot audio dau tien (~10 cau) vao file o ~62%.
  const LIVE_AUDIO_STARTS_AT = 60;

  // Trang thai job -> loi dung cho popup: chu, mau, %, nhan nut.
  function describeJob(job) {
    if (!job) {
      return { text: '', tone: 'idle', progress: 0, eta: '', busy: false, buttonLabel: 'Lồng tiếng' };
    }
    const progress = Math.max(0, Math.min(100, Math.round(Number(job.progress) || 0)));
    const live = job.output_mode === 'live_sync';
    if (job.status === 'done') {
      return {
        text: live ? 'Đã lồng tiếng xong — bấm Play trên video để nghe.' : 'Đã xong — video tiếng Việt đã mở ở tab mới.',
        tone: 'done',
        progress: 100,
        eta: '',
        busy: false,
        buttonLabel: live ? 'Phát lại tiếng Việt' : 'Lồng tiếng lại',
      };
    }
    if (job.status === 'error') {
      return {
        text: job.error ? `Lỗi: ${job.error}` : 'Có lỗi khi lồng tiếng.',
        tone: 'error',
        progress,
        eta: '',
        busy: false,
        buttonLabel: 'Thử lại',
      };
    }
    if (live && progress >= LIVE_AUDIO_STARTS_AT) {
      // Server de status "translating" suot luc doc TTS cua live sync; tu moc
      // nay phan dau video da co tieng, phan sau doc tiep dan.
      return {
        text: 'Đã có tiếng Việt ở phần đầu — bấm Play trên video. Phần sau đang đọc tiếp…',
        tone: 'busy',
        progress,
        eta: job.eta_label ? String(job.eta_label) : '',
        busy: true,
        buttonLabel: 'Đang lồng tiếng…',
      };
    }
    const stage = STAGE_LABELS[job.status] || 'Đang xử lý';
    return {
      text: live ? `${stage}… thường khoảng 1 phút là có tiếng Việt` : `${stage}…`,
      tone: 'busy',
      progress,
      eta: job.eta_label ? String(job.eta_label) : '',
      busy: true,
      buttonLabel: 'Đang lồng tiếng…',
    };
  }

  // Nut "Dang len YouTube" trong popup: chi hien khi video dang mo da long
  // tieng xong. task = ket qua GET/POST /api/jobs/{id}/youtube (co the null).
  function describeYoutube(job, task) {
    if (!job || job.status !== 'done' || !job.id) return { visible: false };
    const doneUrl = (task && task.status === 'done' && task.url) || job.youtube_url;
    if (doneUrl) {
      return {
        visible: true, mode: 'open', url: doneUrl, disabled: false, label: '▶ Xem trên YouTube', note: '',
        // Đã lên YouTube mà bản dựng còn trên máy → nút "🗑 Xoá file trên máy".
        cleanup: Boolean(task && task.local_files),
      };
    }
    if (task && task.status === 'running') {
      const pct = Math.max(0, Math.min(100, Math.round(Number(task.progress) || 0)));
      return {
        visible: true, mode: 'busy', disabled: true, cleanup: false,
        label: `Đang đăng YouTube… ${pct}%`, note: task.message ? String(task.message) : '',
      };
    }
    const failed = Boolean(task && task.status === 'error');
    return {
      visible: true, mode: 'upload', disabled: false, label: '📺 Đăng lên YouTube', cleanup: false,
      note: failed ? `Lỗi lần trước: ${task.error || 'không rõ'}` : '',
      // Token YouTube chết → hiện nút "🔑 Đăng nhập lại YouTube".
      login: failed && task.reason === 'token_dead',
    };
  }

  return {
    DEFAULT_PORT,
    describeJob,
    describeYoutube,
    COOKIE_HOSTS,
    isDubbableUrl,
    needsCookies,
    serverBase,
    allowedServerPorts,
    isTerminal,
    badgeForJob,
    resultUrl,
    errorDetail,
    startedMessage,
  };
});
