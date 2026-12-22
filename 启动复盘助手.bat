@echo off
cd /d "%~dp0fupan"
echo Starting FuPan Assistant...
py app.py
if errorlevel 1 (
    echo.
    echo Failed to start. Please check the error above.
    echo If it says "No module named PySide6", run:
    echo   py -m pip install PySide6 -i https://mirrors.aliyun.com/pypi/simple/
    pause
)
