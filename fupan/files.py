"""文件管理（资料库）：文件树根目录、新建文件夹、导入文件、多格式预览。"""
import os
import shutil

import data as D

# 支持的预览类型
TEXT_EXT = {".md", ".txt", ".py", ".log", ".json", ".csv", ".qss"}
PDF_EXT = {".pdf"}
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".wmv", ".flv", ".webm", ".m4v", ".mpg", ".mpeg"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg"}
PREVIEW_EXT = TEXT_EXT | PDF_EXT | VIDEO_EXT | IMAGE_EXT

# 内部隐藏目录（存放 Markdown 引用的图片等，不在文件树里展示）
HIDDEN_DIRS = {"images"}


def library_dir():
    """资料库根目录：data/notes，作为左侧文件树的根。"""
    p = os.path.join(D.base_dir(), "data", "notes")
    os.makedirs(p, exist_ok=True)
    return p


def is_video(path):
    return os.path.splitext(path)[1].lower() in VIDEO_EXT


def is_pdf(path):
    return os.path.splitext(path)[1].lower() in PDF_EXT


def is_image(path):
    return os.path.splitext(path)[1].lower() in IMAGE_EXT


def is_text(path):
    return os.path.splitext(path)[1].lower() in TEXT_EXT


def import_files(src_paths, target_dir=None):
    """把外部文件复制进目标目录（默认资料库根目录）。返回 (成功数, 失败列表)。"""
    root = target_dir or library_dir()
    os.makedirs(root, exist_ok=True)
    ok, failed = 0, []
    for src in src_paths:
        name = os.path.basename(src)
        dst = os.path.join(root, name)
        if os.path.abspath(src) == os.path.abspath(dst):
            ok += 1
            continue
        stem, ext = os.path.splitext(name)
        n, i = dst, 1
        while os.path.exists(n):
            n = os.path.join(root, "%s(%d)%s" % (stem, i, ext))
            i += 1
        try:
            shutil.copy2(src, n)
            ok += 1
        except OSError:
            failed.append(name)
    return ok, failed
