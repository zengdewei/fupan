"""异常波动规则计算（沪深主板 / 创业板 / 科创板）。

每日偏离值 = 个股涨跌幅 - 对应分类指数涨跌幅
异常波动：连续 3 个交易日累计偏离值达到 ±20%（ST ±12%，创业板/科创板 ±30%）
严重异常波动：10 个交易日累计 +100%（-50%）、30 个交易日累计 +200%（-70%）、
              10 个交易日内 4 次同向异常波动（创业板/科创板 3 次）
换手率异常：连续 3 日日均换手率 / 前 5 日日均换手率 >= 30 倍，且 3 日累计换手率 >= 20%
"""
import math

import data as D


def rules_for(code, name):
    if "ST" in name.upper():
        abn = 0.12
    elif code.startswith(("300", "301", "688", "689")):
        abn = 0.30
    else:
        abn = 0.20
    return [("3日", 3, abn, "异常波动"), ("10日", 10, 1.00, "严重异动"), ("30日", 30, 2.00, "严重异动")]


def deviations(stock, index):
    """按日期对齐，返回 [(日期, 偏离值)]。"""
    idx = dict((d, c) for d, c, _ in index)
    out = []
    for (d0, c0, _), (d1, c1, _) in zip(stock, stock[1:]):
        if d1 in idx and d0 in idx:
            out.append((d1, c1 / c0 - 1 - (idx[d1] / idx[d0] - 1)))
    return out


def price_limit(code, name):
    if "ST" in name.upper():
        return 0.05
    if code.startswith(("300", "301", "688", "689")):
        return 0.20
    return 0.10


def tick_up(price):
    """不小于 price 的最小报价（0.01 元档位）。"""
    return math.ceil(round(price * 100, 6)) / 100


def abnormal_events(devs, th):
    """按“触发后次一交易日重新累计”的方式，找出异常波动发生的日期。返回 [(下标, 方向)]。"""
    out, start = [], 0
    for i in range(len(devs)):
        s = sum(v for _, v in devs[start:i + 1])
        if i - start + 1 >= 3:
            if s >= th:
                out.append((i, "向上"))
                start = i + 1
            elif s <= -th:
                out.append((i, "向下"))
                start = i + 1
    return out


def turnover_check(stock):
    """stock: [(日期, 收盘价, 换手率)]。"""
    if len(stock) < 8:
        return {"ratio": 0.0, "sum3": 0.0, "flag": False}
    last3 = [t for _, _, t in stock[-3:]]
    prev5 = [t for _, _, t in stock[-8:-3]]
    a, b = sum(last3) / 3, sum(prev5) / 5
    ratio = a / b if b > 1e-9 else (float("inf") if a > 1e-9 else 0.0)
    return {"ratio": ratio, "sum3": sum(last3), "flag": ratio >= 30 and sum(last3) >= 20}


def analyze(code, name, stock, index, holidays=None):
    """stock: [(日期, 收盘价, 换手率)]，index: [(日期, 收盘价, 换手率)]。"""
    devs = deviations(stock, index)
    last_day, price = stock[-1][:2]
    today_dev = devs[-1][1] if devs else 0.0
    limit = price_limit(code, name)
    futures = D.next_trading_days(last_day, 10, holidays)
    rules = rules_for(code, name)
    need_count = 3 if code.startswith(("300", "301", "688", "689")) else 4

    res = {"code": code, "name": name, "price": price, "day": last_day, "today_dev": today_dev,
           "limit": limit, "rules": [], "grid": [], "triggered": [], "warnings": []}
    for label, n, th, kind in rules:
        cur = sum(v for _, v in devs[-n:])
        down_th = -th if n == 3 else (-0.5 if n == 10 else -0.7)
        if cur >= th or cur <= down_th:
            state = "已触发"
            res["triggered"].append("%s(%s%s)" % (kind, label, "向上" if cur >= th else "向下"))
        elif cur >= th * 0.8:
            state = "接近"
        else:
            state = "正常"
        res["rules"].append({"label": label, "n": n, "th": th, "cur": cur, "state": state, "kind": kind})

    ev = abnormal_events(devs, rules[0][2])
    ev = [d for i, d in ev if i >= len(devs) - 10]
    res["abn"] = {"up": ev.count("向上"), "down": ev.count("向下"), "need": need_count}
    if res["abn"]["up"] >= need_count or res["abn"]["down"] >= need_count:
        res["triggered"].append("严重异动(10日内%d次同向异常波动)" % need_count)

    res["turnover"] = turnover_check(stock)
    if res["turnover"]["flag"]:
        res["triggered"].append("异常波动(换手率)")

    for label, n, th, kind in rules:
        line = []
        for k in range(1, 11):
            past = sum(v for _, v in devs[-(n - k):]) if k < n else 0.0
            need = th - past
            line.append({"need": need, "price": tick_up(price * (1 + need)) if need > 0 else price,
                         # 触发靠每日涨幅累加，k 天最多累加约 k 个涨停
                         "reach": need <= limit * k + 1e-9})
        res["grid"].append(line)
    res["days"] = futures
    return res
