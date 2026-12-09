(function () {
    'use strict';

    const $ = (id) => document.getElementById(`audiobook${id}`);
    const form = $('Form');
    if (!form) return;

    const API = '/api/audiobooks';
    const STORAGE_KEY = 'udemy-dubber:audiobook-job';
    const POLL_MS = 2000;
    const ACTIVE = new Set(['queued', 'synthesizing', 'rendering']);
    const RESUMABLE = new Set(['failed', 'interrupted']);
    const preset = $('Preset');
    const submit = $('Submit');
    const resume = $('Resume');
    const video = $('Video');
    const captions = $('Captions');
    const result = $('Result');
    const formError = $('FormError');
    let jobId;
    let job;
    let busy = false;

    function jobUrl() {
        return `${API}/${encodeURIComponent(jobId)}`;
    }

    async function request(url, options) {
        const response = await fetch(url, options);
        const data = await response.json().catch(() => null);
        if (!response.ok) {
            const detail = data?.detail;
            const error = new Error(typeof detail === 'string' ? detail : 'Yêu cầu không thành công.');
            error.status = response.status;
            throw error;
        }
        return data;
    }

    function updateButtons() {
        submit.disabled = busy || !preset.value || Boolean(jobId && (!job || ACTIVE.has(job.status)));
        resume.disabled = busy;
    }

    function setStatus(message) {
        $('Progress').classList.toggle('hidden', !message);
        const status = $('Status');
        if (status.textContent !== message) status.textContent = message;
    }

    function render() {
        const counts = job.total_cues ? ` · ${job.completed_cues}/${job.total_cues} đoạn đã đọc` : '';
        const states = {
            queued: 'Đang chờ xử lý',
            synthesizing: 'Đang tạo giọng đọc',
            rendering: 'Đang dựng video',
            completed: 'Video đã sẵn sàng',
            failed: 'Tạo video thất bại',
            interrupted: 'Quá trình tạo video bị gián đoạn',
        };
        const error = job.error?.message || (typeof job.error === 'string' ? job.error : '');
        setStatus(`${states[job.status] || 'Đang cập nhật tiến độ'}${counts}.${error ? ` ${error}` : ''}`);
        resume.classList.toggle('hidden', !RESUMABLE.has(job.status));
        const ready = job.status === 'completed';
        result.classList.toggle('hidden', !ready);
        if (ready && result.dataset.jobId !== jobId) {
            const artifacts = `${jobUrl()}/artifacts`;
            $('ResultTitle').textContent = job.title || 'Video sách nói';
            captions.src = `${artifacts}/captions`;
            video.src = `${artifacts}/video`;
            $('DownloadVideo').href = `${artifacts}/video?download=1`;
            $('DownloadAudio').href = `${artifacts}/audio?download=1`;
            $('DownloadCaptions').href = `${artifacts}/captions?download=1`;
            result.dataset.jobId = jobId;
        } else if (!ready && result.dataset.jobId) {
            captions.removeAttribute('src');
            video.removeAttribute('src');
            video.load();
            delete result.dataset.jobId;
        }
        updateButtons();
    }

    function acceptJob(state) {
        job = state;
        if (jobId !== state.id) {
            jobId = state.id;
            try { localStorage.setItem(STORAGE_KEY, jobId); } catch (_) { /* storage is optional */ }
        }
        render();
        if (ACTIVE.has(job.status)) setTimeout(poll, POLL_MS);
    }

    async function poll() {
        try {
            acceptJob(await request(jobUrl()));
        } catch (error) {
            if (error.status === 404) {
                jobId = null;
                job = null;
                try { localStorage.removeItem(STORAGE_KEY); } catch (_) { /* storage is optional */ }
                resume.classList.toggle('hidden', true);
                setStatus('Không tìm thấy lần tạo sách nói đã lưu. Bạn có thể tạo video mới.');
                updateButtons();
                return;
            }
            setStatus('Chưa cập nhật được tiến độ. Hệ thống sẽ thử lại.');
            setTimeout(poll, POLL_MS);
        }
    }

    async function loadVoices() {
        $('RetryVoices').classList.toggle('hidden', true);
        preset.options[0].textContent = 'Đang tải giọng đọc…';
        $('VoiceStatus').textContent = '';
        try {
            const { voices } = await request('/api/voices');
            const customNames = new Set(voices.filter((voice) => voice.is_custom).map((voice) => voice.name));
            const available = voices.filter((voice) => voice.name && !customNames.has(voice.name));
            if (!available.length) throw new Error('Không có giọng VieNeu có sẵn.');
            preset.textContent = '';
            for (const voice of available) {
                const option = document.createElement('option');
                option.value = voice.name;
                option.textContent = voice.description ? `${voice.name} — ${voice.description}` : voice.name;
                preset.appendChild(option);
            }
            preset.value = (available.find((voice) => voice.is_default) || available[0]).name;
            preset.disabled = false;
            $('VoiceStatus').textContent = '';
            updateButtons();
        } catch (_) {
            preset.options[0].textContent = 'Chưa có giọng đọc';
            $('VoiceStatus').textContent = 'Chưa tải được danh sách giọng VieNeu có sẵn.';
            $('RetryVoices').classList.toggle('hidden', false);
        }
    }

    function syncSource() {
        const useFile = $('UseFile').checked;
        $('DocumentGroup').classList.toggle('hidden', !useFile);
        $('TextGroup').classList.toggle('hidden', useFile);
        formError.textContent = '';
    }

    $('UseText').addEventListener('change', syncSource);
    $('UseFile').addEventListener('change', syncSource);
    $('RetryVoices').addEventListener('click', loadVoices);
    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        if (submit.disabled) return;
        formError.textContent = '';
        const body = new FormData();
        if ($('UseFile').checked) {
            const file = $('Document').files[0];
            if (!file) {
                formError.textContent = 'Chọn tệp .txt hoặc .md để tạo sách nói.';
                return;
            }
            body.set('document', file);
        } else {
            const text = $('Text').value;
            if (!text.trim()) {
                formError.textContent = 'Dán văn bản để tạo sách nói.';
                return;
            }
            body.set('text', text);
            body.set('format', $('Format').value);
        }
        body.set('preset', preset.value);
        const title = $('Title').value.trim();
        if (title) body.set('title', title);
        const cover = $('Cover').files[0];
        if (cover) body.set('cover', cover);
        busy = true;
        updateButtons();
        try {
            acceptJob(await request(API, { method: 'POST', body }));
        } catch (error) {
            formError.textContent = error.status ? error.message : 'Chưa gửi được yêu cầu tạo sách nói. Thử lại.';
        } finally {
            busy = false;
            updateButtons();
        }
    });

    resume.addEventListener('click', async () => {
        if (busy || !job || !RESUMABLE.has(job.status)) return;
        formError.textContent = '';
        busy = true;
        updateButtons();
        try {
            acceptJob(await request(`${jobUrl()}/resume`, { method: 'POST' }));
        } catch (error) {
            if (error.status === 409 || error.status === 404) {
                job = null;
                resume.classList.toggle('hidden', true);
                await poll();
            } else {
                setStatus(error.status ? error.message : 'Chưa gửi được yêu cầu tiếp tục. Thử lại.');
            }
        } finally {
            busy = false;
            updateButtons();
        }
    });

    syncSource();
    try { jobId = localStorage.getItem(STORAGE_KEY); } catch (_) { /* storage is optional */ }
    updateButtons();
    loadVoices();
    if (jobId) {
        setStatus('Đang khôi phục tiến độ sách nói…');
        poll();
    }
}());
