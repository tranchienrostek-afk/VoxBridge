"""Named dashboard states for screenshots.

Each state is a JavaScript snippet that drives the page through its own ids and
its own global functions (`showProgress`, `updateProgress`, `showResult`...).
Nothing here depends on layout, so the same list captures the old UI and the
new UI and the two galleries line up state for state.

All sample text is synthetic. Real job data only enters through API fixtures.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class State:
    name: str
    setup: str = ""
    full_page: bool = True


_SAMPLE_LOG = """
const lines = [
  ['16:36:14', 'Đã tải phụ đề tiếng Anh chính thức (148 câu).'],
  ['16:36:15', '[REALIGN] cues: 148 → 131, dur median/p90: 5.8/9.4s'],
  ['16:36:41', 'Dịch xong 131/131 câu bằng AI.'],
  ['16:37:02', 'Bắt đầu TTS VieNeu: 6 worker song song.'],
  ['16:38:20', 'TTS 81/131 câu — đã xuất audio tới 06:42.'],
];
lines.forEach(([time, text]) => addTerminalLine(time, text));
"""

_SAMPLE_PROGRESS = (
    "showProgress();"
    "updateProgress({status: 'translating', progress: 62, message: 'Đang lồng tiếng 81/131 câu',"
    " elapsed_seconds: 126, eta_seconds: 95});"
    + _SAMPLE_LOG
    + """
const perf = document.getElementById('perfPanel');
if (perf) {
  perf.classList.remove('hidden');
  const set = (id, text) => { const el = document.getElementById(id); if (el) el.textContent = text; };
  const meter = (id, pct) => { const el = document.getElementById(id); if (el) el.style.width = pct + '%'; };
  set('perfPhase', 'Đang lồng tiếng'); set('perfCpu', '86%'); set('perfCpuSub', '12 nhân');
  set('perfRam', '91%'); set('perfRamSub', '14,6 / 16 GB'); set('perfSpeed', '0,85×');
  set('perfSpeedSub', 'chậm hơn thời gian thực'); set('perfDone', '81 / 131');
  set('perfDoneSub', '62%'); set('perfEta', '16:41'); set('perfEtaSub', 'còn khoảng 2 phút');
  meter('perfCpuMeter', 86); meter('perfRamMeter', 91); meter('perfDoneMeter', 62);
}
"""
)

_SAMPLE_TRANSCRIPT = """
const transcript = [
  'Welcome back. In this lesson we look at how agents decide which tool to call.',
  'An agent reads the task, then picks one action at a time.',
  'Each action returns an observation that the agent reads before the next step.',
  'This loop continues until the agent decides the task is complete.',
  'Let us walk through a concrete example with a customer support ticket.',
].map((text, i) => ({ idx: i + 1, text }));
showProgress();
updateProgress({status: 'awaiting_translation', progress: 55, message: 'Chờ bản dịch tay',
  elapsed_seconds: 41, eta_seconds: null, transcript_en: transcript});
"""

_SAMPLE_COURSE_ROWS = """
renderCourses([
  {course_id: '4412', course_slug: 'agentic-ai-foundations', status: 'running', done: 12, total_videos: 38,
   pending: 25, error: 1, current_lecture_title: 'Tool calling in practice', current_message: 'TTS 44/120 câu'},
  {course_id: '3920', course_slug: 'docker-for-developers', status: 'done', done: 54, total_videos: 54,
   pending: 0, error: 0},
  {course_id: '2871', course_slug: 'sql-performance-tuning', status: 'error', done: 7, total_videos: 22,
   pending: 13, error: 2},
]);
"""

# The redesigned course view has sub-sections; the old one ignores the second argument.
_COURSES_CREATE = "window.uiShell.goTo('courses', 'create');" + _SAMPLE_COURSE_ROWS

_COURSES_PROGRESS = """
window.uiShell.goTo('courses', 'progress');
const firstBatch = document.querySelector('[data-li-course-action="detail"]');
if (firstBatch) firstBatch.click();
"""

_COURSES_UDEMY = "window.uiShell.goTo('courses', 'udemy');" + _SAMPLE_COURSE_ROWS

_COURSES_RUN = """
window.uiShell.goTo('courses', 'create');
const byId = (id) => document.getElementById(id);
const run = byId('translateListRun');
run.classList.remove('hidden');
run.dataset.state = 'running';
byId('translateListRunPhase').textContent = 'Đang lồng tiếng video 3/6';
byId('translateListRunSub').textContent = '2/6 video xong · đang chạy 1 · 2 chờ · 1 lỗi';
byId('translateListRunPct').textContent = '39%';
byId('translateListRunRing').style.strokeDashoffset = String(163.36 * (1 - 0.39));
byId('translateListRunNow').classList.remove('hidden');
byId('translateListRunNowTitle').textContent = 'Tool calling in practice';
byId('translateListRunNowMsg').textContent = 'Đang đọc 44/120 câu';
byId('translateListRunNowBar').style.width = '37%';
byId('translateListRunCancelBtn').classList.remove('hidden');
const rows = [
  ['done', 'What is an agent?', 'Xong'], ['done', 'The agent loop', 'Xong'],
  ['running', 'Tool calling in practice', '37%'], ['error', 'Memory and state', 'Lỗi'],
  ['pending', 'Evaluating agents', 'Chờ'], ['pending', 'Shipping to production', 'Chờ'],
];
byId('translateListRunList').innerHTML = rows.map(([status, title, badge], i) => `
  <li class="tl-run-item is-${status}" style="--i:${i}"${status === 'running' ? ' data-current' : ''}>
    <span class="tl-run-dot" aria-hidden="true"></span>
    <span class="tl-run-title">${title}</span>
    <span class="tl-run-badge">${badge}</span>
    ${status === 'error' ? '<span class="tl-run-err">HTTP 403 khi tải phụ đề</span>' : ''}
  </li>`).join('');
run.scrollIntoView();
"""

_SAMPLE_LEARNING = """
window.uiShell.goTo('learning');
renderLearningScores([
  {source_url: 'https://www.youtube.com/watch?v=dQw4w9WgXcQ', completed_at: '2026-11-28 21:14', percent: 80,
   score: 8, max_score: 10, answered_questions: 10, total_questions: 10,
   bloom: {remember: {percent: 100}, understand: {percent: 75}, apply: {percent: 67}},
   final_reflection: 'Nhầm giữa observation và action ở câu 7.'},
  {source_url: 'https://www.coursera.org/learn/intro-to-healthcare/lecture/ysgBK', completed_at: '2026-11-27 08:02',
   percent: 63, score: 5, max_score: 8, answered_questions: 6, total_questions: 8,
   bloom: {remember: {percent: 100}, understand: {percent: 50}, apply: {percent: 33}},
   final_reflection: 'Cần xem lại phần DRG.'},
]);
"""

STATES: tuple[State, ...] = (
    State("01-job-empty"),
    State(
        "02-job-udemy-options",
        """
const url = document.getElementById('urlInput');
url.value = 'https://fpt.udemy.com/course/agentic-ai/learn/lecture/412233';
url.dispatchEvent(new Event('input'));
['voiceDetailGroup', 'subtitleSection', 'advancedGroup'].forEach(id => { document.getElementById(id).open = true; });
const mode = document.getElementById('subtitleModeSelect');
mode.value = 'burn_in'; mode.dispatchEvent(new Event('change', {bubbles: true}));
""",
    ),
    State(
        "02b-job-ai-auto",
        """
const url = document.getElementById('urlInput');
url.value = 'https://www.youtube.com/watch?v=dQw4w9WgXcQ';
url.dispatchEvent(new Event('input'));
const ai = document.getElementById('aiAutoCheck');
ai.checked = true; ai.dispatchEvent(new Event('change', {bubbles: true}));
document.getElementById('voiceDetailGroup').open = true;
""",
    ),
    State(
        "03-job-reading",
        """
const url = document.getElementById('urlInput');
url.value = 'https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents';
url.dispatchEvent(new Event('input'));
""",
    ),
    State("04-job-progress", _SAMPLE_PROGRESS),
    State("05-job-awaiting-translation", _SAMPLE_TRANSCRIPT),
    State(
        "06-job-result-video",
        """
showProgress();
showResult({id: 'demo1234', status: 'done', output_mode: 'video', output_file: 'tool_calling_vi.mp4',
  subtitle_file: 'tool_calling_vi.srt', subtitle_ass_file: 'tool_calling_vi.ass',
  presentation_file: 'tool_calling_present.mp4'});
""",
    ),
    State(
        "07-job-result-live-sync",
        """
showProgress();
showResult({id: 'demo5678', status: 'done', output_mode: 'live_sync', url: 'https://www.youtube.com/watch',
  live_sync: {sync_id: 'youtube_dQw4w9WgXcQ_1f3a9c', audio_url: '', manifest_url: '#',
    source_url: 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'}});
""",
    ),
    State(
        "08-job-error",
        "showError('Không tải được video: HTTP 403 từ máy chủ nguồn. Kiểm tra lại phiên đăng nhập rồi thử lại.');",
    ),
    State("09a-courses-create", _COURSES_CREATE),
    State("09b-courses-progress", _COURSES_PROGRESS),
    State("09c-courses-udemy", _COURSES_UDEMY),
    State("09d-courses-batch-running", _COURSES_RUN),
    State("10-history", "window.uiShell.goTo('history');"),
    State("11-learning", _SAMPLE_LEARNING),
    State("12-settings", "window.uiShell.goTo('settings');"),
    State(
        "13-modal-voice-extractor",
        "window.uiShell.goTo('settings'); document.getElementById('btnOpenExtractor').click();",
        full_page=False,
    ),
)


def select(names: str) -> tuple[State, ...]:
    """Return the states whose name contains any of the comma-separated fragments."""
    if names in ("", "all"):
        return STATES
    wanted = [fragment.strip() for fragment in names.split(",") if fragment.strip()]
    return tuple(state for state in STATES if any(fragment in state.name for fragment in wanted))
