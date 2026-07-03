@echo off
chcp 65001 > nul
cd /d "%~dp0"

REM Default profile is "balanced": single-voice safe (no auto multi-take retakes,
REM which could swap in the edge_tts fallback voice). Set TTS_QUALITY_PROFILE=cinematic
REM only for quality measurement; retakes still require explicit MULTITAKE=1 / TTS_RETAKE=1.
if not defined TTS_QUALITY_PROFILE set "TTS_QUALITY_PROFILE=balanced"
REM Stretch (ffmpeg atempo) runs one subprocess per segment, not a resident
REM ONNX model like VieNeu engines, so it doesn't add TTS-pool memory pressure.
REM _vieneu_stretch_worker_count() already hard-caps this at 2 either way.
if not defined VIENEU_STRETCH_WORKERS set "VIENEU_STRETCH_WORKERS=2"
REM Default 2 workers: safe up to ~14-24 GB RAM (see _vieneu_worker_count in
REM app/dub_helpers.py). 3+ workers risk WinError 1455 paging exhaustion below
REM 24 GB RAM; only raise VIENEU_WORKERS=3 as a monitored one-off test if your
REM system has >=24 GB RAM + ample paging file (the pool gracefully degrades
REM to fewer engines on WinError 1455 instead of crashing the job).
if not defined VIENEU_WORKERS set "VIENEU_WORKERS=2"
if not defined VIENEU_AUTOSCALE set "VIENEU_AUTOSCALE=1"
if /I "%VIENEU_AUTOSCALE%"=="1" (
  set "VIENEU_WORKERS_LABEL=auto"
) else (
  set "VIENEU_WORKERS_LABEL=%VIENEU_WORKERS%"
)
REM Retake is OFF unless explicitly opted in (MULTITAKE=1 or TTS_RETAKE=1).
REM It is NOT tied to the quality profile, to keep single-voice jobs voice-safe.
if /I "%MULTITAKE%"=="1" (
  set "TTS_RETAKE_LABEL=on (multitake)"
) else if defined TTS_RETAKE (
  set "TTS_RETAKE_LABEL=%TTS_RETAKE%"
) else (
  set "TTS_RETAKE_LABEL=off"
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
