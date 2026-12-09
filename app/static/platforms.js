/*
 * Bang nen tang phia client — MOT noi duy nhat quyet dinh nen tang cua mot
 * URL, thay cho ~8 regex + 3 chuoi if/else doc lap (moi chuoi tung tu ngam
 * dinh mac dinh ve Udemy). Them nen tang moi = them mot phan tu vao PLATFORMS.
 *
 * UMD giong extension/udemy-live-sync/sync-controller.js de `node --test`
 * require() truc tiep duoc, dong thoi van chay binh thuong khi nap qua
 * <script> tren trinh duyet (gan vao window.VDPlatforms).
 *
 * Nguyen tac fallback: KHONG nen tang nao duoc "thua ke" hanh vi cua Udemy.
 * URL trong hoac chua go xong -> EMPTY; URL khong khop nen tang nao -> GENERIC.
 * Ca hai deu KHONG hien bat ky cookie panel nao va KHONG can cookies.
 */
(function initVDPlatforms(root, factory) {
    const api = factory();
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    }
    root.VDPlatforms = api;
})(typeof globalThis !== 'undefined' ? globalThis : window, function factory() {
    // Bien vi tri hop le TRUOC ten mien: dau chuoi, sau "." (subdomain), hoac
    // sau "/" (thuong la tu "://" cua protocol). Chi dung "^|\." (thieu "/")
    // se KHONG khop URL khong co subdomain nhu "https://youtu.be/..." hay
    // "https://fb.watch/..." — day la loi that, kiem chung bang node truoc
    // khi sua (xem platforms.test.js).
    const B = '(^|[./])';

    // Thu tu co y nghia: linkedin (learning) phai dung TRUOC vi URL hoc/khong
    // hoc deu chung host linkedin.com — kiem tra path /learning/ truoc.
    const PLATFORMS = [
        {
            name: 'instagram',
            test: (v) => new RegExp(B + 'instagram\\.com\\/', 'i').test(v),
            cookieHeaderId: 'instagramCookieHeader',
            latestKey: 'instagram',
            label: 'Instagram',
            cookieStatus: {
                text: 'Cần tạo cookies.txt cho Instagram hoặc tải lên file cookies.txt.',
                tone: 'warning',
            },
            supportsLiveSync: false,
            supportsPreview: true,
            supportsCourseBatch: false,
            clipboardAutofill: false,
        },
        {
            name: 'linkedin',
            test: (v) => new RegExp(B + 'linkedin\\.com\\/learning(-login)?\\/', 'i').test(v),
            cookieHeaderId: 'linkedinCookieHeader',
            latestKey: 'linkedin',
            label: 'LinkedIn',
            cookieStatus: {
                text: 'Cần tạo cookies.txt cho LinkedIn Learning hoặc tải lên file cookies.txt.',
                tone: 'warning',
            },
            supportsLiveSync: false,
            supportsPreview: false,
            supportsCourseBatch: false,
            clipboardAutofill: false,
        },
        {
            name: 'udemy',
            test: (v) => new RegExp(B + 'udemy\\.com\\/', 'i').test(v),
            cookieHeaderId: 'udemyCookieHeader',
            latestKey: 'udemy',
            label: 'Udemy',
            cookieStatus: {
                text: 'Chưa kiểm tra phiên đăng nhập.',
                tone: 'idle',
            },
            supportsLiveSync: true,
            supportsPreview: true,
            supportsCourseBatch: true,
            clipboardAutofill: true,
        },
        {
            name: 'youtube',
            test: (v) =>
                new RegExp(B + 'youtube\\.com\\/', 'i').test(v) ||
                new RegExp(B + 'youtu\\.be\\/', 'i').test(v),
            cookieHeaderId: null,
            latestKey: null,
            label: 'YouTube',
            cookieStatus: {
                text: 'Link YouTube — không cần cookies. Bấm "Bắt đầu lồng tiếng" là chạy.',
                tone: 'success',
            },
            supportsLiveSync: true,
            supportsPreview: true,
            supportsCourseBatch: false,
            clipboardAutofill: false,
        },
        {
            name: 'facebook',
            test: (v) =>
                new RegExp(B + 'facebook\\.com\\/', 'i').test(v) ||
                new RegExp(B + 'fb\\.watch\\/', 'i').test(v) ||
                new RegExp(B + 'fb\\.com\\/', 'i').test(v),
            cookieHeaderId: null,
            latestKey: null,
            label: 'Facebook',
            cookieStatus: {
                text: 'Link Facebook — video công khai không cần cookies. Video riêng tư cần tải lên cookies.txt của Facebook.',
                tone: 'success',
            },
            supportsLiveSync: false,
            supportsPreview: true,
            supportsCourseBatch: false,
            clipboardAutofill: false,
        },
        {
            name: 'deeplearning_ai',
            test: (v) => new RegExp(B + 'deeplearning\\.ai\\/', 'i').test(v),
            cookieHeaderId: null,
            latestKey: null,
            label: 'DeepLearning.AI',
            cookieStatus: {
                text: 'Link DeepLearning.AI — không cần cookies, có sẵn phụ đề tiếng Anh chính thức nên chạy nhanh.',
                tone: 'success',
            },
            // app/deeplearning_ai.py giai HLS + phu de VTT tu HTML an danh; extension
            // co profile 'deeplearning_ai' (manifest v0.11.0) nen bat Live Sync.
            // Preview tat cung ly do voi Coursera: app/preview.py goi yt-dlp tren
            // URL goc (khong qua resolver) va yt-dlp khong doc duoc trang nay.
            supportsLiveSync: true,
            supportsPreview: false,
            supportsCourseBatch: false,
            clipboardAutofill: false,
        },
        {
            name: 'coursera',
            test: (v) => new RegExp(B + 'coursera\\.org\\/', 'i').test(v),
            cookieHeaderId: null,
            latestKey: null,
            label: 'Coursera',
            cookieStatus: {
                text: 'Link Coursera — không cần cookies. Bấm "Bắt đầu lồng tiếng" là chạy.',
                tone: 'success',
            },
            // Extension Live Sync da khai bao coursera.org (manifest v0.6.0:
            // ca host_permissions lan content_scripts) va content.js co profile
            // 'coursera' rieng, nen bat Live Sync cho nguon nay. Coursera con
            // thuan loi hon Udemy o cho co phu de tieng Anh CHINH THUC + ban MP3
            // audio rieng, nen job bo qua han buoc Whisper.
            supportsLiveSync: true,
            // supportsPreview = false CO CHU Y (khac voi youtube/facebook/
            // instagram): app/preview.py::download_preview_audio goi thang
            // yt-dlp tren URL goc, KHONG di qua resolver app/coursera.py —
            // bat preview cho Coursera se lam POST /api/preview/init tra ve
            // 500 "Khong the tai am thanh tu video de nghe thu" moi lan,
            // vi yt-dlp khong doc duoc URL bai giang Coursera (xem CLAUDE.md,
            // muc Coursera). Phat hien khi kiem chung tren trinh duyet that
            // (bang route text-assertion khong bat duoc, vi no chi kiem tra
            // route co TU CHOI nguon hay khong, khong goi that endpoint).
            // Chi bat lai sau khi download_preview_audio duoc noi voi
            // app/coursera.py.
            supportsPreview: false,
            supportsCourseBatch: false,
            clipboardAutofill: false,
        },
    ];

    // URL khong khop nen tang nao — khong ep ve Udemy, khong doi cookies.
    const GENERIC = {
        name: 'generic',
        cookieHeaderId: null,
        latestKey: null,
        label: null,
        cookieStatus: {
            text: 'Chưa nhận ra nền tảng này — sẽ thử tải như một link web thông thường.',
            tone: 'idle',
        },
        supportsLiveSync: false,
        supportsPreview: false,
        supportsCourseBatch: false,
        clipboardAutofill: false,
    };

    // O trong / dang go do — khac GENERIC o thong diep hien thi, nhung cung
    // khong hien panel cookie nao va khong bi tinh la "da nhan dien duoc".
    const EMPTY = Object.assign({}, GENERIC, {
        name: 'empty',
        cookieStatus: {
            text: 'Dán link bài giảng để bắt đầu.',
            tone: 'idle',
        },
    });

    function detectPlatform(url) {
        const v = (url || '').trim();
        if (!v) return EMPTY;
        for (let i = 0; i < PLATFORMS.length; i++) {
            if (PLATFORMS[i].test(v)) return PLATFORMS[i];
        }
        return GENERIC;
    }

    function isKnown(platform) {
        return !!platform && platform.name !== 'generic' && platform.name !== 'empty';
    }

    return { PLATFORMS, GENERIC, EMPTY, detectPlatform, isKnown };
});
