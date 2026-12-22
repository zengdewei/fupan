"""行情数据层：东方财富接口。"""
import datetime as dt
import json
import os
import time
import urllib.error
import urllib.request

UA = {"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"}

# 各板块对应的分类指数（交易所计算偏离值所用）
INDEX = {
    "sz": ("399107", "深证A指"),
    "sh": ("000002", "上证A股指数"),
    "cyb": ("399102", "创业板综"),
    "kcb": ("000688", "科创50"),
}
# 科创板的基准指数以交易所公告为准，如需调整改这个文件里的 kcb 即可。


def base_dir():
    if getattr(os.sys, "frozen", False):
        return os.path.dirname(os.sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _get(url, tries=3):
    """GET 并返回文本。连接被对方掐断（RemoteDisconnected）或超时时稍等后重试。"""
    req = urllib.request.Request(url, headers=UA)
    for i in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            if e.code < 500 or i == tries - 1:
                raise
        except (urllib.error.URLError, OSError):
            if i == tries - 1:
                raise ConnectionError("无法连接东方财富，连接被对方关闭。刚连续刷新过的话请过几分钟再试；"
                                      "一直失败请检查网络或代理设置") from None
        time.sleep(1 + 2 * i)


def secid(code):
    return ("1." if code[0] in "569" else "0.") + code


def board(code):
    if code.startswith(("300", "301")):
        return "cyb"
    if code.startswith(("688", "689")):
        return "kcb"
    return "sh" if code[0] in "569" else "sz"


def index_for(code):
    return INDEX[board(code)]


def kline(code, market, lmt=80):
    """返回 [(日期, 收盘价, 换手率%)]，前复权（自动处理除权除息）。"""
    url = ("https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=%s.%s"
           "&fields1=f1&fields2=f51,f53,f61&klt=101&fqt=1&end=20500101&lmt=%d" % (market, code, lmt))
    data = json.loads(_get(url)).get("data") or {}
    rows = data.get("klines") or []
    if not rows:
        raise ValueError("没有取到 %s 的行情，请检查代码" % code)
    out = []
    for r in rows:
        p = r.split(",")
        out.append((p[0], float(p[1]), float(p[2]) if p[2] != "-" else 0.0))
    return out


def market_of(code):
    return "1" if code[0] in "569" else "0"


def stock_name(code):
    url = "https://push2.eastmoney.com/api/qt/stock/get?secid=%s&fields=f57,f58" % secid(code)
    data = json.loads(_get(url)).get("data")
    if not data:
        raise ValueError("没有取到 %s 的名称，请检查代码" % code)
    return data["f58"]


def load_holidays():
    """休市日（周末以外的），文件 data/holidays.json，可自行增补。"""
    path = os.path.join(base_dir(), "data", "holidays.json")
    try:
        with open(path, encoding="utf-8") as f:
            return set(json.load(f))
    except OSError:
        return set()


def next_trading_days(last_day, count, holidays=None):
    """从 last_day 之后起，列出 count 个交易日（跳过周末和 holidays）。"""
    holidays = holidays or set()
    out, d = [], dt.date.fromisoformat(last_day)
    while len(out) < count:
        d += dt.timedelta(days=1)
        if d.weekday() < 5 and d.isoformat() not in holidays:
            out.append(d.isoformat())
    return out


WEEK = "一二三四五六日"


def fmt_day(day):
    d = dt.date.fromisoformat(day)
    return "%s 周%s" % (d.strftime("%m-%d"), WEEK[d.weekday()])
