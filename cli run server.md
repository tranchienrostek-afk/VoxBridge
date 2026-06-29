# Cách chạy server

## Chạy bằng Docker

Đây là cách được khuyến nghị:

```bash
docker-compose up --build
```

Sau khi chạy xong, mở:

```text
http://localhost:8899
```

## Chạy local không cần Docker

Nếu muốn chạy trực tiếp trên máy:

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Sau đó mở:

```text
http://localhost:8000
```

## Lưu ý

- Docker sẽ expose cổng `8899` ở máy ngoài, nhưng bên trong container app chạy ở cổng `8000`.
- Nếu dùng tính năng dịch/tạo giọng, hãy đảm bảo đã cấu hình đúng `WHISPER_MODEL` và các biến môi trường liên quan trong `docker-compose.yml`.
