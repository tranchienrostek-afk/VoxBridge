import re
from pathlib import Path


STATIC_DIR = Path("app/static")


def test_dashboard_has_cookie_export_and_eta_elements():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")

    assert 'id="cookieCheckBtn"' in html
    assert 'id="cookieExportBtn"' in html
    assert 'id="cookieStatus"' in html
    assert 'id="elapsedTime"' in html
    assert 'id="etaTime"' in html


def test_frontend_submits_cookie_ref_and_formats_eta():
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert "currentCookieRef" in script
    assert "exportCookies" in script
    assert "formData.append('cookie_ref'" in script
    assert "formatDuration" in script


def test_frontend_auto_selects_live_sync_for_udemy_links():
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert "isUdemyLink" in script
    assert "autoSelectOutputModeForUrl" in script
    assert "outputModeTouched" in script
    assert "setOutputMode('live_sync')" in script


def test_frontend_auto_selects_live_sync_for_youtube_links_too():
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    match = re.search(
        r"function autoSelectOutputModeForUrl\([^)]*\)\s*\{(.*?)\n\}",
        script,
        re.DOTALL,
    )
    assert match, "autoSelectOutputModeForUrl function body not found"
    body = match.group(1)

    assert "isUdemyLink(url)" in body
    assert "isYoutubeLink(url)" in body
    assert "setOutputMode('live_sync')" in body


def test_styles_include_cookie_panel_and_progress_stats():
    css = (STATIC_DIR / "style.css").read_text(encoding="utf-8")

    assert ".cookie-panel" in css
    assert ".cookie-status" in css
    assert ".progress-stats" in css


def test_course_batch_ui_is_wired_to_live_sync_mode():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert 'id="courseBatchGroup"' in html
    assert 'id="processWholeCourseCheck"' in html
    assert "courseBatchGroup.classList.toggle('hidden', !isLiveSync)" in script


def test_frontend_posts_whole_course_jobs_to_courses_api():
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert "const isCourseBatch" in script
    assert "formData.append('course_url', url)" in script
    assert "fetch('/api/courses'" in script
    assert "loadCourses()" in script


def test_course_dashboard_fetches_renders_details_and_resume():
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert "async function loadCourses()" in script
    assert "async function loadCourseDetail" in script
    assert "async function resumeSelectedCourse" in script
    assert "setInterval(loadCourses" in script
    assert "data-course-action" in script


def test_course_dashboard_shows_currently_running_lecture_and_step():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert 'id="courseDetailCurrentStep"' in html
    assert "current_lecture_title" in script
    assert "current_message" in script
    assert "lectures.find(item => item.status === 'running')" in script
    assert "course-row-running" in script


def test_resume_button_gives_immediate_feedback_before_and_after_response():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert 'id="courseResumeStatus"' in html
    assert "function setCourseResumeStatus" in script

    match = re.search(
        r"async function resumeSelectedCourse\([^)]*\)\s*\{(.*?)\n\}",
        script,
        re.DOTALL,
    )
    assert match, "resumeSelectedCourse function body not found"
    body = match.group(1)
    assert "setCourseResumeStatus('Da gui yeu cau" in body
    assert "setCourseResumeStatus('Da nhan" in body


def test_single_job_survives_tab_close_via_localstorage():
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert "ACTIVE_JOB_STORAGE_KEY" in script
    assert "function saveActiveJob" in script
    assert "function clearActiveJob" in script
    assert "function loadActiveJobId" in script
    assert "async function restoreActiveJob" in script
    assert "localStorage.setItem(ACTIVE_JOB_STORAGE_KEY" in script
    assert "localStorage.removeItem(ACTIVE_JOB_STORAGE_KEY" in script
    assert "restoreActiveJob();" in script

    # Job creation must persist the id; completion/reset must clear it.
    assert "saveActiveJob(payload.id)" in script
    assert "clearActiveJob()" in script


def test_recent_jobs_dashboard_lists_and_can_redo_interrupted_jobs():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert 'id="recentJobsTableBody"' in html
    assert 'id="refreshRecentJobsBtn"' in html
    assert "async function loadRecentJobs" in script
    assert "async function redoJob" in script
    assert "fetch('/api/jobs/history')" in script
    assert "data-job-action" in script
    assert "'Bi gian doan (server da khoi dong lai)'" in script or "Bi gian doan (server da khoi dong lai)" in script
    assert "formData.append('use_cache', 'on')" in script
    assert "formData.append('url', snapshot.source_url || snapshot.url)" in script


def test_presentation_video_ui_is_wired():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    css = (STATIC_DIR / "style.css").read_text(encoding="utf-8")

    assert 'id="createPresentationCheck"' in html
    assert 'name="create_presentation"' in html
    assert 'id="presentationPlayer"' in html
    assert 'id="presentationSource"' in html
    assert 'id="togglePresentationBtn"' in html
    assert 'id="exportCombinedBtn"' in html
    assert 'id="combinedDownloadLink"' in html
    assert 'data-stage="rendering_presentation"' in html

    assert "createPresentationCheck" in script
    assert "formData.append('create_presentation', 'on')" in script
    assert "'rendering_presentation'" in script
    assert "function createPresentationSync" in script
    assert "presentation-active" in script
    assert "export-combined" in script

    assert ".presentation-active" in css
    assert "#presentationPlayer" in css


def test_presentation_checkbox_disabled_in_live_sync_mode():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert 'id="presentationLiveSyncHint"' in html

    match = re.search(
        r"function updateOutputModeState\(\)\s*\{(.*?)\n\}",
        script,
        re.DOTALL,
    )
    assert match, "updateOutputModeState function body not found"
    body = match.group(1)
    assert "createPresentationCheck.disabled = isLiveSync" in body
    assert "presentationLiveSyncHint" in body


def test_learning_scores_dashboard_is_wired():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    css = (STATIC_DIR / "style.css").read_text(encoding="utf-8")

    assert 'id="learningScoresTableBody"' in html
    assert 'id="refreshLearningScoresBtn"' in html
    assert "async function loadLearningScores" in script
    assert "fetch('/api/learning/scores')" in script
    assert "renderLearningScores" in script
    assert "learning-score" in css
