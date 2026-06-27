@echo off
chcp 65001 > nul
cd /d "%~dp0"

echo Cai dat thu vien Python cho Udemy Video Dubber...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

echo.
echo Xong. Chay start.bat de mo dashboard.
pause
