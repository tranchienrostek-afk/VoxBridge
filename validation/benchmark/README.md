# Hướng dẫn Benchmark: Pipeline Hiện Tại vs VideoLingo (P0)

Tài liệu này hướng dẫn cách thiết lập môi trường VideoLingo để tạo bản đối chiếu chất lượng và so sánh định lượng với hệ thống lồng tiếng hiện tại.

## 1. Dựng VideoLingo (Môi trường Độc lập)

> [!WARNING]
> VideoLingo yêu cầu môi trường GPU và các khóa API LLM (OpenAI/Gemini/v.v.) để dịch thuật và phân cảnh nâng cao. Vì vậy nên thiết lập VideoLingo ở một môi trường tách biệt bên ngoài Docker container chính của repo này để tránh xung đột dependencies.

### Các bước cài đặt cơ bản:
1. Clone repo VideoLingo từ Github:
   ```bash
   git clone https://github.com/Huanshen/VideoLingo.git
   cd VideoLingo
   ```
2. Tạo môi trường ảo conda/python và cài đặt dependencies:
   ```bash
   conda create -n videolingo python=3.10 -y
   conda activate videolingo
   pip install -r requirements.txt
   ```
3. Thiết lập file `.env` với API keys cho LLM (ví dụ: `OPENAI_API_KEY`, `GEMINI_API_KEY`) và cấu hình dịch thuật.
4. Chạy giao diện WebUI để tải và lồng tiếng thử nghiệm 1 video:
   ```bash
   streamlit run st_app.py
   ```

---

## 2. Thực hiện So sánh A/B

Sau khi bạn đã chạy lồng tiếng thành công một video trên cả hai hệ thống (**Pipeline hiện tại** và **VideoLingo**), bạn sẽ có hai file video đầu ra (ví dụ: `current_vi.mp4` và `videolingo_vi.mp4`) cùng với các tệp phụ đề `.srt` tương ứng.

Sử dụng CLI `compare.py` để chạy bộ đo lường chất lượng giống nhau trên cả hai kết quả lồng tiếng và sinh bảng so sánh A/B:

```bash
python validation/benchmark/compare.py \
  --video-a output/test_job_.../test_vi.mp4 --srt-a output/test_job_.../test_vi.srt \
  --video-b path/to/videolingo_output.mp4 --srt-b path/to/videolingo_output.srt \
  --name-a "Pipeline hiện tại" --name-b "VideoLingo"
```

Công cụ so sánh sẽ:
1. Đo lường loudness, peak, clipping và WER cho cả hai track âm thanh lồng tiếng.
2. Định vị cụ thể các khoảng cách (gap) chất lượng theo từng tiêu chí.
3. Xuất bảng so sánh định lượng trực quan ra file Markdown/JSON để lưu lại.
