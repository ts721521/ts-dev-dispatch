@echo off
chcp 65001 >nul
rem mb-patrol-gate 计划任务包装（运营文件，非仓库代码——硬化版见 #289）
rem 每轮：时间戳头 + gate + recover --execute（红队#1：recover 源码级护栏已核实可无人值守）
echo [%date% %time%] ==== mb-patrol-gate round ==== >> C:\Github\mb-workers\_dispatch\gate-heartbeat.log
C:\Github\s3d-e3d-modelbridge\.venv\Scripts\python.exe C:\Github\s3d-e3d-modelbridge\.agents\skills\mb-dispatch\scripts\patrol.py gate >> C:\Github\mb-workers\_dispatch\gate-heartbeat.log 2>&1
C:\Github\s3d-e3d-modelbridge\.venv\Scripts\python.exe C:\Github\s3d-e3d-modelbridge\.agents\skills\mb-dispatch\scripts\patrol.py recover --execute >> C:\Github\mb-workers\_dispatch\gate-heartbeat.log 2>&1
