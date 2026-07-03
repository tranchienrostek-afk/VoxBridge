Đã lưu ý. Khi tạo **exam/quiz**, cần nhớ:

1. Câu hỏi phải dễ hiểu, không đánh đố.
2. Bám sát nội dung video/subtitle/manifest.
3. Người mới học nên hỏi từ nhận biết → hiểu → áp dụng trước.
4. Không dùng thuật ngữ khó nếu chưa được giải thích trong bài.
5. Mỗi câu chỉ kiểm tra một ý chính.
6. Đáp án sai phải hợp lý nhưng không gây nhiễu quá mức.
7. Phải có `explanation` ngắn để người học hiểu vì sao đúng/sai.
8. Nếu sai, cần có `rewind_to_seconds` trỏ về đúng đoạn kiến thức.
9. Nên có câu rải trong lúc xem và vài câu tổng kết cuối video.
10. Câu cuối nên là dạng `create`: tóm tắt, rút insight, hoặc áp dụng vào việc thật.
11. Nên trộn `single_choice`, `multiple_choice`, và `free_text`.
12. Free text phải có rubric rõ ràng để AI chấm.
13. Không hỏi kiến thức ngoài bài, trừ khi là câu áp dụng/sáng tạo.
14. Mỗi câu nên gắn với `anchor_start_seconds` và `anchor_end_seconds`.
15. Ưu tiên giúp người học nhớ thật, hiểu thật, áp dụng được, không chỉ chọn đáp án.

Đã lưu ý. Từ sau, khi tạo exam/quiz JSON, tôi sẽ khóa form theo các nguyên tắc này:

1. Nếu yêu cầu JSON thì xuất **JSON thuần**, không markdown, không comment.
2. Top-level bắt buộc có: `sync_id`, `duration_seconds`, `question_count`, `questions`.
3. `question_count` phải đúng bằng số phần tử trong `questions`.
4. Mỗi câu bắt buộc có: `id`, `type`, `bloom`, `show_at_seconds`, `anchor_start_seconds`, `anchor_end_seconds`, `prompt`, `explanation`, `rewind_to_seconds`, `max_score`.
5. `type` chỉ được là: `single_choice`, `multiple_choice`, `free_text`.
6. `bloom` chỉ được là: `remember`, `understand`, `apply`, `analyze`, `evaluate`, `create`.
7. Câu trắc nghiệm phải có `choices` và `correct_choice_ids`.
8. `correct_choice_ids` phải trỏ đúng tới `id` có trong `choices`.
9. `single_choice` chỉ có đúng 1 đáp án đúng.
10. `multiple_choice` nên có từ 2 đáp án đúng trở lên.
11. `free_text` không dùng `choices`, không dùng `correct_choice_ids`.
12. `free_text` phải có `rubric`, gồm `max_score` và `criteria`.
13. Các trường thời gian phải là số, không phải string.
14. Không có dấu phẩy thừa cuối object hoặc array.
15. `id` nên theo format `q_001`, `q_002`, `q_003`.
16. Choice id nên dùng `a`, `b`, `c`, `d`.
17. Luôn kiểm tra logic thời gian: `anchor_start_seconds <= show_at_seconds <= duration_seconds`.
18. `rewind_to_seconds` phải nằm trong duration và thường nhỏ hơn hoặc bằng đoạn kiến thức.
19. Nội dung tiếng Việt chỉ nằm trong `prompt`, `choices`, `explanation`, `sample_answer`.
20. Trước khi trả kết quả, luôn tự validate schema để tránh lỗi form.

{
  "sync_id": "ud_34629816_sample",
  "duration_seconds": 600,
  "question_count": 3,
  "questions": [
    {
      "id": "q_001",
      "type": "single_choice",
      "bloom": "remember",
      "show_at_seconds": 90,
      "anchor_start_seconds": 60,
      "anchor_end_seconds": 100,
      "prompt": "Khái niệm chính được nhắc đến trong đoạn này là gì?",
      "choices": [
        {
          "id": "a",
          "text": "Request-response"
        },
        {
          "id": "b",
          "text": "Push notification"
        },
        {
          "id": "c",
          "text": "Database migration"
        },
        {
          "id": "d",
          "text": "CSS animation"
        }
      ],
      "correct_choice_ids": ["a"],
      "explanation": "Đoạn này đang giới thiệu khái niệm request-response trong backend.",
      "rewind_to_seconds": 60,
      "max_score": 1
    },
    {
      "id": "q_002",
      "type": "multiple_choice",
      "bloom": "understand",
      "show_at_seconds": 210,
      "anchor_start_seconds": 170,
      "anchor_end_seconds": 230,
      "prompt": "Những ý nào mô tả đúng đặc điểm của short polling?",
      "choices": [
        {
          "id": "a",
          "text": "Client gửi request kiểm tra trạng thái nhiều lần"
        },
        {
          "id": "b",
          "text": "Server trả lời nhanh mỗi lần poll"
        },
        {
          "id": "c",
          "text": "Client không bao giờ cần gửi request"
        },
        {
          "id": "d",
          "text": "Có thể gây tốn network bandwidth nếu poll quá nhiều"
        }
      ],
      "correct_choice_ids": ["a", "b", "d"],
      "explanation": "Short polling là việc client liên tục gửi request ngắn để kiểm tra trạng thái. Cách này đơn giản nhưng có thể tốn network bandwidth.",
      "rewind_to_seconds": 170,
      "max_score": 1
    },
    {
      "id": "q_003",
      "type": "free_text",
      "bloom": "create",
      "show_at_seconds": 600,
      "anchor_start_seconds": 0,
      "anchor_end_seconds": 600,
      "prompt": "Hãy tóm tắt insight quan trọng nhất của bài học và nêu một cách áp dụng vào hệ thống thật.",
      "rubric": {
        "max_score": 3,
        "criteria": [
          {
            "name": "Tóm tắt đúng ý chính",
            "score": 1,
            "description": "Nêu được khái niệm hoặc cơ chế chính của bài học."
          },
          {
            "name": "Có insight học tập",
            "score": 1,
            "description": "Rút ra được bài học hoặc trade-off quan trọng."
          },
          {
            "name": "Có áp dụng thực tế",
            "score": 1,
            "description": "Đề xuất được một cách áp dụng cụ thể vào sản phẩm hoặc hệ thống thật."
          }
        ]
      },
      "sample_answer": "Insight quan trọng là mỗi pattern giao tiếp backend đều có trade-off riêng. Ví dụ, short polling dễ triển khai nhưng có thể tốn tài nguyên nếu poll quá nhiều. Khi xây hệ thống thật, nên dùng short polling cho job chạy lâu nhưng cần giới hạn tần suất poll và lưu job ID để client có thể kiểm tra lại.",
      "explanation": "Đây là câu tổng kết cuối video, yêu cầu người học tự tóm tắt, rút insight và áp dụng.",
      "rewind_to_seconds": 0,
      "max_score": 3
    }
  ]
}