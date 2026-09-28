// Cai dat nguoi xem dung chung cho popup va bang Live Sync tren trang
// (chrome.storage.local, key PREFS_KEY). UMD de node --test require() duoc.
(function initViewerPrefs(root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  } else {
    root.UdemyViewerPrefs = api;
  }
})(typeof self !== 'undefined' ? self : globalThis, () => {
  const PREFS_KEY = 'quickDub:prefs';

  const FONTS = {
    inter: 'Inter, ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif',
    arial: 'Arial, Helvetica, sans-serif',
    serif: 'Georgia, "Times New Roman", serif',
    rounded: '"Segoe UI Rounded", "Nunito", "Quicksand", ui-rounded, sans-serif',
  };
  const WEIGHTS = { light: 400, medium: 600, bold: 800 };

  const DEFAULT_PREFS = Object.freeze({
    voiceGender: 'female',
    dubVolume: 1,
    originalVolume: 0.15,
    bilingual: true,
    subtitle: Object.freeze({
      size: 28,
      color: '#ffffff',
      bgOpacity: 0.68,
      font: 'inter',
      weight: 'bold',
    }),
  });

  function clamp(value, min, max, fallback) {
    const n = Number(value);
    if (!Number.isFinite(n)) return fallback;
    return Math.max(min, Math.min(max, n));
  }

  function pick(value, allowed, fallback) {
    return Object.prototype.hasOwnProperty.call(allowed, value) ? value : fallback;
  }

  function normalizeColor(value, fallback) {
    return /^#[0-9a-f]{6}$/i.test(String(value || '')) ? String(value).toLowerCase() : fallback;
  }

  // Luon tra ve object moi, day du truong, gia tri hop le — du dau vao la
  // null, ban cu thieu truong hay bi sua tay trong storage.
  function normalizePrefs(raw) {
    const src = raw && typeof raw === 'object' ? raw : {};
    const sub = src.subtitle && typeof src.subtitle === 'object' ? src.subtitle : {};
    const d = DEFAULT_PREFS;
    return {
      voiceGender: src.voiceGender === 'male' ? 'male' : 'female',
      dubVolume: clamp(src.dubVolume, 0, 1, d.dubVolume),
      originalVolume: clamp(src.originalVolume, 0, 1, d.originalVolume),
      bilingual: src.bilingual === undefined ? d.bilingual : Boolean(src.bilingual),
      subtitle: {
        size: Math.round(clamp(sub.size, 18, 42, d.subtitle.size)),
        color: normalizeColor(sub.color, d.subtitle.color),
        bgOpacity: clamp(sub.bgOpacity, 0, 1, d.subtitle.bgOpacity),
        font: pick(sub.font, FONTS, d.subtitle.font),
        weight: pick(sub.weight, WEIGHTS, d.subtitle.weight),
      },
    };
  }

  function withSubtitleDefaults(prefs) {
    return { ...normalizePrefs(prefs), subtitle: { ...DEFAULT_PREFS.subtitle } };
  }

  // Bien CSS cho lop phu de (panel.css doc bang var(--lsv-*)); dung bien vi
  // stylesheet dat !important nen inline style thuong khong de len duoc.
  function subtitleCssVars(prefs) {
    const sub = normalizePrefs(prefs).subtitle;
    return {
      '--lsv-color': sub.color,
      '--lsv-bg': `rgba(0, 0, 0, ${sub.bgOpacity})`,
      '--lsv-font': FONTS[sub.font],
      '--lsv-weight': String(WEIGHTS[sub.weight]),
    };
  }

  // Dong phu de: [dong goc (neu song ngu va khac ban dich), dong tieng Viet].
  function subtitleLines(segment, cueText, bilingual) {
    const main = String(cueText || '').trim();
    if (!main) return [];
    const original = String((segment && segment.text) || '').trim();
    if (!bilingual || !original || original === main) return [main];
    return [original, main];
  }

  return {
    PREFS_KEY,
    FONTS,
    WEIGHTS,
    DEFAULT_PREFS,
    normalizePrefs,
    withSubtitleDefaults,
    subtitleCssVars,
    subtitleLines,
  };
});
