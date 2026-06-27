import os
import re
import sys
import json
import urllib.request
import urllib.parse
import subprocess
import time

try:
    import websocket
except ImportError:
    print("Installing missing dependencies...")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "websocket-client"])
    import websocket

# Colored terminal output helper
class Color:
    HEADER = '\033[95m'
    BLUE = '\033[94m'
    GREEN = '\033[92m'
    WARNING = '\033[93m'
    FAIL = '\033[91m'
    END = '\033[0m'
    BOLD = '\033[1m'

def log_info(msg):
    print(f"{Color.BLUE}[INFO]{Color.END} {msg}")

def log_success(msg):
    print(f"{Color.GREEN}[SUCCESS]{Color.END} {Color.BOLD}{msg}{Color.END}")

def log_warn(msg):
    print(f"{Color.WARNING}[WARNING]{Color.END} {msg}")

def log_error(msg):
    print(f"{Color.FAIL}[ERROR]{Color.END} {msg}")

def rewrite_url(url):
    """
    Rewrites corporate Udemy URLs (e.g. /course/name/learn/lecture/id)
    to a format that forces yt-dlp to download only the single lecture
    instead of parsing the entire 89+ video course.
    """
    # Pattern 1: .../course/course-name/learn/lecture/lecture_id
    pattern = r'(https?://[^/]+)/course/([^/]+)/learn/lecture/(\d+)'
    match = re.search(pattern, url)
    if match:
        base_url, course_name, lecture_id = match.groups()
        new_url = f"{base_url}/{course_name}/learn/v4/t/lecture/{lecture_id}"
        return new_url
        
    return url

def get_session_info():
    """
    Connects to the browser debugging port (CDP) to extract cookies and User-Agent.
    """
    log_info("Đang kiểm tra kết nối trình duyệt (CDP port 9222)...")
    try:
        with urllib.request.urlopen("http://127.0.0.1:9222/json") as response:
            targets = json.loads(response.read().decode())
    except Exception as e:
        log_error("Không thể kết nối tới trình duyệt trên cổng 9222.")
        log_warn("Vui lòng chắc chắn rằng bạn đang mở trình duyệt đi kèm với IDE và đang truy cập Udemy.")
        return None, None

    ws_url = None
    target_page = None
    for target in targets:
        if "fpt.udemy.com" in target.get("url", "") or "udemy.com" in target.get("url", ""):
            ws_url = target.get("webSocketDebuggerUrl")
            target_page = target
            break

    if not ws_url:
        # Fallback to any active tab
        for target in targets:
            if target.get("type") == "page" and "webSocketDebuggerUrl" in target:
                ws_url = target.get("webSocketDebuggerUrl")
                target_page = target
                break

    if not ws_url:
        log_error("Không tìm thấy tab trình duyệt nào đang hoạt động.")
        return None, None

    log_info(f"Đang đọc phiên từ tab: {Color.BOLD}{target_page.get('title')}{Color.END}")
    
    try:
        ws = websocket.create_connection(ws_url, suppress_origin=True)
        
        # 1. Get User-Agent
        ws.send(json.dumps({
            "id": 1,
            "method": "Runtime.evaluate",
            "params": {"expression": "navigator.userAgent", "returnByValue": True}
        }))
        ua_res = json.loads(ws.recv())
        user_agent = ua_res.get("result", {}).get("result", {}).get("value")
        
        # 2. Get Cookies
        ws.send(json.dumps({"id": 2, "method": "Network.enable"}))
        ws.recv()
        
        ws.send(json.dumps({
            "id": 3,
            "method": "Network.getCookies",
            "params": {"urls": ["https://fpt.udemy.com", "https://udemy.com"]}
        }))
        cookies_res = json.loads(ws.recv())
        cookies = cookies_res.get("result", {}).get("cookies", [])
        
        ws.close()
        return cookies, user_agent
    except Exception as e:
        log_error(f"Lỗi khi trích xuất cookies qua CDP: {e}")
        return None, None

def write_netscape_cookies(cookies, filepath):
    """
    Writes cookies list to a file in Netscape cookies format.
    """
    with open(filepath, "w", encoding="utf-8") as f:
        f.write("# Netscape HTTP Cookie File\n")
        f.write("# Generated dynamically by Udemy Downloader\n\n")
        for c in cookies:
            domain = c.get("domain", "")
            include_subdomains = "TRUE" if domain.startswith(".") else "FALSE"
            path = c.get("path", "/")
            secure = "TRUE" if c.get("secure", False) else "FALSE"
            expires = c.get("expires", 0)
            if expires is None or expires < 0:
                expires = 0
            else:
                expires = int(expires)
            name = c.get("name", "")
            value = c.get("value", "")
            f.write(f"{domain}\t{include_subdomains}\t{path}\t{secure}\t{expires}\t{name}\t{value}\n")

def download_video(url, cookies_file, user_agent):
    """
    Executes yt-dlp to download the video.
    """
    log_info("Đang bắt đầu tải video bằng yt-dlp...")
    cmd = [
        "yt-dlp",
        "-f", "hls-2564/720p/best", # Tải bản HLS 720p (dung lượng nhẹ, tải nhanh) hoặc direct 720p
        "--cookies", cookies_file,
        "--user-agent", user_agent,
        "--no-playlist",
        "--concurrent-fragments", "8", # Tải song song 8 phân đoạn
        "--ffmpeg-location", os.path.dirname(os.path.abspath(__file__)),
        url
    ]
    try:
        # Run subprocess and stream output to console
        process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="ignore")
        for line in process.stdout:
            # Clean carriage returns for nicer log line outputs
            print(line.rstrip())
        process.wait()
        return process.returncode == 0
    except FileNotFoundError:
        log_error("Không tìm thấy lệnh 'yt-dlp'. Vui lòng cài đặt yt-dlp trước.")
        return False

def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    if hasattr(sys.stderr, 'reconfigure'):
        sys.stderr.reconfigure(encoding='utf-8')
        
    print(f"\n{Color.HEADER}{Color.BOLD}=== UDEMY BUSINESS VIDEO DOWNLOADER ==={Color.END}\n")
    
    # Get URL
    if len(sys.argv) > 1:
        raw_url = sys.argv[1]
    else:
        raw_url = input("Nhập URL bài học Udemy (ví dụ: https://fpt.udemy.com/course/...): ").strip()
        
    if not raw_url:
        log_error("URL không được để trống!")
        return

    # Extract session information
    cookies, user_agent = get_session_info()
    if not cookies or not user_agent:
        log_error("Không thể lấy thông tin đăng nhập từ trình duyệt. Dừng tiến trình.")
        return

    # Write cookies to temporary file
    temp_cookies = "temp_cookies.txt"
    write_netscape_cookies(cookies, temp_cookies)
    
    # Rewrite URL to download single lecture
    clean_url = rewrite_url(raw_url)
    log_info(f"URL tải xuống: {Color.BLUE}{clean_url}{Color.END}")

    success = False
    try:
        success = download_video(clean_url, temp_cookies, user_agent)
    finally:
        # Ensure temporary cookies file is deleted
        if os.path.exists(temp_cookies):
            os.remove(temp_cookies)

    if success:
        log_success("TẢI VIDEO THÀNH CÔNG!")
    else:
        log_error("Tải video thất bại.")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nĐã hủy tiến trình bởi người dùng.")
