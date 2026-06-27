import os
import sys
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

import json
import urllib.request
import subprocess
import udemy_downloader

# Temporarily monkeypatch udemy_downloader printing functions to avoid encoding issues
def safe_print(msg):
    try:
        print(msg)
    except UnicodeEncodeError:
        print(msg.encode('ascii', 'ignore').decode('ascii'))

udemy_downloader.log_info = lambda msg: safe_print(f"[INFO] {msg}")
udemy_downloader.log_warn = lambda msg: safe_print(f"[WARNING] {msg}")
udemy_downloader.log_error = lambda msg: safe_print(f"[ERROR] {msg}")

from udemy_downloader import get_session_info, write_netscape_cookies, rewrite_url

def main():
    url = "https://fpt.udemy.com/course/specialized-nutrition-certification-course/learn/lecture/34876512?start=1005#overview"
    cookies, user_agent = get_session_info()
    if not cookies or not user_agent:
        print("ERROR: Could not get cookies or user agent from browser.")
        return
        
    temp_cookies = "temp_cookies_check.txt"
    write_netscape_cookies(cookies, temp_cookies)
    clean_url = rewrite_url(url)
    
    print(f"Running yt-dlp -F on {clean_url}")
    cmd = [
        "yt-dlp",
        "-F",
        "--cookies", temp_cookies,
        "--user-agent", user_agent,
        clean_url
    ]
    
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore")
    print("STDOUT:")
    print(res.stdout)
    print("STDERR:")
    print(res.stderr)
    
    if os.path.exists(temp_cookies):
        os.remove(temp_cookies)

if __name__ == "__main__":
    main()
