@echo off
setlocal
powershell -NoProfile -NonInteractive -File "%~dp0..\mb-dispatch\ops\patrol-runner.ps1" cycle
exit /b %errorlevel%
