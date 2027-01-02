"""复盘助手 · 第二版。启动：python app.py"""
import calendar
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import shutil
import sys

from PySide6.QtCore import QDate, QDir, QEvent, QFileInfo, QModelIndex, QPoint, QRect, QRectF, QSize, QSortFilterProxyModel, QThread, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QCursor, QDesktopServices, QFont, QFontMetrics, QIcon, QImageReader, QPalette, QTextCursor
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDateEdit, QDialog, QDoubleSpinBox, QFileDialog, QFileSystemModel,
    QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMainWindow, QMenu,
    QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QSplitter,
    QStackedWidget, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableWidget, QTableWidgetItem,
    QTabWidget, QTextBrowser, QTreeView, QVBoxLayout, QWidget)
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtGui import QPixmap

import data as D
import ai as AI
import files as F
import journal as J
import license as LC
import news as N
import rules as R
import seats as SE
import sentiment as S
import settings as ST
import trades as T

RED, GREEN, GRAY, AMBER = QColor("#d0021b"), QColor("#1a9c4b"), QColor("#9aa1ad"), QColor("#d97706")
APP_NAME = "复盘助手"


def _res_path(name):
    """随程序分发的资源文件（style.qss / app.ico）的路径，找不到返回 None。

    先找程序目录下的（打包后仍可放在 exe 旁自行修改），没有再用打包时内置的那份
    （PyInstaller 解包目录 sys._MEIPASS），只拷一个 exe 到别的电脑也齐全。
    """
    for d in (D.base_dir(), getattr(sys, "_MEIPASS", None)):
        if d:
            path = os.path.join(d, name)
            if os.path.isfile(path):
                return path
    return None


def load_style():
    """加载全局样式表（style.qss）。"""
    path = _res_path("style.qss")
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


# ---------- 启动密码 ----------

_PBKDF_ROUNDS = 200000


def _password_path():
    return os.path.join(D.base_dir(), "data", "password.json")


def _digest(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, _PBKDF_ROUNDS).hex()


def password_exists():
    return os.path.exists(_password_path())


def set_password(pw):
    """保存启动密码（随机盐 + PBKDF2，文件里不存明文）。"""
    salt = os.urandom(16)
    os.makedirs(os.path.dirname(_password_path()), exist_ok=True)
    with open(_password_path(), "w", encoding="utf-8") as f:
        json.dump({"salt": salt.hex(), "hash": _digest(pw, salt)}, f)


def clear_password():
    """关闭启动密码：删除密码文件。"""
    try:
        os.remove(_password_path())
    except OSError:
        pass


def check_password(pw):
    try:
        with open(_password_path(), encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return False
    if saved.get("salt"):
        digest = bytes.fromhex(saved["hash"])
        return hmac.compare_digest(bytes.fromhex(_digest(pw, bytes.fromhex(saved["salt"]))), digest)
    # 旧版格式（固定盐 SHA256）：验证通过后自动升级为加盐格式，用户无需重新设置
    legacy = hashlib.sha256(("fupan::" + pw).encode("utf-8")).hexdigest()
    if hmac.compare_digest(saved.get("hash", ""), legacy):
        set_password(pw)
        return True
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


class LicenseDialog(QDialog):
    """在线激活：输入授权码连发卡服务验证，通过后才能进入主窗口。

    验证走 Worker(QThread)，避免 15s 网络超时卡死 UI；验证期间禁止关闭对话框，
    防止线程还在跑对话框就销毁。失败展示服务端中文文案（卡不存在/停用/到期/
    设备上限/卡密与当前软件不匹配）。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(APP_NAME + " · 软件授权")
        self.setModal(True)
        self.setFixedWidth(380)
        self.thread = None
        title = QLabel("请输入授权码激活")
        title.setObjectName("pageTitle")
        hint = QLabel("授权码由售卡方提供（FP- 开头）。激活绑定本机设备，"
                      "同一授权码可按购卡时约定的设备名额在多台电脑使用；"
                      "换机前请在「设置 → 在线授权」注销本设备以释放名额。")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        self.key = QLineEdit()
        self.key.setPlaceholderText("FP-XXXXX-XXXXX-XXXXX-XXXXX")
        self.ok = QPushButton("激活")
        self.ok.setObjectName("primary")
        self.ok.setDefault(True)
        self.cancel = QPushButton("退出")
        form = QFormLayout()
        form.addRow("授权码", self.key)
        btns = QHBoxLayout()
        btns.addStretch()
        btns.addWidget(self.cancel)
        btns.addWidget(self.ok)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(12)
        lay.addWidget(title)
        lay.addWidget(hint)
        lay.addLayout(form)
        lay.addLayout(btns)
        self.ok.clicked.connect(self._try)
        self.cancel.clicked.connect(self.reject)
        self.key.returnPressed.connect(self._try)

    def reject(self):
        # 验证请求在途时拒绝关闭（网络超时 15s 兜底，窗口不会卡死）
        if self.thread and self.thread.isRunning():
            return
        super().reject()

    def _try(self):
        key = self.key.text().strip()
        if not key:
            QMessageBox.warning(self, "提示", "请输入授权码")
            return
        self.ok.setEnabled(False)
        self.ok.setText("验证中…")
        self.cancel.setEnabled(False)
        self.thread = Worker(lambda: LC.activate(key))
        self.thread.done.connect(lambda _st: self.accept())
        self.thread.fail.connect(self._fail)
        self.thread.start()

    def _fail(self, err):
        self.ok.setEnabled(True)
        self.ok.setText("激活")
        self.cancel.setEnabled(True)
        QMessageBox.warning(self, "激活失败", err)
        self.key.selectAll()
        self.key.setFocus()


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


def cell(text, color=None, align=Qt.AlignCenter, tip=None):
    c = QTableWidgetItem(str(text))
    c.setTextAlignment(align | Qt.AlignVCenter)
    if color:
        c.setForeground(color)
    if tip is not None:
        c.setToolTip(str(tip))
    return c


class RuleLineDelegate(QStyledItemDelegate):
    """明细表「触发规则」单元格：按行着色（最早触发的那档规则标红）。

    单元格文本仍是完整的多行纯文本（复制 / 悬停提示不变），
    逐行颜色经 item.setData(RULE_ROLE, [(文本, 颜色或 None), ...]) 传入。
    """

    RULE_ROLE = Qt.UserRole + 1

    def paint(self, painter, option, index):
        lines = index.data(self.RULE_ROLE)
        if not isinstance(lines, list) or not lines:
            return super().paint(painter, option, index)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
        painter.save()
        painter.setFont(opt.font)
        fm = painter.fontMetrics()
        line_h = fm.height() + 8  # 行距略加，避免两行价格挤在一起
        selected = bool(opt.state & QStyle.State_Selected)
        default_color = opt.palette.color(QPalette.HighlightedText if selected else QPalette.Text)
        rect = opt.rect
        y = rect.top() + (rect.height() - line_h * len(lines)) / 2.0
        for text, color in lines:
            painter.setPen(color or default_color)
            painter.drawText(QRectF(rect.left(), y, rect.width(), line_h), Qt.AlignCenter, text)
            y += line_h
        painter.restore()

    def sizeHint(self, option, index):
        """按逐行文本固定为「行数 × 行高 + 内边距」，行高留足留白，避免拥挤与换行撑高。"""
        lines = index.data(self.RULE_ROLE)
        if not isinstance(lines, list) or not lines:
            return super().sizeHint(option, index)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        fm = QFontMetrics(opt.font)
        line_h = fm.height() + 8
        return QSize(max(fm.horizontalAdvance(t) for t, _ in lines) + 10,
                     line_h * len(lines) + 10)


def _wan(v):
    """金额（元）显示为万元，保留 1 位小数。"""
    return "%.1f" % (v / 1e4)


def state_text(res):
    if res["triggered"]:
        return "已触发：" + "、".join(res["triggered"]), RED
    near = [x["label"] for x in res["rules"] if x["state"] == "接近"]
    hist_n = sum(len(h["events"]) for h in res.get("histories") or [])
    if near:
        txt = "接近 " + " ".join(near)
        if hist_n:
            txt += "（曾触发 %d 次，已重算）" % hist_n
        return txt, AMBER
    if hist_n:
        return "曾触发 %d 次（已重算）" % hist_n, GRAY
    return "正常", GREEN


RULE_HELP_HTML = """
<div style="font-family:'Microsoft YaHei','PingFang SC',sans-serif; color:#1f2329; font-size:13px;">
<p style="color:#6b7280; margin:0 0 10px 0;">按沪深交易所异常波动 / 严重异常波动标准整理，用于盯盘时估算自选股距离各档触发线的位置。</p>

<p style="margin:8px 0 2px 0;"><b>1. 偏离值累计的口径（交易所现行区间法）</b></p>
<p style="margin:0 0 8px 0;">偏离值累计 = 个股区间涨跌幅 − 对应分类指数区间涨跌幅，即（期末收盘价÷期初前收盘价 − 1）−（指数期末÷指数期初 − 1）。<br>
期初为窗口首日的前一交易日收盘；区间法是复利口径，连续 7 个涨停累计约 +95%，而非逐日相加的 +70%。<br>
对应指数按板块取：沪市主板—上证A股指数，深市主板—深证A指，创业板—创业板综，科创板—科创50。</p>

<p style="margin:8px 0 2px 0;"><b>2. 三档规则与阈值</b></p>
<table border="1" cellspacing="0" cellpadding="5" style="border-collapse:collapse; border-color:#e6e8ec;">
<tr style="background-color:#f5f7fa;">
<td><b>规则</b></td><td><b>回看窗口</b></td><td><b>向上阈值</b></td><td><b>向下阈值</b></td>
</tr>
<tr>
<td>T+3 异常波动</td><td>最近 3 个交易日</td>
<td>+20%（ST +12%，创业板/科创板 +30%）</td><td>同幅向下</td>
</tr>
<tr>
<td>T+10 严重异动</td><td>最近 10 个交易日</td><td>+100%</td><td>−50%</td>
</tr>
<tr>
<td>T+30 严重异动</td><td>最近 30 个交易日</td><td>+200%</td><td>−70%</td>
</tr>
</table>
<p style="margin:5px 0 8px 0;">“累计”是区间口径（复利），等于个股区间涨幅减指数区间涨幅，不是逐日涨幅简单相加。累计取“连续 N 日内任意窗口的最大偏离值”（滑动窗口峰值），达到阈值记为“已触发”、达阈值 80% 记为“接近”；触发后自次一交易日重新累计。</p>

<p style="margin:8px 0 2px 0;"><b>3. 上方汇总表各列</b></p>
<p style="margin:0 0 8px 0;">
<b>现价</b>：最新收盘价（前复权）。<br>
<b>T+3 / T+10 / T+30</b>：连续 N 日内任意窗口的最大偏离值累计（滑动窗口峰值），区间法；斜杠后为该档触发阈值。触发后重新累计。<br>
<b>近10日异动</b>：最近 10 个交易日内按 1~3 日滚动窗口触发异常波动的次数；每次触发后次一交易日重新累计。同向达到 4 次（创业板/科创板 3 次）即构成严重异常波动。<br>
<b>换手率</b>：最近 3 日日均换手率 ÷ 前 5 日日均换手率；比值 ≥ 30 倍且 3 日累计换手率 ≥ 20% 记为“异常波动（换手率）”。
</p>

<p style="margin:8px 0 2px 0;"><b>4. 下方明细表 T+0 ~ T+7 怎么算</b></p>
<p style="margin:0 0 3px 0;">假设未来指数维持最新收盘不变（与同花顺异动口径一致）。T+k 为从今天起第 k 个交易日（T+0 即今日已收盘），回看 N 日窗口由“已发生的最近 (N−k) 天”和“未来 k 天”组成，触发价的期初取窗口内收盘价最低的一天（偏离值峰值窗口期初）：</p>
<p style="margin:0 0 3px 0; background-color:#f5f7fa;">目标价 = 窗口内最低收盘价 × (1 + 阈值 + 指数区间涨幅)（k ≥ N 时窗口全在未来，按当前价 × (1 + 阈值) 计）<br>
需要涨幅 = 目标价 ÷ 当前价 − 1</p>
<p style="margin:0 0 8px 0;">
明细表按列排布：行为交易日 / 触发涨幅 / 触发规则，列为 T+0 ~ T+7。<b>触发涨幅</b>行上行为三档中最早触发的所需涨幅，下行为对应触发价；<b>触发规则</b>行每格只完整列出 10 日 / 30 日两档的规则与触发价，<b>最早触发的那一档标红</b>（若最早触发的是 3 日规则，该行不重复显示，红色体现在上方“触发涨幅”行），3 日规则可在悬停单格的 tooltip 中看到。<b>红色</b>表示需要涨幅在单日涨跌停幅度（主板 10%、创业板/科创板 20%、ST 5%）以内，<b>当日即可覆盖</b>（当天就可能触发）；<b>灰色</b>表示需要涨幅超过 k 个交易日内涨跌停幅度的累计上限，基本无法按期达到；<b>已触发 / 已满足</b>表示即使不涨，窗口也已达阈值。<br>
例：3 日规则、现价 11 元、最近 3 日累计已 +21%：T+1 窗口由最近 2 天和明天组成，期初前收盘为 2 天前收盘价，设 10 元，则目标价 12 元、还需涨 9.1%；到 T+3 窗口全由未来 3 天组成，目标价统一为 13.2 元（11 × 1.2）。
</p>

<p style="margin:8px 0 2px 0;"><b>5. 颜色约定</b></p>
<p style="margin:0 0 8px 0;">红涨绿跌。状态列：红色“已触发”、橙色“接近”、绿色“正常”。</p>

<p style="margin:8px 0 2px 0;"><b>6. 使用提示</b></p>
<p style="margin:0;">目标价是按“所需偏离在第 k 天一次性兑现”折算的参考线，不是走势预测；实际指数涨跌会影响个股所需的绝对涨幅。基准指数以交易所公告为准，可在 data.py 的 INDEX 中调整。</p>
</div>
"""


class RuleHelpDialog(QDialog):
    """异动触发线计算规则说明（给用户看的口径与公式）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(APP_NAME + " · 计算规则说明")
        self.resize(800, 620)
        self.setModal(True)
        head = QLabel("异动触发线 · 计算规则说明")
        head.setObjectName("pageTitle")
        view = QTextBrowser()
        view.setOpenExternalLinks(False)
        view.setHtml(RULE_HELP_HTML)
        b_close = QPushButton("知道了")
        b_close.setDefault(True)
        btns = QHBoxLayout()
        btns.addStretch()
        btns.addWidget(b_close)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)
        lay.addWidget(head)
        lay.addWidget(view, 1)
        lay.addLayout(btns)
        b_close.clicked.connect(self.accept)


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
        # 口径提示条：让用户不点开说明也知道表格里每类数字是什么
        self.banner = QLabel(
            "口径：<b>偏离值累计</b> = 个股区间涨幅 − 指数区间涨幅（交易所现行区间法，复利口径）；"
            "<b>T+3 / T+10 / T+30</b> = 连续 N 日内任意窗口的最大偏离值（滑动窗口峰值，触发后重新累计；斜杠后为触发阈值）；"
            "<b>明细表</b> = 今日 T+0 起至 T+7 各交易日的触发价 / 需要涨幅（假设未来指数维持最新收盘）。"
            "红涨绿跌，<span style='color:#9aa1ad;'>灰色价格表示按涨跌停限制 k 天内也难达到</span>；"
            "完整算法与示例点右侧「规则说明」查看。")
        self.banner.setObjectName("hintBanner")
        self.banner.setWordWrap(True)
        self.banner.setTextFormat(Qt.RichText)
        self.summary = mk_table(["代码", "名称", "现价", "今日偏离", "T+3", "T+10", "T+30",
                                 "近10日异动", "换手率", "状态"])
        # 表头悬停提示：逐列解释口径
        for i, tip in enumerate([
            "股票代码", "股票名称", "最新收盘价（前复权）",
            "今日偏离值 = 个股当日涨跌幅 − 板块指数当日涨跌幅",
            "T+3 = 3 日异常波动：连续 3 日内任意窗口的最大偏离值累计（滑动窗口峰值，触发后重新累计）/ 阈值 ±20%（ST ±12%，创业板/科创板 ±30%）",
            "T+10 = 10 日严重异动：连续 10 日内任意窗口的最大偏离值累计（滑动窗口峰值，触发后重新累计）/ 阈值 +100%（向下 −50%）",
            "T+30 = 30 日严重异动：连续 30 日内任意窗口的最大偏离值累计（滑动窗口峰值，触发后重新累计）/ 阈值 +200%（向下 −70%）",
            "最近 10 个交易日内按 1~3 日滚动窗口触发异常波动的次数（触发后次一交易日重新累计）；"
            "同向 4 次（创业板/科创板 3 次）构成严重异常波动",
            "最近 3 日日均换手率 ÷ 前 5 日日均换手率；≥30 倍且 3 日累计换手率 ≥20% 记为换手率异常",
            "已触发（达阈值）/ 接近（达阈值 80%）/ 正常",
        ]):
            self.summary.horizontalHeaderItem(i).setToolTip(tip)
        # 各列随窗口宽度按比例缩放，表头与单元格自动对齐、内容不截断。
        # 各列相对权重：状态列最宽，其次近10日异动、换手率，短列（代码/现价）稍窄。
        # 记录「基准列宽 + 基准总宽」，resizeEvent 里按窗口变化等比缩放，仍可拖动表头微调。
        header = self.summary.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.Interactive)
        self._summary_weights = [76, 84, 72, 96, 116, 136, 136, 176, 150, 200]
        for col, w in enumerate(self._summary_weights):
            self.summary.setColumnWidth(col, w)
        header.setMinimumSectionSize(56)
        # 明细表按转置布局：行为「交易日 / 触发涨幅 / 触发规则」，列为 T+0 ~ T+7
        self.detail = mk_table(["项目"] + ["T+%d" % k for k in range(0, 8)])
        self.detail.setObjectName("detailTable")
        self.detail.setWordWrap(True)
        self.detail.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        # 规则表行高留白：交易日 / 触发涨幅 两行的默认行高设为 46px（含上下留白）
        self.detail.verticalHeader().setDefaultSectionSize(46)
        self.detail.verticalHeader().setMinimumSectionSize(40)
        self.detail.setItemDelegateForRow(2, RuleLineDelegate(self.detail))
        self._style_detail(8)
        self._fit_detail_height()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)
        b_help = QPushButton("规则说明")
        b_help.setToolTip("查看偏离值、三档阈值和 T+0~T+7 触发价的计算方式与示例")
        row_status = QHBoxLayout()
        row_status.setSpacing(10)
        row_status.addWidget(self.status, 1)
        row_status.addWidget(b_help)
        lay.addLayout(bar)
        lay.addWidget(self.banner)
        lay.addLayout(row_status)
        lay.addWidget(self.summary, 1)
        lay.addWidget(self.detail, 0)
        b_help.clicked.connect(lambda: RuleHelpDialog(self).exec())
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
            self.status.setText("已强制刷新 %d 只，行情截至 %s。触发价假设未来指数维持最新收盘、最后一天补足缺口；灰色表示连续涨停也难达到。"
                                % (len(results), day))
        else:
            self.status.setText("已加载 %d 只（当天已拉过的直接读缓存），行情截至 %s。" % (len(results), day))
        self._last_only = None
        self._last_force = False
        self.paint_summary()
        if results:
            self.summary.selectRow(0)
        self._scale_columns()

    def paint_summary(self):
        # T+3/T+10/T+30 阈值与“需 N 次”若全部自选股一致，就提到表头，单元格只留数值
        ths = []
        for i in range(3):
            vals = {r["rules"][i]["th"] for r in self.results}
            ths.append(vals.pop() if len(vals) == 1 else None)
        needs = {r["abn"]["need"] for r in self.results}
        need = needs.pop() if len(needs) == 1 else None
        for i, base in enumerate(["T+3", "T+10", "T+30"]):
            th = ths[i]
            self.summary.horizontalHeaderItem(4 + i).setText(
                "%s（%d%%）" % (base, int(round(th * 100))) if th is not None else base)
        self.summary.horizontalHeaderItem(7).setText(
            "近10日异动（需%d次）" % need if need is not None else "近10日异动")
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
                txt = pct(cur)
                if ths[i] is None:
                    txt += " / %d%%" % int(round(rule["th"] * 100))
                self.summary.setItem(r, 4 + i, cell(txt, RED if cur >= 0 else GREEN))
            abn = res["abn"]
            abn_txt = "向上 %d / 向下 %d" % (abn["up"], abn["down"])
            if need is None:
                abn_txt += "（需 %d）" % abn["need"]
            self.summary.setItem(r, 7, cell(abn_txt))
            to = res["turnover"]
            ratio = "%.0f倍" % to["ratio"] if to["ratio"] < 1e6 else "极高"
            self.summary.setItem(r, 8, cell("%s，3日累计 %.0f%%" % (ratio, to["sum3"]),
                                           RED if to["flag"] else None))
            state, color = state_text(res)
            self.summary.setItem(r, 9, cell(state, color, Qt.AlignLeft | Qt.AlignVCenter, tip=state))

    def _style_detail(self, n_cols):
        """明细表列样式：第 0 列为行标签（固定 84px），其余 n_cols 列随窗口宽度按比例缩放、可拖动。"""
        dheader = self.detail.horizontalHeader()
        dheader.setStretchLastSection(False)
        dheader.setSectionResizeMode(0, QHeaderView.Interactive)
        self.detail.setColumnWidth(0, 84)
        tip0 = self.detail.horizontalHeaderItem(0)
        if tip0:
            tip0.setToolTip("行标签：交易日 / 触发涨幅 / 触发规则")
        # 12px 字号下「30日200%触发价 11.63」约 129px，141px 可单行放下；作为缩放基准权重
        for col in range(1, n_cols + 1):
            dheader.setSectionResizeMode(col, QHeaderView.Interactive)
            self.detail.setColumnWidth(col, 141)
            k = col - 1
            it = self.detail.horizontalHeaderItem(col)
            if it:
                it.setToolTip("T+%d：%s" % (k, "今天（最新交易日）" if k == 0 else "从今天起第 %d 个交易日" % k))
        dheader.setMinimumSectionSize(84)

    def _fit_detail_height(self):
        """让明细表高度收缩到三行内容所需，贴在页面底部，把剩余高度让给汇总表。"""
        h = self.detail.horizontalHeader().height() + 2 * self.detail.frameWidth()
        rows = self.detail.rowCount()
        if rows:
            h += sum(self.detail.rowHeight(r) for r in range(rows))
        else:
            h += 3 * self.detail.verticalHeader().defaultSectionSize()
        self.detail.setFixedHeight(h + 2)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._scale_columns()
        if getattr(self, "detail", None) is not None:
            self.detail.resizeRowsToContents()
            for r in range(self.detail.rowCount()):
                if self.detail.rowHeight(r) < 46:
                    self.detail.setRowHeight(r, 46)
            self._fit_detail_height()

    def _scale_columns(self):
        """随窗口缩放等比调整列宽：按基准权重等比分配视口宽度，保持各列相对比例、铺满视口、避免错位与截断。"""
        # 汇总表：按权重等比分配，剩余像素补到最宽列，避免 1px 溢出出现横向滚动条
        s_vp = self.summary.viewport().width()
        if s_vp > 0 and getattr(self, "_summary_weights", None):
            base = sum(self._summary_weights)
            widths = [wgt * s_vp / base for wgt in self._summary_weights]
            for i, w in enumerate(widths):
                self.summary.setColumnWidth(i, int(w))
            # 舍入误差补到最宽的列
            diff = s_vp - sum(self.summary.columnWidth(i) for i in range(self.summary.columnCount()))
            if diff:
                widest = max(range(self.summary.columnCount()), key=lambda i: self.summary.columnWidth(i))
                self.summary.setColumnWidth(widest, self.summary.columnWidth(widest) + diff)
        # 明细表：首列固定 84px，其余 n_cols 列均分剩余宽度（每列不低于 100px，保证规则文字不挤）
        d = self.detail
        d_vp = d.viewport().width()
        n_cols = d.columnCount() - 1
        if d_vp > 0 and n_cols > 0:
            self.detail.setColumnWidth(0, 84)
            rest = d_vp - 84
            each = max(100, rest // n_cols)
            for col in range(1, d.columnCount()):
                self.detail.setColumnWidth(col, each)
            diff = d_vp - sum(self.detail.columnWidth(i) for i in range(d.columnCount()))
            if diff:
                last = d.columnCount() - 1
                self.detail.setColumnWidth(last, self.detail.columnWidth(last) + diff)

    def show_detail(self, row):
        self.detail.clearContents()
        self.detail.setRowCount(0)
        if not (0 <= row < len(self.results)):
            self._fit_detail_height()
            return
        res = self.results[row]
        n_days = len(res["days"])
        labels = ["T+3", "T+10", "T+30"]
        # 转置布局：行 = 交易日 / 触发涨幅 / 触发规则，列 = T+0 ~ T+n-1
        if self.detail.columnCount() != n_days + 1:
            self.detail.setColumnCount(n_days + 1)
            self.detail.setHorizontalHeaderLabels(["项目"] + ["T+%d" % k for k in range(n_days)])
            self._style_detail(n_days)
        self.detail.setRowCount(3)
        row_tips = [
            "未来交易日：T+0 为今天（最新交易日），其后为从今天起第 N 个交易日",
            "最终触发涨幅：三档规则（T+3/T+10/T+30）中最早触发的所需涨幅，及对应触发价",
            "各档规则触发价：显示 10 日 / 30 日两档完整规则与触发价，最早触发的一档标红；悬停单格可见含 3 日在内的完整说明",
        ]
        for r, (name, tip) in enumerate(zip(["交易日", "触发涨幅", "触发规则"], row_tips)):
            it = cell(name, align=Qt.AlignCenter, tip=tip)
            f = it.font()
            f.setBold(True)
            it.setFont(f)
            self.detail.setItem(r, 0, it)
        for k in range(n_days):
            col = k + 1
            day_txt = D.fmt_day(res["days"][k]) if k < len(res["days"]) else ""
            # 交易日行
            self.detail.setItem(0, col, cell("T+%d\n%s" % (k, day_txt)))
            cells = [line[k] for line in res["grid"]]
            idx = min(range(len(cells)), key=lambda i: cells[i]["need"])  # 最早触发的规则
            c_min = cells[idx]
            # 触发涨幅行：最终触发涨幅 + 触发价
            if c_min["need"] <= 0:
                self.detail.setItem(1, col, cell("已触发\n—", RED))
            else:
                color = RED if c_min["need"] <= res["limit"] else (None if c_min["reach"] else GRAY)
                it = cell("%s\n触发价 %.2f" % (pct(c_min["need"]), c_min["price"]), color)
                it.setToolTip("%s 触发价 %.2f 元，需要涨幅 %s" % (labels[idx], c_min["price"], pct(c_min["need"])))
                self.detail.setItem(1, col, it)
            # 触发规则行：只完整显示 10日 / 30日两档，最早触发的一档标红；3 日完整规则放 tooltip
            rule_lines, rule_tip, rule_rows = [], [], []
            for i, c in enumerate(cells):
                label = res["rules"][i]["label"]
                th_pct = int(round(res["rules"][i]["th"] * 100))
                if c["need"] <= 0:
                    full = "%s%d%%触发价 已满足" % (label, th_pct)
                else:
                    full = "%s%d%%触发价 %.2f" % (label, th_pct, c["price"])
                rule_tip.append(full)
                if i > 0:
                    rule_lines.append(full)
                    rule_rows.append((full, RED if i == idx else None))
            it = cell("\n".join(rule_lines), tip="\n".join(rule_tip))
            it.setData(RuleLineDelegate.RULE_ROLE, rule_rows)
            self.detail.setItem(2, col, it)
        self.detail.resizeRowsToContents()
        # 规则表行高留白：三行统一保证不小于 46px，缓解拥挤
        for r in range(self.detail.rowCount()):
            if self.detail.rowHeight(r) < 46:
                self.detail.setRowHeight(r, 46)
        self._fit_detail_height()
        self._scale_columns()

    def showEvent(self, event):
        super().showEvent(event)
        # 首次显示、布局稳定后再做一次等比列宽，避免首帧窗口未定型时列宽塌缩
        self._scale_columns()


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


class _FileTreeView(QTreeView):
    """文件树：拦截拖拽 drop，真实移动磁盘文件到目标文件夹。"""

    moved = Signal(str, str)  # (源路径, 目标路径)

    def __init__(self, parent=None):
        super().__init__(parent)

    def dropEvent(self, event):
        # 取被拖拽的源文件/文件夹路径（来自 QFileSystemModel 的 url）
        urls = event.mimeData().urls()
        target_idx = self.indexAt(event.position().toPoint())
        if not urls or not target_idx.isValid():
            event.ignore()
            return
        target_path = self.model().mapToSource(target_idx) if hasattr(self.model(), 'mapToSource') else target_idx
        # 通过 proxy 取源 model 的文件路径
        src_model = self.model()
        if isinstance(src_model, QSortFilterProxyModel):
            fs_model = src_model.sourceModel()
            target_path = fs_model.filePath(src_model.mapToSource(target_idx))
        else:
            target_path = self.model().filePath(target_idx)
        if os.path.isfile(target_path):
            target_dir = os.path.dirname(target_path)
        elif os.path.isdir(target_path):
            target_dir = target_path
        else:
            target_dir = os.path.dirname(target_path)

        moved_any = False
        for url in urls:
            src = url.toLocalFile()
            if not src or not os.path.exists(src):
                continue
            if os.path.abspath(os.path.dirname(src)) == os.path.abspath(target_dir):
                continue  # 已在目标目录
            dst = os.path.join(target_dir, os.path.basename(src))
            if os.path.abspath(src) == os.path.abspath(dst):
                continue
            if os.path.exists(dst):
                continue  # 同名跳过
            try:
                shutil.move(src, dst)
                moved_any = True
                self.moved.emit(src, dst)
            except OSError:
                continue
        if moved_any:
            event.acceptProposedAction()
        else:
            event.ignore()


class _HideDirsProxy(QSortFilterProxyModel):
    """过滤代理：隐藏内部目录（images 等），并支持按名称搜索。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._search = ""

    def set_search(self, text):
        self._search = text.strip()
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row, source_parent):
        model = self.sourceModel()
        idx = model.index(source_row, 0, source_parent)
        name = model.fileName(idx)
        is_dir = model.isDir(idx)
        # 隐藏内部目录（images 等）
        if is_dir and name in F.HIDDEN_DIRS:
            return False
        # 搜索：仅当有搜索词时按名称匹配（文件夹始终显示以保留层级）
        if self._search:
            if is_dir:
                return True
            return self._search.lower() in name.lower()
        return True


class _NameDialog(QDialog):
    """中文命名对话框：输入名称，确定/取消为中文按钮。"""

    def __init__(self, parent, title, label, default=""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setFixedWidth(360)
        lab = QLabel(label)
        self.edit = QLineEdit(default)
        self.edit.selectAll()
        self.ok = QPushButton("确定")
        self.ok.setObjectName("primary")
        self.ok.setDefault(True)
        self.cancel = QPushButton("取消")
        form = QVBoxLayout(self)
        form.setContentsMargins(20, 20, 20, 20)
        form.setSpacing(14)
        form.addWidget(lab)
        form.addWidget(self.edit)
        btns = QHBoxLayout()
        btns.addStretch()
        btns.addWidget(self.cancel)
        btns.addWidget(self.ok)
        form.addLayout(btns)
        self.ok.clicked.connect(self.accept)
        self.cancel.clicked.connect(self.reject)
        self.edit.returnPressed.connect(self.accept)

    def text_value(self):
        return self.edit.text().strip()


class _DateDialog(QDialog):
    """中文日期选择对话框：选择复盘日期，确定/取消为中文按钮。"""

    def __init__(self, parent, default=QDate.currentDate()):
        super().__init__(parent)
        self.setWindowTitle("选择复盘日期")
        self.setModal(True)
        self.setFixedWidth(320)
        lab = QLabel("选择要生成复盘的日期：")
        self.date = QDateEdit(default)
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("yyyy-MM-dd")
        self.ok = QPushButton("确定")
        self.ok.setObjectName("primary")
        self.ok.setDefault(True)
        self.cancel = QPushButton("取消")
        form = QVBoxLayout(self)
        form.setContentsMargins(20, 20, 20, 20)
        form.setSpacing(14)
        form.addWidget(lab)
        form.addWidget(self.date)
        btns = QHBoxLayout()
        btns.addStretch()
        btns.addWidget(self.cancel)
        btns.addWidget(self.ok)
        form.addLayout(btns)
        self.ok.clicked.connect(self.accept)
        self.cancel.clicked.connect(self.reject)

    def get_date(self):
        return self.date.date().toString("yyyy-MM-dd")


class VideoPlayer(QWidget):
    """基于 QtMultimedia（LGPL/FFmpeg）的视频播放器：播放/暂停、进度条、时间、音量、倍速、全屏。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.video = QVideoWidget(self)
        self.player.setVideoOutput(self.video)
        self._seeking = False

        # 控制栏
        self.btn_play = QPushButton("▶")
        self.btn_play.setFixedWidth(40)
        self.btn_play.setToolTip("播放 / 暂停")
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 0)
        self.slider.setToolTip("进度（拖动可跳转）")
        self.lbl_time = QLabel("00:00 / 00:00")
        self.lbl_time.setObjectName("muted")
        self.lbl_time.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_time.setMinimumWidth(110)
        self.btn_mute = QPushButton("🔊")
        self.btn_mute.setFixedWidth(36)
        self.btn_mute.setToolTip("静音 / 取消静音")
        self.vol = QSlider(Qt.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setValue(80)
        self.vol.setFixedWidth(90)
        self.vol.setToolTip("音量")
        self.audio.setVolume(0.8)
        self.cb_speed = QComboBox()
        self.cb_speed.addItems(["0.5x", "0.75x", "1.0x", "1.25x", "1.5x", "2.0x"])
        self.cb_speed.setCurrentText("1.0x")
        self.cb_speed.setToolTip("播放倍速")
        self.btn_full = QPushButton("⛶")
        self.btn_full.setFixedWidth(40)
        self.btn_full.setToolTip("全屏（双击画面或按 Esc 退出）")

        bar = QHBoxLayout()
        bar.setContentsMargins(8, 4, 8, 4)
        bar.setSpacing(8)
        bar.addWidget(self.btn_play)
        bar.addWidget(self.slider, 1)
        bar.addWidget(self.lbl_time)
        bar.addWidget(self.btn_mute)
        bar.addWidget(self.vol)
        bar.addWidget(self.cb_speed)
        bar.addWidget(self.btn_full)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.video, 1)
        lay.addLayout(bar)

        # 信号
        self.player.positionChanged.connect(self._on_position)
        self.player.durationChanged.connect(self._on_duration)
        self.player.playbackStateChanged.connect(self._on_state)
        self.slider.sliderMoved.connect(self.player.setPosition)
        self.slider.sliderPressed.connect(lambda: setattr(self, "_seeking", True))
        self.slider.sliderReleased.connect(self._on_slider_release)
        self.btn_play.clicked.connect(self.toggle_play)
        self.btn_mute.clicked.connect(self.toggle_mute)
        self.vol.valueChanged.connect(self._on_volume)
        self.cb_speed.currentTextChanged.connect(self._on_speed)
        self.btn_full.clicked.connect(self.toggle_fullscreen)
        self.video.installEventFilter(self)

    def load(self, path):
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.play()

    def stop(self):
        if self.player.playbackState() != QMediaPlayer.StoppedState:
            self.player.stop()

    def toggle_play(self):
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def toggle_mute(self):
        self.audio.setMuted(not self.audio.isMuted())
        self.btn_mute.setText("🔇" if self.audio.isMuted() else "🔊")

    def toggle_fullscreen(self):
        self.video.setFullScreen(not self.video.isFullScreen())

    def eventFilter(self, obj, ev):
        if obj is self.video:
            if ev.type() == QEvent.KeyPress and ev.key() == Qt.Key_Escape and self.video.isFullScreen():
                self.video.setFullScreen(False)
                return True
            if ev.type() == QEvent.MouseButtonDblClick:
                self.toggle_fullscreen()
                return True
        return super().eventFilter(obj, ev)

    def _on_volume(self, v):
        self.audio.setVolume(v / 100.0)
        self.audio.setMuted(False)
        self.btn_mute.setText("🔊")

    def _on_speed(self, txt):
        try:
            self.player.setPlaybackRate(float(txt.rstrip("x")))
        except ValueError:
            pass

    def _on_position(self, pos):
        if not self._seeking:
            self.slider.setValue(pos)
        self.lbl_time.setText("%s / %s" % (self._fmt(pos), self._fmt(self.player.duration())))

    def _on_duration(self, dur):
        self.slider.setRange(0, dur)

    def _on_state(self, state):
        self.btn_play.setText("⏸" if state == QMediaPlayer.PlayingState else "▶")

    def _on_slider_release(self):
        self._seeking = False
        self.player.setPosition(self.slider.value())

    @staticmethod
    def _fmt(ms):
        s = max(0, int(ms // 1000))
        return "%02d:%02d" % (s // 60, s % 60)


class AiResultDialog(QDialog):
    """AI 结果预览：可先修改，确认后应用（写入 / 替换 / 插入），也可以只复制。"""

    def __init__(self, parent, title, hint, text, apply_label):
        super().__init__(parent)
        self.setWindowTitle(APP_NAME + " · " + title)
        self.resize(760, 520)
        self.setModal(True)
        head = QLabel(title)
        head.setObjectName("pageTitle")
        note = QLabel(hint)
        note.setObjectName("muted")
        note.setWordWrap(True)
        self.box = QPlainTextEdit()
        self.box.setPlainText(text)
        b_apply = QPushButton(apply_label)
        b_apply.setObjectName("primary")
        b_apply.setDefault(True)
        b_copy = QPushButton("复制")
        b_close = QPushButton("关闭")
        btns = QHBoxLayout()
        btns.addWidget(b_copy)
        btns.addStretch()
        btns.addWidget(b_close)
        btns.addWidget(b_apply)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 18, 18, 18)
        lay.setSpacing(10)
        lay.addWidget(head)
        lay.addWidget(note)
        lay.addWidget(self.box, 1)
        lay.addLayout(btns)
        b_apply.clicked.connect(self.accept)
        b_close.clicked.connect(self.reject)
        b_copy.clicked.connect(self._copy)

    def text(self):
        return self.box.toPlainText()

    def _copy(self):
        QApplication.clipboard().setText(self.text())


def ai_ready(parent, go_settings=None):
    """已配置大模型返回 True；否则提示并跳转到设置页。"""
    if ST.is_configured():
        return True
    QMessageBox.information(parent, "尚未配置大模型",
                            "使用 AI 功能前，请先在「设置」页填写大模型的接口地址、密钥和模型。")
    if go_settings:
        go_settings()
    return False


class LibraryTab(QWidget):
    """资料库：左侧文件树（文件夹 + 多类型文件），右侧多格式预览/编辑/播放。"""

    def __init__(self, get_results, get_trades, get_market):
        super().__init__()
        self.get_results, self.get_trades, self.get_market = get_results, get_trades, get_market
        self.current = None
        self.thread = None          # AI 请求线程
        self._ai_job = None         # 发起请求时记下的文档状态，用于把结果写回原位置
        self._ai_busy = False
        self.go_settings = None     # 跳转到设置页的回调，由主窗口设置
        self.model = QFileSystemModel()
        self.model.setRootPath(F.library_dir())
        self.model.setFilter(QDir.AllDirs | QDir.Files | QDir.NoDotAndDotDot)

        # 代理模型：隐藏内部目录（images 等），让文件树只展示用户可见内容
        self.proxy = _HideDirsProxy(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setRecursiveFilteringEnabled(False)

        self.tree = _FileTreeView()
        self.tree.setModel(self.proxy)
        self.tree.setRootIndex(self.proxy.mapFromSource(self.model.index(F.library_dir())))
        # 只保留「名称」一列，隐藏大小/类型/日期，界面更简洁
        for c in (1, 2, 3):
            self.tree.hideColumn(c)
        self.tree.setHeaderHidden(True)
        self.tree.setAnimated(True)
        self.tree.setIndentation(18)
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(0, Qt.AscendingOrder)
        self.tree.setExpandsOnDoubleClick(True)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.tree_menu)
        # 支持拖拽移动（文件/文件夹拖到目标文件夹）
        self.tree.setDragEnabled(True)
        self.tree.setAcceptDrops(True)
        self.tree.setDragDropMode(QTreeView.DragDrop)
        self.tree.setDropIndicatorShown(True)
        self.tree.setDefaultDropAction(Qt.MoveAction)
        self.tree.moved.connect(self._on_tree_moved)

        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索文件…")
        self.search.setClearButtonEnabled(True)

        # 复盘笔记：按模板新建（点击时选择日期）
        b_new_note = QPushButton("新建复盘笔记")
        b_new_note.setObjectName("primary")

        left = QVBoxLayout()
        left.setSpacing(8)
        left.addWidget(self.search, 0)
        left.addWidget(b_new_note)
        left.addWidget(self.tree, 1)

        # ---------- 右侧：多格式预览栈 ----------
        self.hint = QLabel("")
        self.hint.setObjectName("muted")

        # 0. Markdown 编辑器
        self.editor = MdEditor()
        self.editor.setFont(QFont("Consolas", 11))

        # 1. Markdown 预览（QTextBrowser）
        self.preview = QTextBrowser()
        self.preview.setOpenExternalLinks(True)

        # 2. PDF 预览（QPdfView）
        self.pdf_doc = QPdfDocument()
        self.pdf_view = QPdfView()
        self.pdf_view.setDocument(self.pdf_doc)

        # 3. 视频播放（带完整控件）
        self.video_player = VideoPlayer()

        # 4. 图片
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignCenter)
        self.image.setObjectName("imageView")
        self.image.setScaledContents(False)

        # 5. 纯文本
        self.text_view = QPlainTextEdit()
        self.text_view.setReadOnly(True)
        self.text_view.setFont(QFont("Consolas", 11))

        # 6. 空占位
        self.empty = QLabel()
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setObjectName("emptyState")
        self.empty.setTextFormat(Qt.RichText)
        self.empty.setText(
            "<div style='text-align:center;'>"
            "<div style='font-size:40px;line-height:1;'>&#128193;</div>"
            "<div style='font-size:17px;font-weight:600;color:#1f2329;margin-top:14px;'>选择左侧文件开始查看</div>"
            "<div style='font-size:13px;color:#8a919c;margin-top:8px;'>"
            "支持 PDF · Markdown · 视频 · 图片 · 文本<br>"
            "点击文件即可预览，双击文件夹展开</div>"
            "</div>")

        self.stack = QStackedWidget()
        self.stack.addWidget(self.editor)      # 0 md 编辑
        self.stack.addWidget(self.preview)     # 1 md 预览
        self.stack.addWidget(self.pdf_view)    # 2 pdf
        self.stack.addWidget(self.video_player)       # 3 视频
        self.stack.addWidget(self.image)       # 4 图片
        self.stack.addWidget(self.text_view)   # 5 文本
        self.stack.addWidget(self.empty)       # 6 空

        # 编辑 / 预览切换（仅 Markdown 显示）
        self.toggle = QPushButton("预览")
        self.toggle.setCheckable(True)
        self.b_save = QPushButton("保存")
        self.b_save.setObjectName("primary")
        # AI 助手：针对当前打开的 Markdown 笔记
        self.b_ai = QPushButton("AI 助手")
        self.ai_menu = QMenu(self)
        self.ai_menu.addAction("润色（选中内容，未选中则全文）", lambda: self.ai_run("polish"))
        self.ai_menu.addAction("在光标处续写", lambda: self.ai_run("continue"))
        self.ai_menu.addAction("总结全文", lambda: self.ai_run("summary"))
        self.b_ai.setMenu(self.ai_menu)
        self.b_ai.setToolTip("需要先在「设置」页配置大模型")
        # 生成复盘（周 / 月）
        self.b_review = QPushButton("生成复盘")
        self.review_menu = QMenu(self)
        self.review_menu.addAction("生成本周复盘", lambda: self.make_review("周"))
        self.review_menu.addAction("生成本月复盘", lambda: self.make_review("月"))
        self.b_review.setMenu(self.review_menu)

        right = QHBoxLayout()
        right.setSpacing(8)
        right.addWidget(self.b_save)
        right.addWidget(self.toggle)
        right.addWidget(self.b_ai)
        right.addWidget(self.b_review)
        right.addStretch()
        right.addWidget(self.hint)
        right_box = QVBoxLayout()
        right_box.setSpacing(8)
        right_box.addLayout(right)
        right_box.addWidget(self.stack, 1)
        right_holder = QWidget()
        right_holder.setLayout(right_box)

        # ---------- 组装分栏 ----------
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(6)
        left_w = QWidget()
        left_w.setLayout(left)
        split.addWidget(left_w)
        split.addWidget(right_holder)
        # 初始宽度：左 260px，右侧占剩余空间；拖动分割条实时改变左侧宽度
        split.setSizes([260, 1000])
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.addWidget(split, 1)

        # ---------- 信号 ----------
        self.search.textChanged.connect(self._filter)
        self.tree.doubleClicked.connect(self._on_activate)
        self.tree.clicked.connect(self._on_click)
        b_new_note.clicked.connect(self.new_note)
        self.toggle.clicked.connect(self.toggle_mode)
        self.b_save.clicked.connect(self.save)
        self.editor.textChanged.connect(self.update_preview)
        self.video_player.player.errorOccurred.connect(lambda *_: self.hint.setText("视频加载失败"))

        # 默认显示占位
        self.stack.setCurrentIndex(6)
        self._current_kind = None

    # ---------- 左侧：过滤与选择 ----------
    def _src_index(self, proxy_idx):
        """把 proxy 索引映射回源 model 索引。"""
        return self.proxy.mapToSource(proxy_idx)

    def _on_tree_moved(self, src, dst):
        # 拖拽移动后：更新当前打开的文件路径并刷新
        if self.current and os.path.abspath(self.current).startswith(os.path.abspath(src)):
            self.current = os.path.abspath(self.current).replace(os.path.abspath(src), os.path.abspath(dst), 1)
        self._refresh_tree(dst)
        self.hint.setText("已移动 %s" % os.path.basename(src))

    def _filter(self, text):
        text = text.strip()
        self.proxy.set_search(text)
        if text:
            self.tree.expandAll()
        else:
            self.tree.collapseAll()

    def selected_path(self):
        idx = self.tree.currentIndex()
        if not idx.isValid():
            return None
        return self.model.filePath(self._src_index(idx))

    def _on_click(self, idx):
        p = self.model.filePath(self._src_index(idx))
        if os.path.isfile(p):
            self.load(p)

    def _on_activate(self, idx):
        p = self.model.filePath(self._src_index(idx))
        if os.path.isdir(p):
            self.tree.setExpanded(idx, not self.tree.isExpanded(idx))
        else:
            self.load(p)

    # ---------- 右侧：加载与预览 ----------
    def _stop_media(self):
        self.video_player.stop()

    def load(self, path):
        self.current = path
        self._stop_media()
        self.hint.setText("")
        ext = os.path.splitext(path)[1].lower()

        if ext in F.TEXT_EXT:
            self._load_text(path)
        elif ext in F.PDF_EXT:
            self._load_pdf(path)
        elif ext in F.VIDEO_EXT:
            self._load_video(path)
        elif ext in F.IMAGE_EXT:
            self._load_image(path)
        else:
            # 不支持的类型：尝试用系统默认程序打开
            self._load_unknown(path)

    def _load_text(self, path):
        ext = os.path.splitext(path)[1].lower()
        if ext == ".md":
            text = J.read(path)
            self.editor.setPlainText(text)
            self._current_kind = "md"
            self.update_preview()
            # 默认显示编辑态
            self.toggle.setChecked(False)
            self.toggle.setText("预览")
            self.stack.setCurrentIndex(0)
            self.b_save.setEnabled(True)
            self.toggle.setEnabled(True)
        else:
            self.text_view.setPlainText(J.read(path))
            self._current_kind = "text"
            self.stack.setCurrentIndex(5)
            self.b_save.setEnabled(False)
            self.toggle.setEnabled(False)

    def _load_pdf(self, path):
        err = self.pdf_doc.load(path)
        if err == QPdfDocument.Error.None_:
            self._current_kind = "pdf"
            self.stack.setCurrentIndex(2)
            self.b_save.setEnabled(False)
            self.toggle.setEnabled(False)
        else:
            self.hint.setText("无法打开 PDF：%s" % err.name)
            self.stack.setCurrentIndex(6)

    def _load_video(self, path):
        self.video_player.load(path)
        self._current_kind = "video"
        self.stack.setCurrentIndex(3)
        self.b_save.setEnabled(False)
        self.toggle.setEnabled(False)

    def _load_image(self, path):
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        img = reader.read()
        if img.isNull():
            self.hint.setText("无法显示图片")
            self.stack.setCurrentIndex(6)
            return
        self.image.setPixmap(QPixmap.fromImage(img))
        self._current_kind = "image"
        self.stack.setCurrentIndex(4)
        self.b_save.setEnabled(False)
        self.toggle.setEnabled(False)

    def _load_unknown(self, path):
        self.hint.setText("该类型暂不支持预览，将用系统默认程序打开：%s" % os.path.basename(path))
        self.stack.setCurrentIndex(6)
        self.b_save.setEnabled(False)
        self.toggle.setEnabled(False)
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    # ---------- Markdown 预览 ----------
    def update_preview(self):
        if self._current_kind != "md":
            return
        html = md_to_html(self.editor.toPlainText())
        base = os.path.dirname(self.current).replace("\\", "/")
        # 把相对路径的 src 换成绝对路径，预览才能显示图片
        html = re.sub(r'src="(?!https?://|/|data:)([^"]+)"',
                      lambda m: 'src="%s/%s"' % (base, m.group(1)), html)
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

    def save(self):
        if self._current_kind != "md" or not self.current:
            return
        J.write(self.current, self.editor.toPlainText())
        self.hint.setText("已保存 %s" % os.path.basename(self.current))

    def write_block(self, day, heading, body, before=None):
        """把一段内容作为独立章节写入当日笔记（由其它页面调用）。返回是否成功。"""
        path = os.path.normcase(os.path.abspath(J.note_path(day)))
        if os.path.normcase(os.path.abspath(self.current or "")) == path \
                and self.editor.toPlainText() != J.read(path):
            QMessageBox.warning(self, "笔记未保存", "这篇笔记在编辑器里有未保存的修改，请先保存，再写入。")
            return False
        text = J.replace_section(J.read(path), heading, body, before)
        J.write(path, text)
        self._refresh_tree(path)
        self.load(path)
        self.hint.setText("已写入 %s" % os.path.basename(path))
        return True

    # ---------- AI 助手 ----------
    def ai_run(self, kind):
        """kind: polish 润色 / continue 续写 / summary 总结。先生成并预览，确认后才写回编辑器。"""
        if self._current_kind != "md" or not self.current:
            QMessageBox.warning(self, "提示", "请先在左侧打开一个 Markdown 笔记")
            return
        if not ai_ready(self, self.go_settings) or self.thread:
            return
        doc = self.editor.document()
        cur = self.editor.textCursor()
        snapshot = doc.toPlainText()
        job = {"kind": kind, "snapshot": snapshot}
        if kind == "polish":
            a, b = sorted((cur.position(), cur.anchor()))
            if a == b:  # 未选中内容时润色全文
                a, b = 0, doc.characterCount() - 1
            src = snapshot[a:b]
            if not src.strip():
                QMessageBox.warning(self, "提示", "这篇笔记是空的，没有可润色的内容")
                return
            if len(src) > AI.MAX_CHARS:
                QMessageBox.warning(self, "提示", "要润色的内容太长（%d 字），请只选中其中一部分。" % len(src))
                return
            job.update(a=a, b=b, fn=lambda: AI.polish(src), title="润色预览", apply="替换原文",
                       hint="AI 润色了%s。可以直接修改；确认后会替换原文，替换后可撤销。"
                            % ("选中内容" if a != b else "全文"))
        elif kind == "continue":
            pos = cur.position()
            if not snapshot[:pos].strip():
                QMessageBox.warning(self, "提示", "光标前面还没有内容，请先把光标放到需要接着写的地方")
                return
            job.update(pos=pos, fn=lambda: AI.continue_writing(snapshot[:pos]), title="续写预览",
                        apply="插入到光标处", hint="AI 根据光标前的内容续写。可以直接修改；确认后插入到光标位置。")
        else:
            if not snapshot.strip():
                QMessageBox.warning(self, "提示", "这篇笔记是空的，没有可总结的内容")
                return
            if len(snapshot) > AI.MAX_CHARS:
                QMessageBox.warning(self, "提示", "笔记太长（%d 字），目前最多总结 %d 字以内的笔记。" % (len(snapshot), AI.MAX_CHARS))
                return
            job.update(fn=lambda: AI.summarize(snapshot), title="总结预览", apply="插入到笔记末尾",
                       hint="AI 生成的全文要点。可以直接修改；确认后作为一个新章节加到笔记末尾。")
        self._ai_job = job
        self._set_ai_busy(True)
        self.thread = Worker(job["fn"])
        self.thread.done.connect(self._ai_done)
        self.thread.fail.connect(self._ai_fail)
        self.thread.start()

    def _set_ai_busy(self, on):
        if on == self._ai_busy:
            return
        self._ai_busy = on
        self.b_ai.setEnabled(not on)
        if on:
            QApplication.setOverrideCursor(QCursor(Qt.WaitCursor))
            self.hint.setText("AI 正在处理，请稍候…")
        else:
            QApplication.restoreOverrideCursor()
            self.hint.setText("")

    def _ai_done(self, text):
        job, self._ai_job, self.thread = self._ai_job, None, None
        self._set_ai_busy(False)
        dlg = AiResultDialog(self, job["title"], job["hint"], text, job["apply"])
        if dlg.exec() == QDialog.Accepted and dlg.text().strip():
            self._ai_apply(job, dlg.text())

    def _ai_fail(self, msg):
        self._ai_job, self.thread = None, None
        self._set_ai_busy(False)
        self.hint.setText("AI 处理失败：%s" % msg)

    def _ai_apply(self, job, text):
        """把确认后的结果写回编辑器。文档在生成期间有改动则放弃，避免覆盖用户的新内容。"""
        if self._current_kind != "md" or self.editor.toPlainText() != job["snapshot"]:
            QMessageBox.warning(self, "内容已变化", "生成期间笔记内容发生了变化，为避免覆盖，本次结果没有写入。请重新生成。")
            return
        if self.toggle.isChecked():
            self.toggle.setChecked(False)
            self.toggle_mode(False)
        cur = self.editor.textCursor()
        if job["kind"] == "polish":
            a, b = job["a"], job["b"]
            cur.beginEditBlock()
            cur.setPosition(a)
            cur.setPosition(b, QTextCursor.KeepAnchor)
            cur.insertText(text)
            cur.endEditBlock()
            end = a + len(text.encode("utf-16-le")) // 2  # 文档位置按 UTF-16 计数
            cur.setPosition(a)
            cur.setPosition(end, QTextCursor.KeepAnchor)
            done = "已替换原文"
        elif job["kind"] == "continue":
            pos = job["pos"]
            cur.setPosition(pos)
            # 光标在句子中间时先换行，避免和上一句连在一起
            cur.insertText(("" if pos == 0 or job["snapshot"][pos - 1] == "\n" else "\n") + text)
            done = "已插入到光标处"
        else:
            cur.movePosition(QTextCursor.End)
            # 按笔记结尾的换行情况补足空行，避免多出连续空行
            tail = job["snapshot"].rstrip("\n")
            blank = 2 - (len(job["snapshot"]) - len(tail))
            cur.insertText("\n" * blank + AI.SUMMARY_HEADING + "\n\n" + text.strip() + "\n")
            done = "已插入到笔记末尾"
        self.editor.setTextCursor(cur)
        self.editor.setFocus()
        self.hint.setText("%s（可撤销，记得点「保存」）" % done)

    # ---------- 文件操作 ----------
    def _refresh_tree(self, select_path=None):
        """刷新文件树，可选定位到某个路径。"""
        self.model.setRootPath(F.library_dir())
        self.proxy.invalidateFilter()
        if select_path:
            src = self.model.index(select_path)
            self.tree.setCurrentIndex(self.proxy.mapFromSource(src))

    def new_folder(self, parent_dir=None):
        # 默认建在资料库根目录（支持多个一级目录）；右键文件夹时建在该文件夹下
        if parent_dir is None:
            sel = self.selected_path()
            parent_dir = sel if (sel and os.path.isdir(sel)) else F.library_dir()
        dlg = _NameDialog(self, "新建文件夹", "文件夹名称：")
        if dlg.exec() != QDialog.Accepted or not dlg.text_value():
            return
        target = os.path.join(parent_dir, dlg.text_value())
        try:
            os.makedirs(target, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, "新建失败", str(e))
            return
        self._refresh_tree(target)
        self.hint.setText("已新建文件夹 %s" % dlg.text_value())

    def new_file(self, parent_dir=None):
        # 新建文件（默认 Markdown，可按扩展名推断类型）
        if parent_dir is None:
            sel = self.selected_path()
            parent_dir = sel if (sel and os.path.isdir(sel)) else F.library_dir()
        dlg = _NameDialog(self, "新建文件", "文件名（如 笔记.md）：", default=".md")
        if dlg.exec() != QDialog.Accepted or not dlg.text_value():
            return
        name = dlg.text_value()
        if "." not in name:
            name += ".md"
        target = os.path.join(parent_dir, name)
        if os.path.exists(target):
            QMessageBox.warning(self, "新建失败", "同名文件已存在：%s" % name)
            return
        try:
            with open(target, "w", encoding="utf-8") as f:
                f.write("")
        except OSError as e:
            QMessageBox.warning(self, "新建失败", str(e))
            return
        self._refresh_tree(target)
        # 新建的 md 文件直接进入编辑
        if os.path.splitext(name)[1].lower() == ".md":
            self.load(target)
        self.hint.setText("已新建文件 %s" % name)

    def rename_current(self):
        path = self.selected_path()
        if not path:
            QMessageBox.warning(self, "提示", "请先选择要重命名的文件或文件夹")
            return
        dlg = _NameDialog(self, "重命名", "新名称：", default=os.path.basename(path))
        if dlg.exec() != QDialog.Accepted or not dlg.text_value():
            return
        new_name = dlg.text_value()
        if new_name == os.path.basename(path):
            return
        target = os.path.join(os.path.dirname(path), new_name)
        if os.path.exists(target):
            QMessageBox.warning(self, "重命名失败", "同名已存在")
            return
        try:
            os.rename(path, target)
        except OSError as e:
            QMessageBox.warning(self, "重命名失败", str(e))
            return
        if self.current and self.current == path:
            self.current = target
        self._refresh_tree(target)
        self.hint.setText("已重命名为 %s" % new_name)

    def move_to_folder(self):
        path = self.selected_path()
        if not path:
            QMessageBox.warning(self, "提示", "请先选择要移动的文件或文件夹")
            return
        dirs = []
        for entry in os.listdir(F.library_dir()):
            full = os.path.join(F.library_dir(), entry)
            if os.path.isdir(full) and entry not in F.HIDDEN_DIRS:
                dirs.append(full)
        if not dirs:
            QMessageBox.information(self, "移动", "当前没有可移动到的文件夹，请先新建文件夹")
            return
        # 用列表让用户选目标文件夹
        box = QDialog(self)
        box.setWindowTitle("移动到")
        box.setModal(True)
        box.setFixedWidth(360)
        lab = QLabel("选择目标文件夹：")
        lst = QListWidget()
        for d in dirs:
            lst.addItem(os.path.basename(d))
        lst.setCurrentRow(0)
        ok = QPushButton("确定")
        ok.setObjectName("primary")
        cancel = QPushButton("取消")
        ok.clicked.connect(box.accept)
        cancel.clicked.connect(box.reject)
        btns = QHBoxLayout()
        btns.addStretch()
        btns.addWidget(cancel)
        btns.addWidget(ok)
        lay = QVBoxLayout(box)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(14)
        lay.addWidget(lab)
        lay.addWidget(lst)
        lay.addLayout(btns)
        if box.exec() != QDialog.Accepted or lst.currentRow() < 0:
            return
        target_dir = dirs[lst.currentRow()]
        if os.path.dirname(path) == target_dir:
            return
        target = os.path.join(target_dir, os.path.basename(path))
        if os.path.exists(target):
            QMessageBox.warning(self, "移动失败", "目标文件夹已有同名文件")
            return
        try:
            shutil.move(path, target)
        except OSError as e:
            QMessageBox.warning(self, "移动失败", str(e))
            return
        if self.current and self.current.startswith(path):
            self.current = self.current.replace(path, target, 1)
        self._refresh_tree(target)
        self.hint.setText("已移动到 %s" % os.path.basename(target_dir))

    def import_files(self, target_dir=None):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "导入文件", "", "支持的文件 (*.pdf *.md *.txt *.mp4 *.mov *.mkv *.png *.jpg *.jpeg);;所有文件 (*)")
        if not paths:
            return
        ok, failed = F.import_files(paths, target_dir)
        msg = "已导入 %d 个文件" % ok
        if failed:
            msg += "，失败：%s" % "、".join(failed)
        self.hint.setText(msg)
        self._refresh_tree()

    def tree_menu(self, pos):
        idx = self.tree.indexAt(pos)
        menu = QMenu(self)
        src = self._src_index(idx) if idx.isValid() else None
        path = self.model.filePath(src) if src and src.isValid() else None

        if path and os.path.isdir(path):
            act_newdir = menu.addAction("新建子文件夹")
            act_newdir.triggered.connect(lambda: self.new_folder(path))
            act_newfile = menu.addAction("新建文件")
            act_newfile.triggered.connect(lambda: self.new_file(path))
            menu.addSeparator()
            act_import_here = menu.addAction("导入文件到此处…")
            act_import_here.triggered.connect(lambda: self.import_files(path))
        elif path and os.path.isfile(path):
            act_open = menu.addAction("打开")
            act_open.triggered.connect(lambda: self.load(path))
            menu.addSeparator()
            act_move = menu.addAction("移动到文件夹…")
            act_move.triggered.connect(self.move_to_folder)
            act_ren = menu.addAction("重命名")
            act_ren.triggered.connect(self.rename_current)
            act_del = menu.addAction("删除")
            act_del.triggered.connect(self.delete_current)
        else:
            act_newdir = menu.addAction("新建文件夹")
            act_newdir.triggered.connect(lambda: self.new_folder(F.library_dir()))
            act_newfile = menu.addAction("新建文件")
            act_newfile.triggered.connect(lambda: self.new_file(F.library_dir()))
            menu.addSeparator()
            act_import = menu.addAction("导入文件到资料库…")
            act_import.triggered.connect(self.import_files)
        menu.addSeparator()
        act_open_dir = menu.addAction("在资源管理器中打开")
        act_open_dir.triggered.connect(self.open_in_explorer)
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def delete_current(self):
        path = self.selected_path()
        if not path:
            QMessageBox.warning(self, "提示", "请先在左侧选择要删除的文件或文件夹")
            return
        name = os.path.basename(path)
        kind = "文件夹" if os.path.isdir(path) else "文件"
        if QMessageBox.question(self, "删除", "确定删除%s「%s」吗？此操作不可恢复。" % (kind, name)) != QMessageBox.Yes:
            return
        try:
            if os.path.isdir(path):
                shutil.rmtree(path)
            else:
                os.remove(path)
        except OSError as e:
            QMessageBox.warning(self, "删除失败", str(e))
            return
        if self.current and self.current.startswith(path):
            self.current = None
            self.stack.setCurrentIndex(6)
            self._current_kind = None
        self._refresh_tree()
        self.hint.setText("已删除 %s" % name)

    def open_in_explorer(self):
        target = self.selected_path() or F.library_dir()
        os.startfile(target)

    # ---------- 兼容旧接口：从「市场情绪」打开当日笔记 ----------
    def open_day(self, day):
        path = J.note_path(day)
        if not os.path.exists(path):
            with open(path, "w", encoding="utf-8") as f:
                f.write("")
        src = self.model.index(path)
        self.tree.setCurrentIndex(self.proxy.mapFromSource(src))
        self.load(path)

    # ---------- 复盘笔记：按模板新建 / 周月复盘 ----------
    def new_note(self):
        """按复盘模板新建笔记（自动填充行情/自选股/交易数据），点击时选择日期。"""
        dlg = _DateDialog(self)
        if dlg.exec() != QDialog.Accepted:
            return
        day = dlg.get_date()
        if J.load(day).strip() and QMessageBox.question(self, "覆盖", "%s 已有笔记，覆盖吗？" % day) != QMessageBox.Yes:
            return
        watch = ["| 代码 | 名称 | 现价 | T+3 | T+10 | T+30 | 换手率 | 状态 |",
                 "|---|---|---|---|---|---|---|---|"]
        for res in self.get_results():
            state, _ = state_text(res)
            to = res["turnover"]
            watch.append("| %s | %s | %.2f | %s | %s | %s | %s | %s |" % (
                res["code"], res["name"], res["price"], pct(res["rules"][0]["cur"]), pct(res["rules"][1]["cur"]),
                pct(res["rules"][2]["cur"]), "%.0f倍" % to["ratio"] if to["ratio"] < 1e6 else "极高", state))
        lines = ["- %s %s %s %s股 @%.2f" % (t[1], t[2], t[3], t[4], t[6]) for t in self.get_trades() if t[1] == day]
        m = self.get_market(day)
        market = "- 市场数据：%s\n" % S.summary(m) if m else ""
        path = J.note_path(day)
        self.editor.setPlainText(J.template(day, market, "\n".join(watch), "\n".join(lines)))
        self.current = path
        self._current_kind = "md"
        self.toggle.setChecked(False)
        self.toggle.setText("预览")
        self.b_save.setEnabled(True)
        self.toggle.setEnabled(True)
        self.stack.setCurrentIndex(0)
        self.hint.setText("已生成复盘模板，点「保存」写入 %s" % os.path.basename(path))
        self._refresh_tree(path)

    def make_review(self, kind):
        """生成周 / 月复盘（汇总区间内每日笔记的做对做错与反思）。"""
        path, n = J.period_review(kind)
        self._refresh_tree(path)
        self.load(path)
        self.hint.setText("已汇总 %d 天的每日笔记" % n)


class MarketTab(QWidget):
    """市场情绪：月历 + 当日涨停池。"""

    HEAD = ["一", "二", "三", "四", "五", "六", "日"]

    def __init__(self, open_note, write_note=None):
        super().__init__()
        self.open_note = open_note
        self.write_note = write_note    # 把小结写入当日笔记，由主窗口提供
        self.go_settings = None
        self.thread = None
        self.r = None                    # 当前选中日期的记录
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
        self.b_ai = QPushButton("AI 生成小结")
        self.b_ai.setEnabled(False)
        self.b_ai.setToolTip("根据当天的市场数据生成情绪小结，确认后写入当日笔记")
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addWidget(b_note)
        btn_row.addWidget(self.b_ai)
        btn_row.addStretch()
        right = QVBoxLayout()
        right.setSpacing(8)
        right.addWidget(self.day_label)
        right.addWidget(self.day_summary)
        right.addWidget(self.pool, 1)
        right.addLayout(btn_row)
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
        self.b_ai.clicked.connect(self.ai_brief)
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
        self.r = r
        self.b_ai.setEnabled(bool(r))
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

    def ai_brief(self):
        """根据选中日期的市场数据生成情绪小结，预览确认后写入当日笔记。"""
        r = self.r
        if not r or not ai_ready(self, self.go_settings) or self.thread:
            return
        self.b_ai.setEnabled(False)
        self.status.setText("正在生成 %s 的市场情绪小结，请稍候…" % r["day"])
        self.thread = Worker(lambda: AI.market_brief(r, S.get(r["day"], before=True)))
        self.thread.done.connect(self._brief_done)
        self.thread.fail.connect(self._brief_fail)
        self.thread.start()

    def _brief_end(self):
        self.thread = None
        self.b_ai.setEnabled(bool(self.r))
        self.status.setText("")

    def _brief_fail(self, msg):
        self._brief_end()
        self.status.setText("生成失败：%s" % msg)

    def _brief_done(self, text):
        self._brief_end()
        day = self.r["day"]
        dlg = AiResultDialog(
            self, "市场情绪小结",
            "AI 根据 %s 的市场数据生成，可以直接修改。确认后写入当日笔记；再次生成会替换笔记里原有的小结。" % day,
            text, "写入当日笔记")
        if dlg.exec() == QDialog.Accepted and dlg.text().strip() and self.write_note:
            self.write_note(day, dlg.text())


class SeatsDialog(QDialog):
    """管理追踪席位关键词：名单存 data/seats.json，按「包含」匹配席位名称。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(APP_NAME + " · 管理席位")
        self.resize(480, 400)
        self.setModal(True)
        self.seats = SE.load_seats()
        note = QLabel("关键词按「包含」匹配席位名称（如「机构专用」可匹配所有机构席位）；"
                      "新增后点「回补历史」可为新席位补最近 20 个交易日的数据。")
        note.setObjectName("muted")
        note.setWordWrap(True)
        self.listw = QListWidget()
        self.input = QLineEdit()
        self.input.setPlaceholderText("输入席位关键词，如：上塘路 / 机构专用 / 深股通")
        b_add, b_del = QPushButton("添加"), QPushButton("删除选中")
        b_ok = QPushButton("确定")
        b_ok.setObjectName("primary")
        b_ok.setDefault(True)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self.input, 1)
        row.addWidget(b_add)
        row.addWidget(b_del)
        btns = QHBoxLayout()
        btns.addStretch()
        btns.addWidget(b_ok)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 18, 18, 18)
        lay.setSpacing(10)
        lay.addWidget(note)
        lay.addWidget(self.listw, 1)
        lay.addLayout(row)
        lay.addLayout(btns)
        b_add.clicked.connect(self._add)
        b_del.clicked.connect(self._del)
        b_ok.clicked.connect(self.accept)
        self._reload()

    def _reload(self):
        self.listw.clear()
        for it in self.seats:
            text = "%s（%s）" % (it["kw"], it["note"]) if it.get("note") else it["kw"]
            self.listw.addItem(QListWidgetItem(text))

    def _add(self):
        kw = self.input.text().strip()
        if kw and all(x["kw"] != kw for x in self.seats):
            self.seats.append({"kw": kw, "note": ""})
            self._reload()
        self.input.clear()

    def _del(self):
        r = self.listw.currentRow()
        if 0 <= r < len(self.seats):
            self.seats.pop(r)
            self._reload()

    def accept(self):
        SE.save_seats(self.seats)
        super().accept()


class SeatTab(QWidget):
    """席位追踪：追踪席位当日动向、席位档案与单席位历史明细。"""

    HINT = ("每个交易日收盘后点一次「刷新」，当天席位数据存入本机数据库；"
            "历史查询全部走本地，不再发网络请求。")
    BUSY_Q = "正在计算席位档案与明细…"

    def __init__(self):
        super().__init__()
        self.go_settings = None
        self.write_note = None        # 写当日笔记，由主窗口注入
        self.thread = None            # 抓取 / 回补 / AI 后台线程
        self.qthread = None           # 档案与明细计算线程（含次日涨幅）
        self.day = self._init_day()
        self.selected_kw = None
        self.selected_name = None     # 选中席位的显示名（营业部全名）
        self.hits, self.stats, self.hist = [], [], []

        self.status = QLabel("")
        self.status.setObjectName("muted")
        self.status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.status.setVisible(False)

        b_prev, b_next = QPushButton("◀ 上一交易日"), QPushButton("下一交易日 ▶")
        self.day_label = QLabel()
        self.day_label.setObjectName("pageTitle")
        b_ref = QPushButton("刷新")
        b_ref.setObjectName("primary")
        b_back = QPushButton("回补历史")
        b_back.setToolTip("一次性补抓最近 20 个交易日的数据（已抓过的自动跳过）")
        b_seats = QPushButton("管理席位")
        self.b_ai = QPushButton("AI 席位小结")
        self.b_ai.setEnabled(False)
        self.b_ai.setToolTip("根据当日席位动向生成小结，确认后写入当日笔记")

        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(b_prev)
        bar.addWidget(self.day_label)
        bar.addWidget(b_next)
        bar.addSpacing(16)
        bar.addWidget(b_ref)
        bar.addWidget(b_back)
        bar.addWidget(b_seats)
        bar.addWidget(self.b_ai)
        bar.addStretch()
        # 状态提示复用工具栏右侧提示位（有状态时替换提示、无状态时恢复提示），不额外占一行
        self.hint = QLabel("收盘后点一次「刷新」入库，历史查询走本地")
        self.hint.setObjectName("muted")
        bar.addWidget(self.status, 3)
        bar.addWidget(self.hint)

        self.archive = mk_table(["追踪席位", "近30日上榜", "累计净买(万)", "平均次日涨幅", "最近上榜", "备注"])
        self.hits_tb = mk_table(["席位", "股票", "买入(万)", "卖出(万)", "净额(万)", "当日涨跌", "上榜原因"])
        self.detail = mk_table(["日期", "股票", "买入(万)", "卖出(万)", "净额(万)", "当日涨跌", "次日涨跌", "上榜原因"])
        self.detail_label = QLabel("选中席位近期明细（点击上方席位行切换）")
        self.detail_label.setObjectName("muted")

        # 紧凑表格：缩小单元格纵向内边距（行高保持全局 30px）
        for _t in (self.archive, self.hits_tb, self.detail):
            _t.setObjectName("compact")

        # —— 列宽策略：关键列（日期/席位/股票/最近上榜）给足宽度不截断；
        #    数字列右对齐、贴合内容；长文本列（备注/上榜原因）弹性填充剩余 ——
        # 席位档案（备注移到末尾作弹性列，主键+指标列紧凑居中）
        _ah = self.archive.horizontalHeader()
        _ah.setStretchLastSection(False)
        _ah.setSectionResizeMode(QHeaderView.Interactive)
        for col, w in {0: 224, 1: 90, 2: 120, 3: 120, 4: 100, 5: 160}.items():
            self.archive.setColumnWidth(col, w)
        _ah.setSectionResizeMode(5, QHeaderView.Stretch)   # 备注列弹性
        # 当日动向：席位显示营业部全名（与席位档案一致），股票固定宽；上榜原因弹性
        _hh = self.hits_tb.horizontalHeader()
        _hh.setStretchLastSection(False)
        _hh.setSectionResizeMode(QHeaderView.Interactive)
        for col, w in {0: 224, 1: 138, 2: 88, 3: 88, 4: 92, 5: 84, 6: 150}.items():
            self.hits_tb.setColumnWidth(col, w)
        _hh.setSectionResizeMode(6, QHeaderView.Stretch)   # 上榜原因弹性
        # 近期明细：日期/股票给足宽度完整展示；上榜原因弹性
        _dh = self.detail.horizontalHeader()
        _dh.setStretchLastSection(False)
        _dh.setSectionResizeMode(QHeaderView.Interactive)
        for col, w in {0: 112, 1: 140, 2: 88, 3: 88, 4: 92, 5: 84, 6: 84, 7: 150}.items():
            self.detail.setColumnWidth(col, w)
        _dh.setSectionResizeMode(7, QHeaderView.Stretch)   # 上榜原因弹性

        # 当日动向至少显示 3 行、席位档案至少完整显示 5 行（行高 30px + 表头）
        self.hits_tb.setMinimumHeight(30 * 3 + 40)
        self.archive.setMinimumHeight(30 * 5 + 40)
        self.detail.setMinimumHeight(30 * 4 + 40)

        # 表头提示：说明各列口径，悬浮可查
        for tb, tips in (
            (self.archive, ["席位简称", "近 30 个交易日上榜次数", "近 30 日累计净买入（万元）",
                            "上榜次日平均涨跌幅", "最近一次上榜日期", "席位全称 / 备注"]),
            (self.hits_tb, ["席位简称", "股票（代码 名称）", "当日买入（万元）", "当日卖出（万元）",
                            "净买入（万元）", "当日涨跌幅", "上榜原因"]),
            (self.detail, ["交易日", "股票（代码 名称）", "买入（万元）", "卖出（万元）",
                           "净买入（万元）", "当日涨跌幅", "次日涨跌幅", "上榜原因"]),
        ):
            for i, tip in enumerate(tips):
                tb.horizontalHeaderItem(i).setToolTip(tip)

        # 自上而下：当日动向 → 席位档案 → 近期明细
        cap_hits = QLabel("当日动向（追踪席位）")
        cap_hits.setObjectName("muted")
        hits_box = QVBoxLayout()
        hits_box.setSpacing(6)
        hits_box.addWidget(cap_hits)
        hits_box.addWidget(self.hits_tb, 1)
        hits_w = QWidget()
        hits_w.setLayout(hits_box)

        cap_arch = QLabel("席位档案（近 30 日）")
        cap_arch.setObjectName("muted")
        arch_box = QVBoxLayout()
        arch_box.setSpacing(6)
        arch_box.addWidget(cap_arch)
        arch_box.addWidget(self.archive, 1)
        arch_w = QWidget()
        arch_w.setLayout(arch_box)

        detail_box = QVBoxLayout()
        detail_box.setSpacing(6)
        detail_box.addWidget(self.detail_label)
        detail_box.addWidget(self.detail, 1)
        detail_w = QWidget()
        detail_w.setLayout(detail_box)

        split = QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(hits_w)
        split.addWidget(arch_w)
        split.addWidget(detail_w)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        split.setStretchFactor(2, 4)
        split.setSizes([190, 240, 360])

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 12)
        lay.setSpacing(6)
        lay.addLayout(bar)
        lay.addWidget(split, 1)

        b_prev.clicked.connect(lambda: self.shift(-1))
        b_next.clicked.connect(lambda: self.shift(1))
        b_ref.clicked.connect(self.refresh)
        b_back.clicked.connect(self.backfill)
        b_seats.clicked.connect(self.manage_seats)
        self.b_ai.clicked.connect(self.ai_brief)
        self.archive.cellClicked.connect(self.pick_seat)

        self.paint()
        self.requery()

    def _set_status(self, text):
        """状态提示：显示在工具栏右侧（替换提示语），无状态时隐藏不占空间、不引起布局跳动。"""
        self.status.setText(text)
        self.status.setToolTip(text)
        self.status.setVisible(bool(text))
        self.hint.setVisible(not text)

    def _init_day(self):
        """初始日期：默认今天（非交易日时向前取最近交易日），不再停留在上次抓取日。"""
        today = dt.date.today()
        holidays = D.load_holidays()
        if today.weekday() >= 5 or today.isoformat() in holidays:
            return SE.prev_day(today.isoformat(), holidays)
        return today.isoformat()

    def auto_load(self):
        """启动时自动定位到当日：本地已有数据直接展示，没有则自动抓取一次。"""
        if not SE.day_summary(self.day):
            self.refresh()

    # ---------- 绘制 ----------

    def paint(self):
        d = dt.date.fromisoformat(self.day)
        self.day_label.setText("%s 周%s" % (self.day, D.WEEK[d.weekday()]))
        self.hits = SE.day_hits(self.day, [s["kw"] for s in SE.load_seats()])
        self.b_ai.setEnabled(bool(self.hits))
        self._paint_hits()
        self._paint_archive()

    def _paint_hits(self):
        self.hits_tb.setRowCount(0)
        for h in self.hits:
            i = self.hits_tb.rowCount()
            self.hits_tb.insertRow(i)
            chg = h["chg"] or 0.0
            self.hits_tb.setItem(i, 0, cell(h["seat"], None, Qt.AlignLeft | Qt.AlignVCenter, tip=h["seat"]))
            self.hits_tb.setItem(i, 1, cell("%s %s" % (h["code"], h["name"]), None, Qt.AlignLeft | Qt.AlignVCenter,
                                            tip="%s %s" % (h["code"], h["name"])))
            self.hits_tb.setItem(i, 2, cell(_wan(h["buy"]), None, Qt.AlignRight | Qt.AlignVCenter))
            self.hits_tb.setItem(i, 3, cell(_wan(h["sell"]), None, Qt.AlignRight | Qt.AlignVCenter))
            self.hits_tb.setItem(i, 4, cell(_wan(h["net"]), RED if h["net"] > 0 else (GREEN if h["net"] < 0 else GRAY),
                                            Qt.AlignRight | Qt.AlignVCenter))
            self.hits_tb.setItem(i, 5, cell("%+.1f%%" % chg, RED if chg > 0 else (GREEN if chg < 0 else GRAY),
                                            Qt.AlignRight | Qt.AlignVCenter))
            self.hits_tb.setItem(i, 6, cell(h["why"], None, Qt.AlignLeft | Qt.AlignVCenter, tip=h["why"]))

    def _paint_archive(self):
        # 重建行会重置滚动位置：先记下滚动条位置，重建并恢复选中后再还原
        vsb = self.archive.verticalScrollBar()
        hsb = self.archive.horizontalScrollBar()
        vpos, hpos = vsb.value(), hsb.value()
        self.archive.setRowCount(0)
        sel_row = -1
        for s in self.stats:
            i = self.archive.rowCount()
            self.archive.insertRow(i)
            chg = s["next_chg"] or 0.0
            full = s.get("seat") or s.get("note") or s["kw"]
            it = cell(full, None, Qt.AlignLeft | Qt.AlignVCenter, tip=full)
            it.setData(Qt.UserRole, s["kw"])
            self.archive.setItem(i, 0, it)
            if self.selected_kw and s["kw"] == self.selected_kw:
                sel_row = i
            self.archive.setItem(i, 1, cell(s["count"], None, Qt.AlignRight | Qt.AlignVCenter))
            self.archive.setItem(i, 2, cell(_wan(s["net"]), RED if s["net"] > 0 else (GREEN if s["net"] < 0 else GRAY),
                                            Qt.AlignRight | Qt.AlignVCenter))
            self.archive.setItem(i, 3, cell("%+.1f%%" % chg if s["next_chg"] is not None else "—",
                                            RED if chg > 0 else (GREEN if chg < 0 else GRAY),
                                            Qt.AlignRight | Qt.AlignVCenter))
            self.archive.setItem(i, 4, cell(s["last"] or "—"))
            self.archive.setItem(i, 5, cell(s["note"], None, Qt.AlignLeft | Qt.AlignVCenter, tip=s["note"]))
        # 重建行会清掉选中状态：按当前选中席位恢复高亮
        if sel_row >= 0:
            self.archive.selectRow(sel_row)
        else:
            self.archive.clearSelection()
        vsb.setValue(vpos)
        hsb.setValue(hpos)

    def _paint_detail(self):
        self.detail.setRowCount(0)
        if not self.selected_kw:
            self.detail_label.setText("选中席位近期明细（点击上方席位行切换）")
            return
        self.detail_label.setText("「%s」近期明细（最新 %d 条）" % (self.selected_name or self.selected_kw, len(self.hist)))
        for h in self.hist:
            i = self.detail.rowCount()
            self.detail.insertRow(i)
            chg = h["chg"] or 0.0
            nxt = h["next_chg"]
            self.detail.setItem(i, 0, cell(h["day"]))
            self.detail.setItem(i, 1, cell("%s %s" % (h["code"], h["name"]), None, Qt.AlignLeft | Qt.AlignVCenter,
                                           tip="%s %s" % (h["code"], h["name"])))
            self.detail.setItem(i, 2, cell(_wan(h["buy"]), None, Qt.AlignRight | Qt.AlignVCenter))
            self.detail.setItem(i, 3, cell(_wan(h["sell"]), None, Qt.AlignRight | Qt.AlignVCenter))
            self.detail.setItem(i, 4, cell(_wan(h["net"]), RED if h["net"] > 0 else (GREEN if h["net"] < 0 else GRAY),
                                            Qt.AlignRight | Qt.AlignVCenter))
            self.detail.setItem(i, 5, cell("%+.1f%%" % chg, RED if chg > 0 else (GREEN if chg < 0 else GRAY),
                                            Qt.AlignRight | Qt.AlignVCenter))
            self.detail.setItem(i, 6, cell("%+.1f%%" % nxt if nxt is not None else "—",
                                           RED if (nxt or 0) > 0 else (GREEN if (nxt or 0) < 0 else GRAY),
                                           Qt.AlignRight | Qt.AlignVCenter))
            self.detail.setItem(i, 7, cell(h["why"], None, Qt.AlignLeft | Qt.AlignVCenter, tip=h["why"]))

    # ---------- 交互 ----------

    def shift(self, d):
        if self.thread:
            return
        if d > 0:
            nxt = SE.next_day(self.day)
            if nxt > dt.date.today().isoformat():
                return
            self.day = nxt
        else:
            self.day = SE.prev_day(self.day)
        self.paint()

    def pick_seat(self, row, _col):
        item = self.archive.item(row, 0)
        if not item:
            return
        self.selected_kw = item.data(Qt.UserRole) or item.text()
        self.selected_name = item.text()
        # 仅切换席位明细，不重算席位档案，也不重建档案表，避免页面跳动
        self.requery(hist_only=True)

    def manage_seats(self):
        dlg = SeatsDialog(self)
        if dlg.exec() == QDialog.Accepted:
            self.selected_kw = None
            self.selected_name = None
            self.paint()
            self.requery()

    # ---------- 抓取 ----------

    def refresh(self):
        if self.thread:
            return
        today = dt.date.today()
        holidays = D.load_holidays()
        if not SE.day_summary(self.day) and (today.weekday() >= 5 or today.isoformat() in holidays):
            # 周末/节假日打开时，自动改抓最近一个交易日
            self.day = SE.prev_day(today.isoformat(), holidays)
            self.paint()
        if SE.day_summary(self.day):
            self._set_status("%s 的数据已在本地（每个交易日只抓一次）。" % self.day)
            return
        day = self.day
        self._set_status("正在获取 %s 的席位数据…" % day)
        self.thread = Worker(lambda: SE.fetch_day(day))
        self.thread.done.connect(self.on_done)
        self.thread.fail.connect(self.on_fail)
        self.thread.start()

    def on_done(self, day):
        self.thread = None
        self._set_status("已记录 %s 的席位数据。" % day)
        self.paint()
        self.requery()

    def on_fail(self, msg):
        self.thread = None
        self._set_status("获取失败：%s" % msg)

    def backfill(self):
        if self.thread:
            return
        self._set_status("正在回补近 20 个交易日的席位数据，约需 1~2 分钟…")
        self.thread = Worker(lambda: SE.backfill(20))
        self.thread.done.connect(self._back_done)
        self.thread.fail.connect(self.on_fail)
        self.thread.start()

    def _back_done(self, n):
        self.thread = None
        self._set_status("回补完成，本次新抓取 %d 个交易日。" % n if n
                         else "近 20 个交易日数据已齐全，无需回补。")
        self.paint()
        self.requery()

    # ---------- 本地查询 ----------

    def requery(self, hist_only=False):
        """后台重算席位档案与选中席位明细（次日涨幅依赖行情缓存）。

        hist_only=True 时只查选中席位的近期明细，用于点击席位行切换，避免整表重建。
        """
        if self.qthread:
            return
        kw = self.selected_kw
        self._q_kw = kw
        if hist_only:
            fn = lambda: {"hist": SE.seat_history(kw) if kw else []}
        else:
            seats = SE.load_seats()
            if SE.fetched_days():
                self._set_status(self.BUSY_Q)
            fn = lambda: {"stats": SE.seat_stats(seats),
                          "hist": SE.seat_history(kw) if kw else []}
        self.qthread = Worker(fn)
        self.qthread.done.connect(self._q_done)
        self.qthread.fail.connect(self._q_fail)
        self.qthread.start()

    def _q_done(self, res):
        self.qthread = None
        if "stats" in res:
            self.stats = res["stats"]
            self._paint_archive()
        if self.selected_kw == self._q_kw:
            self.hist = res["hist"]
            self._paint_detail()
        if self.status.text() == self.BUSY_Q and not self.thread:
            self._set_status("")
        # 计算期间又点了别的席位：补查最新选中的席位明细
        if self.selected_kw != self._q_kw:
            self.requery(hist_only=True)

    def _q_fail(self, msg):
        self.qthread = None
        self._set_status("席位档案计算失败：%s" % msg)
        if self.selected_kw != self._q_kw:
            self.requery(hist_only=True)

    # ---------- AI 小结 ----------

    def ai_brief(self):
        """根据当日席位动向生成小结，预览确认后写入当日笔记。"""
        if not self.hits or not ai_ready(self, self.go_settings) or self.thread:
            return
        day, hits, stats = self.day, self.hits, self.stats
        self.b_ai.setEnabled(False)
        self._set_status("正在生成 %s 的席位小结，请稍候…" % day)
        self.thread = Worker(lambda: AI.seat_brief(day, hits, stats))
        self.thread.done.connect(self._brief_done)
        self.thread.fail.connect(self._brief_fail)
        self.thread.start()

    def _brief_end(self):
        self.thread = None
        self.b_ai.setEnabled(bool(self.hits))
        self._set_status("")

    def _brief_fail(self, msg):
        self._brief_end()
        self._set_status("生成失败：%s" % msg)

    def _brief_done(self, text):
        self._brief_end()
        day = self.day
        dlg = AiResultDialog(
            self, "席位动向小结",
            "AI 根据 %s 的席位数据生成，可以直接修改。确认后写入当日笔记；再次生成会替换笔记里原有的小结。" % day,
            text, "写入当日笔记")
        if dlg.exec() == QDialog.Accepted and dlg.text().strip() and self.write_note:
            self.write_note(day, dlg.text(), AI.SEAT_HEADING)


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


class NewPasswordDialog(QDialog):
    """在设置页设置或修改启动密码：输入两次新密码。"""

    def __init__(self, parent=None, title="设置启动密码"):
        super().__init__(parent)
        self.setWindowTitle(APP_NAME + " · " + title)
        self.setModal(True)
        self.setFixedWidth(340)
        head = QLabel(title)
        head.setObjectName("pageTitle")
        hint = QLabel("密码仅本地保存，忘记无法找回。")
        hint.setObjectName("muted")
        self.pw1 = QLineEdit()
        self.pw1.setEchoMode(QLineEdit.Password)
        self.pw1.setPlaceholderText("输入新密码（至少 4 位）")
        self.pw2 = QLineEdit()
        self.pw2.setEchoMode(QLineEdit.Password)
        self.pw2.setPlaceholderText("再次输入确认")
        self.ok = QPushButton("确定")
        self.ok.setObjectName("primary")
        self.ok.setDefault(True)
        cancel = QPushButton("取消")
        form = QFormLayout()
        form.addRow("新密码", self.pw1)
        form.addRow("确认密码", self.pw2)
        btns = QHBoxLayout()
        btns.addStretch()
        btns.addWidget(cancel)
        btns.addWidget(self.ok)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(12)
        lay.addWidget(head)
        lay.addWidget(hint)
        lay.addLayout(form)
        lay.addLayout(btns)
        self.ok.clicked.connect(self._try)
        cancel.clicked.connect(self.reject)
        for e in (self.pw1, self.pw2):
            e.returnPressed.connect(self._try)

    def _try(self):
        pw = self.pw1.text()
        if len(pw) < 4:
            QMessageBox.warning(self, "提示", "密码至少 4 位")
            return
        if pw != self.pw2.text():
            QMessageBox.warning(self, "提示", "两次输入不一致，请重新输入")
            self.pw1.clear()
            self.pw2.clear()
            self.pw1.setFocus()
            return
        self.accept()

    def password(self):
        return self.pw1.text()


class SettingsTab(QWidget):
    """设置：启动密码开关、大模型 API 配置。"""

    def __init__(self):
        super().__init__()
        self.thread = None
        body = QVBoxLayout()
        body.setContentsMargins(24, 20, 24, 20)
        body.setSpacing(14)
        body.addWidget(self._build_password())
        body.addWidget(self._build_license())
        body.addWidget(self._build_llm())
        body.addStretch()
        inner = QWidget()
        inner.setObjectName("settingsBody")
        inner.setLayout(body)
        inner.setMaximumWidth(880)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        scroll.setWidget(inner)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(scroll)
        self._refresh_password()
        self._refresh_license()

    @staticmethod
    def _card(title, desc):
        card = QWidget()
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(10)
        t = QLabel(title)
        t.setObjectName("cardTitle")
        d = QLabel(desc)
        d.setObjectName("muted")
        d.setWordWrap(True)
        lay.addWidget(t)
        lay.addWidget(d)
        return card, lay

    @staticmethod
    def _section(text):
        """表单内的分组小标题（带细分隔线），用于基础/高级参数分块。"""
        w = QWidget()
        w.setObjectName("plain")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 12, 0, 2)
        lay.setSpacing(6)
        lbl = QLabel(text)
        lbl.setObjectName("formSection")
        lay.addWidget(lbl)
        line = QFrame()
        line.setObjectName("formDivider")
        line.setFrameShape(QFrame.HLine)
        line.setFrameShadow(QFrame.Plain)
        line.setFixedHeight(1)
        lay.addWidget(line)
        return w

    @staticmethod
    def _form(rows):
        """所有行共用同一个 QFormLayout，标签列与输入列自然对齐；
        行项为字符串时作为分组小标题插入。"""
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(12)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        form.setFormAlignment(Qt.AlignLeft | Qt.AlignTop)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        for item in rows:
            if isinstance(item, str):
                form.addRow(SettingsTab._section(item))
                continue
            label, field = item
            lbl = QLabel(label)
            lbl.setObjectName("formLabel")
            lbl.setMinimumWidth(88)
            if isinstance(field, QCheckBox):
                # 只占内容宽度，避免点击区被拉伸到整行
                field.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            else:
                field.setMinimumWidth(280)
                field.setMaximumWidth(560)
            form.addRow(lbl, field)
        return form

    # ---------- 启动密码 ----------
    def _build_password(self):
        card, lay = self._card("启动密码", "开启后，每次启动软件都需要输入密码才能进入。密码仅保存在本机，忘记后无法找回。")
        self.pw_state = QLabel()
        self.pw_state.setWordWrap(True)
        self.pw_toggle = QCheckBox("启动时要求输入密码")
        self.pw_change = QPushButton("修改密码")
        row = QHBoxLayout()
        row.addWidget(self.pw_change)
        row.addStretch()
        lay.addWidget(self.pw_state)
        lay.addWidget(self.pw_toggle)
        lay.addLayout(row)
        self.pw_toggle.clicked.connect(self.toggle_password)
        self.pw_change.clicked.connect(self.change_password)
        return card

    def _refresh_password(self):
        on = password_exists()
        self.pw_state.setText("当前状态：%s" % (
            "<span style='color:#1a9c4b;font-weight:600;'>已开启</span>，启动时需输入密码" if on
            else "<span style='color:#6b7280;'>已关闭</span>，启动后直接进入"))
        self.pw_toggle.setChecked(on)
        self.pw_change.setEnabled(on)

    # ---------- 在线授权 ----------

    def _build_license(self):
        card, lay = self._card(
            "在线授权", "本软件由发卡服务授权，激活后每小时自动续期；短时断网不影响使用（Token 有效期 30 天）。"
                       "换机或不再使用时注销本设备，可释放一个设备名额。")
        self.lic_state = QLabel()
        self.lic_state.setWordWrap(True)
        self.lic_release = QPushButton("注销本设备（释放名额）")
        self.lic_release.clicked.connect(self._release_license)
        row = QHBoxLayout()
        row.addWidget(self.lic_release)
        row.addStretch()
        lay.addWidget(self.lic_state)
        lay.addLayout(row)
        return card

    def _refresh_license(self):
        s = LC.status()
        if s["active"]:
            self.lic_state.setText("已授权：%s · 卡号 %s · 授权到期 %s · 机器码 %s" % (
                s["customer"] or "（未填客户名）", s["key"], s["expiry"] or "买断", LC.machine_code()))
            self.lic_release.setEnabled(True)
        else:
            self.lic_state.setText("<span style='color:#a4301c;font-weight:600;'>未激活或已过期</span>，"
                                   "重启软件输入授权码完成激活。")
            self.lic_release.setEnabled(False)

    def _release_license(self):
        if QMessageBox.question(self, "注销本设备",
                                "注销后本软件需重新输入授权码才能使用，同时释放一个设备名额给新机器。确定注销吗？") != QMessageBox.StandardButton.Yes:
            return
        try:
            LC.deactivate()
            self._refresh_license()
            QMessageBox.information(self, "注销本设备", "已注销并释放设备名额。重启软件后需重新激活。")
        except Exception as e:
            QMessageBox.warning(self, "注销失败", "请求未送达：%s\n本机授权未清除，可稍后再试。" % e)

    def toggle_password(self, checked):
        if checked and not password_exists():
            dlg = NewPasswordDialog(self, "设置启动密码")
            if dlg.exec() == QDialog.Accepted:
                set_password(dlg.password())
            else:
                self.pw_toggle.setChecked(False)
        elif not checked and password_exists():
            if QMessageBox.question(self, "关闭启动密码", "关闭后，任何人打开本软件都可以直接进入。确定关闭吗？") != QMessageBox.Yes:
                self.pw_toggle.setChecked(True)
                return
            clear_password()
        self._refresh_password()

    def change_password(self):
        dlg = NewPasswordDialog(self, "修改启动密码")
        if dlg.exec() == QDialog.Accepted:
            set_password(dlg.password())

    # ---------- 大模型 API ----------
    def _build_llm(self):
        card, lay = self._card(
            "大模型 API", "接入 OpenAI 兼容接口（DeepSeek、通义千问、智谱、Kimi、Ollama 等）。"
                           "密钥经本机加密后保存，只在调用接口时发送给所填的接口地址。")
        self.provider = QComboBox()
        self.provider.addItems(ST.PROVIDER_NAMES)
        self.base_url = QLineEdit()
        self.base_url.setPlaceholderText("https://api.deepseek.com")
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.Password)
        self.api_key.setPlaceholderText("sk-…（本地 Ollama 可留空）")
        self.show_key = QCheckBox("显示密钥")
        self.model = QLineEdit()
        self.model.setPlaceholderText("模型名称，以服务商官网为准")
        self.temperature = QDoubleSpinBox()
        self.temperature.setRange(0, 2)
        self.temperature.setSingleStep(0.1)
        self.temperature.setDecimals(1)
        self.max_tokens = QSpinBox()
        self.max_tokens.setRange(256, 65536)
        self.max_tokens.setSingleStep(256)
        self.max_tokens.setSuffix(" tokens")
        self.timeout = QSpinBox()
        self.timeout.setRange(5, 600)
        self.timeout.setSuffix(" 秒")
        # 扁平显示：不画右侧上下箭头，直接输入数字；高度与文本输入框对齐
        row_h = self.base_url.sizeHint().height()
        for box in (self.temperature, self.max_tokens, self.timeout):
            box.setButtonSymbols(QSpinBox.NoButtons)
            box.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            box.setFixedHeight(row_h)
        # 基础配置与高级参数放在同一个表单里，保证标签列、输入框起始位置完全对齐
        lay.addLayout(self._form([
            ("服务商", self.provider), ("接口地址", self.base_url), ("API 密钥", self.api_key),
            ("", self.show_key), ("模型", self.model),
            "高级参数",
            ("生成随机性", self.temperature), ("单次回复上限", self.max_tokens), ("超时时间", self.timeout),
        ]))

        self.b_save = QPushButton("保存配置")
        self.b_save.setObjectName("primary")
        self.b_test = QPushButton("测试连接")
        btns = QHBoxLayout()
        btns.setSpacing(8)
        btns.addWidget(self.b_save)
        btns.addWidget(self.b_test)
        btns.addStretch()
        lay.addLayout(btns)
        self.llm_state = QLabel()
        self.llm_state.setObjectName("muted")
        self.llm_state.setWordWrap(True)
        lay.addWidget(self.llm_state)

        self.provider.currentIndexChanged.connect(self.pick_provider)
        self.show_key.toggled.connect(self.toggle_key)
        self.b_save.clicked.connect(self.save_llm)
        self.b_test.clicked.connect(self.test_llm)
        self._fill_llm()
        return card

    def _fill_llm(self):
        cfg = ST.load()
        name = cfg.get("provider") or "自定义"
        self.provider.setCurrentIndex(ST.PROVIDER_NAMES.index(name) if name in ST.PROVIDER_NAMES else 0)
        self.base_url.setText(cfg.get("base_url") or "")
        self.model.setText(cfg.get("model") or "")
        try:
            self.api_key.setText(ST.api_key(cfg))
        except ValueError as e:
            self.api_key.clear()
            self.llm_state.setText(str(e))
        self.temperature.setValue(float(cfg.get("temperature", 0.7)))
        self.max_tokens.setValue(int(cfg.get("max_tokens", 2048)))
        self.timeout.setValue(int(cfg.get("timeout", 60)))

    def pick_provider(self, i):
        """选择预设服务商时自动填入地址和模型；地址已被改过则不覆盖。"""
        _, base, model = ST.PROVIDERS[i]
        if not base:
            return
        cur = self.base_url.text().strip()
        if cur and cur not in [p[1] for p in ST.PROVIDERS]:
            return
        self.base_url.setText(base)
        self.model.setText(model)

    def toggle_key(self, show):
        self.api_key.setEchoMode(QLineEdit.Normal if show else QLineEdit.Password)

    def form_cfg(self):
        return {
            "provider": self.provider.currentText(),
            "base_url": self.base_url.text().strip().rstrip("/"),
            "api_key": self.api_key.text().strip(),
            "model": self.model.text().strip(),
            "temperature": round(self.temperature.value(), 1),
            "max_tokens": self.max_tokens.value(),
            "timeout": self.timeout.value(),
        }

    def save_llm(self):
        cfg = self.form_cfg()
        if cfg["base_url"] and not cfg["base_url"].startswith(("http://", "https://")):
            QMessageBox.warning(self, "提示", "接口地址需以 http:// 或 https:// 开头")
            return
        if cfg["base_url"] and not cfg["model"]:
            QMessageBox.warning(self, "提示", "请填写模型名称")
            return
        cfg["api_key"] = ST.protect_key(cfg["api_key"])
        ST.save(cfg)
        self._fill_llm()
        self.llm_state.setText("已保存" if cfg["base_url"] else "已保存（未配置大模型）")

    def test_llm(self):
        cfg = self.form_cfg()
        if not (cfg["base_url"] and cfg["model"]):
            QMessageBox.warning(self, "提示", "请先填写接口地址和模型")
            return
        if self.thread:
            return
        self.b_test.setEnabled(False)
        self.llm_state.setText("正在连接，请稍候…")
        self.thread = Worker(lambda: ST.test_connection(cfg))
        self.thread.done.connect(self._test_done)
        self.thread.fail.connect(self._test_fail)
        self.thread.start()

    def _test_done(self, result):
        text, secs = result
        self._test_end("连接成功，耗时 %.1f 秒，模型回复：%s" % (secs, text))

    def _test_fail(self, msg):
        self._test_end("连接失败：%s" % msg)

    def _test_end(self, msg):
        self.thread = None
        self.b_test.setEnabled(True)
        self.llm_state.setText(msg)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1280, 820)
        self.setMinimumSize(960, 640)
        self.alert = AlertTab()
        self.notes = LibraryTab(lambda: self.alert.results, T.all_trades, S.get)
        self.settings = SettingsTab()
        go_settings = lambda: self.tabs.setCurrentWidget(self.settings)
        self.notes.go_settings = go_settings
        self.market = MarketTab(self.open_note, self.write_note)
        self.market.go_settings = go_settings
        self.seats = SeatTab()
        self.seats.go_settings = go_settings
        self.seats.write_note = self.write_note
        self.news = N.NewsTab()
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        for w, t in ((self.alert, "异动触发线"), (self.market, "市场情绪"), (self.seats, "席位追踪"),
                     (self.news, "每日资讯"), (self.notes, "资料库"), (TradeTab(), "交易记录"),
                     (self.settings, "设置")):
            self.tabs.addTab(w, t)
        holder = QWidget()
        hlay = QVBoxLayout(holder)
        hlay.setContentsMargins(8, 8, 8, 8)
        hlay.addWidget(self.tabs)
        self.setCentralWidget(holder)
        # 在线授权心跳:启动 5 分钟后首跳,此后每 60 分钟续一次 Token。
        # 断网/服务异常静默容忍(宽限期语义:Token 本身 30 天有效);被吊销才提示退出。
        self._hb = QTimer(self)
        self._hb.setInterval(60 * 60 * 1000)
        self._hb.timeout.connect(self._heartbeat)
        QTimer.singleShot(5 * 60 * 1000, self._heartbeat)
        self._hb.start()

    def open_note(self, day):
        self.notes.open_day(day)
        self.tabs.setCurrentWidget(self.notes)

    def _heartbeat(self):
        """续在线授权 Token;吊销(服务端清过本地状态)则提示并退出,其余失败按宽限期继续。"""
        if not LC.status()["active"]:
            return
        try:
            st = LC.heartbeat()
        except Exception:
            return  # 网络异常:宽限期内继续用,下个小时再试
        if not st["active"]:
            QMessageBox.warning(self, APP_NAME,
                                "在线授权已被停用（授权码被注销或吊销），软件即将退出。\n如有疑问请联系售卡方。")
            self.close()  # 走 closeEvent 的线程清理后自然退出

    def write_note(self, day, body, heading=None):
        """把 AI 生成的小结（默认市场情绪章节，可用 heading 指定其他章节）写入当日笔记，并切换到资料库。"""
        if self.notes.write_block(day, heading or AI.MARKET_HEADING, body, before="## 二、"):
            self.tabs.setCurrentWidget(self.notes)

    def closeEvent(self, e):
        for t in (self.alert.thread, self.market.thread, self.notes.thread, self.settings.thread,
                  self.seats.thread, self.seats.qthread, self.news.thread):
            if t and t.isRunning() and not t.wait(3000):
                # 网络请求无法中途打断；等待超时后强制结束，避免退出时报错
                t.terminate()
                t.wait(1000)
        super().closeEvent(e)


def main():
    app = QApplication(sys.argv)
    # 窗口 / 任务栏 / 标题栏图标（.ico 内含多个尺寸，Qt 按需要自动取）
    icon = _res_path("app.ico")
    if icon:
        app.setWindowIcon(QIcon(icon))
    app.setStyle("Fusion")
    # 统一选中高亮为浅蓝，避免 Fusion 默认深蓝选中块（尤其文件树的展开箭头列）
    from PySide6.QtGui import QColor, QPalette
    pal = app.palette()
    pal.setColor(QPalette.Highlight, QColor("#e8f0fe"))
    pal.setColor(QPalette.HighlightedText, QColor("#1f2329"))
    app.setPalette(pal)
    # 加载 Qt 中文翻译，让 QMessageBox / QFileDialog 等内置对话框按钮显示中文
    from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
    trans_dir = QLibraryInfo.path(QLibraryInfo.TranslationsPath)
    locale = QLocale(QLocale.Chinese, QLocale.China)
    for base in ("qtbase", "qt"):
        tr = QTranslator(app)
        if tr.load(locale, base, "_", trans_dir):
            app.installTranslator(tr)
    app.setStyleSheet(load_style())
    # 仅当启动密码已开启时才要求输入
    if password_exists():
        dlg = PasswordDialog()
        if dlg.exec() != QDialog.Accepted:
            sys.exit(0)
    # 在线授权闸:本地 Token 已过期/不存在时弹激活框,拒绝则退出
    if not LC.status()["active"]:
        dlg = LicenseDialog()
        if dlg.exec() != QDialog.Accepted:
            sys.exit(0)
    win = MainWindow()
    win.show()
    win.alert.refresh()
    win.market.refresh()
    win.seats.auto_load()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
