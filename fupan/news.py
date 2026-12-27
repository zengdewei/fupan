"""每日资讯：60秒读懂世界（当日新闻摘要）与财联社电报（快讯流）。

三个免费公开源，都不直连财联社官方域名：
- 60s：社区整理好的当日新闻摘要（60s.viki.moe，每天一条请求即可）
- 财联社电报正文：经 NewsNow 公共实例（newsnow.busiyi.world）中转抓取
- 财联社「加红」标记：经 RSSHub 社区实例（rsshub.rssforever.com）的 /cls/telegraph/red
  拿加红快讯的文章 id，与正文按 id 匹配后标红；此源失败静默降级为不标红

防封 IP 的频率控制——没有后台轮询线程，联网只发生在两处：打开页面发现缓存过期、
手动点「刷新」，且都走白名单域名、单次请求不重试（15 秒超时）：
- 60s 按日期缓存：当天成功抓取过就不再发任何网络请求；
- 财联社缓存 30 分钟 TTL；距上次真实请求不足 5 分钟时点刷新只读缓存；
  请求失败后熔断 10 分钟，期间一律读缓存（60s 日频天然限流，无需熔断）。
"""
import datetime as dt
import glob
import gzip
import html
import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from PySide6.QtCore import QThread, Qt, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QDesktopServices
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QHeaderView, QLabel, QPushButton, QSplitter, QTableWidget,
    QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget)

import data as D

SIXTY_URL = "https://60s.viki.moe/v2/60s"
CLS_URL = "https://newsnow.busiyi.world/api/s?id=cls"   # NewsNow 公共实例中转，绝不直连 cls.cn
RED_URL = "https://rsshub.rssforever.com/cls/telegraph/red"   # RSSHub 社区实例，只返回加红快讯

# 请求白名单：硬性禁止直连财联社官方域名（cls.cn / api3.cls.cn 等）
_ALLOWED_HOSTS = {"60s.viki.moe", "newsnow.busiyi.world", "rsshub.rssforever.com"}

# 浏览器 UA：这些源都会拦截非浏览器形态的请求；gzip 头把慢线路的传输时间砍半
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
                    " (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
      "Accept": "application/json",
      "Accept-Encoding": "gzip"}

# 财联社频率控制（秒）：缓存新鲜期 / 手动刷新最小间隔 / 失败熔断时长
CLS_TTL = 30 * 60
CLS_MIN_INTERVAL = 5 * 60
CLS_BREAKER = 10 * 60

# 加红快讯量少、时效也宽松，缓存 1 小时；只在财联社正文刷新时捎带刷新
RED_TTL = 60 * 60

MAX_ITEMS = 200   # 财联社单次入库条数上限

RED_COLOR = "#d0021b"   # 加红文字色（与全局 danger 按钮同色）


# ---------- 取数（单次请求，不重试） ----------

def _read_body(resp):
    """读响应体并按 Content-Encoding 解压（不压缩时这条线路会慢到读超时）。"""
    raw = resp.read()
    if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
        raw = gzip.decompress(raw)
    return raw


def _get(url):
    """GET 白名单内的 JSON 源。15 秒超时、单次不重试，失败由上层降级到缓存。"""
    host = urllib.parse.urlparse(url).hostname or ""
    if host not in _ALLOWED_HOSTS:
        raise ValueError("非白名单数据源，已拦截：%s" % host)
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(_read_body(r).decode("utf-8"))


def _fmt_pub(ms):
    """财联社快讯的发布时刻：当天显示 时:分，更早的带上日期。"""
    try:
        t = dt.datetime.fromtimestamp(int(ms) / 1000)
    except (TypeError, ValueError, OSError):
        return ""
    return t.strftime("%H:%M") if t.date() == dt.date.today() else t.strftime("%m-%d %H:%M")


def _fmt_ts(ts):
    return dt.datetime.fromtimestamp(ts).strftime("%m-%d %H:%M") if ts else ""


def _fetch(source):
    """向白名单源发一次请求，返回规范化后的数据（不含 fetched_at，由 _save_cache 补）。"""
    if source == "60s":
        data = _get(SIXTY_URL)
        if data.get("code") != 200:
            raise ValueError("接口返回异常：%s" % data.get("message"))
        d = data.get("data") or {}
        news = [str(x).strip() for x in d.get("news") or [] if str(x).strip()]
        if not news:
            raise ValueError("未返回今日新闻")
        return {"date": d.get("date") or dt.date.today().isoformat(), "news": news}

    data = _get(CLS_URL)
    raw = sorted(data.get("items") or [], key=lambda x: x.get("pubDate") or 0, reverse=True)
    items = []
    for x in raw:
        title = str(x.get("title") or "").strip()
        if not title:
            continue
        items.append({"id": str(x.get("id") or ""), "title": title,
                      "url": x.get("url") or x.get("mobileUrl") or "",
                      "time": _fmt_pub(x.get("pubDate"))})
    if not items:
        raise ValueError("未返回任何快讯")
    return {"items": _apply_red(items, refresh_red())[:MAX_ITEMS]}


# ---------- 缓存 ----------

def _news_dir():
    p = os.path.join(D.base_dir(), "data", "news")
    os.makedirs(p, exist_ok=True)
    return p


def _path(name):
    return os.path.join(_news_dir(), name)


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def load_cache(source):
    """读缓存：60s 取今天的文件（没有则取最近一次的，用于失败兜底）；cls 取 cls.json。"""
    if source == "60s":
        p = _path("60s_%s.json" % dt.date.today().isoformat())
        c = _read_json(p)
        if c:
            return c
        files = sorted(glob.glob(_path("60s_*.json")), reverse=True)
        return _read_json(files[0]) if files else None
    return _read_json(_path("cls.json"))


def plan(source, manual=False, now=None):
    """本次该「读缓存」还是「发请求」：返回 ("cache", 提示文案) 或 ("fetch", None)。

    只看本地缓存状态做决策，不发任何请求。manual=True 是手动点刷新（允许更激进的
    请求，仅受 5 分钟最小间隔与熔断约束）；否则按 TTL 判断缓存是否过期。
    """
    now = time.time() if now is None else now
    if source == "60s":
        c = load_cache("60s")
        if c and c.get("date") == dt.date.today().isoformat() and c.get("news"):
            return ("cache", "今日已抓取，使用本地缓存" if manual else None)
        return ("fetch", None)

    c = load_cache("cls") or {}
    last, fetched = c.get("last_attempt", 0), c.get("fetched_at", 0)
    if manual and now - last < CLS_MIN_INTERVAL:
        return ("cache", "过于频繁，使用缓存")
    if c.get("failed_at") and now - c["failed_at"] < CLS_BREAKER:
        return ("cache", "上次请求失败，熔断中，使用缓存")
    if not manual and c.get("items") and now - fetched < CLS_TTL:
        return ("cache", None)
    return ("fetch", None)


def _save_cache(source, data):
    now = time.time()
    out = dict(data)
    out["fetched_at"] = now
    if source == "60s":
        day = out.get("date") or dt.date.today().isoformat()
        with open(_path("60s_%s.json" % day), "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False)
        _prune_60s()
    else:
        out["last_attempt"] = now    # 成功也是一次真实请求，计入 5 分钟间隔
        out["failed_at"] = 0         # 成功清除熔断
        with open(_path("cls.json"), "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False)
    return out


def _prune_60s(keep=7):
    files = sorted(glob.glob(_path("60s_*.json")), reverse=True)
    for p in files[keep:]:
        try:
            os.remove(p)
        except OSError:
            pass


def _mark_failure(source):
    """记录一次失败的真实请求（cls 用它触发 5 分钟间隔与 10 分钟熔断）。

    Windows 上 time.time() 精度粗，与上次成功时刻可能同值，所以熔断状态用
    独立的 failed_at 字段，不做大小比较。
    """
    if source != "cls":
        return
    c = load_cache("cls") or {}
    c["last_attempt"] = time.time()
    c["failed_at"] = c["last_attempt"]
    c.setdefault("fetched_at", 0)
    c.setdefault("items", [])
    with open(_path("cls.json"), "w", encoding="utf-8") as f:
        json.dump(c, f, ensure_ascii=False)


# ---------- 加红标记 ----------

def _red_id(link):
    """从 RSSHub 条目链接提取财联社文章 id（api3.cls.cn/share/article/<id>?...）。"""
    m = re.search(r"/(?:article|detail)/(\d+)", link or "")
    return m.group(1) if m else ""


def refresh_red(now=None):
    """加红快讯的 id/标题集（RSSHub 中转，1 小时缓存）。永不抛异常：失败时静默
    用旧缓存甚至空集，只是不标红，不影响正文展示。
    """
    now = time.time() if now is None else now
    c = _read_json(_path("red.json")) or {}
    if now - c.get("fetched_at", 0) < RED_TTL and (c.get("ids") or c.get("titles")):
        return c
    try:
        req = urllib.request.Request(RED_URL, headers=UA)
        with urllib.request.urlopen(req, timeout=15) as r:
            root = ET.fromstring(_read_body(r))
        ids, titles = [], []
        for it in root.findall(".//item"):
            iid = _red_id(it.findtext("link"))
            title = (it.findtext("title") or "").strip()
            if iid:
                ids.append(iid)
            if title:
                titles.append(title)
        if not ids and not titles:
            raise ValueError("加红源返回空")
        c = {"ids": ids, "titles": titles, "fetched_at": time.time()}
        with open(_path("red.json"), "w", encoding="utf-8") as f:
            json.dump(c, f, ensure_ascii=False)
    except Exception:  # noqa  加红是锦上添花，任何失败都静默降级
        pass
    return c


def _apply_red(items, red):
    """按文章 id（标题兜底）把加红标记合并进财联社快讯。"""
    rids = {str(x) for x in red.get("ids") or []}
    rtitles = set(red.get("titles") or [])
    for it in items:
        if (it.get("id") and it["id"] in rids) or it.get("title") in rtitles:
            it["red"] = True
    return items


def refresh(source, manual=False):
    """取一次数据：按 plan 可能只读缓存，也可能发一次网络请求。

    返回 (data, note)，note 是给 UI 的提示文案，正常情况为 None。请求失败时
    静默降级到本地缓存（note="网络失败，使用缓存"）；缓存也为空则抛出异常。
    """
    action, note = plan(source, manual)
    if action == "cache":
        c = load_cache(source)
        if c:
            return c, note
    try:
        data = _fetch(source)
    except Exception:
        _mark_failure(source)
        c = load_cache(source)
        if c and (c.get("news") or c.get("items")):
            return c, "网络失败，使用缓存"
        raise
    return _save_cache(source, data), note


# ---------- 页面 ----------

class Worker(QThread):
    """与 app.Worker 同款的一次性后台线程（app 里那份不能反向 import，避免循环引用）。"""
    done = Signal(object)
    fail = Signal(str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            self.done.emit(self.fn())
        except Exception as e:  # noqa
            self.fail.emit(str(e))


def mk_table(headers):
    """与 app.mk_table 同款的基础表格（app 那份不能反向 import，避免循环引用）。"""
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QTableWidget.NoEditTriggers)
    t.setSelectionBehavior(QTableWidget.SelectRows)
    t.setSelectionMode(QTableWidget.SingleSelection)
    t.setAlternatingRowColors(True)
    t.setShowGrid(False)
    t.horizontalHeader().setHighlightSections(False)
    t.verticalHeader().setDefaultSectionSize(30)
    return t


_DETAIL_HINT = '<p style="color:#6b7280; margin:6px;">单击上方列表中的条目，在这里查看详情。</p>'
_EMPTY_HTML = '<p style="color:#6b7280; margin:6px;">暂无数据，请点「刷新」获取。</p>'


class NewsTab(QWidget):
    """每日资讯：60秒读懂世界 / 财联社电报，缓存优先、限频防封 IP。

    列表单击在下方详情区看全文（不跳外部）；双击或点详情区的「打开原文链接」才调浏览器。
    """

    SOURCES = (("60s", "60秒读懂世界"), ("cls", "财联社电报"))

    def __init__(self):
        super().__init__()
        self.thread = None            # 取数后台线程
        self.thread_src = None        # 线程正在取的来源（完成时可能已切走）
        self.source = "cls"           # 默认财联社电报
        self.data = {"60s": None, "cls": None}
        self.sel = {"60s": None, "cls": None}   # 每个来源各自记住选中的行
        self.url = ""                 # 当前选中条目的原文链接（空表示无）

        self.cb_source = QComboBox()
        for _, label in self.SOURCES:
            self.cb_source.addItem(label)
        self.cb_source.setCurrentIndex([s for s, _ in self.SOURCES].index(self.source))
        b_ref = QPushButton("刷新")
        b_ref.setObjectName("primary")
        self.updated = QLabel("尚未更新")
        self.updated.setObjectName("muted")
        self.status = QLabel("")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        self.caption = QLabel("")
        self.caption.setObjectName("muted")

        self.list = mk_table(["时间", "快讯内容"])
        self.list.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.list.cellClicked.connect(self._pick)
        self.list.cellDoubleClicked.connect(self._dbl)

        self.detail = QTextBrowser()
        self.detail.setObjectName("newsView")
        self.b_open = QPushButton("打开原文链接")
        self.b_open.setVisible(False)
        self.b_open.clicked.connect(self._open_selected)
        btns = QHBoxLayout()
        btns.addStretch()
        btns.addWidget(self.b_open)
        detail_w = QWidget()
        dlay = QVBoxLayout(detail_w)
        dlay.setContentsMargins(0, 0, 0, 0)
        dlay.setSpacing(6)
        dlay.addWidget(self.detail, 1)
        dlay.addLayout(btns)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(self.cb_source)
        bar.addWidget(b_ref)
        bar.addSpacing(16)
        bar.addWidget(self.updated)
        bar.addStretch()
        hint = QLabel("单击查看详情，双击打开原文；缓存优先，仅过期才联网")
        hint.setObjectName("muted")
        bar.addWidget(hint)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)
        lay.addLayout(bar)
        lay.addWidget(self.status)
        lay.addWidget(self.caption)
        split = QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(self.list)
        split.addWidget(detail_w)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 1)
        lay.addWidget(split, 1)

        b_ref.clicked.connect(self.manual_refresh)
        self.cb_source.currentIndexChanged.connect(self.switch_source)
        self.paint()

    # —— 加载调度：联网只发生在「打开页面缓存过期」与「手动刷新」两处 ——

    def showEvent(self, e):
        super().showEvent(e)
        self.ensure()

    def ensure(self):
        """打开页面 / 切换来源：先渲染本地缓存，仅当缓存过期时才在后台补一次请求。"""
        if self.data[self.source] is None:
            self.data[self.source] = load_cache(self.source)
        self.paint()
        if self.thread is None and plan(self.source)[0] == "fetch":
            self._start(manual=False)

    def switch_source(self, idx):
        self.source = self.SOURCES[idx][0]
        self.ensure()

    def manual_refresh(self):
        action, _ = plan(self.source, manual=True)
        if action == "cache":
            # 限频 / 熔断：不发网络请求，同步读缓存渲染
            data, note = refresh(self.source, manual=True)
            self.data[self.source] = data
            self._set_status(note)
            self.paint()
            return
        self._start(manual=True)

    def _start(self, manual):
        if self.thread:
            return
        self.thread_src = self.source
        self._set_status("正在获取%s…" % dict(self.SOURCES)[self.thread_src])
        self.thread = Worker(lambda: refresh(self.thread_src, manual=manual))
        self.thread.done.connect(self.on_done)
        self.thread.fail.connect(self.on_fail)
        self.thread.start()

    def on_done(self, result):
        self.thread = None
        data, note = result
        self.data[self.thread_src] = data
        if self.source == self.thread_src:
            self._set_status(note)
            self.paint()

    def on_fail(self, msg):
        self.thread = None
        if self.source == self.thread_src:
            self._set_status("获取失败：%s（缓存为空，稍后可再点「刷新」重试）" % msg)

    def _set_status(self, text):
        """状态提示：空文本时隐藏不占位，非空时显示。"""
        self.status.setText(text)
        self.status.setVisible(bool(text))

    # —— 渲染与交互 ——

    def _entries(self):
        """当前来源的列表条目 [(左列, 正文, 原文链接, 是否加红)]。"""
        d = self.data[self.source]
        if not d:
            return []
        if self.source == "60s":
            return [("%02d" % i, s, "", False) for i, s in enumerate(d.get("news") or [], 1)]
        # 标红在渲染时兜底：即使列表来自旧缓存 / 降级缓存，只要 red.json 能按
        # 文章 id（标题兜底）匹配上同样标红；只读缓存文件，这里不发网络请求
        red = _read_json(_path("red.json")) or {}
        rids = {str(x) for x in red.get("ids") or []}
        rtitles = set(red.get("titles") or [])
        out = []
        for it in d.get("items") or []:
            is_red = bool(it.get("red")) or (it.get("id") and it["id"] in rids) \
                or (it.get("title") in rtitles)
            out.append((it.get("time") or "", it.get("title") or "",
                        it.get("url") or "", is_red))
        return out

    def paint(self):
        d = self.data[self.source]
        self.updated.setText("上次更新：%s" % _fmt_ts(d.get("fetched_at")) if d else "尚未更新")
        if self.source == "60s":
            self.caption.setText("%s · 当日 %d 条" % (d.get("date"), len(d.get("news") or [])) if d else "")
            self.list.setHorizontalHeaderLabels(["序号", "当日新闻"])
        else:
            items = (d.get("items") if d else None) or []
            reds = sum(1 for it in items if it.get("red"))
            extra = " · 加红 %d 条" % reds if reds else ""
            self.caption.setText("共 %d 条%s · 按发布时间倒序 · 单击查看详情，双击打开原文"
                                 % (len(items), extra) if d else "")
            self.list.setHorizontalHeaderLabels(["时间", "快讯内容"])
        entries = self._entries()
        t = self.list
        t.setRowCount(0)
        t.setRowCount(len(entries))
        gray = QBrush(QColor("#6b7280"))
        red = QBrush(QColor(RED_COLOR))
        for i, (left, text, _u, is_red) in enumerate(entries):
            c0 = QTableWidgetItem(left)
            c0.setTextAlignment(Qt.AlignCenter)
            c0.setForeground(red if is_red else gray)
            t.setItem(i, 0, c0)
            c1 = QTableWidgetItem(text)
            if is_red:
                c1.setForeground(red)
            t.setItem(i, 1, c1)
        t.resizeRowsToContents()
        row = self.sel[self.source]
        if row is not None and row < len(entries):
            t.selectRow(row)
            self._show_detail(row)
        else:
            self._show_detail(-1)

    def _show_detail(self, row):
        """详情区展示第 row 条全文；row 越界时按有无数据给出占位提示。"""
        entries = self._entries()
        if row < 0 or row >= len(entries):
            self.sel[self.source] = None
            self.url = ""
            self.b_open.setVisible(False)
            self.detail.setHtml(_EMPTY_HTML if not entries else _DETAIL_HINT)
            return
        self.sel[self.source] = row
        left, text, url, is_red = entries[row]
        self.url = url
        if self.source == "60s":
            head = "%s · 第 %s 条" % (self.data[self.source].get("date"), left)
        else:
            head = "%s · 财联社电报%s" % (left or "—", "（加红）" if is_red else "")
        body_style = 'color:%s;' % RED_COLOR if is_red else ""
        self.detail.setHtml('<p style="color:#6b7280; margin:0 0 6px 0;">%s</p>'
                            '<p style="margin:0; line-height:1.6;%s">%s</p>'
                            % (html.escape(head), body_style, html.escape(text)))
        self.b_open.setVisible(bool(url))

    def _pick(self, row, _col):
        self._show_detail(row)

    def _dbl(self, row, _col):
        self._show_detail(row)
        self._open_selected()

    def _open_selected(self):
        if self.url:
            QDesktopServices.openUrl(QUrl(self.url))
