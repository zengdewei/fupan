@echo off
chcp 65001 >nul
cd /d "%~dp0fupan"
echo 正在启动复盘助手...
py app.py
if errorlevel 1 (
    echo.
    echo 启动失败，请检查上方错误信息。
    echo 如提示缺少 PySide6，请运行：py -m pip install PySide6 -i https://mirrors.aliyun.com/pypi/simple/
    pause
)
