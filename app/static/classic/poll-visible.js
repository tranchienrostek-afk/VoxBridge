/*
 * Polling cua dashboard chi chay khi tab dang hien. Server chinh dung chung
 * process voi TTS va resolver cua extension; mot tab dashboard bi bo quen o nen
 * tung ban request moi 5s, trong do /api/live-sync/artifacts giu event loop
 * 22-30s/lan (do 2026-11-21).
 *
 * UMD nhu platforms.js de `node --test` require() truc tiep duoc.
 */
(function initVDPoll(root, factory) {
    const api = factory(root);
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    }
    root.VDPoll = api;
})(typeof globalThis !== 'undefined' ? globalThis : window, function factory(root) {
    function pollWhileVisible(fn, ms, when) {
        const doc = root.document;
        const shouldRun = when || (() => true);
        const tick = () => {
            if (doc.visibilityState === 'visible' && shouldRun()) fn();
        };
        setInterval(tick, ms);
        // Hien lai thi lam moi ngay, khong bat nguoi dung nhin du lieu cu toi
        // het chu ky. Su kien luc an cung goi tick, nhung tick tu bo qua.
        doc.addEventListener('visibilitychange', tick);
    }

    return { pollWhileVisible };
});
