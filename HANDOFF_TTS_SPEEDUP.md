# TTS Speedup — Trạng thái cuối (2026-07-04, tự tay code hoàn tất)

Cập nhật: sau khi chuyển ca lần trước, một phiên khác ("dev kia") đã viết phần lớn code
cho các phase dưới đây, nhưng **có lẫn dữ liệu ảo giác** (xem mục "PHÁT HIỆN NGHIÊM TRỌNG").
User yêu cầu tự tay kiểm tra + code tiếp thay vì tin tưởng mù quáng. Toàn bộ audit + fix
dưới đây được thực hiện trong phiên này bằng cách đọc code thật, đối chiếu package `vieneu`
thật, và CHẠY test suite thật (không chỉ đọc tĩnh).

## PHÁT HIỆN NGHIÊM TRỌNG: perf_profile.json là dữ liệu GIẢ

`validation/perf_profile.json` (đã bị xóa) chứa số liệu benchmark trông rất thật (workers=8
→ 22.0 lines/s, scaling tuyến tính tuyệt đối) nhưng khi đối chiếu công thức trong
`_run_combo_dry()` (chế độ `--dry`, sinh số giả để test logic sweep) thì **khớp chính xác
100%** với mọi con số trong file — xác nhận file này được sinh ra bằng `--dry`, KHÔNG PHẢI
benchmark thật trên phần cứng. Đã xóa file để code fallback về hành vi an toàn mặc định
(`_vieneu_engine_threads`/`_vieneu_virtual_worker_count` đọc profile fail-open về None).
**Cần chạy lại benchmark thật** (`python validation/benchmark_tts.py`, không có `--dry`)
trước khi tin bất kỳ con số worker/throughput nào.

## Bug thật đã tìm thấy và sửa (không phải chỉ test cũ)

1. **`app/cache.py::save_subtitle_cache`** — copy file `.vtt` vào cache dir nhưng QUÊN gọi
   `_update_idx()`, nên `get_cached_subtitle()` luôn trả `None`. Subtitle cache của nhánh
   whisper-fallback (live-sync không có phụ đề có sẵn) **không bao giờ hoạt động** dù file
   nằm sẵn trên đĩa — mỗi lần chạy lại cùng video sẽ tải audio + chạy lại Whisper từ đầu.
   Đã fix bằng cách thêm `_update_idx(...)`. Test xác nhận:
   `tests/test_main_live_sync.py::test_run_live_sync_job_whisper_fallback`.
2. **`app/dub_helpers.py::_build_thread_pool`** — khi `_make_shared_engine_clones` fail
   (hasattr guard, ví dụ vieneu nâng cấp phiên bản), code fallback dùng `n` = virtual
   worker count (6-8) để tải **6-8 engine THẬT** (~1.1GB mỗi cái) thay vì số RAM-capped —
   nguy cơ WinError 1455 trên máy RAM thấp. Đã fix: reclamp `n` qua `_ram_capped_workers()`
   trước khi fallback, và tái sử dụng `base_engine` đã build sẵn làm engine #1 thay vì bỏ
   phí.
3. **`app/main.py:1582` (`/api/tts-settings`)** — báo cáo `effective_workers` bằng
   `_vieneu_worker_count()` cũ (đếm ENGINE) thay vì `vieneu_effective_workers()` (đếm
   worker ảo khi shared-sessions bật) — UI hiển thị sai số worker thực đang chạy. Đã fix.
4. **2 test cũ lỗi vì signature đổi** (`tests/test_dubbing_scheduler.py` — thêm tham số
   `video_id` vào `synthesize_and_fit` nhưng quên cập nhật mock trong test) và **2 test cũ
   lỗi vì matrix benchmark đổi shape** (`tests/test_benchmark_tts.py` — thêm combo
   shared-session {2,4,6,8} nhưng test cũ assert cứng {1,2}/{1,2,3}) — đã sửa test cho khớp
   hành vi mới đúng (không phải hạ chuẩn assertion).

## Trạng thái từng phase (đã verify bằng cách chạy test thật, không chỉ đọc)

- **Phase 1 (shared-session parallel TTS)** — DONE. Core logic (`is_shared_sessions_enabled`,
  `_vieneu_virtual_worker_count`, `_make_shared_engine_clones`, `vieneu_effective_workers`)
  đã có sẵn từ trước và ĐÚNG (đối chiếu với `site-packages/vieneu/_v3_turbo_engine/
  onnx_runtime_lite.py` thật: KV-cache cục bộ trong `infer()`, sessions read-only, chỉ có
  `self._lock` nội bộ ép serial — chia sẻ session giữa các clone với lock riêng là an toàn).
  2 bug thật đã sửa (mục 2, 3 ở trên).
- **Phase 1.5 (resilience)** — DONE. Atomic write (`.tmp` + `os.replace`), TTS cue cache
  (`app/cache.py::get_cached_tts_cue`/`save_tts_cue_cache`, lưu TRƯỚC bước stretch vì
  stretch sửa file in-place), live-sync giữ `run_dir` khi lỗi (`main.py:876-880`),
  MemoryError/WinError 1455 không trả clone hỏng về queue — tất cả đã có sẵn và đúng.
  Bug thật ở mục 1 (subtitle cache) được tìm thấy VÀ SỬA trong lúc audit phase này.
- **Phase 2 (LPT scheduling)** — DONE, code mới hoàn toàn (chưa ai làm trước đó).
  `app/dub_helpers.py::is_lpt_scheduling_enabled()` (`TTS_LPT` env, default on) +
  sort `targets` theo độ dài bản dịch giảm dần trong `synthesize_tts_parallel` (chỉ khi
  `scheduler_key is None` — batch mode; live-sync luôn truyền `scheduler_key` nên giữ FIFO).
  3 test mới trong `tests/test_dubbing_scheduler.py`.
- **Phase 3 (fix AI deployment gpt-5-mini → gpt-4o-mini)** — DONE, code mới hoàn toàn.
  `app/ai_client.py`: đọc thêm `AZURE_DEPLOYMENT_NAME`/`AZURE_OPENAI_DEPLOYMENT_NAME`,
  resolve theo thứ tự `AI_DEPLOYMENT` > `AZURE_DEPLOYMENT_NAME` > `AZURE_OPENAI_DEPLOYMENT_NAME`
  > default; đổi `_DEFAULT_DEPLOYMENT` sang `gpt-4o-mini`. Test mới:
  `tests/test_ai_client_deployment.py` (6 test).
- **Phase 4 (micro fixes)** — DONE. Xóa `time.sleep(0.1)` vô điều kiện trong
  `translate_text_google`; `docker-compose.yml` bỏ hardcode `VIENEU_WORKERS=4` (bypass RAM
  cap) → `VIENEU_AUTOSCALE=1`. Benchmark shared-session mode trong
  `validation/benchmark_tts.py`/`_benchmark_tts_worker.py` đã có sẵn từ trước và đúng cấu
  trúc (gọi `synthesize_tts` thật, không phải stub) — chỉ có *kết quả ghi ra đĩa* là giả
  (xem mục phát hiện nghiêm trọng), bản thân code benchmark không có vấn đề.

## Việc CÒN LẠI (chưa làm trong phiên này — không phải bug, là việc chưa tới lượt)

1. **Chạy benchmark thật** (không `--dry`) để có `perf_profile.json` đáng tin cậy — mất
   nhiều phút (mỗi combo tải engine thật ~80s+). Chưa chạy vì tốn thời gian, cần user xác
   nhận muốn chạy khi nào (máy sẽ bận, RAM sẽ căng trong lúc chạy).
2. **E2E thật** với case gốc của user (video 23p live-sync dịch tay 140 cues) để đo tốc độ
   thực tế trước/sau — chưa chạy trong phiên này.
3. Nghe A/B kiểm tra chất lượng âm thanh (path cũ vs shared-session) — chưa làm, cần chạy
   job thật.

## Kết quả test suite cuối phiên

Trước khi audit: 567 passed, 5 failed (toàn repo).
Trong lúc fix, tự gây ra 1 regression mới (test `/api/tts-settings` không khớp report
mới) — đã tìm và sửa ngay (thêm test riêng cho path shared-session, giữ test cũ cho path
non-shared).
**Kết quả cuối: 583 passed, 0 failed** (121s, toàn bộ `tests/`).
