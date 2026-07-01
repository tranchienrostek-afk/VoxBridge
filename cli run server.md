# Cách chạy server

## Cách đúng theo repo

Chạy file này trên Windows:

```bat
D:\desktop_folder\udemy\start.bat
```

Hoặc mở terminal tại thư mục project rồi chạy:

```bat
start.bat
```

File `start.bat` sẽ:

- set `VIENEU_WORKERS=2` nếu chưa có
- set `VIENEU_STRETCH_WORKERS=1` nếu chưa có
- chạy `python -m uvicorn app.main:app --host 127.0.0.1 --port 8899`
- mở trình duyệt tại `http://127.0.0.1:8899`

## Khi dùng lần đầu

1. Bấm `Mo Edge helper`
2. Đăng nhập `fpt.udemy.com` trong cửa sổ Edge helper
3. Bấm `Tao cookies.txt` và đảm bảo thấy `access_token`
4. Dán link bài học rồi bấm `Bat dau Dich Video`

## Dừng server

Đóng cửa sổ command prompt đang chạy `start.bat`.
