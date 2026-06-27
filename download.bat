@echo off
chcp 65001 > nul
set /p "url=Nhập link video Udemy cần tải: "
if "%url%"=="" (
    echo [ERROR] URL không được để trống!
    pause
    exit /b
)
python "%~dp0udemy_downloader.py" "%url%"
pause
