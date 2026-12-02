# Kế hoạch thêm tính năng tạo video sách nói từ văn bản

**Mục tiêu** — Người dùng mở mục **Sách nói** trên dashboard, dán văn bản tiếng Việt hoặc tải tệp `.txt` / `.md` UTF-8, chọn giọng và tạo video MP4 có ảnh bìa.

**Kiến trúc đề xuất** — Luồng sách nói có endpoint và trạng thái riêng. Dùng lại phần chia đoạn, tổng hợp giọng Việt và chạy FFmpeg của dự án. Lưu audio theo đoạn để tiếp tục nếu một đoạn lỗi hoặc quá trình bị gián đoạn.

**Nền tảng** — FastAPI, JavaScript hiện có trên dashboard, VieNeu-TTS, FFmpeg và FFprobe.

## Mẫu nghiệm thu

[`sach_noi/Nội dung 1.md`](../../../sach_noi/N%E1%BB%99i%20dung%201.md) có 5.089 ký tự sau chuẩn hóa xuống dòng, hai heading liền nhau cùng tên “Lời tác giả” và tám khối nội dung. Khối dài nhất có 1.212 ký tự. Khi nhập Markdown, luồng đề xuất gộp hai heading liền nhau cùng tiêu đề thành một heading đọc một lần. Kịch bản đọc giữ đủ tám khối, gồm câu kết in đậm, cùng tên nhân vật và dấu câu. Sau bước xử lý thử tiêu đề và định dạng, bộ chia hiện tại tạo 31 đoạn TTS, đoạn dài nhất 234 ký tự.

## Phạm vi bản đầu

| Thao tác | Hành vi đề xuất |
| --- | --- |
| Nhập nội dung | Dán text, chọn cách đọc văn bản thuần hoặc Markdown, hoặc tải `.txt` / `.md`. Hiển thị lỗi UTF-8, thiếu nội dung hoặc vượt giới hạn ngay trên form. |
| Chọn giọng và bìa | Chọn một preset VieNeu dùng xuyên suốt. Tải một ảnh PNG/JPEG hoặc dùng bìa mặc định chứa tiêu đề. |
| Tạo video | Giọng đọc tiếng Việt theo thứ tự văn bản, với khoảng nghỉ giữa các đoạn. Hiển thị tiến độ theo số đoạn đọc xong và trạng thái dựng video. |
| Nhận kết quả | Xem và tải MP4 1280×720 có ảnh bìa tĩnh. Tải MP3 và VTT theo đoạn nếu cần. Phụ đề VTT có thể bật trong trình phát. |
| Tiếp tục | Khi lỗi hoặc bị gián đoạn, cho chạy tiếp job cùng cấu hình và dùng lại các đoạn audio đã hoàn tất. |

Giả định để lập kế hoạch gồm một người kể, tiếng Việt, ảnh tĩnh, một video cho mỗi tài liệu và chạy cục bộ qua dashboard. Mức khởi đầu đề xuất là 100.000 ký tự và 1 MiB cho văn bản, 10 MiB và 24 megapixel cho ảnh bìa. Chốt ngưỡng theo lần chạy thử tài liệu dài. Các bản sau có thể bổ sung nghe thử riêng, từ điển phát âm, ảnh theo chương hoặc nhiều giọng.

## Điểm tái sử dụng trong dự án

| Thành phần | Cách dùng |
| --- | --- |
| `app/reading_dub.py::plan_cues` và `app/coursera_reading.py::split_for_tts` | Tái sử dụng quy tắc chia đoạn và nhịp nghỉ sau khi đã tách Markdown. Kiểm tra giới hạn và trường hợp chuỗi dài. |
| `app/dub_helpers.py::synthesize_tts` | Dùng chung worker VieNeu, truyền preset đã chốt và tắt tự đổi sang Edge giữa chừng. |
| `app/routes_reading.py` | Tham chiếu cách chạy nền, ghi trạng thái nguyên tử và nhận diện lần chạy bị gián đoạn. |
| `app/dub_helpers.py::run_subprocess_tracked` và `app/sketchnote_video.py::resolve_ffmpeg` | Tham chiếu cơ chế chạy tiến trình và dò FFmpeg trên Windows/PATH. Dựng ảnh tĩnh trực tiếp bằng FFmpeg. |
| `app/static/index.html` và `app/static/ui.js` | Dùng lại điều hướng dashboard và các mẫu form, trạng thái, trình phát hiện có. |

Luồng Bài đọc hiện tại nhận URL, tạo MP3 và có thể bỏ qua đoạn lỗi. Job lồng tiếng nhận video nguồn và đi qua các bước lấy lời thoại, dịch và đồng bộ. Endpoint sách nói riêng cho phép nhập văn bản trực tiếp, đảm bảo đủ lời đọc và dùng lại các phần phù hợp của hai luồng.

## Thứ tự triển khai

### 1. Tách văn bản thành kịch bản đọc

- [ ] Tạo `app/audiobook_text.py` và `tests/test_audiobook_text.py`. Giải mã tệp bằng UTF-8 có hỗ trợ BOM, chuẩn hóa xuống dòng và kiểm tra kích thước. Đối với Markdown, lấy chữ hiển thị từ heading, đoạn văn, nhấn mạnh và nhãn liên kết, giữ thứ tự nguồn. Văn bản thuần giữ nguyên dấu câu và ký tự có nghĩa.
- [ ] Gộp hai heading liên tiếp có cùng chữ hiển thị khi giữa chúng chỉ có dòng trống. Giữ heading trùng tên khi giữa chúng có văn bản. Dùng heading đầu làm tiêu đề mặc định, dùng tên tệp hoặc tiêu đề nhập tay khi phù hợp.
- [ ] Tạo danh sách đoạn có số thứ tự, loại đoạn và tham chiếu heading. Gọi `plan_cues` để chia đoạn theo dấu câu và tạo khoảng nghỉ. Kiểm tra mỗi phần tối đa 240 ký tự và ghép lại được toàn bộ chữ đã chuẩn hóa. Nếu có một chuỗi liền vượt giới hạn, trả lỗi nêu vị trí để người dùng sửa. Kiểm chứng riêng dấu tiếng Việt, tên “Alexei Fyodorovich Karamazov”, dấu « », dấu … và dấu —.
- [ ] Chạy `python -m pytest -q tests/test_audiobook_text.py tests/test_coursera_reading.py`. Ca nghiệm thu từ tệp mẫu phải cho một heading và tám khối thân bài. Ca tự động dùng fixture nhỏ tự tạo để bộ test chạy được ở checkout mới.

### 2. Tạo giọng đọc và lưu tiến độ

- [ ] Tạo `app/audiobook.py` và `tests/test_audiobook.py`. Chốt cấu hình và preset tại thời điểm tạo job. Tạo thư mục riêng `output/audiobooks/<id>/` với tệp trạng thái, kịch bản và thư mục audio từng đoạn. Dùng tên tệp nội bộ theo số thứ tự, giới hạn số tác vụ TTS đồng thời theo worker của dự án.
- [ ] Gọi `synthesize_tts(..., engine="vieneu", voice_name=preset, allow_edge_fallback=False)`. Cho phép tối đa hai lần gọi mỗi đoạn bằng cùng preset trong một lượt chạy. Kiểm tra WAV giải mã được, có thời lượng dương và có tín hiệu tiếng, sau đó ghi trạng thái bằng tệp tạm rồi thay thế nguyên tử. Nếu hết lần thử, ghi nhận đoạn lỗi và giữ các đoạn đã hoàn thành.
- [ ] Khi chạy tiếp, khóa theo ID để tránh hai lượt cùng ghi. Kiểm tra preset vẫn có trong danh sách VieNeu và tệp audio còn đọc được, thuộc cấu hình đã lưu. Dựng lại audio thiếu hoặc hỏng. Chỉ bắt đầu ghép khi mọi đoạn đều hợp lệ.
- [ ] Kiểm thử bằng TTS giả lập tạo WAV. Ép lỗi giữa chừng, chạy tiếp và xác nhận chỉ những đoạn chưa hợp lệ được đọc lại. Kiểm tra thứ tự ghép khi worker hoàn tất lệch thứ tự, giữ preset và xử lý audio hỏng.

### 3. Ghép audio, phụ đề và video

- [ ] Tạo `app/audiobook_media.py` và `tests/test_audiobook_media.py`. Chuẩn hóa từng WAV về PCM đồng nhất, xử lý khoảng lặng biên nhẹ để giữ âm cuối, rồi ghép theo thứ tự kèm các khoảng nghỉ. Đo độ dài thực của audio sau xử lý. Ghép từ tệp hoặc theo luồng để giới hạn bộ nhớ ở tài liệu dài.
- [ ] Tạo VTT từ thời lượng sau xử lý và khoảng nghỉ thực tế. Với đoạn dài, cắt thành các khối phụ đề ngắn tại ranh giới cụm hoặc từ, tối đa hai dòng, và phân bổ thời gian ước tính theo độ dài từng khối trong đoạn. Các mốc đầu và cuối của đoạn lấy từ audio đã ghép. Tạo MP3 và dựng MP4 từ cùng audio PCM.
- [ ] Chuẩn hóa bìa về 1280×720, giữ tỷ lệ ảnh với nền viền khi cần. Bìa mặc định dùng phông hỗ trợ dấu tiếng Việt. Dò FFmpeg và FFprobe ở thư mục dự án hoặc trên PATH, với lỗi rõ ràng nếu thiếu. Chạy tiến trình ngoài event loop, lặp bìa cho đến thời lượng PCM đo được bằng `-t <giây>`. Mã hóa H.264/yuv420p + AAC với `faststart`. Dựng tệp tạm, kiểm tra FFprobe có cả track hình và tiếng, rồi đổi tên và công bố kết quả khi cả bộ tệp hợp lệ.
- [ ] Dùng WAV tổng hợp và ảnh nhỏ để kiểm thử MP4 thật với FFmpeg. Kiểm tra kích thước hình, độ dài MP4 so với audio lệch tối đa 0,25 giây, phụ đề cuối nằm trong video và FFmpeg lỗi không tạo bộ kết quả khả dụng. Ca chạy công cụ bên ngoài báo rõ nếu môi trường thiếu binary.

### 4. Nối API và dashboard

- [ ] Tạo `app/routes_audiobook.py` và đăng ký router ở `app/main.py`. Dùng `POST /api/audiobooks` nhận đúng một nguồn văn bản, preset và bìa tùy chọn. Dùng `GET /api/voices` để điền form và dùng danh mục preset phía server để kiểm tra giọng lúc tạo hoặc chạy tiếp job. Trả `202` cùng ID khi đã ghi trạng thái ban đầu. `GET /api/audiobooks/{id}` trả trạng thái, số đoạn hoàn tất, tổng số đoạn và lỗi gắn với giai đoạn. `POST /api/audiobooks/{id}/resume` chạy tiếp job lỗi hoặc gián đoạn, trả `409` khi job đang chạy hoặc trạng thái chưa phù hợp.
- [ ] Dùng trạng thái `queued → synthesizing → rendering → completed`, kèm `failed` và `interrupted`. Dò job dở sau khởi động từ trạng thái trên đĩa. Tính job sách nói đang chạy vào trường `idle` của `/api/jobs/active`. Giữ cấu trúc phản hồi hiện có và kiểm tra rằng `idle` chỉ trở về `true` khi mọi luồng đều rảnh.
- [ ] Phục vụ `GET /api/audiobooks/{id}/artifacts/{kind}` qua allowlist `video`, `audio`, `captions` với MIME tương ứng. Kiểm tra ID, đường dẫn thuộc thư mục job, dữ liệu upload và trạng thái `completed` trước khi trả tệp. Xác thực ảnh bằng giải mã nội dung và đưa ảnh chuẩn hóa cho FFmpeg. Giữ kịch bản và nội dung upload trong thư mục job, ngoài log.
- [ ] Thêm tab **Sách nói** trong `app/static/index.html` và bản đồ tab trong `app/static/ui.js`. Gắn logic form, polling, phục hồi ID từ khóa lưu riêng, lỗi và phát/tải kết quả trong `app/static/audiobook.js`. Kiểm tra tab vẫn sử dụng được khi job lồng tiếng báo tiến độ đồng thời. HTML hiển thị nội dung người dùng dưới dạng chữ, và tiến độ dùng vùng thông báo hỗ trợ trình đọc màn hình.
- [ ] Tạo `tests/test_audiobook_routes.py` và `tests/static_js/audiobook.test.js`. Kiểm tra tạo job, tệp lỗi, ID sai, giới hạn upload, chạy tiếp trùng, trạng thái active/idle và trình phát chỉ mở sau khi job hoàn tất. Chạy kiểm thử dashboard hiện có để bảo vệ các luồng Bài đọc và Lồng tiếng.

## Nghiệm thu trước khi triển khai chính thức

1. Mở dashboard địa phương và tải `sach_noi/Nội dung 1.md` lên với một preset VieNeu và ảnh bìa mặc định.
2. Xem video đến cuối. Nghe kiểm tra “Lời tác giả” xuất hiện một lần, tên nhân vật và khoảng nghỉ nghe tự nhiên, thân bài đúng thứ tự và câu kết nghe trọn. Ghi lại thời gian xử lý thực tế, dung lượng kết quả và các chỗ phát âm cần chỉnh.
3. Kiểm tra MP4 phát và tải được, MP3 nghe được, VTT khớp đầu và cuối. Tạo một job từ văn bản dán để kiểm tra đường nhập thứ hai.
4. Mô phỏng một lỗi TTS và một lần gián đoạn. Xác nhận dashboard báo đúng, chạy tiếp chỉ xử lý phần còn thiếu và chưa cung cấp tệp xuất khi job chưa hoàn tất.
5. Chạy `python -m pytest -q tests/test_audiobook_text.py tests/test_audiobook.py tests/test_audiobook_media.py tests/test_audiobook_routes.py tests/test_coursera_reading.py tests/test_reading_live.py tests/test_active_jobs.py tests/test_static_ui.py tests/test_ui_dom_contract.py tests/test_static_assets_served.py` và `node --test tests/static_js/audiobook.test.js tests/static_js/reading_dub.test.js`. Chạy tiếp bộ test đã cấu hình của repo sau khi tích hợp.

## Kiểm tra khi lập kế hoạch

- Bộ chia TTS hiện tại ghép lại đủ kịch bản của bản mẫu sau khi gộp tiêu đề và bỏ ký hiệu định dạng.
- Với ảnh tĩnh và WAV tổng hợp 2 giây, FFmpeg đi kèm dự án cho MP4 dài 4,56 giây khi dùng `-shortest`. Chốt bằng `-t` từ thời lượng WAV cho hai track dài 2 giây và container dài 2,022 giây.
- 94 ca Python liên quan đến backend và dashboard cùng 12 ca JavaScript của Bài đọc đã qua. Chất lượng phát âm VieNeu và thời gian dựng trên bản mẫu sẽ được đo khi triển khai.
