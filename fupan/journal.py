"""复盘笔记（Markdown）：每日笔记、搜索与标签、周/月复盘汇总。"""
import datetime as dt
import glob
import os
import re

import data as D

TAG = re.compile(r"(?<![\w#/])#([\u4e00-\u9fa5A-Za-z0-9_]+)")
DAILY = re.compile(r"^(\d{4}-\d{2}-\d{2})\.md$")
SECTIONS = {"做对 / 做错": "五", "反思": "七"}


def notes_dir():
    """默认笔记目录：data/notes/笔记（存放每日复盘笔记）。"""
    p = os.path.join(D.base_dir(), "data", "notes", "笔记")
    os.makedirs(p, exist_ok=True)
    return p


def images_dir():
    p = os.path.join(notes_dir(), "images")
    os.makedirs(p, exist_ok=True)
    return p


def list_notes():
    return sorted(glob.glob(os.path.join(notes_dir(), "*.md")), reverse=True)


def note_path(day):
    return os.path.join(notes_dir(), day + ".md")


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def load(day):
    return read(note_path(day))


def save(day, text):
    with open(note_path(day), "w", encoding="utf-8") as f:
        f.write(text)


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def delete(path):
    """删除笔记文件。返回是否成功。"""
    try:
        os.remove(path)
        return True
    except OSError:
        return False


def tags(text):
    return sorted(set(TAG.findall(text)))


def search(query):
    """按关键词或 #标签 搜索全部笔记，返回 [(路径, 命中的片段)]。"""
    query = query.strip()
    out = []
    for p in list_notes():
        text = read(p)
        hit = None
        if not query:
            hit = text[:80]
        elif query.startswith("#"):
            if query[1:] in tags(text):
                hit = next((l for l in text.splitlines() if query in l), "")[:80]
        else:
            low = text.lower()
            if query.lower() in low:
                i = low.find(query.lower())
                hit = text[max(0, i - 20):i + 60].replace("\n", " ")
        if hit is not None:
            out.append((p, hit))
    return out


def _sections(text, keep):
    """取出标题含 keep 中关键词的二级章节正文。"""
    out, cur = [], None
    for line in text.splitlines():
        if line.startswith("## "):
            cur = line[3:].strip() if any(k in line for k in keep) else None
            if cur:
                out.append(line)
            continue
        if cur is not None and line.strip():
            out.append(line)
    return out


def daily_in(start, end):
    days = []
    for p in list_notes():
        m = DAILY.match(os.path.basename(p))
        if m and start <= m.group(1) <= end:
            days.append(m.group(1))
    return sorted(days)


def period_review(kind, day=None):
    """kind: 周 / 月。把区间内每日笔记的“做对/做错”“反思”汇总成一份，返回 (路径, 天数)。"""
    d = day or dt.date.today()
    if kind == "周":
        iso = d.isocalendar()
        start = dt.date.fromisocalendar(iso[0], iso[1], 1)
        end = start + dt.timedelta(days=6)
        title = "周复盘 %d 年第 %d 周" % (iso[0], iso[1])
        fname = "周复盘-%d-W%02d.md" % (iso[0], iso[1])
    else:
        start = d.replace(day=1)
        end = (start + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
        title = "月复盘 %d 年 %d 月" % (d.year, d.month)
        fname = "月复盘-%d-%02d.md" % (d.year, d.month)
    days = daily_in(start.isoformat(), end.isoformat())

    lines = ["# %s（%s ~ %s）" % (title, start.isoformat(), end.isoformat()), ""]
    lines.append("## 本期做对 / 做错（摘自每日笔记）")
    for day in days:
        sec = _sections(load(day), ("做对",))
        if sec:
            lines.append("")
            lines.append("### %s" % day)
            lines += sec[1:]
    lines += ["", "## 本期反思（摘自每日笔记）"]
    for day in days:
        sec = _sections(load(day), ("反思",))
        if sec:
            lines.append("- %s：%s" % (day, " ".join(l.lstrip("- ").strip() for l in sec[1:])))
    used = sorted(set(sum((tags(load(day)) for day in days), [])))
    lines += ["", "## 本期标签", " ".join("#" + t for t in used) or "（无）", ""]
    path = os.path.join(notes_dir(), fname)
    write(path, "\n".join(lines))
    return path, len(days)


def replace_section(text, heading, body, before=None):
    """把 body 作为一个二级章节（标题 heading）写入笔记。

    已有同名章节则整段替换；否则插到标题以 before 开头的章节前面，找不到就追加到末尾。其余内容原样保留。
    """
    lines = text.split("\n")
    out, i, n = [], 0, len(lines)
    while i < n:
        if lines[i].strip() == heading:
            i += 1
            while i < n and not lines[i].startswith("## "):
                i += 1
            continue
        out.append(lines[i])
        i += 1
    block = [heading, "", body.strip(), ""]
    idx = next((k for k, l in enumerate(out) if before and l.startswith(before)), None)
    if idx is not None:
        out[idx:idx] = block + [""]
    else:
        while out and not out[-1].strip():
            out.pop()
        out += [""] + block
    return "\n".join(out)


def template(day, market_lines, watch_lines, trade_lines):
    wk = "一二三四五六日"[dt.date.fromisoformat(day).weekday()]
    return """# 复盘 %s（周%s）

## 一、行情概述
%s- 指数：
- 主线板块：

## 二、持仓与盈亏
-

## 三、今日操作
%s
## 四、自选股异动（触发线）
%s
## 五、做对 / 做错
- 做对：
- 做错：

## 六、明日计划
-

## 七、反思（一句话）
-

""" % (day, wk, market_lines, trade_lines or "- 无交易\n", watch_lines or "- （刷新行情后重新生成可自动填充）\n")
