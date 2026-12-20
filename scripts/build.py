"""Static HTML only. Never splice data into JavaScript, styles or markup."""
import re
import json
import sys
from urllib.parse import parse_qs, urlsplit, unquote
from datetime import date, datetime, timedelta, timezone
from html import escape
from string import Template
from .fetch_prices import symbols, valid_quote
from .decisions import effective
from .validate import ROOT, load, now, require, url

def clean(s):
    # Legacy imports already contain expansions inside names and duplicate glosses.
    # The corruption can touch an English abbreviation directly; Unicode word
    # boundaries keep the repair local without changing ordinary words.
    s = re.sub(r"(?<![A-Za-z])MI净息差AX(?![A-Za-z])", "MiniMax", s or "", flags=re.IGNORECASE)
    s = (s or "").replace("平均售价（平均售价）", "平均售价")
    return re.sub(r"</?(?:br|strong|b|em)\s*/?>|[🟢🔴🟡]", "", s or "").replace("底仓红线", "公司观察池").replace("已落地", "待核验")


def display(s):
    return escape(clean(s))


def heading(text):
    return display(clean(text).replace("（市值相当于年收入的倍数）", ""))


def oral(row):
    return ("bilibili.com/video/" in row.get("source", "") or "B站闭门会" in row["title"]
            or clean(row.get("fact") or row.get("summary")).lstrip().startswith("二手视频口述"))


def source_tier(row):
    value = " ".join([row.get("source", "")] + [x.get("url", "") for x in row.get("links", [])]).lower()
    if oral(row):
        return "二手转述"
    if any(domain in value for domain in ("hkex.com.hk", "cninfo.com.cn", "sse.com.cn", "szse.cn", "sec.gov", "gov.cn")):
        return "一手公告"
    return "机构研报" if value else "未核实"


def source(s, label="原始来源 ↗"):
    try:
        return f'<a rel="noreferrer" href="{escape(url(s))}">{label}</a>'
    except ValueError:
        return ""


def links(row, fallback="来源未知", fold_multiple=True):
    values = [row.get("source", "")] + [l["url"] for l in row.get("links", [])]
    values.extend(re.findall(r'https?://[\w./?=&%#-]+', row.get("where", ""), re.ASCII))
    def canonical(value):
        try:
            normalized = url(value)
        except ValueError:
            return ""
        parts = urlsplit(normalized)
        if parts.netloc.lower() in ("google.com", "www.google.com") and parts.path == "/url":
            target = parse_qs(parts.query).get("q", [""])[0]
            if target.startswith(("http://", "https://")):
                return unquote(target)
        return normalized
    unique = {}
    for value in values:
        key = canonical(value)
        if key:
            unique.setdefault(key, value)
    if not unique:
        return fallback
    rendered = []
    for index, value in enumerate(unique.values()):
        try:
            label = display(next((item.get("label") for item in row.get("links", []) if canonical(item.get("url", "")) == canonical(value) and item.get("label")), f"来源 {index + 1}"))
            rendered.append(f'<a rel="noreferrer" href="{escape(url(value))}">{label}</a>')
        except ValueError:
            pass
    if not rendered:
        return fallback
    if len(rendered) == 1:
        return f'<a rel="noreferrer" href="{escape(url(next(iter(unique.values()))))}">原始来源 ↗</a>'
    if fold_multiple:
        return f'<details class="source-list"><summary>来源 {len(rendered)} 条</summary>' + " ".join(rendered) + '</details>'
    return " ".join(rendered)


def cited(row, fallback="来源待补"):
    return f'{links(row, fallback)} · 原发日期 {escape(row.get("date", "待补"))}'


def tone(text):
    # Risk language wins when a sentence contains both good and bad news.
    if re.search("降级|下调|不及预期|排雷|风险|转负|警示|暂不介入|恶化|严防|谨防|高波动|下修|陷阱|亏损", text):
        return "negative"
    if re.search("校准|纠偏|收紧|观察|等待|等|不追|不升级|跟踪", text):
        return "neutral"
    if re.search("上调|兑现|买入|买点|分批买|增长|通过|新增|回升", text):
        return "positive"
    return "neutral"


def excerpt(text):
    # Keep one or two WHOLE sentences; never cut at a character budget.
    sentences = re.findall(r".+?(?:[。！？](?:[”’」】])?|$)", clean(text))
    return "".join(sentences[:2])


def short_name(name):
    return re.split(r"[（(]|(?<!\d)\d{5,6}(?!\d)", clean(name))[0].strip()


def is_etf(c):
    return "ETF" in c["name"].upper()


def price(c, value):
    return format(value, ".4f" if is_etf(c) else ".2f")


def template_text(text):
    return not text or text.startswith(("等待关注条件兑现后复核", "仅跟踪收盘行情", "数据不足"))


def presentation(c, data):
    """Resolve display copy only. Leave audited decisions and trigger levels intact."""
    d = dict(c.get("decision") or {})
    placeholder = "新纳入观察池，研究资料尚待补充" in c.get("business", "")
    if not placeholder and not template_text(d.get("empty")) and not is_etf(c):
        return c
    name = short_name(c["name"])
    codes = [s[2:] for s in symbols(c)]
    keys = [k for k in [name] + codes if k]
    nodes = []
    for r in data["research"]:
        fact = r.get("fact") or r.get("summary") or ""
        meaning = r.get("meaning") or r.get("significance") or r.get("science") or ""
        condition = r.get("condition") or r.get("logic") or ""
        text = " ".join((r["title"], fact, meaning, condition))
        if c["id"] in r.get("companies", []):
            nodes.append((r.get("accepted_at") or r["date"], fact, meaning, condition, r["title"]))
    for u in c.get("updates", []):
        nodes.append((u["date"], u.get("detail") or u.get("text", ""), u.get("meaning", ""),
                      u.get("condition", ""), u.get("title", "")))
    nodes.reverse()
    nodes.sort(key=lambda n: n[0], reverse=True)
    result = dict(c)
    if placeholder:
        summaries = [(stamp, fact or meaning or title) for stamp, fact, meaning, _, title in nodes]
        summaries.extend((o["disclosed_at"], o.get("comment") or f'{o["metric"]} {o["value"]}{o["unit"]}')
                         for o in data["observations"] if o["company"] == c["id"])
        summary = max(summaries, default=("", ""), key=lambda n: n[0])[1] or d.get("empty")
        if not template_text(summary):
            result["business"] = excerpt(summary)
    if not d:
        return result
    if template_text(d.get("empty")):
        d["empty"] = "结论待补"
        # A sector roundup mentioning a stock is secondary to its own review.
        def direct(node):
            _, fact, _, _, title = node
            return any(k in title or k in fact.split("】")[0] for k in keys) or not title

        for _, fact, meaning, condition, title in sorted(nodes, key=direct, reverse=True):
            if condition.startswith("按唯一生效结论执行"):
                continue
            buy = condition.split("撤退红线")[0].removeprefix("动手条件：").strip()
            lead = fact.split("】")[0].lstrip("【") if fact.startswith("【") else ""
            conclusion = lead.split("建议：")[-1] or meaning or fact or title
            if lead.startswith("基金与股票结论：") and codes:
                # One report can cover several securities with different entry conditions.
                def matching_clause(value):
                    return next((s for s in re.split("[；。！]", value)
                                 if any(k in s for k in keys)), "")
                conclusion = matching_clause(lead.split("：", 1)[1])
                buy = matching_clause(buy)
                # A historical quote in parentheses is not a current NAV.
                conclusion = re.sub("（[^）]*）", "", conclusion)
            if template_text(conclusion):
                continue
            d["empty"] = excerpt(conclusion)
            if buy and (template_text(d.get("buy")) or d["buy"] == "无明确价格门槛"):
                d["buy"] = buy
            break
    if is_etf(c):
        for _, fact, *_ in nodes:
            nav = re.search(r"(\d\d-\d\d) 净值 (\d+\.\d+) 元", fact)
            if nav and any(code in fact for code in codes):
                result["nav_label"] = f"净值 {float(nav[2]):.4f}（实际净值日期 {nav[1]}）"
                break
        d["buy"] = re.sub(r"(?<![\d.])\d+\.\d+(?=\s*(?:[-–]|元))",
                          lambda m: price(c, float(m[0])), d.get("buy", ""))
    result["decision"] = d
    return result


def price_strip(c, prices):
    name = clean(c["name"])
    tracked = symbols(c)
    if not tracked:
        return '<span class="quote">板块无单一收盘价</span>'
    dual = any(x.startswith("hk") for x in tracked) and any(not x.startswith("hk") for x in tracked)
    parts = []
    nav = ""
    if is_etf(c):
        premium = c.get("premium_rate", c.get("daily_premium_rate"))
        nav_date = c.get("nav_date", c.get("net_value_date"))
        detail = f'当日溢价率 {escape(str(premium))}' if premium is not None else "当日溢价率待补"
        detail += f' · 净值日期 {escape(str(nav_date))}' if nav_date else " · 净值日期待补"
        threshold = c.get("high_premium_threshold")
        warning = premium is not None and threshold is not None and float(premium) > float(threshold)
        nav_text = c.get("nav_label", "净值待补（实际净值日期待补）") + " · " + detail
        nav = f'<small class="{"premium-warning" if warning else ""}">{display(nav_text)}{" · ⚠ 高溢价" if warning else ""}</small>'
    for symbol in tracked:
        code = symbol[2:]
        market = "H股" if symbol.startswith("hk") else "A股"
        match = re.search(r"([A-Za-z一-鿿]+)\s+0*" + code.lstrip("0") + r"(?!\d)", name)
        issuer = short_name(name) if dual or not match else match[1]
        identity = f'<span>{heading(issuer)} {market if dual else ""} <code>{code}</code></span>'
        if len(tracked) == 1:
            identity = ""
        quote = prices.get(symbol)
        if not valid_quote(quote):
            parts.append(f'<span class="quote">{identity} 行情暂缺' + nav + '</span>')
            continue
        change = quote["change_pct"]
        direction, arrow = ("up", "▲") if change > 0 else ("down", "▼") if change < 0 else ("flat", "→")
        currency = "港元" if quote["currency"] == "HKD" else "元"
        parts.append(f'<span class="quote {direction}">{identity}'
                     f'<strong>{price(c, quote["close"])} {currency}　{arrow}{change:+.2f}%</strong>'
                     f'<time>{quote["date"][5:]} 收盘</time>'
                     + nav + '</span>')
    return '<span class="quotes">' + "".join(parts) + '</span>'


def badge(text):
    kind = tone(text)
    if kind == "negative":
        return kind, "⚠ 排雷预警"
    if re.search("校准|纠偏|收紧|不追|不升级", text):
        return "caution", "◎ 门槛校准"
    if kind == "positive":
        return kind, "✓ 正向更新"
    return kind, "◷ 中性跟踪"


def status_bar(c, history):
    label = c.get("statusLabel") or "暂无动态"
    # First public record of these legacy reviews, v1 snapshot 1a42bad.
    stamp = "2026-12-14" if label.startswith(("红队复核降级", "红队复核通过", "新入选")) and c.get("is_legacy") else ""
    if not stamp:
        stamp = max((u["date"][:10] for u in c.get("updates", [])), default="")
    if history and "等待财报与价格数据核对" in label:
        stamp, _, title, fact, *_ = history[0]
        label = (title or excerpt(fact)).split("｜")[-1]
    kind, tag = badge(label)
    if label.startswith("新入选"):
        kind, tag = "positive", "✓ 正向更新"
    latest = ""
    if history and history[0][0] > stamp and history[0][2].startswith(short_name(c["name"])):
        day, _, title, *_ = history[0]
        latest = f'<small class="latest">↗ {escape(day)} · {heading(title.split("｜")[-1])}</small>'
    return (f'<span class="status {kind}"><span class="badge">{tag}</span>'
            f'{escape(stamp or "日期待核")} · {heading(label)}</span>{latest}')


def dated_research(row, companies, prices):
    # Only annotate explicit current-price references, never targets or commodity prices.
    ids = row.get("companies", [])
    if len(ids) != 1 or ids[0] not in companies:
        return row
    codes = symbols(companies[ids[0]])
    if len(codes) != 1:
        return row
    quote = prices.get(codes[0])
    history = quote["history"] if valid_quote(quote) else []
    # Keep the verified citation after it leaves the rolling 30-session cache.
    if row.get("id") == "res-lead-baofeng-pe-20261218":
        history = [{"date": "2026-12-17", "close": 20.94}]
    result = row.copy()
    content = " ".join(row.get(k) or "" for k in ("title", "fact", "summary", "meaning", "condition"))
    for value in set(re.findall(r"现价(?:与结论)?[： ]*(\d+\.\d+)\s*元", content)):
        dates = [p["date"] for p in history if p["date"] <= row["date"] and p["close"] == float(value)]
        if not dates or (dates[-1] == row["date"] and dates[-1] == quote["date"]):
            continue
        for field in ("title", "fact", "summary", "meaning", "condition"):
            if result.get(field):
                pattern = r"(?:现价[： ]*)?(?<![\d.])" + re.escape(value) + r"\s*元(?!（\d+月)"
                result[field] = re.sub(pattern, f'{dates[-1][5:]} 收盘 {value} 元', result[field])
    return result


def decision_panel(c, data, prices, today):
    d = effective(c, data, prices, today)
    shown = presentation(c, data).get("decision", {})
    for field in ("empty", "buy"):
        if field in shown:
            d[field] = shown[field]
    state = '待核实 · 暂缓审批' if d['issues'] else '待复核' if d['stale'] else d['action']
    def clean_decision_text(value):
        value = str(value or '').strip()
        for pattern in (r'暂不加仓[，、；：\s]*检查退出条件', r'离门槛无明确门槛价', r'经营进度待补',
                        r'暂不加仓', r'检查退出条件'):
            value = re.sub(pattern, '', value)
        return re.sub(r'^[；，。\s：、]+|[；，。\s：、]+$', '', value)
    def meaningful(value):
        return bool(re.sub(r'[；，。\s：、]', '', clean_decision_text(value)))
    q, upper = d['quote'], d.get('upper')
    progress = "待补"
    if not upper:
        text = " ".join(str(d.get(k, "")) for k in ("empty", "held", "sell", "next"))
        for observation in data["observations"]:
            if observation["company"] != c["id"]:
                continue
            match = re.search(re.escape(observation["metric"]) + r"重回\s*([\d.]+)\s*(%|倍|元|亿元)?", text)
            if match:
                target, unit = match.groups()
                o = max((x for x in data["observations"] if x["company"] == c["id"] and x["metric"] == observation["metric"]), key=lambda x: x["disclosed_at"])
                progress = f'{o["metric"]} {o["value"]}{o["unit"]}（{o["period"]}）→ 目标 ≥{target}{unit or o["unit"]}'
                break
    distance = '收盘行情暂缺' if upper else ''
    bar = ''
    if upper and q:
        gap = (q['close'] / upper - 1) * 100
        distance = ('已在击球区内' if d.get('lower', 0) <= q['close'] <= upper else f'距击球上限 {gap:+.2f}%')
        position = max(0, min(100, q['close'] / max(q['close'], upper) * 100))
        bar = (f'<div class="distance"><div class="track"><i style="width:{position:.2f}%"></i></div>'
               f'<small>现价 {price(c, q["close"])}（价格日期 {escape(q["date"])}） · 击球上限 {price(c, upper) if is_etf(c) else format(upper, "g")} · {escape(distance)} · '
               f'红线价 {d["redline_price"] if d.get("redline_price") else "无明确价格"}</small></div>')
    return (f'<div class="decision {"stale" if d["blocked"] else ""}">'
            + (f'<p><em>现在怎么办 · {state}</em>'
               + (f'　空仓：{display(clean_decision_text(d["empty"]))}' if meaningful(d.get('empty')) else '')
               + (f'；持仓：{display(clean_decision_text(d["held"]))}' if meaningful(d.get('held')) else '')
               + '</p>' if meaningful(d.get('empty')) or meaningful(d.get('held')) else '')
            + (f'<p>离门槛还差多少：{display(distance)}</p>' if upper else '')
            + (f'<p>经营条件进度（当前值 / 目标值）：{display(progress)}；检查项：{display(clean_decision_text(d["next"]))}</p>' if not upper and progress != '待补' else (f'<p>最近催化剂或下次检查 / 下次检查什么：{display(clean_decision_text(d["next"]))}</p>' if meaningful(d.get('next')) else '')) +
            f'<small>依据日期 {escape(d["date"] or "未知")} · {display("；".join(d["issues"]))}</small>{bar}'
            + (f'<p><em>什么价格再买</em>　{display(clean_decision_text(d["buy"]))}</p>' if meaningful(d.get('buy')) else '')
            + (f'<p><em>什么情况要卖或失效</em>　{display(clean_decision_text(d["sell"]))}</p>' if meaningful(d.get('sell')) else '')
            + '</div>')


def approvals(companies, data, prices, today):
    groups = {k: [] for k in ('价格触发（待买入）', '距击球上限 5% 内', '距击球上限 10% 内', '结论变更', '红线临近或冲突暂缓', '新入选或剔除')}
    for c in companies:
        d = effective(c, data, prices, today)
        category = '红线临近或冲突暂缓' if d['blocked'] else '价格触发（待买入）' if d['triggered'] else d.get('category')
        if not d['blocked'] and not d['triggered'] and d['quote'] and d.get('upper'):
            gap = (d['quote']['close'] / d['upper'] - 1) * 100
            if 0 < gap <= 5:
                category = '距击球上限 5% 内'
            elif 5 < gap <= 10:
                category = '距击球上限 10% 内'
        if category not in groups:
            continue
        near_band = category in ('距击球上限 5% 内', '距击球上限 10% 内')
        if not d['blocked'] and not d['triggered'] and not near_band and d['date'] != today.isoformat():
            continue
        buy = presentation(c, data).get("decision", {}).get("buy", d["buy"])
        closing = price(c, d["quote"]["close"]) if d['quote'] else '行情暂缺'
        if d['quote']:
            closing += ' · ' + d['quote']['date'][5:] + ' 收盘'
            if d['quote']['date'] < today.isoformat():
                closing += '（上一交易日收盘，下一交易日复核）'
        action = '暂缓审批' if d['blocked'] else '待买入复核' if d['triggered'] else d['action']
        reason = '；'.join(d['issues']) or ('依据超过 90 天，待复核' if d['stale'] else d.get('reason', d['empty']))
        groups[category].append(f'<p><a href="#c-{escape(c["id"])}">{heading(short_name(c["name"]))}</a> · {closing} · 触发价 {display(buy)} · {action}<small>{display(reason)}</small></p>')
    groups['当日新增研究'] = []
    for r in data['research']:
        if (r.get('accepted_at') or r['date'])[:10] != today.isoformat():
            continue
        if not core_research(r) and len(r.get("companies", [])) == 1:
            anchor = f'c-{escape(r["companies"][0])}'
            groups['当日新增研究'].append(f'<p><a href="#{anchor}">{heading(r["title"])}</a></p>')
        else:
            groups['当日新增研究'].append(f'<p><a href="#r-{escape(r["id"])}">{heading(r["title"])}</a></p>')
    receipts = data["meta"].get("receipts", [])
    expected = receipts[-1].get("batches", []) if receipts else []
    actual = set(data["meta"].get("batches", {}))
    missing = [batch for batch in expected if batch not in actual]
    integrity = (f'<p class="batch-status">同步批次完整性：应到 {len(expected)} 批 / 实到 '
                f'{len(expected) - len(missing)} 批' +
                (f'；缺失：{escape("、".join(missing))}' if missing else '；无缺失') + '</p>')
    return integrity + ''.join(f'<div class="approval"><h3>{k}</h3>{"".join(v) or "<p>无</p>"}</div>' for k, v in groups.items())


def company(c, data, visible, prices=None, today=None):
    today = today or date.fromisoformat((data["meta"]["as_of"] or now())[:10])
    panel = decision_panel(c, data, prices or {}, today)
    c = presentation(c, data)
    cid = c["id"]
    facts = sorted((o for o in data["observations"] if o["company"] == cid),
                   key=lambda o: o["disclosed_at"], reverse=True)
    title = short_name(c["name"]) if len(symbols(c)) > 1 else c["name"]
    stamps = [c.get('decision', {}).get('date', '')] + [r.get('accepted_at') or r['date'] for r in data['research'] if cid in r.get('companies', [])] + [u['date'] for u in c.get('updates', [])]
    changed = max(stamps, default='')
    parts = [f'<details class="company" data-changed="{escape(changed)}" id="c-{escape(cid)}"><summary><span class="company-heading"><b>{heading(title)}</b>'
             f'{price_strip(c, prices or {})}</span>', "", '</summary>', panel, '<details class="background"><summary>公司底色与历史节点</summary><aside>']
    for metric in c.get("metrics", []):
        o = next((x for x in facts if x["metric"] == metric), None)
        value = f'{o["value"]}{escape(o["unit"])} · {escape(o["period"])} {source(o["source"])}' if o else "数据不足"
        label = f'{metric}（{o["period"]}）' if o and o.get("period") else metric
        parts.append(f'<div>{escape(label)}　{value}</div>')
    parts.append(f'</aside><p><em>公司底色</em>　{display(c.get("business", "数据不足"))}</p>{links(c, "")}')
    history = []
    for u in c.get("updates", []):
        history.append((u["date"][:10], "指标/公告", u.get("title", ""),
                        u.get("detail", u.get("text", "")), "", "", links(u, "")))
    grouped = {}
    for o in facts:
        grouped.setdefault((o["disclosed_at"], o.get("source", "")), []).append(o)
    for (stamp, ref), observations in grouped.items():
        if len(observations) > 1:
            title = f'{len(observations)} 项披露指标'
            rows = ''.join(f'<tr><th>{display(o["metric"])}（{display(o["period"])}）</th><td>{escape(str(o["value"]))}{escape(o["unit"])}</td><td>{display(o["period"])}</td></tr>' for o in observations)
            history.append((stamp[:10], "指标表 · 一手公告", title, f'<table class="metric-table">{rows}</table>', "", "", source(ref)))
        else:
            o = observations[0]
            title = f'{o["metric"]} {o["value"]}{o["unit"]}（{o["period"]}）'
            note = re.sub(r"^(?:阶段|最终)\s*·\s*|定性评价，未独立核验：", "", o.get("comment", ""))
            history.append((o["disclosed_at"][:10], "指标/公告 · 一手公告", title, note, "", "", source(o["source"])))
    def related_research(row):
        companies = row.get("companies", [])
        broad_title = re.search(r"策略|行业|产业链|宏观|专题|经济|能源基建|电源芯片|机器人硬信号|全球展望|年度论坛|市场调研|生猪养殖|展望|互联网|网安", clean(row.get("title", "")))
        return cid in companies and (len(companies) == 1 and not broad_title or not core_research(row))

    for row in reversed(data["research"]):
        if related_research(row):
            label = ("二手口述" if oral(row) else "研报") + " · " + source_tier(row)
            history.append((row["date"][:10], label, row["title"], row.get("fact") or row.get("summary", ""),
                            row.get("meaning") or row.get("significance") or row.get("science", ""),
                            row.get("condition") or row.get("logic", ""), links(row)))
    history.sort(key=lambda item: item[0], reverse=True)
    decision_row = {"links": c.get("links", [])}
    decision_date = c.get("decision", {}).get("source_date")
    if not c.get("links"):
        refs = []
        for observation in facts:
            if observation.get("source"):
                refs.append({"url": observation["source"], "label": f'{observation.get("metric", "指标来源")} · {observation.get("disclosed_at", "待补")}'})
        for research in data["research"]:
            if related_research(research) and research.get("source"):
                refs.append({"url": research["source"], "label": f'{research.get("title", "研究来源")} · {str(research.get("date", "待补"))[:10]}'} )
        for ref in refs:
            ref["label"] = re.sub(r"( · )(\d{4}-\d{2}-\d{2})T.*$", r"\1\2", ref["label"])
        decision_row["links"] = refs
    # Only an explicit, single calendar date can be the conclusion's source date.
    decision_date = decision_date if isinstance(decision_date, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", decision_date) else "待补"
    if decision_row["links"]:
        decision_refs = links(decision_row, "来源待补")
    else:
        decision_refs = "来源待补"
    if c.get("decision"):
        d = c["decision"]
        conclusion, buy = display(d["empty"]).strip(), display(d["buy"]).strip()
        suffix = f" · 买点：{buy}" if buy and buy != conclusion else ""
        parts[1] = (f'<span class="decision-summary"><b>{conclusion}{suffix}</b> '
                    f'<small>唯一生效结论 · {escape(d.get("date", "待复核"))} · 原发日期 {escape(decision_date)}</small></span>')
        parts[3] = f'<div class="decision-sources">{decision_refs}</div>' + panel
    else:
        parts[1] = status_bar(c, history)
    parts.append("<h3>近期节点</h3><p class=history-note>历史记录用于复盘；旧观点已被唯一生效结论取代。</p>"
                 if history else "<small>暂无历史节点</small>")
    for node_index, (stamp, label, title, fact, meaning, condition, refs) in enumerate(history[:30 if c.get("decision") else 5]):
        summary = excerpt(fact or meaning or condition or title)
        fact_detail = fact if fact.startswith('<table class="metric-table">') else (fact[len(summary):].lstrip() if fact and summary and fact.startswith(summary) else fact)
        # Classify the main conclusion, rather than boilerplate withdrawal conditions.
        semantic, polarity = badge(title + " " + fact + " " + meaning)
        if semantic == "neutral" and re.search("分批买|再动手|不急买|只盯", title):
            polarity = "◎ 操作建议"
        table_body = fact.startswith('<table class="metric-table">')
        latest_quote_date = max((q.get('date', '') for q in (prices or {}).values() if valid_quote(q)), default='')
        historical = stamp < latest_quote_date
        if historical:
            def mark_old(value):
                return re.sub(r'(?<![\d.])(\d+(?:\.\d+)?)\s*(元|港元)', r'\1\2（历史价）', value)
            title, fact, meaning, condition = map(mark_old, (title, fact, meaning, condition))
            summary = excerpt(fact or meaning or condition or title)
            fact_detail = fact if fact.startswith('<table class="metric-table">') else (fact[len(summary):].lstrip() if fact and summary and fact.startswith(summary) else fact)
        parts.append(f'<details class="node {semantic}" {"open" if node_index == 0 else ""}><summary><small>{escape(stamp)} · {label} · 历史记录 · 已被 {escape(c.get("decision", {}).get("date", "最新"))} 结论取代 <span class="badge">{polarity}</span></small>'
                     f'<b>{heading(title)}</b>{"" if table_body else f"<span>{display(summary)}</span>"}</summary>')
        for field_label, body in (("新增事实", fact_detail), ("研究意义/操作结论", meaning), ("关注与退出条件", condition)):
            if body:
                rendered_body = body if body.startswith('<table class="metric-table">') else display(body)
                if body.startswith('<table class="metric-table">'):
                    parts.append(rendered_body)
                else:
                    parts.append(f'<p><em>{field_label}</em>　{rendered_body}</p>')
        parts.append(f'<div>{refs}</div></details>')
    states = {e["prediction_id"]: e["status"] for e in data["evaluations"]}
    closed = 0
    for p in reversed(data["predictions"]):
        if p.get("company") != cid:
            continue
        pid = p["prediction_id"]
        status = states[pid]
        if status != "待验证":
            closed += 1
            if closed > 5:
                continue
        else:
            status = "等待披露数据"
        visible.append(pid)
        parts.append(f'<aside><small>{escape(status)} · 原判 {escape(pid)} · {escape(p["accepted_at"])}</small>'
                     f'{escape(p["original"])}<small>{escape(p["metric"])} · {escape(p["period"])} '
                     f'{escape(p["operator"])} {p["threshold"]} {escape(p["unit"])} ±{p["tolerance"]}；'
                     f'证伪 {escape(p["falsify_operator"])} {p["falsify_threshold"]} · 截止 {escape(p["deadline"])}</small></aside>')
    return "".join(parts) + "</details></details>"


def card(row, names, ai):
    current = ""
    superseded = f'<p class="history-note">已被 {escape(row["superseded_by"])} 结论取代 · 以下仅供历史复盘</p>' if row.get("superseded_by") else ""
    title = row["title"]
    if ai:
        category = row.get("category") or ("内容选题" if re.search("小红书|选题|视频", title)
                                            else "商业模式" if re.search("商业|生意|SaaS|变现", title) else "系统优化")
        body = display(row.get("summary") or row["solution"])
    else:
        conclusion = row.get("meaning") or row.get("significance") or row.get("summary") or row.get("science") or "结论待补"
        current = f'<p class="research-conclusion"><em>本文结论</em>　{display(conclusion)}</p>'
        category = row.get("tag", "研究")
        if oral(row):
            category += " · 二手口述"
        body = ""
        for label, key, old in (("新增事实", "fact", "summary"), ("研究意义", "meaning", "science"),
                                ("验证条件", "condition", "logic")):
            content = row.get(key) or row.get(old)
            if key == "meaning" and content == conclusion:
                continue
            if content:
                body += f'<p><em>{label if key in row else "历史观点" if key == "fact" else label}</em>　{display(content)}</p>'
        related = set(row.get("companies", []))
        for term, cid in (("恒生科技", "wl-hstech"), ("机器人", "wl-robotics"), ("国产算力", "wl-hk-gpu")):
            if term in category:
                related.add(cid)
        for cid in sorted(related & names.keys()):
            body += f'<a href="#c-{escape(cid)}">引用观察池结论：{heading(names[cid])} ↓</a>'
    # Three-part research nodes are folded to keep the feed scannable.
    paragraphs = len(re.findall(r"<p(?:\s|>)", body + current))
    if not ai and paragraphs >= 3:
        body = f'<details class="long-node"><summary>展开完整研究节点（{paragraphs} 段）</summary>{current}{body}</details>'
        current = ""
    fallback = "原创选题" if ai and category == "内容选题" else "来源未知"
    return (f'<article id="r-{escape(row["id"])}"><small>{escape(row["date"])} · {display(category)} · {source_tier(row)}</small>'
            f'<h3>{heading(title)}</h3>{current}{superseded}{body}<div>{cited(row, fallback)}</div></article>')


def core_research(row):
    """Keep broad research; company-specific analysis belongs in the company pool."""
    companies = row.get("companies", [])
    title = clean(row.get("title", ""))
    # These briefs lack companies metadata but are single-security valuation decisions.
    if not companies and row.get("id") in {
        "res-20261220-gigadevice-gs", "res-20261220-openai-hardware-luxshare",
        "res-20261220-fusion-energy", "res-20261220-us-ai-bubble-nvda",
    }:
        return False
    if re.search(r"策略|行业|产业链|宏观|专题|报告|经济|能源基建|电源芯片|机器人硬信号|全球展望|年度论坛|市场调研|生猪养殖|展望|互联网|网安", title):
        return True
    if len(companies) == 1:
        return False
    return True


def bounded(raw):
    require(len(raw) <= 500_000, "page exceeds 500 KB")
    if len(raw) > 350_000:
        print("::warning::page exceeds 350 KB", file=sys.stderr)
    return raw


def render(data, generated=None, prices=None):
    if prices is None:
        try:
            prices = json.loads((ROOT / "data/prices.json").read_text()).get("quotes", {})
        except (OSError, ValueError, AttributeError):
            prices = {}
    if not isinstance(prices, dict):
        prices = {}
    decision_day = date.fromisoformat((generated or now())[:10])
    meta = data["meta"]
    generated = generated or meta["as_of"] or now()
    today = date.fromisoformat(generated[:10])
    companies = [c for c in data["companies"] if c.get("active", True)]
    by_id = {c["id"]: c for c in companies}
    data = dict(data, research=[dated_research(r, by_id, prices) for r in data["research"]])
    names = {c["id"]: c["name"] for c in companies}
    require(len(names) == len(companies), "duplicate company")
    targets = {cid: ("c-", name) for cid, name in names.items()}

    def recent(kind, days=None):
        rows = sorted(reversed(data[kind]), key=lambda x: x["date"], reverse=True)
        return [r for r in rows if (age := (today - date.fromisoformat(r["date"])).days) >= 0
                and (days is None or age < days)]

    def cards(rows, ai=False):
        targets.update({r["id"]: ("r-", r["title"]) for r in rows})
        return "".join(card(r, names, ai) for r in rows)

    rows = recent("research")[:50]
    rows = [r for r in rows if core_research(r)]
    research = cards(rows[:20]) or "<p>暂无投研</p>"
    if len(rows) > 20:
        research += f'<details><summary>查看更多历史投研</summary>{cards(rows[20:])}</details>'
    ai = cards(recent("ai_feed", 7)[:15], True) or "<p>近七天暂无条目</p>"
    changes = ""
    for key in meta["highlights"]:
        # Retained highlights can outlive both feeds. Keep their full cards accessible.
        if key not in targets:
            match = next(((r, kind == "ai_feed") for kind in ("research", "ai_feed")
                          for r in data[kind] if r["id"] == key), None)
            require(match is not None, "unknown highlight")
            row, is_ai = match
            changes += (f'<details><summary>{heading(row["title"])}</summary>'
                        f'{card(row, names, is_ai)}</details>')
            continue
        prefix, title = targets[key]
        changes += f'<div><a href="#{prefix}{escape(key)}">{heading(title)}</a></div>'
    if meta["partial"]:
        reason = meta.get("partial_reason") or (meta.get("receipts", [{}])[-1].get("partial_reason") if meta.get("receipts") else None) or "最新同步批次仍有部分内容未更新，待后续批次补齐"
        changes += f'<p>部分未更新：{display(reason)}</p>'
    if not changes:
        changes = "今日无重要变化" if meta["partial"] is False else "暂无确认的变化摘要"
    visible = []
    market = max((q["date"] for c in companies for code in symbols(c)
                  if valid_quote(q := prices.get(code))), default=None)
    market = market or meta.get("market_date")
    session = meta.get("session") or ("周末休市" if today.weekday() >= 5 else "交易状态待核")
    latest = max((r.get("accepted_at") or r["date"] for r in data["research"]), default="")
    if "T" in latest:
        latest = datetime.fromisoformat(latest.replace("Z", "+00:00")).astimezone(
            timezone(timedelta(hours=8))).strftime("%m-%d %H:%M")
    pool_parts = []
    empty_cards = []
    for c in companies:
        rendered = company(c, data, visible, prices, decision_day)
        d = c.get("decision", {})
        if d.get("empty", "").startswith(("仅跟踪收盘行情", "结论待补", "数据不足")) or d.get("reason") == "补齐首页重点行情":
            empty_cards.append(rendered)
        else:
            pool_parts.append(rendered)
    if empty_cards:
        pool_parts.append('<details class="pending-pool"><summary>待补观察池清单（' + str(len(empty_cards)) + '）</summary>' + ''.join(empty_cards) + '</details>')
    page = Template((ROOT / "templates/index.html.tmpl").read_text()).substitute(
        generated=escape(generated), changes=approvals(companies, data, prices, decision_day) + (changes if "<details>" in changes else ""), research=research, ai=ai,
        market=f"行情截至 {market[5:]} 收盘" if market else "行情暂缺",
        freshness=f"价格截至 {escape(market or '待补')}；结论截至 {escape(latest or '待补')}；{escape(session)}。",
        research_time=escape(latest or "未知"),
        pool_count=len(companies), companies="".join(pool_parts))
    return bounded(page.encode()), visible


if __name__ == "__main__":
    raw, _ = render(load())
    (ROOT / "dist").mkdir(exist_ok=True)
    (ROOT / "dist/index.html").write_bytes(raw)
    print(len(raw), "bytes")
