(function initUdemyLiveSyncCompanion() {
  const api = globalThis.UdemyLiveSync;
  if (!api || document.getElementById('udemy-live-sync-panel')) return;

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
  };

  function lectureKey() {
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
    <div class="udemy-live-sync-header">
      <div class="udemy-live-sync-title">Live Sync VI 0.1.7</div>
      <button type="button" class="udemy-live-sync-button secondary" data-close style="flex:0 0 34px;">x</button>
    </div>
    <div class="udemy-live-sync-status" data-status>Waiting for Udemy video</div>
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
  `;
  document.documentElement.appendChild(panel);

  const $ = (selector) => panel.querySelector(selector);
  const statusEl = $('[data-status]');
  const syncInput = $('[data-sync-id]');
  const portInput = $('[data-port]');
  const connectBtn = $('[data-connect]');
  const disconnectBtn = $('[data-disconnect]');
  const muteInput = $('[data-mute-original]');
  const subtitleInput = $('[data-show-subtitles]');
  const subtitleSizeRange = $('[data-subtitle-size]');
  const subtitleSizeLabel = $('[data-subtitle-size-label]');
  const testSubtitleBtn = $('[data-test-subtitle]');
  const subtitleStatusEl = $('[data-subtitle-status]');
  const debugLogEl = $('[data-debug-log]');
  const speakingRange = $('[data-speaking-volume]');
  const gapRange = $('[data-gap-volume]');
  const speakingLabel = $('[data-speaking-label]');
  const gapLabel = $('[data-gap-label]');
  const offsetLabel = $('[data-offset-label]');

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

  function localBaseUrl() {
    const port = String(portInput.value || '8899').replace(/[^\d]/g, '') || '8899';
    portInput.value = port;
    return `http://127.0.0.1:${port}`;
  }

  function currentLectureUrl() {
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

    state.resolvingLecture = true;
    debugLog('resolver:start', { reason, lectureUrl });
    try {
      const baseUrl = localBaseUrl();
      const response = await fetch(`${baseUrl}/api/live-sync/resolve?url=${encodeURIComponent(currentLectureUrl())}`);
      debugLog('resolver:response', { reason, ok: response.ok, status: response.status });
      if (response.status === 404) {
        syncInput.value = '';
        disconnect('resolve-missing', false);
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
      if (!subtitlesEnabled && !previewActive) {
        if (state.subtitleOverlay) state.subtitleOverlay.hidden = true;
        debugLog('render:subtitles-off');
        setSubtitleStatus('Subtitles off');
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
      setStatus('Subtitle test: waiting for Udemy video');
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
      setStatus('Waiting for Udemy video');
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
      });
      controller.attach();
      controller.startMonitoring();
      debugLog('controller:attached');

      state.audio = audio;
      state.controller = controller;
      state.manifest = manifest;
      state.video = video;
      state.connected = true;
      bindAudioSubtitleEvents(audio);
      startSubtitleRendering('connect');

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
    if (state.autoReconnectTimer) {
      clearTimeout(state.autoReconnectTimer);
      state.autoReconnectTimer = null;
      debugLog('auto-reconnect:cleared', { reason });
    }
    if (state.controller) {
      state.controller.detach();
      debugLog('controller:detached', { reason });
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
    panel.remove();
  });
  muteInput.addEventListener('change', applyAmbientChange);
  subtitleInput.addEventListener('change', applySubtitleChange);
  subtitleSizeRange.addEventListener('input', applySubtitleChange);
  testSubtitleBtn.addEventListener('click', forceSubtitlePreview);
  speakingRange.addEventListener('input', applyAmbientChange);
  gapRange.addEventListener('input', applyAmbientChange);
  $('[data-offset-minus]').addEventListener('click', () => applyOffset(-0.1));
  $('[data-offset-plus]').addEventListener('click', () => applyOffset(0.1));
  syncInput.addEventListener('change', savePanelState);
  portInput.addEventListener('change', savePanelState);

  storageGet({ [lectureKey()]: null }).then((saved) => {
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
    offsetSeconds = Number(data.offsetSeconds) || 0;
    updateVolumeLabels();
    updateSubtitleLabels();
    updateOffsetLabel();
    setStatus(data.syncId ? 'Previous narration ready to reconnect' : 'Waiting for Udemy video');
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
