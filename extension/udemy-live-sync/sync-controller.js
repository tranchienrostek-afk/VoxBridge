(function initLiveSyncController(root, factory) {
  const api = factory();
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
  root.UdemyLiveSync = api;
})(typeof globalThis !== 'undefined' ? globalThis : window, function factory() {
  function mediaArea(media) {
    const width = Number(media && media.clientWidth) || 0;
    const height = Number(media && media.clientHeight) || 0;
    const clientArea = width * height;
    if (clientArea > 0) return clientArea;

    if (media && typeof media.getBoundingClientRect === 'function') {
      const rect = media.getBoundingClientRect();
      const rectWidth = Number(rect && rect.width) || 0;
      const rectHeight = Number(rect && rect.height) || 0;
      const rectArea = rectWidth * rectHeight;
      if (rectArea > 0) return rectArea;
    }

    const intrinsicWidth = Number(media && media.videoWidth) || 0;
    const intrinsicHeight = Number(media && media.videoHeight) || 0;
    return intrinsicWidth * intrinsicHeight;
  }

  // Collect <video> elements including those inside open shadow roots.
  // document.querySelectorAll('video') does NOT cross shadow boundaries, and
  // the LinkedIn Learning player renders its <video> inside a web component —
  // so on that site the plain query finds nothing and live-sync never connects.
  function collectVideos(root) {
    const found = [];
    const seen = new Set();
    const stack = [root];
    while (stack.length) {
      const current = stack.pop();
      if (!current || typeof current.querySelectorAll !== 'function') continue;
      Array.from(current.querySelectorAll('video')).forEach((video) => {
        if (!seen.has(video)) {
          seen.add(video);
          found.push(video);
        }
      });
      Array.from(current.querySelectorAll('*')).forEach((el) => {
        if (el && el.shadowRoot) stack.push(el.shadowRoot);
      });
    }
    return found;
  }

  function findPrimaryVideo(videos) {
    const usable = Array.from(videos || []).filter((video) => mediaArea(video) > 0);
    const playing = usable.filter((video) => video && !video.paused && !video.ended && video.readyState >= 2);
    const pool = playing.length ? playing : usable;
    return pool.sort((a, b) => mediaArea(b) - mediaArea(a))[0] || null;
  }

  function normalizeAmbient(ambient) {
    return {
      enabled: ambient && ambient.enabled !== undefined ? Boolean(ambient.enabled) : true,
      muteOriginal: Boolean(ambient && ambient.muteOriginal),
      fixedVolume: ambient && Number.isFinite(Number(ambient.fixedVolume))
        ? clampVolume(Number(ambient.fixedVolume))
        : null,
      speakingVolume: ambient && Number.isFinite(Number(ambient.speakingVolume))
        ? clampVolume(Number(ambient.speakingVolume))
        : 0.15,
      gapVolume: ambient && Number.isFinite(Number(ambient.gapVolume))
        ? clampVolume(Number(ambient.gapVolume))
        : 0.45,
    };
  }

  function subtitleText(segment) {
    return String(
      (segment && (
        segment.translation
        || segment.translated_text
        || segment.vi
        || segment.text
      )) || '',
    ).trim();
  }

  function findActiveSubtitleCue(segments, timeSeconds, toleranceSeconds = 0.25) {
    const t = Number(timeSeconds) || 0;
    const tolerance = Math.max(0, Number(toleranceSeconds) || 0);
    let best = null;

    (Array.isArray(segments) ? segments : []).forEach((item, index) => {
      const start = Number(item && item.start);
      const end = Number(item && item.end);
      if (!Number.isFinite(start) || !Number.isFinite(end)) return;

      const text = subtitleText(item);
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

  function findActiveSubtitle(segments, timeSeconds) {
    return findActiveSubtitleCue(segments, timeSeconds, 0).text;
  }

  // Slide/bullet đang hoạt động tại timeMs trong presentation_plan.slides.
  // Ngữ nghĩa "sticky": giữa 2 bullet cùng slide → giữ bullet trước (không
  // nháy); sang slide mới đúng tại start_ms; sau bullet/slide cuối → giữ
  // nguyên (không tắt panel trong khoảng lặng cuối video).
  function findActiveSlide(slides, timeMs) {
    const list = Array.isArray(slides) ? slides : [];
    if (!list.length) return null;
    const t = Number(timeMs) || 0;
    const first = list[0];
    if (t < Number(first && first.start_ms)) return null;
    let slideIndex = 0;
    for (let i = 0; i < list.length; i += 1) {
      const startMs = Number(list[i] && list[i].start_ms);
      if (Number.isFinite(startMs) && startMs <= t) slideIndex = i; else break;
    }
    const slide = list[slideIndex];
    const bullets = Array.isArray(slide && slide.bullets) ? slide.bullets : [];
    if (!bullets.length) return { slideIndex, bulletIndex: null };
    let bulletIndex = 0;
    for (let i = 0; i < bullets.length; i += 1) {
      const cueStart = Number(bullets[i] && bullets[i].cue_start_ms);
      if (Number.isFinite(cueStart) && cueStart <= t) bulletIndex = i; else break;
    }
    return { slideIndex, bulletIndex };
  }

  function clampVolume(value) {
    return Math.max(0, Math.min(1, Number(value) || 0));
  }

  function createSyncController(options) {
    const video = options.video;
    const audio = options.audio;
    const driftThreshold = Number.isFinite(Number(options.driftThreshold))
      ? Number(options.driftThreshold)
      : 0.3;
    const monitorMs = Number.isFinite(Number(options.monitorMs))
      ? Number(options.monitorMs)
      : 750;
    // Lệch nhỏ (driftThreshold..hardSeekThreshold) được kéo về bằng cách cho
    // audio chạy nhanh/chậm NUDGE_RATE thay vì tua: mỗi lần tua một mp3 dài là
    // một lần vấp tiếng nghe rõ ("xem cứ bị giật, nghe mp3 riêng thì không").
    // Chrome giữ cao độ khi đổi playbackRate (preservesPitch mặc định bật).
    const hardSeekThreshold = Number.isFinite(Number(options.hardSeekThreshold))
      ? Number(options.hardSeekThreshold)
      : Math.max(1.0, driftThreshold);
    const NUDGE_RATE = 0.04;
    const intervals = {
      set: options.setInterval || (typeof setInterval !== 'undefined' ? setInterval.bind(globalThis) : null),
      clear: options.clearInterval || (typeof clearInterval !== 'undefined' ? clearInterval.bind(globalThis) : null),
    };

    let offsetSeconds = Number(options.offsetSeconds) || 0;
    let segments = Array.isArray(options.segments) ? options.segments : [];
    let ambient = normalizeAmbient(options.ambient);
    let intervalId = null;
    let attached = false;
    let isTimeReady = typeof options.isTimeReady === 'function' ? options.isTimeReady : null;
    let onUnready = typeof options.onUnready === 'function' ? options.onUnready : null;
    // True only when THIS controller paused the video because the target
    // time wasn't ready yet — distinguishes "we blocked it, safe to
    // auto-resume once ready" from the viewer pausing on their own, which
    // must never be overridden.
    let autoPausedVideo = false;
    // Đang nudge tốc độ để bắt kịp; giữ hướng nudge tới khi lệch xuống dưới
    // nửa ngưỡng, tránh đổi playbackRate liên tục quanh ngưỡng.
    let nudging = false;

    function targetTime() {
      return Math.max(0, (Number(video.currentTime) || 0) + offsetSeconds);
    }

    function readyForTarget() {
      if (!isTimeReady) return true;
      return Boolean(isTimeReady(targetTime()));
    }

    function blockForUnready() {
      if (audio.pause) audio.pause();
      if (!video.paused) {
        video.pause();
        autoPausedVideo = true;
      }
      if (onUnready) onUnready(targetTime());
    }

    function setAudioToTarget() {
      audio.currentTime = targetTime();
    }

    // Hình không còn dữ liệu để chạy tiếp (đang khựng vì buffer). Dùng cả event
    // 'waiting'/'stalled' lẫn readyState để bắt cả player dùng MSE.
    function videoWaitingForData() {
      if (video.paused || video.ended) return false;
      const ready = Number(video.readyState);
      return Number.isFinite(ready) && ready > 0 && ready < 3;
    }

    function pauseAudioForBuffer() {
      if (!audio.pause) return;
      if (!audio.paused) audio.pause();
    }

    function isSpeakingAt(timeSeconds) {
      const t = Number(timeSeconds) || 0;
      return segments.some((segment) => {
        const start = Number(segment.start);
        const end = Number(segment.end);
        return Number.isFinite(start) && Number.isFinite(end) && t >= start && t <= end;
      });
    }

    function updateOriginalVolume() {
      if (ambient.muteOriginal) {
        video.muted = true;
        return;
      }
      video.muted = false;

      if (!ambient.enabled) {
        if (ambient.fixedVolume !== null) {
          video.volume = ambient.fixedVolume;
        }
        return;
      }

      video.volume = isSpeakingAt(video.currentTime)
        ? ambient.speakingVolume
        : ambient.gapVolume;
    }

    function handleRateChange() {
      audio.playbackRate = Number(video.playbackRate) || 1;
      nudging = false;
    }

    // Trong luc server con dang doc, file audio chi dai toi "bien" da doc
    // (xem TimelineAccumulator.export_to). Target vuot duration = khoang lang
    // chua co tieng: play() tren media da ended se tua ve 0 va phat lai tu dau.
    function targetBeyondAudio() {
      const duration = Number(audio.duration);
      return Number.isFinite(duration) && duration > 0 && targetTime() >= duration - 0.05;
    }

    async function ensureAudioPlaying() {
      if (video.paused || video.ended || !audio.play) return;
      if (!readyForTarget()) {
        blockForUnready();
        return;
      }
      if (targetBeyondAudio()) {
        if (audio.pause && !audio.paused) audio.pause();
        return;
      }
      try {
        await audio.play();
      } catch {
        // Browser may reject while the media element is still seeking/buffering.
        // The monitor loop and the next playing/timeupdate event will retry.
      }
    }

    async function handlePlay() {
      handleRateChange();
      if (!readyForTarget()) {
        blockForUnready();
        updateOriginalVolume();
        return;
      }
      autoPausedVideo = false;
      // 'playing' cũng bắn sau MỖI lần video tải chậm rồi chạy lại — chỉ tua
      // audio khi thật sự lệch nhiều, không tua vô điều kiện (mỗi lần tua =
      // vấp tiếng). Lệch nhỏ để correctDrift nudge tốc độ, không nghe thấy.
      if (Math.abs((Number(audio.currentTime) || 0) - targetTime()) > hardSeekThreshold) {
        setAudioToTarget();
      }
      updateOriginalVolume();
      await ensureAudioPlaying();
    }

    function handlePause() {
      nudging = false;
      if (audio.pause) {
        audio.pause();
      }
      updateOriginalVolume();
    }

    async function handleSeek() {
      handleRateChange();
      if (!readyForTarget()) {
        blockForUnready();
        updateOriginalVolume();
        return;
      }
      autoPausedVideo = false;
      setAudioToTarget();
      updateOriginalVolume();
      await ensureAudioPlaying();
    }

    async function correctDrift() {
      if (!readyForTarget()) {
        blockForUnready();
        return;
      }
      if (autoPausedVideo) {
        autoPausedVideo = false;
        if (video.play) {
          try {
            await video.play();
          } catch {
            // Browser may reject autoplay; the viewer can press play again
            // and handlePlay will re-sync at that point.
          }
        }
        // The video's own 'play'/'playing' listener (bound in attach()) will
        // fire handlePlay and resync+resume audio — nothing else to do here.
        return;
      }
      if (videoWaitingForData()) {
        // Hình đang khựng vì buffer: giữ tiếng đúng mốc, không nudge/seek.
        pauseAudioForBuffer();
        updateOriginalVolume();
        return;
      }
      const signedDrift = (Number(audio.currentTime) || 0) - targetTime();
      const drift = Math.abs(signedDrift);
      const baseRate = Number(video.playbackRate) || 1;
      if (drift > hardSeekThreshold) {
        setAudioToTarget();
        audio.playbackRate = baseRate;
        nudging = false;
      } else if (drift > driftThreshold) {
        // audio đi trước → chậm lại một chút; đi sau → nhanh lên một chút.
        audio.playbackRate = baseRate * (signedDrift > 0 ? 1 - NUDGE_RATE : 1 + NUDGE_RATE);
        nudging = true;
      } else if (nudging && drift > driftThreshold * 0.5) {
        // Giữ hướng nudge hiện tại (xem chú thích ở khai báo `nudging`).
      } else {
        audio.playbackRate = baseRate;
        nudging = false;
      }
      updateOriginalVolume();
      await ensureAudioPlaying();
    }

    function setOffset(seconds) {
      offsetSeconds = Number(seconds) || 0;
      setAudioToTarget();
      return offsetSeconds;
    }

    function adjustOffset(deltaSeconds) {
      return setOffset(offsetSeconds + (Number(deltaSeconds) || 0));
    }

    function setSegments(nextSegments) {
      segments = Array.isArray(nextSegments) ? nextSegments : [];
      updateOriginalVolume();
    }

    function setAmbient(nextAmbient) {
      ambient = normalizeAmbient({ ...ambient, ...(nextAmbient || {}) });
      updateOriginalVolume();
      return { ...ambient };
    }

    function attach() {
      if (attached || !video || !audio) return;
      video.addEventListener('play', handlePlay);
      video.addEventListener('playing', handlePlay);
      video.addEventListener('pause', handlePause);
      video.addEventListener('seeking', handleSeek);
      video.addEventListener('seeked', handleSeek);
      video.addEventListener('waiting', correctDrift);
      video.addEventListener('stalled', correctDrift);
      video.addEventListener('canplay', correctDrift);
      video.addEventListener('ratechange', handleRateChange);
      video.addEventListener('timeupdate', correctDrift);
      video.addEventListener('ended', handlePause);
      attached = true;
    }

    function detach() {
      if (!attached) return;
      video.removeEventListener('play', handlePlay);
      video.removeEventListener('playing', handlePlay);
      video.removeEventListener('pause', handlePause);
      video.removeEventListener('seeking', handleSeek);
      video.removeEventListener('seeked', handleSeek);
      video.removeEventListener('waiting', correctDrift);
      video.removeEventListener('stalled', correctDrift);
      video.removeEventListener('canplay', correctDrift);
      video.removeEventListener('ratechange', handleRateChange);
      video.removeEventListener('timeupdate', correctDrift);
      video.removeEventListener('ended', handlePause);
      attached = false;
      stopMonitoring();
    }

    function startMonitoring() {
      if (intervalId || !intervals.set) return;
      intervalId = intervals.set(correctDrift, monitorMs);
    }

    function stopMonitoring() {
      if (!intervalId || !intervals.clear) return;
      intervals.clear(intervalId);
      intervalId = null;
    }

    return {
      attach,
      detach,
      handlePlay,
      handlePause,
      handleSeek,
      handleRateChange,
      correctDrift,
      updateOriginalVolume,
      setOffset,
      adjustOffset,
      setSegments,
      setAmbient,
      startMonitoring,
      stopMonitoring,
      targetTime,
      isSpeakingAt,
    };
  }

  // Khi server con dang doc, file audio duoc xuat lai lien tuc. Thay file
  // dang phat (src moi + load()) cat tieng mot nhip — nghe "giat" neu roi
  // vao giua cau. Chi thay khi: audio dang dung, dang o khoang lang giua hai
  // cau, cau sap toi CHI co trong file moi (cho them thi video bi chan), hoac
  // da cho qua lau.
  function shouldSwapAudioNow(options) {
    const opts = options || {};
    if (opts.audioPaused) return true;
    const t = Number(opts.targetTime) || 0;
    const guardSeconds = Number.isFinite(opts.gapSeconds) ? opts.gapSeconds : 0.35;
    const needSeconds = Number.isFinite(opts.needSeconds) ? opts.needSeconds : 2;
    const maxWaitMs = Number.isFinite(opts.maxWaitMs) ? opts.maxWaitMs : 15000;
    const loadedHas = typeof opts.loadedHas === 'function' ? opts.loadedHas : () => true;
    const pendingHas = typeof opts.pendingHas === 'function' ? opts.pendingHas : () => false;
    const segments = Array.isArray(opts.segments) ? opts.segments : [];
    let speakingSoon = false;
    let neededSoon = false;
    segments.forEach((segment, index) => {
      if (!segment || segment.voiced === false) return;
      const start = Number(segment.start);
      const end = Number(segment.end);
      if (!Number.isFinite(start) || !Number.isFinite(end) || end <= t) return;
      if (start < t + guardSeconds) speakingSoon = true;
      if (start < t + needSeconds && !loadedHas(index) && pendingHas(index)) neededSoon = true;
    });
    if (neededSoon || !speakingSoon) return true;
    return (Number(opts.waitedMs) || 0) >= maxWaitMs;
  }

  return {
    createSyncController,
    shouldSwapAudioNow,
    findActiveSubtitle,
    findActiveSubtitleCue,
    findActiveSlide,
    findPrimaryVideo,
    collectVideos,
  };
});
