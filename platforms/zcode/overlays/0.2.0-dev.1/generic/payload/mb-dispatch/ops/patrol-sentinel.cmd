@echo off
setlocal
powershell -NoProfile -NonInteractive -File "%~dp0patrol-runner.ps1" sentinel
exit /b %errorlevel%
