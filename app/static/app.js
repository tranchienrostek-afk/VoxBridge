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
const contentModeSelect = $('contentModeSelect');
const aiAutoCheck = $('aiAutoCheck');
const manualControls = $('manualControls');
const srtDownloadLink = $('srtDownloadLink');
const liveSyncRebuildGroup = $('liveSyncRebuildGroup');
const forceRebuildLiveSyncCheck = $('forceRebuildLiveSyncCheck');

const cookieCheckBtn = $('cookieCheckBtn');
const cookieLaunchBtn = $('cookieLaunchBtn');
const cookieExportBtn = $('cookieExportBtn');
const cookieStatus = $('cookieStatus');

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

const videoPlayer = $('videoPlayer');
const videoSource = $('videoSource');
const downloadLink = $('downloadLink');
const liveSyncResult = $('liveSyncResult');
const liveSyncIdText = $('liveSyncIdText');
const liveSyncAudioPreview = $('liveSyncAudioPreview');
const liveSyncManifestLink = $('liveSyncManifestLink');
const liveSyncUdemyLink = $('liveSyncUdemyLink');
const copyLiveSyncIdBtn = $('copyLiveSyncIdBtn');
const newJobBtn = $('newJobBtn');
const retryBtn = $('retryBtn');
const errorMessage = $('errorMessage');

const STAGES = ['downloading', 'transcribing', 'awaiting_translation', 'translating', 'analyzing_characters', 'casting_voices', 'awaiting_cast_review', 'dubbing', 'merging', 'rendering_subtitles', 'done'];

let gVoices = [];
let outputModeTouched = false;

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
    if (submitBtn) {
        const text = submitBtn.querySelector('.btn-text');
        if (text) {
            text.textContent = isLiveSync ? 'Tao Live Sync Audio' : 'Bat dau Dich Video';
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

function setOutputMode(mode) {
    const option = document.querySelector(`input[name="output_mode"][value="${mode}"]`);
    if (!option) return;
    option.checked = true;
    updateOutputModeState();
}

function autoSelectOutputModeForUrl(value) {
    if (outputModeTouched) return;
    const url = (value || '').trim();
    if (isUdemyLink(url)) {
        setOutputMode('live_sync');
    } else if (isYoutubeLink(url)) {
        setOutputMode('video');
    }
}

// YouTube links don't need cookies — hint the user.
const isYoutubeLink = (v) => /(^|\.)youtube\.com\//i.test(v) || /(^|\.)youtu\.be\//i.test(v);
urlInput.addEventListener('input', () => {
    autoSelectOutputModeForUrl(urlInput.value);
    if (isYoutubeLink(urlInput.value.trim())) {
        setCookieStatus('Link YouTube — không cần cookies. Bấm "Bắt đầu Dịch Video" là chạy.', 'success');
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

    const url = urlInput.value.trim();
    if (!url) return;

    const formData = new FormData();
    formData.append('url', url);
    if (cookiesInput.files.length > 0) {
        formData.append('cookies', cookiesInput.files[0]);
    } else if (currentCookieRef) {
        formData.append('cookie_ref', currentCookieRef);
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

    const outputMode = selectedOutputMode();
    formData.append('output_mode', outputMode);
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
        const response = await fetch('/api/jobs', {
            method: 'POST',
            body: formData,
        });

        const payload = await response.json();
        if (!response.ok) {
            throw new Error(payload.detail || 'Lỗi tạo job');
        }

        currentJobId = payload.id;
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
    const evtSource = new EventSource(`/api/jobs/${jobId}/stream`);

    evtSource.addEventListener('progress', (e) => {
        const data = JSON.parse(e.data);
        updateProgress(data);
    });

    evtSource.addEventListener('complete', (e) => {
        const data = JSON.parse(e.data);
        evtSource.close();
        updateProgress(data);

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

    if ($('previewPanel')) $('previewPanel').classList.add('hidden');
    if (liveSyncAudioPreview) {
        liveSyncAudioPreview.pause();
        liveSyncAudioPreview.removeAttribute('src');
    }
    if (currentPreviewAudio) {
        currentPreviewAudio.pause();
        currentPreviewAudio = null;
    }
}

newJobBtn.addEventListener('click', resetToForm);
retryBtn.addEventListener('click', resetToForm);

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
const isValidLink = (v) => isYoutubeLink(v) || isUdemyLink(v);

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
        alert(err.message || 'Lỗi khi tạo audio thử giọng.');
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
            alert('Vui lòng điền đầy đủ Link YouTube và Tên giọng nói.');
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

            alert(err.message || 'Lỗi khi trích xuất giọng nói.');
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

            alert(`Đã lưu giọng nói '${name}' thành công và cấu hình cho dự án!`);

        } catch (err) {
            btnSaveExtractor.disabled = false;
            btnSaveExtractor.textContent = 'Lưu vào thư viện';
            alert(err.message || 'Lỗi khi lưu giọng nói.');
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
        
        alert(`Đã xóa giọng '${voiceName}' thành công.`);
    } catch (err) {
        alert(err.message || 'Lỗi khi xóa giọng nói.');
    }
}
