"""AI 功能的业务部分：把软件里的数据整理成提示词，调用 settings.chat() 得到结果。

所有功能都要求模型“只依据给出的内容”，避免编造数据；结果先给用户预览，确认后才写入笔记。
"""
import re
from collections import Counter

import settings as ST

# 写入当日笔记时使用的章节标题（同名章节会被替换，所以标题保持固定）
MARKET_HEADING = "## 市场情绪小结（AI 生成）"
SEAT_HEADING = "## 席位动向小结（AI 生成）"
SUMMARY_HEADING = "## 内容总结（AI 生成）"

# 送给模型的文本长度上限（字符），太长时提示用户只选中一部分
MAX_CHARS = 12000

MARKET_SYSTEM = """你是一名 A 股短线交易复盘助手，任务是根据给定的市场统计数据，撰写每日复盘中的“市场情绪小结”。

要求：
1. 只依据给出的数据，不要编造数据里没有的个股、板块或数字。
2. 使用简体中文，输出 Markdown 无序列表，总长度 200~350 字，不要输出标题。
3. 按以下四个要点输出，每个要点一条：
   - **情绪判断**：从“冰点、退潮、分歧、修复、升温”中选一个，并用一句话说明理由
   - **数据解读**：结合涨跌家数、涨停/跌停/炸板、连板高度、成交额，并与上一交易日对比（如提供）
   - **主线方向**：根据涨停个股的行业分布归纳
   - **明日关注**：明天需要重点观察的信号（如炸板率、连板高度能否延续）
4. 只做复盘描述，不对任何个股给出买卖建议，也不要输出多余的开场白。"""

SEAT_SYSTEM = """你是一名 A 股短线交易复盘助手，任务是根据给定的龙虎榜席位数据，撰写每日复盘中的“席位动向小结”。

要求：
1. 只依据给出的数据，不要编造数据里没有的席位、个股或数字。
2. 使用简体中文，输出 Markdown 无序列表，总长度 200~350 字，不要输出标题。
3. 按以下四个要点输出，每个要点一条：
   - **席位态度**：追踪席位整体是进攻（明显净买入）、撤退（明显净卖出）还是分歧（方向不一致），一句话说明
   - **重点动向**：点出净买入或净卖出金额最大的 1~2 笔操作（席位 + 个股）
   - **连续性**：结合近 30 日档案（上榜次数、累计净买、平均次日涨幅），指出哪些席位在持续做多或转向
   - **明日观察**：结合席位动向给出明天需要观察的信号
4. 只做复盘描述，不对任何个股给出买卖建议，也不要输出多余的开场白。"""

POLISH_SYSTEM = """你是一名中文写作润色助手。请润色用户给出的文字：
1. 保持原意、事实、数字、专有名词、术语和 Markdown 格式（标题、列表、表格、图片链接）不变。
2. 只改善表达：更通顺、简洁、用词准确；不要增删内容，不要加入原文没有的观点。
3. 直接输出润色后的全文，不要解释，不要用代码块包裹。"""

CONTINUE_SYSTEM = """你是一名 A 股交易者的复盘写作助手。请根据光标前的上下文，顺着写下去：
1. 保持人称、语气和主题一致，与上文自然衔接。
2. 续写 80~200 字，不要重复已有内容。
3. 不要编造具体的交易、价格、数量或盈亏数字；需要用户补充事实的地方，用“（待补充）”标出。
4. 只输出续写的内容，不要重复上文，不要解释。"""

SUMMARY_SYSTEM = """你是一名阅读助手。请用要点总结用户给出的笔记：
1. 输出 Markdown 无序列表，最多 5 条，每条不超过 40 字。
2. 保留关键数字、结论和待办事项；不要添加原文没有的信息，不要输出标题。
3. 只输出要点，不要开场白和解释。"""


def _strip_heading(text):
    """模型有时会自带标题，去掉开头的标题行。"""
    text = text.strip()
    return re.sub(r"\A#{1,6}\s[^\n]*\n+", "", text, count=1).strip()


def market_data(r, prev=None):
    """把某天的情绪记录（及上一交易日记录）整理成给模型看的文本。"""
    lines = [
        "【%s 市场数据】" % r["day"],
        "上涨 %d 家，下跌 %d 家，平盘 %d 家" % (r["up"], r["down"], r["flat"]),
        "涨停 %d 家，跌停 %d 家，炸板 %d 家" % (r["zt"], r["dt"], r["zb"]),
        "最高连板高度：%d 板" % r["max_lbc"],
        "两市成交额：%.0f 亿元" % (r["amount"] / 1e8),
    ]
    total = r["zb"] + r["zt"]
    if total:
        lines.append("炸板率：%.0f%%" % (r["zb"] / total * 100))
    if prev:
        lines += ["", "【上一交易日 %s 对比数据】" % prev["day"],
                  "上涨 %d 家，下跌 %d 家" % (prev["up"], prev["down"]),
                  "涨停 %d 家，跌停 %d 家，炸板 %d 家" % (prev["zt"], prev["dt"], prev["zb"]),
                  "最高连板高度：%d 板" % prev["max_lbc"],
                  "两市成交额：%.0f 亿元" % (prev["amount"] / 1e8)]
    industry = Counter(p["hybk"] for p in r["pool"] if p.get("hybk"))
    if industry:
        lines += ["", "涨停个股行业分布：" + "、".join("%s %d 家" % (k, v) for k, v in industry.most_common(10))]
    lianban = sorted((p for p in r["pool"] if p.get("lbc", 1) >= 2), key=lambda p: -p["lbc"])
    if lianban:
        lines.append("连板个股：" + "、".join("%s（%d 板）" % (p["n"], p["lbc"]) for p in lianban[:12]))
    return "\n".join(lines)


def market_brief(r, prev=None):
    """生成市场情绪小结正文。失败时抛出带中文说明的 ValueError。"""
    text = _strip_heading(ST.chat([{"role": "user", "content": market_data(r, prev)}], system=MARKET_SYSTEM,
                                  temperature=0.5))
    if not text:
        raise ValueError("模型没有返回内容，请重试")
    return "*基于 %s 的市场数据，由 AI 生成，仅供参考。*\n\n%s" % (r["day"], text)


def seat_data(day, hits, stats):
    """把某天追踪席位的操作与近 30 日档案整理成给模型看的文本。"""
    lines = ["【%s 追踪席位当日操作】" % day]
    for h in hits:
        chg = "无数据" if h.get("chg") is None else "%+.1f%%" % h["chg"]
        lines.append("%s：%s %s，买 %.0f 万 / 卖 %.0f 万，净 %+.0f 万，当日涨跌 %s"
                     % (h["seat"], h["code"], h["name"], h["buy"] / 1e4, h["sell"] / 1e4,
                        h["net"] / 1e4, chg))
    if stats:
        lines.append("")
        lines.append("【追踪席位近 30 日档案】")
        for s in stats:
            chg = "无数据" if s.get("next_chg") is None else "%+.1f%%" % s["next_chg"]
            lines.append("%s：上榜 %d 次，累计净买 %+.0f 万，平均次日涨幅 %s，最近上榜 %s"
                         % (s["kw"], s["count"], s["net"] / 1e4, chg, s["last"] or "无"))
    return "\n".join(lines)


def seat_brief(day, hits, stats):
    """生成席位动向小结正文。失败时抛出带中文说明的 ValueError。"""
    text = _strip_heading(ST.chat([{"role": "user", "content": seat_data(day, hits, stats)}],
                                  system=SEAT_SYSTEM, temperature=0.5))
    if not text:
        raise ValueError("模型没有返回内容，请重试")
    return "*基于 %s 的席位数据，由 AI 生成，仅供参考。*\n\n%s" % (day, text)


def polish(text):
    text = _strip_heading(ST.chat([{"role": "user", "content": text}], system=POLISH_SYSTEM, temperature=0.3))
    if not text:
        raise ValueError("模型没有返回内容，请重试")
    return text


def continue_writing(context):
    text = ST.chat([{"role": "user", "content": context[-MAX_CHARS:]}], system=CONTINUE_SYSTEM, temperature=0.7).strip()
    if not text:
        raise ValueError("模型没有返回内容，请重试")
    return text


def summarize(text):
    text = _strip_heading(ST.chat([{"role": "user", "content": text}], system=SUMMARY_SYSTEM, temperature=0.3))
    if not text:
        raise ValueError("模型没有返回内容，请重试")
    return text
