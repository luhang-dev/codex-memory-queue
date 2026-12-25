@echo off
setlocal
chcp 65001 >nul
"%~dp0runtime\python.exe" -B -X utf8 "%~dp0app\main.py" upgrade
set "code=%ERRORLEVEL%"
pause
exit /b %code%
