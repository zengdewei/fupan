@echo off
cd /d "%~dp0"
echo Building FuPan Assistant...
py pack.py
set RC=%ERRORLEVEL%
echo.
pause
exit /b %RC%
