"""复盘助手 · 第二版。启动：python app.py"""
import calendar
import datetime as dt
import hashlib
import json
import os
import re
import sys

from PySide6.QtCore import QDate, QThread, Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QApplication, QDateEdit, QDialog, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QListWidget, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSplitter,
    QStackedWidget, QTableWidget, QTableWidgetItem, QTabWidget, QTextBrowser, QVBoxLayout, QWidget)

import data as D
import journal as J
import rules as R
import sentiment as S
import trades as T

RED, GREEN, GRAY, AMBER = QColor("#d0021b"), QColor("#1a9c4b"), QColor("#9aa1ad"), QColor("#d97706")
APP_NAME = "复盘助手"


def load_style():
    """加载全局样式表（style.qss）。"""
    path = os.path.join(D.base_dir(), "style.qss")
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


# ---------- 启动密码 ----------

def _password_path():
    return os.path.join(D.base_dir(), "data", "password.json")


def _hash(pw):
    return hashlib.sha256(("fupan::" + pw).encode("utf-8")).hexdigest()


def password_exists():
    return os.path.exists(_password_path())


def set_password(pw):
    os.makedirs(os.path.dirname(_password_path()), exist_ok=True)
    with open(_password_path(), "w", encoding="utf-8") as f:
        json.dump({"hash": _hash(pw)}, f)


def check_password(pw):
    try:
        with open(_password_path(), encoding="utf-8") as f:
            return json.load(f).get("hash") == _hash(pw)
    except (OSError, ValueError):
        return False


class PasswordDialog(QDialog):
    """启动密码：首次设置，之后验证。返回是否通过验证。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(APP_NAME + " · 启动密码")
        self.setModal(True)
        self.setFixedWidth(320)
        first = not password_exists()
        title = QLabel("首次使用，请设置启动密码" if first else "请输入启动密码")
        title.setObjectName("pageTitle")
        self.hint = QLabel("设置后每次启动都需输入。密码仅本地保存，忘记无法找回。"
                           if first else "")
        self.hint.setObjectName("muted")
        self.hint.setWordWrap(True)
        self.pw1 = QLineEdit()
        self.pw1.setEchoMode(QLineEdit.Password)
        self.pw1.setPlaceholderText("输入密码（至少 4 位）" if first else "输入密码")
        self.pw2 = QLineEdit()
        self.pw2.setEchoMode(QLineEdit.Password)
        self.pw2.setPlaceholderText("再次输入确认")
        self.ok = QPushButton("设置并进入" if first else "进入")
        self.ok.setObjectName("primary")
        self.ok.setDefault(True)
        self.cancel = QPushButton("退出")
        form = QFormLayout()
        form.addRow("密码", self.pw1)
        if first:
            form.addRow("确认密码", self.pw2)
        btns = QHBoxLayout()
        btns.addStretch()
        btns.addWidget(self.cancel)
        btns.addWidget(self.ok)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(12)
        lay.addWidget(title)
        if self.hint.text():
            lay.addWidget(self.hint)
        lay.addLayout(form)
        lay.addLayout(btns)
        self.ok.clicked.connect(self._try)
        self.cancel.clicked.connect(self.reject)
        self.pw1.returnPressed.connect(self._try)
        if first:
            self.pw2.returnPressed.connect(self._try)
        else:
            self.pw2.setVisible(False)
        self._first = first

    def _try(self):
        pw = self.pw1.text()
        if self._first:
            if len(pw) < 4:
                QMessageBox.warning(self, "提示", "密码至少 4 位")
                return
            if pw != self.pw2.text():
                QMessageBox.warning(self, "提示", "两次输入不一致，请重新输入")
                self.pw1.clear()
                self.pw2.clear()
                self.pw1.setFocus()
                return
            set_password(pw)
            self.accept()
        else:
            if check_password(pw):
                self.accept()
            else:
                QMessageBox.warning(self, "密码错误", "密码不正确，请重试")
                self.pw1.clear()
                self.pw1.setFocus()


def pct(x):
    return "%+.2f%%" % (x * 100)


def load_watch():
    p = os.path.join(D.base_dir(), "data", "watchlist.json")
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except OSError:
        return []


def save_watch(items):
    p = os.path.join(D.base_dir(), "data", "watchlist.json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)


class Worker(QThread):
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


def fetch_alerts(items, holidays, only_code=None, force_all=False):
    """刷新自选股异动。

    - force_all=True：全部强制重新拉取（忽略缓存）。
    - only_code 指定某只：只强制刷新该只，其余读缓存。
    - 其余情况：全部走缓存，当天已拉过则直接读缓存。
    """
    idx_cache, results = {}, []
    for it in items:
        code = it["code"]
        icode, _ = D.index_for(code)
        if icode not in idx_cache:
            idx_cache[icode] = D.kline(icode, D.market_of(icode), 90)
        force = force_all or (only_code is not None and code == only_code)
        rows = D.kline(code, D.market_of(code), 90, force=force)
        results.append(R.analyze(code, it["name"], rows, idx_cache[icode], holidays))
    return results


def mk_table(headers):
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
    for i in range(len(headers)):
        t.horizontalHeader().setSectionResizeMode(i, QHeaderView.Stretch)
    return t


def cell(text, color=None, align=Qt.AlignCenter):
    c = QTableWidgetItem(str(text))
    c.setTextAlignment(align | Qt.AlignVCenter)
    if color:
        c.setForeground(color)
    return c


def state_text(res):
    if res["triggered"]:
        return "已触发：" + "、".join(res["triggered"]), RED
    near = [x["label"] for x in res["rules"] if x["state"] == "接近"]
    return ("接近 " + " ".join(near) if near else "正常"), AMBER if near else GREEN


class AlertTab(QWidget):
    """异动触发线：自选股汇总 + 单只股票未来 10 个交易日触发价。"""

    def __init__(self):
        super().__init__()
        self.items = load_watch()
        self.results = []
        self.thread = None
        self._last_only = None
        self._last_force = False
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("输入 6 位代码后回车添加")
        self.edit.setFixedWidth(190)
        b_add, b_del, b_ref, b_one = (QPushButton("添加"), QPushButton("移除选中"),
                                      QPushButton("刷新行情"), QPushButton("更新选中"))
        b_ref.setObjectName("primary")
        b_one.setToolTip("只重新拉取当前选中股票的行情，其余读缓存")
        bar = QHBoxLayout()
        bar.setSpacing(8)
        for w in (QLabel("自选股"), self.edit, b_add, b_del, b_one):
            bar.addWidget(w)
        bar.addStretch()
        bar.addWidget(b_ref)
        self.status = QLabel("添加代码后点“刷新行情”。行情为前复权，已处理除权除息。")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        self.summary = mk_table(["代码", "名称", "现价", "今日偏离", "3日累计", "10日累计", "30日累计",
                                 "近10日异动", "换手率", "状态"])
        # 让内容多的列自适应加宽，短列保持紧凑；用户仍可拖动表头手动调整
        header = self.summary.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.Interactive)
        widths = {0: 72, 1: 80, 2: 68, 3: 88, 4: 96, 5: 96, 6: 96, 7: 150, 8: 150, 9: 120}
        for col, w in widths.items():
            self.summary.setColumnWidth(col, w)
        header.setSectionResizeMode(7, QHeaderView.Stretch)
        header.setSectionResizeMode(8, QHeaderView.Stretch)
        self.detail = mk_table(["规则", "当前累计"] + ["T+%d" % i for i in range(1, 11)])
        self.detail.setMinimumHeight(170)
        split = QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(self.summary)
        split.addWidget(self.detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)
        lay.addLayout(bar)
        lay.addWidget(self.status)
        lay.addWidget(split, 1)
        self.edit.returnPressed.connect(self.add)
        b_add.clicked.connect(self.add)
        b_del.clicked.connect(self.remove)
        b_ref.clicked.connect(self.refresh_force)
        b_one.clicked.connect(self.refresh_one)
        self.summary.setContextMenuPolicy(Qt.CustomContextMenu)
        self.summary.customContextMenuRequested.connect(self.context_menu)
        self.summary.selectionModel().currentRowChanged.connect(lambda i: self.show_detail(i.row()))
        self.paint_summary()

    def add(self):
        code = self.edit.text().strip()
        if not (len(code) == 6 and code.isdigit()):
            QMessageBox.warning(self, "提示", "请输入 6 位股票代码")
            return
        if any(i["code"] == code for i in self.items):
            return
        try:
            name = D.stock_name(code)
        except Exception as e:  # noqa
            QMessageBox.warning(self, "添加失败", str(e))
            return
        self.items.append({"code": code, "name": name})
        save_watch(self.items)
        self.edit.clear()
        self.refresh(only_code=code)

    def remove(self):
        r = self.summary.currentRow()
        if 0 <= r < len(self.items):
            self.items.pop(r)
            save_watch(self.items)
            self.results = []
            self.paint_summary()

    def refresh(self, only_code=None, force_all=False):
        if not self.items or self.thread:
            return
        self._last_only = only_code
        self._last_force = force_all
        if only_code:
            self.status.setText("正在更新 %s …" % only_code)
        elif force_all:
            self.status.setText("正在强制刷新全部…")
        else:
            self.status.setText("正在加载（已缓存则直接读取）…")
        self.thread = Worker(lambda: fetch_alerts(self.items, D.load_holidays(), only_code, force_all))
        self.thread.done.connect(self.on_done)
        self.thread.fail.connect(self.on_fail)
        self.thread.start()

    def refresh_force(self):
        self.refresh(force_all=True)

    def refresh_one(self):
        r = self.summary.currentRow()
        if 0 <= r < len(self.items):
            self.refresh(self.items[r]["code"])

    def context_menu(self, pos):
        idx = self.summary.indexAt(pos)
        if not idx.isValid():
            return
        row = idx.row()
        menu = QMenu(self)
        act_update = menu.addAction("更新这只股票")
        act_update.triggered.connect(lambda: self._update_row(row))
        menu.exec(self.summary.viewport().mapToGlobal(pos))

    def _update_row(self, row):
        if 0 <= row < len(self.items):
            self.summary.selectRow(row)
            self.refresh(self.items[row]["code"])

    def on_fail(self, msg):
        self.status.setText("刷新失败：%s" % msg)
        self.thread = None

    def on_done(self, results):
        self.results = results
        self.thread = None
        day = results[0]["day"] if results else "-"
        if getattr(self, "_last_only", None):
            name = next((r["name"] for r in results if r["code"] == self._last_only), self._last_only)
            self.status.setText("已更新 %s，其余自选股使用缓存。行情截至 %s。" % (name, day))
        elif getattr(self, "_last_force", False):
            self.status.setText("已强制刷新 %d 只，行情截至 %s。触发价假设期间指数与个股平盘、最后一天补足缺口；灰色表示连续涨停也难达到。"
                                % (len(results), day))
        else:
            self.status.setText("已加载 %d 只（当天已拉过的直接读缓存），行情截至 %s。" % (len(results), day))
        self._last_only = None
        self._last_force = False
        self.paint_summary()
        if results:
            self.summary.selectRow(0)

    def paint_summary(self):
        self.summary.setRowCount(0)
        for it in self.items:
            res = next((r for r in self.results if r["code"] == it["code"]), None)
            r = self.summary.rowCount()
            self.summary.insertRow(r)
            self.summary.setItem(r, 0, cell(it["code"]))
            self.summary.setItem(r, 1, cell(it["name"], align=Qt.AlignLeft | Qt.AlignVCenter))
            if not res:
                for c in range(2, 10):
                    self.summary.setItem(r, c, cell("—", GRAY))
                continue
            dev = res["today_dev"]
            self.summary.setItem(r, 2, cell("%.2f" % res["price"]))
            self.summary.setItem(r, 3, cell(pct(dev), RED if dev >= 0 else GREEN))
            for i, rule in enumerate(res["rules"]):
                cur = rule["cur"]
                self.summary.setItem(r, 4 + i, cell("%s / %d%%" % (pct(cur), rule["th"] * 100), RED if cur >= 0 else GREEN))
            abn = res["abn"]
            self.summary.setItem(r, 7, cell("向上 %d / 向下 %d（需 %d）" % (abn["up"], abn["down"], abn["need"])))
            to = res["turnover"]
            ratio = "%.0f倍" % to["ratio"] if to["ratio"] < 1e6 else "极高"
            self.summary.setItem(r, 8, cell("%s，3日累计 %.0f%%" % (ratio, to["sum3"]),
                                           RED if to["flag"] else None))
            state, color = state_text(res)
            self.summary.setItem(r, 9, cell(state, color, Qt.AlignLeft | Qt.AlignVCenter))

    def show_detail(self, row):
        self.detail.setRowCount(0)
        if not (0 <= row < len(self.results)):
            return
        res = self.results[row]
        for i, (rule, line) in enumerate(zip(res["rules"], res["grid"])):
            self.detail.insertRow(i)
            self.detail.setItem(i, 0, cell("%s %s" % (rule["label"], rule["kind"])))
            self.detail.setItem(i, 1, cell(pct(rule["cur"])))
            for k, c in enumerate(line):
                if c["need"] <= 0:
                    self.detail.setItem(i, 2 + k, cell("已满足", GRAY))
                    continue
                item = cell("%.2f\n%s" % (c["price"], pct(c["need"])), None if c["reach"] else GRAY)
                item.setToolTip("T+%d %s" % (k + 1, D.fmt_day(res["days"][k])))
                self.detail.setItem(i, 2 + k, item)
        self.detail.resizeRowsToContents()


def _md_inline(text):
    """处理行内：**加粗**、*斜体*。先转义 HTML。"""
    import html as _html
    text = _html.escape(text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<i>\1</i>", text)
    return text


def md_to_html(md):
    """轻量 Markdown → HTML，支持标题、列表、表格、图片、加粗、段落。"""
    lines = md.splitlines()
    out = []
    i = 0
    in_list = False
    in_para = []
    table = None  # 当前表格的列对齐 / 是否已输出表头

    def flush_para():
        nonlocal in_para
        if in_para:
            out.append("<p>" + " ".join(in_para) + "</p>")
            in_para = []

    def close_list():
        nonlocal in_list
        if in_list:
            out.append("</ul>")
            in_list = False

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        # 空行
        if not stripped:
            flush_para()
            close_list()
            i += 1
            continue

        # 图片 ![](images/x.png)
        m = re.match(r"^!\[.*?\]\((.+?)\)$", stripped)
        if m:
            flush_para()
            close_list()
            out.append('<img src="%s" style="max-width:100%%;border-radius:4px;">' % _md_inline(m.group(1)))
            i += 1
            continue

        # 标题
        m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if m:
            flush_para()
            close_list()
            level = len(m.group(1))
            out.append("<h%d>%s</h%d>" % (level, _md_inline(m.group(2)), level))
            i += 1
            continue

        # 无序列表
        if stripped.startswith("- "):
            flush_para()
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append("<li>" + _md_inline(stripped[2:]) + "</li>")
            i += 1
            continue

        # 表格：当前行含 |，且下一行是 |---| 分隔行
        if "|" in stripped and i + 1 < len(lines) and re.match(r"^\s*\|?[\s:|-]+\|[\s:|-]*$", lines[i + 1]):
            flush_para()
            close_list()
            header = [c.strip() for c in stripped.strip("|").split("|")]
            out.append("<table><thead><tr>" + "".join("<th>%s</th>" % _md_inline(c) for c in header) + "</tr></thead><tbody>")
            i += 2  # 跳过分隔行
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                out.append("<tr>" + "".join("<td>%s</td>" % _md_inline(c) for c in cells) + "</tr>")
                i += 1
            out.append("</tbody></table>")
            continue

        # 普通段落
        in_para.append(_md_inline(stripped))
        i += 1

    flush_para()
    close_list()
    return "\n".join(out)


CSS_PREVIEW = """
body { font-family: "Microsoft YaHei UI","Microsoft YaHei",sans-serif; font-size: 14px; line-height: 1.7;
       color: #1f2329; margin: 16px; }
h1 { font-size: 22px; border-bottom: 1px solid #e6e8ec; padding-bottom: 8px; margin: 18px 0 12px; }
h2 { font-size: 18px; margin: 16px 0 10px; }
h3 { font-size: 16px; margin: 14px 0 8px; }
p { margin: 8px 0; }
ul { margin: 8px 0; padding-left: 22px; }
li { margin: 3px 0; }
table { border-collapse: collapse; margin: 10px 0; width: 100%; }
th, td { border: 1px solid #e6e8ec; padding: 6px 10px; text-align: left; }
th { background: #f7f8fa; font-weight: 600; }
tr:nth-child(even) td { background: #fafbfc; }
img { max-width: 100%; border-radius: 4px; }
b { font-weight: 600; }
"""


class MdEditor(QPlainTextEdit):
    """Markdown 编辑器，支持直接粘贴截图（存为图片文件并插入链接）。"""

    def insertFromMimeData(self, source):
        if source.hasImage():
            name = dt.datetime.now().strftime("%Y%m%d-%H%M%S") + ".png"
            path = os.path.join(J.images_dir(), name)
            if source.imageData().save(path, "PNG"):
                self.insertPlainText("\n![](images/%s)\n" % name)
                return
        super().insertFromMimeData(source)


class NoteTab(QWidget):
    def __init__(self, get_results, get_trades, get_market):
        super().__init__()
        self.get_results, self.get_trades, self.get_market = get_results, get_trades, get_market
        self.current = None
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索笔记…")
        self.files = QListWidget()
        self.files.setFixedWidth(180)
        # 「生成复盘」合并为下拉菜单（周 / 月）
        b_review = QPushButton("生成复盘")
        self.review_menu = QMenu(self)
        self.review_menu.addAction("生成本周复盘", lambda: self.make_review("周"))
        self.review_menu.addAction("生成本月复盘", lambda: self.make_review("月"))
        b_review.setMenu(self.review_menu)
        b_del_note = QPushButton("删除")
        b_del_note.setObjectName("danger")
        b_open = QPushButton("打开文件夹")
        self.date = QDateEdit(QDate.currentDate())
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("yyyy-MM-dd")
        self.date.setFixedWidth(118)
        b_new, b_save = QPushButton("新建当日笔记"), QPushButton("保存")
        b_new.setObjectName("primary")
        self.hint = QLabel("")
        self.hint.setObjectName("muted")
        self.editor = MdEditor()
        self.editor.setFont(QFont("Consolas", 11))
        self.preview = QTextBrowser()
        self.preview.setOpenExternalLinks(True)
        # 编辑 / 预览 切换（同一位置只显示一种）
        self.toggle = QPushButton("预览")
        self.toggle.setCheckable(True)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.editor)   # index 0：编辑
        self.stack.addWidget(self.preview)  # index 1：预览
        top = QHBoxLayout()
        top.setSpacing(6)
        top.addWidget(self.search, 1)
        left = QVBoxLayout()
        left.setSpacing(8)
        left.addLayout(top)
        left.addWidget(b_review)
        left.addWidget(self.files, 1)
        left.addWidget(b_open)
        left.addWidget(b_del_note)
        right = QHBoxLayout()
        right.setSpacing(8)
        for w in (QLabel("日期"), self.date, b_new, b_save):
            right.addWidget(w)
        right.addWidget(self.toggle)
        right.addStretch()
        right.addWidget(self.hint)
        editor_box = QVBoxLayout()
        editor_box.setSpacing(8)
        editor_box.addLayout(right)
        editor_box.addWidget(self.stack, 1)
        holder = QWidget()
        holder.setLayout(editor_box)
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        left_w = QWidget()
        left_w.setLayout(left)
        split.addWidget(left_w)
        split.addWidget(holder)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.addWidget(split, 1)
        self.search.textChanged.connect(lambda _: self.paint_list())
        self.files.currentRowChanged.connect(self.open_row)
        self.date.dateChanged.connect(self.open_day)
        b_new.clicked.connect(self.new_note)
        b_save.clicked.connect(self.save)
        b_open.clicked.connect(lambda: os.startfile(J.notes_dir()))
        b_del_note.clicked.connect(self.delete_note)
        self.files.setContextMenuPolicy(Qt.CustomContextMenu)
        self.files.customContextMenuRequested.connect(self.note_context_menu)
        self.editor.textChanged.connect(self.update_preview)
        self.toggle.clicked.connect(self.toggle_mode)
        self.paint_list()

    def paint_list(self):
        self.files.blockSignals(True)
        self.files.clear()
        for path, snippet in J.search(self.search.text()):
            # 只显示文件名，内容片段放到 tooltip，避免列表项过长
            name = os.path.basename(path)[:-3]
            self.files.addItem(name)
            item = self.files.item(self.files.count() - 1)
            item.setData(Qt.UserRole, path)
            item.setToolTip(snippet if self.search.text().strip() else path)
        self.files.blockSignals(False)

    def open_row(self, row):
        if 0 <= row < self.files.count():
            self.load(self.files.item(row).data(Qt.UserRole))

    def load(self, path):
        self.current = path
        self.editor.setPlainText(J.read(path))
        self.hint.setText("")
        self.update_preview()

    def update_preview(self):
        html = md_to_html(self.editor.toPlainText())
        # 把相对图片路径换成绝对路径，预览才能显示
        html = html.replace('src="images/', 'src="%s' % J.images_dir().replace("\\", "/") + "/")
        self.preview.setHtml("<style>%s</style><body>%s</body>" % (CSS_PREVIEW, html))

    def toggle_mode(self, checked):
        if checked:
            self.update_preview()
            self.stack.setCurrentIndex(1)
            self.toggle.setText("编辑")
        else:
            self.stack.setCurrentIndex(0)
            self.toggle.setText("预览")
        self.editor.setFocus()

    def open_day(self, day):
        self.date.blockSignals(True)
        self.date.setDate(QDate.fromString(day, "yyyy-MM-dd"))
        self.date.blockSignals(False)
        self.load(J.note_path(day))

    def save(self):
        path = self.current or J.note_path(self.date.date().toString("yyyy-MM-dd"))
        J.write(path, self.editor.toPlainText())
        self.current = path
        self.hint.setText("已保存 %s" % os.path.basename(path))
        self.paint_list()

    def note_context_menu(self, pos):
        item = self.files.itemAt(pos)
        if not item:
            return
        menu = QMenu(self)
        act_del = menu.addAction("删除笔记")
        act_del.triggered.connect(lambda: self.delete_note(item.data(Qt.UserRole)))
        menu.exec(self.files.viewport().mapToGlobal(pos))

    def delete_note(self, path=None):
        path = path or (self.files.currentItem().data(Qt.UserRole) if self.files.currentItem() else None)
        if not path:
            QMessageBox.warning(self, "提示", "请先在左侧选择要删除的笔记")
            return
        name = os.path.basename(path)
        if QMessageBox.question(self, "删除笔记", "确定删除「%s」吗？此操作不可恢复。" % name) != QMessageBox.Yes:
            return
        if J.delete(path):
            if self.current == path:
                self.current = None
                self.editor.clear()
            self.hint.setText("已删除 %s" % name)
            self.paint_list()
        else:
            QMessageBox.warning(self, "删除失败", "无法删除 %s" % name)

    def make_review(self, kind):
        path, n = J.period_review(kind)
        self.paint_list()
        self.load(path)
        self.hint.setText("已汇总 %d 天的每日笔记" % n)

    def new_note(self):
        day = self.date.date().toString("yyyy-MM-dd")
        if J.load(day).strip() and QMessageBox.question(self, "覆盖", "当天已有笔记，覆盖吗？") != QMessageBox.Yes:
            return
        watch = ["| 代码 | 名称 | 现价 | 3日累计 | 10日累计 | 30日累计 | 换手率 | 状态 |", "|---|---|---|---|---|---|---|---|"]
        for res in self.get_results():
            state, _ = state_text(res)
            to = res["turnover"]
            watch.append("| %s | %s | %.2f | %s | %s | %s | %s | %s |" % (
                res["code"], res["name"], res["price"], pct(res["rules"][0]["cur"]), pct(res["rules"][1]["cur"]),
                pct(res["rules"][2]["cur"]), "%.0f倍" % to["ratio"] if to["ratio"] < 1e6 else "极高", state))
        lines = ["- %s %s %s %s股 @%.2f" % (t[1], t[2], t[3], t[4], t[6]) for t in self.get_trades() if t[1] == day]
        m = self.get_market(day)
        market = "- 市场数据：%s\n" % S.summary(m) if m else ""
        self.editor.setPlainText(J.template(day, market, "\n".join(watch), "\n".join(lines)))
        self.current = J.note_path(day)
        self.hint.setText("已生成模板，保存后写入 notes 文件夹")


class MarketTab(QWidget):
    """市场情绪：月历 + 当日涨停池。"""

    HEAD = ["一", "二", "三", "四", "五", "六", "日"]

    def __init__(self, open_note):
        super().__init__()
        self.open_note = open_note
        self.thread = None
        today = dt.date.today()
        self.y, self.m = today.year, today.month
        self.month_label = QLabel()
        self.month_label.setObjectName("pageTitle")
        b_prev, b_next, b_ref = QPushButton("上月"), QPushButton("下月"), QPushButton("刷新今日数据")
        b_ref.setObjectName("primary")
        self.status = QLabel("每个交易日收盘后点一次“刷新今日数据”，当天的数据才会存下来。")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        self.cal = QTableWidget(6, 7)
        self.cal.setObjectName("cal")
        self.cal.setHorizontalHeaderLabels(self.HEAD)
        self.cal.verticalHeader().setVisible(False)
        self.cal.setEditTriggers(QTableWidget.NoEditTriggers)
        self.cal.setSelectionMode(QTableWidget.SingleSelection)
        self.cal.setSelectionBehavior(QTableWidget.SelectItems)
        self.cal.setShowGrid(False)
        self.cal.horizontalHeader().setHighlightSections(False)
        for i in range(7):
            self.cal.horizontalHeader().setSectionResizeMode(i, QHeaderView.Stretch)
        for i in range(6):
            self.cal.setRowHeight(i, 62)
        self.day_label = QLabel("点击月历中的日期查看明细")
        self.day_label.setObjectName("pageTitle")
        self.day_summary = QLabel("")
        self.day_summary.setWordWrap(True)
        self.day_summary.setStyleSheet("color:#374151;")
        self.pool = mk_table(["代码", "名称", "连板数", "首次封板", "炸板次数", "行业"])
        b_note = QPushButton("打开当日笔记")
        b_note.setObjectName("primary")
        right = QVBoxLayout()
        right.setSpacing(8)
        right.addWidget(self.day_label)
        right.addWidget(self.day_summary)
        right.addWidget(self.pool, 1)
        right.addWidget(b_note)
        right_w = QWidget()
        right_w.setLayout(right)
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(self.cal)
        split.addWidget(right_w)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 4)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(b_prev)
        bar.addWidget(self.month_label)
        bar.addWidget(b_next)
        bar.addSpacing(16)
        bar.addWidget(b_ref)
        bar.addStretch()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)
        lay.addLayout(bar)
        lay.addWidget(self.status)
        lay.addWidget(split, 1)
        b_prev.clicked.connect(lambda: self.shift(-1))
        b_next.clicked.connect(lambda: self.shift(1))
        b_ref.clicked.connect(self.refresh)
        self.cal.cellClicked.connect(self.pick)
        b_note.clicked.connect(self.note)
        self.selected = None
        self.paint()

    def shift(self, d):
        self.y, self.m = (self.y + (self.m - 1 + d) // 12, (self.m - 1 + d) % 12 + 1)
        self.paint()

    def refresh(self):
        if self.thread:
            return
        self.status.setText("正在获取市场数据…")
        self.thread = Worker(S.fetch)
        self.thread.done.connect(self.on_done)
        self.thread.fail.connect(self.on_fail)
        self.thread.start()

    def on_fail(self, msg):
        self.status.setText("获取失败：%s" % msg)
        self.thread = None

    def on_done(self, day):
        self.thread = None
        self.y, self.m = int(day[:4]), int(day[5:7])
        self.status.setText("已记录 %s 的市场数据。之后每天收盘后点一次“刷新今日数据”即可。" % day)
        self.selected = day
        self.paint()
        self.show_day(day)

    def paint(self):
        self.month_label.setText("%d 年 %d 月" % (self.y, self.m))
        data = S.days_in(self.y, self.m)
        first = dt.date(self.y, self.m, 1)
        start = first.weekday()
        count = calendar.monthrange(self.y, self.m)[1]
        for i in range(42):
            n = i - start + 1
            if n < 1 or n > count:
                self.cal.setItem(i // 7, i % 7, cell(""))
                continue
            r = data.get(n)
            text = "%d" % n
            if r:
                text = "%d\n涨停 %d · 炸板 %d · 跌停 %d\n最高 %d 板" % (n, r["zt"], r["zb"], r["dt"], r["max_lbc"])
            item = cell(text, None if r else GRAY)
            if r:
                item.setToolTip(S.summary(r))
            self.cal.setItem(i // 7, i % 7, item)
        if self.selected:
            self._select_cell(self.selected)

    def pick(self, row, col):
        n = row * 7 + col - dt.date(self.y, self.m, 1).weekday() + 1
        if 1 <= n <= 31:
            self.show_day("%04d-%02d-%02d" % (self.y, self.m, n))

    def _select_cell(self, day):
        """把月历里 day 对应的格子设为选中高亮。"""
        self.cal.clearSelection()
        try:
            d = dt.date.fromisoformat(day)
        except ValueError:
            return
        if d.year != self.y or d.month != self.m:
            return
        start = dt.date(self.y, self.m, 1).weekday()
        idx = start + d.day - 1
        row, col = idx // 7, idx % 7
        self.cal.setCurrentCell(row, col)

    def show_day(self, day):
        self.selected = day
        self._select_cell(day)
        r = S.get(day)
        if not r:
            self.day_label.setText("%s：没有记录" % day)
            self.day_summary.setText("")
            self.pool.setRowCount(0)
            return
        self.day_label.setText("%s %s" % (day, D.fmt_day(day)))
        self.day_summary.setText(S.summary(r))
        self.pool.setRowCount(0)
        for p in sorted(r["pool"], key=lambda x: -x["lbc"]):
            i = self.pool.rowCount()
            self.pool.insertRow(i)
            for j, v in enumerate([p["c"], p["n"], p["lbc"], S.fmt_time(p["fbt"]), p["zbc"], p["hybk"]]):
                self.pool.setItem(i, j, cell(v))

    def note(self):
        if self.selected:
            self.open_note(self.selected)


class TradeTab(QWidget):
    def __init__(self):
        super().__init__()
        b_imp, b_clear = QPushButton("导入交割单"), QPushButton("清空")
        b_imp.setObjectName("primary")
        b_clear.setObjectName("danger")
        self.stat = QLabel("")
        self.stat.setObjectName("statBar")
        self.stat.setWordWrap(True)
        self.table = mk_table(["日期", "代码", "名称", "方向", "数量", "价格", "金额", "费用"])
        self.rounds = mk_table(["卖出日期", "代码", "名称", "数量", "盈亏"])
        split = QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(self.table)
        split.addWidget(self.rounds)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(b_imp)
        bar.addWidget(b_clear)
        bar.addSpacing(12)
        bar.addWidget(QLabel("支持券商导出的 CSV / 文本交割单"))
        bar.addStretch()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)
        lay.addLayout(bar)
        lay.addWidget(self.stat)
        lay.addWidget(split, 1)
        b_imp.clicked.connect(self.import_file)
        b_clear.clicked.connect(self.clear)
        self.reload()

    def import_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择交割单", "", "交割单 (*.csv *.txt)")
        if not path:
            return
        try:
            n, err = T.import_file(path)
        except Exception as e:  # noqa
            QMessageBox.warning(self, "导入失败", str(e))
            return
        if err:
            QMessageBox.warning(self, "导入失败", err)
            return
        self.reload()
        QMessageBox.information(self, "导入完成", "共导入 %d 笔" % n)

    def clear(self):
        if QMessageBox.question(self, "清空", "确定删除全部交易记录？") == QMessageBox.Yes:
            T.delete_all()
            self.reload()

    def reload(self):
        trades = T.all_trades()
        s = T.stats(trades)
        self.table.setRowCount(0)
        for i, t in enumerate(trades):
            self.table.insertRow(i)
            vals = [t[1], t[2], t[3], t[4], "%g" % t[5], "%.3f" % t[6], "%.2f" % t[7], "%.2f" % (t[8] or 0)]
            for j, v in enumerate(vals):
                self.table.setItem(i, j, cell(v))
        self.rounds.setRowCount(0)
        for i, (t, pnl) in enumerate(s["rounds"]):
            self.rounds.insertRow(i)
            vals = [t[1], t[2], t[3], "%g" % t[5], "%.2f" % pnl]
            for j, v in enumerate(vals):
                self.rounds.setItem(i, j, cell(v, RED if (j == 4 and pnl > 0) else GREEN if j == 4 else None))
        ratio = "%.2f" % s["ratio"] if s["ratio"] != float("inf") else "—"
        self.stat.setText(
            "共 %d 笔 ｜ 配对平仓 %d 笔 ｜ 胜率 %.0f%% ｜ 平均盈利 %.0f ｜ 平均亏损 %.0f ｜ 盈亏比 %s ｜ 已实现盈亏 %.0f ｜ 费用 %.0f"
            % (s["n"], s["closed"], s["win_rate"] * 100, s["avg_win"], s["avg_loss"], ratio, s["pnl"], s["fee"]))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1280, 820)
        self.setMinimumSize(960, 640)
        self.alert = AlertTab()
        self.market = MarketTab(self.open_note)
        self.notes = NoteTab(lambda: self.alert.results, T.all_trades, S.get)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        for w, t in ((self.alert, "异动触发线"), (self.market, "市场情绪"), (self.notes, "每日笔记"), (TradeTab(), "交易记录")):
            self.tabs.addTab(w, t)
        holder = QWidget()
        hlay = QVBoxLayout(holder)
        hlay.setContentsMargins(8, 8, 8, 8)
        hlay.addWidget(self.tabs)
        self.setCentralWidget(holder)

    def open_note(self, day):
        self.notes.open_day(day)
        self.tabs.setCurrentWidget(self.notes)

    def closeEvent(self, e):
        for t in (self.alert.thread, self.market.thread):
            if t:
                t.wait(3000)
        super().closeEvent(e)


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(load_style())
    dlg = PasswordDialog()
    if dlg.exec() != QDialog.Accepted:
        sys.exit(0)
    win = MainWindow()
    win.show()
    win.alert.refresh()
    win.market.refresh()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
