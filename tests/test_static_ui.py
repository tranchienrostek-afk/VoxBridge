import re
from pathlib import Path


STATIC_DIR = Path("app/static")


def read_css() -> str:
    """Every stylesheet index.html links from /static/, joined in load order."""
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    hrefs = re.findall(r'<link rel="stylesheet" href="/static/([^"?]+)', html)
    assert hrefs, "index.html links no stylesheet from /static/"
    return "\n".join((STATIC_DIR / href).read_text(encoding="utf-8") for href in hrefs)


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
    """Sau refactor sang bang nen tang (platforms.js), autoSelectOutputModeForUrl
    khong con goi isUdemyLink/isYoutubeLink truc tiep — no hoi bang qua
    detectPlatform().supportsLiveSync. Kiem tra CA HAI: ham dung dung field
    do, va chinh bang bat truong nay cho udemy + youtube + coursera (khong bat
    cho facebook/instagram/linkedin — extension Live Sync chua ho tro)."""
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    match = re.search(
        r"function autoSelectOutputModeForUrl\([^)]*\)\s*\{(.*?)\n\}",
        script,
        re.DOTALL,
    )
    assert match, "autoSelectOutputModeForUrl function body not found"
    body = match.group(1)

    assert "detectPlatform(url).supportsLiveSync" in body
    assert "setOutputMode('live_sync')" in body

    platforms_script = (STATIC_DIR / "platforms.js").read_text(encoding="utf-8")
    udemy_block = re.search(
        r"name:\s*'udemy'.*?supportsLiveSync:\s*(true|false)", platforms_script, re.DOTALL
    )
    youtube_block = re.search(
        r"name:\s*'youtube'.*?supportsLiveSync:\s*(true|false)", platforms_script, re.DOTALL
    )
    coursera_block = re.search(
        r"name:\s*'coursera'.*?supportsLiveSync:\s*(true|false)", platforms_script, re.DOTALL
    )
    assert udemy_block and udemy_block.group(1) == "true"
    assert youtube_block and youtube_block.group(1) == "true"
    # Bat tu 2026-09-18: manifest extension da liet ke coursera.org.
    assert coursera_block and coursera_block.group(1) == "true"


def test_styles_include_cookie_panel_and_progress_stats():
    css = read_css()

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
    assert "pollWhileVisible(loadCourses, COURSE_POLL_MS)" in script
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
    assert "setCourseResumeStatus('Đã gửi yêu cầu" in body
    assert "setCourseResumeStatus('Đã nhận" in body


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
    assert "Bị gián đoạn (máy chủ đã khởi động lại)" in script
    assert "formData.append('use_cache', 'on')" in script
    assert "formData.append('url', snapshot.source_url || snapshot.url)" in script


def test_history_row_url_links_to_original_video():
    # Khieu nai that: "Không cho bấm vào link để đến video gốc xem luôn à".
    # Truoc day o day chi la text thuong (${escapeHtml(job.url || '')}) — job.url
    # con la ban da "sanitize_url_for_display" (cat query string), nen voi
    # YouTube no luon hien dung "https://www.youtube.com/watch" (mat ?v=...),
    # khong bam duoc va moi dong deu giong het nhau. Phai bam duoc vao dung URL
    # goc (job.source_url, ban CHUA cat) de mo video that.
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert 'target="_blank"' in script
    assert 'rel="noopener noreferrer"' in script
    assert "job.source_url" in script
    assert 'href="${escapeHtml(job.source_url)}"' in script


def test_escape_html_also_escapes_quotes_for_attribute_safety():
    # escapeHtml() dung ca cho noi dung text LAN gia tri thuoc tinh HTML
    # (href="...", data-sync-id="...") o rat nhieu cho trong file nay. Idiom
    # textContent -> innerHTML chi tu dong ma hoa &, <, > — dau nhay kep KHONG
    # dac biet trong noi dung text nen khong bi ma hoa. Gan URL (du lieu de bi
    # anh huong tu ben ngoai nhat trong ca file) thang vao href="${escapeHtml(...)}"
    # ma khong ma hoa dau nhay kep se cho phep thoat khoi thuoc tinh va chen
    # thuoc tinh/script tuy y — phai ma hoa ca hai dau nhay.
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    match = re.search(r"function escapeHtml\([^)]*\)\s*\{([\s\S]*?)\n\}", script)
    assert match, "khong tim thay escapeHtml"
    body = match.group(1)
    assert '&quot;' in body, "phai ma hoa dau nhay kep de an toan trong href=\"...\""
    assert '&#39;' in body, "phai ma hoa dau nhay don"


def test_presentation_video_ui_is_wired():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    css = read_css()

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


def test_presentation_checkbox_stays_enabled_in_live_sync_mode():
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
    # Live Sync giờ hỗ trợ bài trình bày (panel nổi qua extension) — checkbox
    # KHÔNG được disable/uncheck cưỡng bức nữa, chỉ còn hint giải thích.
    assert "createPresentationCheck.disabled" not in body
    assert "createPresentationCheck.checked = false" not in body
    assert "presentationLiveSyncHint" in body


def test_learning_scores_dashboard_is_wired():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    css = read_css()

    assert 'id="learningScoresTableBody"' in html
    assert 'id="refreshLearningScoresBtn"' in html
    assert "async function loadLearningScores" in script
    assert "fetch('/api/learning/scores')" in script
    assert "renderLearningScores" in script
    assert "learning-score" in css


def test_job_form_puts_submit_button_above_the_collapsible_groups():
    # Form tung co 58 control trong 1 card phang, nut "Bat dau" nam tan cuoi
    # (phai cuon 2227px). Gio: phan co ban + nut Bat dau len tren, phan con lai
    # gom vao cac <details> dong san.
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    css = read_css()

    form_start = html.index('id="dubForm"')
    form_end = html.index("</form>", form_start)
    form = html[form_start:form_end]

    submit_at = form.index('id="submitBtn"')
    for group_id in ("voiceDetailGroup", "advancedGroup", "subtitleSection"):
        assert f'id="{group_id}"' in form, f"thieu nhom gap #{group_id}"
        assert submit_at < form.index(f'id="{group_id}"'), \
            f"nut Bat dau phai nam TREN nhom gap #{group_id}"

    # Che do dau ra la lua chon co ban -> phai nam tren nut Bat dau
    assert form.index("output-mode-box") < submit_at

    # Cac muc co mac dinh hop ly phia server -> nam trong nhom gap "Nang cao"
    adv_at = form.index('id="advancedGroup"')
    for elem_id in ("createQuizCheck", "createPresentationCheck", "useCacheCheck", "cookiesInput"):
        assert form.index(f'id="{elem_id}"') > adv_at, f"#{elem_id} phai nam trong nhom Nang cao"

    # #manualControls van phai ton tai nguyen ven: updateAiAutoState() an ca cum
    # nay khi bat AI-auto, tach no ra se lam vo hanh vi do.
    assert 'id="manualControls"' in form
    assert ".form-group-collapsible" in css


def test_course_batch_mode_visibly_disables_options_the_api_ignores():
    # POST /api/courses chi khai bao 7 tham so (course_url, cookie_ref, cookies,
    # tts_engine, voice, content_mode, create_quiz) -> FastAPI AM THAM bo moi key
    # khac. Truoc day nguoi dung chinh phu de/emphasis/clone/presentation roi
    # tuong la co tac dung. Tuy chon bi vo hieu theo che do phai bao ro rang.
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    css = read_css()

    assert "function applyCourseBatchLimitations" in script
    assert "COURSE_BATCH_IGNORED_GROUPS" in script
    assert "applyCourseBatchLimitations(isCourseBatch)" in script
    assert ".group-ignored" in css
    assert ".course-batch-limit-note" in css

    match = re.search(
        r"const COURSE_BATCH_IGNORED_GROUPS = \[(.*?)\]",
        script,
        re.DOTALL,
    )
    assert match, "khong tim thay danh sach nhom bi bo qua"
    assert "subtitleSection" in match.group(1)
    assert "advancedGroup" in match.group(1)


def test_settings_tab_owns_global_config_not_the_job_form():
    # Cau hinh TOAN CUC (worker VieNeu, luong ONNX, tu dien phien am, thu vien
    # giong) truoc day nam lan trong #manualControls cua form tao job -> nguoi
    # dung tuong la tuy chon rieng tung video, VA bi an mat khi bat AI-auto
    # (updateAiAutoState an ca cum #manualControls). Chung luu ra file
    # (config/tts_settings.json, custom_acronym_glossary.json) va khong co
    # thuoc tinh name nen chua tung nam trong FormData cua job.
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    ui = (STATIC_DIR / "ui.js").read_text(encoding="utf-8")

    # Tab moi phai duoc dang ky ca 3 cho: nut, section, va map panels trong ui.js
    assert 'data-tab="settings"' in html
    assert 'id="panel-settings"' in html
    assert "settings: document.getElementById('panel-settings')" in ui

    settings_start = html.index('id="panel-settings"')
    settings_block = html[settings_start:]
    for elem_id in ("ttsWorkersGroup", "onnxThreadsGroup", "acronymGlossaryGroup", "btnOpenExtractor"):
        assert f'id="{elem_id}"' in settings_block, f"#{elem_id} phai nam trong panel-settings"

    # ...va khong con sot lai trong form tao job
    workspace_block = html[html.index('id="panel-workspace"'):settings_start]
    for elem_id in ("ttsWorkersGroup", "onnxThreadsGroup", "acronymGlossaryGroup", "btnOpenExtractor"):
        assert f'id="{elem_id}"' not in workspace_block, f"#{elem_id} van con trong form tao job"

    # O chon giong giu lai loi tat sang tab Cai dat
    assert 'id="goToVoiceLibraryBtn"' in workspace_block


def test_linkedin_course_subtitles_zip_button_is_wired():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert 'id="linkedinSubsZipBtn"' in html
    assert 'id="linkedinSubsZipStatus"' in html
    # Da doi sang tab "Khoa hoc": day la cong viec cap KHOA HOC, khong phai cau
    # hinh cho 1 job -> nam canh dashboard theo doi tien do thay vi trong form.
    courses_start = html.index('id="panel-courses"')
    courses_end = html.index('id="panel-history"')
    assert 'id="linkedinSubsZipBtn"' in html[courses_start:courses_end]

    assert "downloadLinkedInCourseSubtitlesZip" in script
    assert "/api/linkedin-learning/subtitles-zip" in script
    assert "linkedinSubsZipBtn.addEventListener('click', downloadLinkedInCourseSubtitlesZip)" in script


def test_linkedin_course_translate_batch_ui_is_wired():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    for elem_id in (
        "linkedinTranslateExportBtn", "linkedinTranslateExportStatus",
        "linkedinTranslateExportOutput", "linkedinTranslateExportActions",
        "linkedinTranslateCopyBtn", "linkedinTranslateImportInput",
        "linkedinTranslateImportBtn", "linkedinTranslateImportStatus",
    ):
        assert f'id="{elem_id}"' in html, f"missing #{elem_id} in index.html"

    # Da doi sang tab "Khoa hoc", ngay tren dashboard theo doi tung bai — cung
    # mot luong cong viec khong con bi tach doi giua 2 tab.
    courses_start = html.index('id="panel-courses"')
    courses_end = html.index('id="panel-history"')
    assert 'id="linkedinTranslateExportBtn"' in html[courses_start:courses_end]
    assert 'id="linkedinTranslateImportBtn"' in html[courses_start:courses_end]
    # ...va khong con sot lai trong form tao job
    workspace_block = html[html.index('id="panel-workspace"'):courses_start]
    assert 'id="linkedinTranslateExportBtn"' not in workspace_block
    assert 'id="linkedinSubsZipBtn"' not in workspace_block

    assert "async function exportLinkedInTranslateBatch" in script
    assert "async function importLinkedInTranslateBatch" in script
    assert "/api/linkedin-learning/translate-batch/export" in script
    assert "/api/linkedin-learning/translate-batch/" in script
    assert "linkedinTranslateExportBtn.addEventListener('click', exportLinkedInTranslateBatch)" in script
    assert "linkedinTranslateImportBtn.addEventListener('click', importLinkedInTranslateBatch)" in script


def test_linkedin_translate_batch_lookup_restores_course_id_without_reexport():
    # Bug: currentLinkedInTranslateCourseId chi song trong bo nho JS -> tai
    # lai trang (hoac dan link 1 bai khac trong CUNG khoa hoc da xuat truoc
    # do) mat gia tri nay va chan oan nut "Nhap" du user da co ban dich san.
    # Fix: tra cuu lai qua /lookup moi khi URL doi sang dang LinkedIn Learning.
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert "async function applyLatestLinkedInTranslateBatchStatus" in script
    assert "/api/linkedin-learning/translate-batch/lookup" in script
    assert "applyLatestLinkedInTranslateBatchStatus(url)" in script

    match = re.search(
        r"async function applyLatestLinkedInTranslateBatchStatus\([^)]*\)\s*\{(.*?)\n\}",
        script,
        re.DOTALL,
    )
    assert match, "applyLatestLinkedInTranslateBatchStatus function body not found"
    body = match.group(1)
    assert "currentLinkedInTranslateCourseId = summary.course_id" in body


def test_linkedin_translate_batch_course_dashboard_is_wired():
    # Bug: sau khi bam "Nhap & Bat dau", trang KHONG CO cho nao de xem toan
    # bo cac bai giang trong khoa hoc dang duoc dich/long tieng tuan tu -> nguoi
    # dung tuong he thong chi xu ly 1 video (video co URL dang dan trong o
    # chinh) thay vi CA khoa hoc. Fix: them dashboard rieng (tab "Khoa hoc")
    # tro vao /api/linkedin-learning/translate-batch, mirror bang Udemy co san.
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    for elem_id in (
        "linkedinTranslateCoursesList", "refreshLinkedinTranslateCoursesBtn",
        "linkedinTranslateCourseDetailPanel", "linkedinTranslateCourseDetailTitle",
        "linkedinTranslateCourseDetailList", "resumeLinkedinTranslateCourseBtn",
    ):
        assert f'id="{elem_id}"' in html, f"missing #{elem_id} in index.html"

    # Phai nam trong tab "Khoa hoc" (panel-courses), khong phai tab khac.
    courses_panel_start = html.index('id="panel-courses"')
    courses_panel_end = html.index('id="panel-history"')
    assert 'id="linkedinTranslateCoursesList"' in html[courses_panel_start:courses_panel_end]

    assert "async function loadLinkedInTranslateCourses" in script
    assert "async function loadLinkedInTranslateCourseDetail" in script
    assert "async function resumeSelectedLinkedInTranslateCourse" in script
    assert "async function cancelLinkedInTranslateCourseBatch" in script
    assert "fetch('/api/linkedin-learning/translate-batch')" in script
    assert "pollWhileVisible(loadLinkedInTranslateCourses, COURSE_POLL_MS)" in script

    # Card layout (khong dung .courses-table): bang 7 cot bi bop nat trong
    # container hep cua trang -> ten khoa hoc xuong dong tung chu + cuon ngang.
    css = read_css()
    assert ".li-course-card" in css
    assert ".li-progress-fill" in css
    assert ".li-lecture-num" in css
    assert "li-progress-fill" in script       # thanh tien do done/total
    assert "li-lecture-num" in script         # so thu tu tung bai trong panel chi tiet

    # Nhap thanh cong phai lam moi dashboard nay ngay, khong bat nguoi dung
    # tu bam "Lam moi" moi thay ca khoa hoc dang chay.
    match = re.search(
        r"async function importLinkedInTranslateBatch\([^)]*\)\s*\{([\s\S]*?)\n\}",
        script,
    )
    assert match, "importLinkedInTranslateBatch function body not found"
    body = match.group(1)
    assert "loadLinkedInTranslateCourses()" in body
    assert "loadLinkedInTranslateCourseDetail(currentLinkedInTranslateCourseId)" in body


def test_history_tab_has_broken_live_sync_repair_ui():
    # Job bi mat dien/huy giua chung de lai manifest "zombie" (ready < total).
    # Extension van resolve ra no, phat duoc mot phan roi im lang — truoc day
    # khong co cho nao trong UI cho biet dieu do hay sua duoc. Bang "Lich su"
    # chi biet ve JOB (/api/jobs/history khong co sync_id lan so cue).
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    for elem_id in ("brokenSyncCard", "brokenSyncList", "brokenSyncSummary", "refreshBrokenSyncBtn"):
        assert f'id="{elem_id}"' in html, f"thieu #{elem_id}"

    # Phai nam trong tab "Lich su", khong phai tab khac.
    hist_start = html.index('id="panel-history"')
    hist_end = html.index('id="panel-learning"')
    assert 'id="brokenSyncCard"' in html[hist_start:hist_end]
    # An san khi khong co ban nao hong -> khong lam nhieu tab Lich su.
    assert 'class="card hidden" id="brokenSyncCard"' in html

    assert "async function loadBrokenSyncArtifacts" in script
    assert "'/api/live-sync/artifacts'" in script
    assert "async function deleteBrokenSync" in script
    assert "function redoBrokenSync" in script
    # Moi lan quet ton ~0.1s (cache am) toi ~2s (sau restart) tren server
    # chinh, nen chi quet khi tab Lich su dang mo, 60s/lan, va mot lan ngay
    # khi mo tab.
    assert "pollWhileVisible(loadBrokenSyncArtifacts, BROKEN_SYNC_POLL_MS, isHistoryTabActive)" in script
    assert "const BROKEN_SYNC_POLL_MS = 60000;" in script
    assert "observe(historyPanel" in script

    # Hanh vi cua nut "Lam lai" duoc kiem o
    # test_broken_sync_redo_reuses_saved_config_and_translation: no KHONG con
    # dien form roi bat nguoi dung tu bam nua, ma tu chay lai bang cau hinh cu
    # + ban dich cu. O day chi can chac ham ton tai va co duong lui ve form khi
    # khong khoi phuc duoc cau hinh.
    match = re.search(r"async function redoBrokenSync\([^)]*\)\s*\{([\s\S]*?)\n\}", script)
    assert match, "khong tim thay redoBrokenSync"
    assert "setOutputMode('live_sync')" in match.group(1)


def test_history_tab_is_searchable_filterable_and_paginated():
    # /api/jobs/history tra ve HON 400 job. Do het vao 1 bang (va ve lai toan bo
    # moi 5 giay) thi khong tra cuu duoc gi, lai mat vi tri cuon + xoa o tim
    # kiem dang go. Phai co tim kiem + loc + gioi han so dong.
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    css = read_css()

    for elem_id in ("historySearchInput", "historySummary", "historyMoreBtn"):
        assert f'id="{elem_id}"' in html, f"thieu #{elem_id}"
    for status in ("all", "done", "error", "running"):
        assert f'data-history-filter="{status}"' in html, f"thieu chip loc {status}"
    assert ".history-chip" in css and ".history-search" in css

    assert "const HISTORY_PAGE_SIZE" in script
    assert "function applyHistoryView" in script
    assert "function historyMatches" in script

    # Card sua loi phai nam TREN bang lich su — day la thu duy nhat can hanh
    # dong; de duoi 400+ dong thi khong ai cuon toi.
    hist = html[html.index('id="panel-history"'):html.index('id="panel-learning"')]
    assert hist.index('id="brokenSyncCard"') < hist.index('id="recentJobsCard"')
    # ...nhung 208 the do dang (2026-10-16) da chon bang lich su xuong tan duoi
    # -> nguoi dung khong thay nut "📺 Dang YouTube". Danh sach thu gon mac dinh.
    assert re.search(r'<details[^>]*id="brokenSyncDetails"(?![^>]*\bopen\b)[^>]*>', hist)
    assert hist.index('id="brokenSyncDetails"') < hist.index('id="brokenSyncList"')

    # Link hien thi da cat "?v=..." -> tim theo ma video / sync id / job id
    # phai khop ca source_url, message va id, khong chi url.
    match = re.search(r"function historyMatches\([^)]*\)\s*\{([\s\S]*?)\n\}", script)
    assert match, "khong tim thay historyMatches"
    for field in ("job.source_url", "job.message", "job.id"):
        assert field in match.group(1), f"tim kiem chua xet {field}"

    # Poll 5s KHONG duoc dung lai DOM khi du lieu khong doi.
    match = re.search(r"async function loadRecentJobs\([^)]*\)\s*\{([\s\S]*?)\n\}", script)
    assert match, "khong tim thay loadRecentJobs"
    body = match.group(1)
    assert "historyLastSignature" in body
    assert "if (signature === historyLastSignature) return;" in body


def test_history_redo_checks_for_broken_live_sync_artifact_first():
    # Khieu nai that: "vao lich su bam chay lai, chay tiep ma no bat lam lai
    # tu dau cho video 228/1977 segments". Nguyen nhan: nut "Lam lai" trong
    # tab Lich su (redoJob, cho job "bi gian doan" sau khi restart server) la
    # DUONG RIENG voi nut tren the "Ban dich con dang" (redoBrokenSync) — no
    # POST /api/jobs tu dau, khong biet gi ve resume-plan/resume_from_sync_id,
    # nen bat dan lai ban dich va TTS lai het du artifact hong van con 228 cue
    # da TTS + toan bo ban dich tren dia. redoJob phai tu tim artifact hong
    # khop source_url roi giao lai cho redoBrokenSync thay vi tu POST.
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    match = re.search(r"async function redoJob\([^)]*\)\s*\{([\s\S]*?)\n\}", script)
    assert match, "khong tim thay redoJob"
    body = match.group(1)

    assert "fetch('/api/live-sync/artifacts')" in body
    assert "a.source_url === sourceUrl" in body
    assert "redoBrokenSync(match.sync_id, sourceUrl)" in body
    # Phai kiem tra TRUOC khi roi vao nhanh tao job moi tu dau ben duoi.
    check_pos = body.index("redoBrokenSync(match.sync_id")
    fallback_pos = body.index("formData.append('url', snapshot.source_url || snapshot.url)")
    assert check_pos < fallback_pos


def test_broken_sync_redo_reuses_saved_config_and_translation():
    # Khieu nai that: "bam lam lai no bat nhap lai tu dau het moi thu".
    # Ca hai thu deu con: cau hinh trong job snapshot, ban dich trong chinh
    # manifest do dang -> nut Lam lai phai tu chay, khong bat nhap lai.
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    match = re.search(r"async function redoBrokenSync\([^)]*\)\s*\{([\s\S]*?)\n\}", script)
    assert match, "khong tim thay redoBrokenSync"
    body = match.group(1)

    assert "/resume-plan" in body
    assert "resume_from_sync_id" in body, "phai gui kem de pipeline nap lai ban dich cu"
    assert "force_rebuild_live_sync" in body, "phai ghi de ban do dang, khong de ra artifact thu hai"
    assert "startSSE(payload.id)" in body, "phai gan vao bang tien do nhu job binh thuong"
    # Khong khoi phuc duoc cau hinh thi KHONG duoc doan bua.
    assert "plan.settings_recovered" in body

    # Card phai noi ro ban dich khong mat, neu khong nguoi dung van tuong phai dan lai.
    assert "câu đã dịch" in script


# ── Coursera: bang nen tang phia client, khong con "mac dinh Udemy" ──


def test_platforms_js_is_loaded_before_app_js():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    platforms_pos = html.index("/static/platforms.js")
    app_pos = html.index("/static/app.js")
    assert platforms_pos < app_pos, "platforms.js phai nap TRUOC app.js (app.js doc window.VDPlatforms)"


def test_udemy_cookie_header_is_hidden_by_default():
    """Truoc day panel Udemy KHONG co class 'hidden' — day la panel mac dinh
    khi o URL trong, va la mot phan nguyen nhan trieu chung "dan Coursera van
    thay Udemy". Gio panel nay phai an nhu Instagram/LinkedIn, chi hien khi
    syncCookiePanelForUrl() xac dinh dung la link Udemy."""
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert 'class="cookie-panel-header hidden" id="udemyCookieHeader"' in html


def test_frontend_recognises_coursera_and_hides_udemy_panel_for_it():
    """Bug goc: dan link Coursera van hien panel 'Phien dang nhap FPT Udemy'
    va mot cookie_ref Udemy cu van duoc gui kem, vi platformForLink() cu tra
    ve null cho Coursera nen guard xoa ref khong chay. Kiem tra ham dieu phoi
    moi dung bang nen tang, khong con logic if/else rieng cho tung nen tang."""
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert "const { detectPlatform, isKnown } = window.VDPlatforms;" in script

    match = re.search(r"function syncCookiePanelForUrl\([^)]*\)\s*\{([\s\S]*?)\n\}", script)
    assert match, "khong tim thay syncCookiePanelForUrl"
    body = match.group(1)

    # Header duoc bat/tat qua MOT toggle theo p.cookieHeaderId — khong con
    # remove('hidden') vo dieu kien nhu truoc (do la nguyen nhan goc cua bug).
    assert "classList.remove('hidden')" not in body
    assert "p.cookieHeaderId !== id" in body

    # Listener phai huy cac ket qua /api/cookies/latest/* con dang bay va goi
    # ham dong bo panel cho MOI URL, khong rieng tung nhanh if/else.
    input_listener = re.search(
        r"urlInput\.addEventListener\('input',\s*\(\)\s*=>\s*\{([\s\S]*?)\n\}\);",
        script,
    )
    assert input_listener, "khong tim thay urlInput input listener chinh"
    listener_body = input_listener.group(1)
    assert "latestCookieCheckToken++;" in listener_body
    assert "syncCookiePanelForUrl(url);" in listener_body
    # Chi xoa ref khi DA nhan dien duoc nen tang khac — generic/empty (dang go
    # do) khong duoc coi la "nen tang khac".
    assert "isKnown(p)" in listener_body


def test_preview_panel_wiring_and_coursera_opt_out():
    """isValidLink duoc dieu khien qua bang nen tang (khong con danh sach
    predicate rieng). Coursera CHU Y khong bat supportsPreview: phat hien khi
    kiem chung tren trinh duyet that rang app/preview.py::download_preview_audio
    goi thang yt-dlp tren URL Coursera (khong qua app/coursera.py) va luon
    tra ve 500 — bat preview se hien mot loi moi ma truoc day khong co."""
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "const isValidLink = (v) => detectPlatform(v).supportsPreview;" in script

    platforms_script = (STATIC_DIR / "platforms.js").read_text(encoding="utf-8")
    coursera_block = re.search(
        r"name:\s*'coursera'.*?supportsPreview:\s*(true|false)", platforms_script, re.DOTALL
    )
    assert coursera_block and coursera_block.group(1) == "false"


def test_clipboard_autofill_dispatches_input_event_so_panel_syncs():
    """Truoc day autofill set urlInput.value truc tiep, KHONG bat 'input' —
    panel cookies/output-mode khong duoc dong bo cho toi khi nguoi dung go
    them mot ky tu. Phai bat su kien 'input' ngay sau khi autofill."""
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    match = re.search(
        r"urlInput\.addEventListener\('focus',\s*async\s*\(\)\s*=>\s*\{([\s\S]*?)\n\}\);",
        script,
    )
    assert match, "khong tim thay clipboard-autofill listener"
    body = match.group(1)
    assert "detectPlatform(text).clipboardAutofill" in body
    assert "urlInput.dispatchEvent(new Event('input'));" in body


def test_page_load_does_not_unconditionally_probe_udemy_cdp():
    """checkCookieStatus() (probe CDP toi fpt.udemy.com) truoc day chay VO
    DIEU KIEN moi lan tai trang. Gio chi chay khi o URL da co san mot link
    Udemy; ngoai ra panel duoc dong bo qua syncCookiePanelForUrl (an het)."""
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert re.search(r"^checkCookieStatus\(\);\s*$", script, re.MULTILINE) is None
    assert "syncCookiePanelForUrl(urlInput.value.trim());" in script
    assert "if (isUdemyLink(urlInput.value)) checkCookieStatus();" in script


def test_dashboard_copy_mentions_coursera():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert "coursera.org" in html
    assert "Coursera" in html


def test_dashboard_polls_only_while_visible():
    # Tab dashboard bi bo quen o nen tung ban 7 request/5s vao server chinh,
    # cung process voi TTS va resolver cua extension.
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    poll_ends = [m.start() for m in re.finditer(r"\bCOURSE_POLL_MS\s*\)", script)]
    assert len(poll_ends) == 6
    for end in poll_ends:
        head = script[:end]
        assert head.rfind("pollWhileVisible(") > head.rfind("setInterval("), (
            script[head.rfind("\n", 0, end - 200):end + 20]
        )
    helper = html.index('src="/static/poll-visible.js')
    assert helper < html.index('src="/static/app.js')
