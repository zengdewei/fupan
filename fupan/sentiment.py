"""市场情绪：涨跌家数、涨停跌停、炸板、连板高度、成交额。数据来自东方财富。

接口只提供当天的数据，没有历史，所以每个交易日收盘后运行一次软件，当天的数据才会存下来。
"""
import datetime as dt
import json
import os
import sqlite3

import data as D

UT = "7eea3edcaed734bea9cbfc24409ed989"


def _db():
    os.makedirs(os.path.join(D.base_dir(), "data"), exist_ok=True)
    con = sqlite3.connect(os.path.join(D.base_dir(), "data", "market.db"))
    con.execute("CREATE TABLE IF NOT EXISTS sentiment(day TEXT PRIMARY KEY, up INTEGER, down INTEGER, flat INTEGER,"
                "zt INTEGER, dt INTEGER, zb INTEGER, max_lbc INTEGER, amount REAL, pool TEXT)")
    return con


def _pool(kind, day):
    """kind: ZT 涨停池 / ZB 炸板池 / DT 跌停池。"""
    url = ("https://push2ex.eastmoney.com/getTopic%sPool?ut=%s&dpt=wz.ztzt&Pageindex=0&pagesize=500"
           "&sort=fbt:asc&date=%s" % (kind, UT, day))
    data = json.loads(D._get(url)).get("data") or {}
    return data.get("pool") or [], data.get("qdate")


def fetch():
    """抓取当前（最近一个交易日）的市场快照并入库，返回 day。"""
    url = ("https://push2.eastmoney.com/api/qt/clist/get?pn=%d&pz=100&po=1&np=1&fltt=2&invt=2&fid=f3"
           "&fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23&fields=f3")
    up = down = total = 0
    while total < 6000:  # 接口每页最多 100 条，分页取完全部 A 股
        data = json.loads(D._get(url % (total // 100 + 1))).get("data") or {}
        rows = data.get("diff") or []
        if not rows:
            break
        vals = [r["f3"] for r in rows if isinstance(r.get("f3"), (int, float))]
        up += sum(1 for v in vals if v > 0)
        down += sum(1 for v in vals if v < 0)
        total += len(rows)
    flat = total - up - down

    today = dt.date.today().strftime("%Y%m%d")
    zt, qdate = _pool("ZT", today)
    zb, _ = _pool("ZB", today)
    dtp, _ = _pool("DT", today)
    qdate = str(qdate or "")
    day = "%s-%s-%s" % (qdate[:4], qdate[4:6], qdate[6:]) if qdate else dt.date.today().isoformat()

    url = "https://push2.eastmoney.com/api/qt/ulist.np/get?secids=1.000001,0.399001&fields=f6"
    diff = json.loads(D._get(url)).get("data", {}).get("diff") or []
    amount = sum(x.get("f6") or 0 for x in diff)

    pool = [{"c": x["c"], "n": x["n"], "lbc": x.get("lbc", 1), "hybk": x.get("hybk", ""),
             "fbt": x.get("fbt", 0), "zbc": x.get("zbc", 0)} for x in zt]
    max_lbc = max((p["lbc"] for p in pool), default=0)
    with _db() as con:
        con.execute("INSERT OR REPLACE INTO sentiment VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (day, up, down, flat, len(zt), len(dtp), len(zb), max_lbc, amount, json.dumps(pool, ensure_ascii=False)))
    return day


def days_in(y, m):
    """返回 {日: 行}，行含统计与涨停池。"""
    prefix = "%04d-%02d-" % (y, m)
    out = {}
    for row in _db().execute("SELECT * FROM sentiment WHERE day LIKE ?", (prefix + "%",)):
        out[int(row[0][8:])] = {"day": row[0], "up": row[1], "down": row[2], "flat": row[3], "zt": row[4],
                                "dt": row[5], "zb": row[6], "max_lbc": row[7], "amount": row[8],
                                "pool": json.loads(row[9] or "[]")}
    return out


def get(day):
    for row in _db().execute("SELECT * FROM sentiment WHERE day=?", (day,)):
        return {"day": row[0], "up": row[1], "down": row[2], "flat": row[3], "zt": row[4], "dt": row[5],
                "zb": row[6], "max_lbc": row[7], "amount": row[8], "pool": json.loads(row[9] or "[]")}
    return None


def zb_rate(r):
    return r["zb"] / (r["zb"] + r["zt"]) if (r["zb"] + r["zt"]) else 0.0


def fmt_time(t):
    t = str(int(t or 0)).zfill(6)
    return "%s:%s" % (t[:2], t[2:4])


def summary(r):
    return ("涨 %d / 跌 %d / 平 %d ｜ 涨停 %d · 跌停 %d · 炸板 %d（炸板率 %.0f%%）｜ 最高 %d 板 ｜ 两市成交额 %.0f 亿"
            % (r["up"], r["down"], r["flat"], r["zt"], r["dt"], r["zb"], zb_rate(r) * 100, r["max_lbc"], r["amount"] / 1e8))
