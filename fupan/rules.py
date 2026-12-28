"""异常波动规则计算（沪深主板 / 创业板 / 科创板）。

偏离值累计采用交易所现行口径（区间法）：
    偏离值累计 = 个股区间涨跌幅 − 对应分类指数区间涨跌幅
               = (期末收盘价/期初前收盘价 − 1) − (指数期末收盘/指数期初前收盘 − 1)
其中期初为窗口首日的前一交易日收盘（前复权口径下即窗口前一日收盘价）。
区间法是复利口径：连续 7 个涨停累计约 +95%，而不是逐日相加的 +70%。
单日偏离值是窗口为 1 天的特例：个股当日涨跌幅 − 指数当日涨跌幅。

异常波动：连续 3 个交易日内偏离值累计达到 ±20%（ST ±12%，创业板/科创板 ±30%），
          不足 3 天的窗口（1~2 日）累计达标同样构成
严重异常波动：10 个交易日内累计 +100%（-50%）、30 个交易日内累计 +200%（-70%）、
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


def _range_dev(stock, idxmap, j, i):
    """区间偏离值：以 stock[j] 的收盘为期初前收盘、stock[i] 的收盘为期末。

    j 为窗口首日的前一交易日。指数缺该日数据时退化为纯个股区间涨幅。
    """
    d0, c0 = stock[j][0], stock[j][1]
    d1, c1 = stock[i][0], stock[i][1]
    r = c1 / c0 - 1
    i0, i1 = idxmap.get(d0), idxmap.get(d1)
    if i0 and i1:
        r -= i1 / i0 - 1
    return r


def cumulative_scan(stock, idxmap, n, th_up, th_down):
    """滑动窗口扫描 + 触发后重新累计。

    - 触发检测：扫描全部历史窗口（长度 1..n、期初不早于上一触发日），
      一旦偏离值累计达到 ±阈值即记一次触发，并从触发日次一交易日重新累计。
    - 当前累计：最近 n 个交易日内（且期初不早于上一触发日）的滑动窗口峰值。

    返回 (cur, history)：
    - cur: 当前累计偏离值 = 最近 n 个交易日内任意窗口的最大偏离值（带符号；
           若最近一次触发恰在最新交易日，则为该次触发值）
    - history: [(日期, 方向), ...]，按时间先后。
    """
    history = []
    base = 0            # 触发后重新累计的期初前一日下标
    last = None         # 最近一次触发 (下标, 方向, 触发偏离值)
    # 1) 触发检测：全历史
    for i in range(1, len(stock)):
        for l in range(1, n + 1):
            j = i - l
            if j < base:
                break
            d = _range_dev(stock, idxmap, j, i)
            if d >= th_up:
                history.append((stock[i][0], "向上"))
                last = (i, "向上", d)
                base = i
                break
            if d <= th_down:
                history.append((stock[i][0], "向下"))
                last = (i, "向下", d)
                base = i
                break
    # 2) 当前累计：最近 n 个交易日内（期初不早于 base 与 今天-n）的滑动窗口峰值
    if last and last[0] == len(stock) - 1:
        return last[2], history
    lo = max(base, len(stock) - 1 - n)
    peak = 0.0
    for i in range(lo + 1, len(stock)):
        for l in range(1, min(n, i - lo) + 1):
            d = _range_dev(stock, idxmap, i - l, i)
            peak = max(peak, d, key=abs)
    return peak, history


def price_limit(code, name):
    if "ST" in name.upper():
        return 0.05
    if code.startswith(("300", "301", "688", "689")):
        return 0.20
    return 0.10


def tick_up(price):
    """不小于 price 的最小报价（0.01 元档位）。"""
    return math.ceil(round(price * 100, 6)) / 100


def abnormal_events(stock, idxmap, th):
    """找出异常波动发生日：最近 1~3 日窗口内偏离值累计达到 ±th 即触发，
    触发后次一交易日重新累计（对应规则“自公告次一交易日重新计算”）。
    返回 [(下标, 方向)]，下标对应 stock 行号。
    """
    out, start = [], 0
    for i in range(1, len(stock)):
        for l in (1, 2, 3):
            j = i - l
            if j < start:
                break
            d = _range_dev(stock, idxmap, j, i)
            if d >= th:
                out.append((i, "向上"))
                start = i
                break
            if d <= -th:
                out.append((i, "向下"))
                start = i
                break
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
    idxmap = {d: c for d, c, _ in index}
    last_day, price = stock[-1][:2]
    today_dev = _range_dev(stock, idxmap, len(stock) - 2, len(stock) - 1) if len(stock) >= 2 else 0.0
    limit = price_limit(code, name)
    futures = D.next_trading_days(last_day, 10, holidays)
    rules = rules_for(code, name)
    need_count = 3 if code.startswith(("300", "301", "688", "689")) else 4

    res = {"code": code, "name": name, "price": price, "day": last_day, "today_dev": today_dev,
           "limit": limit, "rules": [], "grid": [], "triggered": [], "warnings": [], "histories": []}
    for label, n, th, kind in rules:
        down_th = -th if n == 3 else (-0.5 if n == 10 else -0.7)
        cur, hist = cumulative_scan(stock, idxmap, n, th, down_th)
        if cur >= th or cur <= down_th:
            state = "已触发"
            res["triggered"].append("%s(%s%s)" % (kind, label, "向上" if cur >= th else "向下"))
        elif cur >= th * 0.8 or cur <= down_th * 0.8:
            state = "接近"
        else:
            state = "正常"
        res["rules"].append({"label": label, "n": n, "th": th, "cur": cur, "state": state, "kind": kind})
        if hist:
            res["histories"].append({"label": label, "kind": kind, "n": n, "events": hist})

    ev = abnormal_events(stock, idxmap, rules[0][2])
    ev = [d for i, d in ev if i >= len(stock) - 10]
    res["abn"] = {"up": ev.count("向上"), "down": ev.count("向下"), "need": need_count}
    if res["abn"]["up"] >= need_count or res["abn"]["down"] >= need_count:
        res["triggered"].append("严重异动(10日内%d次同向异常波动)" % need_count)

    res["turnover"] = turnover_check(stock)
    if res["turnover"]["flag"]:
        res["triggered"].append("异常波动(换手率)")

    closes = [s[1] for s in stock]
    last_idx_close = index[-1][1] if index else 0.0
    for label, n, th, kind in rules:
        line = []
        for k in range(1, 11):
            # T+k 的 N 日窗口 = 已实现的最近 (N-k) 天 + 未来 k 天；期初前收盘为 (N-k) 天前收盘。
            # k >= N 时窗口全部在未来，期初前收盘取当前价（span 下限钳制为 1，避免取到最早行情）。
            span = max(n - k + 1, 1)
            base = closes[-span] if span <= len(closes) else closes[0]
            # 指数修正：偏离值累计 = 个股区间涨幅 − 指数区间涨幅，故触发价应随指数区间涨跌同向修正。
            # 这里用「窗口期初前指数收盘 -> 最新指数收盘」的区间涨幅，等价于假设未来指数维持最新收盘不变
            # （同花顺同口径）。指数下跌会降低触发门槛，上涨会抬高门槛。
            idx_ret = 0.0
            if span <= len(stock):
                i0 = idxmap.get(stock[-span][0])
                if i0:
                    idx_ret = last_idx_close / i0 - 1
            target = base * (1 + th + idx_ret)
            need = target / price - 1
            line.append({"need": need, "price": tick_up(target) if need > 0 else price,
                         # 未来 k 天每天涨停（指数维持最新收盘）能否覆盖缺口
                         "reach": (1 + limit) ** k >= target / price + 1e-9})
        res["grid"].append(line)
    res["days"] = futures
    return res
