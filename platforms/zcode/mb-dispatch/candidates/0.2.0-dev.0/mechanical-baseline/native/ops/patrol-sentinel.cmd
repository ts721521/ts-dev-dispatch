@echo off
chcp 65001 >nul
rem mb-patrol-sentinel task wrapper (ops file, NOT repo code - hardening batch #289 item 4)
rem Per round: timestamp header + patrol.py sentinel
rem   liveness = content signature (last "patrol vX.Y" version line) of gate-heartbeat.log;
rem   red file patrol-sentinel-red.txt + HUD top red bar when: hung (no version line)
rem   over 15min grace (REWORK-1a: sentinel :47 tick colliding with a fresh round head
rem   must not false-red), or stale over 60min, or missing/unparsable log;
rem   fresh again -> self-heal (red file removed). Local files only, zero Gitea, no patrol.lock.
echo [%date% %time%] ==== mb-patrol-sentinel round ==== >> C:\Github\mb-workers\_dispatch\patrol-sentinel.log
C:\Github\s3d-e3d-modelbridge\.venv\Scripts\python.exe C:\Github\s3d-e3d-modelbridge\.agents\skills\mb-dispatch\scripts\patrol.py sentinel >> C:\Github\mb-workers\_dispatch\patrol-sentinel.log 2>&1
