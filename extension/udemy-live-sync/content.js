(function initUdemyLiveSyncCompanion() {
  const api = globalThis.UdemyLiveSync;
  if (!api || document.getElementById('udemy-live-sync-panel')) return;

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
    lastRenderLogAt: 0,
    lastAudioTimeLogAt: 0,
    autoReconnectTimer: null,
    connecting: false,
    resolvingLecture: false,
    lastLectureUrl: '',
    lectureResolve404Until: 0,
    streamingPollTimer: null,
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
  };

  function lectureKey() {
    if (location.hostname.endsWith('youtube.com')) {
      const videoId = new URLSearchParams(location.search).get('v');
      return `udemy-live-sync:${location.hostname}:${videoId || location.pathname}`;
    }
    const match = location.pathname.match(/\/lecture\/(\d+)/);
    return `udemy-live-sync:${location.hostname}:${match ? match[1] : location.pathname}`;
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
      <div class="udemy-live-sync-title">Live Sync VI 0.1.9</div>
      <div class="udemy-live-sync-window-controls">
        <button type="button" class="udemy-live-sync-button secondary icon" data-minimize title="Thu nho">-</button>
        <button type="button" class="udemy-live-sync-button secondary icon" data-close title="Dong">x</button>
      </div>
    </div>
    <div data-panel-body>
      <div class="udemy-live-sync-status" data-status>Waiting for video</div>
      <div class="udemy-live-sync-readiness" data-readiness hidden>
        <div class="udemy-live-sync-readiness-head">
          <span class="udemy-live-sync-label">Segments</span>
          <span class="udemy-live-sync-small" data-readiness-summary>0 ready</span>
        </div>
        <div class="udemy-live-sync-readiness-bar" data-readiness-bar aria-label="Segment readiness timeline"></div>
        <div class="udemy-live-sync-readiness-legend">
          <span><i class="state-ready"></i>San sang</span>
          <span><i class="state-processing"></i>Dang xu ly</span>
          <span><i class="state-pending"></i>Chua xu ly</span>
        </div>
      </div>
      <div class="udemy-live-sync-row two">
        <div>
          <div class="udemy-live-sync-label">Sync ID</div>
          <input class="udemy-live-sync-input" data-sync-id placeholder="ud_55907463_..." autocomplete="off">
        </div>
        <div>
          <div class="udemy-live-sync-label">Port</div>
          <input class="udemy-live-sync-input" data-port value="8899" inputmode="numeric">
        </div>
      </div>
      <div class="udemy-live-sync-actions">
        <button type="button" class="udemy-live-sync-button" data-connect>Connect</button>
        <button type="button" class="udemy-live-sync-button secondary" data-disconnect disabled>Stop</button>
      </div>
      <label class="udemy-live-sync-inline">
        <input type="checkbox" data-mute-original>
        Mute original
      </label>
      <label class="udemy-live-sync-inline">
        <input type="checkbox" data-show-subtitles checked>
        Show VI subtitles
      </label>
      <label class="udemy-live-sync-inline">
        <input type="checkbox" data-learning-enabled checked>
        Learning quiz
      </label>
      <div class="udemy-live-sync-status learning" data-learning-status>Learning idle</div>
      <div class="udemy-live-sync-row">
        <div class="udemy-live-sync-label">Subtitle size: <span data-subtitle-size-label>28px</span></div>
        <input class="udemy-live-sync-range" data-subtitle-size type="range" min="18" max="42" step="1" value="28">
      </div>
      <div class="udemy-live-sync-actions">
        <button type="button" class="udemy-live-sync-button secondary" data-test-subtitle>Test subtitle</button>
      </div>
      <div class="udemy-live-sync-status subtitle" data-subtitle-status>Subtitles idle</div>
      <div class="udemy-live-sync-debug">
        <div class="udemy-live-sync-label">Debug log</div>
        <pre data-debug-log>Waiting for events...</pre>
      </div>
      <div class="udemy-live-sync-row">
        <div class="udemy-live-sync-label">Original volume while Vietnamese speaks: <span data-speaking-label>15%</span></div>
        <input class="udemy-live-sync-range" data-speaking-volume type="range" min="0" max="60" step="1" value="15">
      </div>
      <div class="udemy-live-sync-row">
        <div class="udemy-live-sync-label">Original volume during gaps: <span data-gap-label>45%</span></div>
        <input class="udemy-live-sync-range" data-gap-volume type="range" min="0" max="100" step="1" value="45">
      </div>
      <div class="udemy-live-sync-row">
        <div class="udemy-live-sync-label">Offset</div>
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
      <div class="udemy-live-sync-quiz-kicker" data-quiz-meta>Learning check</div>
      <h2 data-quiz-prompt>Question</h2>
      <form data-quiz-form></form>
      <div class="udemy-live-sync-quiz-feedback" data-quiz-feedback hidden></div>
      <div class="udemy-live-sync-quiz-actions">
        <button type="button" class="udemy-live-sync-quiz-submit" data-quiz-submit>Submit answer</button>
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

  function debugLog(event, details = {}) {
    const snapshot = stateSnapshot(details);
    const time = new Date().toLocaleTimeString('en-US', { hour12: false });
    const line = `${time} #${++state.debugSeq} ${event} ${JSON.stringify(snapshot)}`;
    state.debugEntries.push(line);
    if (state.debugEntries.length > 80) {
      state.debugEntries.shift();
    }
    if (debugLogEl) {
      debugLogEl.textContent = state.debugEntries.join('\n');
      debugLogEl.scrollTop = debugLogEl.scrollHeight;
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
      minimizeBtn.textContent = next ? '+' : '-';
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

  function currentLectureUrl() {
    if (location.hostname.endsWith('youtube.com')) {
      const videoId = new URLSearchParams(location.search).get('v');
      if (location.pathname !== '/watch' || !videoId) return '';
      return `${location.origin}${location.pathname}?v=${encodeURIComponent(videoId)}`;
    }
    if (!/\/lecture\/\d+/.test(location.pathname)) return '';
    return `${location.origin}${location.pathname}`;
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
      readinessSummaryEl.textContent = '0 ready';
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
    readinessSummaryEl.textContent = `San sang ${counts.ready}/${segments.length} - Dang xu ly ${counts.processing} - Chua ${counts.pending}`;
    readinessEl.hidden = false;
  }

  function isTimeReady(timeSeconds) {
    const manifest = state.manifest;
    if (!manifest || !Array.isArray(manifest.segments)) return true;
    // A fully-streamed (or pre-existing, pre-progressive-delivery) manifest
    // has already-complete audio for its entire duration even though older
    // segments never got a `ready` key written at all — never gate on a
    // per-segment flag that a complete manifest may simply not have.
    if (isFullyStreamed(manifest)) return true;
    const t = Number(timeSeconds) || 0;
    for (const segment of manifest.segments) {
      const start = Number(segment && segment.start);
      const end = Number(segment && segment.end);
      if (!Number.isFinite(start) || !Number.isFinite(end)) continue;
      if (t >= start && t < end) {
        return Boolean(segment.ready);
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

  function reloadAudioSource() {
    if (!state.audio || !state.manifest) return;
    // Only responsible for swapping in the freshly re-exported audio file
    // without losing the current listening position — NOT for deciding
    // whether to (re)start playback. That decision belongs entirely to the
    // controller's own correctDrift() tick, which knows whether IT paused
    // the video for readiness (vs. the viewer pausing it themselves) and
    // re-evaluates on a fixed interval regardless of video events.
    const baseUrl = localBaseUrl();
    const resumeAt = Number(state.audio.currentTime) || 0;
    state.audio.src = `${audioUrlFromManifest(baseUrl, state.manifest)}?_=${Date.now()}`;
    state.audio.load();
    state.audio.currentTime = resumeAt;
    debugLog('audio:reloaded', { resumeAt });
  }

  function onPlaybackUnready(timeSeconds) {
    if (!state.unreadyNoticeShown) {
      state.unreadyNoticeShown = true;
      setSubtitleStatus('Dang xu ly doan nay, video se tu chay tiep khi xong...');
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
      remember: 'Remember',
      understand: 'Understand',
      apply: 'Apply',
      analyze: 'Analyze',
      evaluate: 'Evaluate',
      create: 'Create',
    };
    return labels[level] || level || 'Bloom';
  }

  async function loadQuizPlan(manifest = state.manifest) {
    if (!learningInput.checked || !manifest || !manifest.sync_id) {
      setLearningStatus('Learning off');
      resetQuizState(true);
      return null;
    }
    if (state.quizLoading) return state.quizPlan;
    state.quizLoading = true;
    setLearningStatus('Dang tao bai tap...');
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
      setLearningStatus(`Learning ready - ${count} cau hoi`);
      debugLog('quiz:plan-loaded', { count });
      return plan;
    } catch (err) {
      setLearningStatus('Learning quiz unavailable');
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
    quizSubmitBtn.textContent = 'Submit answer';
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
    setLearningStatus(`Dang hoi: ${bloomLabel(question.bloom)}`);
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
      quizFeedbackEl.textContent = 'Hay tra loi truoc khi tiep tuc.';
      return;
    }

    quizSubmitBtn.disabled = true;
    quizSubmitBtn.textContent = 'Dang cham...';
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
      quizFeedbackEl.textContent = result.feedback || (result.correct ? 'Dung.' : 'Chua dung.');

      // Disable inputs
      quizFormEl.querySelectorAll('input, textarea').forEach((el) => {
        el.disabled = true;
      });

      quizSubmitBtn.disabled = false;
      quizSubmitBtn.textContent = result.correct ? 'Tiep tuc' : 'Xem lai';
      state.quizAwaitingContinue = true;

      setLearningStatus(result.correct ? 'Dung - tiep tuc' : 'Chua dung - xem lai');
    } catch (err) {
      quizSubmitBtn.disabled = false;
      quizSubmitBtn.textContent = 'Submit answer';
      quizFeedbackEl.hidden = false;
      quizFeedbackEl.textContent = 'Khong gui duoc cau tra loi. Thu lai sau.';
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
      setLearningStatus(`Score ${summary.percent}% (${summary.score}/${summary.max_score})`);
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

  function startStreamingPoll() {
    stopStreamingPoll();
    state.streamingPollTimer = setInterval(async () => {
      if (!state.connected || !state.manifest || !state.manifest.sync_id) {
        stopStreamingPoll();
        return;
      }
      try {
        const baseUrl = localBaseUrl();
        const response = await fetch(
          `${baseUrl}/api/live-sync/${encodeURIComponent(state.manifest.sync_id)}/manifest`,
        );
        if (!response.ok) return;
        const fresh = await response.json();
        const priorReady = Number(state.manifest.segments_ready) || 0;
        const nextReady = Number(fresh.segments_ready) || 0;
        state.manifest = fresh;
        renderReadinessTimeline(fresh);
        if (state.controller) {
          state.controller.setSegments(fresh.segments || []);
        }
        if (nextReady > priorReady) {
          reloadAudioSource();
          if (state.unreadyNoticeShown && state.video && isTimeReady(state.video.currentTime + offsetSeconds)) {
            state.unreadyNoticeShown = false;
            setSubtitleStatus('');
          }
        }
        if (isFullyStreamed(fresh)) {
          stopStreamingPoll();
        }
      } catch (err) {
        debugLog('streaming-poll:error', { message: err && err.message ? err.message : 'unknown' });
      }
    }, 8000);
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

    state.resolvingLecture = true;
    debugLog('resolver:start', { reason, lectureUrl });
    try {
      const baseUrl = localBaseUrl();
      const response = await fetch(`${baseUrl}/api/live-sync/resolve?url=${encodeURIComponent(currentLectureUrl())}`);
      debugLog('resolver:response', { reason, ok: response.ok, status: response.status });
      if (response.status === 404) {
        syncInput.value = '';
        disconnect('resolve-missing', false);
        state.lectureResolve404Until = Date.now() + 60000;
        debugLog('resolver:404-backoff', { reason, retryAfterMs: 60000 });
        setStatus('Chua co ban dich audio/sub cho video nay');
        setSubtitleStatus('Chua co ban dich audio/sub cho video nay');
        return;
      }
      if (!response.ok) {
        throw new Error(`Resolve failed: ${response.status}`);
      }

      const manifest = await response.json();
      if (!manifest || !manifest.sync_id) {
        throw new Error('Resolve response missing sync_id');
      }
      syncInput.value = manifest.sync_id;
      debugLog('resolver:found', {
        reason,
        syncId: manifest.sync_id,
        segmentCount: Array.isArray(manifest.segments) ? manifest.segments.length : 0,
      });
      await connect({ source: 'resolver' });
    } catch (err) {
      debugLog('resolver:error', { reason, message: err && err.message ? err.message : 'unknown' });
      setStatus('Khong tra cuu duoc live sync cho video nay');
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
    debugLog('lecture:changed', { previousLectureUrl, lectureUrl });
    if (previousLectureUrl) {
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
        debugLog('render:waiting-video', { clockSource: clock.source });
        setSubtitleStatus('Subtitles waiting for video');
        return;
      }
      if (!state.manifest && !previewActive) {
        if (state.subtitleOverlay) state.subtitleOverlay.hidden = true;
        debugLog('render:waiting-manifest', { clockSource: clock.source });
        scheduleAutoReconnect('render:waiting-manifest');
        setSubtitleStatus('Subtitles waiting for manifest');
        return;
      }
      if ((!subtitlesEnabled || state.quizActiveQuestion) && !previewActive) {
        if (state.subtitleOverlay) state.subtitleOverlay.hidden = true;
        debugLog('render:subtitles-off');
        setSubtitleStatus(state.quizActiveQuestion ? 'Subtitles hidden during quiz' : 'Subtitles off');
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
            ? `No subtitle at ${subtitleTime.toFixed(1)}s / ${segments.length}`
            : 'No subtitles in manifest',
        );
        return;
      }

      overlay.textContent = activeText;
      overlay.hidden = false;
      positionSubtitleOverlay(overlay, video);
      debugLog('render:cue', {
        cueIndex: cue.index,
        clockSource: clock.source,
        subtitleTime: roundTime(subtitleTime),
      });
      setSubtitleStatus(
        previewActive
          ? 'Subtitle preview visible'
          : `Sub #${cue.index + 1}/${segments.length} at ${subtitleTime.toFixed(1)}s via ${clock.source}`,
      );
    } catch (err) {
      if (state.subtitleOverlay) state.subtitleOverlay.hidden = true;
      debugLog('render:error', { message: err && err.message ? err.message : 'unknown' });
      setSubtitleStatus('Subtitle render error');
      setStatus(`Subtitle error: ${err && err.message ? err.message : 'unknown'}`);
      return;
    }
  }

  function forceSubtitlePreview() {
    debugLog('subtitle-test:start');
    const video = state.video || findVideo();
    if (!video) {
      debugLog('subtitle-test:no-video');
      setStatus('Subtitle test: waiting for video');
      return;
    }
    state.video = video;
    subtitleInput.checked = true;
    state.subtitlePreviewText = 'Subtitle test - neu thay dong nay, overlay da hoat dong.';
    state.subtitlePreviewUntil = Date.now() + 3000;
    updateSubtitleLabels();
    renderSubtitle();
    setSubtitleStatus('Subtitle preview visible');
    setStatus('Subtitle test: showing for 3 seconds');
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
      setSubtitleStatus('Subtitles stopped');
    }
  }

  function findVideo() {
    return api.findPrimaryVideo(document.querySelectorAll('video'));
  }

  function audioUrlFromManifest(baseUrl, manifest) {
    const audioUrl = manifest.audio_url || `/api/live-sync/${manifest.sync_id}/audio`;
    if (/^https?:\/\//i.test(audioUrl)) return audioUrl;
    return `${baseUrl}${audioUrl}`;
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
        learning: { enabled: learningInput.checked },
      },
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
      setStatus('Enter a valid sync ID from the local app');
      return;
    }

    const video = findVideo();
    if (!video) {
      debugLog('connect:no-video', { source });
      setStatus('Waiting for video');
      if (source === 'auto-reconnect') {
        scheduleAutoReconnect('connect:no-video', 1500);
      }
      return;
    }

    disconnect('connect-reset', false);
    state.connecting = true;
    connectBtn.disabled = true;
    setStatus('Connecting to local app...');

    try {
      const baseUrl = localBaseUrl();
      debugLog('manifest:fetch', { baseUrl, syncId, source });
      const response = await fetch(`${baseUrl}/api/live-sync/${encodeURIComponent(syncId)}/manifest`);
      debugLog('manifest:response', { ok: response.ok, status: response.status, source });
      if (!response.ok) {
        throw new Error(response.status === 404 ? 'Live sync job not found' : 'Local app returned an error');
      }
      const manifest = await response.json();
      const audio = new Audio(audioUrlFromManifest(baseUrl, manifest));
      audio.preload = 'auto';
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
      state.video = video;
      state.connected = true;
      state.unreadyNoticeShown = false;
      renderReadinessTimeline(manifest);
      bindAudioSubtitleEvents(audio);
      startSubtitleRendering('connect');
      resetQuizState(true);
      video.addEventListener('timeupdate', maybeShowQuizQuestion);
      video.addEventListener('ended', completeQuizIfNeeded);
      loadQuizPlan(manifest);

      if (!isFullyStreamed(manifest)) {
        startStreamingPoll();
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
      setStatus(`Connected: ${manifest.sync_id} - subtitles ${subtitleCount}`);
      setSubtitleStatus(`Loaded ${subtitleCount} subtitles`);
      debugLog('connect:success', { source, subtitleCount });
      savePanelState();
    } catch (err) {
      debugLog('connect:error', { source, message: err && err.message ? err.message : 'unknown' });
      setStatus(err && err.message ? err.message : 'Local app offline');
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

  function disconnect(reason = 'manual', updateStatus = true) {
    debugLog('disconnect', { reason, updateStatus });
    stopStreamingPoll();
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
      state.audio.src = '';
      debugLog('audio:cleared', { reason });
    }
    state.audio = null;
    state.controller = null;
    state.manifest = null;
    state.video = null;
    state.connected = false;
    state.connecting = false;
    renderReadinessTimeline(null);
    resetQuizState(true);
    setLearningStatus(learningInput.checked ? 'Learning idle' : 'Learning off');
    stopSubtitleRendering(true, `disconnect:${reason}`, updateStatus);
    disconnectBtn.disabled = true;
  }

  function applyAmbientChange() {
    updateVolumeLabels();
    if (state.controller) {
      state.controller.setAmbient(currentAmbient());
    }
    savePanelState();
  }

  function applySubtitleChange() {
    updateSubtitleLabels();
    renderSubtitle();
    savePanelState();
  }

  function applyLearningChange() {
    if (!learningInput.checked) {
      resetQuizState(true);
      setLearningStatus('Learning off');
    } else if (state.connected && state.manifest) {
      loadQuizPlan(state.manifest);
    } else {
      setLearningStatus('Learning idle');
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
    setStatus('Disconnected');
  });
  $('[data-close]').addEventListener('click', () => {
    disconnect('panel-close', true);
    quizOverlay.remove();
    panel.remove();
  });
  muteInput.addEventListener('change', applyAmbientChange);
  subtitleInput.addEventListener('change', applySubtitleChange);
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

  storageGet({ [lectureKey()]: null, [PANEL_STATE_KEY]: null }).then((saved) => {
    restorePanelUiState(saved[PANEL_STATE_KEY]);
    const data = saved[lectureKey()];
    if (!data) {
      updateVolumeLabels();
      updateSubtitleLabels();
      updateOffsetLabel();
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
    if (data.learning) {
      learningInput.checked = data.learning.enabled !== false;
      setLearningStatus(learningInput.checked ? 'Learning idle' : 'Learning off');
    }
    offsetSeconds = Number(data.offsetSeconds) || 0;
    updateVolumeLabels();
    updateSubtitleLabels();
    updateOffsetLabel();
    setStatus(data.syncId ? 'Previous narration ready to reconnect' : 'Waiting for video');
    if (data.syncId) {
      scheduleAutoReconnect('storage-load', 1000);
    }
    resolveCurrentLecture('storage-load');
  });

  setInterval(() => {
    if (!state.connected && findVideo()) {
      setStatus(syncInput.value.trim() ? 'Ready to connect' : 'Paste sync ID from local app');
      resolveCurrentLecture('idle-watch');
      scheduleAutoReconnect('idle-watch', 1000);
    }
  }, 2000);

  watchLectureChange();
  setInterval(watchLectureChange, 1000);
})();
