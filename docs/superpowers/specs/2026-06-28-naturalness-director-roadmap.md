# Naturalness Director Roadmap — Đo độ tự nhiên bằng số học & tự tối ưu lồng tiếng

**Status:** Draft roadmap for user approval before per-phase implementation
**Date:** 2026-06-28
**Goal:** Chuyển hệ lồng tiếng Anh→Việt từ **pipeline tuyến tính** (dịch → TTS → ép tempo → ghép → đo) sang **hệ Đạo diễn–Phê bình** (sinh nhiều phương án → đo độ tự nhiên bằng số → chọn take tốt nhất → chỉ sửa câu yếu). Mục tiêu cuối: chất lượng đủ để thay thế người thuyết minh/lồng tiếng.

Nguồn: tổng hợp từ `Phân tích giải pháp.md` (nhiều phiên brainstorm) + đối chiếu code thực tế trong repo.

---

## 0. Truy vết yêu cầu

| Yêu cầu của user | Vị trí trong roadmap |
| --- | --- |
| Đo độ tự nhiên bằng số học (tần số, ngắt nghỉ, tone, cảm xúc) | Mục 2 (công thức), Mục 3 Phase 1 |
| Dịch thuật/lồng tiếng tự nhiên, chính xác, nhịp nhàng | Phase 2 (Prosody Ledger), Phase 1 (rhythm/pause) |
| Hiệu quả cao, không làm chậm | Phase 1 chỉ ĐO (không đổi render); Phase 3 Draft-Then-Retake giữ tốc độ |
| Thay thế người lồng tiếng sau này | Mục 5 (Performance Memory) + Phase 3–5 |
| Kết hợp sáng tạo mọi thứ đang có | Mục 1.2 (tái dùng prosody/cue_timeline/Take model sẵn có) |

---

## 1. North Star & nguyên tắc

### 1.1 Định hướng
Không coi hệ này là "dịch rồi render TTS". Coi nó là **hệ chọn màn trình diễn tốt nhất**: mỗi câu có thể có nhiều bản dịch và nhiều take; hệ thống đo "độ tự nhiên" bằng số rồi chọn take gần với màn trình diễn gốc nhất nhưng vẫn là tiếng Việt tự nhiên.

Hai lỗi đã xử lý xong, **không lặp lại trong roadmap này**:
- **Lẫn giọng**: single-voice từng truyền `ref_codes=None` → VieNeu sample giọng ngẫu nhiên mỗi câu. Đã ghim codes theo job (`app/dub_helpers.py` worker fallback `if codes is None`).
- **Chậm**: local thiếu `VIENEU_WORKERS` → mặc định 1 worker tuần tự. Cân bằng bằng `VIENEU_WORKERS`/`VIENEU_STRETCH_WORKERS` + paging file.

### 1.2 Nguyên tắc thiết kế
1. **Đo trước, đổi hành vi sau.** Mỗi phase thêm tầng ĐO trước khi đổi pipeline render đang chạy ổn.
2. **Fail-open.** Thiếu dữ liệu → `status=unavailable`, KHÔNG trả `0.0` (0.0 đọc nhầm thành "hoàn hảo").
3. **Warning trước, gate sau.** Naturalness chỉ cảnh báo cho tới khi tin tưởng; KHÔNG đưa vào `CORE_GATES` của `validation/run_quality_report.py` ngay.
4. **Tái dùng nền sẵn có**, không xây lại từ đầu (xem Mục 6).

---

## 2. Naturalness Critic — công thức số học

NaturalnessScore cho mỗi cue (trọng số khởi điểm, sẽ tinh chỉnh bằng dữ liệu thật):

```
NaturalnessScore =
  0.18 rhythm_sync
+ 0.14 pause_match
+ 0.14 isochrony
+ 0.12 sync_cost
+ 0.12 audio_mos
+ 0.10 emotion_match
+ 0.10 voice_consistency
+ 0.06 tone_health
+ 0.04 mix_intelligibility
```

Ngưỡng: `≥ 0.82` nghe ổn · `0.70–0.82` cảnh báo, nên sửa câu quan trọng · `< 0.70` không release, phải sửa/retake.

| Metric | Đo từ đâu (artifact/hàm có thật) | Khi fail → sửa bằng |
| --- | --- | --- |
| `rhythm_sync` | `energy_envelope` 10ms EN vs VI → modulation 1–8 Hz, cosine/DTW; nền `app/prosody.py:156` + `_env_corr:379` | synth take khác / chỉnh emphasis |
| `pause_match` | `speech_bounds` (onset/offset) `app/prosody.py:198`; so pause map EN vs VI | sửa dấu câu / split–merge cue |
| `isochrony` | `required_tempo` / `applied_tempo` trong `cue_timeline` (`app/dubbing.py:642`) | dịch lại ngắn hơn TRƯỚC khi ép tempo |
| `sync_cost` | `actual_audio_start_ms − segment_start_ms` (`cue_timeline`) | Timeline Solver (Phase 5) |
| `audio_mos` | NISQA/DNSMOS (Phase 4, optional) | loại take kém, synth lại |
| `emotion_match` | emotion/intensity (`app/voice_models.py`) vs energy contour thực tế | đổi directive emotion/intensity |
| `voice_consistency` | Lite: voice directive/cast drift; mạnh: speaker embedding | khóa codes theo job / recast |
| `tone_health` | phạt `applied_tempo`/`required_tempo` cao + `pitch_shift_semitones` (`app/voice_cast.py`) | giảm pitch/stretch, đổi voice |
| `mix_intelligibility` | VI RMS vs nền gốc theo cue (sửa chỉ số hiện có để không bao giờ 0.0 giả) | mix/duck lại |

**Điểm bất ngờ — `rhythm_sync`:** không cần đo "nghe có hay không" ngay. Đo xem bản tiếng Việt có cùng **vân tay tiết tấu** (nhấn/nhả/dồn/nghỉ ở đâu) với bản gốc không, bằng phổ điều biến năng lượng 1–8 Hz. Đây chính là cái tai người gọi là "diễn tự nhiên".

---

## 3. Năm Phase (ưu tiên ROI cao → thấp)

### Phase 1 — Naturalness Critic Lite *(rủi ro thấp nhất, làm trước)*

**Phạm vi:** chỉ THÊM tầng đo, KHÔNG đổi render. Thuần `numpy`/`soundfile`/`pydub` (đã có trong `requirements.txt`).

**Điểm cắm:**
- `app/quality_metrics.py:212` (`run_all_quality_metrics`): thêm key `"naturalness"` vào dict `out`, tính từ `cue_timeline` + 2 stem (`temp_original_audio.wav`, `temp_vietnamese_audio.wav`) + `prosody.energy_envelope/_env_corr`.
- `validation/run_quality_report.py`: thêm nhóm `naturalness` vào report HTML/JSON, **warning-only**, NGOÀI `CORE_GATES`.

**Metric Lite (làm được ngay, không cần model):** `rhythm_sync`, `pause_match`, `isochrony`, `sync_cost`, `tone_health`, `mix_intelligibility`.

**Acceptance:**
- Thiếu stem → `status=unavailable`, không trả 0.0.
- Cue có tempo/sync lỗi → naturalness giảm tương ứng.
- Report chỉ rõ "lỗi do nhịp / dịch / mix / timing".
- KHÔNG đổi thời gian render, KHÔNG block release.

### Phase 2 — Prosody Ledger / Speakability *(pre-TTS)*

Đo "đọc được không" TRƯỚC khi tốn TTS. Tiếng Việt đơn âm tiết nhiều hơn tiếng Anh → `word_count` không đủ; phải đo **âm tiết + nhịp thở + tone risk**.

```
speakability =
  0.30 syllable_fit
+ 0.22 pause_affordance
+ 0.18 tone_safety
+ 0.15 emotion_breath
+ 0.10 rhythm_shape_match
+ 0.05 semantic_density
```

- Cắm vào guard ở `app/ai_director.py` (cạnh `find_translation_quality_issues`/`judge_and_refine`).
- `speakability < 0.72` → bắt AI dịch lại ngắn/khẩu ngữ hơn ("giữ nghĩa, giảm mật độ âm tiết, thêm điểm ngắt"), TRƯỚC khi synth. Giảm `required_tempo` từ gốc thay vì ép `atempo` sau.

### Phase 3 — MultiTake + Director Loop

- Sinh 2–3 take cho câu điểm thấp; chọn bằng NaturalnessScore. Dùng model `Take` (`score`/`selected`) đã có ở `app/cinematic_models.py`.
- Director Loop hỏi **lỗi thuộc loại nào** rồi chọn action rẻ nhất tăng reward nhiều nhất:
  `isochrony↓ → dịch ngắn` · `rhythm↓ → take khác` · `pause↓ → sửa dấu câu` · `tone↓ → giảm pitch/stretch` · `sync↓ → timeline solver`.
- **Phải sửa 3 bẫy ngầm trước (Mục 4).**

### Phase 4 — Acoustic Diarization + Voice Identity *(optional dependency)*

- Thay text heuristic ở `app/diarization.py` bằng WhisperX forced alignment + pyannote speaker embedding. Bật bằng flag/high-quality mode, không bắt buộc mọi job.
- Mỗi nhân vật có embedding ổn định → `voice_consistency` đo bằng drift thật.

### Phase 5 — Timeline Solver

- Thay `overlay_segments` tuyến tính (`app/dub_helpers.py:1078`, chỉ `snap`/`onset_nudge`/`overlap_shift`) bằng solver có **lane, priority, overlap chủ ý, cost function**:
  `minimize(sync_cost + overlap_cost + pause_damage + tempo_pressure)`.
- Cho phép thoại đè nhau có chủ ý như phim thật, thay vì cứ chồng là đẩy lùi.

---

## 4. Bẫy ngầm phải né *(ghi rõ để Phase 3+ không kẹt)*

1. **Filename reuse — MultiTake sẽ không tạo take mới.** File TTS đặt theo `temp_vi_{idx}_{voice_slug}.wav`; synth lại cùng câu/giọng sẽ thấy file tồn tại và reuse. → MultiTake phải thêm `take_id`/`variant` vào filename:
   `temp_vi_{idx}_{voice_slug}_{take_id}_{variant}.wav`.
2. **WAV bị xóa sau overlay** (`app/dub_helpers.py:1151` xóa `wav_path`). → Critic phải score/lưu metadata TRƯỚC cleanup, hoặc giữ `selected_take.wav`/fingerprint.
3. **`cleanup_run_dir` xóa run_dir khi job done** (`app/main.py`). → Performance Memory phải **promote** fingerprint/score ra kho bền TRƯỚC cleanup.
4. **ToneGuard — tiếng Việt có thanh điệu.** `pitch_shift_semitones`/`asetrate` (`app/voice_cast.py`, `app/dub_helpers.py`) kéo cao độ toàn câu → phá thanh. Phải tính là **chi phí chất lượng** (`tone_health` phạt), không phải biến thể vô hại. `tone_health` nên là gate riêng khi muốn release chuyên nghiệp.

---

## 5. Performance Memory *(tầm nhìn xa — biến pipeline thành "đạo diễn tự học")*

Cache hiện chỉ nhớ video/segments/translations, chưa nhớ "quyết định nào tạo giọng hay". Thêm lớp lưu mỗi cue/take:

```json
{
  "cue_fingerprint": { "duration_ms": 1800, "emotion": "calm", "pause_ratio_en": 0.18, "tempo_pressure": 1.22 },
  "action": { "voice": "Ngọc Linh", "translation_style": "spoken_short", "take_index": 2 },
  "reward": { "naturalness_score": 0.84, "rhythm_sync": 0.81, "tone_health": 0.93 }
}
```

Ba mức áp dụng tăng dần: **Rule Memory** → **Nearest-Neighbor Memory** (20 cue giống nhất) → **Contextual Bandit** (LinUCB/Thompson). Hệ thống chọn voice/style/take thông minh dần qua từng video.

---

## 6. Tái dùng nền sẵn có *(đã verify trong repo)*

| Cần cho | Đã có ở |
| --- | --- |
| Energy envelope, onset/offset, env correlation | `app/prosody.py:156`, `:198`, `:379` |
| Timeline thật sau overlay (start/end/tempo/shift) | `cue_timeline` `app/dubbing.py:634` |
| Quality harness + chỗ cắm metric mới | `app/quality_metrics.py:212`; `_measure_translation_quality:142` |
| Report gate (warning vs core) | `validation/run_quality_report.py` (`CORE_GATES`) |
| Model `Take` (score/selected) chưa dùng hết | `app/cinematic_models.py` |
| Translation guard để nối speakability | `app/ai_director.py` (`find_translation_quality_issues`) |

---

## 7. Nguồn tham khảo
- [NISQA](https://github.com/gabrielmittag/NISQA) — speech quality / TTS naturalness MOS.
- [DNSMOS](https://github.com/microsoft/DNS-Challenge/tree/master/DNSMOS) — MOS không cần clean reference.
- [WhisperX](https://github.com/m-bain/whisperX) — word-level timestamps + diarization.
- [pyannote.audio](https://github.com/pyannote/pyannote-audio) — speaker diarization/embedding, overlapped speech.
- [Neural Dubber](https://arxiv.org/abs/2110.08243) — lip movement điều khiển prosody/temporal sync.
- [SeamlessExpressive](https://arxiv.org/abs/2312.05187) — giữ speech rate, pauses, style/prosody trong dịch.
- [TTScore](https://arxiv.org/abs/2509.20485) — automatic metric thay nghe thủ công.
- LinUCB [1003.0146](https://arxiv.org/abs/1003.0146) · Thompson Sampling [1707.02038](https://arxiv.org/abs/1707.02038).

---

## 8. Câu chốt
> Muốn thay người lồng tiếng, hệ thống không chỉ cần đọc đúng giọng; nó phải biết **tự nghe lại chính mình**, chấm từng câu bằng nhịp, pause, tone, cảm xúc, rồi chọn take tốt nhất — và **chỉ thu lại đúng chỗ cần thu lại**.
