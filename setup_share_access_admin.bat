@echo off
set "SCRIPT=%~dp0setup_share_access_admin.ps1"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT%"
