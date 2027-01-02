"""打包 Windows 单文件 exe（dist/复盘助手.exe）。

在项目根目录执行 py pack.py，或双击「打包.bat」。流程：
  1. PyInstaller 单文件、无控制台打包 fupan/app.py：图标用 fupan/app.ico，
     并把 fupan/style.qss、fupan/app.ico 一并内置进 exe；
  2. 产物改名为 dist/复盘助手.exe；
  3. 再把 fupan/style.qss 复制到 dist/，放在 exe 旁边可自行修改样式。
打包前请先关闭正在运行的复盘助手.exe。依赖 pyinstaller：py -m pip install pyinstaller
"""
import importlib.util
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
NAME = "复盘助手"


def main():
    if importlib.util.find_spec("PyInstaller") is None:
        sys.exit("未安装 PyInstaller，请先执行：py -m pip install pyinstaller")
    # 构建名用 ASCII（FuPan），产物再改成中文名；spec 与中间文件都在 build/，不入库。
    # 数据文件必须给绝对路径：spec 在 build/ 下，相对路径会按 build/ 解析而找不到文件
    qss = os.path.join(ROOT, "fupan", "style.qss")
    ico = os.path.join(ROOT, "fupan", "app.ico")
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--noconsole",
           "--name", "FuPan", "--specpath", "build", "--icon", ico,
           "--add-data", qss + ";.", "--add-data", ico + ";.", "fupan/app.py"]
    if subprocess.call(cmd, cwd=ROOT):
        sys.exit("PyInstaller 打包失败，请查看上方输出。")

    dist = os.path.join(ROOT, "dist")
    exe = os.path.join(dist, NAME + ".exe")
    try:
        os.replace(os.path.join(dist, "FuPan.exe"), exe)
    except PermissionError:
        sys.exit("无法写入 %s，请先关闭正在运行的「%s.exe」再打包。" % (exe, NAME))
    shutil.copyfile(qss, os.path.join(dist, "style.qss"))
    print("\n打包完成：%s（%.1f MB）" % (exe, os.path.getsize(exe) / 1048576))


if __name__ == "__main__":
    main()
