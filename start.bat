@echo off
chcp 65001 > nul
cd /d "%~dp0"

if not defined TTS_QUALITY_PROFILE set "TTS_QUALITY_PROFILE=cinematic"
if not defined VIENEU_STRETCH_WORKERS set "VIENEU_STRETCH_WORKERS=1"
if defined VIENEU_WORKERS (
  set "VIENEU_WORKERS_LABEL=%VIENEU_WORKERS%"
) else if /I "%VIENEU_AUTOSCALE%"=="1" (
  set "VIENEU_WORKERS_LABEL=auto"
) else (
  set "VIENEU_WORKERS_LABEL=1-safe"
)
if defined TTS_RETAKE (
  set "TTS_RETAKE_LABEL=%TTS_RETAKE%"
) else (
  set "TTS_RETAKE_LABEL=auto-cinematic"
)

echo ============================================================
echo   UDEMY VIDEO DUBBER - Dashboard
echo ============================================================
echo.
echo  Dashboard: http://127.0.0.1:8899
echo  VieNeu workers: %VIENEU_WORKERS_LABEL% ^| stretch workers: %VIENEU_STRETCH_WORKERS%
echo  Quality: %TTS_QUALITY_PROFILE% ^| retake: %TTS_RETAKE_LABEL%
echo.
echo  Lan dau dung:
echo    1) Bam "Mo Edge helper"
echo    2) Dang nhap fpt.udemy.com TRONG cua so Edge helper do
echo    3) Bam "Tao cookies.txt" (phai bao co access_token)
echo    4) Dan link bai hoc -> "Bat dau Dich Video"
echo.
echo  (Dong cua so nay de tat server)
echo ============================================================
echo.

REM Open the browser a few seconds after the server starts booting.
start "" cmd /c "timeout /t 4 /nobreak >nul & start "" http://127.0.0.1:8899"

python -m uvicorn app.main:app --host 127.0.0.1 --port 8899
pause
