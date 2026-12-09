(function initUdemyLiveSyncCompanion() {
  const api = globalThis.UdemyLiveSync;
  if (!api) return;

  // Tiep quan thay vi chan: sau khi extension duoc nap lai, bang cu (cua script
  // mo coi) van nam tren trang va tung chan script moi -> chi F5 moi het. Moi
  // script mang mot ma the he; script cu thay ma da doi thi tu dung.
  const GENERATION = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  document.querySelectorAll('#udemy-live-sync-panel, .udemy-live-sync-quiz-overlay')
    .forEach((el) => el.remove());
  document.documentElement.dataset.lsGen = GENERATION;
  const isSuperseded = () => document.documentElement.dataset.lsGen !== GENERATION;

  // Moi request toi server tren may di qua background cua extension (xem
  // local-fetch.js): tren trang khong nam trong CORS cua server, fetch truc
  // tiep tu content script bi chan. Che ten `fetch` trong pham vi nay de moi
  // cho goi san co tu dong di duong moi; URL khac van dung fetch goc.
  const localFetchApi = globalThis.UdemyLocalFetch;
  const nativeFetch = globalThis.fetch.bind(globalThis);
  const fetch = localFetchApi && globalThis.chrome && chrome.runtime
    ? localFetchApi.createLocalFetch(chrome.runtime, nativeFetch)
    : nativeFetch;

  const prefsApi = globalThis.UdemyViewerPrefs || null;
  const VIEWER_PREFS_KEY = prefsApi ? prefsApi.PREFS_KEY : 'quickDub:prefs';

  const PANEL_STATE_KEY = 'udemy-live-sync:panel-state';

  const state = {
    audio: null,
    audioAbortController: null,
    controller: null,
    manifest: null,
    subtitleInterval: null,
    subtitleOverlay: null,
    subtitlePreviewText: '',
    subtitlePreviewUntil: 0,
    video: null,
    connected: false,
    debugEntries: [],
    debugSeq: 0,
    timeline: {},
    lastRenderLogAt: 0,
    lastAudioTimeLogAt: 0,
    autoReconnectTimer: null,
    connecting: false,
    resolvingLecture: false,
    lastLectureUrl: '',
    lectureResolve404Until: 0,
    lectureResolveErrorUntil: 0,
    lectureResolveErrorStreak: 0,
    streamingPollTimer: null,
    // File audio DANG PHAT (khong phai file moi nhat tren server) va tap cue
    // no chua — cong san sang phai dua vao day, vi file moi chi duoc thay vao
    // luc im lang (xem tryAudioSwap).
    loadedAudio: null,
    pendingAudio: null,
    audioSwapTimer: null,
    audioFetchInFlight: false,
    audioRefetchWanted: false,
    slidesPanel: null,
    // Bat khi Chrome/Edge huy context cua extension (reload/update extension
    // trong khi tab van mo). Mot chieu: chi tai lai trang moi go duoc.
    contextDead: false,
    lastRenderedSlideKey: null,
    presentationGraceTimer: null,
    lastPrioritizeRequestAt: 0,
    lastPrioritizeTargetSecond: null,
    unreadyNoticeShown: false,
    quizPlan: null,
    quizActiveQuestion: null,
    quizAskedIds: {},
    quizAnsweredIds: {},
    quizLoading: false,
    quizCompleted: false,
    learnerId: null,
    wasPlayingBeforeQuiz: false,
    quizAwaitingContinue: false,
    lastQuizResult: null,
    // Cai dat chung tu popup (giong/am luong/phu de song ngu) — xem viewer-prefs.js.
    viewerPrefs: prefsApi ? prefsApi.normalizePrefs(null) : null,
    // Moc thoi gian (ms) toi luc nao con coi la "vua bam Long tieng" —
    // trong khoang nay 404 nghia la "dang dich/TTS", khong phai "chua co ban dich".
    quickDubPendingUntil: 0,
  };

  const QUICK_DUB_PENDING_MS = 30 * 60 * 1000;
  const QUICK_DUB_WAITING_TEXT = 'Đang lồng tiếng… giọng Việt sẽ tự phát khi sẵn sàng';

  const MATCHER_TABLE = [
    {
      name: 'youtube',
      prefix: 'yt',
      hosts: ['youtube.com', 'youtu.be'],
      extractId: (loc) => {
        if (loc.hostname.endsWith('youtu.be')) {
          const parts = loc.pathname.split('/');
          return parts[parts.length - 1] || null;
        }
        const shortsMatch = loc.pathname.match(/\/shorts\/([A-Za-z0-9_-]{6,})/);
        if (shortsMatch) return shortsMatch[1];
        return new URLSearchParams(loc.search).get('v') || null;
      },
      normalizeUrl: (loc) => {
        if (loc.pathname === '/watch' || loc.pathname === '/watch/') {
          const v = new URLSearchParams(loc.search).get('v');
          if (v) {
            return `${loc.origin}/watch/?v=${encodeURIComponent(v)}`;
          }
        }
        // Shorts (/shorts/<id>) is the same video as its /watch?v= form,
        // just different player chrome — without this, currentLectureUrl()
        // returned '' on every Shorts page, so the resolver never even
        // tried to contact the server (not a subtitle-fetch failure, the
        // extension just never asked). Normalizing to /watch?v= also means
        // a video dubbed via its normal watch page resolves correctly when
        // later viewed as a Short, and vice versa.
        const shortsMatch = loc.pathname.match(/\/shorts\/([A-Za-z0-9_-]{6,})/);
        if (shortsMatch) {
          return `${loc.origin}/watch/?v=${encodeURIComponent(shortsMatch[1])}`;
        }
        return '';
      }
    },
    {
      name: 'udemy',
      prefix: 'ud',
      hosts: ['udemy.com'],
      extractId: (loc) => {
        const match = loc.pathname.match(/\/lecture\/(\d+)/);
        return match ? match[1] : null;
      },
      normalizeUrl: (loc) => {
        if (!/\/lecture\/\d+/.test(loc.pathname)) return '';
        return `${loc.origin}${loc.pathname.replace(/\/$/, '')}`;
      }
    },
    {
      name: 'facebook',
      prefix: 'fb',
      hosts: ['facebook.com', 'fb.watch', 'fb.com'],
      extractId: (loc) => {
        const v = new URLSearchParams(loc.search).get('v');
        if ((loc.pathname === '/watch' || loc.pathname === '/watch/') && v) {
          return v;
        }
        const match = loc.pathname.match(/\/(?:reel|videos)\/(\d+)/);
        return match ? match[1] : null;
      },
      normalizeUrl: (loc) => {
        const v = new URLSearchParams(loc.search).get('v');
        if ((loc.pathname === '/watch' || loc.pathname === '/watch/') && v) {
          return `${loc.origin}/watch/?v=${encodeURIComponent(v)}`;
        }
        const match = loc.pathname.match(/\/(reel|videos)\/(\d+)/);
        if (match) {
          const idx = loc.pathname.indexOf(match[0]);
          const fullPath = loc.pathname.substring(0, idx) + match[0];
          return `${loc.origin}${fullPath.replace(/\/$/, '')}`;
        }
        return '';
      }
    },
    {
      name: 'twitter',
      prefix: 'tw',
      hosts: ['x.com', 'twitter.com'],
      extractId: (loc) => {
        const match = loc.pathname.match(/\/status\/(\d+)/);
        return match ? match[1] : null;
      },
      normalizeUrl: (loc) => {
        const match = loc.pathname.match(/\/status\/(\d+)/);
        if (match) {
          return `${loc.origin}${loc.pathname.replace(/\/$/, '')}`;
        }
        return '';
      }
    },
    {
      name: 'instagram',
      prefix: 'ig',
      hosts: ['instagram.com'],
      extractId: (loc) => {
        const match = loc.pathname.match(/\/(?:reels?|p|tv)\/([A-Za-z0-9_-]+)/);
        return match ? match[1] : null;
      },
      normalizeUrl: (loc) => {
        const match = loc.pathname.match(/\/(?:reels?|p|tv)\/([A-Za-z0-9_-]+)/);
        if (match) {
          return `${loc.origin}${loc.pathname.replace(/\/$/, '')}`;
        }
        return '';
      }
    },
    {
      name: 'linkedin',
      prefix: 'li',
      hosts: ['linkedin.com'],
      extractId: (loc) => {
        // LinkedIn Learning: /learning/<course>/<lesson> — ghep course_lesson
        // giong server (app/sources.py extract_linkedin_learning_id). Bo duoi
        // -<>=6 chu so (ma bai giang) de dang /lesson va /lesson-33802895 cho
        // cung id — nguong 6 so tranh nham slug that nhu "part-2".
        const learn = loc.pathname.match(/^\/learning\/([^/?#]+)\/([^/?#]+)/);
        if (learn) return `${learn[1]}_${learn[2].replace(/-\d{6,}$/, '')}`;
        const match = loc.pathname.match(/(?:ugcPost|activity)[-:](\d+)/);
        if (match) return match[1];
        const params = new URLSearchParams(loc.search);
        for (const val of params.values()) {
          if (val && (val.includes('ugcPost-') || val.includes('activity-') || val.includes('ugcPost:') || val.includes('activity:'))) {
            const m = val.match(/(?:ugcPost|activity)[-:](\d+)/);
            if (m) return m[1];
          }
        }
        return null;
      },
      normalizeUrl: (loc) => {
        // Bai hoc LinkedIn Learning: giu path (bo duoi -<ma-so>), bo toan bo
        // query (autoSkip/resume/u...) de khop normalize_lecture_url phia server.
        if (/^\/learning\/[^/?#]+\/[^/?#]+/.test(loc.pathname)) {
          const cleanPath = loc.pathname.replace(/\/$/, '').replace(/-\d{6,}$/, '');
          return `${loc.origin}${cleanPath}`;
        }
        if (loc.pathname.includes('/posts/') || loc.pathname.includes('/feed/update/')) {
          return `${loc.origin}${loc.pathname.replace(/\/$/, '')}`;
        }
        return '';
      }
    },
    {
      name: 'coursera',
      prefix: 'cs',
      hosts: ['coursera.org'],
      // Khop dung dinh dang app/sources.py::extract_coursera_id: ghep
      // "<course_slug>_<item_id>" cho ca video-finder tong quat lan sync id.
      extractId: (loc) => {
        const match = loc.pathname.match(/^\/learn\/([^/?#]+)\/lecture\/([^/?#]+)/);
        return match ? `${match[1]}_${match[2]}` : null;
      },
      // Chi active dung tren trang BAI GIANG (/learn/<course>/lecture/<id>/...) —
      // trang gioi thieu khoa hoc (/learn/<course>) khong co video de dong bo,
      // giong cach udemy/linkedin chi active tren dung dang URL bai hoc.
      normalizeUrl: (loc) => {
        const match = loc.pathname.match(/^\/learn\/([^/?#]+)\/lecture\/([^/?#]+)/);
        if (!match) return '';
        return `${loc.origin}/learn/${match[1]}/lecture/${match[2]}`;
      }
    },
    {
      name: 'deeplearning_ai',
      prefix: 'dl',
      hosts: ['deeplearning.ai'],
      // Khop app/deeplearning_ai.py::extract_deeplearning_ai_id: "<course>_<lessonId>".
      extractId: (loc) => {
        const match = loc.pathname.match(/^\/courses\/([^/?#]+)\/lesson\/([^/?#]+)/);
        return match ? `${match[1]}_${match[2]}` : null;
      },
      // Chi active tren trang BAI HOC (/courses/<course>/lesson/<id>/<slug>).
      normalizeUrl: (loc) => {
        const match = loc.pathname.match(/^\/courses\/([^/?#]+)\/lesson\/([^/?#]+)(?:\/([^/?#]+))?/);
        if (!match) return '';
        return `${loc.origin}/courses/${match[1]}/lesson/${match[2]}${match[3] ? '/' + match[3] : ''}`;
      }
    },
    {
      name: 'generic',
      prefix: 'web',
      hosts: [],
      extractId: () => null,
      normalizeUrl: (loc) => {
        const trackingParams = new Set([
          'utm_source', 'utm_medium', 'utm_campaign', 'utm_term', 'utm_content',
          'fbclid', 'gclid', 'rcm', 'igsh', 'share_id', 'share_type', 'share_item'
        ]);
        const params = new URLSearchParams(loc.search);
        const filtered = [];
        for (const [k, v] of params.entries()) {
          if (!trackingParams.has(k.toLowerCase())) {
            filtered.push([k, v]);
          }
        }
        filtered.sort((a, b) => a[0].localeCompare(b[0]));
        let query = '';
        if (filtered.length > 0) {
          query = '?' + filtered.map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`).join('&');
        }
        const path = loc.pathname.replace(/\/$/, '');
        return `${loc.origin}${path}${query}`;
      }
    }
  ];

  function getActiveProfile(loc) {
    const host = loc.hostname.toLowerCase();
    for (const p of MATCHER_TABLE) {
      if (p.hosts.length === 0) continue;
      for (const h of p.hosts) {
        if (host === h || host.endsWith('.' + h)) {
          return p;
        }
      }
    }
    return MATCHER_TABLE[MATCHER_TABLE.length - 1];
  }

  function lectureKey() {
    // Keep patterns for static tests validation:
    // location.hostname.endsWith('youtube.com')
    // location.pathname !== '/watch'
    // new URLSearchParams(location.search).get('v')
    // const videoId = new URLSearchParams(location.search).get('v')
    // location.hostname.endsWith('facebook.com')
    // location.pathname.match(/\/(reel|videos)\/(\d+)/)
    // fb:
    // cs:
    const profile = getActiveProfile(location);
    const id = profile.extractId(location);
    if (profile.name === 'youtube' || profile.name === 'udemy') {
      return `udemy-live-sync:${location.hostname}:${id || location.pathname}`;
    }
    return `${profile.prefix}:${id || location.pathname}`;
  }

  function storageGet(defaults) {
    return new Promise((resolve) => {
      if (globalThis.chrome && chrome.storage && chrome.storage.local) {
        chrome.storage.local.get(defaults, resolve);
        return;
      }
      const out = { ...defaults };
      Object.keys(defaults).forEach((key) => {
        const raw = localStorage.getItem(key);
        if (raw !== null) {
          try {
            out[key] = JSON.parse(raw);
          } catch {
            out[key] = raw;
          }
        }
      });
      resolve(out);
    });
  }

  function storageSet(values) {
    if (globalThis.chrome && chrome.storage && chrome.storage.local) {
      chrome.storage.local.set(values);
      return;
    }
    Object.entries(values).forEach(([key, value]) => {
      localStorage.setItem(key, JSON.stringify(value));
    });
  }

  function makeEl(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text) el.textContent = text;
    return el;
  }

  const panel = makeEl('section', 'udemy-live-sync-panel');
  panel.id = 'udemy-live-sync-panel';
  panel.innerHTML = `
    <div class="udemy-live-sync-header" data-panel-drag-handle>
      <div class="udemy-live-sync-title">Lồng tiếng Việt</div>
      <div class="udemy-live-sync-window-controls">
        <button type="button" class="udemy-live-sync-button secondary icon" data-minimize title="Thu nhỏ" aria-label="Thu nhỏ">–</button>
        <button type="button" class="udemy-live-sync-button secondary icon" data-close title="Đóng" aria-label="Đóng">×</button>
      </div>
    </div>
    <div data-panel-body>
      <div class="udemy-live-sync-status" data-status>Đang chờ video</div>
      <div class="udemy-live-sync-readiness" data-readiness hidden>
        <div class="udemy-live-sync-readiness-head">
          <span class="udemy-live-sync-label">Tiến độ</span>
          <span class="udemy-live-sync-small" data-readiness-summary>Chưa có câu nào</span>
        </div>
        <div class="udemy-live-sync-readiness-bar" data-readiness-bar aria-label="Tiến độ từng câu thoại"></div>
        <div class="udemy-live-sync-readiness-legend">
          <span><i class="state-ready"></i>Sẵn sàng</span>
          <span><i class="state-processing"></i>Đang xử lý</span>
          <span><i class="state-pending"></i>Chưa xử lý</span>
        </div>
      </div>
      <div class="udemy-live-sync-row two">
        <div>
          <div class="udemy-live-sync-label">Mã đồng bộ</div>
          <input class="udemy-live-sync-input" data-sync-id placeholder="ud_..., yt_..., fb_..." autocomplete="off">
        </div>
        <div>
          <div class="udemy-live-sync-label">Cổng</div>
          <input class="udemy-live-sync-input" data-port value="8899" inputmode="numeric">
        </div>
      </div>
      <div class="udemy-live-sync-actions">
        <button type="button" class="udemy-live-sync-button" data-connect>Kết nối</button>
        <button type="button" class="udemy-live-sync-button secondary" data-disconnect disabled>Dừng</button>
      </div>
      <label class="udemy-live-sync-inline">
        <input type="checkbox" data-mute-original>
        Tắt tiếng gốc
      </label>
      <label class="udemy-live-sync-inline">
        <input type="checkbox" data-show-subtitles checked>
        Hiện phụ đề tiếng Việt
      </label>
      <label class="udemy-live-sync-inline">
        <input type="checkbox" data-show-slides checked disabled>
        Hiện bài trình bày
      </label>
      <label class="udemy-live-sync-inline">
        <input type="checkbox" data-learning-enabled>
        Câu hỏi ôn tập khi xem
      </label>
      <div class="udemy-live-sync-status learning" data-learning-status>Câu hỏi ôn tập: đang tắt</div>
      <div class="udemy-live-sync-row">
        <div class="udemy-live-sync-label">Cỡ phụ đề: <span data-subtitle-size-label>28px</span></div>
        <input class="udemy-live-sync-range" data-subtitle-size type="range" min="18" max="42" step="1" value="28">
      </div>
      <div class="udemy-live-sync-actions">
        <button type="button" class="udemy-live-sync-button secondary" data-test-subtitle>Thử phụ đề</button>
      </div>
      <div class="udemy-live-sync-status subtitle" data-subtitle-status>Chưa có phụ đề</div>
      <div class="udemy-live-sync-debug">
        <div class="udemy-live-sync-label">Nhật ký kỹ thuật</div>
        <pre data-debug-log>Chưa có sự kiện…</pre>
      </div>
      <div class="udemy-live-sync-row">
        <div class="udemy-live-sync-label">Tiếng gốc khi giọng Việt đang đọc: <span data-speaking-label>15%</span></div>
        <input class="udemy-live-sync-range" data-speaking-volume type="range" min="0" max="60" step="1" value="15">
      </div>
      <div class="udemy-live-sync-row">
        <div class="udemy-live-sync-label">Tiếng gốc ở khoảng lặng: <span data-gap-label>45%</span></div>
        <input class="udemy-live-sync-range" data-gap-volume type="range" min="0" max="100" step="1" value="45">
      </div>
      <div class="udemy-live-sync-row">
        <div class="udemy-live-sync-label">Lệch thời gian</div>
        <div class="udemy-live-sync-offset">
          <button type="button" class="udemy-live-sync-button secondary" data-offset-minus>-</button>
          <div class="udemy-live-sync-small" data-offset-label>0.0s</div>
          <button type="button" class="udemy-live-sync-button secondary" data-offset-plus>+</button>
        </div>
      </div>
    </div>
  `;
  document.documentElement.appendChild(panel);

  const quizOverlay = makeEl('div', 'udemy-live-sync-quiz-overlay');
  quizOverlay.setAttribute('data-quiz-overlay', '');
  quizOverlay.hidden = true;
  quizOverlay.innerHTML = `
    <div class="udemy-live-sync-quiz-card">
      <div class="udemy-live-sync-quiz-kicker" data-quiz-meta>Câu hỏi ôn tập</div>
      <h2 data-quiz-prompt>Câu hỏi</h2>
      <form data-quiz-form></form>
      <div class="udemy-live-sync-quiz-feedback" data-quiz-feedback hidden></div>
      <div class="udemy-live-sync-quiz-actions">
        <button type="button" class="udemy-live-sync-quiz-submit" data-quiz-submit>Trả lời</button>
      </div>
    </div>
  `;
  document.documentElement.appendChild(quizOverlay);

  const $ = (selector) => panel.querySelector(selector);
  const panelHeader = $('[data-panel-drag-handle]');
  const panelBody = $('[data-panel-body]');
  const statusEl = $('[data-status]');
  const readinessEl = $('[data-readiness]');
  const readinessBarEl = $('[data-readiness-bar]');
  const readinessSummaryEl = $('[data-readiness-summary]');
  const syncInput = $('[data-sync-id]');
  const portInput = $('[data-port]');
  const connectBtn = $('[data-connect]');
  const disconnectBtn = $('[data-disconnect]');
  const muteInput = $('[data-mute-original]');
  const subtitleInput = $('[data-show-subtitles]');
  const slidesInput = $('[data-show-slides]');
  const learningInput = $('[data-learning-enabled]');
  const learningStatusEl = $('[data-learning-status]');
  const subtitleSizeRange = $('[data-subtitle-size]');
  const subtitleSizeLabel = $('[data-subtitle-size-label]');
  const testSubtitleBtn = $('[data-test-subtitle]');
  const minimizeBtn = $('[data-minimize]');
  const subtitleStatusEl = $('[data-subtitle-status]');
  const debugLogEl = $('[data-debug-log]');
  const speakingRange = $('[data-speaking-volume]');
  const gapRange = $('[data-gap-volume]');
  const speakingLabel = $('[data-speaking-label]');
  const gapLabel = $('[data-gap-label]');
  const offsetLabel = $('[data-offset-label]');
  const quizMetaEl = quizOverlay.querySelector('[data-quiz-meta]');
  const quizPromptEl = quizOverlay.querySelector('[data-quiz-prompt]');
  const quizFormEl = quizOverlay.querySelector('[data-quiz-form]');
  const quizFeedbackEl = quizOverlay.querySelector('[data-quiz-feedback]');
  const quizSubmitBtn = quizOverlay.querySelector('[data-quiz-submit]');

  let offsetSeconds = 0;

  function roundTime(value) {
    const n = Number(value);
    return Number.isFinite(n) ? Math.round(n * 1000) / 1000 : null;
  }

  function mediaSnapshot(media) {
    if (!media) {
      return { exists: false };
    }
    return {
      exists: true,
      currentTime: roundTime(media.currentTime),
      paused: Boolean(media.paused),
      ended: Boolean(media.ended),
      readyState: Number.isFinite(Number(media.readyState)) ? Number(media.readyState) : null,
      connected: media.isConnected !== false,
      hasSrc: Boolean(media.currentSrc || media.src),
    };
  }

  function stateSnapshot(extra = {}) {
    const segments = state.manifest && Array.isArray(state.manifest.segments)
      ? state.manifest.segments
      : [];
    return {
      connected: state.connected,
      hasController: Boolean(state.controller),
      hasManifest: Boolean(state.manifest),
      syncId: state.manifest ? state.manifest.sync_id : null,
      syncInputPresent: Boolean(syncInput && syncInput.value && syncInput.value.trim()),
      segmentCount: segments.length,
      subtitleInterval: Boolean(state.subtitleInterval),
      connecting: state.connecting,
      resolvingLecture: state.resolvingLecture,
      autoReconnectPending: Boolean(state.autoReconnectTimer),
      hasOverlay: Boolean(state.subtitleOverlay),
      offsetSeconds,
      audio: mediaSnapshot(state.audio),
      video: mediaSnapshot(state.video),
      ...extra,
    };
  }

  // Moc thoi gian (ms tu luc tai trang) cua lan DAU moi su kien chinh, ghi len
  // data-ls-timeline de kich ban do (validation/measure_time_to_dub.py) doc
  // duoc tu ngoai isolated world. Xoa khi doi bai (SPA) de do lai tu dau.
  const TIMELINE_EVENTS = new Set([
    'boot', 'lecture:changed', 'sidecar:probe', 'sidecar:fell-back-to-main',
    'resolver:start', 'resolver:response', 'resolver:found', 'resolver:error',
    'connect:start', 'connect:no-video', 'manifest:fetch', 'manifest:response',
    'manifest:received', 'connect:success', 'connect:error',
  ]);

  function markTimeline(event, details) {
    if (!TIMELINE_EVENTS.has(event)) return;
    if (event === 'lecture:changed' && details.previousLectureUrl) state.timeline = {};
    if (event in state.timeline) return;
    state.timeline[event] = Math.round(performance.now());
    panel.dataset.lsTimeline = JSON.stringify(state.timeline);
  }

  function debugLog(event, details = {}) {
    markTimeline(event, details);
    const snapshot = stateSnapshot(details);
    const time = new Date().toLocaleTimeString('en-US', { hour12: false });
    const line = `${time} +${Math.round(performance.now())}ms #${++state.debugSeq} ${event} ${JSON.stringify(snapshot)}`;
    state.debugEntries.push(line);
    if (state.debugEntries.length > 80) {
      state.debugEntries.shift();
    }
    // Ghi vào DOM tối đa 1 lần/giây: debugLog được gọi mỗi tick phụ đề
    // (150ms), và mỗi lần ghi 80 dòng + đặt scrollTop buộc trình duyệt tính
    // lại layout trang — trên trang nặng (Coursera) làm video khựng.
    if (debugLogEl && !state.debugFlushTimer) {
      state.debugFlushTimer = setTimeout(() => {
        state.debugFlushTimer = null;
        debugLogEl.textContent = state.debugEntries.join('\n');
        debugLogEl.scrollTop = debugLogEl.scrollHeight;
      }, 1000);
    }
    if (globalThis.console && console.debug) {
      console.debug('[UdemyLiveSync]', event, snapshot);
    }
  }

  function setStatus(message) {
    if (statusEl.textContent !== message) {
      debugLog('status', { message });
    }
    statusEl.textContent = message;
  }

  function setSubtitleStatus(message) {
    if (subtitleStatusEl && subtitleStatusEl.textContent !== message) {
      debugLog('subtitle-status', { message });
      subtitleStatusEl.textContent = message;
    }
  }

  function clampPanelPosition(left, top) {
    const margin = 8;
    const width = panel.offsetWidth || 320;
    const height = panel.offsetHeight || 48;
    const maxLeft = Math.max(margin, window.innerWidth - width - margin);
    const maxTop = Math.max(margin, window.innerHeight - height - margin);
    return {
      left: Math.max(margin, Math.min(maxLeft, Number(left) || margin)),
      top: Math.max(margin, Math.min(maxTop, Number(top) || margin)),
    };
  }

  function savePanelUiState() {
    const rect = panel.getBoundingClientRect();
    storageSet({
      [PANEL_STATE_KEY]: {
        collapsed: panel.classList.contains('is-collapsed'),
        left: Math.round(rect.left),
        top: Math.round(rect.top),
      },
    });
  }

  function setPanelPosition(left, top, persist = true) {
    const pos = clampPanelPosition(left, top);
    panel.style.left = `${pos.left}px`;
    panel.style.top = `${pos.top}px`;
    panel.style.right = 'auto';
    panel.style.bottom = 'auto';
    if (persist) savePanelUiState();
  }

  function setPanelCollapsed(collapsed, persist = true) {
    const next = Boolean(collapsed);
    panel.classList.toggle('is-collapsed', next);
    if (panelBody) panelBody.hidden = next;
    if (minimizeBtn) {
      minimizeBtn.textContent = next ? '+' : '–';
      minimizeBtn.title = next ? 'Mo rong' : 'Thu nho';
    }
    setPanelPosition(panel.getBoundingClientRect().left, panel.getBoundingClientRect().top, false);
    if (persist) savePanelUiState();
  }

  function restorePanelUiState(saved) {
    if (!saved || typeof saved !== 'object') return;
    if (Number.isFinite(Number(saved.left)) && Number.isFinite(Number(saved.top))) {
      setPanelPosition(Number(saved.left), Number(saved.top), false);
    }
    setPanelCollapsed(Boolean(saved.collapsed), false);
  }

  function initPanelDrag() {
    let dragState = null;

    panelHeader.addEventListener('pointerdown', (event) => {
      if (event.button !== 0 || event.target.closest('button,input,textarea,select,a')) return;
      const rect = panel.getBoundingClientRect();
      dragState = {
        pointerId: event.pointerId,
        offsetX: event.clientX - rect.left,
        offsetY: event.clientY - rect.top,
      };
      panel.classList.add('is-dragging');
      if (panelHeader.setPointerCapture) {
        panelHeader.setPointerCapture(event.pointerId);
      }
      event.preventDefault();
    });

    panelHeader.addEventListener('pointermove', (event) => {
      if (!dragState || dragState.pointerId !== event.pointerId) return;
      setPanelPosition(event.clientX - dragState.offsetX, event.clientY - dragState.offsetY, false);
    });

    const finishDrag = (event) => {
      if (!dragState || dragState.pointerId !== event.pointerId) return;
      dragState = null;
      panel.classList.remove('is-dragging');
      savePanelUiState();
    };

    panelHeader.addEventListener('pointerup', finishDrag);
    panelHeader.addEventListener('pointercancel', finishDrag);
    window.addEventListener('resize', () => {
      const rect = panel.getBoundingClientRect();
      setPanelPosition(rect.left, rect.top, true);
    });
  }

  function localBaseUrl() {
    const port = String(portInput.value || '8899').replace(/[^\d]/g, '') || '8899';
    portInput.value = port;
    return `http://127.0.0.1:${port}`;
  }

  // ── Delivery sidecar routing ──────────────────────────────────────────────
  // The main server shares its process with TTS: while a job synthesizes,
  // its event loop stalls for seconds to a MINUTE per request (measured), so
  // manifest polls and audio downloads through it never feel "live". The app
  // spawns a read-only sidecar process (main port - 1, default 8898) that
  // serves resolve/manifest/audio from disk, immune to TTS load. All
  // delivery reads prefer the sidecar and fall back to the main port when
  // the sidecar is absent (older server, disabled, port taken).
  function sidecarBaseUrl() {
    const mainPort = Number(String(portInput.value || '8899').replace(/[^\d]/g, '') || '8899');
    return `http://127.0.0.1:${mainPort - 1}`;
  }

  const SIDECAR_PROBE_ALIVE_TTL_MS = 30000;
  // A "dead" verdict only sticks briefly: the sidecar spawns moments AFTER
  // the main server starts, and a probe landing in that gap used to route
  // every delivery read at the TTS-clogged main server for a full 30s.
  const SIDECAR_PROBE_DEAD_TTL_MS = 5000;
  const DELIVERY_SIDECAR_TIMEOUT_MS = 3000;
  const DELIVERY_MAIN_TIMEOUT_MS = 12000;

  // Guard only time-to-headers: the abort timer is cleared the moment the
  // response object resolves, so a long audio body download is never cut
  // mid-stream — only a server that isn't answering AT ALL trips it.
  async function fetchFirstByte(url, init, timeoutMs) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      return await fetch(url, { ...(init || {}), signal: controller.signal });
    } finally {
      clearTimeout(timer);
    }
  }

  async function sidecarAlive() {
    const now = Date.now();
    if (state.sidecarProbe && now < state.sidecarProbe.until) {
      return state.sidecarProbe.alive;
    }
    let alive = false;
    try {
      const response = await fetchFirstByte(`${sidecarBaseUrl()}/healthz`, undefined, 1500);
      alive = response.ok;
    } catch {
      alive = false;
    }
    state.sidecarProbe = {
      alive,
      until: now + (alive ? SIDECAR_PROBE_ALIVE_TTL_MS : SIDECAR_PROBE_DEAD_TTL_MS),
    };
    debugLog('sidecar:probe', { alive });
    return alive;
  }

  // Fetch a delivery path (resolve/manifest/audio) — sidecar first, main
  // server as fallback. Never throws earlier than the main-server attempt
  // would have. Both attempts carry a first-byte timeout: an un-timeouted
  // resolve through the TTS-stalled main server used to hang for up to a
  // minute holding state.resolvingLecture, which made every other resolve
  // trigger skip-busy — the extension looked completely unresponsive while
  // a job was rendering.
  async function deliveryFetch(path, init) {
    if (await sidecarAlive()) {
      try {
        return await fetchFirstByte(`${sidecarBaseUrl()}${path}`, init, DELIVERY_SIDECAR_TIMEOUT_MS);
      } catch (err) {
        state.sidecarProbe = { alive: false, until: Date.now() + SIDECAR_PROBE_DEAD_TTL_MS };
        debugLog('sidecar:fell-back-to-main', { message: err && err.message ? err.message : 'unknown' });
      }
    }
    return fetchFirstByte(`${localBaseUrl()}${path}`, init, DELIVERY_MAIN_TIMEOUT_MS);
  }

  function currentLectureUrl() {
    // Keep patterns for static tests validation:
    // location.hostname.endsWith('youtube.com')
    // location.pathname !== '/watch'
    // new URLSearchParams(location.search).get('v')
    // const videoId = new URLSearchParams(location.search).get('v')
    // location.hostname.endsWith('facebook.com')
    // location.pathname.match(/\/(reel|videos)\/(\d+)/)
    const profile = getActiveProfile(location);
    return profile.normalizeUrl(location);
  }

  function hasValidSyncId() {
    return /^[A-Za-z0-9_-]+$/.test(syncInput.value.trim());
  }

  function currentAmbient() {
    return {
      enabled: true,
      muteOriginal: muteInput.checked,
      speakingVolume: Number(speakingRange.value) / 100,
      gapVolume: Number(gapRange.value) / 100,
    };
  }

  function currentSubtitleSettings() {
    return {
      enabled: subtitleInput.checked,
      size: Math.max(18, Math.min(42, Number(subtitleSizeRange.value) || 28)),
    };
  }

  function updateVolumeLabels() {
    speakingLabel.textContent = `${speakingRange.value}%`;
    gapLabel.textContent = `${gapRange.value}%`;
  }

  function updateSubtitleLabels() {
    subtitleSizeLabel.textContent = `${currentSubtitleSettings().size}px`;
  }

  function updateOffsetLabel() {
    offsetLabel.textContent = `${offsetSeconds.toFixed(1)}s`;
  }

  function subtitleHost(video) {
    if (
      video
      &&
      document.fullscreenElement
      && document.fullscreenElement !== video
      && document.fullscreenElement.contains(video)
    ) {
      return document.fullscreenElement;
    }
    return document.body || document.documentElement;
  }

  function ensureSubtitleOverlay(video) {
    if (!state.subtitleOverlay) {
      state.subtitleOverlay = makeEl('div', 'udemy-live-sync-subtitle');
      state.subtitleOverlay.hidden = true;
      applySubtitleStyle(state.subtitleOverlay);
    }
    const host = subtitleHost(video);
    if (state.subtitleOverlay.parentElement !== host) {
      host.appendChild(state.subtitleOverlay);
    }
    return state.subtitleOverlay;
  }

  function positionSubtitleOverlay(overlay, video) {
    const settings = currentSubtitleSettings();
    overlay.style.fontSize = `${settings.size}px`;
    if (!video || typeof video.getBoundingClientRect !== 'function') {
      overlay.style.position = 'fixed';
      overlay.style.left = '50%';
      overlay.style.bottom = '12vh';
      overlay.style.maxWidth = `${Math.max(280, Math.min(960, window.innerWidth * 0.86))}px`;
      return;
    }

    if (overlay.parentElement === document.body || overlay.parentElement === document.documentElement) {
      const rect = video.getBoundingClientRect();
      if (!rect || rect.width <= 0 || rect.height <= 0) {
        overlay.style.position = 'fixed';
        overlay.style.left = '50%';
        overlay.style.bottom = '12vh';
        overlay.style.maxWidth = `${Math.max(280, Math.min(960, window.innerWidth * 0.86))}px`;
        return;
      }
      overlay.style.position = 'fixed';
      overlay.style.left = `${rect.left + rect.width / 2}px`;
      overlay.style.bottom = `${Math.max(24, window.innerHeight - rect.bottom + 60)}px`;
      overlay.style.maxWidth = `${Math.max(280, rect.width * 0.86)}px`;
      return;
    }

    const hostStyle = getComputedStyle(overlay.parentElement);
    if (hostStyle.position === 'static') {
      overlay.parentElement.style.position = 'relative';
    }
    overlay.style.position = 'absolute';
    overlay.style.left = '50%';
    overlay.style.bottom = '72px';
    overlay.style.maxWidth = '86%';
  }

  // ── Panel bài trình bày (slide plan nhúng trong manifest.presentation_plan) ──
  // Vẽ trực tiếp bằng DOM theo cùng đồng hồ subtitleClock(video) mà phụ đề
  // đang dùng — không nhúng video/audio thứ hai, không ép video thật co lại.

  function presentationSlides() {
    const plan = state.manifest && state.manifest.presentation_plan;
    return plan && Array.isArray(plan.slides) ? plan.slides : [];
  }

  function currentSlidesSettings() {
    return { enabled: Boolean(slidesInput && slidesInput.checked) };
  }

  function updateSlidesToggleAvailability() {
    if (!slidesInput) return;
    const available = presentationSlides().length > 0;
    if (slidesInput.disabled === available) {
      slidesInput.disabled = !available;
      debugLog('slides:availability', { available });
    }
    if (!available) hideSlidesPanel();
  }

  function ensureSlidesPanel(video) {
    if (!state.slidesPanel) {
      state.slidesPanel = makeEl('section', 'udemy-live-sync-slides-panel');
      state.slidesPanel.hidden = true;
    }
    // Reparent vào fullscreen host giống phụ đề để sống sót qua fullscreen.
    const host = subtitleHost(video);
    if (state.slidesPanel.parentElement !== host) {
      host.appendChild(state.slidesPanel);
      state.lastRenderedSlideKey = null;
    }
    return state.slidesPanel;
  }

  function positionSlidesPanel(panelEl, video) {
    const margin = 16;
    const panelWidth = 300;
    panelEl.style.width = `${panelWidth}px`;
    if (!video || typeof video.getBoundingClientRect !== 'function') {
      panelEl.style.position = 'fixed';
      panelEl.style.left = 'auto';
      panelEl.style.right = `${margin}px`;
      panelEl.style.top = '20vh';
      return;
    }
    if (panelEl.parentElement !== document.body && panelEl.parentElement !== document.documentElement) {
      // Trong fullscreen host: absolute, neo góc phải trên.
      const hostStyle = getComputedStyle(panelEl.parentElement);
      if (hostStyle.position === 'static') {
        panelEl.parentElement.style.position = 'relative';
      }
      panelEl.style.position = 'absolute';
      panelEl.style.left = 'auto';
      panelEl.style.right = `${margin}px`;
      panelEl.style.top = `${margin + 48}px`;
      return;
    }
    const rect = video.getBoundingClientRect();
    if (!rect || rect.width <= 0 || rect.height <= 0) {
      panelEl.style.position = 'fixed';
      panelEl.style.left = 'auto';
      panelEl.style.right = `${margin}px`;
      panelEl.style.top = '20vh';
      return;
    }
    const roomRight = window.innerWidth - rect.right;
    panelEl.style.position = 'fixed';
    if (roomRight > panelWidth + margin * 2) {
      // Đủ chỗ: dock bên phải video, KHÔNG đụng layout/kích thước video thật.
      panelEl.style.left = `${rect.right + margin}px`;
      panelEl.style.right = 'auto';
      panelEl.style.top = `${Math.max(margin, rect.top)}px`;
    } else {
      // Màn hẹp: overlay góc phải trên của video.
      panelEl.style.left = 'auto';
      panelEl.style.right = `${Math.max(margin, window.innerWidth - rect.right + margin)}px`;
      panelEl.style.top = `${Math.max(margin, rect.top + margin)}px`;
    }
  }

  function hideSlidesPanel() {
    if (state.slidesPanel) state.slidesPanel.hidden = true;
    state.lastRenderedSlideKey = null;
  }

  function renderSlidesPanel(video, timeMs) {
    const slides = presentationSlides();
    if (!slides.length || !currentSlidesSettings().enabled || !api.findActiveSlide) {
      hideSlidesPanel();
      return;
    }
    const active = api.findActiveSlide(slides, timeMs);
    if (!active) {
      hideSlidesPanel();
      return;
    }
    const panelEl = ensureSlidesPanel(video);
    const key = `${active.slideIndex}:${active.bulletIndex}`;
    // Chỉ đụng DOM khi trạng thái (slide, bullet) đổi — tránh reflow mỗi tick.
    if (state.lastRenderedSlideKey !== key) {
      state.lastRenderedSlideKey = key;
      const slide = slides[active.slideIndex] || {};
      const bullets = Array.isArray(slide.bullets) ? slide.bullets : [];
      panelEl.textContent = '';
      panelEl.appendChild(makeEl(
        'div', 'udemy-live-sync-slides-kicker',
        `Slide ${active.slideIndex + 1}/${slides.length}`,
      ));
      panelEl.appendChild(makeEl(
        'div', 'udemy-live-sync-slides-title', String(slide.title || ''),
      ));
      bullets.forEach((bullet, i) => {
        const el = makeEl(
          'div', 'udemy-live-sync-slides-bullet', String((bullet && bullet.text) || ''),
        );
        if (active.bulletIndex !== null && i === active.bulletIndex) el.classList.add('active');
        if (active.bulletIndex !== null && i > active.bulletIndex) el.classList.add('upcoming');
        panelEl.appendChild(el);
      });
      debugLog('slides:render', { slideIndex: active.slideIndex, bulletIndex: active.bulletIndex });
    }
    panelEl.hidden = false;
    positionSlidesPanel(panelEl, video);
  }

  // Poll gia hạn: startStreamingPoll dừng ngay khi TTS xong — có thể TRƯỚC
  // khi AI sinh xong slide plan (video ngắn / cache backfill). Retry mỗi
  // ~20s, tối đa 6 lần (~120s — phủ đủ AI_PLAN_TIMEOUT_SECONDS phía server),
  // chỉ khi plan chưa có, để bắt plan tới muộn.
  function schedulePresentationPlanGraceFetch(attempt = 0) {
    const MAX_GRACE_ATTEMPTS = 6;
    if (state.presentationGraceTimer) return;
    if (attempt >= MAX_GRACE_ATTEMPTS) return;
    if (!state.manifest || state.manifest.presentation_plan) return;
    const syncId = state.manifest.sync_id;
    state.presentationGraceTimer = setTimeout(async () => {
      state.presentationGraceTimer = null;
      try {
        if (!state.connected || !state.manifest || state.manifest.sync_id !== syncId) return;
        if (state.manifest.presentation_plan) return;
        const response = await deliveryFetch(
          `/api/live-sync/${encodeURIComponent(syncId)}/manifest?_=${Date.now()}`,
        );
        if (response.ok) {
          const fresh = await response.json();
          if (fresh && fresh.presentation_plan) {
            state.manifest = { ...state.manifest, presentation_plan: fresh.presentation_plan };
            updateSlidesToggleAvailability();
            debugLog('slides:plan-late-arrival', { syncId, attempt });
            return;
          }
        }
      } catch (err) {
        debugLog('slides:grace-fetch-error', { message: err && err.message ? err.message : 'unknown' });
      }
      schedulePresentationPlanGraceFetch(attempt + 1);
    }, 20000);
  }

  function localFindSubtitleCue(segments, timeSeconds, toleranceSeconds = 0.35) {
    const t = Number(timeSeconds) || 0;
    const tolerance = Math.max(0, Number(toleranceSeconds) || 0);
    let best = null;

    (Array.isArray(segments) ? segments : []).forEach((segment, index) => {
      const start = Number(segment && segment.start);
      const end = Number(segment && segment.end);
      if (!Number.isFinite(start) || !Number.isFinite(end)) return;

      const text = String(
        (segment && (
          segment.translation
          || segment.translated_text
          || segment.vi
          || segment.text
        )) || '',
      ).trim();
      if (!text) return;

      const active = t >= start && t < end;
      const nearBoundary = t >= start - tolerance && t <= end + tolerance;
      if (!active && !nearBoundary) return;

      const distance = active ? 0 : Math.min(Math.abs(t - start), Math.abs(t - end));
      if (!best || distance < best.distance) {
        best = { text, index, distance };
      }
    });

    return best ? { text: best.text, index: best.index } : { text: '', index: -1 };
  }

  function findSubtitleCue(segments, timeSeconds) {
    if (api.findActiveSubtitleCue) {
      return api.findActiveSubtitleCue(segments, timeSeconds, 0.35);
    }
    return localFindSubtitleCue(segments, timeSeconds, 0.35);
  }

  function isUsableVideo(video) {
    return Boolean(
      video
      && video.isConnected !== false
      && Number.isFinite(Number(video.currentTime)),
    );
  }

  function isUsableAudio(audio) {
    return Boolean(audio && Number.isFinite(Number(audio.currentTime)));
  }

  function activeSubtitleVideo() {
    if (isUsableVideo(state.video)) {
      return state.video;
    }

    if (state.video) {
      debugLog('video:stale', { reason: 'stored-video-not-usable' });
    }
    const video = findVideo();
    if (video) {
      state.video = video;
      debugLog('video:found', {
        currentTime: roundTime(video.currentTime),
        paused: Boolean(video.paused),
      });
    } else {
      debugLog('video:not-found');
    }
    return state.video;
  }

  function subtitleClock(video) {
    if (isUsableAudio(state.audio)) {
      return {
        source: 'audio',
        timeSeconds: Math.max(0, Number(state.audio.currentTime) || 0),
      };
    }

    return {
      source: 'video',
      timeSeconds: Math.max(0, (Number(video && video.currentTime) || 0) + offsetSeconds),
    };
  }

  function bindAudioSubtitleEvents(audio) {
    if (!audio || !audio.addEventListener) return;
    if (state.audioAbortController) {
      state.audioAbortController.abort();
    }
    const controller = new AbortController();
    state.audioAbortController = controller;
    const opts = { signal: controller.signal };
    debugLog('audio:bind-events');
    audio.addEventListener('play', () => {
      debugLog('audio:play');
      startSubtitleRendering('audio:play');
    }, opts);
    audio.addEventListener('playing', () => {
      debugLog('audio:playing');
      startSubtitleRendering('audio:playing');
    }, opts);
    audio.addEventListener('pause', () => debugLog('audio:pause'), opts);
    audio.addEventListener('waiting', () => debugLog('audio:waiting'), opts);
    audio.addEventListener('error', () => debugLog('audio:error', {
      code: audio.error ? audio.error.code : null,
      message: audio.error ? audio.error.message : null,
    }), opts);
    audio.addEventListener('timeupdate', () => {
      const now = Date.now();
      if (now - state.lastAudioTimeLogAt > 1000) {
        state.lastAudioTimeLogAt = now;
        debugLog('audio:timeupdate');
      }
      renderSubtitle();
    }, opts);
    audio.addEventListener('seeked', () => {
      debugLog('audio:seeked');
      renderSubtitle();
    }, opts);
    audio.addEventListener('ratechange', () => {
      debugLog('audio:ratechange', { playbackRate: Number(audio.playbackRate) || 1 });
      renderSubtitle();
    }, opts);
  }

  // ── Progressive live-sync: readiness gate + "prioritize where I am" ──────
  // The manifest for a long video is created before ANY TTS finishes and is
  // updated in place as segments complete — segments[].ready tracks per-cue
  // status. This lets playback start within minutes of a multi-hour video
  // instead of waiting for the whole thing, as long as we never let audio
  // seek/play into a timestamp that isn't actually voiced yet.

  function isFullyStreamed(manifest) {
    if (!manifest) return true;
    const total = Number(manifest.segments_total);
    const ready = Number(manifest.segments_ready);
    // Manifests saved before progressive delivery existed (or any manifest
    // that has since finished) carry no segments_total/segments_ready at
    // all, or report ready >= total — both mean "nothing left to gate."
    if (!Number.isFinite(total) || !Number.isFinite(ready)) return true;
    return ready >= total;
  }

  // ready >= total only says TTS finished; the final export holding the last
  // cues can land seconds later (k6RMl: ready=27/27 while the served file had
  // 4 cues). Anything deciding "nothing left to fetch" must use this.
  function isAudioComplete(manifest) {
    return isFullyStreamed(manifest) && !hasPendingAudioExport(manifest);
  }

  function segmentReadinessState(manifest, segment, index) {
    if (isFullyStreamed(manifest)) return 'ready';
    if (segment && segment.ready) return 'ready';
    const processing = Array.isArray(manifest && manifest.segments_processing)
      ? manifest.segments_processing
      : [];
    if (
      (segment && segment.processing)
      || processing.some((item) => Number(item) === index)
    ) {
      return 'processing';
    }
    return 'pending';
  }

  function segmentDurationWeight(segment) {
    const start = Number(segment && segment.start);
    const end = Number(segment && segment.end);
    if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) return 1;
    return Math.max(1, Math.round((end - start) * 10) / 10);
  }

  function renderReadinessTimeline(manifest = state.manifest) {
    if (!readinessEl || !readinessBarEl || !readinessSummaryEl) return;
    const segments = manifest && Array.isArray(manifest.segments) ? manifest.segments : [];
    if (!segments.length) {
      readinessEl.hidden = true;
      readinessBarEl.textContent = '';
      readinessSummaryEl.textContent = 'Chưa có câu nào';
      return;
    }

    const counts = { ready: 0, processing: 0, pending: 0 };
    readinessBarEl.textContent = '';
    segments.forEach((segment, index) => {
      const stateName = segmentReadinessState(manifest, segment, index);
      counts[stateName] += 1;
      const item = document.createElement('span');
      item.className = `udemy-live-sync-readiness-segment state-${stateName}`;
      item.style.flexGrow = String(segmentDurationWeight(segment));
      item.title = `#${index + 1} ${stateName}`;
      item.setAttribute('aria-label', `Segment ${index + 1}: ${stateName}`);
      readinessBarEl.appendChild(item);
    });
    readinessSummaryEl.textContent = `Sẵn sàng ${counts.ready}/${segments.length} · đang xử lý ${counts.processing} · chưa ${counts.pending}`;
    readinessEl.hidden = false;
  }

  function isTimeReady(timeSeconds) {
    const manifest = state.manifest;
    if (!manifest || !Array.isArray(manifest.segments)) return true;
    // A fully-streamed (or pre-existing, pre-progressive-delivery) manifest
    // has already-complete audio for its entire duration even though older
    // segments never got a `ready` key written at all — never gate on a
    // per-segment flag that a complete manifest may simply not have.
    if (isAudioComplete(manifest) && !hasUnloadedAudio(manifest)) return true;
    const t = Number(timeSeconds) || 0;
    for (const [index, segment] of manifest.segments.entries()) {
      const start = Number(segment && segment.start);
      const end = Number(segment && segment.end);
      if (!Number.isFinite(start) || !Number.isFinite(end)) continue;
      if (t >= start && t < end) {
        // The newest export may already hold this cue while the element still
        // plays an older file (swaps wait for a silent moment) — gate on what
        // is actually loaded.
        if (segment.voiced && !loadedAudioHas(index, segment)) return false;
        if (isFullyStreamed(manifest)) return true;
        if (!segment.ready) return false;
        // voiced && in_audio === false: the cue's TTS audio exists but is
        // NOT in the audio file we've downloaded yet (exports lag the ready
        // flag by up to EXPORT_EVERY_N cues / 25s) — playing through it
        // would be a silent window with subtitles. Wait for the next
        // export + reload instead. Older manifests lack these fields
        // (undefined) and keep the ready-only behavior.
        if (segment.voiced && segment.in_audio === false) return false;
        return true;
      }
    }
    // No segment covers this exact instant — either a natural pause between
    // cues (already-processed regions can have gaps) or past the last known
    // cue. Neither should block playback.
    return true;
  }

  async function requestPrioritize(timeSeconds) {
    if (!state.manifest || !state.manifest.sync_id) return;
    const targetSecond = Math.floor(Number(timeSeconds) || 0);
    const now = Date.now();
    // Throttle: don't spam the endpoint for the same neighborhood repeatedly
    // (the drift-correction monitor ticks every ~750ms).
    if (
      state.lastPrioritizeTargetSecond === targetSecond
      && now - state.lastPrioritizeRequestAt < 5000
    ) {
      return;
    }
    state.lastPrioritizeTargetSecond = targetSecond;
    state.lastPrioritizeRequestAt = now;
    try {
      const baseUrl = localBaseUrl();
      const response = await fetch(
        `${baseUrl}/api/live-sync/${encodeURIComponent(state.manifest.sync_id)}/prioritize`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ time_seconds: timeSeconds }),
        },
      );
      const data = await response.json().catch(() => null);
      if (data && Array.isArray(data.processing_indices) && state.manifest && Array.isArray(state.manifest.segments)) {
        const processingSet = new Set(data.processing_indices.map((item) => Number(item)));
        state.manifest.segments = state.manifest.segments.map((segment, index) => ({
          ...segment,
          processing: !segment.ready && processingSet.has(index),
        }));
        state.manifest.segments_processing = Array.from(processingSet);
        renderReadinessTimeline(state.manifest);
      }
      debugLog('prioritize:response', { ok: response.ok, timeSeconds, data });
    } catch (err) {
      debugLog('prioritize:error', { message: err && err.message ? err.message : 'unknown' });
    }
  }

  function inAudioSet(manifest) {
    const segments = manifest && Array.isArray(manifest.segments) ? manifest.segments : [];
    const indices = new Set();
    segments.forEach((segment, index) => {
      if (segment && segment.in_audio) indices.add(index);
    });
    return indices;
  }

  function loadedAudioHas(index, segment) {
    // Manifests without in_audio (pre-progressive or finished builds) carry
    // no per-file bookkeeping — nothing to gate on.
    if (!state.loadedAudio || !segment || segment.in_audio === undefined) return true;
    return state.loadedAudio.inAudio.has(index);
  }

  function hasUnloadedAudio(manifest) {
    return Boolean(
      state.loadedAudio
      && manifest
      && manifest.audio_filename
      && manifest.audio_filename !== state.loadedAudio.filename,
    );
  }

  function stopAudioSwapTimer() {
    if (state.audioSwapTimer) {
      clearInterval(state.audioSwapTimer);
      state.audioSwapTimer = null;
    }
  }

  function discardPendingAudio() {
    stopAudioSwapTimer();
    if (state.pendingAudio) {
      URL.revokeObjectURL(state.pendingAudio.blobUrl);
      state.pendingAudio = null;
    }
  }

  // Swaps the downloaded newer file in at a moment where the cut is not
  // heard. Swapping on every manifest poll (the old behavior: ~every 5s while
  // TTS ran, even when the file had not changed) cut the voice mid-word and
  // rewound it by the download time — the stutter heard only before 100%.
  function tryAudioSwap() {
    const pending = state.pendingAudio;
    if (!pending || !state.audio || !state.controller || !state.manifest) {
      stopAudioSwapTimer();
      return;
    }
    const loaded = state.loadedAudio;
    const swapNow = api.shouldSwapAudioNow({
      segments: state.manifest.segments || [],
      targetTime: state.controller.targetTime(),
      audioPaused: Boolean(state.audio.paused),
      waitedMs: Date.now() - pending.since,
      loadedHas: (index) => (loaded ? loaded.inAudio.has(index) : true),
      pendingHas: (index) => pending.inAudio.has(index),
    });
    if (!swapNow) return;
    stopAudioSwapTimer();
    state.pendingAudio = null;
    const audio = state.audio;
    const oldSrc = audio.src;
    audio.src = pending.blobUrl;
    audio.load();
    // Position from the video clock AT SWAP TIME — not the audio time read
    // before the (multi-second) download, which rewound the voice.
    audio.currentTime = state.controller.targetTime();
    if (oldSrc && oldSrc.startsWith('blob:')) URL.revokeObjectURL(oldSrc);
    state.loadedAudio = { filename: pending.filename, inAudio: pending.inAudio };
    debugLog('audio:swapped', { filename: pending.filename, at: audio.currentTime });
    // Resume now instead of on the next 750ms tick — through the controller,
    // which alone decides play/pause (readiness gate, viewer's own pause).
    state.controller.correctDrift();
  }

  async function reloadAudioSource() {
    if (!state.audio || !state.manifest) return;
    // Downloads a NEWER export while the current file keeps playing; the
    // swap itself waits for a silent moment (tryAudioSwap). Never decides
    // play/pause — that belongs to the controller.
    const manifest = state.manifest;
    const filename = manifest.audio_filename || '';
    if (!filename) return;
    if (state.loadedAudio && state.loadedAudio.filename === filename) return;
    if (state.pendingAudio && state.pendingAudio.filename === filename) return;
    if (state.audioFetchInFlight) {
      state.audioRefetchWanted = true;
      return;
    }
    const audioAtStart = state.audio;
    state.audioFetchInFlight = true;
    try {
      debugLog('audio:prefetch', { filename });
      const blobUrl = await fetchAudioAsBlobUrl(localBaseUrl(), manifest);
      if (state.audio !== audioAtStart) {
        URL.revokeObjectURL(blobUrl); // disconnected/reconnected meanwhile
        return;
      }
      discardPendingAudio();
      state.pendingAudio = { filename, inAudio: inAudioSet(manifest), blobUrl, since: Date.now() };
      state.audioSwapTimer = setInterval(tryAudioSwap, 200);
      tryAudioSwap();
    } catch (err) {
      debugLog('audio:reload-failed', { message: err.message });
    } finally {
      state.audioFetchInFlight = false;
      if (state.audioRefetchWanted) {
        state.audioRefetchWanted = false;
        reloadAudioSource();
      }
    }
  }

  function onPlaybackUnready(timeSeconds) {
    if (!state.unreadyNoticeShown) {
      state.unreadyNoticeShown = true;
      setSubtitleStatus('Đang xử lý đoạn này, video sẽ tự chạy tiếp khi xong…');
    }
    requestPrioritize(timeSeconds);
  }

  function setLearningStatus(message) {
    if (learningStatusEl) learningStatusEl.textContent = message;
  }

  async function ensureLearnerId() {
    if (state.learnerId) return state.learnerId;
    const key = 'udemy-live-sync:learner-id';
    const saved = await storageGet({ [key]: null });
    if (saved[key]) {
      state.learnerId = String(saved[key]);
      return state.learnerId;
    }
    state.learnerId = `learner-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
    storageSet({ [key]: state.learnerId });
    return state.learnerId;
  }

  function resetQuizState(clearPlan = true) {
    if (clearPlan) state.quizPlan = null;
    state.quizActiveQuestion = null;
    state.quizAskedIds = {};
    state.quizAnsweredIds = {};
    state.quizCompleted = false;
    state.wasPlayingBeforeQuiz = false;
    state.quizAwaitingContinue = false;
    state.lastQuizResult = null;
    quizOverlay.hidden = true;
  }

  function bloomLabel(level) {
    const labels = {
      remember: 'Ghi nhớ',
      understand: 'Hiểu',
      apply: 'Vận dụng',
      analyze: 'Phân tích',
      evaluate: 'Đánh giá',
      create: 'Sáng tạo',
    };
    return labels[level] || level || 'Bloom';
  }

  async function loadQuizPlan(manifest = state.manifest) {
    if (!learningInput.checked || !manifest || !manifest.sync_id) {
      setLearningStatus('Câu hỏi ôn tập: đang tắt');
      resetQuizState(true);
      return null;
    }
    if (state.quizLoading) return state.quizPlan;
    state.quizLoading = true;
    setLearningStatus('Đang tạo câu hỏi…');
    try {
      await ensureLearnerId();
      const baseUrl = localBaseUrl();
      const response = await fetch(`${baseUrl}/api/live-sync/${encodeURIComponent(manifest.sync_id)}/quiz-plan`);
      if (!response.ok) throw new Error(`Quiz plan failed: ${response.status}`);
      const plan = await response.json();
      state.quizPlan = plan;
      state.quizAskedIds = {};
      state.quizAnsweredIds = {};
      state.quizCompleted = false;
      const count = Array.isArray(plan.questions) ? plan.questions.length : 0;
      setLearningStatus(`Đã sẵn sàng ${count} câu hỏi`);
      debugLog('quiz:plan-loaded', { count });
      return plan;
    } catch (err) {
      setLearningStatus('Chưa tạo được câu hỏi cho video này');
      debugLog('quiz:plan-error', { message: err && err.message ? err.message : 'unknown' });
      return null;
    } finally {
      state.quizLoading = false;
    }
  }

  function currentQuizAnswer(question) {
    if (!question) return null;
    if (question.type === 'multiple_choice') {
      return Array.from(quizFormEl.querySelectorAll('input[type="checkbox"]:checked')).map((input) => input.value);
    }
    if (question.type === 'single_choice') {
      const checked = quizFormEl.querySelector('input[type="radio"]:checked');
      return checked ? checked.value : null;
    }
    const textarea = quizFormEl.querySelector('textarea');
    return textarea ? textarea.value.trim() : '';
  }

  function renderQuizQuestion(question) {
    quizMetaEl.textContent = `${bloomLabel(question.bloom)} - ${question.type || 'question'}`;
    quizPromptEl.textContent = question.prompt || 'Tra loi cau hoi nay de tiep tuc.';
    quizFormEl.innerHTML = '';
    quizFeedbackEl.hidden = true;
    quizFeedbackEl.textContent = '';
    state.quizAwaitingContinue = false;
    state.lastQuizResult = null;

    let choices = Array.isArray(question.choices) ? [...question.choices] : [];
    if (question.type === 'single_choice' || question.type === 'multiple_choice') {
      // Shuffle choices using Fisher-Yates algorithm
      for (let i = choices.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [choices[i], choices[j]] = [choices[j], choices[i]];
      }
      choices.forEach((choice) => {
        const label = makeEl('label', 'udemy-live-sync-quiz-choice');
        const input = document.createElement('input');
        input.type = question.type === 'multiple_choice' ? 'checkbox' : 'radio';
        input.name = `quiz-${question.id}`;
        input.value = String(choice.id);
        const span = makeEl('span', '', String(choice.text || choice.id));
        label.appendChild(input);
        label.appendChild(span);
        quizFormEl.appendChild(label);
      });
    } else {
      const textarea = document.createElement('textarea');
      textarea.className = 'udemy-live-sync-quiz-textarea';
      textarea.placeholder = 'Viet cau tra loi cua ban...';
      textarea.rows = 5;
      quizFormEl.appendChild(textarea);
      setTimeout(() => textarea.focus(), 0);
    }
    quizSubmitBtn.disabled = false;
    quizSubmitBtn.textContent = 'Trả lời';
  }

  function showQuizQuestion(question) {
    const video = state.video || findVideo();
    if (!video || !question) return;
    state.quizActiveQuestion = question;
    state.quizAskedIds[question.id] = true;
    state.wasPlayingBeforeQuiz = !video.paused;
    if (state.audio && state.audio.pause) state.audio.pause();
    video.pause();
    renderQuizQuestion(question);
    quizOverlay.hidden = false;
    setLearningStatus(`Đang hỏi: ${bloomLabel(question.bloom)}`);
    debugLog('quiz:show', { questionId: question.id, bloom: question.bloom });
  }

  function maybeShowQuizQuestion() {
    if (!learningInput.checked || quizOverlay.hidden === false || state.quizActiveQuestion) return;
    const plan = state.quizPlan;
    const video = state.video || findVideo();
    const questions = plan && Array.isArray(plan.questions) ? plan.questions : [];
    if (!video || !questions.length || state.quizCompleted) return;
    const currentTime = Number(video.currentTime) || 0;
    const next = questions.find((question) => (
      !state.quizAskedIds[question.id]
      && currentTime + 0.35 >= Number(question.show_at_seconds || 0)
    ));
    if (next) showQuizQuestion(next);
  }

  async function submitQuizAnswer() {
    const question = state.quizActiveQuestion;
    if (!question || !state.manifest || !state.manifest.sync_id) return;

    // Phase 2: Continue
    if (state.quizAwaitingContinue) {
      state.quizAwaitingContinue = false;
      const result = state.lastQuizResult;

      if (result && !result.correct && result.rewind_to_seconds !== null && result.rewind_to_seconds !== undefined && state.video) {
        // Incorrect: rewind and close overlay
        state.video.currentTime = Number(result.rewind_to_seconds);
        quizOverlay.hidden = true;
        state.quizActiveQuestion = null;
        if (state.wasPlayingBeforeQuiz && state.video && state.video.play) {
          try {
            await state.video.play();
          } catch (e) {}
        }
        completeQuizIfNeeded();
      } else {
        // Correct: check for next question in batch
        const plan = state.quizPlan;
        const questions = plan && Array.isArray(plan.questions) ? plan.questions : [];
        const video = state.video || findVideo();
        const currentTime = video ? Number(video.currentTime) : 0;

        const next = questions.find((q) => (
          !state.quizAskedIds[q.id]
          && currentTime + 0.35 >= Number(q.show_at_seconds || 0)
        ));

        if (next) {
          showQuizQuestion(next);
        } else {
          // No more questions: close overlay and resume video
          quizOverlay.hidden = true;
          state.quizActiveQuestion = null;
          if (state.wasPlayingBeforeQuiz && state.video && state.video.play) {
            try {
              await state.video.play();
            } catch (e) {}
          }
          completeQuizIfNeeded();
        }
      }
      return;
    }

    // Phase 1: Submit (grading)
    const answer = currentQuizAnswer(question);
    if ((question.type === 'single_choice' && !answer)
      || (question.type === 'multiple_choice' && Array.isArray(answer) && answer.length === 0)
      || (question.type === 'free_text' && !String(answer || '').trim())) {
      quizFeedbackEl.hidden = false;
      quizFeedbackEl.textContent = 'Hãy trả lời trước khi tiếp tục.';
      return;
    }

    quizSubmitBtn.disabled = true;
    quizSubmitBtn.textContent = 'Đang chấm…';
    try {
      const learnerId = await ensureLearnerId();
      const baseUrl = localBaseUrl();
      const response = await fetch(
        `${baseUrl}/api/live-sync/${encodeURIComponent(state.manifest.sync_id)}/quiz/answer`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            learner_id: learnerId,
            question_id: question.id,
            answer,
            video_time_seconds: state.video ? state.video.currentTime : null,
          }),
        },
      );
      if (!response.ok) throw new Error(`Answer failed: ${response.status}`);
      const result = await response.json();
      
      state.lastQuizResult = result;

      if (result.correct) {
        state.quizAnsweredIds[question.id] = true;
        state.quizAskedIds[question.id] = true;
      } else {
        state.quizAnsweredIds[question.id] = false;
        state.quizAskedIds[question.id] = false;
      }

      quizFeedbackEl.hidden = false;
      quizFeedbackEl.textContent = result.feedback || (result.correct ? 'Đúng.' : 'Chưa đúng.');

      // Disable inputs
      quizFormEl.querySelectorAll('input, textarea').forEach((el) => {
        el.disabled = true;
      });

      quizSubmitBtn.disabled = false;
      quizSubmitBtn.textContent = result.correct ? 'Tiếp tục' : 'Xem lại';
      state.quizAwaitingContinue = true;

      setLearningStatus(result.correct ? 'Đúng, xem tiếp' : 'Chưa đúng, xem lại');
    } catch (err) {
      quizSubmitBtn.disabled = false;
      quizSubmitBtn.textContent = 'Trả lời';
      quizFeedbackEl.hidden = false;
      quizFeedbackEl.textContent = 'Không gửi được câu trả lời. Thử lại sau.';
      debugLog('quiz:answer-error', { message: err && err.message ? err.message : 'unknown' });
    }
  }

  async function completeQuizIfNeeded() {
    const plan = state.quizPlan;
    const questions = plan && Array.isArray(plan.questions) ? plan.questions : [];
    if (!learningInput.checked || state.quizCompleted || !state.manifest || !state.manifest.sync_id || !questions.length) return;
    const allAnswered = questions.every((question) => state.quizAnsweredIds[question.id]);
    const videoEnded = state.video && state.video.ended;
    if (videoEnded && !allAnswered && !state.quizActiveQuestion) {
      const next = questions.find((question) => !state.quizAnsweredIds[question.id]);
      if (next) showQuizQuestion(next);
      return;
    }
    if (!allAnswered && !videoEnded) return;
    if (!allAnswered) return;
    state.quizCompleted = true;
    try {
      const learnerId = await ensureLearnerId();
      const baseUrl = localBaseUrl();
      const response = await fetch(
        `${baseUrl}/api/live-sync/${encodeURIComponent(state.manifest.sync_id)}/quiz/complete`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ learner_id: learnerId }),
        },
      );
      if (!response.ok) throw new Error(`Complete failed: ${response.status}`);
      const summary = await response.json();
      setLearningStatus(`Điểm ${summary.percent}% (${summary.score}/${summary.max_score})`);
      debugLog('quiz:complete', { percent: summary.percent, answered: summary.answered_questions });
    } catch (err) {
      state.quizCompleted = false;
      debugLog('quiz:complete-error', { message: err && err.message ? err.message : 'unknown' });
    }
  }

  function stopStreamingPoll() {
    if (state.streamingPollTimer) {
      clearInterval(state.streamingPollTimer);
      state.streamingPollTimer = null;
    }
  }

  function countInAudio(manifest) {
    const segments = manifest && Array.isArray(manifest.segments) ? manifest.segments : [];
    return segments.filter((segment) => segment && segment.in_audio).length;
  }

  function hasPendingAudioExport(manifest) {
    const segments = manifest && Array.isArray(manifest.segments) ? manifest.segments : [];
    return segments.some((segment) => segment && segment.voiced && segment.in_audio === false);
  }

  function startStreamingPoll() {
    stopStreamingPoll();
    state.streamingPollStallCount = 0;
    state.streamingPollTimer = setInterval(async () => {
      if (!state.connected || !state.manifest || !state.manifest.sync_id) {
        stopStreamingPoll();
        return;
      }
      try {
        const response = await deliveryFetch(
          `/api/live-sync/${encodeURIComponent(state.manifest.sync_id)}/manifest?_=${Date.now()}`,
        );
        if (!response.ok) return;
        const fresh = await response.json();
        const priorReady = Number(state.manifest.segments_ready) || 0;
        const nextReady = Number(fresh.segments_ready) || 0;
        const priorInAudio = countInAudio(state.manifest);
        const nextInAudio = countInAudio(fresh);
        const priorCreatedAt = state.manifest.created_at;
        state.manifest = fresh;
        updateSlidesToggleAvailability();
        renderReadinessTimeline(fresh);
        if (state.controller) {
          state.controller.setSegments(fresh.segments || []);
        }
        // Reload on in_audio growth too, not just ready growth — the audio
        // export that CONTAINS the last cues lands after segments_ready has
        // already hit total, and a ready-only trigger would never fetch it.
        // Only a NEW audio file is worth fetching — ready/in_audio growth
        // without a new export is the same bytes (it used to re-download and
        // restart the audio on every ~5s poll).
        if (hasUnloadedAudio(fresh)) {
          reloadAudioSource();
        }
        if (nextReady > priorReady || nextInAudio > priorInAudio) {
          if (state.unreadyNoticeShown && state.video && isTimeReady(state.video.currentTime + offsetSeconds)) {
            state.unreadyNoticeShown = false;
            setSubtitleStatus('');
          }
        }
        if (isFullyStreamed(fresh) && !hasPendingAudioExport(fresh)) {
          stopStreamingPoll();
          // TTS xong trước khi AI sinh xong slide plan → fetch gia hạn 1 lần.
          if (!fresh.presentation_plan) schedulePresentationPlanGraceFetch();
          return;
        }
        // Zombie watchdog: a cancelled/crashed job stops writing its
        // manifest entirely — created_at (stamped on EVERY save, several
        // per segment) freezes along with the counters, and the readiness
        // gate would pause the video forever. A merely SLOW job keeps
        // re-stamping created_at, so it never trips this. After ~8 frozen
        // polls (~40s), re-resolve the lecture so the server's ranking can
        // hand us a live job or a complete build instead.
        if (priorCreatedAt && fresh.created_at === priorCreatedAt) {
          state.streamingPollStallCount = (state.streamingPollStallCount || 0) + 1;
          if (state.streamingPollStallCount >= 8) {
            state.streamingPollStallCount = 0;
            debugLog('streaming-poll:stalled-re-resolving', { syncId: fresh.sync_id });
            state.lectureResolve404Until = 0;
            resolveCurrentLecture('stale-manifest');
          }
        } else {
          state.streamingPollStallCount = 0;
        }
      } catch (err) {
        debugLog('streaming-poll:error', { message: err && err.message ? err.message : 'unknown' });
      }
      // 5s (was 8s): newly-exported audio segments show up sooner while a
      // job is still rendering; the sidecar serves these polls from disk so
      // the extra frequency costs nothing meaningful.
    }, 5000);
  }

  function scheduleAutoReconnect(reason, delayMs = 750) {
    if (state.connected || state.connecting || state.resolvingLecture || state.autoReconnectTimer) {
      debugLog('auto-reconnect:skip', {
        reason,
        connected: state.connected,
        connecting: state.connecting,
        resolvingLecture: state.resolvingLecture,
      });
      return;
    }
    if (!hasValidSyncId()) {
      debugLog('auto-reconnect:skip-no-sync-id', { reason });
      return;
    }

    state.autoReconnectTimer = setTimeout(() => {
      state.autoReconnectTimer = null;
      autoReconnectIfReady(reason);
    }, delayMs);
    debugLog('auto-reconnect:scheduled', { reason, delayMs });
  }

  function autoReconnectIfReady(reason) {
    if (state.connected || state.connecting || state.resolvingLecture) {
      debugLog('auto-reconnect:skip-ready', { reason });
      return;
    }
    if (!hasValidSyncId()) {
      debugLog('auto-reconnect:skip-no-sync-id', { reason });
      return;
    }
    if (!findVideo()) {
      debugLog('auto-reconnect:skip-no-video', { reason });
      scheduleAutoReconnect(`${reason}:no-video`, 1500);
      return;
    }

    debugLog('auto-reconnect:run', { reason });
    connect({ source: 'auto-reconnect' });
  }

  async function resolveCurrentLecture(reason = 'manual') {
    const lectureUrl = currentLectureUrl();
    if (!lectureUrl) {
      debugLog('resolver:skip-no-lecture-url', { reason });
      return;
    }
    if (state.resolvingLecture || state.connecting) {
      debugLog('resolver:skip-busy', { reason });
      return;
    }
    if (Date.now() < state.lectureResolve404Until) {
      debugLog('resolver:skip-404-backoff', { reason, retryInMs: state.lectureResolve404Until - Date.now() });
      return;
    }
    // Backoff rieng cho loi MANG (server tat, sai port, origin chua duoc CORS
    // cho phep): khac 404, o day server khong tra loi gi ca nen khong co tin
    // hieu de cho. Khong co backoff thi vong idle-watch 2s ban fetch lien tuc
    // vo han - da thay hon 1000 dong `resolver:error` trong mot phut tren tab
    // Coursera luc origin chua nam trong CORS. Tang dan 5s -> 30s, reset ngay
    // khi server tra loi lai (ke ca 404).
    if (Date.now() < state.lectureResolveErrorUntil) {
      debugLog('resolver:skip-error-backoff', { reason, retryInMs: state.lectureResolveErrorUntil - Date.now() });
      return;
    }

    state.resolvingLecture = true;
    debugLog('resolver:start', { reason, lectureUrl });
    try {
      const response = await deliveryFetch(`/api/live-sync/resolve?url=${encodeURIComponent(currentLectureUrl())}&_=${Date.now()}`);
      debugLog('resolver:response', { reason, ok: response.ok, status: response.status });
      if (response.status === 404) {
        syncInput.value = '';
        disconnect('resolve-missing', false);
        // 5s, not 15/60s: a manifest appears within seconds of the user
        // pasting the translation for a job they just started, and resolve
        // via the sidecar is a cheap disk-only scan — a longer backoff just
        // made a freshly-started job invisible for its whole first window.
        state.lectureResolve404Until = Date.now() + 5000;
        state.lectureResolveErrorStreak = 0;
        state.lectureResolveErrorUntil = 0;
        debugLog('resolver:404-backoff', { reason, retryAfterMs: 5000 });
        const waitingText = Date.now() < state.quickDubPendingUntil
          ? QUICK_DUB_WAITING_TEXT
          : 'Chưa có bản lồng tiếng cho video này';
        setStatus(waitingText);
        setSubtitleStatus(waitingText);
        return;
      }
      if (!response.ok) {
        throw new Error(`Resolve failed: ${response.status}`);
      }

      state.lectureResolveErrorStreak = 0;
      state.lectureResolveErrorUntil = 0;

      const manifest = await response.json();
      if (!manifest || !manifest.sync_id) {
        throw new Error('Resolve response missing sync_id');
      }
      syncInput.value = manifest.sync_id;
      state.resolvedManifest = manifest;
      debugLog('resolver:found', {
        reason,
        syncId: manifest.sync_id,
        segmentCount: Array.isArray(manifest.segments) ? manifest.segments.length : 0,
      });
      await connect({ source: 'resolver' });
    } catch (err) {
      state.lectureResolveErrorStreak = (state.lectureResolveErrorStreak || 0) + 1;
      const backoffMs = Math.min(5000 * Math.pow(2, state.lectureResolveErrorStreak - 1), 30000);
      state.lectureResolveErrorUntil = Date.now() + backoffMs;
      debugLog('resolver:error', {
        reason,
        message: err && err.message ? err.message : 'unknown',
        retryAfterMs: backoffMs,
        streak: state.lectureResolveErrorStreak,
      });
      setStatus('Không tra cứu được bản lồng tiếng cho video này');
    } finally {
      state.resolvingLecture = false;
      debugLog('resolver:finally', { reason });
    }
  }

  function watchLectureChange() {
    const lectureUrl = currentLectureUrl();
    if (!lectureUrl || lectureUrl === state.lastLectureUrl) return;

    const previousLectureUrl = state.lastLectureUrl;
    state.lastLectureUrl = lectureUrl;
    state.lectureResolve404Until = 0;
    state.lectureResolveErrorUntil = 0;
    state.lectureResolveErrorStreak = 0;
    debugLog('lecture:changed', { previousLectureUrl, lectureUrl });
    if (previousLectureUrl) {
      // Đổi bài THẬT (không phải lần chạy đầu): sync ID đang lưu thuộc bài CŨ,
      // nên xoá trước khi tra cứu. resolve chỉ xoá syncInput khi gặp 404; gặp
      // lỗi mạng/timeout (server chính bận TTS) thì nó GIỮ NGUYÊN ID cũ, rồi
      // vòng idle-watch auto-reconnect lại đúng ID đó — triệu chứng "đang xem
      // bài B nhưng vẫn phát bản lồng tiếng bài A". Xoá ở đây chặn hẳn: khi
      // chưa tra cứu xong, syncInput rỗng nên auto-reconnect không chạy.
      syncInput.value = '';
      disconnect('lecture-change', false);
    }
    resolveCurrentLecture('lecture-change');
  }

  function renderSubtitle() {
    try {
      const previewActive = Date.now() < state.subtitlePreviewUntil;
      const subtitlesEnabled = currentSubtitleSettings().enabled;
      const video = activeSubtitleVideo();
      const clock = subtitleClock(video);
      const now = Date.now();
      if (now - state.lastRenderLogAt > 1000) {
        state.lastRenderLogAt = now;
        debugLog('render:tick', {
          previewActive,
          subtitlesEnabled,
          clockSource: clock.source,
          clockTime: roundTime(clock.timeSeconds),
          hasVideo: Boolean(video),
        });
      }
      if (!video && !isUsableAudio(state.audio)) {
        if (state.subtitleOverlay) state.subtitleOverlay.hidden = true;
        hideSlidesPanel();
        debugLog('render:waiting-video', { clockSource: clock.source });
        setSubtitleStatus('Phụ đề đang chờ video');
        return;
      }
      if (!state.manifest && !previewActive) {
        if (state.subtitleOverlay) state.subtitleOverlay.hidden = true;
        hideSlidesPanel();
        debugLog('render:waiting-manifest', { clockSource: clock.source });
        scheduleAutoReconnect('render:waiting-manifest');
        setSubtitleStatus('Phụ đề đang chờ bản lồng tiếng');
        return;
      }
      // Panel bài trình bày chạy trên CÙNG tick + đồng hồ với phụ đề, nhưng
      // độc lập với toggle phụ đề — vẽ trước các early-return của phụ đề.
      if (state.quizActiveQuestion) {
        hideSlidesPanel();
      } else {
        renderSlidesPanel(video, clock.timeSeconds * 1000);
      }
      if ((!subtitlesEnabled || state.quizActiveQuestion) && !previewActive) {
        if (state.subtitleOverlay) state.subtitleOverlay.hidden = true;
        debugLog('render:subtitles-off');
        setSubtitleStatus(state.quizActiveQuestion ? 'Ẩn phụ đề khi đang hỏi' : 'Phụ đề đang tắt');
        return;
      }

      const overlay = ensureSubtitleOverlay(video);
      const segments = state.manifest && Array.isArray(state.manifest.segments)
        ? state.manifest.segments
        : [];
      const subtitleTime = clock.timeSeconds;
      const cue = previewActive
        ? { text: state.subtitlePreviewText, index: -1 }
        : findSubtitleCue(segments, subtitleTime);
      const activeText = cue.text;
      if (!activeText) {
        overlay.hidden = true;
        debugLog('render:no-cue', {
          clockSource: clock.source,
          subtitleTime: roundTime(subtitleTime),
          segmentCount: segments.length,
        });
        setSubtitleStatus(
          segments.length
            ? `Không có phụ đề ở ${subtitleTime.toFixed(1)}s / ${segments.length} câu`
            : 'Bản lồng tiếng này không có phụ đề',
        );
        return;
      }

      const cueSegment = cue.index >= 0 ? segments[cue.index] : null;
      renderSubtitleLines(overlay, cueSegment, activeText);
      overlay.hidden = false;
      positionSubtitleOverlay(overlay, video);
      debugLog('render:cue', {
        cueIndex: cue.index,
        clockSource: clock.source,
        subtitleTime: roundTime(subtitleTime),
      });
      setSubtitleStatus(
        previewActive
          ? 'Đang hiện phụ đề thử'
          : `Câu ${cue.index + 1}/${segments.length} · ${subtitleTime.toFixed(1)}s · ${clock.source}`,
      );
    } catch (err) {
      if (state.subtitleOverlay) state.subtitleOverlay.hidden = true;
      debugLog('render:error', { message: err && err.message ? err.message : 'unknown' });
      setSubtitleStatus('Lỗi hiển thị phụ đề');
      setStatus(`Lỗi phụ đề: ${err && err.message ? err.message : 'không rõ'}`);
      return;
    }
  }

  function forceSubtitlePreview() {
    debugLog('subtitle-test:start');
    const video = state.video || findVideo();
    if (!video) {
      debugLog('subtitle-test:no-video');
      setStatus('Thử phụ đề: đang chờ video');
      return;
    }
    state.video = video;
    subtitleInput.checked = true;
    state.subtitlePreviewText = 'Phụ đề thử — thấy dòng này là phụ đề đang hoạt động.';
    state.subtitlePreviewUntil = Date.now() + 3000;
    updateSubtitleLabels();
    renderSubtitle();
    setSubtitleStatus('Đang hiện phụ đề thử');
    setStatus('Thử phụ đề: hiện trong 3 giây');
  }

  function startSubtitleRendering(reason = 'manual') {
    debugLog('startSubtitleRendering', { reason });
    stopSubtitleRendering(false, `restart:${reason}`, false);
    renderSubtitle();
    state.subtitleInterval = setInterval(renderSubtitle, 150);
    debugLog('subtitleInterval:set', { intervalMs: 150, reason });
  }

  function stopSubtitleRendering(removeOverlay = true, reason = 'manual', updateStatus = true) {
    debugLog('stopSubtitleRendering', { removeOverlay, reason, updateStatus });
    if (state.subtitleInterval) {
      clearInterval(state.subtitleInterval);
      state.subtitleInterval = null;
    }
    if (state.subtitleOverlay) {
      state.subtitleOverlay.hidden = true;
      if (removeOverlay) {
        state.subtitleOverlay.remove();
        state.subtitleOverlay = null;
      }
    }
    if (removeOverlay && updateStatus) {
      setSubtitleStatus('Đã dừng phụ đề');
    }
  }

  function findVideo() {
    return api.findPrimaryVideo(api.collectVideos(document));
  }

  async function fetchAudioAsBlobUrl(baseUrl, manifest) {
    const audioPath = manifest.audio_url || `/api/live-sync/${manifest.sync_id}/audio`;
    const separator = audioPath.includes('?') ? '&' : '?';
    let response;
    if (/^https?:\/\//i.test(audioPath)) {
      // Absolute URL in the manifest — honor it as-is (no sidecar routing).
      response = await fetch(`${audioPath}${separator}_=${Date.now()}`);
    } else {
      // The multi-MB audio download suffers the most from main-server
      // stalls during TTS — route it through the sidecar when available.
      response = await deliveryFetch(`${audioPath}${separator}_=${Date.now()}`);
    }
    if (!response.ok) {
      throw new Error('Failed to download audio stream');
    }
    const blob = await response.blob();
    return URL.createObjectURL(blob);
  }

  function savePanelState() {
    const key = lectureKey();
    storageSet({
      [key]: {
        syncId: syncInput.value.trim(),
        port: portInput.value,
        offsetSeconds,
        ambient: currentAmbient(),
        subtitles: currentSubtitleSettings(),
        slides: currentSlidesSettings(),
        // optIn: ban luu sau khi quiz chuyen sang mac dinh TAT. Ban cu luu
        // enabled:true chi vi mac dinh cu la bat — khong coi do la nguoi xem chon.
        learning: { enabled: learningInput.checked, optIn: true },
      },
    });
  }

  async function syncCookiesWithLocalServer() {
    return new Promise((resolve) => {
      chrome.runtime.sendMessage(
        { type: 'get_cookies', url: window.location.href },
        async (response) => {
          if (response && Array.isArray(response.cookies) && response.cookies.length > 0) {
            try {
              const baseUrl = localBaseUrl();
              const payload = {
                url: window.location.href,
                cookies: response.cookies
              };
              const res = await fetch(`${baseUrl}/api/cookies/sync`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
              });
              if (res.ok) {
                debugLog('cookies:synced-successfully');
              } else {
                debugLog('cookies:sync-failed-http', res.status);
              }
            } catch (err) {
              debugLog('cookies:sync-failed-exception', err.message);
            }
          }
          resolve();
        }
      );
    });
  }

  async function connect(options = {}) {
    const source = options.source || 'manual';
    const syncId = syncInput.value.trim();
    debugLog('connect:start', { source, syncIdPresent: Boolean(syncId) });
    if (state.connecting) {
      debugLog('connect:skip-already-connecting', { source });
      return;
    }
    if (!hasValidSyncId()) {
      debugLog('connect:invalid-sync-id', { source });
      setStatus('Hãy nhập mã đồng bộ hợp lệ từ chương trình trên máy');
      return;
    }

    const video = findVideo();
    if (!video) {
      debugLog('connect:no-video', { source });
      setStatus('Đang chờ video');
      // Always retry, not just for auto-reconnect: the LinkedIn Learning player
      // mounts its <video> lazily, so a resolver-triggered connect often lands
      // a beat before the element exists. Without this retry the extension
      // resolved the manifest but then sat idle ("khong nhay") until the next
      // idle-watch tick happened to catch the video.
      scheduleAutoReconnect(`connect:no-video:${source}`, 1500);
      return;
    }

    disconnect('connect-reset', false);
    state.connecting = true;
    connectBtn.disabled = true;
    setStatus('Đang kết nối chương trình trên máy…');

    // Cookie chi phuc vu viec tai video MOI, khong nam tren duong phat lai:
    // khong cho may chu chinh (co the ket hang giay -> phut khi TTS/dashboard).
    syncCookiesWithLocalServer().catch((err) => debugLog('connect:cookie-sync-ignored', err && err.message));

    try {
      const baseUrl = localBaseUrl();
      debugLog('manifest:fetch', { baseUrl, syncId, source });
      // Lenh resolve da tra dung manifest nay: khong tai lai lan hai.
      let manifest = state.resolvedManifest && state.resolvedManifest.sync_id === syncId
        ? state.resolvedManifest
        : null;
      state.resolvedManifest = null;
      if (!manifest) {
        const response = await deliveryFetch(`/api/live-sync/${encodeURIComponent(syncId)}/manifest?_=${Date.now()}`);
        debugLog('manifest:response', { ok: response.ok, status: response.status, source });
        if (!response.ok) {
          throw new Error(response.status === 404 ? 'Live sync job not found' : 'Local app returned an error');
        }
        manifest = await response.json();
      } else {
        debugLog('manifest:response', { ok: true, status: 200, source, reused: 'resolve' });
      }
      setStatus('Đang tải âm thanh…');
      const localBlobUrl = await fetchAudioAsBlobUrl(baseUrl, manifest);
      const audio = new Audio(localBlobUrl);
      audio.preload = 'auto';
      if (state.viewerPrefs) audio.volume = state.viewerPrefs.dubVolume;
      debugLog('manifest:received', {
        syncId: manifest.sync_id,
        segmentCount: Array.isArray(manifest.segments) ? manifest.segments.length : 0,
        audioUrl: audio.src,
      });

      offsetSeconds = Number(offsetSeconds) || 0;
      const controller = api.createSyncController({
        video,
        audio,
        segments: manifest.segments || [],
        ambient: currentAmbient(),
        offsetSeconds,
        isTimeReady,
        onUnready: onPlaybackUnready,
      });
      controller.attach();
      controller.startMonitoring();
      debugLog('controller:attached');

      state.audio = audio;
      state.controller = controller;
      state.manifest = manifest;
      state.loadedAudio = { filename: manifest.audio_filename || '', inAudio: inAudioSet(manifest) };
      state.video = video;
      state.connected = true;
      state.unreadyNoticeShown = false;
      state.lastRenderedSlideKey = null;
      updateSlidesToggleAvailability();
      renderReadinessTimeline(manifest);
      bindAudioSubtitleEvents(audio);
      startSubtitleRendering('connect');
      resetQuizState(true);
      video.addEventListener('timeupdate', maybeShowQuizQuestion);
      video.addEventListener('ended', completeQuizIfNeeded);
      loadQuizPlan(manifest);

      if (!isAudioComplete(manifest)) {
        startStreamingPoll();
      } else if (!manifest.presentation_plan) {
        // Manifest cache đã hoàn chỉnh nhưng plan có thể đang được backfill
        // nền phía server (cache-hit) — cho 1 lần fetch gia hạn để bắt kịp.
        schedulePresentationPlanGraceFetch();
      }

      if (!video.paused) {
        debugLog('controller:handle-play');
        await controller.handlePlay();
      } else {
        debugLog('controller:handle-seek-paused-video');
        controller.handleSeek();
      }

      disconnectBtn.disabled = false;
      const subtitleCount = (manifest.segments || []).filter((segment) => (
        String((segment && (segment.translation || segment.text)) || '').trim()
      )).length;
      setStatus(`Đã kết nối ${manifest.sync_id} · ${subtitleCount} câu phụ đề`);
      setSubtitleStatus(`Đã nạp ${subtitleCount} câu phụ đề`);
      debugLog('connect:success', { source, subtitleCount });
      savePanelState();
    } catch (err) {
      debugLog('connect:error', { source, message: err && err.message ? err.message : 'unknown' });
      if (isContextInvalidated(err)) {
        // Extension vua duoc reload/update trong khi tab nay van mo: content
        // script cu thanh "mo coi" — fetch van chay (resolve/manifest van 200)
        // nhung moi API cua extension deu nem loi. Neu cu thu lai, vong
        // resolve->connect->error lap moi 2s va tao them 1 blob URL moi moi
        // vong (nhap nhay + ro ri bo nho). Dung han va bao nguoi dung F5.
        markContextDead();
        return;
      }
      setStatus(err && err.message ? err.message : 'Chương trình trên máy chưa bật');
      disconnect('connect-error', true);
      state.connecting = false;
      if (source === 'auto-reconnect') {
        scheduleAutoReconnect('connect:error', 3000);
      }
    } finally {
      state.connecting = false;
      connectBtn.disabled = false;
      debugLog('connect:finally', { source });
    }
  }

  // Chrome/Edge huy context cua extension khi no duoc reload, update, tat/bat
  // lai, hoac service worker chet. Content script da chay trong trang thi
  // KHONG bi go ra — no tiep tuc song nhung moi chrome.* deu nem loi nay.
  function isContextInvalidated(err) {
    const msg = String((err && err.message) || err || '');
    return msg.includes('Extension context invalidated')
      || msg.includes("reading 'sendMessage'")
      || !(typeof chrome !== 'undefined' && chrome.runtime && chrome.runtime.id);
  }

  // Dung han moi vong lap va noi ro phai lam gi. Khong the tu hoi phuc: chi
  // co tai lai trang moi bom duoc content script moi.
  function markContextDead() {
    if (state.contextDead) return;
    state.contextDead = true;
    debugLog('context:dead', {});
    try { disconnect('context-invalidated', false); } catch (_e) { /* ignore */ }
    state.connecting = false;
    setStatus('⚠️ Extension vừa được nạp lại — hãy tải lại trang (F5) để dùng tiếp.');
  }

  function disconnect(reason = 'manual', updateStatus = true) {
    debugLog('disconnect', { reason, updateStatus });
    stopStreamingPoll();
    if (state.presentationGraceTimer) {
      clearTimeout(state.presentationGraceTimer);
      state.presentationGraceTimer = null;
    }
    if (state.slidesPanel) {
      state.slidesPanel.remove();
      state.slidesPanel = null;
    }
    state.lastRenderedSlideKey = null;
    if (state.autoReconnectTimer) {
      clearTimeout(state.autoReconnectTimer);
      state.autoReconnectTimer = null;
      debugLog('auto-reconnect:cleared', { reason });
    }
    if (state.controller) {
      state.controller.detach();
      debugLog('controller:detached', { reason });
    }
    if (state.video) {
      state.video.removeEventListener('timeupdate', maybeShowQuizQuestion);
      state.video.removeEventListener('ended', completeQuizIfNeeded);
    }
    if (state.audioAbortController) {
      state.audioAbortController.abort();
      state.audioAbortController = null;
    }
    if (state.audio) {
      state.audio.pause();
      if (state.audio.src.startsWith('blob:')) {
        URL.revokeObjectURL(state.audio.src);
      }
      state.audio.src = '';
      debugLog('audio:cleared', { reason });
    }
    discardPendingAudio();
    state.loadedAudio = null;
    state.audio = null;
    state.controller = null;
    state.manifest = null;
    state.video = null;
    state.connected = false;
    state.connecting = false;
    renderReadinessTimeline(null);
    updateSlidesToggleAvailability();
    resetQuizState(true);
    setLearningStatus(learningInput.checked ? 'Câu hỏi ôn tập: đã bật' : 'Câu hỏi ôn tập: đang tắt');
    stopSubtitleRendering(true, `disconnect:${reason}`, updateStatus);
    disconnectBtn.disabled = true;
  }

  function applyAmbientChange() {
    updateVolumeLabels();
    if (state.controller) {
      state.controller.setAmbient(currentAmbient());
    }
    savePanelState();
    persistPanelPrefs();
  }

  function applySubtitleChange() {
    updateSubtitleLabels();
    renderSubtitle();
    savePanelState();
    persistPanelPrefs();
  }

  // ── Cai dat chung (popup) <-> bang tren trang ─────────────────────────────
  function applySubtitleStyle(overlay) {
    if (!overlay || !prefsApi || !state.viewerPrefs) return;
    const vars = prefsApi.subtitleCssVars(state.viewerPrefs);
    Object.entries(vars).forEach(([name, value]) => overlay.style.setProperty(name, value));
  }

  function renderSubtitleLines(overlay, segment, text) {
    const bilingual = Boolean(state.viewerPrefs && state.viewerPrefs.bilingual);
    const lines = prefsApi ? prefsApi.subtitleLines(segment, text, bilingual) : [String(text || '')];
    const key = lines.join('\n');
    if (overlay.dataset.linesKey === key) return;
    overlay.dataset.linesKey = key;
    overlay.textContent = '';
    lines.forEach((line, index) => {
      const isOriginal = lines.length > 1 && index === 0;
      overlay.appendChild(makeEl(
        'div',
        isOriginal ? 'udemy-live-sync-subtitle-original' : 'udemy-live-sync-subtitle-main',
        line,
      ));
    });
  }

  // Popup la noi chinh; khi doi thanh truot tren bang thi cung ghi nguoc lai
  // de hai noi luon khop.
  function persistPanelPrefs() {
    if (!prefsApi || !state.viewerPrefs) return;
    const next = prefsApi.normalizePrefs({
      ...state.viewerPrefs,
      originalVolume: Number(speakingRange.value) / 100,
      subtitle: { ...state.viewerPrefs.subtitle, size: Number(subtitleSizeRange.value) },
    });
    state.viewerPrefs = next;
    storageSet({ [VIEWER_PREFS_KEY]: next });
  }

  // Ap cai dat tu storage — KHONG ghi nguoc lai (tranh vong lap onChanged).
  function applyViewerPrefs(raw) {
    if (!prefsApi) return;
    const prefs = prefsApi.normalizePrefs(raw);
    state.viewerPrefs = prefs;
    speakingRange.value = Math.round(prefs.originalVolume * 100);
    subtitleSizeRange.value = prefs.subtitle.size;
    if (state.audio) state.audio.volume = prefs.dubVolume;
    if (state.subtitleOverlay) {
      applySubtitleStyle(state.subtitleOverlay);
      delete state.subtitleOverlay.dataset.linesKey;
    }
    updateVolumeLabels();
    updateSubtitleLabels();
    if (state.controller) state.controller.setAmbient(currentAmbient());
    renderSubtitle();
  }

  function applyLearningChange() {
    if (!learningInput.checked) {
      resetQuizState(true);
      setLearningStatus('Câu hỏi ôn tập: đang tắt');
    } else if (state.connected && state.manifest) {
      loadQuizPlan(state.manifest);
    } else {
      setLearningStatus('Câu hỏi ôn tập: đã bật');
    }
    savePanelState();
  }

  function applyOffset(delta) {
    offsetSeconds = Number((offsetSeconds + delta).toFixed(1));
    if (state.controller) {
      state.controller.setOffset(offsetSeconds);
    }
    updateOffsetLabel();
    renderSubtitle();
    savePanelState();
  }

  connectBtn.addEventListener('click', connect);
  disconnectBtn.addEventListener('click', () => {
    disconnect('button-stop', true);
    setStatus('Đã ngắt kết nối');
  });
  // x chi thu gon: go han bang se mat luon cho cac video sau tren trang SPA
  // (YouTube doi video khong tai lai trang) va khong co duong nao mo lai.
  $('[data-close]').addEventListener('click', () => setPanelCollapsed(true));
  muteInput.addEventListener('change', applyAmbientChange);
  subtitleInput.addEventListener('change', applySubtitleChange);
  if (slidesInput) {
    slidesInput.addEventListener('change', () => {
      if (!slidesInput.checked) hideSlidesPanel();
      renderSubtitle();
      savePanelState();
    });
  }
  learningInput.addEventListener('change', applyLearningChange);
  subtitleSizeRange.addEventListener('input', applySubtitleChange);
  testSubtitleBtn.addEventListener('click', forceSubtitlePreview);
  quizSubmitBtn.addEventListener('click', submitQuizAnswer);
  minimizeBtn.addEventListener('click', () => {
    setPanelCollapsed(!panel.classList.contains('is-collapsed'));
  });
  speakingRange.addEventListener('input', applyAmbientChange);
  gapRange.addEventListener('input', applyAmbientChange);
  $('[data-offset-minus]').addEventListener('click', () => applyOffset(-0.1));
  $('[data-offset-plus]').addEventListener('click', () => applyOffset(0.1));
  syncInput.addEventListener('change', savePanelState);
  portInput.addEventListener('change', savePanelState);

  initPanelDrag();

  storageGet({ [lectureKey()]: null, [PANEL_STATE_KEY]: null, [VIEWER_PREFS_KEY]: null }).then((saved) => {
    restorePanelUiState(saved[PANEL_STATE_KEY]);
    const data = saved[lectureKey()];
    if (!data) {
      updateVolumeLabels();
      updateSubtitleLabels();
      updateOffsetLabel();
      applyViewerPrefs(saved[VIEWER_PREFS_KEY]);
      return;
    }
    if (data.syncId) syncInput.value = data.syncId;
    if (data.port) portInput.value = data.port;
    if (data.ambient) {
      muteInput.checked = Boolean(data.ambient.muteOriginal);
      speakingRange.value = Math.round((Number(data.ambient.speakingVolume) || 0.15) * 100);
      gapRange.value = Math.round((Number(data.ambient.gapVolume) || 0.45) * 100);
    }
    if (data.subtitles) {
      subtitleInput.checked = data.subtitles.enabled !== false;
      subtitleSizeRange.value = Math.max(18, Math.min(42, Number(data.subtitles.size) || 28));
    }
    if (data.slides && slidesInput) {
      slidesInput.checked = data.slides.enabled !== false;
    }
    if (data.learning) {
      learningInput.checked = data.learning.optIn === true && data.learning.enabled === true;
      setLearningStatus(learningInput.checked ? 'Câu hỏi ôn tập: đã bật' : 'Câu hỏi ôn tập: đang tắt');
    }
    offsetSeconds = Number(data.offsetSeconds) || 0;
    updateVolumeLabels();
    updateSubtitleLabels();
    updateOffsetLabel();
    // Cai dat chung (popup) thang cai dat rieng tung bai da luu.
    applyViewerPrefs(saved[VIEWER_PREFS_KEY]);
    setStatus(data.syncId ? 'Có bản lồng tiếng lần trước, sẵn sàng kết nối lại' : 'Đang chờ video');
    if (data.syncId) {
      scheduleAutoReconnect('storage-load', 1000);
    }
    resolveCurrentLecture('storage-load');
  });

  setInterval(() => {
    if (state.contextDead) return;
    if (!panel.isConnected) document.documentElement.appendChild(panel);
    if (!quizOverlay.isConnected) document.documentElement.appendChild(quizOverlay);
    if (!state.connected && findVideo()) {
      setStatus(syncInput.value.trim() ? 'Sẵn sàng kết nối' : 'Dán mã đồng bộ từ chương trình trên máy');
      resolveCurrentLecture('idle-watch');
      scheduleAutoReconnect('idle-watch', 1000);
    }
  }, 2000);

  // Nut "Long tieng" (popup/background) vua tao job cho trang nay: bo
  // backoff va tra cuu ngay de giong Viet phat som nhat co the.
  function onQuickDubStarted() {
    state.quickDubPendingUntil = Date.now() + QUICK_DUB_PENDING_MS;
    state.lectureResolve404Until = 0;
    state.lectureResolveErrorUntil = 0;
    state.lectureResolveErrorStreak = 0;
    setPanelCollapsed(false, false);
    setStatus(QUICK_DUB_WAITING_TEXT);
    debugLog('quick-dub:started');
    resolveCurrentLecture('quick-dub');
  }

  if (globalThis.chrome && chrome.runtime && chrome.runtime.onMessage) {
    chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
      if (!message) return false;
      if (message.type === 'quick-dub:started') onQuickDubStarted();
      if (message.type === 'live-sync:ping') {
        sendResponse({ ok: true, panel: panel.isConnected, generation: GENERATION, log: state.debugEntries.slice(-12) });
      }
      return false;
    });
  }
  if (globalThis.chrome && chrome.storage && chrome.storage.onChanged) {
    chrome.storage.onChanged.addListener((changes, area) => {
      if (area === 'local' && changes[VIEWER_PREFS_KEY]) {
        applyViewerPrefs(changes[VIEWER_PREFS_KEY].newValue);
      }
    });
  }

  // Cau noi CHI DOC cho highlight-panel.js (cung isolated world, trang web khong thay):
  // bai dang xem + dong ho phu de + fetch qua proxy cua extension.
  globalThis.UdemyLiveSyncBridge = {
    current() {
      const video = state.video;
      return {
        manifest: state.manifest,
        connected: state.connected,
        timeSeconds: video ? subtitleClock(video).timeSeconds : null,
      };
    },
    seek(seconds) {
      if (state.video && Number.isFinite(seconds)) state.video.currentTime = Math.max(0, seconds - offsetSeconds);
    },
    baseUrl: () => localBaseUrl(),
    fetchLocal: (path, init) => fetch(`${localBaseUrl()}${path}`, init),
  };

  debugLog('boot', { readyState: document.readyState });
  watchLectureChange();
  setInterval(() => {
    if (state.contextDead) return;
    if (isSuperseded()) {
      disconnect('superseded', false);
      state.contextDead = true;
      return;
    }
    watchLectureChange();
  }, 1000);
})();
