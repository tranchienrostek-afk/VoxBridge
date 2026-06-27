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
const newJobBtn = $('newJobBtn');
const retryBtn = $('retryBtn');
const errorMessage = $('errorMessage');

const STAGES = ['downloading', 'transcribing', 'awaiting_translation', 'translating', 'dubbing', 'merging', 'done'];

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
        const voices = data.voices || [];
        voices.forEach(v => {
            const opt = document.createElement('option');
            opt.value = v.name;
            const gender = v.gender === 'nam' ? '♂' : '♀';
            opt.textContent = `${gender} ${v.name}${v.description ? ' — ' + v.description : ''}${v.is_default ? ' (mặc định)' : ''}`;
            voiceSelect.appendChild(opt);
        });
    } catch (e) {
        // fail-open: voice selector stays empty
    }
}
loadVoices();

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

// YouTube links don't need cookies — hint the user.
const isYoutubeLink = (v) => /(^|\.)youtube\.com\//i.test(v) || /(^|\.)youtu\.be\//i.test(v);
urlInput.addEventListener('input', () => {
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

    evtSource.onerror = () => {
        evtSource.close();
        setTimeout(() => {
            if (!progressCard.classList.contains('hidden')) {
                showError('Mất kết nối với server. Hãy kiểm tra server còn chạy không.');
            }
        }, 3000);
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
    formCard.classList.add('hidden');
    progressCard.classList.remove('hidden');
    resultCard.classList.add('hidden');
    errorCard.classList.add('hidden');

    translationPanel.classList.add('hidden');
    translationTextarea.value = '';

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
    progressCard.classList.add('hidden');
    resultCard.classList.remove('hidden');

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
    }
}

function showError(msg) {
    formCard.classList.add('hidden');
    progressCard.classList.add('hidden');
    resultCard.classList.add('hidden');
    errorCard.classList.remove('hidden');
    errorMessage.textContent = msg;
}

function resetToForm() {
    formCard.classList.remove('hidden');
    progressCard.classList.add('hidden');
    resultCard.classList.add('hidden');
    errorCard.classList.add('hidden');
    urlInput.value = '';
    submitBtn.disabled = false;
    submitBtn.classList.remove('loading');
    currentJobId = null;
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
