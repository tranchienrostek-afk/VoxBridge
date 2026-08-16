/**
 * Udemy Video Dubber frontend logic.
 * Handles cookies, form submission, SSE streaming, translation panel, and UI states.
 */

const $ = (id) => document.getElementById(id);

const formCard = $('formCard');
const progressCard = $('progressCard');
const resultCard = $('resultCard');
const errorCard = $('errorCard');

const dubForm = $('dubForm');
const urlInput = $('urlInput');
const cookiesInput = $('cookiesInput');
const fileUploadArea = $('fileUploadArea');
const fileText = $('fileText');
const submitBtn = $('submitBtn');
const autoTranslateCheck = $('autoTranslateCheck');
const ttsEngineSelect = $('ttsEngineSelect');
const emphasisRange = $('emphasisRange');
const emphasisLabel = $('emphasisLabel');
const cloneVoiceCheck = $('cloneVoiceCheck');
const voiceSelect = $('voiceSelect');
const ttsWorkersSelect = $('ttsWorkersSelect');
const ttsWorkersHint = $('ttsWorkersHint');
const onnxThreadsSelect = $('onnxThreadsSelect');
const onnxThreadsHint = $('onnxThreadsHint');
const contentModeSelect = $('contentModeSelect');
const aiAutoCheck = $('aiAutoCheck');
const manualControls = $('manualControls');
const srtDownloadLink = $('srtDownloadLink');
const liveSyncRebuildGroup = $('liveSyncRebuildGroup');
const forceRebuildLiveSyncCheck = $('forceRebuildLiveSyncCheck');

const urlSourceGroup = $('urlSourceGroup');
const localVideoGroup = $('localVideoGroup');
const localVideoInput = $('localVideoInput');
const localVideoUploadArea = $('localVideoUploadArea');
const localVideoFileText = $('localVideoFileText');
const sourceModeUrlRadio = $('sourceModeUrlRadio');
const sourceModeLocalRadio = $('sourceModeLocalRadio');
const liveSyncOutputOption = document.querySelector('input[name="output_mode"][value="live_sync"]');

const cookiePanel = $('cookiePanel');
const cookieCheckBtn = $('cookieCheckBtn');
const cookieLaunchBtn = $('cookieLaunchBtn');
const cookieExportBtn = $('cookieExportBtn');
const cookieStatus = $('cookieStatus');

const udemyCookieHeader = $('udemyCookieHeader');
const instagramCookieHeader = $('instagramCookieHeader');
const instagramCookieCheckBtn = $('instagramCookieCheckBtn');
const instagramCookieLaunchBtn = $('instagramCookieLaunchBtn');
const instagramCookieExportBtn = $('instagramCookieExportBtn');
const linkedinCookieHeader = $('linkedinCookieHeader');
const linkedinCookieCheckBtn = $('linkedinCookieCheckBtn');
const linkedinCookieLaunchBtn = $('linkedinCookieLaunchBtn');
const linkedinCookieExportBtn = $('linkedinCookieExportBtn');

const progressFill = $('progressFill');
const progressPercent = $('progressPercent');
const progressMessage = $('progressMessage');
const elapsedTime = $('elapsedTime');
const etaTime = $('etaTime');
const terminalBody = $('terminalBody');

// Translation panel elements
const translationPanel = $('translationPanel');
const transcriptDisplay = $('transcriptDisplay');
const copyTranscriptBtn = $('copyTranscriptBtn');
const translationTextarea = $('translationTextarea');
const submitTranslationBtn = $('submitTranslationBtn');
const importQuizTranslationBtn = $('importQuizTranslationBtn');
const importQuizTranslationInput = $('importQuizTranslationInput');
const importQuizTranslationStatus = $('importQuizTranslationStatus');

// Subtitle choice panel elements (shown when auto subtitle download fails)
const subtitleChoicePanel = $('subtitleChoicePanel');
const subtitleChoiceDownloadBtn = $('subtitleChoiceDownloadBtn');
const subtitleChoicePickBtn = $('subtitleChoicePickBtn');
const subtitleChoiceFileInput = $('subtitleChoiceFileInput');
const subtitleChoiceFileStatus = $('subtitleChoiceFileStatus');
const subtitleChoiceImportBtn = $('subtitleChoiceImportBtn');

const videoPlayer = $('videoPlayer');
const videoSource = $('videoSource');
const downloadLink = $('downloadLink');
const presentationPlayer = $('presentationPlayer');
const presentationSource = $('presentationSource');
const togglePresentationBtn = $('togglePresentationBtn');
const exportCombinedBtn = $('exportCombinedBtn');
const combinedDownloadLink = $('combinedDownloadLink');
const createPresentationCheck = $('createPresentationCheck');
const presentationLiveSyncHint = $('presentationLiveSyncHint');
const liveSyncResult = $('liveSyncResult');
const liveSyncIdText = $('liveSyncIdText');
const liveSyncAudioPreview = $('liveSyncAudioPreview');
const liveSyncManifestLink = $('liveSyncManifestLink');
const liveSyncUdemyLink = $('liveSyncUdemyLink');
const copyLiveSyncIdBtn = $('copyLiveSyncIdBtn');
const courseBatchGroup = $('courseBatchGroup');
const processWholeCourseCheck = $('processWholeCourseCheck');
const coursesCard = $('coursesCard');
const coursesTableBody = $('coursesTableBody');
const refreshCoursesBtn = $('refreshCoursesBtn');
const courseDetailPanel = $('courseDetailPanel');
const courseDetailTitle = $('courseDetailTitle');
const courseDetailCurrentStep = $('courseDetailCurrentStep');
const courseDetailTableBody = $('courseDetailTableBody');
const resumeCourseBtn = $('resumeCourseBtn');
const courseResumeStatus = $('courseResumeStatus');
const recentJobsTableBody = $('recentJobsTableBody');
const refreshRecentJobsBtn = $('refreshRecentJobsBtn');
const learningScoresTableBody = $('learningScoresTableBody');
const refreshLearningScoresBtn = $('refreshLearningScoresBtn');
const newJobBtn = $('newJobBtn');
const retryBtn = $('retryBtn');
const cancelJobBtn = $('cancelJobBtn');
const errorMessage = $('errorMessage');

const STAGES = ['downloading', 'transcribing', 'awaiting_translation', 'translating', 'analyzing_characters', 'casting_voices', 'awaiting_cast_review', 'dubbing', 'merging', 'rendering_subtitles', 'rendering_presentation', 'done'];

let gVoices = [];
let outputModeTouched = false;
let selectedCourseId = null;
let presentationSync = null;
let currentPresentationJobId = null;
let combinedPollTimer = null;

const ACTIVE_JOB_STORAGE_KEY = 'udemy-dubber:active-job';

function saveActiveJob(jobId) {
    try {
        localStorage.setItem(ACTIVE_JOB_STORAGE_KEY, JSON.stringify({ jobId, savedAt: Date.now() }));
    } catch (err) {
        console.warn('Khong luu duoc active job vao localStorage', err);
    }
}

function clearActiveJob() {
    try {
        localStorage.removeItem(ACTIVE_JOB_STORAGE_KEY);
    } catch (err) {
        console.warn('Khong xoa duoc active job trong localStorage', err);
    }
}

function loadActiveJobId() {
    try {
        const raw = localStorage.getItem(ACTIVE_JOB_STORAGE_KEY);
        if (!raw) return null;
        const parsed = JSON.parse(raw);
        return parsed && parsed.jobId ? parsed.jobId : null;
    } catch (err) {
        return null;
    }
}

const COURSE_POLL_MS = 5000;

// Slider live-update label
if (emphasisRange && emphasisLabel) {
    emphasisRange.addEventListener('input', () => {
        emphasisLabel.textContent = Math.round(emphasisRange.value * 100) + '%';
    });
}

// Populate voice dropdown from /api/voices
async function loadVoices() {
    if (!voiceSelect) return;
    try {
        const res = await fetch('/api/voices');
        if (!res.ok) return;
        const data = await res.json();
        gVoices = data.voices || [];

        // Clear previous options
        voiceSelect.innerHTML = '<option value="">-- Giọng mặc định --</option>';
        const fallbackSelect = $('voiceFallbackSelect');
        if (fallbackSelect) {
            fallbackSelect.innerHTML = '<option value="">-- Giọng mặc định --</option>';
        }

        gVoices.forEach(v => {
            const opt = document.createElement('option');
            opt.value = v.name;
            const gender = v.gender === 'nam' ? '♂' : '♀';
            opt.textContent = `${gender} ${v.name}${v.description ? ' — ' + v.description : ''}${v.is_default ? ' (mặc định)' : ''}`;
            voiceSelect.appendChild(opt.cloneNode(true));
            
            const optFallback = opt.cloneNode(true);
            if (v.name === 'Ngọc Linh') {
                optFallback.selected = true;
            }
            if (fallbackSelect) {
                fallbackSelect.appendChild(optFallback);
            }
        });
    } catch (e) {
        // fail-open: voice selector stays empty
    }
}
loadVoices();

// Populate acronym pronunciation glossary panel from /api/acronym-glossary
async function loadAcronymGlossary() {
    try {
        const res = await fetch('/api/acronym-glossary');
        if (!res.ok) return;
        const data = await res.json();
        renderAcronymGlossary(data.glossary || []);
    } catch (e) {
        // fail-open: glossary panel stays empty
    }
}
loadAcronymGlossary();

function renderAcronymGlossary(glossary) {
    const list = $('acronymGlossaryList');
    if (!list) return;
    list.innerHTML = '';

    glossary.forEach(entry => {
        const item = document.createElement('div');
        item.className = 'audition-item';
        const deleteBtnHtml = entry.is_custom ?
            `<button type="button" class="btn-delete-acronym" data-acronym="${escapeHtml(entry.acronym)}">🗑️ Xóa</button>` : '';

        item.innerHTML = `
            <div class="audition-info">
                <div class="audition-name">${escapeHtml(entry.acronym)} → ${escapeHtml(entry.phonetic)}</div>
                <div class="audition-desc">${entry.is_custom ? 'Tùy chỉnh' : 'Mặc định'}</div>
            </div>
            <div class="audition-actions">
                ${deleteBtnHtml}
            </div>
        `;

        if (entry.is_custom) {
            const btnDelete = item.querySelector('.btn-delete-acronym');
            btnDelete.addEventListener('click', () => deleteAcronymGlossaryEntry(entry.acronym));
        }

        list.appendChild(item);
    });
}

async function saveAcronymGlossaryEntry() {
    const acronymInput = $('acronymGlossaryAcronym');
    const phoneticInput = $('acronymGlossaryPhonetic');
    if (!acronymInput || !phoneticInput) return;

    const acronym = acronymInput.value.trim();
    const phonetic = phoneticInput.value.trim();
    if (!acronym || !phonetic) {
        toast('Vui lòng nhập cả từ viết tắt và cách đọc.', 'warning');
        return;
    }

    try {
        const res = await fetch('/api/acronym-glossary/save', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ acronym, phonetic })
        });
        if (!res.ok) {
            const err = await res.json();
            throw new Error(err.detail || 'Không thể lưu.');
        }
        acronymInput.value = '';
        phoneticInput.value = '';
        await loadAcronymGlossary();
    } catch (err) {
        toast(err.message || 'Lỗi khi lưu từ điển phiên âm.', 'error');
    }
}

async function deleteAcronymGlossaryEntry(acronym) {
    if (!confirm(`Bạn có chắc muốn xóa phiên âm tùy chỉnh cho '${acronym}'?`)) return;

    try {
        const res = await fetch('/api/acronym-glossary/delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ acronym })
        });
        if (!res.ok) {
            const err = await res.json();
            throw new Error(err.detail || 'Không thể xóa.');
        }
        await loadAcronymGlossary();
    } catch (err) {
        toast(err.message || 'Lỗi khi xóa.', 'error');
    }
}

const btnSaveAcronymGlossary = $('btnSaveAcronymGlossary');
if (btnSaveAcronymGlossary) {
    btnSaveAcronymGlossary.addEventListener('click', saveAcronymGlossaryEntry);
}

// Pick the first candidate that exists in `options`, falling back to the last (highest) option.
// Needed because a persisted setting (e.g. saved_workers) can fall outside the currently
// RAM-safe options list, and setting <select>.value to a non-existent option is a silent no-op
// that leaves the dropdown showing nothing selected.
function pickSelectValue(options, ...candidates) {
    for (const c of candidates) {
        if (options.includes(c)) return c;
    }
    return options[options.length - 1];
}

// Populate the server-wide VieNeu worker-count and ONNX thread settings from /api/tts-settings.
async function loadTtsSettings() {
    if (!ttsWorkersSelect) return;
    try {
        const res = await fetch('/api/tts-settings');
        if (!res.ok) return;
        const data = await res.json();

        // 1. Populate workers dropdown
        ttsWorkersSelect.innerHTML = '';
        (data.options || [1]).forEach(n => {
            const opt = document.createElement('option');
            opt.value = String(n);
            opt.textContent = n === 1 ? '1 worker (an toàn nhất)' : `${n} workers (nhanh hơn, tốn thêm RAM)`;
            ttsWorkersSelect.appendChild(opt);
        });
        const workerOptions = data.options || [1];
        ttsWorkersSelect.value = String(pickSelectValue(workerOptions, data.saved_workers, data.effective_workers, 1));

        if (data.env_override_active) {
            ttsWorkersSelect.disabled = true;
            if (ttsWorkersHint) {
                ttsWorkersHint.textContent = `Đang bị ghi đè bởi biến môi trường VIENEU_WORKERS (hiệu lực: ${data.effective_workers}). Cài đặt UI bị bỏ qua.`;
            }
        } else if (ttsWorkersHint) {
            ttsWorkersHint.textContent = `Tối đa ${data.max_safe_workers} worker theo RAM hiện tại của máy chủ. Áp dụng cho toàn bộ server (không riêng video này).`;
        }

        // 2. Populate ONNX threads dropdown
        if (onnxThreadsSelect) {
            onnxThreadsSelect.innerHTML = '';
            (data.onnx_threads_options || [1, 2, 4]).forEach(n => {
                const opt = document.createElement('option');
                opt.value = String(n);
                opt.textContent = `${n} thread(s) per worker`;
                onnxThreadsSelect.appendChild(opt);
            });
            const onnxThreadsOptions = data.onnx_threads_options || [1, 2, 4];
            onnxThreadsSelect.value = String(pickSelectValue(onnxThreadsOptions, data.saved_onnx_threads, data.effective_onnx_threads, 1));

            if (data.env_onnx_threads_override_active) {
                onnxThreadsSelect.disabled = true;
                if (onnxThreadsHint) {
                    onnxThreadsHint.textContent = `Đang bị ghi đè bởi biến môi trường VIENEU_ONNX_THREADS (hiệu lực: ${data.effective_onnx_threads}). Cài đặt UI bị bỏ qua.`;
                }
            } else if (onnxThreadsHint) {
                onnxThreadsHint.textContent = `Số luồng xử lý CPU của mỗi session ONNX. Áp dụng cho toàn bộ server.`;
            }
        }
    } catch (e) {
        // fail-open: leave the dropdowns showing "Đang tải..."
    }
}
loadTtsSettings();

if (ttsWorkersSelect) {
    ttsWorkersSelect.addEventListener('change', async () => {
        const workers = ttsWorkersSelect.value;
        try {
            const res = await fetch('/api/tts-settings', {
                method: 'POST',
                headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
                body: `workers=${encodeURIComponent(workers)}`,
            });
            const data = await res.json();
            if (!res.ok) {
                if (ttsWorkersHint) ttsWorkersHint.textContent = data.detail || 'Lỗi khi lưu cài đặt.';
                return;
            }
            if (ttsWorkersHint) {
                ttsWorkersHint.textContent = data.applies_immediately
                    ? `Đã lưu ${workers} worker(s) — áp dụng cho video tiếp theo.`
                    : `Đã lưu ${workers} worker(s) — cần khởi động lại server để áp dụng (pool VieNeu đã được tải).`;
            }
        } catch (e) {
            if (ttsWorkersHint) ttsWorkersHint.textContent = 'Lỗi khi lưu cài đặt.';
        }
    });
}

if (onnxThreadsSelect) {
    onnxThreadsSelect.addEventListener('change', async () => {
        const threads = onnxThreadsSelect.value;
        try {
            const res = await fetch('/api/tts-settings', {
                method: 'POST',
                headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
                body: `onnx_threads=${encodeURIComponent(threads)}`,
            });
            const data = await res.json();
            if (!res.ok) {
                if (onnxThreadsHint) onnxThreadsHint.textContent = data.detail || 'Lỗi khi lưu cài đặt.';
                return;
            }
            if (onnxThreadsHint) {
                onnxThreadsHint.textContent = data.applies_immediately
                    ? `Đã lưu ${threads} thread(s) — áp dụng cho video tiếp theo.`
                    : `Đã lưu ${threads} thread(s) — cần khởi động lại server để áp dụng (pool VieNeu đã được tải).`;
            }
        } catch (e) {
            if (onnxThreadsHint) onnxThreadsHint.textContent = 'Lỗi khi lưu cài đặt.';
        }
    });
}

// ── Subtitle Section ───────────────────────────────────────────────────────
const subtitleModeSelect = $('subtitleModeSelect');
const subtitleBadge = $('subtitleBadge');
const burnInWarning = $('burnInWarning');
const subControls = document.querySelectorAll('.sub-controls');
const subtitleFontSizeRange = $('subtitleFontSizeRange');
const subtitleFontSizeLabel = $('subtitleFontSizeLabel');
const assDownloadLink = $('assDownloadLink');
const styledVideoDownloadLink = $('styledVideoDownloadLink');

function updateSubtitleMode() {
    if (!subtitleModeSelect) return;
    const mode = subtitleModeSelect.value;
    const isOff = mode === 'off';
    const isBurnIn = mode === 'burn_in';

    subControls.forEach(el => el.classList.toggle('hidden', isOff));
    if (burnInWarning) burnInWarning.style.display = isBurnIn ? '' : 'none';
    if (subtitleBadge) {
        subtitleBadge.textContent = isOff ? 'Tắt' : (isBurnIn ? 'Burn-in' : 'File only');
        subtitleBadge.style.background = isOff ? '' : (isBurnIn ? '#f59e0b' : '#6366f1');
    }
}

if (subtitleModeSelect) {
    subtitleModeSelect.addEventListener('change', updateSubtitleMode);
    updateSubtitleMode();
}

if (subtitleFontSizeRange && subtitleFontSizeLabel) {
    subtitleFontSizeRange.addEventListener('input', () => {
        subtitleFontSizeLabel.textContent = subtitleFontSizeRange.value;
    });
}

// AI Auto checkbox: ẩn/hiện manual controls
const aiActiveInfo = $('aiActiveInfo');
function updateAiAutoState() {
    if (!aiAutoCheck) return;
    const isAi = aiAutoCheck.checked;
    if (manualControls) {
        manualControls.classList.toggle('hidden', isAi);
    }
    if (aiActiveInfo) {
        aiActiveInfo.classList.toggle('hidden', !isAi);
    }
}
if (aiAutoCheck) {
    aiAutoCheck.addEventListener('change', updateAiAutoState);
    updateAiAutoState();
}

function selectedOutputMode() {
    const selected = document.querySelector('input[name="output_mode"]:checked');
    return selected ? selected.value : 'video';
}

function updateOutputModeState() {
    const isLiveSync = selectedOutputMode() === 'live_sync';
    if (liveSyncRebuildGroup) {
        liveSyncRebuildGroup.classList.toggle('hidden', !isLiveSync);
    }
    if (courseBatchGroup) {
        courseBatchGroup.classList.toggle('hidden', !isLiveSync);
    }
    if (!isLiveSync && processWholeCourseCheck) {
        processWholeCourseCheck.checked = false;
    }
    if (createPresentationCheck) {
        createPresentationCheck.disabled = isLiveSync;
        if (isLiveSync) createPresentationCheck.checked = false;
    }
    if (presentationLiveSyncHint) {
        presentationLiveSyncHint.style.display = isLiveSync ? '' : 'none';
    }
    if (submitBtn) {
        const text = submitBtn.querySelector('.btn-text');
        if (text) {
            const isCourseBatch = isLiveSync && processWholeCourseCheck && processWholeCourseCheck.checked;
            text.textContent = isCourseBatch
                ? 'Xu ly toan bo khoa hoc'
                : (isLiveSync ? 'Tao Live Sync Audio' : 'Bat dau Dich Video');
        }
    }
}

document.querySelectorAll('input[name="output_mode"]').forEach((el) => {
    el.addEventListener('change', () => {
        outputModeTouched = true;
        updateOutputModeState();
    });
});
updateOutputModeState();

if (processWholeCourseCheck) {
    processWholeCourseCheck.addEventListener('change', updateOutputModeState);
}

// Disable voice selector when using edge_tts (only 1 voice available)
if (ttsEngineSelect && voiceSelect) {
    const updateVoiceDisabled = () => {
        const isEdge = ttsEngineSelect.value === 'edge_tts';
        const group = $('voiceSelectGroup');
        if (group) group.style.opacity = isEdge ? '0.4' : '1';
        voiceSelect.disabled = isEdge;
    };
    ttsEngineSelect.addEventListener('change', updateVoiceDisabled);
    updateVoiceDisabled();
}

// Drama Casting visibility
function updateDramaCastingVisibility() {
    const contentMode = contentModeSelect ? contentModeSelect.value : 'default';
    const ttsEngine = ttsEngineSelect ? ttsEngineSelect.value : 'vieneu';
    const isDrama = contentMode === 'drama';
    const isVieNeu = ttsEngine === 'vieneu';
    const showCasting = isDrama && isVieNeu;

    const group = $('dramaCastingGroup');
    if (group) {
        group.style.display = showCasting ? 'block' : 'none';
    }
}
if (contentModeSelect) {
    contentModeSelect.addEventListener('change', updateDramaCastingVisibility);
}
if (ttsEngineSelect) {
    ttsEngineSelect.addEventListener('change', updateDramaCastingVisibility);
}
const multiVoiceCastCheckbox = $('multiVoiceCastCheckbox');
const dramaCastingSubOptions = $('dramaCastingSubOptions');
if (multiVoiceCastCheckbox && dramaCastingSubOptions) {
    multiVoiceCastCheckbox.addEventListener('change', () => {
        dramaCastingSubOptions.style.display = multiVoiceCastCheckbox.checked ? 'flex' : 'none';
    });
}

let currentCookieRef = null;
let currentJobId = null;
let currentSyncId = null;
// Module-level so resetToForm() (called by cancel/new-job/retry) can always
// close whatever SSE connection is currently open — startSSE() used to keep
// this as a function-local const, so canceling never closed it, and a
// leftover 'complete' event for the just-canceled job could still fire and
// snap the UI back to the error screen right after the user returned to the form.
let activeEvtSource = null;

function setCookieStatus(message, type = 'idle') {
    cookieStatus.textContent = message;
    cookieStatus.className = `cookie-status ${type}`;
}

async function checkCookieStatus() {
    cookieCheckBtn.disabled = true;
    setCookieStatus('Đang kiểm tra trình duyệt local...', 'loading');

    try {
        const response = await fetch('/api/cookies/status');
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.detail || 'Không kiểm tra được trình duyệt.');
        }

        if (data.udemy_tab_found) {
            setCookieStatus(data.message || 'Đã thấy tab FPT Udemy.', 'success');
        } else if (data.cdp_available) {
            setCookieStatus(data.message || 'Chưa thấy tab FPT Udemy trong browser debug.', 'warning');
        } else {
            setCookieStatus(data.message || 'Chưa thấy browser debug tại 127.0.0.1:9222.', 'warning');
        }
    } catch (err) {
        setCookieStatus(err.message, 'error');
    } finally {
        cookieCheckBtn.disabled = false;
    }
}

function shouldOpenBrowserHelper(message) {
    return /9222|DPAPI|cookie database|profile|Edge|Chrome/i.test(message || '');
}

async function launchCookieBrowser(showLoading = true) {
    cookieLaunchBtn.disabled = true;
    if (showLoading) {
        setCookieStatus('Đang mở Edge helper tại fpt.udemy.com...', 'loading');
    }

    try {
        const response = await fetch('/api/cookies/launch-browser', { method: 'POST' });
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.detail || 'Không mở được Edge helper.');
        }

        const type = data.udemy_tab_found ? 'success' : 'warning';
        setCookieStatus(data.message || 'Đã mở Edge helper. Đăng nhập FPT Udemy rồi bấm Tạo cookies.txt.', type);
        return data;
    } finally {
        cookieLaunchBtn.disabled = false;
    }
}

async function exportCookies() {
    cookieExportBtn.disabled = true;
    setCookieStatus('Đang tạo cookies.txt từ phiên đăng nhập...', 'loading');

    try {
        const response = await fetch('/api/cookies/export', { method: 'POST' });
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.detail || 'Không tạo được cookies.txt.');
        }

        cookiesInput.value = '';
        fileUploadArea.classList.remove('has-file');

        // A captured session WITHOUT access_token = not logged in -> would 403 on download.
        // Block it so the user re-logs in inside the helper window instead of failing later.
        if (data.has_access_token === false) {
            currentCookieRef = null;
            fileText.textContent = 'Cookies chưa đăng nhập (thiếu access_token)';
            setCookieStatus(
                data.message
                || 'Cookies thiếu access_token — bạn chưa đăng nhập trong cửa sổ Edge helper. '
                   + 'Hãy đăng nhập fpt.udemy.com trong CHÍNH cửa sổ đó rồi bấm "Tạo cookies.txt" lại.',
                'warning',
            );
            return;
        }

        currentCookieRef = data.cookie_ref;
        fileText.textContent = `Đã tạo cookies.txt (${data.cookie_count} cookies)`;
        const domains = Array.isArray(data.domains) ? data.domains.join(', ') : 'Udemy';
        setCookieStatus(`✅ Sẵn sàng — đã đăng nhập. Dùng phiên ${domains}. Nội dung cookie không hiển thị trên dashboard.`, 'success');
    } catch (err) {
        currentCookieRef = null;
        if (shouldOpenBrowserHelper(err.message)) {
            try {
                const helper = await launchCookieBrowser(false);
                setCookieStatus(`${helper.message} Khi tab FPT Udemy đã đăng nhập xong, bấm Tạo cookies.txt lại.`, 'warning');
            } catch (helperErr) {
                setCookieStatus(`${err.message} ${helperErr.message}`, 'error');
            }
        } else {
            setCookieStatus(err.message, 'error');
        }
    } finally {
        cookieExportBtn.disabled = false;
    }
}

async function checkInstagramCookieStatus() {
    if (!instagramCookieCheckBtn) return;
    instagramCookieCheckBtn.disabled = true;
    setCookieStatus('Đang kiểm tra trình duyệt local cho Instagram...', 'loading');

    try {
        const response = await fetch('/api/cookies/instagram/status');
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.detail || 'Không kiểm tra được trình duyệt.');
        }

        if (data.udemy_tab_found) {
            setCookieStatus(data.message || 'Đã thấy tab Instagram.', 'success');
        } else if (data.cdp_available) {
            setCookieStatus(data.message || 'Chưa thấy tab Instagram trong browser debug.', 'warning');
        } else {
            setCookieStatus(data.message || 'Chưa thấy browser debug tại 127.0.0.1:9222.', 'warning');
        }
    } catch (err) {
        setCookieStatus(err.message, 'error');
    } finally {
        instagramCookieCheckBtn.disabled = false;
    }
}

async function launchInstagramCookieBrowser(showLoading = true) {
    if (!instagramCookieLaunchBtn) return;
    instagramCookieLaunchBtn.disabled = true;
    if (showLoading) {
        setCookieStatus('Đang mở Edge helper tại instagram.com...', 'loading');
    }

    try {
        const response = await fetch('/api/cookies/instagram/launch-browser', { method: 'POST' });
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.detail || 'Không mở được Edge helper.');
        }

        const type = data.udemy_tab_found ? 'success' : 'warning';
        setCookieStatus(data.message || 'Đã mở Edge helper. Đăng nhập Instagram rồi bấm Tạo cookies.txt.', type);
        return data;
    } finally {
        instagramCookieLaunchBtn.disabled = false;
    }
}

async function exportInstagramCookies() {
    if (!instagramCookieExportBtn) return;
    instagramCookieExportBtn.disabled = true;
    setCookieStatus('Đang tạo cookies.txt từ phiên đăng nhập Instagram...', 'loading');

    try {
        const response = await fetch('/api/cookies/instagram/export', { method: 'POST' });
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.detail || 'Không tạo được cookies.txt.');
        }

        cookiesInput.value = '';
        fileUploadArea.classList.remove('has-file');

        if (data.has_access_token === false) {
            currentCookieRef = null;
            fileText.textContent = 'Cookies chưa đăng nhập (thiếu sessionid)';
            setCookieStatus(
                data.message || 'Cookies thiếu sessionid — bạn chưa đăng nhập trong cửa sổ Edge helper. Hãy đăng nhập instagram.com trong CHÍNH cửa sổ đó rồi bấm "Tạo cookies.txt" lại.',
                'warning',
            );
            return;
        }

        currentCookieRef = data.cookie_ref;
        fileText.textContent = `Đã tạo cookies.txt (${data.cookie_count} cookies)`;
        const domains = Array.isArray(data.domains) ? data.domains.join(', ') : 'Instagram';
        setCookieStatus(`✅ Sẵn sàng — đã đăng nhập. Dùng phiên ${domains}. Nội dung cookie không hiển thị trên dashboard.`, 'success');
    } catch (err) {
        currentCookieRef = null;
        if (shouldOpenBrowserHelper(err.message)) {
            try {
                const helper = await launchInstagramCookieBrowser(false);
                setCookieStatus(`${helper.message} Khi tab Instagram đã đăng nhập xong, bấm Tạo cookies.txt lại.`, 'warning');
            } catch (helperErr) {
                setCookieStatus(`${err.message} ${helperErr.message}`, 'error');
            }
        } else {
            setCookieStatus(err.message, 'error');
        }
    } finally {
        instagramCookieExportBtn.disabled = false;
    }
}


async function checkLinkedinCookieStatus() {
    if (!linkedinCookieCheckBtn) return;
    linkedinCookieCheckBtn.disabled = true;
    setCookieStatus('Đang kiểm tra trình duyệt local cho LinkedIn...', 'loading');

    try {
        const response = await fetch('/api/cookies/linkedin/status');
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.detail || 'Không kiểm tra được trình duyệt.');
        }

        if (data.udemy_tab_found) {
            setCookieStatus(data.message || 'Đã thấy tab LinkedIn.', 'success');
        } else if (data.cdp_available) {
            setCookieStatus(data.message || 'Chưa thấy tab LinkedIn trong browser debug.', 'warning');
        } else {
            setCookieStatus(data.message || 'Chưa thấy browser debug tại 127.0.0.1:9222.', 'warning');
        }
    } catch (err) {
        setCookieStatus(err.message, 'error');
    } finally {
        linkedinCookieCheckBtn.disabled = false;
    }
}

async function launchLinkedinCookieBrowser(showLoading = true) {
    if (!linkedinCookieLaunchBtn) return;
    linkedinCookieLaunchBtn.disabled = true;
    if (showLoading) {
        setCookieStatus('Đang mở Edge helper tại linkedin.com/learning...', 'loading');
    }

    try {
        const response = await fetch('/api/cookies/linkedin/launch-browser', { method: 'POST' });
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.detail || 'Không mở được Edge helper.');
        }

        const type = data.udemy_tab_found ? 'success' : 'warning';
        setCookieStatus(data.message || 'Đã mở Edge helper. Đăng nhập LinkedIn rồi bấm Tạo cookies.txt.', type);
        return data;
    } finally {
        linkedinCookieLaunchBtn.disabled = false;
    }
}

async function exportLinkedinCookies() {
    if (!linkedinCookieExportBtn) return;
    linkedinCookieExportBtn.disabled = true;
    setCookieStatus('Đang tạo cookies.txt từ phiên đăng nhập LinkedIn...', 'loading');

    try {
        const response = await fetch('/api/cookies/linkedin/export', { method: 'POST' });
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.detail || 'Không tạo được cookies.txt.');
        }

        cookiesInput.value = '';
        fileUploadArea.classList.remove('has-file');

        if (data.has_access_token === false) {
            currentCookieRef = null;
            fileText.textContent = 'Cookies chưa đăng nhập (thiếu li_at)';
            setCookieStatus(
                data.message || 'Cookies thiếu li_at — bạn chưa đăng nhập trong cửa sổ Edge helper. Hãy đăng nhập linkedin.com trong CHÍNH cửa sổ đó rồi bấm "Tạo cookies.txt" lại.',
                'warning',
            );
            return;
        }

        currentCookieRef = data.cookie_ref;
        fileText.textContent = `Đã tạo cookies.txt (${data.cookie_count} cookies)`;
        const domains = Array.isArray(data.domains) ? data.domains.join(', ') : 'LinkedIn';
        setCookieStatus(`✅ Sẵn sàng — đã đăng nhập. Dùng phiên ${domains}. Nội dung cookie không hiển thị trên dashboard.`, 'success');
    } catch (err) {
        currentCookieRef = null;
        if (shouldOpenBrowserHelper(err.message)) {
            try {
                const helper = await launchLinkedinCookieBrowser(false);
                setCookieStatus(`${helper.message} Khi tab LinkedIn đã đăng nhập xong, bấm Tạo cookies.txt lại.`, 'warning');
            } catch (helperErr) {
                setCookieStatus(`${err.message} ${helperErr.message}`, 'error');
            }
        } else {
            setCookieStatus(err.message, 'error');
        }
    } finally {
        linkedinCookieExportBtn.disabled = false;
    }
}


fileUploadArea.addEventListener('click', () => cookiesInput.click());

fileUploadArea.addEventListener('dragover', (e) => {
    e.preventDefault();
    fileUploadArea.classList.add('dragover');
});

fileUploadArea.addEventListener('dragleave', () => {
    fileUploadArea.classList.remove('dragover');
});

fileUploadArea.addEventListener('drop', (e) => {
    e.preventDefault();
    fileUploadArea.classList.remove('dragover');
    const files = e.dataTransfer.files;
    if (files.length > 0) {
        cookiesInput.files = files;
        onFileSelected(files[0]);
    }
});

cookiesInput.addEventListener('change', () => {
    if (cookiesInput.files.length > 0) {
        onFileSelected(cookiesInput.files[0]);
    }
});

cookieCheckBtn.addEventListener('click', checkCookieStatus);
cookieLaunchBtn.addEventListener('click', () => launchCookieBrowser());
cookieExportBtn.addEventListener('click', exportCookies);

if (instagramCookieCheckBtn) {
    instagramCookieCheckBtn.addEventListener('click', checkInstagramCookieStatus);
}
if (instagramCookieLaunchBtn) {
    instagramCookieLaunchBtn.addEventListener('click', () => launchInstagramCookieBrowser());
}
if (instagramCookieExportBtn) {
    instagramCookieExportBtn.addEventListener('click', exportInstagramCookies);
}

if (linkedinCookieCheckBtn) {
    linkedinCookieCheckBtn.addEventListener('click', checkLinkedinCookieStatus);
}
if (linkedinCookieLaunchBtn) {
    linkedinCookieLaunchBtn.addEventListener('click', () => launchLinkedinCookieBrowser());
}
if (linkedinCookieExportBtn) {
    linkedinCookieExportBtn.addEventListener('click', exportLinkedinCookies);
}

function setOutputMode(mode) {
    const option = document.querySelector(`input[name="output_mode"][value="${mode}"]`);
    if (!option) return;
    option.checked = true;
    updateOutputModeState();
}

function autoSelectOutputModeForUrl(value) {
    if (outputModeTouched) return;
    const url = (value || '').trim();
    if (isUdemyLink(url) || isYoutubeLink(url)) {
        setOutputMode('live_sync');
    }
}

const liveSyncOutputRadio = $('liveSyncOutputRadio');
const liveSyncOutputOptionLabel = $('liveSyncOutputOptionLabel');

function isLocalSourceMode() {
    return !!(sourceModeLocalRadio && sourceModeLocalRadio.checked);
}

function applySourceMode() {
    const isLocal = isLocalSourceMode();

    if (urlSourceGroup) urlSourceGroup.classList.toggle('hidden', isLocal);
    if (localVideoGroup) localVideoGroup.classList.toggle('hidden', !isLocal);
    if (cookiePanel) cookiePanel.classList.toggle('hidden', isLocal);

    // Live sync needs a real browser tab + extension watching playback -
    // doesn't apply to a file already on disk. Force plain video output.
    if (liveSyncOutputOptionLabel) liveSyncOutputOptionLabel.classList.toggle('hidden', isLocal);
    if (liveSyncOutputRadio) liveSyncOutputRadio.disabled = isLocal;
    if (isLocal) {
        setOutputMode('video');
        setCookieStatus('File trên máy — không cần cookies.', 'success');
    } else if (urlInput.value.trim()) {
        urlInput.dispatchEvent(new Event('input'));
    } else {
        setCookieStatus('Chưa kiểm tra phiên đăng nhập.', 'idle');
    }
}

if (sourceModeUrlRadio) sourceModeUrlRadio.addEventListener('change', applySourceMode);
if (sourceModeLocalRadio) sourceModeLocalRadio.addEventListener('change', applySourceMode);

function onLocalVideoSelected(file) {
    if (localVideoFileText) {
        localVideoFileText.textContent = `Đã chọn ${file.name} (${(file.size / 1024 / 1024).toFixed(1)} MB)`;
    }
    if (localVideoUploadArea) localVideoUploadArea.classList.add('has-file');
}

if (localVideoUploadArea && localVideoInput) {
    localVideoUploadArea.addEventListener('click', () => localVideoInput.click());

    localVideoUploadArea.addEventListener('dragover', (e) => {
        e.preventDefault();
        localVideoUploadArea.classList.add('dragover');
    });

    localVideoUploadArea.addEventListener('dragleave', () => {
        localVideoUploadArea.classList.remove('dragover');
    });

    localVideoUploadArea.addEventListener('drop', (e) => {
        e.preventDefault();
        localVideoUploadArea.classList.remove('dragover');
        const files = e.dataTransfer.files;
        if (files.length > 0) {
            localVideoInput.files = files;
            onLocalVideoSelected(files[0]);
        }
    });

    localVideoInput.addEventListener('change', () => {
        if (localVideoInput.files.length > 0) {
            onLocalVideoSelected(localVideoInput.files[0]);
        }
    });
}

// YouTube/Facebook links don't need cookies — hint the user.
const isYoutubeLink = (v) => /(^|\.)youtube\.com\//i.test(v) || /(^|\.)youtu\.be\//i.test(v);
const isFacebookLink = (v) => /(^|\.)facebook\.com\//i.test(v) || /(^|\.)fb\.watch\//i.test(v) || /(^|\.)fb\.com\//i.test(v);
const isInstagramLink = (v) => /(^|\.)instagram\.com\//i.test(v);
const isLinkedInLearningLink = (v) => /(^|\.)linkedin\.com\/learning(-login)?\//i.test(v);

// Hỏi server xem cookies gần nhất của platform còn dùng được không.
// Nếu còn — backend sẽ tự tái dùng khi tạo job, nên báo user khỏi tạo lại.
let latestCookieCheckToken = 0;
async function applyLatestCookieStatus(platform, label) {
    const token = ++latestCookieCheckToken;
    try {
        const response = await fetch(`/api/cookies/latest/${platform}`);
        if (!response.ok) return;
        const data = await response.json();
        if (token !== latestCookieCheckToken) return; // user đã đổi URL, bỏ kết quả cũ
        if (data.usable) {
            const until = data.expires_at
                ? ` (còn hạn đến ${new Date(data.expires_at * 1000).toLocaleDateString('vi-VN')})`
                : '';
            setCookieStatus(`✅ Sẽ tự dùng lại cookies ${label} gần nhất${until} — không cần tạo lại.`, 'success');
        } else if (data.reason === 'expired') {
            setCookieStatus(`Cookies ${label} gần nhất đã hết hạn — cần tạo cookies.txt hoặc đăng nhập lại.`, 'warning');
        }
    } catch (_err) {
        // giữ nguyên status hiện tại nếu không kiểm tra được
    }
}

urlInput.addEventListener('input', () => {
    autoSelectOutputModeForUrl(urlInput.value);
    const url = urlInput.value.trim();

    if (isInstagramLink(url)) {
        if (udemyCookieHeader) udemyCookieHeader.classList.add('hidden');
        if (linkedinCookieHeader) linkedinCookieHeader.classList.add('hidden');
        if (instagramCookieHeader) instagramCookieHeader.classList.remove('hidden');
        setCookieStatus('Cần tạo cookies.txt cho Instagram hoặc upload file cookies.txt.', 'warning');
        applyLatestCookieStatus('instagram', 'Instagram');
    } else if (isLinkedInLearningLink(url)) {
        if (udemyCookieHeader) udemyCookieHeader.classList.add('hidden');
        if (instagramCookieHeader) instagramCookieHeader.classList.add('hidden');
        if (linkedinCookieHeader) linkedinCookieHeader.classList.remove('hidden');
        setCookieStatus('Cần tạo cookies.txt cho LinkedIn Learning hoặc upload file cookies.txt.', 'warning');
        applyLatestCookieStatus('linkedin', 'LinkedIn');
    } else {
        if (instagramCookieHeader) instagramCookieHeader.classList.add('hidden');
        if (linkedinCookieHeader) linkedinCookieHeader.classList.add('hidden');
        if (udemyCookieHeader) udemyCookieHeader.classList.remove('hidden');

        if (isYoutubeLink(url)) {
            setCookieStatus('Link YouTube — không cần cookies. Bấm "Bắt đầu Dịch Video" là chạy.', 'success');
        } else if (isFacebookLink(url)) {
            setCookieStatus('Link Facebook — video công khai không cần cookies. Video riêng tư cần upload cookies.txt của Facebook.', 'success');
        } else if (isUdemyLink(url)) {
            setCookieStatus('Chưa kiểm tra phiên đăng nhập.', 'idle');
            applyLatestCookieStatus('udemy', 'Udemy');
        } else {
            setCookieStatus('Chưa kiểm tra phiên đăng nhập.', 'idle');
        }
    }
});

function onFileSelected(file) {
    currentCookieRef = null;
    fileText.textContent = `Đã chọn ${file.name} (${(file.size / 1024).toFixed(1)} KB)`;
    fileUploadArea.classList.add('has-file');
    setCookieStatus('Sẽ dùng file cookies.txt bạn vừa chọn.', 'success');
}

dubForm.addEventListener('submit', async (e) => {
    e.preventDefault();

    const isLocal = isLocalSourceMode();
    const url = isLocal ? '' : urlInput.value.trim();

    if (isLocal) {
        if (!localVideoInput || localVideoInput.files.length === 0) {
            showError('Hãy chọn file video trên máy.');
            return;
        }
    } else if (!url) {
        return;
    }

    const formData = new FormData();
    if (isLocal) {
        formData.append('local_video', localVideoInput.files[0]);
    } else {
        formData.append('url', url);
        if (cookiesInput.files.length > 0) {
            formData.append('cookies', cookiesInput.files[0]);
        } else if (currentCookieRef) {
            formData.append('cookie_ref', currentCookieRef);
        }
    }

    // AI Auto checkbox
    if (aiAutoCheck && aiAutoCheck.checked) {
        formData.append('ai_auto', 'on');
    }

    // Cache checkbox
    const useCacheCheck = $('useCacheCheck');
    if (useCacheCheck && useCacheCheck.checked) {
        formData.append('use_cache', 'on');
    }

    // Quiz Checkbox
    const createQuizCheck = $('createQuizCheck');
    if (createQuizCheck) {
        formData.append('create_quiz', createQuizCheck.checked ? 'on' : 'off');
    }

    // Presentation Video Checkbox
    if (createPresentationCheck && createPresentationCheck.checked && !createPresentationCheck.disabled) {
        formData.append('create_presentation', 'on');
    }

    const outputMode = selectedOutputMode();
    const isCourseBatch = outputMode === 'live_sync'
        && processWholeCourseCheck
        && processWholeCourseCheck.checked;
    if (isCourseBatch && !isUdemyLink(url)) {
        showError('Xu ly toan bo khoa hoc chi ho tro link Udemy.');
        return;
    }

    formData.append('output_mode', outputMode);
    if (isCourseBatch) {
        formData.append('course_url', url);
    }
    if (outputMode === 'live_sync' && forceRebuildLiveSyncCheck && forceRebuildLiveSyncCheck.checked) {
        formData.append('force_rebuild_live_sync', 'on');
    }

    // Auto-translate checkbox
    if (autoTranslateCheck.checked) {
        formData.append('auto_translate', 'on');
    }

    // TTS Engine selection
    if (ttsEngineSelect) {
        formData.append('tts_engine', ttsEngineSelect.value);
    }

    // Emphasis strength (slider)
    if (emphasisRange) {
        formData.append('emphasis_strength', emphasisRange.value);
    }

    // Clone voice (checkbox)
    if (cloneVoiceCheck && cloneVoiceCheck.checked) {
        formData.append('clone_voice', 'on');
    }

    // Voice preset (VieNeu only)
    if (voiceSelect && voiceSelect.value && !voiceSelect.disabled) {
        formData.append('voice', voiceSelect.value);
    }

    // Content mode
    if (contentModeSelect && contentModeSelect.value) {
        formData.append('content_mode', contentModeSelect.value);
    }

    // Drama casting fields
    const multiVoiceCast = $('multiVoiceCastCheckbox');
    if (multiVoiceCast && multiVoiceCast.checked) {
        formData.append('multi_voice_cast', 'on');
    }
    const voiceCastMode = $('voiceCastModeSelect');
    if (voiceCastMode) {
        formData.append('voice_cast_mode', voiceCastMode.value);
    }
    const voiceCastStrictness = $('voiceCastStrictnessSelect');
    if (voiceCastStrictness) {
        formData.append('voice_cast_strictness', voiceCastStrictness.value);
    }
    const voiceFallback = $('voiceFallbackSelect');
    if (voiceFallback) {
        formData.append('voice_fallback', voiceFallback.value);
    }

    // Subtitle fields
    const subFields = [
        'subtitle_mode', 'subtitle_effect', 'subtitle_style',
        'subtitle_position', 'subtitle_intensity', 'subtitle_font_size',
        'subtitle_primary_color', 'subtitle_emphasis_color', 'subtitle_outline_color',
    ];
    subFields.forEach(name => {
        const el = document.querySelector(`[name="${name}"]`);
        if (el && el.value) formData.append(name, el.value);
    });
    const subAiCheck = $('subtitleAiDirectorCheck');
    if (subAiCheck && subAiCheck.checked) formData.append('subtitle_ai_director', 'on');
    const subEnCheck = $('subtitleShowEnglishCheck');
    if (subEnCheck && subEnCheck.checked) formData.append('subtitle_show_english', 'on');

    submitBtn.disabled = true;
    submitBtn.classList.add('loading');

    try {
        const response = await fetch(isCourseBatch ? '/api/courses' : '/api/jobs', {
            method: 'POST',
            body: formData,
        });

        const payload = await response.json();
        if (!response.ok) {
            throw new Error(payload.detail || 'Lỗi tạo job');
        }

        if (isCourseBatch) {
            selectedCourseId = payload.course_id || selectedCourseId;
            setCookieStatus('Da bat dau xu ly khoa hoc. Theo doi bang "Khoa hoc dang theo doi" ben duoi.', 'success');
            await loadCourses();
            if (selectedCourseId) {
                await loadCourseDetail(selectedCourseId);
            }
            if (coursesCard) {
                if (window.uiShell) window.uiShell.goTo('courses');
                coursesCard.scrollIntoView({ behavior: 'smooth', block: 'start' });
            }
            return;
        }

        currentJobId = payload.id;
        saveActiveJob(payload.id);
        showProgress();
        startSSE(payload.id);
    } catch (err) {
        showError(err.message);
    } finally {
        submitBtn.disabled = false;
        submitBtn.classList.remove('loading');
    }
});

function startSSE(jobId) {
    // Defensive: a prior stream should already be closed by resetToForm(),
    // but never leave two connections open if this is somehow called again
    // for a new job before that happens.
    if (activeEvtSource) {
        activeEvtSource.close();
    }
    const evtSource = new EventSource(`/api/jobs/${jobId}/stream`);
    activeEvtSource = evtSource;

    evtSource.addEventListener('progress', (e) => {
        const data = JSON.parse(e.data);
        updateProgress(data);
    });

    evtSource.addEventListener('complete', (e) => {
        const data = JSON.parse(e.data);
        evtSource.close();
        if (activeEvtSource === evtSource) activeEvtSource = null;
        updateProgress(data);
        clearActiveJob();

        if (data.status === 'done') {
            showResult(data);
        } else {
            showError(data.error || data.message || 'Có lỗi xảy ra');
        }
    });

    evtSource.onerror = (err) => {
        console.warn('SSE connection issue, browser will auto-reconnect...', err);
        // Do not call evtSource.close() so the browser can natively reconnect
        // If it reconnects, it will replay from log index 0, which correctly restores UI state
    };
}

function updateProgress(data) {
    const { status, progress, message, log } = data;
    if (data.live_sync && data.live_sync.sync_id) {
        currentSyncId = data.live_sync.sync_id;
    }

    progressFill.style.width = `${progress}%`;
    progressPercent.textContent = `${progress}%`;
    progressMessage.textContent = message || '';
    elapsedTime.textContent = formatDuration(data.elapsed_seconds || 0, false);
    etaTime.textContent = data.eta_label || formatDuration(data.eta_seconds, true);

    // Ẩn stage dịch tay khi AI auto đang chạy
    const manualStageEl = document.querySelector('.pipeline-stage[data-stage="awaiting_translation"]');
    const manualConnector = manualStageEl && manualStageEl.previousElementSibling;
    if (data.ai_auto) {
        if (manualStageEl) manualStageEl.style.display = 'none';
        if (manualConnector && manualConnector.classList.contains('pipeline-connector')) {
            manualConnector.style.display = 'none';
        }
    }

    updatePipeline(status);

    if (log) {
        addTerminalLine(log.time, log.message, status === 'error' ? 'error' : '');
    }

    // Show translation panel when awaiting_translation (chỉ cho non-AI jobs).
    if (status === 'awaiting_translation' && data.transcript_en && !data.ai_auto) {
        showTranslationPanel(data.transcript_en);
    }

    // Show subtitle choice panel when automatic subtitle download failed.
    if (status === 'awaiting_subtitle_choice') {
        subtitleChoicePanel.classList.remove('hidden');
    }

    // Show voice cast review panel when awaiting_cast_review
    if (status === 'awaiting_cast_review' && data.voice_cast) {
        showVoiceCastPanel(data.voice_cast, data.voices || []);
    }

    // Render casting status card on the left side
    if (data.voice_cast) {
        updateCastingStatusCard(data.voice_cast);
    } else {
        const castingCard = $('castingStatusCard');
        if (castingCard) castingCard.classList.add('hidden');
    }
}

function updatePipeline(currentStage) {
    const stageIdx = STAGES.indexOf(currentStage);

    document.querySelectorAll('.pipeline-stage').forEach((el) => {
        const stage = el.dataset.stage;
        const idx = STAGES.indexOf(stage);

        el.classList.remove('active', 'completed', 'error');

        if (currentStage === 'error') {
            el.classList.add('error');
        } else if (idx < stageIdx) {
            el.classList.add('completed');
        } else if (idx === stageIdx) {
            el.classList.add('active');
        }
    });
}

function addTerminalLine(time, text, type = '') {
    const line = document.createElement('div');
    line.className = `terminal-line ${type}`;
    line.innerHTML = `
        <span class="terminal-time">${time || '--:--:--'}</span>
        <span class="terminal-text">${escapeHtml(text)}</span>
    `;
    terminalBody.appendChild(line);
    terminalBody.scrollTop = terminalBody.scrollHeight;
}

function escapeHtml(str) {
    const div = document.createElement('div');
    div.textContent = str;
    return div.innerHTML;
}

function formatDuration(value, isEstimate = false) {
    if (value === null || value === undefined) {
        return isEstimate ? 'Đang ước tính...' : '0 giây';
    }
    const seconds = Math.max(0, Number(value) || 0);
    if (seconds < 60) {
        return `${Math.round(seconds)} giây`;
    }
    const minutes = Math.ceil(seconds / 60);
    if (minutes < 60) {
        return `${minutes} phút`;
    }
    const hours = Math.floor(minutes / 60);
    const rest = minutes % 60;
    return rest ? `${hours} giờ ${rest} phút` : `${hours} giờ`;
}

// ─── Translation Panel ───

function showTranslationPanel(transcriptEn) {
    // Build transcript text with [n] format.
    const lines = transcriptEn.map(seg => `[${seg.idx}] ${seg.text}`).join('\n');
    transcriptDisplay.textContent = lines;
    translationPanel.classList.remove('hidden');
}

copyTranscriptBtn.addEventListener('click', async () => {
    const text = transcriptDisplay.textContent;
    try {
        await navigator.clipboard.writeText(text);
        copyTranscriptBtn.textContent = '✅ Đã copy!';
        copyTranscriptBtn.classList.add('copied');
        setTimeout(() => {
            copyTranscriptBtn.textContent = '📋 Copy';
            copyTranscriptBtn.classList.remove('copied');
        }, 2000);
    } catch {
        // Fallback: select all text.
        const range = document.createRange();
        range.selectNodeContents(transcriptDisplay);
        window.getSelection().removeAllRanges();
        window.getSelection().addRange(range);
    }
});

submitTranslationBtn.addEventListener('click', async () => {
    if (!currentJobId) return;
    const translationText = translationTextarea.value.trim();

    if (!translationText) {
        addTerminalLine(new Date().toLocaleTimeString('vi-VN'), '⚠️ Vui lòng dán bản dịch tiếng Việt trước.', 'error');
        return;
    }

    submitTranslationBtn.disabled = true;
    submitTranslationBtn.querySelector('.btn-text').textContent = 'Đang gửi...';

    try {
        const response = await fetch(`/api/jobs/${currentJobId}/translation`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ translation: translationText }),
        });

        const result = await response.json();
        if (!response.ok) {
            throw new Error(result.detail || 'Lỗi gửi bản dịch');
        }

        addTerminalLine(
            new Date().toLocaleTimeString('vi-VN'),
            `✅ Đã nhận ${result.matched}/${result.total} câu dịch. Tiếp tục pipeline...`,
            'success'
        );

        // Hide translation panel, show progress again.
        translationPanel.classList.add('hidden');
    } catch (err) {
        addTerminalLine(new Date().toLocaleTimeString('vi-VN'), `❌ ${err.message}`, 'error');
    } finally {
        submitTranslationBtn.disabled = false;
        submitTranslationBtn.querySelector('.btn-text').textContent = 'Tiếp tục lồng tiếng';
    }
});

let subtitleChoiceFile = null;

subtitleChoicePickBtn.addEventListener('click', () => subtitleChoiceFileInput.click());

subtitleChoiceFileInput.addEventListener('change', () => {
    const file = subtitleChoiceFileInput.files[0] || null;
    subtitleChoiceFile = file;
    subtitleChoiceFileStatus.textContent = file ? file.name : 'Chưa có tệp nào được chọn';
    subtitleChoiceImportBtn.disabled = !file;
});

subtitleChoiceDownloadBtn.addEventListener('click', async () => {
    if (!currentJobId) return;
    subtitleChoiceDownloadBtn.disabled = true;
    try {
        const formData = new FormData();
        formData.append('choice', 'download_video');
        const response = await fetch(`/api/jobs/${currentJobId}/subtitle-choice`, {
            method: 'POST',
            body: formData,
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || 'Lỗi gửi lựa chọn');
        subtitleChoicePanel.classList.add('hidden');
        addTerminalLine(new Date().toLocaleTimeString('vi-VN'), '✅ Đang tải video để nhận diện giọng nói...', 'success');
    } catch (err) {
        addTerminalLine(new Date().toLocaleTimeString('vi-VN'), `❌ ${err.message}`, 'error');
    } finally {
        subtitleChoiceDownloadBtn.disabled = false;
    }
});

subtitleChoiceImportBtn.addEventListener('click', async () => {
    if (!currentJobId || !subtitleChoiceFile) return;
    subtitleChoiceImportBtn.disabled = true;
    subtitleChoiceImportBtn.querySelector('.btn-text').textContent = 'Đang import...';
    try {
        const formData = new FormData();
        formData.append('choice', 'manual_import');
        formData.append('file', subtitleChoiceFile);
        const response = await fetch(`/api/jobs/${currentJobId}/subtitle-choice`, {
            method: 'POST',
            body: formData,
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || 'Lỗi import phụ đề');
        subtitleChoicePanel.classList.add('hidden');
        addTerminalLine(new Date().toLocaleTimeString('vi-VN'), '✅ Đã import phụ đề thủ công, tiếp tục pipeline...', 'success');
    } catch (err) {
        addTerminalLine(new Date().toLocaleTimeString('vi-VN'), `❌ ${err.message}`, 'error');
    } finally {
        subtitleChoiceImportBtn.disabled = false;
        subtitleChoiceImportBtn.querySelector('.btn-text').textContent = 'Import & tiếp tục';
    }
});

// ─── Screen management ───

function showProgress() {
    const container = document.querySelector('.container');
    if (container) container.classList.add('wide-container');

    formCard.classList.add('hidden');
    progressCard.classList.remove('hidden');
    resultCard.classList.add('hidden');
    errorCard.classList.add('hidden');

    translationPanel.classList.add('hidden');
    translationTextarea.value = '';
    subtitleChoicePanel.classList.add('hidden');
    subtitleChoiceFile = null;
    subtitleChoiceFileStatus.textContent = 'Chưa có tệp nào được chọn';
    subtitleChoiceImportBtn.disabled = true;

    const voiceCastPanel = $('voiceCastPanel');
    if (voiceCastPanel) voiceCastPanel.classList.add('hidden');
    const tableBody = $('voiceCastTableBody');
    if (tableBody) tableBody.innerHTML = '';
    
    const castingCard = $('castingStatusCard');
    if (castingCard) castingCard.classList.add('hidden');

    terminalBody.innerHTML = '';
    addTerminalLine(new Date().toLocaleTimeString('vi-VN'), 'Kết nối thành công. Bắt đầu xử lý...');

    document.querySelectorAll('.pipeline-stage').forEach((el) => {
        el.classList.remove('active', 'completed', 'error');
    });

    progressFill.style.width = '0%';
    progressPercent.textContent = '0%';
    progressMessage.textContent = 'Đang chờ...';
    elapsedTime.textContent = '0 giây';
    etaTime.textContent = 'Đang ước tính...';
}

// Slave `presentationPlayer` to `videoPlayer`: mirrors play/pause/seek/rate,
// snaps back on drift > 0.3s (adapted from extension/udemy-live-sync/sync-controller.js).
function createPresentationSync(master, slave) {
    const DRIFT_THRESHOLD = 0.3;
    const MONITOR_MS = 750;
    let intervalId = null;
    let listeners = [];

    const syncTime = () => { slave.currentTime = master.currentTime; };
    const syncRate = () => { slave.playbackRate = Number(master.playbackRate) || 1; };
    const playSlave = () => { syncRate(); syncTime(); slave.play().catch(() => {}); };
    const pauseSlave = () => { slave.pause(); };
    const correctDrift = () => {
        if (master.paused) {
            if (!slave.paused) pauseSlave();
            return;
        }
        if (Math.abs(slave.currentTime - master.currentTime) > DRIFT_THRESHOLD) syncTime();
        syncRate();
        if (slave.paused) slave.play().catch(() => {});
    };

    function on(el, event, handler) {
        el.addEventListener(event, handler);
        listeners.push([el, event, handler]);
    }

    function attach() {
        on(master, 'play', playSlave);
        on(master, 'playing', playSlave);
        on(master, 'pause', pauseSlave);
        on(master, 'ended', pauseSlave);
        on(master, 'seeking', syncTime);
        on(master, 'seeked', () => { syncTime(); if (!master.paused) playSlave(); });
        on(master, 'ratechange', syncRate);
        on(master, 'timeupdate', correctDrift);
        intervalId = setInterval(correctDrift, MONITOR_MS);
        if (!master.paused) playSlave();
    }

    function detach() {
        listeners.forEach(([el, event, handler]) => el.removeEventListener(event, handler));
        listeners = [];
        if (intervalId) clearInterval(intervalId);
        intervalId = null;
        pauseSlave();
    }

    return { attach, detach };
}

function updateCombinedLink(combinedFile) {
    if (!combinedDownloadLink) return;
    if (combinedFile) {
        const url = `/api/downloads/${encodeURIComponent(combinedFile)}`;
        combinedDownloadLink.href = url;
        combinedDownloadLink.download = combinedFile;
        combinedDownloadLink.classList.remove('hidden');
    } else {
        combinedDownloadLink.classList.add('hidden');
    }
}

function hidePresentationControls() {
    const videoPreview = document.querySelector('.video-preview');
    if (presentationSync) {
        presentationSync.detach();
        presentationSync = null;
    }
    if (videoPreview) videoPreview.classList.remove('presentation-active');
    if (presentationPlayer) {
        presentationPlayer.pause();
        presentationSource.removeAttribute('src');
        presentationPlayer.load();
    }
    [togglePresentationBtn, exportCombinedBtn, combinedDownloadLink].forEach((el) => {
        if (el) el.classList.add('hidden');
    });
    if (togglePresentationBtn) {
        const label = togglePresentationBtn.querySelector('.btn-text');
        if (label) label.textContent = 'Hiện bài trình bày';
    }
    if (combinedPollTimer) {
        clearInterval(combinedPollTimer);
        combinedPollTimer = null;
    }
    currentPresentationJobId = null;
}

if (togglePresentationBtn) {
    togglePresentationBtn.addEventListener('click', () => {
        const videoPreview = document.querySelector('.video-preview');
        const label = togglePresentationBtn.querySelector('.btn-text');
        const isActive = videoPreview && videoPreview.classList.contains('presentation-active');
        if (isActive) {
            if (presentationSync) presentationSync.detach();
            if (videoPreview) videoPreview.classList.remove('presentation-active');
            if (label) label.textContent = 'Hiện bài trình bày';
        } else {
            if (videoPreview) videoPreview.classList.add('presentation-active');
            presentationSync = createPresentationSync(videoPlayer, presentationPlayer);
            presentationSync.attach();
            if (label) label.textContent = 'Ẩn bài trình bày';
        }
    });
}

if (exportCombinedBtn) {
    exportCombinedBtn.addEventListener('click', async () => {
        if (!currentPresentationJobId) return;
        const label = exportCombinedBtn.querySelector('.btn-text');
        exportCombinedBtn.disabled = true;
        if (label) label.textContent = 'Đang xuất video ghép...';

        const pollStatus = async () => {
            try {
                const res = await fetch(`/api/jobs/${currentPresentationJobId}/export-combined`);
                const data = await res.json();
                if (data.status === 'done' && data.combined_file) {
                    if (combinedPollTimer) { clearInterval(combinedPollTimer); combinedPollTimer = null; }
                    updateCombinedLink(data.combined_file);
                    exportCombinedBtn.disabled = false;
                    if (label) label.textContent = 'Xuất video ghép';
                    toast('Đã xuất video ghép!');
                } else if (data.status === 'error') {
                    if (combinedPollTimer) { clearInterval(combinedPollTimer); combinedPollTimer = null; }
                    exportCombinedBtn.disabled = false;
                    if (label) label.textContent = 'Xuất video ghép';
                    toast(data.error || 'Xuất video ghép thất bại.');
                }
            } catch (err) {
                // giu nguyen trang thai dang cho, poll tiep lan sau
            }
        };

        try {
            const res = await fetch(`/api/jobs/${currentPresentationJobId}/export-combined`, { method: 'POST' });
            const data = await res.json();
            if (data.status === 'done' && data.combined_file) {
                updateCombinedLink(data.combined_file);
                exportCombinedBtn.disabled = false;
                if (label) label.textContent = 'Xuất video ghép';
                toast('Đã xuất video ghép!');
            } else if (data.status === 'error') {
                exportCombinedBtn.disabled = false;
                if (label) label.textContent = 'Xuất video ghép';
                toast(data.error || 'Xuất video ghép thất bại.');
            } else {
                combinedPollTimer = setInterval(pollStatus, 2000);
            }
        } catch (err) {
            exportCombinedBtn.disabled = false;
            if (label) label.textContent = 'Xuất video ghép';
            toast('Không gọi được API xuất video ghép.');
        }
    });
}

function showResult(data) {
    const container = document.querySelector('.container');
    if (container) container.classList.remove('wide-container');

    progressCard.classList.add('hidden');
    resultCard.classList.remove('hidden');

    const videoPreview = document.querySelector('.video-preview');
    const isLiveSync = data.output_mode === 'live_sync' && data.live_sync;
    if (liveSyncResult) {
        liveSyncResult.classList.toggle('hidden', !isLiveSync);
    }
    if (videoPreview) {
        videoPreview.classList.toggle('hidden', isLiveSync);
    }
    if (downloadLink) {
        downloadLink.classList.toggle('hidden', isLiveSync);
    }

    if (isLiveSync) {
        const syncId = data.live_sync.sync_id || '';
        if (liveSyncIdText) liveSyncIdText.textContent = syncId;
        if (liveSyncAudioPreview) {
            liveSyncAudioPreview.src = data.live_sync.audio_url || '';
            liveSyncAudioPreview.load();
        }
        if (liveSyncManifestLink) {
            liveSyncManifestLink.href = data.live_sync.manifest_url || '#';
        }
        if (liveSyncUdemyLink) {
            liveSyncUdemyLink.href = data.live_sync.source_url || data.url || '#';
        }
        [srtDownloadLink, assDownloadLink, styledVideoDownloadLink].forEach((el) => {
            if (el) el.classList.add('hidden');
        });
        hidePresentationControls();
        return;
    }

    if (data.output_file) {
        const fileUrl = `/api/downloads/${encodeURIComponent(data.output_file)}`;
        videoSource.src = fileUrl;
        videoPlayer.load();
        downloadLink.href = fileUrl;
        downloadLink.download = data.output_file;

        // Show SRT download link if subtitle was generated
        if (srtDownloadLink) {
            if (data.subtitle_file) {
                const srtUrl = `/api/downloads/${encodeURIComponent(data.subtitle_file)}`;
                srtDownloadLink.href = srtUrl;
                srtDownloadLink.download = data.subtitle_file;
                srtDownloadLink.classList.remove('hidden');
            } else {
                srtDownloadLink.classList.add('hidden');
            }
        }

        // Show .ass download link
        if (assDownloadLink) {
            if (data.subtitle_ass_file) {
                const assUrl = `/api/downloads/${encodeURIComponent(data.subtitle_ass_file)}`;
                assDownloadLink.href = assUrl;
                assDownloadLink.download = data.subtitle_ass_file;
                assDownloadLink.classList.remove('hidden');
            } else {
                assDownloadLink.classList.add('hidden');
            }
        }

        // Show styled video (burn-in) download link
        if (styledVideoDownloadLink) {
            if (data.subtitle_styled_video_file) {
                const styledUrl = `/api/downloads/${encodeURIComponent(data.subtitle_styled_video_file)}`;
                styledVideoDownloadLink.href = styledUrl;
                styledVideoDownloadLink.download = data.subtitle_styled_video_file;
                styledVideoDownloadLink.classList.remove('hidden');
            } else {
                styledVideoDownloadLink.classList.add('hidden');
            }
        }

        // Show presentation-video toggle + export button when available
        if (data.presentation_file) {
            presentationSource.src = `/api/downloads/${encodeURIComponent(data.presentation_file)}`;
            presentationPlayer.load();
            currentPresentationJobId = data.id;
            if (togglePresentationBtn) togglePresentationBtn.classList.remove('hidden');
            if (exportCombinedBtn) exportCombinedBtn.classList.remove('hidden');
            updateCombinedLink(data.combined_file);
        } else {
            hidePresentationControls();
        }
    } else {
        hidePresentationControls();
    }
}

function showError(msg) {
    const container = document.querySelector('.container');
    if (container) container.classList.remove('wide-container');

    formCard.classList.add('hidden');
    progressCard.classList.add('hidden');
    resultCard.classList.add('hidden');
    errorCard.classList.remove('hidden');
    errorMessage.textContent = msg;
}

if (copyLiveSyncIdBtn) {
    copyLiveSyncIdBtn.addEventListener('click', async () => {
        const value = liveSyncIdText ? liveSyncIdText.textContent.trim() : '';
        if (!value || value === '-') return;
        try {
            await navigator.clipboard.writeText(value);
            copyLiveSyncIdBtn.textContent = 'Copied';
            setTimeout(() => {
                copyLiveSyncIdBtn.textContent = 'Copy';
            }, 1500);
        } catch {
            copyLiveSyncIdBtn.textContent = value;
        }
    });
}

function resetToForm() {
    // Close any SSE stream still open for whatever job we're navigating away
    // from — otherwise a late 'complete' event for that job (e.g. the
    // near-immediate one the backend sends right after a cancel request)
    // would still fire on the abandoned listener and snap the UI back to
    // the result/error card moments after the user already returned here.
    if (activeEvtSource) {
        activeEvtSource.close();
        activeEvtSource = null;
    }

    const container = document.querySelector('.container');
    if (container) container.classList.remove('wide-container');

    formCard.classList.remove('hidden');
    progressCard.classList.add('hidden');
    resultCard.classList.add('hidden');
    errorCard.classList.add('hidden');
    urlInput.value = '';
    submitBtn.disabled = false;
    submitBtn.classList.remove('loading');
    currentJobId = null;
    clearActiveJob();

    if ($('previewPanel')) $('previewPanel').classList.add('hidden');
    if (liveSyncAudioPreview) {
        liveSyncAudioPreview.pause();
        liveSyncAudioPreview.removeAttribute('src');
    }
    if (currentPreviewAudio) {
        currentPreviewAudio.pause();
        currentPreviewAudio = null;
    }
    hidePresentationControls();
}

newJobBtn.addEventListener('click', resetToForm);
retryBtn.addEventListener('click', resetToForm);

if (cancelJobBtn) {
    cancelJobBtn.addEventListener('click', async () => {
        if (!currentJobId) return;
        const ok = confirm("Bạn có chắc chắn muốn hủy tiến trình hiện tại và quay lại trang đầu?");
        if (!ok) return;

        // Immediately update UI to let the user know we're going back
        const jobIdToCancel = currentJobId;
        resetToForm();

        // Call cancel API in the background. The user already navigated
        // back to the form (resetToForm() above), so there's no UI left to
        // show a result in — just log so failures are still diagnosable.
        try {
            const res = await fetch(`/api/jobs/${jobIdToCancel}/cancel`, { method: 'POST' });
            if (!res.ok) {
                console.error(`Cancel request failed: HTTP ${res.status}`);
            } else {
                const data = await res.json().catch(() => null);
                if (data && data.status === 'inactive') {
                    console.log(`Job ${jobIdToCancel} was already finished when cancel was requested.`);
                }
            }
        } catch (err) {
            console.error("Lỗi khi gửi yêu cầu hủy job:", err);
        }
    });
}

function courseStatusLabel(status) {
    const labels = {
        pending: 'Dang cho',
        running: 'Dang chay',
        done: 'Da xong',
        error: 'Co loi',
    };
    return labels[status] || status || 'Khong ro';
}

function courseStatusBadge(status) {
    const safeStatus = String(status || 'pending').replace(/[^a-z0-9_-]/gi, '');
    return `<span class="course-status-badge status-${safeStatus}">${escapeHtml(courseStatusLabel(status))}</span>`;
}

function renderCourses(courses) {
    if (!coursesTableBody) return;
    if (!courses || courses.length === 0) {
        coursesTableBody.innerHTML = '<tr><td colspan="7" class="courses-empty">Chua co khoa hoc nao duoc theo doi.</td></tr>';
        return;
    }

    coursesTableBody.innerHTML = '';
    courses.forEach(course => {
        const row = document.createElement('tr');
        const courseId = String(course.course_id || '');
        const status = course.status || 'pending';
        const done = Number(course.done || 0);
        const total = Number(course.total_videos || 0);
        const pending = Number(course.pending || 0);
        const errors = Number(course.error || 0);
        const resumeDisabled = status === 'running' || pending === 0;
        const currentTitle = course.current_lecture_title || '';
        const currentMsg = course.current_message || '';
        const currentLine = currentTitle
            ? `<br><small class="course-current-line">▶ ${escapeHtml(currentTitle)}${currentMsg ? ' — ' + escapeHtml(currentMsg) : ''}</small>`
            : '';

        row.innerHTML = `
            <td>
                <strong>${escapeHtml(course.course_slug || courseId || 'Khoa hoc')}</strong>
                <br><small>${escapeHtml(courseId)}</small>
            </td>
            <td>${total}</td>
            <td>${done}</td>
            <td>${errors}</td>
            <td>${pending}</td>
            <td>${courseStatusBadge(status)}${currentLine}</td>
            <td class="course-actions">
                <button type="button" class="btn-ghost course-action-btn" data-course-action="detail" data-course-id="${escapeHtml(courseId)}">Chi tiet</button>
                <button type="button" class="btn-secondary course-action-btn" data-course-action="resume" data-course-id="${escapeHtml(courseId)}" ${resumeDisabled ? 'disabled' : ''}>Resume</button>
                <button type="button" class="btn-secondary course-action-btn" data-course-action="cancel" data-course-id="${escapeHtml(courseId)}" ${status !== 'running' ? 'disabled' : ''}>Hủy</button>
            </td>
        `;
        if (selectedCourseId && selectedCourseId === courseId) {
            row.classList.add('selected-course-row');
        }
        coursesTableBody.appendChild(row);
    });
}

async function loadCourses() {
    if (!coursesTableBody) return;
    try {
        const response = await fetch('/api/courses');
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.detail || 'Khong tai duoc danh sach khoa hoc');
        }
        renderCourses(data.courses || []);
    } catch (err) {
        coursesTableBody.innerHTML = `<tr><td colspan="7" class="courses-empty">Khong tai duoc danh sach khoa hoc: ${escapeHtml(err.message)}</td></tr>`;
    }
}

function simplifiedJobStatus(status) {
    if (status === 'done' || status === 'error') return status;
    return 'running';
}

function renderRecentJobs(jobsList) {
    if (!recentJobsTableBody) return;
    if (!jobsList || jobsList.length === 0) {
        recentJobsTableBody.innerHTML = '<tr><td colspan="5" class="courses-empty">Chua co job nao.</td></tr>';
        return;
    }

    recentJobsTableBody.innerHTML = '';
    jobsList.forEach(job => {
        const row = document.createElement('tr');
        const badgeStatus = simplifiedJobStatus(job.status);
        const isLive = !!job.is_live;
        const interrupted = !isLive && badgeStatus === 'running';
        const interruptedNote = interrupted
            ? '<br><small class="course-error-text">Bi gian doan (server da khoi dong lai)</small>'
            : '';
        const actionBtns = [];
        if (interrupted) {
            actionBtns.push(`<button type="button" class="btn-secondary job-action-btn" data-job-action="redo" data-job-id="${escapeHtml(job.id)}">Lam lai</button>`);
        } else if (isLive) {
            actionBtns.push(`<button type="button" class="btn-ghost job-action-btn" data-job-action="reconnect" data-job-id="${escapeHtml(job.id)}">Xem tien trinh</button>`);
        }
        if (badgeStatus === 'done' && job.output_file) {
            actionBtns.push(`<button type="button" class="btn-secondary job-action-btn" data-job-action="view" data-job-id="${escapeHtml(job.id)}">▶️ Xem lại</button>`);
        }
        if (!isLive) {
            actionBtns.push(`<button type="button" class="btn-delete-job job-action-btn" data-job-action="delete" data-job-id="${escapeHtml(job.id)}">🗑️ Xóa</button>`);
        }
        const actionBtn = actionBtns.join(' ');
        row.innerHTML = `
            <td><small>${escapeHtml(job.url || '')}</small>${interruptedNote}</td>
            <td>${courseStatusBadge(badgeStatus)}<br><small>${escapeHtml(job.message || '')}</small></td>
            <td>${Number(job.progress || 0)}%</td>
            <td><small>${escapeHtml(job.updated_at || job.created_at || '')}</small></td>
            <td class="course-actions">${actionBtn}</td>
        `;
        recentJobsTableBody.appendChild(row);
    });
}

async function loadRecentJobs() {
    if (!recentJobsTableBody) return;
    try {
        const response = await fetch('/api/jobs/history');
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.detail || 'Khong tai duoc lich su xu ly');
        }
        renderRecentJobs(data.jobs || []);
    } catch (err) {
        recentJobsTableBody.innerHTML = `<tr><td colspan="5" class="courses-empty">Khong tai duoc lich su: ${escapeHtml(err.message)}</td></tr>`;
    }
}

async function redoJob(jobId) {
    try {
        const response = await fetch(`/api/jobs/history/${encodeURIComponent(jobId)}`);
        const snapshot = await response.json();
        if (!response.ok) {
            throw new Error(snapshot.detail || 'Khong lay duoc thong tin job cu');
        }

        const settings = snapshot.settings || {};
        const formData = new FormData();
        formData.append('url', snapshot.source_url || snapshot.url);
        formData.append('use_cache', 'on');
        formData.append('output_mode', settings.output_mode || 'video');
        if (settings.tts_engine) formData.append('tts_engine', settings.tts_engine);
        if (settings.voice) formData.append('voice', settings.voice);
        if (settings.content_mode) formData.append('content_mode', settings.content_mode);
        if (settings.ai_auto) formData.append('ai_auto', 'on');
        if (settings.auto_translate) formData.append('auto_translate', 'on');
        if (settings.create_presentation) formData.append('create_presentation', 'on');
        // Udemy can needs cookies again — reuse whichever cookie_ref the form already has.
        if (typeof currentCookieRef !== 'undefined' && currentCookieRef) {
            formData.append('cookie_ref', currentCookieRef);
        }

        const createResp = await fetch('/api/jobs', { method: 'POST', body: formData });
        const payload = await createResp.json();
        if (!createResp.ok) {
            throw new Error(payload.detail || 'Khong tao duoc job moi');
        }

        currentJobId = payload.id;
        saveActiveJob(payload.id);
        showProgress();
        startSSE(payload.id);
        await loadRecentJobs();
    } catch (err) {
        showError(err.message);
    }
}

async function viewJobAgain(jobId) {
    try {
        const response = await fetch(`/api/jobs/history/${encodeURIComponent(jobId)}`);
        const snapshot = await response.json();
        if (!response.ok) {
            throw new Error(snapshot.detail || 'Khong lay duoc thong tin job');
        }
        showResult(snapshot);
        if (window.uiShell) window.uiShell.goTo('workspace');
        if (resultCard) resultCard.scrollIntoView({ behavior: 'smooth' });
    } catch (err) {
        showError(err.message);
    }
}

async function deleteJobHistory(jobId) {
    if (!confirm('Ban co chac muon xoa job nay? Toan bo du lieu input/output lien quan se bi xoa vinh vien.')) return;

    try {
        const response = await fetch(`/api/jobs/history/${encodeURIComponent(jobId)}/delete`, { method: 'POST' });
        const payload = await response.json();
        if (!response.ok) {
            throw new Error(payload.detail || 'Khong xoa duoc job');
        }
        if (currentJobId === jobId) {
            currentJobId = null;
            clearActiveJob();
            resultCard.classList.add('hidden');
            formCard.classList.remove('hidden');
        }
        await loadRecentJobs();
    } catch (err) {
        toast(err.message || 'Loi khi xoa job.', 'error');
    }
}

if (recentJobsTableBody) {
    recentJobsTableBody.addEventListener('click', (event) => {
        const button = event.target.closest('[data-job-action]');
        if (!button) return;
        const jobId = button.dataset.jobId;
        if (button.dataset.jobAction === 'redo') {
            redoJob(jobId);
        } else if (button.dataset.jobAction === 'reconnect') {
            currentJobId = jobId;
            saveActiveJob(jobId);
            showProgress();
            startSSE(jobId);
        } else if (button.dataset.jobAction === 'view') {
            viewJobAgain(jobId);
        } else if (button.dataset.jobAction === 'delete') {
            deleteJobHistory(jobId);
        }
    });
}

if (refreshRecentJobsBtn) {
    refreshRecentJobsBtn.addEventListener('click', loadRecentJobs);
}

function renderBloomSummary(bloom) {
    if (!bloom || typeof bloom !== 'object') return '';
    return Object.entries(bloom)
        .map(([level, item]) => {
            const percent = Number(item.percent || 0);
            return `<span class="learning-score-bloom">${escapeHtml(level)} ${percent}%</span>`;
        })
        .join(' ');
}

function renderLearningScores(scores) {
    if (!learningScoresTableBody) return;
    if (!scores || scores.length === 0) {
        learningScoresTableBody.innerHTML = '<tr><td colspan="5" class="courses-empty">Chua co bai lam nao.</td></tr>';
        return;
    }
    learningScoresTableBody.innerHTML = '';
    scores.forEach(score => {
        const row = document.createElement('tr');
        const percent = Number(score.percent || 0);
        row.innerHTML = `
            <td><small>${escapeHtml(score.source_url || score.sync_id || '')}</small><br><small>${escapeHtml(score.completed_at || '')}</small></td>
            <td><strong class="learning-score">${percent}%</strong><br><small>${Number(score.score || 0)}/${Number(score.max_score || 0)}</small></td>
            <td>${Number(score.answered_questions || 0)}/${Number(score.total_questions || 0)}</td>
            <td>${renderBloomSummary(score.bloom)}</td>
            <td><small>${escapeHtml(score.final_reflection || '')}</small></td>
        `;
        learningScoresTableBody.appendChild(row);
    });
}

async function loadLearningScores() {
    if (!learningScoresTableBody) return;
    try {
        const response = await fetch('/api/learning/scores');
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.detail || 'Khong tai duoc diem so');
        }
        renderLearningScores(data.scores || []);
    } catch (err) {
        learningScoresTableBody.innerHTML = `<tr><td colspan="5" class="courses-empty">Khong tai duoc diem so: ${escapeHtml(err.message)}</td></tr>`;
    }
}

if (refreshLearningScoresBtn) {
    refreshLearningScoresBtn.addEventListener('click', loadLearningScores);
}

// Event listeners for importing Quiz JSON from Dashboard
const importQuizBtn = $('importQuizBtn');
const importQuizInput = $('importQuizInput');

if (importQuizBtn && importQuizInput) {
    let pendingFileToImport = null;
    let selectedSyncIdForImport = null;

    const modal = $('importQuizSelectModal');
    const select = $('importQuizVideoSelect');
    const cancelBtn = $('importQuizSelectCancelBtn');
    const confirmBtn = $('importQuizSelectConfirmBtn');

    importQuizBtn.addEventListener('click', async () => {
        // Clear variables
        pendingFileToImport = null;
        selectedSyncIdForImport = null;

        // If there is an active job, we use it directly
        if (currentSyncId) {
            selectedSyncIdForImport = currentSyncId;
            importQuizInput.value = '';
            importQuizInput.click();
            return;
        }

        // Otherwise, fetch history to let the user select a video
        try {
            const response = await fetch('/api/jobs/history');
            const data = await response.json();
            if (!response.ok) throw new Error(data.detail || 'Không lấy được lịch sử');

            // Filter for live_sync jobs with a sync_id
            const liveSyncJobs = (data.jobs || []).filter(j => j.output_mode === 'live_sync' && j.live_sync && j.live_sync.sync_id);
            if (liveSyncJobs.length === 0) {
                toast("❌ Không tìm thấy video nào đã được dịch. Vui lòng dịch video trước khi nhập câu hỏi.", 'warning');
                return;
            }

            // Populate select dropdown
            select.innerHTML = '';
            liveSyncJobs.forEach(j => {
                const url = j.url || '';
                const match = url.match(/\/lecture\/(\d+)/);
                const lectureId = match ? match[1] : '';
                const courseMatch = url.match(/\/course\/([^\/]+)/);
                const courseSlug = courseMatch ? courseMatch[1] : '';
                const displayName = courseSlug ? `${courseSlug} - Bài ${lectureId || j.id}` : url;

                const opt = document.createElement('option');
                opt.value = j.live_sync.sync_id;
                opt.textContent = `${displayName} (${j.live_sync.sync_id})`;
                select.appendChild(opt);
            });

            // Show modal
            modal.classList.remove('hidden');
        } catch (err) {
            toast(`❌ Lỗi: ${err.message}`, 'error');
        }
    });

    if (cancelBtn) {
        cancelBtn.addEventListener('click', () => {
            modal.classList.add('hidden');
        });
    }

    if (confirmBtn) {
        confirmBtn.addEventListener('click', () => {
            selectedSyncIdForImport = select.value;
            modal.classList.add('hidden');
            if (selectedSyncIdForImport) {
                importQuizInput.value = '';
                importQuizInput.click();
            }
        });
    }

    importQuizInput.addEventListener('change', async (e) => {
        const file = e.target.files[0];
        if (!file) return;

        const reader = new FileReader();
        reader.onload = async (event) => {
            try {
                const quizPlan = JSON.parse(event.target.result);
                
                // Determine target sync_id (either active job or selected from modal)
                const targetSyncId = selectedSyncIdForImport || currentSyncId;
                if (!targetSyncId) {
                    throw new Error("Không xác định được sync_id cho video. Vui lòng chọn bài học.");
                }

                // Call endpoint with resolved targetSyncId
                const response = await fetch(`/api/live-sync/${encodeURIComponent(targetSyncId)}/quiz/import`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(quizPlan)
                });
                const result = await response.json();
                if (!response.ok) {
                    throw new Error(result.detail || 'Lỗi kiểm tra tính hợp lệ của bộ câu hỏi');
                }
                toast(`✅ Import thành công bộ câu hỏi cho sync_id: ${result.plan.sync_id} (${result.plan.question_count} câu hỏi).`, 'success');
                loadLearningScores();
            } catch (err) {
                toast(`❌ Lỗi import: ${err.message}`, 'error');
            }
        };
        reader.readAsText(file);
    });
}

// Event listeners for importing Quiz JSON during manual translation
if (importQuizTranslationBtn && importQuizTranslationInput && importQuizTranslationStatus) {
    importQuizTranslationBtn.addEventListener('click', () => {
        importQuizTranslationInput.value = '';
        importQuizTranslationInput.click();
    });

    importQuizTranslationInput.addEventListener('change', async (e) => {
        const file = e.target.files[0];
        if (!file) return;

        importQuizTranslationStatus.textContent = `Đang đọc: ${file.name}`;
        const reader = new FileReader();
        reader.onload = async (event) => {
            try {
                const quizPlan = JSON.parse(event.target.result);
                
                // Determine target sync_id (use active job's sync_id if available, otherwise fallback to currentJobId)
                const targetSyncId = currentSyncId || currentJobId;
                if (!targetSyncId) {
                    throw new Error("Không xác định được sync_id hoặc job hiện tại. Vui lòng thử lại.");
                }

                const response = await fetch(`/api/live-sync/${encodeURIComponent(targetSyncId)}/quiz/import`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(quizPlan)
                });
                const result = await response.json();
                if (!response.ok) {
                    throw new Error(result.detail || 'Lỗi kiểm tra tính hợp lệ của bộ câu hỏi');
                }
                importQuizTranslationStatus.innerHTML = `✅ Đã import thành công <strong>${result.plan.question_count} câu hỏi</strong>`;
                importQuizTranslationStatus.style.color = '#10b981';
                loadLearningScores();
            } catch (err) {
                importQuizTranslationStatus.textContent = `❌ Lỗi: ${err.message}`;
                importQuizTranslationStatus.style.color = '#ef4444';
            }
        };
        reader.readAsText(file);
    });
}

function renderCourseDetail(course) {
    if (!courseDetailPanel || !courseDetailTitle || !courseDetailTableBody) return;

    const lectures = course.lectures || [];
    const done = lectures.filter(item => item.status === 'done').length;
    courseDetailTitle.textContent = `${course.course_slug || course.course_id}: ${done}/${lectures.length} video`;

    if (courseDetailCurrentStep) {
        const running = lectures.find(item => item.status === 'running');
        if (running) {
            const label = running.title || running.lecture_id || 'Bai hoc';
            const msg = running.current_message || 'Dang xu ly...';
            courseDetailCurrentStep.textContent = `▶ Dang xu ly: ${label} — ${msg}`;
            courseDetailCurrentStep.classList.remove('hidden');
        } else {
            courseDetailCurrentStep.textContent = '';
            courseDetailCurrentStep.classList.add('hidden');
        }
    }

    courseDetailTableBody.innerHTML = '';
    lectures.forEach(lecture => {
        const row = document.createElement('tr');
        const links = [];
        if (lecture.manifest_url) {
            links.push(`<a href="${escapeHtml(lecture.manifest_url)}" target="_blank" rel="noreferrer">Manifest</a>`);
        }
        if (lecture.audio_url) {
            links.push(`<a href="${escapeHtml(lecture.audio_url)}" target="_blank" rel="noreferrer">Audio</a>`);
        }
        if (lecture.url) {
            links.push(`<a href="${escapeHtml(lecture.url)}" target="_blank" rel="noreferrer">Udemy</a>`);
        }
        const liveLine = lecture.status === 'running' && lecture.current_message
            ? `<br><small class="course-current-line">${escapeHtml(lecture.current_message)}</small>`
            : '';
        row.innerHTML = `
            <td>${escapeHtml(lecture.order || '')}</td>
            <td>
                <strong>${escapeHtml(lecture.title || lecture.lecture_id || 'Bai hoc')}</strong>
                ${liveLine}
                ${lecture.error ? `<br><small class="course-error-text">${escapeHtml(lecture.error)}</small>` : ''}
            </td>
            <td>${courseStatusBadge(lecture.status || 'pending')}</td>
            <td class="course-links">${links.join(' · ')}</td>
        `;
        if (lecture.status === 'running') {
            row.classList.add('course-row-running');
        }
        courseDetailTableBody.appendChild(row);
    });

    courseDetailPanel.classList.remove('hidden');
}

async function loadCourseDetail(courseId) {
    if (!courseId) return;
    selectedCourseId = String(courseId);
    try {
        const response = await fetch(`/api/courses/${encodeURIComponent(selectedCourseId)}`);
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.detail || 'Khong tai duoc chi tiet khoa hoc');
        }
        renderCourseDetail(data);
    } catch (err) {
        if (courseDetailPanel && courseDetailTitle && courseDetailTableBody) {
            courseDetailTitle.textContent = 'Khong tai duoc chi tiet khoa hoc';
            courseDetailTableBody.innerHTML = `<tr><td colspan="4" class="courses-empty">${escapeHtml(err.message)}</td></tr>`;
            courseDetailPanel.classList.remove('hidden');
        }
    }
}

function setCourseResumeStatus(message, type = '') {
    if (!courseResumeStatus) return;
    courseResumeStatus.textContent = message || '';
    courseResumeStatus.classList.remove('course-resume-ok', 'course-resume-error');
    if (type === 'success') courseResumeStatus.classList.add('course-resume-ok');
    if (type === 'error') courseResumeStatus.classList.add('course-resume-error');
}

async function resumeSelectedCourse(courseId = selectedCourseId) {
    if (!courseId) return;
    const targetCourseId = String(courseId);
    if (resumeCourseBtn) resumeCourseBtn.disabled = true;
    setCourseResumeStatus('Da gui yeu cau, dang cho server xac nhan...');
    try {
        const response = await fetch(`/api/courses/${encodeURIComponent(targetCourseId)}/resume`, {
            method: 'POST',
        });
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.detail || 'Khong resume duoc khoa hoc');
        }
        selectedCourseId = targetCourseId;
        setCourseResumeStatus('Da nhan, dang tiep tuc xu ly...', 'success');
        await loadCourses();
        await loadCourseDetail(targetCourseId);
    } catch (err) {
        setCourseResumeStatus(err.message, 'error');
    } finally {
        if (resumeCourseBtn) resumeCourseBtn.disabled = false;
    }
}

async function cancelSelectedCourseBatch(courseId) {
    if (!courseId) return;
    const targetCourseId = String(courseId);
    try {
        const response = await fetch(`/api/courses/${encodeURIComponent(targetCourseId)}/batch/cancel`, {
            method: 'POST',
        });
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.detail || 'Khong huy duoc tien trinh khoa hoc');
        }
        setCourseResumeStatus(data.message || 'Da gui yeu cau huy.', 'success');
        await loadCourses();
    } catch (err) {
        setCourseResumeStatus(err.message, 'error');
    }
}

if (coursesTableBody) {
    coursesTableBody.addEventListener('click', (event) => {
        const button = event.target.closest('[data-course-action]');
        if (!button) return;
        const courseId = button.dataset.courseId;
        if (button.dataset.courseAction === 'detail') {
            loadCourseDetail(courseId);
        } else if (button.dataset.courseAction === 'resume') {
            resumeSelectedCourse(courseId);
        } else if (button.dataset.courseAction === 'cancel') {
            cancelSelectedCourseBatch(courseId);
        }
    });
}

if (refreshCoursesBtn) {
    refreshCoursesBtn.addEventListener('click', loadCourses);
}

if (resumeCourseBtn) {
    resumeCourseBtn.addEventListener('click', () => resumeSelectedCourse());
}

loadCourses();
setInterval(loadCourses, COURSE_POLL_MS);
setInterval(() => {
    if (selectedCourseId && courseDetailPanel && !courseDetailPanel.classList.contains('hidden')) {
        loadCourseDetail(selectedCourseId);
    }
}, COURSE_POLL_MS);

loadRecentJobs();
setInterval(loadRecentJobs, COURSE_POLL_MS);
loadLearningScores();
setInterval(loadLearningScores, COURSE_POLL_MS);

async function restoreActiveJob() {
    const jobId = loadActiveJobId();
    if (!jobId) return;
    try {
        const response = await fetch(`/api/jobs/${jobId}`);
        if (!response.ok) {
            // 404 = server restarted and lost the job, or some other fetch error.
            clearActiveJob();
            return;
        }
        const data = await response.json();
        if (data.status === 'done' || data.status === 'error') {
            clearActiveJob();
            return;
        }
        currentJobId = jobId;
        showProgress();
        updateProgress(data);
        startSSE(jobId);
    } catch (err) {
        console.warn('Khong khoi phuc duoc job dang chay', err);
    }
}
restoreActiveJob();

urlInput.addEventListener('focus', async () => {
    if (urlInput.value) return;
    try {
        const text = await navigator.clipboard.readText();
        if (text && text.includes('udemy.com')) {
            urlInput.value = text;
            urlInput.select();
        }
    } catch {
        // Clipboard access denied.
    }
});

checkCookieStatus();

// ─── Drama Voice Cast Review Panel ───

function showVoiceCastPanel(voiceCast, voices) {
    const tableBody = $('voiceCastTableBody');
    if (!tableBody) return;
    tableBody.innerHTML = '';

    const entries = voiceCast.entries || [];
    entries.forEach(entry => {
        const row = document.createElement('tr');
        row.style.borderBottom = '1px solid #374151';
        row.style.height = '48px';

        // Code/ID
        const tdId = document.createElement('td');
        tdId.style.padding = '10px';
        tdId.textContent = entry.character_id;
        row.appendChild(tdId);

        // Name
        const tdName = document.createElement('td');
        tdName.style.padding = '10px';
        tdName.innerHTML = `<strong>${escapeHtml(entry.name || entry.character_id)}</strong>`;
        row.appendChild(tdName);

        // Gender & Age
        const tdGender = document.createElement('td');
        tdGender.style.padding = '10px';
        tdGender.textContent = `${entry.gender === 'male' ? 'Nam' : 'Nữ'} / ${entry.age === 'child' ? 'Trẻ con' : (entry.age === 'elderly' ? 'Người già' : 'Người lớn')}`;
        row.appendChild(tdGender);

        // Voice selection dropdown
        const tdVoice = document.createElement('td');
        tdVoice.style.padding = '10px';
        const select = document.createElement('select');
        select.className = 'cast-voice-select';
        select.dataset.characterId = entry.character_id;
        select.style.background = '#1f2937';
        select.style.border = '1px solid #4b5563';
        select.style.borderRadius = '4px';
        select.style.color = '#fff';
        select.style.padding = '4px 8px';

        // Add voices to the dropdown
        const activeVoices = voices.length ? voices : gVoices;
        activeVoices.forEach(v => {
            const opt = document.createElement('option');
            opt.value = v.name;
            const gender = v.gender === 'nam' ? '♂' : '♀';
            opt.textContent = `${gender} ${v.name}${v.description ? ' — ' + v.description : ''}`;
            if (v.name === entry.voice_name) {
                opt.selected = true;
            }
            select.appendChild(opt);
        });
        tdVoice.appendChild(select);
        row.appendChild(tdVoice);

        // Confidence
        const tdConf = document.createElement('td');
        tdConf.style.padding = '10px';
        tdConf.style.textAlign = 'right';
        const confPercent = Math.round((entry.confidence || 1.0) * 100);
        tdConf.textContent = `${confPercent}%`;
        row.appendChild(tdConf);

        tableBody.appendChild(row);
    });

    $('voiceCastPanel').classList.remove('hidden');
}

const submitVoiceCastBtn = $('submitVoiceCastBtn');
if (submitVoiceCastBtn) {
    submitVoiceCastBtn.addEventListener('click', async () => {
        if (!currentJobId) return;

        const selects = document.querySelectorAll('.cast-voice-select');
        const overrides = {};
        selects.forEach(sel => {
            const charId = sel.dataset.characterId;
            const voiceVal = sel.value;
            overrides[charId] = voiceVal;
        });

        submitVoiceCastBtn.disabled = true;
        submitVoiceCastBtn.querySelector('.btn-text').textContent = 'Đang gửi...';

        try {
            const response = await fetch(`/api/jobs/${currentJobId}/voice-cast`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ overrides }),
            });

            const result = await response.json();
            if (!response.ok) {
                throw new Error(result.detail || 'Lỗi gửi phân vai');
            }

            addTerminalLine(
                new Date().toLocaleTimeString('vi-VN'),
                `✅ Đã cập nhật giọng nói. Tiếp tục pipeline...`,
                'success'
            );

            // Hide voice cast panel
            $('voiceCastPanel').classList.add('hidden');
        } catch (err) {
            addTerminalLine(new Date().toLocaleTimeString('vi-VN'), `❌ ${err.message}`, 'error');
        } finally {
            submitVoiceCastBtn.disabled = false;
            submitVoiceCastBtn.querySelector('.btn-text').textContent = 'Xác nhận & Tiếp tục';
        }
    });
}

function updateCastingStatusCard(voiceCast) {
    const card = $('castingStatusCard');
    const summaryText = $('castingSummaryText');
    const tableBody = $('castingStatusTableBody');
    if (!card || !tableBody) return;

    const entries = voiceCast.entries || [];
    if (entries.length === 0) {
        card.classList.add('hidden');
        return;
    }

    summaryText.textContent = voiceCast.summary || '';
    tableBody.innerHTML = '';

    entries.forEach(entry => {
        const row = document.createElement('tr');
        row.style.borderBottom = '1px solid #1f2937';

        // Character Name & ID
        const tdChar = document.createElement('td');
        tdChar.style.padding = '8px 10px';
        tdChar.innerHTML = `<strong>${escapeHtml(entry.name || entry.character_id)}</strong><br><small style="color: #6868a0; font-size: 11px;">${escapeHtml(entry.character_id)}</small>`;
        row.appendChild(tdChar);

        // Features (Gender & Age)
        const tdFeatures = document.createElement('td');
        tdFeatures.style.padding = '8px 10px';
        
        let gender = 'Chưa rõ';
        if (entry.gender === 'male') gender = 'Nam';
        else if (entry.gender === 'female') gender = 'Nữ';
        
        let age = 'Chưa rõ';
        const aVal = entry.age || entry.age_range;
        if (aVal === 'young' || aVal === 'child') age = 'Trẻ';
        else if (aVal === 'adult') age = 'Lớn';
        else if (aVal === 'mature' || aVal === 'elderly') age = 'Già';

        tdFeatures.textContent = `${gender} / ${age}`;
        row.appendChild(tdFeatures);

        // Voice Name
        const tdVoice = document.createElement('td');
        tdVoice.style.padding = '8px 10px';
        tdVoice.innerHTML = `<span style="color: #10b981; font-weight: 500;">🔊 ${escapeHtml(entry.voice_name)}</span>`;
        row.appendChild(tdVoice);

        // Match reasons and score
        const tdMatch = document.createElement('td');
        tdMatch.style.padding = '8px 10px';
        tdMatch.style.textAlign = 'right';
        const score = entry.match_score ? Math.round(entry.match_score) : 100;
        const reasons = (entry.match_reasons || []).join(', ');
        tdMatch.innerHTML = `<strong style="color: #a78bfa;">${score}</strong><br><small style="color: #6868a0; font-size: 11px;" title="${escapeHtml(reasons)}">${escapeHtml(reasons || 'Fallback / Ghì đè')}</small>`;
        row.appendChild(tdMatch);

        tableBody.appendChild(row);
    });

    card.classList.remove('hidden');
}


// ═══════════════════════════════════════════════
//   Voice Audition & Preview Panel Logic
// ═══════════════════════════════════════════════
let previewSessionId = null;
let currentPreviewAudio = null;
let currentAuditionPlayingBtn = null;

// Debounce helper
let initPreviewTimeout = null;
function debouncedInitPreview(url) {
    clearTimeout(initPreviewTimeout);
    initPreviewTimeout = setTimeout(() => {
        initVoiceAudition(url);
    }, 1200);
}

const isUdemyLink = (v) => /(^|\.)udemy\.com\//i.test(v);
const isValidLink = (v) => isYoutubeLink(v) || isUdemyLink(v) || isFacebookLink(v) || isInstagramLink(v);

// Add event listener to urlInput
urlInput.addEventListener('input', () => {
    const val = urlInput.value.trim();
    if (isValidLink(val)) {
        debouncedInitPreview(val);
    } else {
        const previewPanel = $('previewPanel');
        if (previewPanel) previewPanel.classList.add('hidden');
    }
});

async function initVoiceAudition(url) {
    const previewPanel = $('previewPanel');
    if (!previewPanel) return;

    previewPanel.classList.remove('hidden');
    previewPanel.classList.add('loading-state');

    // Stop current playing audio
    if (currentPreviewAudio) {
        currentPreviewAudio.pause();
        currentPreviewAudio = null;
    }
    if (currentAuditionPlayingBtn) {
        currentAuditionPlayingBtn.textContent = 'Nghe thử';
        currentAuditionPlayingBtn.disabled = false;
        currentAuditionPlayingBtn = null;
    }

    // Prepare FormData with cookies
    const formData = new FormData();
    formData.append('url', url);
    if (cookiesInput.files.length > 0) {
        formData.append('cookies', cookiesInput.files[0]);
    } else if (currentCookieRef) {
        formData.append('cookie_ref', currentCookieRef);
    }

    try {
        const res = await fetch('/api/preview/init', {
            method: 'POST',
            body: formData
        });
        if (!res.ok) {
            const err = await res.json();
            throw new Error(err.detail || 'Không thể khởi tạo phiên thử giọng.');
        }

        const data = await res.json();
        previewSessionId = data.session_id;

        // Render subtitles preview
        const subContainer = $('previewSubtextContainer');
        if (subContainer) {
            subContainer.innerHTML = '';
            data.segments.forEach(seg => {
                const pair = document.createElement('div');
                pair.className = 'preview-sub-pair';
                pair.innerHTML = `
                    <div class="preview-sub-en">🇬🇧 English: ${escapeHtml(seg.text)}</div>
                    <div class="preview-sub-vi">🇻🇳 Tiếng Việt: ${escapeHtml(seg.translation)}</div>
                `;
                subContainer.appendChild(pair);
            });
        }

        // Setup original audio player
        const originalAudio = $('previewOriginalAudio');
        if (originalAudio) {
            originalAudio.src = data.original_audio_url;
            originalAudio.load();
        }

        // Render preset voices list
        renderPresetVoicesAudition();

        // Setup Clone Voice action
        setupCloneVoiceAudition();

    } catch (err) {
        console.error('[PREVIEW]', err);
        previewPanel.classList.add('hidden');
    } finally {
        previewPanel.classList.remove('loading-state');
    }
}

function renderPresetVoicesAudition() {
    const grid = $('auditionGridPresets');
    if (!grid) return;
    grid.innerHTML = '';

    gVoices.forEach(voice => {
        const item = document.createElement('div');
        item.className = 'audition-item';
        const gender = voice.gender === 'nam' ? '♂ Nam' : '♀ Nữ';
        
        const isCurrentlySelected = voiceSelect && voiceSelect.value === voice.name && !cloneVoiceCheck.checked;
        const deleteBtnHtml = voice.is_custom ? 
            `<button type="button" class="btn-delete-voice" data-voice="${escapeHtml(voice.name)}">🗑️ Xóa</button>` : '';

        item.innerHTML = `
            <div class="audition-info">
                <div class="audition-name">${gender} - ${escapeHtml(voice.name)}</div>
                <div class="audition-desc">${escapeHtml(voice.description || 'Giọng preset')}</div>
            </div>
            <div class="audition-actions">
                ${deleteBtnHtml}
                <button type="button" class="btn-audition" data-voice="${escapeHtml(voice.name)}">Nghe thử</button>
                <button type="button" class="btn-select-voice ${isCurrentlySelected ? 'selected-voice' : 'btn-ghost'}" data-voice="${escapeHtml(voice.name)}">
                    ${isCurrentlySelected ? 'Đã chọn' : 'Chọn'}
                </button>
            </div>
        `;

        // Nghe thử
        const btnAudition = item.querySelector('.btn-audition');
        btnAudition.addEventListener('click', () => auditionVoice(voice.name, false, btnAudition));

        // Chọn giọng
        const btnSelect = item.querySelector('.btn-select-voice');
        btnSelect.addEventListener('click', () => selectAuditionVoice(voice.name, false, btnSelect));

        // Xóa giọng
        if (voice.is_custom) {
            const btnDelete = item.querySelector('.btn-delete-voice');
            btnDelete.addEventListener('click', () => deleteCustomVoice(voice.name));
        }

        grid.appendChild(item);
    });
}

function setupCloneVoiceAudition() {
    const btnAuditionClone = $('btnAuditionClone');
    const btnSelectClone = $('btnSelectClone');

    if (!btnAuditionClone || !btnSelectClone) return;

    // Reset classes
    btnSelectClone.className = 'btn-select-voice btn-ghost';
    btnSelectClone.textContent = 'Chọn';
    if (cloneVoiceCheck && cloneVoiceCheck.checked) {
        btnSelectClone.className = 'btn-select-voice selected-voice';
        btnSelectClone.textContent = 'Đã chọn';
    }

    // Unbind previous by replacing nodes
    const newBtnAudition = btnAuditionClone.cloneNode(true);
    const newBtnSelect = btnSelectClone.cloneNode(true);
    btnAuditionClone.parentNode.replaceChild(newBtnAudition, btnAuditionClone);
    btnSelectClone.parentNode.replaceChild(newBtnSelect, btnSelectClone);

    newBtnAudition.addEventListener('click', () => auditionVoice(null, true, newBtnAudition));
    newBtnSelect.addEventListener('click', () => selectAuditionVoice(null, true, newBtnSelect));
}

async function auditionVoice(voiceName, isClone, clickedButton) {
    if (!previewSessionId) return;

    // Stop current playing audio
    if (currentPreviewAudio) {
        currentPreviewAudio.pause();
        currentPreviewAudio = null;
    }

    if (currentAuditionPlayingBtn) {
        currentAuditionPlayingBtn.textContent = 'Nghe thử';
        currentAuditionPlayingBtn.disabled = false;
    }

    clickedButton.disabled = true;
    clickedButton.textContent = 'Đang tạo...';
    currentAuditionPlayingBtn = clickedButton;

    try {
        const res = await fetch('/api/preview/synthesize', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                session_id: previewSessionId,
                voice_name: voiceName,
                clone_voice: isClone,
                tts_engine: 'vieneu'
            })
        });

        if (!res.ok) {
            const err = await res.json();
            throw new Error(err.detail || 'Không thể tạo âm thanh nghe thử.');
        }

        const data = await res.json();
        clickedButton.textContent = '▶ Đang phát';

        // Play the audio
        const audio = new Audio(data.audio_url);
        currentPreviewAudio = audio;
        
        audio.onended = () => {
            clickedButton.textContent = 'Nghe thử';
            clickedButton.disabled = false;
            currentPreviewAudio = null;
            currentAuditionPlayingBtn = null;
        };

        audio.onerror = () => {
            clickedButton.textContent = 'Lỗi phát';
            clickedButton.disabled = false;
            currentPreviewAudio = null;
            currentAuditionPlayingBtn = null;
        };

        await audio.play();

    } catch (err) {
        toast(err.message || 'Lỗi khi tạo audio thử giọng.', 'error');
        clickedButton.textContent = 'Thử lại';
        clickedButton.disabled = false;
        currentAuditionPlayingBtn = null;
    }
}

function selectAuditionVoice(voiceName, isClone, clickedButton) {
    // Reset all selection buttons on UI
    document.querySelectorAll('.btn-select-voice').forEach(btn => {
        btn.className = 'btn-select-voice btn-ghost';
        btn.textContent = 'Chọn';
    });

    clickedButton.className = 'btn-select-voice selected-voice';
    clickedButton.textContent = 'Đã chọn';

    if (isClone) {
        if (cloneVoiceCheck) cloneVoiceCheck.checked = true;
        if (voiceSelect) voiceSelect.value = ''; // default
    } else {
        if (cloneVoiceCheck) cloneVoiceCheck.checked = false;
        if (voiceSelect) voiceSelect.value = voiceName;
    }
}


// ═══════════════════════════════════════════════
//   Voice Extractor Modal & Logic
// ═══════════════════════════════════════════════
const btnOpenExtractor = $('btnOpenExtractor');
const voiceExtractorModal = $('voiceExtractorModal');
const btnCancelExtractor = $('btnCancelExtractor');
const btnStartExtractor = $('btnStartExtractor');
const btnSaveExtractor = $('btnSaveExtractor');
const extractorUrl = $('extractorUrl');
const extractorName = $('extractorName');
const extractorGender = $('extractorGender');
const extractorDesc = $('extractorDesc');
const extractorProgressSection = $('extractorProgressSection');
const extractorLoader = $('extractorLoader');
const extractorPreviewSection = $('extractorPreviewSection');
const extractorPreviewAudio = $('extractorPreviewAudio');
const extractorPreviewText = $('extractorPreviewText');

let tempSessionId = null;

if (btnOpenExtractor && voiceExtractorModal) {
    btnOpenExtractor.addEventListener('click', () => {
        voiceExtractorModal.classList.remove('hidden');
        resetExtractorModal();
    });
}

if (btnCancelExtractor && voiceExtractorModal) {
    btnCancelExtractor.addEventListener('click', () => {
        voiceExtractorModal.classList.add('hidden');
        if (extractorPreviewAudio) extractorPreviewAudio.pause();
    });
}

function resetExtractorModal() {
    extractorUrl.value = '';
    extractorName.value = '';
    extractorDesc.value = '';
    extractorProgressSection.classList.add('hidden');
    if (extractorLoader) extractorLoader.style.display = 'none';
    extractorPreviewSection.classList.add('hidden');
    btnStartExtractor.classList.remove('hidden');
    btnSaveExtractor.classList.add('hidden');
    btnStartExtractor.disabled = false;
    btnStartExtractor.textContent = 'Trích xuất';
    tempSessionId = null;

    // Reset steps
    ['step-download', 'step-clean', 'step-encode', 'step-preview'].forEach(id => {
        const el = $(id);
        if (el) {
            el.className = 'step-pending';
        }
    });
}

if (btnStartExtractor) {
    btnStartExtractor.addEventListener('click', async () => {
        const url = extractorUrl.value.trim();
        const name = extractorName.value.trim();
        
        if (!url || !name) {
            toast('Vui lòng điền đầy đủ Link YouTube và Tên giọng nói.', 'warning');
            return;
        }

        btnStartExtractor.disabled = true;
        btnStartExtractor.textContent = 'Đang xử lý...';
        extractorProgressSection.classList.remove('hidden');
        if (extractorLoader) extractorLoader.style.display = 'block';

        // Start progress steps visual simulation
        let step = 1;
        updateStepState('step-download', 'running');

        const simulateInterval = setInterval(() => {
            if (step === 1) {
                updateStepState('step-download', 'done');
                updateStepState('step-clean', 'running');
                step = 2;
            } else if (step === 2) {
                updateStepState('step-clean', 'done');
                updateStepState('step-encode', 'running');
                step = 3;
            } else if (step === 3) {
                updateStepState('step-encode', 'done');
                updateStepState('step-preview', 'running');
                step = 4;
            }
        }, 5000);

        try {
            const formData = new FormData();
            formData.append('url', url);
            
            // Check for cookies
            if (cookiesInput && cookiesInput.files.length > 0) {
                formData.append('cookies', cookiesInput.files[0]);
            } else if (currentCookieRef) {
                formData.append('cookie_ref', currentCookieRef);
            }

            const res = await fetch('/api/voices/extract', {
                method: 'POST',
                body: formData
            });

            clearInterval(simulateInterval);

            if (!res.ok) {
                const err = await res.json();
                throw new Error(err.detail || 'Không thể trích xuất giọng nói.');
            }

            const data = await res.json();
            tempSessionId = data.temp_session_id;

            // Mark all steps as done
            ['step-download', 'step-clean', 'step-encode', 'step-preview'].forEach(id => {
                updateStepState(id, 'done');
            });

            if (extractorLoader) extractorLoader.style.display = 'none';

            // Show preview
            extractorPreviewSection.classList.remove('hidden');
            extractorPreviewAudio.src = data.preview_audio_url;
            extractorPreviewAudio.load();
            extractorPreviewText.textContent = data.preview_text;

            // Show save actions
            btnStartExtractor.classList.add('hidden');
            btnSaveExtractor.classList.remove('hidden');
            btnSaveExtractor.disabled = false;
            btnSaveExtractor.textContent = 'Lưu vào thư viện';

        } catch (err) {
            clearInterval(simulateInterval);
            if (extractorLoader) extractorLoader.style.display = 'none';
            btnStartExtractor.disabled = false;
            btnStartExtractor.textContent = 'Thử lại';
            
            // Mark running step as error
            if (step === 1) updateStepState('step-download', 'error');
            else if (step === 2) updateStepState('step-clean', 'error');
            else if (step === 3) updateStepState('step-encode', 'error');
            else if (step === 4) updateStepState('step-preview', 'error');

            toast(err.message || 'Lỗi khi trích xuất giọng nói.', 'error');
        }
    });
}

function updateStepState(stepId, state) {
    const el = $(stepId);
    if (!el) return;
    if (state === 'running') {
        el.className = 'step-running';
    } else if (state === 'done') {
        el.className = 'step-done';
    } else if (state === 'error') {
        el.className = 'step-error';
    } else {
        el.className = 'step-pending';
    }
}

if (btnSaveExtractor) {
    btnSaveExtractor.addEventListener('click', async () => {
        const name = extractorName.value.trim();
        const gender = extractorGender.value;
        const desc = extractorDesc.value.trim();

        if (!tempSessionId || !name) return;

        btnSaveExtractor.disabled = true;
        btnSaveExtractor.textContent = 'Đang lưu...';

        try {
            const res = await fetch('/api/voices/save', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    temp_session_id: tempSessionId,
                    name: name,
                    gender: gender,
                    description: desc
                })
            });

            if (!res.ok) {
                const err = await res.json();
                throw new Error(err.detail || 'Không thể lưu giọng nói.');
            }

            // Close modal
            voiceExtractorModal.classList.add('hidden');
            if (extractorPreviewAudio) extractorPreviewAudio.pause();

            // Reload dropdown
            await loadVoices();

            // Select it in form
            if (voiceSelect) {
                voiceSelect.value = name;
            }

            toast(`Đã lưu giọng nói '${name}' thành công và cấu hình cho dự án!`, 'success');

        } catch (err) {
            btnSaveExtractor.disabled = false;
            btnSaveExtractor.textContent = 'Lưu vào thư viện';
            toast(err.message || 'Lỗi khi lưu giọng nói.', 'error');
        }
    });
}

async function deleteCustomVoice(voiceName) {
    if (!confirm(`Bạn có chắc muốn xóa giọng '${voiceName}' khỏi thư viện?`)) return;

    try {
        const res = await fetch('/api/voices/delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name: voiceName })
        });

        if (!res.ok) {
            const err = await res.json();
            throw new Error(err.detail || 'Không thể xóa giọng nói.');
        }

        // Reload voice dropdown and audition grid
        await loadVoices();
        
        // Re-render Audition Grid if it's open
        renderPresetVoicesAudition();
        
        toast(`Đã xóa giọng '${voiceName}' thành công.`, 'success');
    } catch (err) {
        toast(err.message || 'Lỗi khi xóa giọng nói.', 'error');
    }
}

// ── Toast bridge: ui.js cung cấp window.__toast; fallback alert nếu shell chưa load ──
function toast(msg, type) {
    if (window.__toast) window.__toast(msg, type);
    else alert(msg);
}
