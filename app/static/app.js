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
const linkedinSubsZipBtn = $('linkedinSubsZipBtn');
const linkedinSubsZipStatus = $('linkedinSubsZipStatus');
const linkedinTranslateExportBtn = $('linkedinTranslateExportBtn');
const linkedinTranslateExportStatus = $('linkedinTranslateExportStatus');
const linkedinTranslateExportOutput = $('linkedinTranslateExportOutput');
const linkedinTranslateExportActions = $('linkedinTranslateExportActions');
const linkedinTranslateCopyBtn = $('linkedinTranslateCopyBtn');
const linkedinTranslateImportInput = $('linkedinTranslateImportInput');
const linkedinTranslateImportBtn = $('linkedinTranslateImportBtn');
const linkedinTranslateImportStatus = $('linkedinTranslateImportStatus');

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
const importPresentationBtn = $('importPresentationBtn');
const importPresentationInput = $('importPresentationInput');
const exportCombinedBtn = $('exportCombinedBtn');
const youtubeUploadBtn = $('youtubeUploadBtn');
const youtubeVideoLink = $('youtubeVideoLink');
const youtubeLoginBtn = $('youtubeLoginBtn');
const youtubeCleanupBtn = $('youtubeCleanupBtn');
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
const linkedinTranslateCoursesList = $('linkedinTranslateCoursesList');
const refreshLinkedinTranslateCoursesBtn = $('refreshLinkedinTranslateCoursesBtn');
const linkedinTranslateCourseDetailPanel = $('linkedinTranslateCourseDetailPanel');
const linkedinTranslateCourseDetailTitle = $('linkedinTranslateCourseDetailTitle');
const linkedinTranslateCourseDetailCurrentStep = $('linkedinTranslateCourseDetailCurrentStep');
const linkedinTranslateCourseDetailList = $('linkedinTranslateCourseDetailList');
const resumeLinkedinTranslateCourseBtn = $('resumeLinkedinTranslateCourseBtn');
const linkedinTranslateCourseResumeStatus = $('linkedinTranslateCourseResumeStatus');
const recentJobsTableBody = $('recentJobsTableBody');
const refreshRecentJobsBtn = $('refreshRecentJobsBtn');
const historySearchInput = $('historySearchInput');
const historySummary = $('historySummary');
const historyMoreBtn = $('historyMoreBtn');
const brokenSyncCard = $('brokenSyncCard');
const brokenSyncList = $('brokenSyncList');
const brokenSyncSummary = $('brokenSyncSummary');
const refreshBrokenSyncBtn = $('refreshBrokenSyncBtn');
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
let selectedLinkedInTranslateCourseId = null;
let presentationSync = null;
let currentPresentationJobId = null;
let currentImportJobId = null;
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
const BROKEN_SYNC_POLL_MS = 60000;
const { pollWhileVisible } = window.VDPoll;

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
            `<button type="button" class="btn-delete-acronym" data-acronym="${escapeHtml(entry.acronym)}">Xóa</button>` : '';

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
            opt.textContent = n === 1 ? '1 luồng (an toàn nhất)' : `${n} luồng (nhanh hơn, tốn thêm RAM)`;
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
            ttsWorkersHint.textContent = `Tối đa ${data.max_safe_workers} luồng theo RAM hiện có của máy. Áp dụng cho mọi video.`;
        }

        // 2. Populate ONNX threads dropdown
        if (onnxThreadsSelect) {
            onnxThreadsSelect.innerHTML = '';
            (data.onnx_threads_options || [1, 2, 4]).forEach(n => {
                const opt = document.createElement('option');
                opt.value = String(n);
                opt.textContent = `${n} luồng CPU mỗi luồng đọc`;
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
                onnxThreadsHint.textContent = `Số luồng CPU mà mỗi luồng đọc dùng. Áp dụng cho mọi video.`;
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
        subtitleBadge.textContent = isOff ? 'Tắt' : (isBurnIn ? 'Gắn vào video' : 'Xuất file');
        subtitleBadge.dataset.mode = mode;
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
    // Live Sync giờ cũng hỗ trợ bài trình bày (slide plan nhúng trong
    // manifest, extension vẽ panel nổi) — checkbox luôn dùng được; hint chỉ
    // giải thích khác biệt về cách hiển thị ở Live Sync.
    if (presentationLiveSyncHint) {
        presentationLiveSyncHint.style.display = isLiveSync ? '' : 'none';
    }
    const isCourseBatch = isLiveSync && processWholeCourseCheck && processWholeCourseCheck.checked;

    if (submitBtn) {
        const text = submitBtn.querySelector('.btn-text');
        if (text) {
            text.textContent = isCourseBatch
                ? 'Xử lý toàn bộ khóa học'
                : (isLiveSync ? 'Tạo bản lồng tiếng Live Sync' : 'Bắt đầu lồng tiếng');
        }
    }

    // Che do "ca khoa hoc" POST sang /api/courses — endpoint do CHI khai bao 7
    // tham so (course_url, cookie_ref, cookies, tts_engine, voice, content_mode,
    // create_quiz). FastAPI AM THAM bo moi key khac, nen phu de / emphasis /
    // clone giong / da nhan vat / bai trinh bay / cache nguoi dung chinh o day
    // se khong co tac dung nao. Bao ro thay vi de no no-op im lang.
    applyCourseBatchLimitations(isCourseBatch);
}

// Cac nhom bi /api/courses bo qua hoan toan. Khong disable tung input (se lam
// truot gia tri nguoi dung da chon khi ho bo tick); chi lam mo + chan tuong tac
// va gan mot dong giai thich, de bo tick la trang thai trung ve nguyen ven.
const COURSE_BATCH_IGNORED_GROUPS = ['subtitleSection', 'advancedGroup'];
const COURSE_BATCH_NOTE_ID = 'courseBatchLimitNote';

function applyCourseBatchLimitations(isCourseBatch) {
    COURSE_BATCH_IGNORED_GROUPS.forEach((groupId) => {
        const group = $(groupId);
        if (group) group.classList.toggle('group-ignored', isCourseBatch);
    });

    let note = $(COURSE_BATCH_NOTE_ID);
    if (!isCourseBatch) {
        if (note) note.remove();
        return;
    }
    if (note) return;

    note = document.createElement('div');
    note.id = COURSE_BATCH_NOTE_ID;
    note.className = 'course-batch-limit-note';
    note.textContent = 'Chế độ "toàn bộ khóa học" chỉ dùng: giọng, engine TTS, chế độ nội dung và quiz. '
        + 'Các tùy chọn phụ đề, bài trình bày, cache, nhấn nhá, clone giọng, đa nhân vật sẽ KHÔNG được áp dụng.';
    const anchor = $('courseBatchGroup');
    if (anchor && anchor.parentNode) {
        anchor.parentNode.insertBefore(note, anchor.nextSibling);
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
// Nền tảng đã sinh ra `currentCookieRef`. Trước đây chỉ có một ref dùng chung
// cho mọi nền tảng và không xoá khi đổi link, nên cookies Udemy vẫn bị gửi kèm
// khi người dùng chuyển sang link Facebook/YouTube.
let currentCookiePlatform = null;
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
        currentCookiePlatform = 'udemy';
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
        currentCookiePlatform = 'instagram';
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
        currentCookiePlatform = 'linkedin';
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

// Tải toàn bộ phụ đề tiếng Anh gốc (không qua AI dịch) của mọi bài giảng
// trong khóa học LinkedIn Learning chứa URL đang dán — đóng gói .zip.
async function downloadLinkedInCourseSubtitlesZip() {
    if (!linkedinSubsZipBtn) return;
    const url = urlInput.value.trim();
    if (!url) {
        if (linkedinSubsZipStatus) linkedinSubsZipStatus.textContent = 'Dán link bài học LinkedIn Learning trước đã.';
        return;
    }

    linkedinSubsZipBtn.disabled = true;
    const originalLabel = linkedinSubsZipBtn.textContent;
    linkedinSubsZipBtn.textContent = 'Đang gom phụ đề cả khóa học…';
    if (linkedinSubsZipStatus) {
        linkedinSubsZipStatus.textContent = 'Đang liệt kê bài giảng và tải phụ đề từng bài — có thể mất 1-2 phút với khóa học nhiều bài.';
    }

    try {
        const formData = new FormData();
        formData.append('url', url);
        if (currentCookieRef) formData.append('cookie_ref', currentCookieRef);

        const response = await fetch('/api/linkedin-learning/subtitles-zip', {
            method: 'POST',
            body: formData,
        });

        if (!response.ok) {
            let detail = 'Tải phụ đề khóa học thất bại.';
            try {
                const data = await response.json();
                if (data.detail) detail = data.detail;
            } catch {
                // giữ thông báo mặc định nếu response không phải JSON
            }
            if (linkedinSubsZipStatus) linkedinSubsZipStatus.textContent = detail;
            toast(detail);
            return;
        }

        const blob = await response.blob();
        const disposition = response.headers.get('content-disposition') || '';
        const match = disposition.match(/filename="([^"]+)"/);
        const filename = match ? match[1] : 'linkedin_learning_subs.zip';

        const blobUrl = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = blobUrl;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(blobUrl);

        if (linkedinSubsZipStatus) linkedinSubsZipStatus.textContent = `✅ Đã tải ${filename}`;
        toast('Đã tải phụ đề cả khóa học!');
    } catch (err) {
        const msg = 'Không gọi được API tải phụ đề khóa học.';
        if (linkedinSubsZipStatus) linkedinSubsZipStatus.textContent = msg;
        toast(msg);
    } finally {
        linkedinSubsZipBtn.disabled = false;
        linkedinSubsZipBtn.textContent = originalLabel;
    }
}

if (linkedinSubsZipBtn) {
    linkedinSubsZipBtn.addEventListener('click', downloadLinkedInCourseSubtitlesZip);
}

// Dịch cả khóa học LinkedIn Learning: xuất transcript gộp [n] liên tục có
// mốc phân cách từng bài -> dán cho AI khác dịch -> dán lại -> hệ thống tự
// động lồng tiếng mọi bài, không cần thao tác thủ công cho từng bài.
let currentLinkedInTranslateCourseId = null;

// Cho phép nhập bản dịch ngay cả khi chưa bấm "Xuất" trong phiên trang hiện
// tại — currentLinkedInTranslateCourseId chỉ sống trong bộ nhớ JS nên tải
// lại trang (hoặc dán 1 link bài khác trong CÙNG khóa học đã xuất trước đó)
// sẽ mất giá trị này và chặn oan nút "Nhập". Tra cứu lại theo course URL đã
// chuẩn hóa (không cần cookies/mạng) mỗi khi URL đổi sang dạng LinkedIn
// Learning, cùng lúc với applyLatestCookieStatus.
async function applyLatestLinkedInTranslateBatchStatus(url) {
    try {
        const response = await fetch(`/api/linkedin-learning/translate-batch/lookup?url=${encodeURIComponent(url)}`);
        if (!response.ok) return; // chưa từng xuất khóa học này — giữ nguyên luồng "Xuất" bình thường
        const summary = await response.json();
        currentLinkedInTranslateCourseId = summary.course_id;
        if (!linkedinTranslateExportStatus) return;
        if (summary.translation_status === 'imported') {
            linkedinTranslateExportStatus.textContent =
                `✅ Khóa học "${summary.course_title || summary.course_id}" đã có bản dịch nhập trước đó ` +
                `(${summary.done}/${summary.total_videos} bài xong) — có thể dán bản dịch mới để chạy lại, ` +
                `hoặc xem tiến độ ở mục "Khóa học" → "Tiến độ các lô".`;
        } else {
            linkedinTranslateExportStatus.textContent =
                `✅ Đã có lời thoại xuất sẵn cho "${summary.course_title || summary.course_id}" ` +
                `(${summary.total_segments} câu, ${summary.total_videos} bài) — nếu đã có bản dịch, dán thẳng vào ô ` +
                `ở bước 2 và bấm "Nhập và bắt đầu lồng tiếng cả khóa" luôn, không cần xuất lại.`;
        }
    } catch (_err) {
        // không tra được — giữ nguyên trạng thái hiện tại, user vẫn bấm "Xuất" thủ công được
    }
}

async function exportLinkedInTranslateBatch() {
    if (!linkedinTranslateExportBtn) return;
    const url = urlInput.value.trim();
    if (!url) {
        if (linkedinTranslateExportStatus) linkedinTranslateExportStatus.textContent = 'Dán link bài học LinkedIn Learning trước đã.';
        return;
    }

    linkedinTranslateExportBtn.disabled = true;
    const originalLabel = linkedinTranslateExportBtn.textContent;
    linkedinTranslateExportBtn.textContent = 'Đang gom lời thoại cả khóa học…';
    if (linkedinTranslateExportStatus) {
        linkedinTranslateExportStatus.textContent = 'Đang liệt kê bài giảng và tải phụ đề từng bài — có thể mất 1-2 phút với khóa học nhiều bài.';
    }

    try {
        const formData = new FormData();
        formData.append('url', url);
        if (currentCookieRef) formData.append('cookie_ref', currentCookieRef);

        const response = await fetch('/api/linkedin-learning/translate-batch/export', {
            method: 'POST',
            body: formData,
        });
        const data = await response.json().catch(() => ({}));

        if (!response.ok) {
            const detail = data.detail || 'Xuất transcript khóa học thất bại.';
            if (linkedinTranslateExportStatus) linkedinTranslateExportStatus.textContent = detail;
            toast(detail);
            return;
        }

        currentLinkedInTranslateCourseId = data.course_id;
        if (linkedinTranslateExportOutput) {
            linkedinTranslateExportOutput.value = data.export_text;
            linkedinTranslateExportOutput.classList.remove('hidden');
        }
        if (linkedinTranslateExportActions) linkedinTranslateExportActions.classList.remove('hidden');
        if (linkedinTranslateExportStatus) {
            linkedinTranslateExportStatus.textContent =
                `✅ Đã xuất ${data.total_segments} câu của ${data.total_lectures} bài — sao chép lời thoại, đưa cho AI dịch rồi dán bản dịch ở bước 2.`;
        }
        toast('Đã xuất lời thoại cả khóa học.');
    } catch (err) {
        const msg = 'Không gọi được API xuất transcript khóa học.';
        if (linkedinTranslateExportStatus) linkedinTranslateExportStatus.textContent = msg;
        toast(msg);
    } finally {
        linkedinTranslateExportBtn.disabled = false;
        linkedinTranslateExportBtn.textContent = originalLabel;
    }
}

if (linkedinTranslateExportBtn) {
    linkedinTranslateExportBtn.addEventListener('click', exportLinkedInTranslateBatch);
}

if (linkedinTranslateCopyBtn) {
    linkedinTranslateCopyBtn.addEventListener('click', async () => {
        if (!linkedinTranslateExportOutput) return;
        try {
            await navigator.clipboard.writeText(linkedinTranslateExportOutput.value);
            linkedinTranslateCopyBtn.textContent = 'Đã chép';
            setTimeout(() => { linkedinTranslateCopyBtn.textContent = 'Sao chép lời thoại'; }, 2000);
        } catch {
            linkedinTranslateExportOutput.focus();
            linkedinTranslateExportOutput.select();
        }
    });
}

function formatLinkedInTranslateCoverageReport(lectures) {
    if (!Array.isArray(lectures) || !lectures.length) return '';
    return lectures
        .map((l) => `• ${l.title}: ${l.provided}/${l.expected} dòng${l.missing > 0 ? ` (thiếu ${l.missing})` : ''}`)
        .join('\n');
}

async function importLinkedInTranslateBatch() {
    if (!linkedinTranslateImportBtn) return;
    if (!currentLinkedInTranslateCourseId) {
        if (linkedinTranslateImportStatus) linkedinTranslateImportStatus.textContent = 'Hãy bấm "Xuất transcript dịch cả khóa học" trước đã.';
        return;
    }
    const translation = (linkedinTranslateImportInput && linkedinTranslateImportInput.value || '').trim();
    if (!translation) {
        if (linkedinTranslateImportStatus) linkedinTranslateImportStatus.textContent = 'Dán bản dịch vào ô trên trước đã.';
        return;
    }

    linkedinTranslateImportBtn.disabled = true;
    const originalLabel = linkedinTranslateImportBtn.textContent;
    linkedinTranslateImportBtn.textContent = 'Đang kiểm tra và khởi động…';
    if (linkedinTranslateImportStatus) linkedinTranslateImportStatus.textContent = 'Đang kiểm tra độ phủ bản dịch cho từng bài...';

    try {
        const response = await fetch(`/api/linkedin-learning/translate-batch/${encodeURIComponent(currentLinkedInTranslateCourseId)}/import`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ translation }),
        });
        const data = await response.json().catch(() => ({}));

        if (response.status === 422) {
            const detail = data.detail || {};
            const report = formatLinkedInTranslateCoverageReport(detail.lectures);
            if (linkedinTranslateImportStatus) {
                linkedinTranslateImportStatus.textContent =
                    `❌ ${detail.message || 'Bản dịch thiếu quá nhiều dòng.'}\n${report}`;
            }
            toast('Bản dịch thiếu quá nhiều dòng ở một số bài — chưa bắt đầu chạy.');
            return;
        }
        if (!response.ok) {
            const msg = (data && data.detail) || 'Nhập bản dịch thất bại.';
            if (linkedinTranslateImportStatus) linkedinTranslateImportStatus.textContent = msg;
            toast(msg);
            return;
        }

        const report = formatLinkedInTranslateCoverageReport(data.lectures);
        if (linkedinTranslateImportStatus) {
            linkedinTranslateImportStatus.textContent =
                `✅ Đã nhận bản dịch — đang lồng tiếng TOÀN BỘ ${data.total_lectures || ''} bài của khóa học tuần tự ở nền ` +
                `(không chỉ 1 video). Xem tiến độ từng bài ở mục "Tiến độ các lô".\n${report}`;
        }
        toast('Đã bắt đầu lồng tiếng cả khóa học.');
        // Nap lai ngay dashboard + mo san chi tiet khoa hoc nay, de neu nguoi
        // dung chuyen sang tab "Khoa hoc" la thay TAT CA cac bai dang chay
        // ngay, khong phai doan "he thong chi dich 1 video" tu viec khong co
        // gi de xem truoc day.
        loadLinkedInTranslateCourses();
        if (currentLinkedInTranslateCourseId) {
            loadLinkedInTranslateCourseDetail(currentLinkedInTranslateCourseId);
        }
        if (window.uiShell && window.uiShell.showSubtab) window.uiShell.showSubtab('courses', 'progress');
    } catch (err) {
        const msg = 'Không gọi được API nhập bản dịch khóa học.';
        if (linkedinTranslateImportStatus) linkedinTranslateImportStatus.textContent = msg;
        toast(msg);
    } finally {
        linkedinTranslateImportBtn.disabled = false;
        linkedinTranslateImportBtn.textContent = originalLabel;
    }
}

if (linkedinTranslateImportBtn) {
    linkedinTranslateImportBtn.addEventListener('click', importLinkedInTranslateBatch);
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
    if (detectPlatform(url).supportsLiveSync) {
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

// Bang nen tang dung chung — MOT noi duy nhat quyet dinh URL thuoc nen tang
// nao, thay cho 8 regex + 3 chuoi if/else doc lap tung o day (moi cho tu
// ngam dinh mac dinh rieng, khien link la/chua nhan dien duoc "thua ke"
// hanh vi cua Udemy — vd Coursera hien nham panel cookies Udemy).
// Dinh nghia trong app/static/platforms.js, nap truoc app.js trong index.html.
const { detectPlatform, isKnown } = window.VDPlatforms;
const isUdemyLink = (v) => detectPlatform(v).name === 'udemy';
const isYoutubeLink = (v) => detectPlatform(v).name === 'youtube';
const isCourseraLink = (v) => detectPlatform(v).name === 'coursera';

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

const COOKIE_HEADER_IDS = ['udemyCookieHeader', 'instagramCookieHeader', 'linkedinCookieHeader'];

// Dong bo panel cookies + dong trang thai theo nen tang cua URL dang nhap.
// O trong / URL chua nhan dien duoc ("empty"/"generic") -> AN HET panel cookie,
// khong nen tang nao duoc mac dinh la Udemy nua.
function syncCookiePanelForUrl(url) {
    const p = detectPlatform(url);
    for (const id of COOKIE_HEADER_IDS) {
        const el = $(id);
        if (el) el.classList.toggle('hidden', p.cookieHeaderId !== id);
    }
    setCookieStatus(p.cookieStatus.text, p.cookieStatus.tone);
    if (p.latestKey) applyLatestCookieStatus(p.latestKey, p.label);
    if (p.name === 'linkedin') applyLatestLinkedInTranslateBatchStatus(url);
}

urlInput.addEventListener('input', () => {
    autoSelectOutputModeForUrl(urlInput.value);
    const url = urlInput.value.trim();

    // Huy ket qua /api/cookies/latest/* con dang bay cua URL truoc — neu
    // khong no co the ghi de dong "khong can cookies" cua YouTube/Facebook/
    // Coursera bang ket qua tra ve tre cua URL cu.
    latestCookieCheckToken++;

    // Doi sang nen tang khac (da nhan dien duoc) thi ref cookies cu khong
    // con hop le — bo di de khong gui nham cookies Udemy cho job khac.
    // Generic/empty (dang go do) KHONG bi coi la "nen tang khac" — tranh xoa
    // ref dung khi nguoi dung moi go duoc nua chung URL Udemy.
    const p = detectPlatform(url);
    if (currentCookieRef && isKnown(p) && currentCookiePlatform && p.latestKey !== currentCookiePlatform) {
        currentCookieRef = null;
        currentCookiePlatform = null;
    }

    syncCookiePanelForUrl(url);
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
    if (isCourseBatch && !detectPlatform(url).supportsCourseBatch) {
        showError('Xử lý toàn bộ khóa học chỉ hỗ trợ link Udemy.');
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
            setCookieStatus('Đã bắt đầu xử lý khóa học. Theo dõi ở mục "Khóa học" → "Khóa Udemy".', 'success');
            await loadCourses();
            if (selectedCourseId) {
                await loadCourseDetail(selectedCourseId);
            }
            if (coursesCard) {
                if (window.uiShell) window.uiShell.goTo('courses', 'udemy');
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
    if (window.VDPerfMonitor) window.VDPerfMonitor.start(jobId);

    evtSource.addEventListener('progress', (e) => {
        const data = JSON.parse(e.data);
        updateProgress(data);
    });

    evtSource.addEventListener('complete', (e) => {
        const data = JSON.parse(e.data);
        evtSource.close();
        if (activeEvtSource === evtSource) activeEvtSource = null;
        if (window.VDPerfMonitor) window.VDPerfMonitor.finish();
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
    // textContent -> innerHTML only escapes &, <, > (quotes aren't special in
    // text-node content). Every call site here also uses this inside quoted
    // HTML attributes (href, data-*), so an unescaped " lets attacker-
    // controlled data (e.g. a job's source URL, scraped from a course page)
    // break out of the attribute. Escape quotes too — safe no-op for every
    // existing plain-text usage.
    return div.innerHTML.replace(/"/g, '&quot;').replace(/'/g, '&#39;');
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

let transcriptSegmentCount = 0;

function showTranslationPanel(transcriptEn) {
    // Build transcript text with [n] format.
    const lines = transcriptEn.map(seg => `[${seg.idx}] ${seg.text}`).join('\n');
    transcriptDisplay.textContent = lines;
    transcriptSegmentCount = transcriptEn.length;
    translationPanel.classList.remove('hidden');
}

copyTranscriptBtn.addEventListener('click', async () => {
    // Chèn dòng hướng dẫn lên đầu bản copy để dán thẳng vào hệ thống dịch
    // (Claude/ChatGPT...) là hiểu ngay ngữ cảnh, không cần dán prompt riêng.
    const header = `Dịch ${transcriptSegmentCount} segments sau cho hệ thống TTS:`;
    const text = `${header}\n\n${transcriptDisplay.textContent}`;
    try {
        await navigator.clipboard.writeText(text);
        copyTranscriptBtn.textContent = 'Đã chép';
        copyTranscriptBtn.classList.add('copied');
        setTimeout(() => {
            copyTranscriptBtn.textContent = 'Sao chép';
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

function hideImportPresentationBtn() {
    if (importPresentationBtn) importPresentationBtn.classList.add('hidden');
    currentImportJobId = null;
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

// ─── Đăng lên YouTube: video lồng tiếng + phụ đề Việt nhỏ, không slide/quiz ───
const YOUTUBE_DEFAULT_LABEL = 'Đăng lên YouTube';
const YOUTUBE_POLL_MS = 3000;
let currentYoutubeJobId = null;
let youtubePollTimer = null;

function setYoutubeLabel(text) {
    const label = youtubeUploadBtn && youtubeUploadBtn.querySelector('.btn-text');
    if (label) label.textContent = text;
}

function stopYoutubePoll() {
    if (youtubePollTimer) {
        clearInterval(youtubePollTimer);
        youtubePollTimer = null;
    }
}

function resetYoutubeButton() {
    stopYoutubePoll();
    if (!youtubeUploadBtn) return;
    youtubeUploadBtn.disabled = false;
    setYoutubeLabel(YOUTUBE_DEFAULT_LABEL);
}

function showYoutubeDone(url) {
    stopYoutubePoll();
    if (youtubeUploadBtn) youtubeUploadBtn.classList.add('hidden');
    if (youtubeVideoLink) {
        youtubeVideoLink.href = url;
        youtubeVideoLink.classList.remove('hidden');
    }
    refreshYoutubeCleanup(currentYoutubeJobId);
}

// ─── Sau khi đã lên YouTube: nút xoá bản dựng + video gốc + cache trên máy ───
async function refreshYoutubeCleanup(jobId) {
    if (!youtubeCleanupBtn) return;
    youtubeCleanupBtn.classList.add('hidden');
    if (!jobId) return;
    try {
        const res = await fetch(`/api/jobs/${jobId}/youtube`);
        const task = await res.json();
        if (jobId !== currentYoutubeJobId) return;
        youtubeCleanupBtn.classList.toggle('hidden', !(task.status === 'done' && task.local_files));
    } catch (err) {
        // không biết chắc còn file hay không → để ẩn
    }
}

async function cleanupYoutubeFiles() {
    const jobId = currentYoutubeJobId;
    if (!jobId || !youtubeCleanupBtn) return;
    const ok = confirm(
        'Xoá bản đã dựng để đăng, video gốc tải về và cache trên máy?\n'
        + 'Video trên YouTube và bản lồng tiếng được giữ nguyên.',
    );
    if (!ok) return;
    youtubeCleanupBtn.disabled = true;
    try {
        const res = await fetch(`/api/jobs/${jobId}/youtube/cleanup`, { method: 'POST' });
        const body = await res.json().catch(() => ({}));
        if (!res.ok) {
            toast(youtubeErrorMessage(body, 'Không xoá được file.'), 'error');
        } else {
            toast(body.message || 'Đã xoá file trên máy.', 'success');
        }
    } catch (err) {
        toast('Không gọi được API xoá file.', 'error');
    } finally {
        youtubeCleanupBtn.disabled = false;
        refreshYoutubeCleanup(jobId);
    }
}

if (youtubeCleanupBtn) {
    youtubeCleanupBtn.addEventListener('click', cleanupYoutubeFiles);
}

// ─── Đăng nhập lại YouTube: server chạy lệnh đăng nhập của công cụ upload ───
const YOUTUBE_LOGIN_LABEL = 'Đăng nhập lại YouTube';
let youtubeLoginTimer = null;

function setYoutubeLoginLabel(text) {
    const label = youtubeLoginBtn && youtubeLoginBtn.querySelector('.btn-text');
    if (label) label.textContent = text;
}

function showYoutubeLogin(visible) {
    if (!youtubeLoginBtn) return;
    youtubeLoginBtn.classList.toggle('hidden', !visible);
}

function handleYoutubeLogin(status) {
    if (status.state === 'running') {
        youtubeLoginBtn.disabled = true;
        setYoutubeLoginLabel('Đang chờ bạn bấm Allow...');
        if (!youtubeLoginTimer) {
            youtubeLoginTimer = setInterval(async () => {
                try {
                    const res = await fetch('/api/youtube/login');
                    handleYoutubeLogin(await res.json());
                } catch (err) {
                    // mạng chập chờn: giữ trạng thái chờ, poll lần sau
                }
            }, YOUTUBE_POLL_MS);
        }
        return;
    }
    clearInterval(youtubeLoginTimer);
    youtubeLoginTimer = null;
    youtubeLoginBtn.disabled = false;
    setYoutubeLoginLabel(YOUTUBE_LOGIN_LABEL);
    if (status.state === 'done') {
        showYoutubeLogin(false);
        toast(`${status.message || 'Đã đăng nhập YouTube.'} Bấm "Đăng lên YouTube" để đăng.`, 'success');
    } else if (status.message) {
        toast(status.message, 'error');
    }
}

async function startYoutubeLogin() {
    if (!youtubeLoginBtn) return;
    youtubeLoginBtn.disabled = true;
    try {
        const res = await fetch('/api/youtube/login', { method: 'POST' });
        const body = await res.json().catch(() => ({}));
        if (!res.ok) {
            youtubeLoginBtn.disabled = false;
            toast(youtubeErrorMessage(body, 'Không mở được đăng nhập YouTube.'));
            return;
        }
        toast(body.message || 'Trình duyệt đã mở — chọn Gmail của kênh rồi bấm Allow.');
        handleYoutubeLogin(body);
    } catch (err) {
        youtubeLoginBtn.disabled = false;
        toast('Không gọi được API đăng nhập YouTube.');
    }
}

if (youtubeLoginBtn) {
    youtubeLoginBtn.addEventListener('click', startYoutubeLogin);
}

function syncYoutubeControls(data) {
    stopYoutubePoll();
    if (!youtubeLoginTimer) showYoutubeLogin(false);
    currentYoutubeJobId = data && data.status === 'done' ? data.id || null : null;
    if (youtubeVideoLink) youtubeVideoLink.classList.add('hidden');
    if (youtubeCleanupBtn) youtubeCleanupBtn.classList.add('hidden');
    if (!youtubeUploadBtn) return;
    youtubeUploadBtn.classList.toggle('hidden', !currentYoutubeJobId);
    resetYoutubeButton();
    if (currentYoutubeJobId && data.youtube_url) showYoutubeDone(data.youtube_url);
}

function youtubeErrorMessage(body, fallback) {
    const detail = body && body.detail;
    if (typeof detail === 'string') return detail;
    return (body && body.error) || fallback;
}

function handleYoutubeTask(jobId, task) {
    if (jobId !== currentYoutubeJobId) return;
    if (task.status === 'done' && task.url) {
        showYoutubeDone(task.url);
        toast(`Đã đăng lên YouTube (${task.privacy === 'public' ? 'công khai' : 'riêng tư'}).`);
    } else if (task.status === 'error') {
        resetYoutubeButton();
        toast(task.error || 'Đăng YouTube thất bại.');
    } else if (task.status === 'running') {
        youtubeUploadBtn.disabled = true;
        setYoutubeLabel(task.message ? `${task.message} (${task.progress || 0}%)` : 'Đang đăng...');
        if (!youtubePollTimer) {
            youtubePollTimer = setInterval(async () => {
                try {
                    const res = await fetch(`/api/jobs/${jobId}/youtube`);
                    handleYoutubeTask(jobId, await res.json());
                } catch (err) {
                    // mạng chập chờn: giữ trạng thái chờ, poll lần sau
                }
            }, YOUTUBE_POLL_MS);
        }
    }
}

async function startYoutubeUpload(jobId) {
    if (!jobId || !youtubeUploadBtn) return;
    youtubeUploadBtn.disabled = true;
    setYoutubeLabel('Đang chuẩn bị...');
    try {
        const res = await fetch(`/api/jobs/${jobId}/youtube`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({}),
        });
        const body = await res.json().catch(() => ({}));
        if (!res.ok) {
            resetYoutubeButton();
            // 409 = token YouTube chết → hiện nút đăng nhập lại ngay cạnh nút đăng.
            if (res.status === 409) showYoutubeLogin(true);
            toast(youtubeErrorMessage(body, 'Không đăng được lên YouTube.'));
            return;
        }
        handleYoutubeTask(jobId, body);
    } catch (err) {
        resetYoutubeButton();
        toast('Không gọi được API đăng YouTube.');
    }
}

if (youtubeUploadBtn) {
    youtubeUploadBtn.addEventListener('click', () => startYoutubeUpload(currentYoutubeJobId));
}

if (importPresentationBtn && importPresentationInput) {
    importPresentationBtn.addEventListener('click', () => {
        if (!currentImportJobId) return;
        importPresentationInput.click();
    });

    importPresentationInput.addEventListener('change', async () => {
        const file = importPresentationInput.files && importPresentationInput.files[0];
        importPresentationInput.value = '';
        if (!file || !currentImportJobId) return;

        const jobId = currentImportJobId;
        const label = importPresentationBtn.querySelector('.btn-text');
        const oldText = label ? label.textContent : '';
        importPresentationBtn.disabled = true;
        if (label) label.textContent = 'Đang tải lên...';

        // Nhả file đang phát để server ghi đè được (Windows khóa file đang stream).
        const prevSrc = presentationSource.getAttribute('src');
        presentationPlayer.pause();
        presentationSource.removeAttribute('src');
        presentationPlayer.load();
        const restorePrev = () => {
            if (prevSrc) {
                presentationSource.src = prevSrc;
                presentationPlayer.load();
            }
        };

        try {
            const form = new FormData();
            form.append('file', file);
            const res = await fetch(`/api/jobs/${jobId}/presentation`, { method: 'POST', body: form });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) {
                toast(data.detail || 'Nhập bài trình bày thất bại.');
                if (label) label.textContent = oldText;
                restorePrev();
                return;
            }
            // Gắn video mới; cache-bust vì tên file giữ nguyên khi thay bài cũ.
            presentationSource.src = `/api/downloads/${encodeURIComponent(data.presentation_file)}?v=${Date.now()}`;
            presentationPlayer.load();
            currentPresentationJobId = jobId;
            if (togglePresentationBtn) togglePresentationBtn.classList.remove('hidden');
            if (exportCombinedBtn) exportCombinedBtn.classList.remove('hidden');
            updateCombinedLink(null); // video ghép cũ đã bị vô hiệu bởi bài trình bày mới
            if (label) label.textContent = 'Thay bài trình bày';
            toast('Đã nhập bài trình bày!');
        } catch (err) {
            toast('Không gọi được API nhập bài trình bày.');
            if (label) label.textContent = oldText;
            restorePrev();
        } finally {
            importPresentationBtn.disabled = false;
        }
    });
}

function showResult(data) {
    const container = document.querySelector('.container');
    if (container) container.classList.remove('wide-container');

    progressCard.classList.add('hidden');
    resultCard.classList.remove('hidden');
    syncYoutubeControls(data);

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
        hideImportPresentationBtn();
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

        // Nút nhập bài trình bày dựng ngoài (skill sub-to-presentation)
        currentImportJobId = data.id || null;
        if (importPresentationBtn) {
            importPresentationBtn.classList.toggle('hidden', !currentImportJobId);
            const importLabel = importPresentationBtn.querySelector('.btn-text');
            if (importLabel) {
                importLabel.textContent = data.presentation_file ? 'Thay bài trình bày' : 'Nhập bài trình bày';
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
        hideImportPresentationBtn();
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
            copyLiveSyncIdBtn.textContent = 'Đã chép';
            setTimeout(() => {
                copyLiveSyncIdBtn.textContent = 'Sao chép';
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
    if (window.VDPerfMonitor) window.VDPerfMonitor.stop();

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
    hideImportPresentationBtn();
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
        pending: 'Đang chờ',
        running: 'Đang chạy',
        done: 'Đã xong',
        error: 'Có lỗi',
    };
    return labels[status] || status || 'Không rõ';
}

function courseStatusBadge(status) {
    const safeStatus = String(status || 'pending').replace(/[^a-z0-9_-]/gi, '');
    return `<span class="course-status-badge status-${safeStatus}">${escapeHtml(courseStatusLabel(status))}</span>`;
}

function renderCourses(courses) {
    if (!coursesTableBody) return;
    if (!courses || courses.length === 0) {
        coursesTableBody.innerHTML = '<tr><td colspan="7" class="courses-empty">Chưa có khóa học nào được theo dõi.</td></tr>';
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
            ? `<br><small class="course-current-line">${escapeHtml(currentTitle)}${currentMsg ? ' — ' + escapeHtml(currentMsg) : ''}</small>`
            : '';

        row.innerHTML = `
            <td>
                <strong>${escapeHtml(course.course_slug || courseId || 'Khóa học')}</strong>
                <br><small>${escapeHtml(courseId)}</small>
            </td>
            <td data-label="Tổng video">${total}</td>
            <td data-label="Đã xong">${done}</td>
            <td data-label="Lỗi">${errors}</td>
            <td data-label="Đang chờ">${pending}</td>
            <td>${courseStatusBadge(status)}${currentLine}</td>
            <td class="course-actions">
                <button type="button" class="btn-ghost course-action-btn" data-course-action="detail" data-course-id="${escapeHtml(courseId)}">Chi tiết</button>
                <button type="button" class="btn-secondary course-action-btn" data-course-action="resume" data-course-id="${escapeHtml(courseId)}" ${resumeDisabled ? 'disabled' : ''}>Tiếp tục</button>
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
            throw new Error(data.detail || 'Không tải được danh sách khóa học');
        }
        renderCourses(data.courses || []);
    } catch (err) {
        coursesTableBody.innerHTML = `<tr><td colspan="7" class="courses-empty">Không tải được danh sách khóa học: ${escapeHtml(err.message)}</td></tr>`;
    }
}

// Dashboard rieng cho tinh nang "Dich ca khoa hoc" LinkedIn Learning — mirror
// cua renderCourses/loadCourses o tren nhung tro vao API rieng
// (/api/linkedin-learning/translate-batch), KHONG dung chung state voi bang
// Udemy phia tren. Day la noi nguoi dung THUC SU thay moi bai giang trong
// khoa hoc dang duoc dich/long tieng tuan tu — truoc day sau khi bam "Nhap &
// Bat dau" chi co dong status text noi "theo doi tien do o tab Khoa hoc" ma
// KHONG CO gi de xem ca, khien nguoi dung tuong he thong chi xu ly 1 video
// (video ma ho lo tay dan URL vao o chinh) thay vi ca khoa hoc.
function renderLinkedInTranslateCourses(courses) {
    if (!linkedinTranslateCoursesList) return;
    if (!courses || courses.length === 0) {
        linkedinTranslateCoursesList.innerHTML = '<p class="courses-empty">Chưa có lô dịch nào.</p>';
        return;
    }

    linkedinTranslateCoursesList.innerHTML = '';
    courses.forEach(course => {
        const card = document.createElement('article');
        card.className = 'li-course-card';
        const courseId = String(course.course_id || '');
        const status = course.status || 'pending';
        const done = Number(course.done || 0);
        const total = Number(course.total_videos || 0);
        const pending = Number(course.pending || 0);
        const errors = Number(course.error || 0);
        const resumeDisabled = status === 'running' || pending === 0;
        const pct = total > 0 ? Math.round((done / total) * 100) : 0;
        const currentTitle = course.current_lecture_title || '';
        const currentMsg = course.current_message || '';
        const currentLine = currentTitle
            ? `<p class="li-course-current"><strong>${escapeHtml(currentTitle)}</strong>${currentMsg ? ' — ' + escapeHtml(currentMsg) : ''}</p>`
            : '';

        card.innerHTML = `
            <header class="li-course-head">
                <div class="li-course-ident">
                    <h3 class="li-course-name">${escapeHtml(course.course_title || courseId || 'Khóa học')}</h3>
                    <p class="li-course-slug">${escapeHtml(courseId)}</p>
                </div>
                ${courseStatusBadge(status)}
            </header>

            <div class="li-progress">
                <div class="li-progress-track"><span class="li-progress-fill" style="width:${pct}%"></span></div>
                <span class="li-progress-count">${done}/${total} bài</span>
            </div>

            <div class="li-course-stats">
                <span class="li-stat li-stat-done">${done} xong</span>
                <span class="li-stat li-stat-error"${errors === 0 ? ' data-zero="1"' : ''}>${errors} lỗi</span>
                <span class="li-stat li-stat-pending">${pending} chờ</span>
                <span class="li-stat li-stat-seg">${Number(course.total_segments || 0)} câu</span>
            </div>

            ${currentLine}

            <div class="li-course-actions">
                <button type="button" class="btn-ghost btn-sm" data-li-course-action="detail" data-li-course-id="${escapeHtml(courseId)}">Chi tiết</button>
                <button type="button" class="btn-secondary btn-sm" data-li-course-action="resume" data-li-course-id="${escapeHtml(courseId)}" ${resumeDisabled ? 'disabled' : ''}>Tiếp tục</button>
                <button type="button" class="btn-secondary btn-sm" data-li-course-action="cancel" data-li-course-id="${escapeHtml(courseId)}" ${status !== 'running' ? 'disabled' : ''}>Hủy</button>
            </div>
        `;
        if (status === 'running') card.classList.add('is-running');
        if (selectedLinkedInTranslateCourseId && selectedLinkedInTranslateCourseId === courseId) {
            card.classList.add('is-selected');
        }
        linkedinTranslateCoursesList.appendChild(card);
    });
}

async function loadLinkedInTranslateCourses() {
    if (!linkedinTranslateCoursesList) return;
    try {
        const response = await fetch('/api/linkedin-learning/translate-batch');
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.detail || 'Không tải được danh sách lô');
        }
        renderLinkedInTranslateCourses(data.courses || []);
    } catch (err) {
        linkedinTranslateCoursesList.innerHTML = `<p class="courses-empty">Không tải được danh sách lô: ${escapeHtml(err.message)}</p>`;
    }
}

function renderLinkedInTranslateCourseDetail(course) {
    if (!linkedinTranslateCourseDetailPanel || !linkedinTranslateCourseDetailTitle || !linkedinTranslateCourseDetailList) return;

    const lectures = course.lectures || [];
    const done = lectures.filter(item => item.status === 'done').length;
    linkedinTranslateCourseDetailTitle.textContent = `${course.course_title || course.course_id} — ${done}/${lectures.length} bài đã lồng tiếng`;

    if (linkedinTranslateCourseDetailCurrentStep) {
        const running = lectures.find(item => item.status === 'running');
        if (running) {
            const label = running.title || running.lecture_id || 'Bài học';
            const msg = running.current_message || 'Đang xử lý...';
            linkedinTranslateCourseDetailCurrentStep.textContent = `Đang xử lý: ${label} — ${msg}`;
            linkedinTranslateCourseDetailCurrentStep.classList.remove('hidden');
        } else {
            linkedinTranslateCourseDetailCurrentStep.textContent = '';
            linkedinTranslateCourseDetailCurrentStep.classList.add('hidden');
        }
    }

    linkedinTranslateCourseDetailList.innerHTML = '';
    lectures.forEach(lecture => {
        const item = document.createElement('li');
        const status = lecture.status || 'pending';
        item.className = `li-lecture is-${status}`;
        const links = [];
        if (lecture.audio_url) {
            links.push(`<a href="${escapeHtml(lecture.audio_url)}" target="_blank" rel="noreferrer">Nghe audio</a>`);
        }
        if (lecture.manifest_url) {
            links.push(`<a href="${escapeHtml(lecture.manifest_url)}" target="_blank" rel="noreferrer">Dữ liệu đồng bộ</a>`);
        }
        if (lecture.url) {
            links.push(`<a href="${escapeHtml(lecture.url)}" target="_blank" rel="noreferrer">Mở video ↗</a>`);
        }
        const liveLine = status === 'running' && lecture.current_message
            ? `<p class="course-current-line">${escapeHtml(lecture.current_message)}</p>`
            : '';
        item.innerHTML = `
            <span class="li-lecture-num">${escapeHtml(lecture.order || '')}</span>
            <div class="li-lecture-body">
                <p class="li-lecture-name">${escapeHtml(lecture.title || lecture.lecture_id || 'Bài học')}</p>
                <p class="li-lecture-meta">${Number(lecture.segment_count || 0)} câu</p>
                ${liveLine}
                ${lecture.error ? `<p class="course-error-text">${escapeHtml(lecture.error)}</p>` : ''}
                ${links.length ? `<div class="course-links">${links.join('')}</div>` : ''}
            </div>
            ${courseStatusBadge(status)}
        `;
        linkedinTranslateCourseDetailList.appendChild(item);
    });

    linkedinTranslateCourseDetailPanel.classList.remove('hidden');
}

async function loadLinkedInTranslateCourseDetail(courseId) {
    if (!courseId) return;
    selectedLinkedInTranslateCourseId = String(courseId);
    try {
        const response = await fetch(`/api/linkedin-learning/translate-batch/${encodeURIComponent(selectedLinkedInTranslateCourseId)}`);
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.detail || 'Không tải được chi tiết lô');
        }
        if (selectedLinkedInTranslateCourseId !== String(courseId)) return;
        renderLinkedInTranslateCourseDetail(data);
    } catch (err) {
        if (selectedLinkedInTranslateCourseId !== String(courseId)) return;
        if (linkedinTranslateCourseDetailPanel && linkedinTranslateCourseDetailTitle && linkedinTranslateCourseDetailList) {
            linkedinTranslateCourseDetailTitle.textContent = 'Không tải được chi tiết khóa học';
            linkedinTranslateCourseDetailList.innerHTML = `<li class="courses-empty">${escapeHtml(err.message)}</li>`;
            linkedinTranslateCourseDetailPanel.classList.remove('hidden');
        }
    }
}

function setLinkedInTranslateCourseResumeStatus(message, type = '') {
    if (!linkedinTranslateCourseResumeStatus) return;
    linkedinTranslateCourseResumeStatus.textContent = message || '';
    linkedinTranslateCourseResumeStatus.classList.remove('course-resume-ok', 'course-resume-error');
    if (type === 'success') linkedinTranslateCourseResumeStatus.classList.add('course-resume-ok');
    if (type === 'error') linkedinTranslateCourseResumeStatus.classList.add('course-resume-error');
}

async function resumeSelectedLinkedInTranslateCourse(courseId = selectedLinkedInTranslateCourseId) {
    if (!courseId) return;
    const targetCourseId = String(courseId);
    if (resumeLinkedinTranslateCourseBtn) resumeLinkedinTranslateCourseBtn.disabled = true;
    setLinkedInTranslateCourseResumeStatus('Đã gửi yêu cầu, đang chờ máy chủ xác nhận...');
    try {
        const response = await fetch(`/api/linkedin-learning/translate-batch/${encodeURIComponent(targetCourseId)}/resume`, {
            method: 'POST',
        });
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.detail || 'Không tiếp tục được khóa học');
        }
        selectedLinkedInTranslateCourseId = targetCourseId;
        setLinkedInTranslateCourseResumeStatus('Đã nhận, đang tiếp tục xử lý...', 'success');
        await loadLinkedInTranslateCourses();
        await loadLinkedInTranslateCourseDetail(targetCourseId);
    } catch (err) {
        setLinkedInTranslateCourseResumeStatus(err.message, 'error');
    } finally {
        if (resumeLinkedinTranslateCourseBtn) resumeLinkedinTranslateCourseBtn.disabled = false;
    }
}

async function cancelLinkedInTranslateCourseBatch(courseId) {
    if (!courseId) return;
    const targetCourseId = String(courseId);
    try {
        const response = await fetch(`/api/linkedin-learning/translate-batch/${encodeURIComponent(targetCourseId)}/cancel`, {
            method: 'POST',
        });
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.detail || 'Không hủy được tiến trình khóa học');
        }
        setLinkedInTranslateCourseResumeStatus(data.message || 'Đã gửi yêu cầu hủy.', 'success');
        await loadLinkedInTranslateCourses();
    } catch (err) {
        setLinkedInTranslateCourseResumeStatus(err.message, 'error');
    }
}

if (linkedinTranslateCoursesList) {
    linkedinTranslateCoursesList.addEventListener('click', (event) => {
        const button = event.target.closest('[data-li-course-action]');
        if (!button) return;
        const courseId = button.dataset.liCourseId;
        if (button.dataset.liCourseAction === 'detail') {
            // Danh sách chỉ vẽ lại sau mỗi 5 giây: đánh dấu thẻ vừa chọn ngay lúc bấm.
            linkedinTranslateCoursesList.querySelectorAll('.li-course-card').forEach((card) => {
                card.classList.toggle('is-selected', card.contains(button));
            });
            loadLinkedInTranslateCourseDetail(courseId);
        } else if (button.dataset.liCourseAction === 'resume') {
            resumeSelectedLinkedInTranslateCourse(courseId);
        } else if (button.dataset.liCourseAction === 'cancel') {
            cancelLinkedInTranslateCourseBatch(courseId);
        }
    });
}

if (refreshLinkedinTranslateCoursesBtn) {
    refreshLinkedinTranslateCoursesBtn.addEventListener('click', loadLinkedInTranslateCourses);
}

if (resumeLinkedinTranslateCourseBtn) {
    resumeLinkedinTranslateCourseBtn.addEventListener('click', () => resumeSelectedLinkedInTranslateCourse());
}

const closeBatchDetailBtn = $('closeBatchDetailBtn');
if (closeBatchDetailBtn && linkedinTranslateCourseDetailPanel) {
    closeBatchDetailBtn.addEventListener('click', () => {
        selectedLinkedInTranslateCourseId = null;
        linkedinTranslateCourseDetailPanel.classList.add('hidden');
        loadLinkedInTranslateCourses();
    });
}

loadLinkedInTranslateCourses();
pollWhileVisible(loadLinkedInTranslateCourses, COURSE_POLL_MS);
pollWhileVisible(() => {
    if (selectedLinkedInTranslateCourseId && linkedinTranslateCourseDetailPanel && !linkedinTranslateCourseDetailPanel.classList.contains('hidden')) {
        loadLinkedInTranslateCourseDetail(selectedLinkedInTranslateCourseId);
    }
}, COURSE_POLL_MS);

function simplifiedJobStatus(status) {
    if (status === 'done' || status === 'error') return status;
    return 'running';
}

// Lich su co hon 400 job. Do ra het vao 1 bang (va ve lai toan bo moi 5 giay)
// vua khong tra cuu duoc gi, vua lam mat vi tri cuon + xoa o tim kiem dang go.
// Nen: giu toan bo du lieu trong bo nho, chi RENDER phan da loc va gioi han.
const HISTORY_PAGE_SIZE = 25;
let historyAllJobs = [];
let historyFilter = 'all';
let historySearch = '';
let historyVisibleCount = HISTORY_PAGE_SIZE;
let historyLastSignature = '';

function historyMatches(job) {
    if (historyFilter !== 'all' && simplifiedJobStatus(job.status) !== historyFilter) return false;
    if (!historySearch) return true;
    // url đã bị cắt "?v=..." khi lưu → tìm cả link gốc, sync id (trong message) và job id.
    return [job.url, job.source_url, job.message, job.id]
        .some((value) => String(value || '').toLowerCase().includes(historySearch));
}

function applyHistoryView() {
    if (!recentJobsTableBody) return;
    const matched = historyAllJobs.filter(historyMatches);
    const shown = matched.slice(0, historyVisibleCount);
    renderRecentJobs(shown);

    if (historySummary) {
        historySummary.textContent = historyAllJobs.length
            ? `Đang hiện ${shown.length}/${matched.length} video` +
              (matched.length !== historyAllJobs.length ? ` (lọc từ ${historyAllJobs.length})` : '')
            : '';
    }
    if (historyMoreBtn) {
        const remaining = matched.length - shown.length;
        historyMoreBtn.classList.toggle('hidden', remaining <= 0);
        historyMoreBtn.textContent = `Xem thêm ${Math.min(remaining, HISTORY_PAGE_SIZE)} video (còn ${remaining})`;
    }
}

// Tên dễ đọc cho một dòng lịch sử. Việc xuất video có tên file; Live Sync chỉ có
// link, nên lấy đoạn cuối của đường dẫn (Coursera/DeepLearning.AI là tên bài) hoặc mã video.
function historyJobTitle(job) {
    if (job.output_file) {
        return job.output_file.replace(/(_vi)?\.mp4$/i, '').replace(/_/g, ' ');
    }
    const link = job.source_url || job.url || '';
    try {
        const parsed = new URL(link);
        const tail = parsed.searchParams.get('v') || parsed.pathname.split('/').filter(Boolean).pop() || parsed.hostname;
        return decodeURIComponent(tail).replace(/-/g, ' ');
    } catch (_err) {
        return link;
    }
}

// Máy chủ lưu giờ địa phương dạng ISO; hiện gọn thành "29/11 16:36".
function formatJobTime(value) {
    const date = new Date(value || '');
    if (Number.isNaN(date.getTime())) return value || '';
    const pad = (n) => String(n).padStart(2, '0');
    const year = date.getFullYear() === new Date().getFullYear() ? '' : `/${date.getFullYear()}`;
    return `${pad(date.getDate())}/${pad(date.getMonth() + 1)}${year} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function renderRecentJobs(jobsList) {
    if (!recentJobsTableBody) return;
    if (!jobsList || jobsList.length === 0) {
        recentJobsTableBody.innerHTML = historyAllJobs.length
            ? '<tr><td colspan="5" class="courses-empty">Không có video nào khớp bộ lọc.</td></tr>'
            : '<tr><td colspan="5" class="courses-empty">Chưa có video nào.</td></tr>';
        return;
    }

    recentJobsTableBody.innerHTML = '';
    jobsList.forEach(job => {
        const row = document.createElement('tr');
        const badgeStatus = simplifiedJobStatus(job.status);
        const isLive = !!job.is_live;
        const interrupted = !isLive && badgeStatus === 'running';
        const interruptedNote = interrupted
            ? '<small class="course-error-text">Bị gián đoạn (máy chủ đã khởi động lại)</small>'
            : '';
        const actionBtns = [];
        if (interrupted) {
            actionBtns.push(`<button type="button" class="btn-secondary job-action-btn" data-job-action="redo" data-job-id="${escapeHtml(job.id)}">Làm lại</button>`);
        } else if (isLive) {
            actionBtns.push(`<button type="button" class="btn-ghost job-action-btn" data-job-action="reconnect" data-job-id="${escapeHtml(job.id)}">Xem tiến trình</button>`);
        }
        const isDone = badgeStatus === 'done';
        if (isDone && (job.output_file || job.output_mode === 'live_sync')) {
            actionBtns.push(`<button type="button" class="btn-secondary job-action-btn" data-job-action="view" data-job-id="${escapeHtml(job.id)}">Xem lại</button>`);
        }
        if (isDone && job.youtube_url) {
            actionBtns.push(`<a class="btn-secondary job-action-btn" href="${escapeHtml(job.youtube_url)}" target="_blank" rel="noopener noreferrer">Xem trên YouTube</a>`);
        } else if (isDone) {
            actionBtns.push(`<button type="button" class="btn-secondary job-action-btn" data-job-action="youtube" data-job-id="${escapeHtml(job.id)}">Đăng YouTube</button>`);
        }
        if (!isLive) {
            actionBtns.push(`<button type="button" class="btn-delete-job job-action-btn" data-job-action="delete" data-job-id="${escapeHtml(job.id)}">Xóa</button>`);
        }
        const actionBtn = actionBtns.join(' ');
        // job.url đã bị cắt "?v=..." khi lưu; link bấm được phải là job.source_url.
        const sourceLink = job.source_url
            ? `<a class="job-link" href="${escapeHtml(job.source_url)}" target="_blank" rel="noopener noreferrer" title="${escapeHtml(job.source_url)}">${escapeHtml(job.source_url)}</a>`
            : `<span class="job-link">${escapeHtml(job.url || '')}</span>`;
        const platformLabel = detectPlatform(job.source_url || job.url || '').label;
        const sourceChip = platformLabel ? `<span class="job-source">${escapeHtml(platformLabel)}</span>` : '';
        const modeChip = `<span class="job-source">${job.output_mode === 'live_sync' ? 'Live Sync' : 'MP4'}</span>`;
        // Việc đã xong: thông báo của máy chủ chỉ là mã đồng bộ, thay bằng một câu dễ hiểu.
        const detail = isDone
            ? (job.output_mode === 'live_sync' ? 'Sẵn sàng nghe trên trang gốc' : 'Đã xuất video')
            : (job.message || '');
        const progress = Math.max(0, Math.min(100, Number(job.progress || 0)));
        // Việc còn dở sau khi máy chủ khởi động lại không còn "đang chạy": gọi đúng tên.
        const statusBadge = interrupted
            ? '<span class="course-status-badge status-interrupted">Gián đoạn</span>'
            : courseStatusBadge(badgeStatus);
        row.innerHTML = `
            <td>
                <div class="job-cell">
                    <div class="job-title">${sourceChip}${modeChip}<span class="job-title-text">${escapeHtml(historyJobTitle(job))}</span></div>
                    ${sourceLink}${interruptedNote}
                </div>
            </td>
            <td data-label="Trạng thái">${statusBadge}<div class="job-message">${escapeHtml(detail)}</div></td>
            <td data-label="Tiến độ"><div class="job-progress"><span>${progress}%</span><div class="job-progress-track"><span style="width:${progress}%"></span></div></div></td>
            <td data-label="Thời điểm"><span class="job-time">${escapeHtml(formatJobTime(job.updated_at || job.created_at))}</span></td>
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
            throw new Error(data.detail || 'Không tải được lịch sử xử lý');
        }
        const jobs = data.jobs || [];
        // Poll 5s: chi cham vao DOM khi du lieu THAT SU doi. Neu khong, moi lan
        // poll se dung lai 25 hang -> mat vi tri cuon va nhap nhay khong can.
        const signature = jobs.map(j => `${j.id}:${j.status}:${j.progress}:${j.updated_at}`).join('|');
        if (signature === historyLastSignature) return;
        historyLastSignature = signature;
        historyAllJobs = jobs;
        applyHistoryView();
    } catch (err) {
        recentJobsTableBody.innerHTML = `<tr><td colspan="5" class="courses-empty">Không tải được lịch sử: ${escapeHtml(err.message)}</td></tr>`;
    }
}

if (historySearchInput) {
    historySearchInput.addEventListener('input', () => {
        historySearch = historySearchInput.value.trim().toLowerCase();
        historyVisibleCount = HISTORY_PAGE_SIZE;  // doi bo loc thi ve lai trang dau
        applyHistoryView();
    });
}

document.querySelectorAll('[data-history-filter]').forEach((chip) => {
    chip.addEventListener('click', () => {
        historyFilter = chip.dataset.historyFilter;
        historyVisibleCount = HISTORY_PAGE_SIZE;
        document.querySelectorAll('[data-history-filter]').forEach((c) => {
            c.classList.toggle('is-active', c === chip);
        });
        applyHistoryView();
    });
});

if (historyMoreBtn) {
    historyMoreBtn.addEventListener('click', () => {
        historyVisibleCount += HISTORY_PAGE_SIZE;
        applyHistoryView();
    });
}

async function redoJob(jobId) {
    try {
        const response = await fetch(`/api/jobs/history/${encodeURIComponent(jobId)}`);
        const snapshot = await response.json();
        if (!response.ok) {
            throw new Error(snapshot.detail || 'Không lấy được thông tin việc cũ');
        }

        // Job bi "gian doan" (server restart giua chung) co the la mot ban
        // live-sync DO DANG con giu ban dich + cue TTS da cache tren dia (vd:
        // 228/1977 cue). Kiem tra co artifact hong khop URL nay khong TRUOC
        // khi tao job moi tu dau — neu co, di qua duong resumeBrokenSync (nhu
        // nut "Lam lai" cua the "Ban dich con dang") de dung lai ca hai, thay
        // vi bat nguoi dung dan lai toan bo ban dich va TTS lai tu dau.
        const sourceUrl = snapshot.source_url || snapshot.url;
        if (sourceUrl) {
            try {
                const artifactsRes = await fetch('/api/live-sync/artifacts');
                const artifactsData = await artifactsRes.json();
                const match = (artifactsData.artifacts || []).find(a => a.source_url === sourceUrl);
                if (match) {
                    await redoBrokenSync(match.sync_id, sourceUrl);
                    return;
                }
            } catch (_err) {
                // Khong doc duoc danh sach artifact -> roi xuong duong cu ben duoi.
            }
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
            throw new Error(payload.detail || 'Không tạo được việc mới');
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
            throw new Error(snapshot.detail || 'Không lấy được thông tin việc');
        }
        showResult(snapshot);
        if (window.uiShell) window.uiShell.goTo('workspace');
        if (resultCard) resultCard.scrollIntoView({ behavior: 'smooth' });
        return true;
    } catch (err) {
        showError(err.message);
        return false;
    }
}

async function deleteJobHistory(jobId) {
    if (!confirm('Ban co chac muon xoa job nay? Toan bo du lieu input/output lien quan se bi xoa vinh vien.')) return;

    try {
        const response = await fetch(`/api/jobs/history/${encodeURIComponent(jobId)}/delete`, { method: 'POST' });
        const payload = await response.json();
        if (!response.ok) {
            throw new Error(payload.detail || 'Không xóa được');
        }
        if (currentJobId === jobId) {
            currentJobId = null;
            clearActiveJob();
            resultCard.classList.add('hidden');
            formCard.classList.remove('hidden');
        }
        await loadRecentJobs();
    } catch (err) {
        toast(err.message || 'Lỗi khi xóa.', 'error');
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
        } else if (button.dataset.jobAction === 'youtube') {
            // Mở thẻ kết quả rồi đăng luôn: tiến độ hiện trên nút của thẻ đó.
            viewJobAgain(jobId).then((ok) => { if (ok) startYoutubeUpload(jobId); });
        } else if (button.dataset.jobAction === 'delete') {
            deleteJobHistory(jobId);
        }
    });
}

if (refreshRecentJobsBtn) {
    refreshRecentJobsBtn.addEventListener('click', loadRecentJobs);
}

// ── Bản lồng tiếng dở dang ──────────────────────────────────────
// Job bị mất điện/hủy giữa chừng để lại manifest "zombie" (ready < total).
// Extension vẫn resolve ra nó, phát được một phần rồi im lặng — trước đây
// không có chỗ nào trong UI cho biết điều đó. Bảng "Lịch sử" chỉ biết về JOB,
// không biết độ hoàn chỉnh của ARTIFACT, nên cần danh sách riêng này.
function formatBytes(n) {
    const mb = Number(n || 0) / 1e6;
    return mb >= 1 ? `${mb.toFixed(1)} MB` : `${Math.round(Number(n || 0) / 1024)} KB`;
}

function renderBrokenSyncArtifacts(data) {
    if (!brokenSyncCard || !brokenSyncList) return;
    const items = (data && data.artifacts) || [];
    if (!items.length) {
        brokenSyncCard.classList.add('hidden');
        return;
    }
    brokenSyncCard.classList.remove('hidden');
    if (brokenSyncSummary) {
        brokenSyncSummary.textContent =
            `${items.length} bản chưa hoàn tất — chiếm ${formatBytes(data.reclaimable_bytes)}. `
            + 'Tiện ích chỉ phát được phần đầu rồi im lặng. Làm lại để hoàn tất, hoặc xóa để dọn chỗ.';
    }
    const brokenSyncToggle = $('brokenSyncToggle');
    if (brokenSyncToggle) brokenSyncToggle.textContent = `Xem ${items.length} bản dở dang`;

    brokenSyncList.innerHTML = '';
    items.forEach((a) => {
        const card = document.createElement('article');
        card.className = 'li-course-card';
        const corrupt = a.health === 'corrupt';
        const url = a.source_url || '';
        card.innerHTML = `
            <header class="li-course-head">
                <div class="li-course-ident">
                    <h3 class="li-course-name">${escapeHtml(a.lecture_id || a.sync_id)}</h3>
                    <p class="li-course-slug">${escapeHtml(url || a.sync_id)}</p>
                </div>
                <span class="course-status-badge status-${corrupt ? 'error' : 'pending'}">
                    ${corrupt ? 'Hỏng file' : 'Dở dang'}
                </span>
            </header>
            <div class="li-progress">
                <div class="li-progress-track"><span class="li-progress-fill" style="width:${Number(a.percent) || 0}%"></span></div>
                <span class="li-progress-count">${a.segments_ready}/${a.segments_total} câu</span>
            </div>
            <div class="li-course-stats">
                <span class="li-stat">${Number(a.percent) || 0}% hoàn tất</span>
                <span class="li-stat">${formatBytes(a.audio_bytes)}</span>
                ${Number(a.translated_cues) ? `<span class="li-stat li-stat-done">giữ ${a.translated_cues} câu đã dịch</span>` : ''}
                ${a.audio_exists ? '' : '<span class="li-stat li-stat-error">mất file audio</span>'}
            </div>
            <div class="li-course-actions">
                <button type="button" class="btn-secondary btn-sm" data-sync-action="redo"
                        data-sync-id="${escapeHtml(a.sync_id)}" data-sync-url="${escapeHtml(url)}"
                        ${corrupt ? 'disabled' : ''}>Làm lại</button>
                <button type="button" class="btn-ghost btn-sm" data-sync-action="delete"
                        data-sync-id="${escapeHtml(a.sync_id)}">Xóa</button>
            </div>
        `;
        brokenSyncList.appendChild(card);
    });
}

async function loadBrokenSyncArtifacts() {
    if (!brokenSyncList) return;
    try {
        const response = await fetch('/api/live-sync/artifacts');
        if (!response.ok) throw new Error('Không tải được danh sách');
        renderBrokenSyncArtifacts(await response.json());
    } catch (_err) {
        if (brokenSyncCard) brokenSyncCard.classList.add('hidden');
    }
}

// "Làm lại" phải KHÔNG bắt nhập lại gì cả. Hai thứ tưởng đã mất thực ra vẫn còn:
//   • Cấu hình (giọng/engine/chế độ) — trong job snapshot cũ, không phải manifest.
//   • Bản dịch của MỌI cue — trong chính manifest dở dang (TTS dừng giữa chừng
//     không làm mất bản dịch; thực tế gặp: 1977/1977 cue đã dịch, 228 kịp TTS).
// Server trả cả hai qua /resume-plan; ta POST thẳng /api/jobs kèm
// `resume_from_sync_id` để pipeline tự nạp lại bản dịch ở bước chờ dịch.
async function redoBrokenSync(syncId, url) {
    if (!syncId) return;
    try {
        const planRes = await fetch(`/api/live-sync/artifacts/${encodeURIComponent(syncId)}/resume-plan`);
        const plan = await planRes.json();
        if (!planRes.ok) throw new Error(plan.detail || 'Không lấy được thông tin để chạy lại');

        const target = plan.source_url || url;
        if (!target) throw new Error('Bản này không lưu link gốc — không chạy lại tự động được.');

        // Không khôi phục được cấu hình cũ thì KHÔNG đoán bừa: đưa người dùng
        // về form với link điền sẵn để tự chọn, thà chậm còn hơn lồng sai giọng.
        if (!plan.settings_recovered) {
            if (window.uiShell) window.uiShell.goTo('workspace');
            if (urlInput) {
                urlInput.value = target;
                urlInput.dispatchEvent(new Event('input'));
            }
            setOutputMode('live_sync');
            outputModeTouched = true;
            updateOutputModeState();
            if (submitBtn) submitBtn.scrollIntoView({ block: 'center', behavior: 'smooth' });
            toast('Không tìm thấy cấu hình cũ — chọn giọng rồi bấm "Bắt đầu".');
            return;
        }

        const s = plan.settings || {};
        const formData = new FormData();
        formData.append('url', target);
        formData.append('output_mode', s.output_mode || 'live_sync');
        formData.append('resume_from_sync_id', syncId);
        // Dùng lại phụ đề/bản dịch đã tải được; rebuild để ghi đè bản dở dang
        // thay vì đẻ thêm artifact thứ hai cho cùng video.
        formData.append('use_cache', 'on');
        formData.append('force_rebuild_live_sync', 'on');
        if (s.tts_engine) formData.append('tts_engine', s.tts_engine);
        if (s.voice) formData.append('voice', s.voice);
        if (s.content_mode) formData.append('content_mode', s.content_mode);
        if (s.ai_auto) formData.append('ai_auto', 'on');
        if (s.auto_translate) formData.append('auto_translate', 'on');
        if (s.create_presentation) formData.append('create_presentation', 'on');
        if (typeof currentCookieRef !== 'undefined' && currentCookieRef) {
            formData.append('cookie_ref', currentCookieRef);
        }

        const response = await fetch('/api/jobs', { method: 'POST', body: formData });
        const payload = await response.json();
        if (!response.ok) throw new Error(payload.detail || 'Lỗi tạo việc');

        if (window.uiShell) window.uiShell.goTo('workspace');
        currentJobId = payload.id;
        saveActiveJob(payload.id);
        showProgress();
        startSSE(payload.id);
        toast(plan.can_reuse_translation
            ? `Đang chạy lại với giọng "${s.voice || 'mặc định'}" — dùng lại ${plan.translated_cues} câu đã dịch, không cần dán lại.`
            : `Đang chạy lại với giọng "${s.voice || 'mặc định'}".`);
    } catch (err) {
        toast(err.message || 'Không chạy lại được bản này.');
    }
}

async function deleteBrokenSync(syncId) {
    if (!syncId) return;
    try {
        const response = await fetch(`/api/live-sync/artifacts/${encodeURIComponent(syncId)}`, { method: 'DELETE' });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data.detail || 'Không xóa được');
        toast(`Đã xóa, giải phóng ${formatBytes(data.freed_bytes)}.`);
        await loadBrokenSyncArtifacts();
    } catch (err) {
        toast(err.message || 'Không xóa được bản lồng tiếng này.');
    }
}

if (brokenSyncList) {
    brokenSyncList.addEventListener('click', (event) => {
        const btn = event.target.closest('[data-sync-action]');
        if (!btn) return;
        if (btn.dataset.syncAction === 'redo') {
            redoBrokenSync(btn.dataset.syncId, btn.dataset.syncUrl);
        } else if (btn.dataset.syncAction === 'delete') {
            deleteBrokenSync(btn.dataset.syncId);
        }
    });
}

if (refreshBrokenSyncBtn) {
    refreshBrokenSyncBtn.addEventListener('click', loadBrokenSyncArtifacts);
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
        learningScoresTableBody.innerHTML = '<tr><td colspan="5" class="courses-empty">Chưa có bài làm nào.</td></tr>';
        return;
    }
    learningScoresTableBody.innerHTML = '';
    scores.forEach(score => {
        const row = document.createElement('tr');
        const percent = Number(score.percent || 0);
        row.innerHTML = `
            <td><small>${escapeHtml(score.source_url || score.sync_id || '')}</small><br><small>${escapeHtml(score.completed_at || '')}</small></td>
            <td data-label="Điểm"><strong class="learning-score">${percent}%</strong><br><small>${Number(score.score || 0)}/${Number(score.max_score || 0)}</small></td>
            <td data-label="Đã làm">${Number(score.answered_questions || 0)}/${Number(score.total_questions || 0)}</td>
            <td data-label="Mức tư duy">${renderBloomSummary(score.bloom)}</td>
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
            throw new Error(data.detail || 'Không tải được điểm số');
        }
        renderLearningScores(data.scores || []);
    } catch (err) {
        learningScoresTableBody.innerHTML = `<tr><td colspan="5" class="courses-empty">Không tải được điểm số: ${escapeHtml(err.message)}</td></tr>`;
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
                importQuizTranslationStatus.className = 'import-quiz-status course-resume-ok';
                loadLearningScores();
            } catch (err) {
                importQuizTranslationStatus.textContent = `❌ Lỗi: ${err.message}`;
                importQuizTranslationStatus.className = 'import-quiz-status course-resume-error';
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
            const label = running.title || running.lecture_id || 'Bài học';
            const msg = running.current_message || 'Đang xử lý...';
            courseDetailCurrentStep.textContent = `Đang xử lý: ${label} — ${msg}`;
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
            links.push(`<a href="${escapeHtml(lecture.manifest_url)}" target="_blank" rel="noreferrer">Dữ liệu đồng bộ</a>`);
        }
        if (lecture.audio_url) {
            links.push(`<a href="${escapeHtml(lecture.audio_url)}" target="_blank" rel="noreferrer">Nghe audio</a>`);
        }
        if (lecture.url) {
            links.push(`<a href="${escapeHtml(lecture.url)}" target="_blank" rel="noreferrer">Mở trên Udemy</a>`);
        }
        const liveLine = lecture.status === 'running' && lecture.current_message
            ? `<br><small class="course-current-line">${escapeHtml(lecture.current_message)}</small>`
            : '';
        row.innerHTML = `
            <td>${escapeHtml(lecture.order || '')}</td>
            <td>
                <strong>${escapeHtml(lecture.title || lecture.lecture_id || 'Bài học')}</strong>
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
            throw new Error(data.detail || 'Không tải được chi tiết khóa học');
        }
        renderCourseDetail(data);
    } catch (err) {
        if (courseDetailPanel && courseDetailTitle && courseDetailTableBody) {
            courseDetailTitle.textContent = 'Không tải được chi tiết khóa học';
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
    setCourseResumeStatus('Đã gửi yêu cầu, đang chờ máy chủ xác nhận...');
    try {
        const response = await fetch(`/api/courses/${encodeURIComponent(targetCourseId)}/resume`, {
            method: 'POST',
        });
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.detail || 'Không tiếp tục được khóa học');
        }
        selectedCourseId = targetCourseId;
        setCourseResumeStatus('Đã nhận, đang tiếp tục xử lý...', 'success');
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
            throw new Error(data.detail || 'Không hủy được tiến trình khóa học');
        }
        setCourseResumeStatus(data.message || 'Đã gửi yêu cầu hủy.', 'success');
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
pollWhileVisible(loadCourses, COURSE_POLL_MS);
pollWhileVisible(() => {
    if (selectedCourseId && courseDetailPanel && !courseDetailPanel.classList.contains('hidden')) {
        loadCourseDetail(selectedCourseId);
    }
}, COURSE_POLL_MS);

loadRecentJobs();
pollWhileVisible(loadRecentJobs, COURSE_POLL_MS);
// Danh sách bản dở dang chỉ hiện ở tab Lịch sử, và mỗi lần quét đọc mọi thư
// mục live_sync trên server chính: chỉ quét khi tab đó đang mở, 60s/lần, cộng
// một lần ngay lúc mở tab (ui.js đổi tab, kể cả khi khôi phục tab cũ, bằng
// cách bật class is-active trên panel).
const historyPanel = $('panel-history');
const isHistoryTabActive = () => Boolean(historyPanel && historyPanel.classList.contains('is-active'));
if (isHistoryTabActive()) loadBrokenSyncArtifacts();
pollWhileVisible(loadBrokenSyncArtifacts, BROKEN_SYNC_POLL_MS, isHistoryTabActive);
if (historyPanel) {
    let historyWasActive = isHistoryTabActive();
    new MutationObserver(() => {
        const active = isHistoryTabActive();
        if (active && !historyWasActive) loadBrokenSyncArtifacts();
        historyWasActive = active;
    }).observe(historyPanel, { attributes: true, attributeFilter: ['class'] });
}
loadLearningScores();
pollWhileVisible(loadLearningScores, COURSE_POLL_MS);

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
        if (text && detectPlatform(text).clipboardAutofill) {
            urlInput.value = text;
            urlInput.select();
            // Set value truc tiep khong tu bat 'input' — bat tay de panel
            // cookies/output-mode dong bo ngay, khong doi nguoi dung go them.
            urlInput.dispatchEvent(new Event('input'));
        }
    } catch {
        // Clipboard access denied.
    }
});

// O trong luc tai trang -> khong panel cookie nao (dung quy tac chung).
// checkCookieStatus() (probe CDP toi fpt.udemy.com) chi chay khi o URL da
// san co san mot link Udemy — truoc day no chay VO DIEU KIEN moi lan tai
// trang, ke ca khi o trong hoac dang go link Coursera/YouTube/khac.
syncCookiePanelForUrl(urlInput.value.trim());
if (isUdemyLink(urlInput.value)) checkCookieStatus();

// ─── Drama Voice Cast Review Panel ───

function showVoiceCastPanel(voiceCast, voices) {
    const tableBody = $('voiceCastTableBody');
    if (!tableBody) return;
    tableBody.innerHTML = '';

    const entries = voiceCast.entries || [];
    entries.forEach(entry => {
        const row = document.createElement('tr');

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

        // Character Name & ID
        const tdChar = document.createElement('td');
        tdChar.style.padding = '8px 10px';
        tdChar.innerHTML = `<strong>${escapeHtml(entry.name || entry.character_id)}</strong><br><small>${escapeHtml(entry.character_id)}</small>`;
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
        tdVoice.innerHTML = `<span class="cast-voice-name">${escapeHtml(entry.voice_name)}</span>`;
        row.appendChild(tdVoice);

        // Match reasons and score
        const tdMatch = document.createElement('td');
        tdMatch.style.padding = '8px 10px';
        tdMatch.style.textAlign = 'right';
        const score = entry.match_score ? Math.round(entry.match_score) : 100;
        const reasons = (entry.match_reasons || []).join(', ');
        tdMatch.innerHTML = `<strong class="cast-score">${score}</strong><br><small title="${escapeHtml(reasons)}">${escapeHtml(reasons || 'Fallback / Ghì đè')}</small>`;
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

const isValidLink = (v) => detectPlatform(v).supportsPreview;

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
                    <div class="preview-sub-en">${escapeHtml(seg.text)}</div>
                    <div class="preview-sub-vi">${escapeHtml(seg.translation)}</div>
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
        const gender = voice.gender === 'nam' ? 'Nam' : 'Nữ';
        
        const isCurrentlySelected = voiceSelect && voiceSelect.value === voice.name && !cloneVoiceCheck.checked;
        const deleteBtnHtml = voice.is_custom ? 
            `<button type="button" class="btn-delete-voice" data-voice="${escapeHtml(voice.name)}">Xóa</button>` : '';

        item.innerHTML = `
            <div class="audition-info">
                <div class="audition-name">${escapeHtml(voice.name)} <span class="label-hint">· ${gender}</span></div>
                <div class="audition-desc">${escapeHtml(voice.description || 'Giọng có sẵn')}</div>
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
        clickedButton.textContent = 'Đang phát';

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

// Loi tat tu o chon giong (tab Tao job) sang tab Cai dat, noi thuc su quan ly
// thu vien giong. Bam thang vao nut tab co san thay vi goi API rieng — ui.js
// da gan san handler cho moi .tab-btn[data-tab].
const goToVoiceLibraryBtn = $('goToVoiceLibraryBtn');
if (goToVoiceLibraryBtn) {
    goToVoiceLibraryBtn.addEventListener('click', () => {
        const settingsTab = $('tab-settings');
        if (settingsTab) settingsTab.click();
        const card = $('voiceLibraryCard');
        if (card) card.scrollIntoView({ block: 'start', behavior: 'smooth' });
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
