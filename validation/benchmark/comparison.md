# Báo cáo Benchmark So Sánh A/B: Pipeline hiện tại vs VideoLingo

Bảng so sánh định lượng chất lượng lồng tiếng giữa hai phiên bản đầu ra theo các tiêu chí Release Gates và tham số chất lượng.

## 1. Bảng So Sánh Chỉ Số Kỹ Thuật

| Chỉ số / Tiêu chí | Ngưỡng Chất Lượng | Pipeline hiện tại | VideoLingo | Đánh giá / Gap |
| :--- | :--- | :--- | :--- | :--- |
| **Release Decision** | Tất cả Gates đạt PASS | **PASS** | **PASS** | Cả hai đều PASS |
| **Integrated Loudness** | `[-25.0, -19.0]` LUFS | -24.60 LUFS | -24.60 LUFS | Lệch: 0.00 LU |
| **True Peak** | `<= -1.0` dBTP | -5.90 dBTP | -5.90 dBTP | - |
| **Méo tiếng (Clipping)** | `0` samples | 0 samples | 0 samples | Pipeline hiện tại có độ méo thấp hơn |
| **Lệch nhịp Cận cảnh (Closeup)** | `0` cues (>120ms) | 0 | 0 | - |
| **Lệch nhịp Thường (Normal)** | `0` cues (>200ms) | 0 | 0 | - |
| **Nén quá ngưỡng (Tempo)** | `0` cues (applied > cap) | 0 | 0 | - |
| **Thiếu lời thoại** | `0` cues | 0 | 0 | - |
| **Độ rõ lời (Re-ASR WER)** | Càng nhỏ càng tốt | N/A | N/A | - |
| **Nhất quán âm lượng (LRA)** | Càng nhỏ càng tốt | 7.90 LU | 7.90 LU | - |
| **Phương sai âm thoại (Var)** | Càng nhỏ càng tốt | 0.00 | 0.00 | Biểu thị độ ổn định mic/giọng |
| **Độ nổi thoại (Intelligibility)** | `> 1.0` | 0.00x | 0.00x | Tỉ lệ cường độ RMS thoại VI / gốc |

## 2. Nhận Xét & Phân Tích Khoảng Cách

- **Loudness & Peak**: Nhóm chỉ số này quyết định độ nhất quán âm lượng khi nghe toàn dải.
- **Sync & Tempo**: Kiểm soát lệch hình và nói gấp (nuốt chữ).
- **Intelligibility & Consistency**: Đo mức độ nổi bật của lời thoại tiếng Việt so với nhạc nền và độ ổn định của giọng đọc.
