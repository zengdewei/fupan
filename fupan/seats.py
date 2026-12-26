"""席位追踪：龙虎榜个股与营业部（席位）买卖明细。数据来自东方财富数据中心。

每个交易日收盘后点一次「刷新」，当天的数据存入本机 SQLite；之后的查询（席位档案、
历史明细、活跃排行）全部走本地库，不再发网络请求。对数据源的控制：每个交易日只抓
一次（fetch_log 去重）、分页间稍作停顿。追踪名单在 data/seats.json，按「包含」匹配
席位名称，可自行增删关键词。
"""
import datetime as dt
import json
import os
import sqlite3
import time
import urllib.parse

import data as D

_DC_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"

# 预置追踪名单（首次使用且无 seats.json 时生效），note 仅作备注展示
DEFAULT_SEATS = [
    {"kw": "上塘路", "note": "财通证券杭州上塘路"},
    {"kw": "桑田路", "note": "国盛证券宁波桑田路"},
    {"kw": "溧阳路", "note": "中信证券上海溧阳路"},
    {"kw": "呼家楼", "note": "北京呼家楼"},
]


def _db():
    os.makedirs(os.path.join(D.base_dir(), "data"), exist_ok=True)
    con = sqlite3.connect(os.path.join(D.base_dir(), "data", "market.db"))
    con.execute("CREATE TABLE IF NOT EXISTS seat_trades(day TEXT, seat_code TEXT, seat_name TEXT,"
                " code TEXT, name TEXT, act_buy REAL, act_sell REAL, net_amt REAL, change_rate REAL,"
                " explanation TEXT, PRIMARY KEY(day, seat_code, code, explanation))")
    con.execute("CREATE TABLE IF NOT EXISTS lhb_stocks(day TEXT, code TEXT, name TEXT, explanation TEXT,"
                " change_rate REAL, close REAL, buy_amt REAL, sell_amt REAL, net_amt REAL,"
                " PRIMARY KEY(day, code, explanation))")
    con.execute("CREATE TABLE IF NOT EXISTS fetch_log(day TEXT PRIMARY KEY, fetched_on TEXT)")
    return con


# ---------- 追踪名单 ----------

def _seats_path():
    return os.path.join(D.base_dir(), "data", "seats.json")


def load_seats():
    """追踪名单 [{kw, note}]；无文件时返回预置名单的副本。"""
    try:
        with open(_seats_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return [dict(x) for x in DEFAULT_SEATS]


def save_seats(items):
    os.makedirs(os.path.dirname(_seats_path()), exist_ok=True)
    with open(_seats_path(), "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)


# ---------- 抓取入库 ----------

def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _dc_get(report, day, page, size):
    """东财数据中心报表单页，返回 (rows, count)。无数据时 result 为 null，返回空表。"""
    sort = ("SECURITY_CODE,TRADE_DATE", "1,-1") if "BILLBOARD" in report else ("TRADE_DATE", "-1")
    filt = urllib.parse.quote("(TRADE_DATE='%s')" % day)
    url = ("%s?sortColumns=%s&sortTypes=%s&pageSize=%d&pageNumber=%d&reportName=%s"
           "&columns=ALL&source=WEB&client=WEB&filter=%s"
           % (_DC_URL, sort[0], sort[1], size, page, report, filt))
    result = json.loads(D._get(url)).get("result") or {}
    return result.get("data") or [], result.get("count") or 0


def _fetch_report(report, day, size=200, max_pages=6):
    """拉取某报表某交易日的全部分页（最多 max_pages 页，页间稍作停顿控制请求量）。"""
    out, page = [], 1
    while page <= max_pages:
        rows, count = _dc_get(report, day, page, size)
        out.extend(rows)
        if page * size >= count:
            break
        page += 1
        time.sleep(0.5)
    return out


def fetch_day(day, force=False):
    """抓取某交易日的龙虎榜个股与席位明细并入库，返回 day。

    fetch_log 已记录且非 force 时直接返回——每个交易日只抓一次，控制对数据源的请求量。
    """
    if not force:
        with _db() as con:
            if con.execute("SELECT 1 FROM fetch_log WHERE day=?", (day,)).fetchone():
                return day

    stocks = _fetch_report("RPT_DAILYBILLBOARD_DETAILSNEW", day)
    if not stocks:
        raise ValueError("%s 没有取到龙虎榜数据（非交易日，或收盘数据尚未发布，一般 17 点后更新）" % day)
    time.sleep(0.5)
    trades = _fetch_report("RPT_OPERATEDEPT_TRADE_DETAILS", day)

    with _db() as con:
        if force:
            con.execute("DELETE FROM lhb_stocks WHERE day=?", (day,))
            con.execute("DELETE FROM seat_trades WHERE day=?", (day,))
        for x in stocks:
            con.execute("INSERT OR REPLACE INTO lhb_stocks VALUES(?,?,?,?,?,?,?,?,?)",
                        (day, x.get("SECURITY_CODE") or "", x.get("SECURITY_NAME_ABBR") or "",
                         x.get("EXPLANATION") or "", _num(x.get("CHANGE_RATE")), _num(x.get("CLOSE_PRICE")),
                         _num(x.get("BILLBOARD_BUY_AMT")), _num(x.get("BILLBOARD_SELL_AMT")),
                         _num(x.get("BILLBOARD_NET_AMT"))))
        for x in trades:
            con.execute("INSERT OR REPLACE INTO seat_trades VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (day, x.get("OPERATEDEPT_CODE") or "",
                         x.get("ORG_NAME_ABBR") or x.get("OPERATEDEPT_NAME") or "",
                         x.get("SECURITY_CODE") or "", x.get("SECURITY_NAME_ABBR") or "",
                         _num(x.get("ACT_BUY")), _num(x.get("ACT_SELL")), _num(x.get("NET_AMT")),
                         _num(x.get("CHANGE_RATE")), x.get("EXPLANATION") or ""))
        con.execute("INSERT OR REPLACE INTO fetch_log VALUES(?,?)", (day, dt.date.today().isoformat()))
    return day


def recent_days(n, end=None):
    """截止 end（默认今天）往前数 n 个交易日（跳过周末与节假日），新在前。"""
    holidays = D.load_holidays()
    d = dt.date.fromisoformat(end or dt.date.today().isoformat())
    out = []
    while len(out) < n:
        if d.weekday() < 5 and d.isoformat() not in holidays:
            out.append(d.isoformat())
        d -= dt.timedelta(days=1)
    return out


def backfill(n=20):
    """回补最近 n 个交易日的数据（已抓过的自动跳过），返回本次新抓的天数。"""
    done = 0
    for day in recent_days(n):
        with _db() as con:
            if con.execute("SELECT 1 FROM fetch_log WHERE day=?", (day,)).fetchone():
                continue
        if done:
            time.sleep(1)
        fetch_day(day)
        done += 1
    return done


# ---------- 查询（全部走本地库）----------

def _like(kw):
    """关键词转 LIKE 片段：去掉通配符与首尾空白。"""
    return kw.strip().replace("%", "").replace("_", "")


def fetched_days():
    """已抓取过的交易日（新在前）。"""
    return [r[0] for r in _db().execute("SELECT day FROM fetch_log ORDER BY day DESC")]


def day_summary(day):
    """当日入库概况 (上榜股票数, 席位明细条数)；未抓取返回 None。"""
    with _db() as con:
        s = con.execute("SELECT COUNT(*) FROM lhb_stocks WHERE day=?", (day,)).fetchone()[0]
        t = con.execute("SELECT COUNT(*) FROM seat_trades WHERE day=?", (day,)).fetchone()[0]
    return (s, t) if s or t else None


def day_hits(day, keywords):
    """某天追踪席位的操作（keywords 为席位关键词列表），按关键词分组、组内净额降序。"""
    out = []
    for kw in keywords:
        for row in _db().execute(
                "SELECT seat_name, code, name, act_buy, act_sell, net_amt, change_rate, explanation"
                " FROM seat_trades WHERE day=? AND lower(seat_name) LIKE ? ORDER BY net_amt DESC",
                (day, "%{}%".format(_like(kw).lower()))):
            out.append({"kw": kw, "seat": row[0], "code": row[1], "name": row[2], "buy": row[3],
                        "sell": row[4], "net": row[5], "chg": row[6], "why": row[7]})
    return out


def seat_history(kw, days=60):
    """某席位关键词最近 days 条买卖明细（新在前），含次日涨幅。"""
    out = []
    for row in _db().execute(
            "SELECT day, code, name, act_buy, act_sell, net_amt, change_rate, explanation"
            " FROM seat_trades WHERE seat_name LIKE ? ORDER BY day DESC, net_amt DESC LIMIT ?",
            ("%" + _like(kw) + "%", days)):
        out.append({"day": row[0], "code": row[1], "name": row[2], "buy": row[3], "sell": row[4],
                    "net": row[5], "chg": row[6], "why": row[7],
                    "next_chg": next_day_change(row[0], row[1])})
    return out


def seat_stats(keywords, days=30):
    """追踪名单里每个关键词近 days 日的档案：上榜次数、累计净买、平均次日涨幅、最近上榜日。

    同一交易日同一股票因多个上榜原因会出现多行，统计时按（日, 代码）去重。
    """
    start = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    out = []
    for it in keywords:
        rows = list(_db().execute(
            "SELECT day, code, net_amt, seat_name FROM seat_trades"
            " WHERE day >= ? AND seat_name LIKE ? ORDER BY day DESC",
            (start, "%" + _like(it["kw"]) + "%")))
        uniq = {}
        names = {}
        for day, code, net, name in rows:
            uniq[(day, code)] = net
            names[name] = names.get(name, 0) + 1
        # 席位全名（营业部全称）：取该关键词匹配到的 seat_name 里出现最多的一条
        seat = max(names, key=names.get) if names else ""
        if not seat:
            row = _db().execute(
                "SELECT seat_name FROM seat_trades WHERE seat_name LIKE ?"
                " ORDER BY day DESC LIMIT 1",
                ("%" + _like(it["kw"]) + "%",)).fetchone()
            seat = row[0] if row else ""
        chgs = [c for c in (next_day_change(day, code) for day, code in uniq) if c is not None]
        out.append({"kw": it["kw"], "seat": seat, "note": it.get("note", ""), "count": len(uniq),
                    "net": sum(uniq.values()),
                    "next_chg": sum(chgs) / len(chgs) if chgs else None,
                    "last": rows[0][0] if rows else ""})
    return out


def active_rank(days=30, top=20):
    """近 days 日全场席位活跃排行（按上榜次数），纯本地聚合，不发请求。"""
    start = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    agg = {}
    for name, net in _db().execute(
            "SELECT seat_name, net_amt FROM seat_trades WHERE day >= ?", (start,)):
        a = agg.setdefault(name, {"seat": name, "count": 0, "net": 0.0})
        a["count"] += 1
        a["net"] += net or 0.0
    out = sorted(agg.values(), key=lambda x: -x["count"])
    return out[:top]


# ---------- 次日涨幅与交易日导航 ----------

_NDC = {}


def next_day_change(day, code):
    """code 在 day 次一交易日的涨跌幅（%，按前复权收盘价计算）。

    行情走 data.kline 的磁盘缓存（当天已拉过的代码不再发请求）；取不到（数据不足、
    北交所等 data.market_of 不覆盖的代码）返回 None。
    """
    key = (day, code)
    if key in _NDC:
        return _NDC[key]
    out = None
    try:
        rows = D.kline(code, D.market_of(code), 120)
    except Exception:  # noqa  北交所等代码市场归属可能取不到行情
        rows = []
    for i, r in enumerate(rows):
        if r[0] != day:
            continue
        if i + 1 < len(rows) and r[1]:
            out = (rows[i + 1][1] / r[1] - 1) * 100
        break
    _NDC[key] = out
    return out


def prev_day(day, holidays=None):
    """day 之前最近的一个交易日。"""
    holidays = D.load_holidays() if holidays is None else holidays
    d = dt.date.fromisoformat(day) - dt.timedelta(days=1)
    while d.weekday() >= 5 or d.isoformat() in holidays:
        d -= dt.timedelta(days=1)
    return d.isoformat()


def next_day(day, holidays=None):
    """day 之后最近的一个交易日。"""
    holidays = D.load_holidays() if holidays is None else holidays
    d = dt.date.fromisoformat(day) + dt.timedelta(days=1)
    while d.weekday() >= 5 or d.isoformat() in holidays:
        d += dt.timedelta(days=1)
    return d.isoformat()
