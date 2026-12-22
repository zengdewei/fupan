"""交割单导入与统计（SQLite，FIFO 配对）。"""
import csv
import os
import sqlite3

import data as D

KEYS = {
    "date": ("成交日期", "成交时间", "日期", "发生日期"),
    "code": ("证券代码", "代码", "证券代号"),
    "name": ("证券名称", "名称", "证券简称"),
    "side": ("买卖标志", "买卖方向", "操作", "交易方向", "业务名称"),
    "qty": ("成交数量", "数量", "成交股数"),
    "price": ("成交价格", "价格", "成交价"),
    "amount": ("成交金额", "金额", "发生金额"),
    "fee": ("手续费", "佣金", "费用", "印花税"),
}


def _db():
    os.makedirs(os.path.join(D.base_dir(), "data"), exist_ok=True)
    con = sqlite3.connect(os.path.join(D.base_dir(), "data", "trades.db"))
    con.execute("CREATE TABLE IF NOT EXISTS trades(id INTEGER PRIMARY KEY, date TEXT, code TEXT, name TEXT,"
                "side TEXT, qty REAL, price REAL, amount REAL, fee REAL)")
    return con


def _find(header, keys):
    for i, h in enumerate(header):
        for k in keys:
            if k in h:
                return i
    return -1


def _num(s):
    return float(str(s).replace(",", "").replace("--", "0") or 0)


def import_file(path, con=None):
    """返回 (导入笔数, 错误说明)。"""
    raw = open(path, "rb").read()
    text = None
    for enc in ("utf-8-sig", "gbk", "gb18030"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        return 0, "无法识别文件编码"
    lines = [l for l in text.splitlines() if l.strip()]
    start = next((i for i, l in enumerate(lines) if "证券代码" in l or "代码" in l), -1)
    if start < 0:
        return 0, "没有找到表头（需要包含“证券代码”列）"
    delim = "\t" if "\t" in lines[start] else ","
    rows = list(csv.reader(lines[start:], delimiter=delim))
    h = rows[0]
    col = {k: _find(h, v) for k, v in KEYS.items()}
    if col["code"] < 0:
        return 0, "没有找到“证券代码”列"
    n = 0
    con = con or _db()
    with con:
        for r in rows[1:]:
            if len(r) <= col["code"] or not r[col["code"]].strip():
                continue

            def g(k):
                return r[col[k]].strip() if col[k] >= 0 and col[k] < len(r) else ""

            side_raw = g("side")
            side = "买" if ("买" in side_raw and "卖" not in side_raw) or "入" in side_raw else "卖"
            if not side_raw:
                side = "买"
            qty = _num(g("qty")) or 0
            price = _num(g("price")) or 0
            amount = _num(g("amount")) or round(qty * price, 2)
            con.execute("INSERT INTO trades(date,code,name,side,qty,price,amount,fee) VALUES(?,?,?,?,?,?,?,?)",
                        (g("date")[:10], g("code"), g("name"), side, qty, price, amount, _num(g("fee"))))
            n += 1
    return n, ""


def all_trades(con=None):
    con = con or _db()
    return con.execute("SELECT id,date,code,name,side,qty,price,amount,fee FROM trades ORDER BY date,id").fetchall()


def delete_all(con=None):
    con = con or _db()
    with con:
        con.execute("DELETE FROM trades")


def fifo_round_trips(trades):
    """把每笔卖单与最早的买单配对，返回 [(卖出记录, 盈亏)]。"""
    lots, out = {}, []
    for t in trades:
        _, d, code, name, side, qty, price, amount, fee = t
        if qty <= 0:
            continue
        if side == "买":
            lots.setdefault(code, []).append([qty, amount if amount else qty * price, fee])
            continue
        remain, cost, fee_b = qty, 0.0, 0.0
        q = lots.get(code, [])
        while remain > 1e-6 and q:
            lot = q[0]
            take = min(remain, lot[0])
            frac = take / lot[0]
            cost += lot[1] * frac
            fee_b += lot[2] * frac
            lot[0] -= take
            lot[1] -= lot[1] * frac
            lot[2] -= lot[2] * frac
            remain -= take
            if lot[0] <= 1e-6:
                q.pop(0)
        if cost:
            out.append((t, amount - cost - fee - fee_b))
    return out


def stats(trades):
    rts = fifo_round_trips(trades)
    pnls = [p for _, p in rts]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    avg_win = sum(wins) / len(wins) if wins else 0
    avg_loss = -sum(losses) / len(losses) if losses else 0
    return {
        "n": len(trades), "closed": len(rts), "wins": len(wins), "losses": len(losses),
        "win_rate": len(wins) / len(rts) if rts else 0,
        "avg_win": avg_win, "avg_loss": avg_loss,
        "ratio": avg_win / avg_loss if avg_loss else float("inf"),
        "pnl": sum(pnls), "fee": sum(t[8] or 0 for t in trades),
        "rounds": rts,
    }
