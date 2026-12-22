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

# 指数代码集合（无换手率概念）
_INDEX_CODES = {code for code, _ in INDEX.values()}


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
    """返回 [(日期, 收盘价, 换手率%)]，前复权（自动处理除权除息）。

    首选东方财富历史行情；若其连接被关闭（IP 被限流），自动降级到腾讯数据源。
    腾讯源无历史换手率，改用「当日成交量 / 流通股本」换算（指数换手率为 0）。
    """
    try:
        return _kline_eastmoney(code, market, lmt)
    except (ConnectionError, urllib.error.URLError, OSError, ValueError):
        return _kline_tencent(code, market, lmt)


def _kline_eastmoney(code, market, lmt):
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


# 腾讯股票代码前缀：沪市 sh、深市 sz
def _tx_symbol(code, market):
    prefix = "sh" if market == "1" else "sz"
    return prefix + code


def _get_tencent(url, gbk=False):
    """请求腾讯接口，返回文本（或 GBK 解码后文本）。"""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as r:
        raw = r.read()
        return raw.decode("gbk", "ignore") if gbk else raw.decode("utf-8", "ignore")


# 流通股本缓存：{symbol: 股数}，避免每只股票重复请求
_float_shares_cache = {}


def _float_shares(symbol):
    """腾讯实时接口取流通股本（股）。个股才有，指数无此字段。"""
    if symbol in _float_shares_cache:
        return _float_shares_cache[symbol]
    txt = _get_tencent("https://qt.gtimg.cn/q=%s" % symbol, gbk=True)
    fields = txt.split("~")
    # 字段 72 为流通股本（股），如 19405684991；缺失（指数/新股）时为 0
    try:
        shares = float(fields[72])
    except (IndexError, ValueError):
        shares = 0.0
    _float_shares_cache[symbol] = shares
    return shares


def _kline_tencent(code, market, lmt):
    """腾讯前复权日K。返回 [(日期, 收盘价, 换手率%)]。"""
    symbol = _tx_symbol(code, market)
    url = ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,,,%d,qfq" % (symbol, lmt))
    data = json.loads(_get_tencent(url))
    node = (data.get("data") or {}).get(symbol) or {}
    rows = node.get("qfqday") or node.get("day") or []
    if not rows:
        raise ValueError("没有取到 %s 的行情，请检查代码" % code)
    # 指数无换手率，个股才按「成交量/流通股本」换算
    shares = 0.0 if code in _INDEX_CODES else _float_shares(symbol)
    out = []
    for r in rows:
        day = r[0]
        close = float(r[2])
        # 换手率 = 成交量(手)×100 / 流通股本(股) ×100%；指数/无流通股本时记 0
        if shares > 0:
            turnover = float(r[5]) * 100.0 / shares * 100.0
        else:
            turnover = 0.0
        out.append((day, close, turnover))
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
