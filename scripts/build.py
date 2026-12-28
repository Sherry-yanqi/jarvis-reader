"""Static HTML only. Never splice data into JavaScript, styles or markup."""
import re
import json
import sys
from urllib.parse import parse_qs, urlsplit, unquote
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from html import escape
from string import Template
from .fetch_prices import symbols, valid_quote
from .content_p0 import (
    TIER_RANK,
    VERIFICATION_RANK,
    build_decision_sheet,
    canonical_source_tier,
    count_verification_tiers,
    dedup_research_rows,
    display_source_tier,
    evaluate_early_signal,
    is_active_change,
    is_clue_pool_row,
    is_core_admissible,
    is_second_hand,
    resolve_change_type,
    resolve_published_at,
    resolve_verification,
    resolve_verified,
    second_hand_clue_summary,
)
from .decisions import effective
from .integrity import resolve_market_date, summarize_integrity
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
    return is_second_hand(row)


def source_tier(row, ai=False):
    return display_source_tier(row, ai=ai)


def source(s, label="原始来源 ↗"):
    try:
        return f'<a target="_blank" rel="noopener noreferrer" href="{escape(url(s))}">{label}</a>'
    except ValueError:
        return ""


def canonical_url(value):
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


def links(row, fallback="来源未知", fold_multiple=True):
    values = [row.get("source", "")] + [l["url"] for l in row.get("links", [])]
    values.extend(re.findall(r'https?://[\w./?=&%#-]+', row.get("where", ""), re.ASCII))
    unique = {}
    for value in values:
        key = canonical_url(value)
        if key:
            unique.setdefault(key, value)
    if not unique:
        return fallback
    rendered = []
    for index, value in enumerate(unique.values()):
        try:
            label = display(next((item.get("label") for item in row.get("links", []) if canonical_url(item.get("url", "")) == canonical_url(value) and item.get("label")), f"来源 {index + 1}"))
            rendered.append(f'<a target="_blank" rel="noopener noreferrer" href="{escape(url(value))}">{label}</a>')
        except ValueError:
            pass
    if not rendered:
        return fallback
    if len(rendered) == 1:
        return f'<a target="_blank" rel="noopener noreferrer" href="{escape(url(next(iter(unique.values()))))}">原始来源 ↗</a>'
    if fold_multiple:
        return f'<details class="source-list"><summary>来源 {len(rendered)} 条</summary>' + " ".join(rendered) + '</details>'
    return " ".join(rendered)


def cited(row, fallback="来源待补"):
    return f'{links(row, fallback)} · 原发日期 {escape(resolve_published_at(row))}'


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


def newer_research_for(c, data, d):
    base_date = d.get("date") or ""
    if not base_date:
        return None
    name = short_name(c["name"])
    cid = c["id"]
    matches = []
    for r in data.get("research", []):
        r_date = r.get("date", "")
        if r_date <= base_date:
            continue
        if cid in r.get("companies", []) or (name and name in clean(r.get("title", ""))):
            matches.append(r)
    return max(matches, key=lambda r: (r.get("date", ""), r.get("accepted_at") or ""), default=None)


def company_decision_view(c, data, d):
    """Single source of truth for effective opinion across Today Approvals & Watchlist."""
    red, gap, near = signals(d)
    shown = presentation(c, data).get("decision", {})
    empty_txt = clean(shown.get("empty") or d.get("empty") or "")
    held_txt = clean(d.get("held") or "")
    buy_txt = clean(shown.get("buy") or d.get("buy") or "")
    lower, upper = d.get("lower"), d.get("upper")
    new_r = newer_research_for(c, data, d)

    # P0-3: Price reached buy zone, yet effective opinion is still "等"
    if d["triggered"] and not red and not d["blocked"] and d.get("action") == "等":
        eff_day = d["date"][5:] if len(d.get("date", "")) >= 10 else (d.get("date") or "当前")
        cond_detail = ""
        if new_r:
            new_day = new_r["date"][5:] if len(new_r.get("date", "")) >= 10 else new_r.get("date", "")
            raw_cond = clean(new_r.get("condition") or "").split("撤退红线")[0].removeprefix("动手条件：").strip("。； ")
            cond_detail = raw_cond or "补充条件未提供"
            summary = f'价格已达标｜{eff_day} 生效意见仍为「等」｜{new_day} 新研究待确认是否替代'
            confirm = f'确认是否用 {new_day} 新研究替代「等」；补充条件：{cond_detail}'
            panel_state = f'价格已达标 · 生效意见仍为「等」'
            panel_note = f'{eff_day} 生效意见仍为「等」，{new_day} 有新研究（{clean(new_r["title"])}）待确认是否替代；回踩/补充条件：{cond_detail}'
        else:
            raw_cond = empty_txt if "回踩" in empty_txt or "确认" in empty_txt else "补充条件未提供"
            summary = f'价格已达标｜{eff_day} 生效意见仍为「等」｜待确认补充条件'
            confirm = f'价格已进入 {buy_txt}，确认回踩条件：{raw_cond}'
            panel_state = '价格已达标 · 生效意见仍为「等」'
            panel_note = f'{eff_day} 生效意见仍为「等」；回踩/补充条件：{raw_cond}'
        return {
            "mode": "price_vs_opinion",
            "summary": summary,
            "confirm": confirm,
            "panel_state": panel_state,
            "panel_note": panel_note,
            "empty_line": empty_txt,
            "held_line": held_txt,
        }

    # P0-2: Triggered buy with distinct empty vs held add-on threshold (e.g. CMB 40-43 vs <38)
    add_match = re.search(r'(跌破\s*\d+(?:\.\d+)?\s*元)', held_txt)
    if d["triggered"] and not red and not d["blocked"] and d.get("action") == "买" and add_match:
        add_line = add_match.group(1)
        band = f'{format(lower, "g")}–{format(upper, "g")} 元' if lower and upper else buy_txt
        summary = f'空仓｜已进入 {band}首次配置复核区；持仓｜未到加仓条件，{add_line}再复核'
        confirm = f'空仓核对是否按 {band}分批首次配置；持仓暂不加仓（{add_line}为加仓线，非止损线）'
        return {
            "mode": "split_empty_held",
            "summary": summary,
            "confirm": confirm,
            "panel_state": "空仓可复核 / 持仓观望",
            "panel_note": "",
            "empty_line": f'已进入 {band}首次配置复核区（{empty_txt}）',
            "held_line": f'未到加仓条件，{held_txt}（{add_line}为加仓复核线，非止损线）',
        }

    # Default view
    confirm = empty_txt or d.get("reason") or "复核条件后决策"
    return {
        "mode": "default",
        "summary": "",
        "confirm": confirm,
        "panel_state": "",
        "panel_note": "",
        "empty_line": empty_txt,
        "held_line": held_txt,
    }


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
            # Bind NAV to its security's clause, never another ETF in the report.
            clauses = re.split(r"[｜|；。]", fact)
            clause = next((part for part in clauses if any(code in part for code in codes)), "")
            nav = re.search(r"(?:(\d{2}-\d{2})|(?:(\d{1,2})月(\d{1,2})日))\s*(?:官方)?净值\s*(\d+\.\d+)\s*元", clause)
            if nav:
                nav_day = nav[1] or f"{int(nav[2]):02d}-{int(nav[3]):02d}"
                result["nav_label"] = f"净值 {float(nav[4]):.4f}（实际净值日期 {nav_day}）"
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
        warning_attr = ' class="premium-warning"' if warning else ""
        nav = f'<small{warning_attr}>{display(nav_text)}{" · ⚠ 高溢价" if warning else ""}</small>'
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
    return (f'<span class="status {kind}">{tag} · '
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


def decision_panel(c, data, prices, today, decision=None):
    d = dict(decision) if decision is not None else effective(c, data, prices, today)
    shown = (c if decision is not None else presentation(c, data)).get("decision", {})
    for field in ("empty", "buy"):
        if field in shown:
            d[field] = shown[field]
    view = company_decision_view(c, data, d)
    state = '待核实 · 暂缓审批' if d['issues'] else '待复核' if d['stale'] else (view['panel_state'] or d['action'])
    red, gap, _ = signals(d)
    if red:
        state = '红线触发 · 暂缓审批'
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
    if gap is not None:
        distance = ('已在击球区内' if d['triggered'] and not red else f'距门槛高 {gap:.2f}%' if gap > 0 else f'距击球上限 {gap:+.2f}%')
        position = max(0, min(100, q['close'] / max(q['close'], upper) * 100))
        bar = (f'<div class="distance"><div class="track"><i style="width:{position:.2f}%"></i></div>'
               f'<small>现价 {price(c, q["close"])}（价格日期 {escape(q["date"])}） · 击球上限 {price(c, upper) if is_etf(c) else format(upper, "g")} · {escape(distance)} · '
               f'红线价 {d["redline_price"] if d.get("redline_price") else "无明确价格"}</small></div>')

    empty_display = view['empty_line'] if view['mode'] == 'split_empty_held' else clean_decision_text(d.get('empty'))
    held_display = view['held_line'] if view['mode'] == 'split_empty_held' else clean_decision_text(d.get('held'))

    if view['mode'] == 'split_empty_held':
        action_block = (
            f'<p><em>现在怎么办 · {display(state)}</em></p>'
            f'<p><em>空仓</em>　{display(empty_display)}</p>'
            f'<p><em>持仓</em>　{display(held_display)}</p>'
        )
    else:
        action_block = (
            (f'<p><em>现在怎么办 · {display(state)}</em>'
             + (f'　空仓：{display(empty_display)}' if meaningful(empty_display) else '')
             + (f'；持仓：{display(held_display)}' if meaningful(held_display) else '')
             + '</p>' if meaningful(empty_display) or meaningful(held_display) else '')
            + (f'<p><em>价格与意见分离提示</em>　{display(view["panel_note"])}</p>' if view.get("panel_note") else '')
        )

    legacy_review_note = ""
    if d.get("verification_status") not in ("已证实", "部分证实", "verified", "partially_verified"):
        rev_day = d.get("review_date") or d.get("next_check_date")
        if not (isinstance(rev_day, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", rev_day)):
            rev_day = (today + timedelta(days=7)).isoformat()
        legacy_review_note = f'<small class="legacy-review-tag">历史结论待复核 · 复核日期 {escape(rev_day)}</small>'

    return (f'<div class="decision{" stale" if d["blocked"] else ""}">'
            + legacy_review_note
            + action_block
            + (f'<p>离门槛还差多少：{display(distance)}</p>' if upper else '')
            + (f'<p>经营条件进度（当前值 / 目标值）：{display(progress)}；检查项：{display(clean_decision_text(d["next"]))}</p>' if not upper and progress != '待补' else (f'<p>最近催化剂或下次检查 / 下次检查什么：{display(clean_decision_text(d["next"]))}</p>' if meaningful(d.get('next')) else '')) +
            f'<small>依据日期 {escape(d["date"] or "未知")} · {display("；".join(d["issues"]))}</small>{bar}'
            + (f'<p><em>什么价格再买</em>　{display(clean_decision_text(d["buy"]))}</p>' if meaningful(d.get('buy')) else '')
            + (f'<p class="sell-rule"><em>什么情况要卖或失效</em>　{display(clean_decision_text(d["sell"]))}</p>' if meaningful(d.get('sell')) else '')
            + '</div>')


def signals(decision):
    quote = decision['quote']
    upper = decision.get('upper')
    redline = decision.get('redline_price')
    red = bool(quote and redline and quote['close'] <= redline)
    gap = None
    if quote and upper and upper > 0:
        gap = (Decimal(str(quote['close'])) / Decimal(str(upper)) - 1) * 100
    near = not (red or decision['blocked']) and gap is not None and 0 < gap <= 10
    return red, gap, near


def approvals(companies, data, prices, today, integrity_info=None, include_integrity=True,
              active_research=None, pending_research=None, falsified_research=None):
    groups = {k: [] for k in ('价格触发（待买入）', '距击球上限 5% 内', '距击球上限 10% 内', '结论变更', '红线临近或冲突暂缓', '新入选或剔除')}
    approval_cards = []
    near_items = []
    red_items = []
    for c in companies:
        d = effective(c, data, prices, today)
        red, gap, near = signals(d)
        if red or d['blocked']:
            category = '红线临近或冲突暂缓'
        elif d['triggered']:
            category = '价格触发（待买入）'
        elif near:
            category = '距击球上限 5% 内' if gap <= 5 else '距击球上限 10% 内'
        elif d['date'] == today.isoformat() and d.get('category') in ('结论变更', '红线临近或冲突暂缓', '新入选或剔除'):
            category = d['category']
        else:
            continue
        name = heading(short_name(c['name']) or c['name'])
        target = f'#c-{escape(c["id"])}'
        buy = presentation(c, data).get("decision", {}).get("buy", d["buy"])
        view = company_decision_view(c, data, d)
        currency = "港元" if d['quote'] and d['quote'].get('currency') == 'HKD' else "元"
        closing = f'{price(c, d["quote"]["close"])} {currency}' if d['quote'] else '行情暂缺'
        closing_detail = price(c, d["quote"]["close"]) if d['quote'] else '行情暂缺'
        if d['quote']:
            closing += f'（{d["quote"]["date"][5:]} 收盘）'
            closing_detail += ' · ' + d['quote']['date'][5:] + ' 收盘'
            if d['quote']['date'] < today.isoformat():
                closing_detail += '（上一交易日收盘，下一交易日复核）'
        action = '红线触发 · 暂缓审批' if red else '暂缓审批' if d['blocked'] else '待买入复核' if d['triggered'] else d['action']
        reason = '；'.join(d['issues']) or ('依据超过 90 天，待复核' if d['stale'] else (view['summary'] or d.get('reason', d['empty'])))
        if red:
            red_items.append(f'<a href="{target}" class="urgent">{name} 红线触发</a>')
        elif near:
            # P0-1: Near-trigger is NOT red, and explicitly says "距门槛高 X%" instead of "+X%"
            near_items.append(f'<a href="{target}">{name}距门槛高 {gap:.2f}%</a>')
        else:
            cond_line = view['summary'] or f'触发价 {clean(buy)} · {action}'
            confirm_line = '；'.join(d['issues']) or ('依据超过 90 天，待复核' if d['stale'] else view['confirm'])
            approval_cards.append(
                f'<a class="approval-row" href="{target}">'
                f'<span class="approval-row-top"><strong>{name}</strong><span class="approval-price">{escape(closing)}</span></span>'
                f'<span class="approval-cond">条件：{display(cond_line)}</span>'
                f'<span class="approval-confirm">待确认：{display(confirm_line)}</span>'
                f'</a>'
            )
        groups[category].append(f'<p><a href="{target}">{name}</a> · {closing_detail} · 触发价 {display(buy)} · {display(action)}<small>{display(reason)}</small></p>')
    groups['当日新增研究'] = []
    for r in data['research']:
        if (r.get('accepted_at') or r['date'])[:10] != today.isoformat():
            continue
        r_title = strip_oral_duplication(r["title"], is_title=True) if oral(r) else r["title"]
        if not core_research(r) and len(r.get("companies", [])) == 1:
            anchor = f'c-{escape(r["companies"][0])}'
            groups['当日新增研究'].append(f'<p><a href="#{anchor}">{heading(r_title)}</a></p>')
        else:
            groups['当日新增研究'].append(f'<p><a href="#r-{escape(r["id"])}">{heading(r_title)}</a></p>')
    info = integrity_info or summarize_integrity(
        data["meta"],
        reference_time=data["meta"].get("as_of"),
        market_date=resolve_market_date(data, prices),
    )
    status_cls = f'batch-status {info["severity"]}' if info["severity"] != "ok" else "batch-status"
    integrity = f'<p class="{status_cls}">{escape(info["status_text"])}</p>' if include_integrity else ""

    sheet_research = active_research if active_research is not None else [
        r for r in dedup_research_rows([r for r in reversed(data.get("research", [])) if core_research(r)])
        if is_core_admissible(r)
    ]
    decision_sheet = build_decision_sheet(
        companies, data, prices, today, sheet_research, data.get("research", []),
        effective, signals, presentation, company_decision_view,
        catalysts, price, short_name,
        pending_research=pending_research,
        falsified_research=falsified_research,
    )

    approval_html = ''.join(approval_cards) or '<p class="approval-confirm">今日无待审批标的</p>'
    near_text = '、'.join(near_items[:3]) + (f' 等 {len(near_items)} 项' if len(near_items) > 3 else '') if near_items else '暂无'
    red_text = '、'.join(red_items[:3]) + (f' 等 {len(red_items)} 项' if len(red_items) > 3 else '') if red_items else '暂无'
    red_items_attr = ' class="urgent"' if red_items else ""
    signal_bar = (
        f'<div class="signal-bar">'
        f'<span>近触发 · {len(near_items)}：{near_text}</span>'
        f'<span>·</span>'
        f'<span{red_items_attr}>红线触发 · {len(red_items)}：{red_text}</span>'
        f'</div>'
    )
    overview_html = f'<div class="overview"><div class="overview-head">今日审批单 · {len(approval_cards)}</div>{approval_html}{signal_bar}</div>'
    rows = ''.join(f'<div class="approval"><h3>{key}</h3>{"".join(items) or "<p>无</p>"}</div>' for key, items in groups.items())
    return (f'{decision_sheet}<details class="approval-drawer"><summary>审批明细与当日研究（待审批 {len(approval_cards)} · 当日研究 {len(groups["当日新增研究"])}）</summary>'
            f'{overview_html}{integrity}{rows}</details>')


def instant(value):
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return stamp.astimezone(timezone.utc) if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def last_change(company, data, cutoff):
    cid = company['id']
    stamps = [company.get('decision', {}).get('date')]
    stamps.extend(row['date'] for row in company.get('updates', []))
    stamps.extend(row.get('accepted_at') or row['date'] for row in data['research'] if cid in row.get('companies', []))
    stamps.extend(row.get('accepted_at') or row['disclosed_at'] for row in data['observations'] if row['company'] == cid)
    predictions = {row['prediction_id']: row['accepted_at'] for row in data['predictions'] if row.get('company') == cid}
    stamps.extend(predictions.values())
    stamps.extend(row.get('evaluated_at') for row in data['evaluations'] if row['prediction_id'] in predictions)
    return max((stamp for value in stamps if value and (stamp := instant(value)) <= cutoff), default=None)


def catalysts(company, today):
    fields = (company.get('decision', {}).get('next'), company.get('indicator'))
    text = '；'.join(dict.fromkeys(field for field in fields if field))
    events = []
    for clause in re.split(r'[；;。\n]', text):
        normalized = re.sub(r'(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日', r'\1-\2-\3', clause)
        for match in re.finditer(r'(?<!\d)(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?!\d)', normalized):
            try:
                day = date(*map(int, match.groups()))
            except ValueError:
                continue
            if today < day <= today + timedelta(days=30):
                events.append((day, clause.strip()))
    return sorted(events)


def card_header(company, data, decision, cutoff, changed, facts, states):
    red, gap, near = signals(decision)
    age = (cutoff.date() - changed.date()).days if changed else None
    shown = company.get('decision', {})
    view = company_decision_view(company, data, decision)
    if age is not None and age > 14:
        kind, label = 'expired', f'过期 {age - 14} 天（{age} 天未更新）'
        if red:
            kind, label = 'red', f'红线触发 · 过期 {age - 14} 天'
    elif red:
        kind, label = 'red', '红线触发'
    elif decision['blocked'] or shown.get('empty') == '结论待补':
        kind, label = 'expired', '待复核'
    elif near:
        kind, label = 'near', '接近门槛'
    else:
        kind, label = 'valid', '有效'
    for row in data['predictions']:
        if row.get('company') != company['id'] or states.get(row['prediction_id'], '待验证') != '待验证':
            continue
        if any(fact.get('stage') == 'final' and all(fact[key] == row[key] for key in ('period', 'metric', 'unit'))
               and instant(row['accepted_at']) < instant(fact['disclosed_at']) <= cutoff for fact in facts):
            label += ' · 待验收'
            break
    if decision['issues'] or red:
        conclusion = '暂缓审批，先复核红线或数据冲突。'
    elif decision['stale'] and shown:
        conclusion = '结论待复核，暂缓审批。'
    elif view['summary']:
        conclusion = view['summary']
    else:
        conclusion = shown.get('empty') or company.get('statusLabel') or '结论待补'
        conclusion = re.split(r'(?<=[。！？])', clean(conclusion), maxsplit=1)[0]
        if len(conclusion) > 36:
            conclusion = next((text for text in (company.get('statusLabel'), decision.get('reason'))
                               if text and len(text) <= 36), decision['action'])
    distance = '收盘行情暂缺' if decision.get('upper') else '无明确价格门槛'
    if gap is not None:
        distance = '已在击球区内' if decision['triggered'] and not red else f'距门槛高 {gap:.2f}%' if gap > 0 else f'距上限 {gap:+.2f}%'
    events = catalysts(company, cutoff.date())
    check = events[0][1] if events else shown.get('next')
    check = re.split(r'[；。]', check or '待补', maxsplit=1)[0].removeprefix('下次')
    title = short_name(company['name']) if len(symbols(company)) > 1 else company['name']
    legacy_hint = ""
    if shown.get("verification_status") not in ("已证实", "部分证实", "verified", "partially_verified"):
        rev_day = shown.get("review_date") or shown.get("next_check_date")
        if not (isinstance(rev_day, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", rev_day)):
            rev_day = (cutoff.date() + timedelta(days=7)).isoformat()
        legacy_hint = f' · 历史结论待复核（{escape(rev_day)}）'
    # P0-1: Only actual redline triggers get .urgent red highlight, never untriggered near-trigger
    red_attr = ' class="urgent"' if red else ""
    return (f'<span class="company-heading"><b>{heading(title)}</b><span class="badge {kind}">{label}</span></span>'
            f'<b class="decision-summary">{display(conclusion)}</b>'
            f'<span class="check"><strong{red_attr}>{distance}</strong> · 下次检查：{display(check)}{legacy_hint}</span>')


def company(c, data, visible, prices=None, today=None, changed=None, hidden=False):
    cutoff = instant(data['meta']['as_of'] or now())
    today = today or cutoff.date()
    decision = effective(c, data, prices or {}, today)
    c = presentation(c, data)
    panel = decision_panel(c, data, prices or {}, today, decision)
    cid = c["id"]
    facts = sorted((o for o in data["observations"] if o["company"] == cid),
                   key=lambda o: o["disclosed_at"], reverse=True)
    states = {e["prediction_id"]: e["status"] for e in data["evaluations"]}
    changed = changed or last_change(c, data, cutoff)
    header = card_header(c, data, decision, cutoff, changed, facts, states)
    parts = [f'<details class="company" data-changed="{changed.isoformat() if changed else ""}" id="c-{escape(cid)}"{" hidden" if hidden else ""}>'
             f'<summary>{header}</summary>', price_strip(c, prices or {}), '', panel, '<details class="background"><summary>公司底色与历史节点</summary><aside>']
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
            tier = source_tier(row, ai=False)
            label = tier if oral(row) else f"研报 · {tier}"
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
        parts[2] = f'<small>唯一生效结论 · {escape(d.get("date", "待复核"))} · 原发日期 {escape(decision_date)}</small>'
        parts[3] = f'<div class="decision-sources">{decision_refs}</div>' + panel
    else:
        parts[2] = status_bar(c, history)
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
        parts.append(f'<details class="node {semantic}" {"open" if node_index == 0 else ""}><summary><small>{escape(stamp)} · {label} · 历史记录 · 已被 {escape(c.get("decision", {}).get("date", "最新"))} 结论取代 · {polarity}</small>'
                     f'<b>{heading(title)}</b>{"" if table_body else f"<span>{display(summary)}</span>"}</summary>')
        for field_label, body in (("新增事实", fact_detail), ("研究意义/操作结论", meaning), ("关注与退出条件", condition)):
            if body:
                rendered_body = body if body.startswith('<table class="metric-table">') else display(body)
                if body.startswith('<table class="metric-table">'):
                    parts.append(f'<div class="table-scroll">{rendered_body}</div>')
                else:
                    parts.append(f'<p><em>{field_label}</em>　{rendered_body}</p>')
        parts.append(f'<div>{refs}</div></details>')
    closed = 0
    for p in reversed(data["predictions"]):
        if p.get("company") != cid:
            continue
        pid = p["prediction_id"]
        status = states.get(pid, '待验证')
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


def ai_summary(text):
    # Escape the entire summary before adding any markup.
    parts = re.split(r"(【[^【】]+】)", display(text))
    return parts[0] + "".join(
        f'<p class="ai-part"><strong>{label}</strong>{body}</p>'
        for label, body in zip(parts[1::2], parts[2::2])
    )


def research_delta(row):
    """P1-5: Extract concise delta/change to show outside the fold."""
    title = clean(row.get("title", ""))
    fact = clean(row.get("fact") or row.get("summary") or "")
    meaning = clean(row.get("meaning") or row.get("significance") or row.get("science") or "")
    # Special crisp delta for industry hard-signal ledgers (e.g. 产业硬信号台账第2期)
    if "产业硬信号台账" in title and "仅 1 条新增硬信号" in fact:
        return "新增 1 条｜鸣志电器主动降温｜汇川与工控链判断未变"
    m_count = re.search(r"(仅\s*\d+\s*条新增硬信号|新增\s*\d+\s*条[^，。；]*)", fact)
    if m_count and meaning:
        first_sentence = re.split(r"(?<=[。！？])", meaning, maxsplit=1)[0]
        return f'{m_count.group(1)}｜{first_sentence}'
    first_meaning = re.split(r"(?<=[。！？])", meaning, maxsplit=1)[0] if meaning else ""
    if first_meaning:
        return first_meaning
    return re.split(r"(?<=[。！？])", fact, maxsplit=1)[0] or "结论待补"


def strip_oral_duplication(text, is_title=False):
    if is_title:
        text = re.sub(r"[（(]\s*B站二手转述[^）)]*[）)]", "", text)
        text = re.sub(r"[（(]\s*二手转述[^）)]*[）)]", "", text)
        return text.strip()
    text = re.sub(r"本条来自\s*B\s*站二手会议转述[（(][^）)]*[）)][。；]?\s*", "", text)
    text = re.sub(r"^二手视频口述[：:]\s*", "", text)
    return text.strip()


def normalize_ai_row(row):
    """P2-7: Clarify 30% net margin fee scope on cross-border weekly report."""
    r = dict(row)
    if r.get("id") == "ai-20261222-cn-bid-review":
        r["title"] = "标书审查（已暂停，仅供历史参考）"
        r["summary"] = "【当前定位】30 天 AI 流程改造；标书审查已暂停，不再列为主攻。历史记录：" + r.get("summary", "")
    if r.get("id") == "ai-20261222-crossborder-weekly" or "跨境选品周报" in r.get("title", ""):
        r["title"] = r.get("title", "").replace("30% 毛利线", "30% 净毛利线（扣约20%佣金税费运费）")
        if r.get("summary"):
            r["summary"] = r["summary"].replace("算两成税费后溢价偏薄", "扣除约20%平台佣金、税费与国际运费后，净毛利未达30%门槛")
    return r


def ai_priority_tier(row):
    """P1-6: 0 = 主攻项目, 1 = 暂缓/借鉴/精选, 2 = 明确不做/排除项."""
    text = clean(row.get("title", "") + " " + (row.get("summary") or row.get("solution") or ""))
    if row.get("id") == "ai-20261222-cn-bid-review":
        return 2
    # Explicitly "不做" / skip items go to Tier 2
    if re.search(r"结论[：: ]*不做|我们不做|大客户版不做|模式不做", text):
        return 2
    # Explicitly "主攻" / "先做这个" items go to Tier 0 (pinned at top)
    if re.search(r"唯一主攻|我们先做这个|标书审查先做|本地服务AI前台先做|主攻项目", text):
        return 0
    return 1


def dedup_and_prioritize_ai(ai_rows):
    """P1-6: Deduplicate same-company/same-source AI entries & group into 主攻 / 暂缓借鉴 / 不做."""
    groups = []
    index_by_key = {}
    for raw_row in ai_rows:
        row = normalize_ai_row(raw_row)
        src = canonical_url(row.get("source", ""))
        key = (row.get("date", ""), src) if src else (row.get("date", ""), row.get("id", ""))
        if key in index_by_key:
            groups[index_by_key[key]].append(row)
        else:
            index_by_key[key] = len(groups)
            groups.append([row])

    merged = []
    for items in groups:
        if len(items) == 1:
            merged.append(items[0])
            continue
        # Merge multiple variants (e.g. Avoca x3, EliseAI x3, Goodcall x3, Fin x3, Digits x3)
        aliases = [it["id"] for it in items]
        src_lower = (items[0].get("source") or "").lower()
        # Pick primary record (prefer detail > plain > first)
        primary = next((it for it in items if it["id"].endswith("-detail")), None) \
            or next((it for it in items if it["id"].endswith("-plain")), None) \
            or items[0]
        combined = dict(primary)
        combined["_aliases"] = [a for a in aliases if a != primary["id"]]
        if "eliseai.com" in src_lower:
            combined["title"] = f'EliseAI（已合并 {len(items)} 条）：大客户版不做，小诊所场景待核实'
            combined["summary"] = (
                "【合并结论】大客户版（大物业/大医院）不做：决策链长、获客最慢、医疗合规成本高；"
                "小诊所场景待核实（本质回到本地服务前台），只学「一个行业垂直包圆」的思路。"
                "【核验依据】官方 2026-06-10 披露年化收入超 2 亿美元，覆盖美国六分之一公寓，定价不公开。"
            )
        elif "avoca.ai" in src_lower:
            combined["title"] = f'Avoca（唯一主攻 · 已合并 {len(items)} 条）：本地服务 AI 前台先做，企业微信文字版试点'
            combined["summary"] = (
                "【主攻与下一步】当前唯一主攻：先切一家家装维修/汽修/诊所连锁做熟人试点，只做企业微信文字版"
                "（秒回咨询、问清需求、查档期、写预约表），按门店月费+成功预约收费（可先免费试 30 天），陌生外呼先不做。"
                "【美国验证】官方称服务 1000 多家企业、累计处理 4000 多万次触点、预约率同比升 33%，定价不公开。"
            )
        elif "goodcall.com" in src_lower:
            combined["title"] = f'Goodcall（已合并 {len(items)} 条）：照抄按客户数三档定价表，小商家不主攻'
            combined["summary"] = (
                "【合并结论】不主攻个体小商家（获客难、客单低），直接抄它的定价结构给连锁门店："
                "按客户数分三档（原版 79/129/299 美元含 100/500/2000 客户），换人民币三档，企业微信先行、电话后接。"
            )
        elif "fin.ai" in src_lower:
            combined["title"] = f'Fin（已合并 {len(items)} 条）：只抄「按解决结果收费」单位，不单独做客服平台'
            combined["summary"] = (
                "【合并结论】不单做通用客服平台，直接复用其计费锚点：按成功解决一次收费（原版 0.99 美元/次，答不上不收费），"
                "迁移到国内本地前台与预约回写场景中作为绩效加价项。"
            )
        elif "digits.com" in src_lower:
            combined["title"] = f'Digits（已合并 {len(items)} 条）：AI 记账代账渠道暂缓，有合作方再启动'
            combined["summary"] = (
                "【合并结论】先放着、暂缓推进。美国原版按企业收 65–250 美元/月；国内需绑定代账公司分发，待有确定合作方再启动。"
            )
        else:
            combined["title"] = f'{clean(primary["title"])}（已合并 {len(items)} 条）'
        merged.append(combined)

    tier0 = [r for r in merged if ai_priority_tier(r) == 0]
    tier1 = [r for r in merged if ai_priority_tier(r) == 1]
    tier2 = [r for r in merged if ai_priority_tier(r) == 2]
    return tier0, tier1, tier2


def _composite_extras(row, targets=None, today_iso=""):
    parts = []
    ver = resolve_verification(row)

    if ver["falsified"]:
        back_id = ver["falsifies_id"] or row.get("superseded_by") or ""
        back_html = ""
        if back_id:
            if targets and back_id in targets:
                prefix, label = targets[back_id]
                back_html = f' · <a href="#{prefix}{escape(back_id)}">回链修正旧结论：{heading(label)}</a>'
            else:
                prefix = "c-" if back_id.startswith("wl-") else "r-"
                back_html = f' · <a href="#{prefix}{escape(back_id)}">回链修正旧结论：{escape(back_id)}</a>'
        parts.append(
            f'<div class="falsified-banner"><strong>已证伪 · 回链修正旧结论</strong>'
            f'{back_html}<span>原判断已作废，不再作为有效决策依据</span></div>'
        )

    if ver["downgraded"] and ver["downgrade_reason"]:
        parts.append(f'<div class="downgrade-note">{escape(ver["downgrade_reason"])}</div>')

    if ver["evidence_links"]:
        ev_anchors = " ".join(
            f'<a target="_blank" rel="noopener noreferrer" href="{escape(item["url"])}">{display(item["label"])} ↗</a>'
            for item in ver["evidence_links"]
        )
        parts.append(f'<div class="ver-evidence"><em>独立证据链接</em> {ev_anchors}</div>')

    if ver["verified_items"]:
        v_list = "".join(f'<li>{display(item)}</li>' for item in ver["verified_items"])
        parts.append(f'<div class="ver-seg verified-seg"><strong>已证实项</strong><ul>{v_list}</ul></div>')
    if ver["unverified_items"]:
        u_list = "".join(f'<li>{display(item)}</li>' for item in ver["unverified_items"])
        parts.append(f'<div class="ver-seg unverified-seg"><strong>未证实项（不参与动作建议）</strong><ul>{u_list}</ul></div>')

    if ver["verification_metric"] or ver["verification_date"] or ver["falsification_line"]:
        v_bits = []
        if ver["verification_metric"]:
            v_bits.append(f'<span><em>验证指标</em> {display(ver["verification_metric"])}</span>')
        if ver["verification_date"]:
            is_due = bool(today_iso and ver["verification_date"] <= today_iso)
            badge_cls = "due-badge due-alert" if is_due else "due-badge"
            badge_txt = f'到期需验收（{ver["verification_date"]}）' if is_due else f'验证日 {ver["verification_date"]}'
            v_bits.append(f'<span><em>验证日期</em> <b class="{badge_cls}">{escape(badge_txt)}</b></span>')
        if ver["falsification_line"]:
            v_bits.append(f'<span><em>证伪线</em> {display(ver["falsification_line"])}</span>')
        parts.append('<div class="card-contract">' + "".join(v_bits) + '</div>')

    contract_bits = []
    if row.get("trigger_price") is not None:
        contract_bits.append(f'<span><em>触发价</em> {display(str(row["trigger_price"]))}</span>')
    if row.get("invalidation_line"):
        contract_bits.append(f'<span><em>失效线</em> {display(row["invalidation_line"])}</span>')
    if row.get("next_check_date"):
        contract_bits.append(f'<span><em>下次检查日</em> {escape(row["next_check_date"])}</span>')
    if row.get("conflict_resolution"):
        contract_bits.append(f'<span><em>冲突裁决</em> {display(row["conflict_resolution"])}</span>')
    if ver["verified_at"]:
        contract_bits.append(f'<span><em>证实日期</em> {escape(ver["verified_at"])}</span>')
    if ver["valid_until"]:
        expired = bool(today_iso and ver["valid_until"] < today_iso)
        exp_txt = f'证实已过期 · 待复核（有效期 {ver["valid_until"]}）' if expired else f'有效期至 {ver["valid_until"]}'
        contract_bits.append(f'<span><em>证实有效期</em> <b class="ver-expiry-badge">{escape(exp_txt)}</b></span>')
    if ver["source_accuracy_display"]:
        contract_bits.append(
            f'<span class="src-acc"><em>源历史正确率</em> {display(ver["source_accuracy_display"])}（仅展示，不参与准入）</span>'
        )
    if contract_bits:
        parts.append('<div class="card-contract">' + "".join(contract_bits) + '</div>')
    chain = row.get("_evidence_chain")
    if chain:
        items = "".join(
            f'<li><em>{escape(label)}</em>：{display(val)}</li>'
            for label, val in chain
        )
        parts.append(f'<div class="evidence-chain"><strong>合并证据链</strong><ul>{items}</ul></div>')
    notes = row.get("_merged_footnotes") or row.get("footnotes")
    if notes:
        rendered_notes = []
        for item in notes:
            if isinstance(item, str):
                rendered_notes.append(f'<li>{display(item)}</li>')
                continue
            status = item.get("status")
            status_tag = f'<span class="fn-status">{escape(status)}</span> ' if status else ""
            date_tag = f'{escape(item["date"])} · ' if item.get("date") else ""
            src_tag = (" " + source(item["source"], "原链接 ↗")) if item.get("source") else ""
            rendered_notes.append(f'<li>{status_tag}{date_tag}{display(item["note"])}{src_tag}</li>')
        parts.append(f'<div class="card-footnotes"><strong>脚注与旧口径</strong><ul>{"".join(rendered_notes)}</ul></div>')
    history_entries = row.get("conclusion_history")
    if history_entries:
        rows_html = []
        for h in history_entries:
            prev = f'{display(h["previous"])} → ' if h.get("previous") else ""
            why = f'（{display(h["reason"])}）' if h.get("reason") else ""
            ref = (" " + source(h["source"], "依据 ↗")) if h.get("source") else ""
            rows_html.append(f'<li><span>{escape(h["date"])}</span> {prev}{display(h["conclusion"])}{why}{ref}</li>')
        parts.append(
            f'<details class="conclusion-history"><summary>结论变更记录（{len(rows_html)} 条）</summary>'
            f'<ul>{"".join(rows_html)}</ul></details>'
        )
    return "".join(parts)


def early_signal_card(row, names, today_iso=""):
    """Render a physically isolated Three-Gate Early Signal card with all 6 fixed fields."""
    es = evaluate_early_signal(row)
    pub_date = resolve_published_at(row)
    due = es["due_date"]
    is_due = bool(today_iso and due and due <= today_iso)
    attrs = ""
    if due:
        attrs += f' data-verification-date="{escape(due)}" data-due-kind="early-signal"'
        attrs += f' data-due-state="{"due" if is_due else "pending"}"'
        attrs += f' data-due-title="{escape(clean(row.get("title", "")))}"'
        attrs += f' data-due-metric="{escape(clean(es["verification_metric"]))}"'
        attrs += f' data-due-falsify="{escape(clean(es["trial_falsification_line"] or es["falsification_condition"]))}"'
    action_cls = {
        "可以小仓试": "es-action-pill trial",
        "等证实再加": "es-action-pill wait",
    }.get(es["effective_action"], "es-action-pill observe")
    due_badge_html = ""
    if due:
        due_txt = "到期需验收 · 未证实降级或退出" if is_due else f"验证期限 {due}"
        due_cls = "due-badge due-alert" if is_due else "due-badge"
        due_badge_html = f'<span class="{due_cls}">{escape(due_txt)}</span>'
    acc_html = (
        f'<span><em>源历史正确率</em> {display(es["source_accuracy_display"])}（仅展示，不参与准入）</span>'
        if es["source_accuracy_display"] else ""
    )
    floor_html = f' · 基本面托底：{display(es["fundamental_floor"])}' if es["fundamental_floor"] else ""
    trial_parts = []
    if es["trial_cap"]:
        trial_parts.append(f'试仓上限：{display(es["trial_cap"])}')
    if es["trial_deadline"]:
        trial_parts.append(f'试仓期限：{escape(es["trial_deadline"])}')
    if es["trial_falsification_line"]:
        trial_parts.append(f'试仓证伪线：{display(es["trial_falsification_line"])}')
    if es["trial_downgraded"]:
        trial_line = escape(es["trial_downgrade_reason"])
    elif trial_parts:
        trial_line = "；".join(trial_parts)
    else:
        trial_line = "未触发试仓（仅观察 / 等证实再加）"
    downgrade_html = f'<div class="downgrade-note">{escape(es["trial_downgrade_reason"])}</div>' if es["trial_downgraded"] else ""
    v_date_note = f' · 验证日期 {escape(es["verification_date"])}' if es["verification_date"] else ""
    related_html = "".join(
        f'<a href="#c-{escape(cid)}">引用观察池结论：{heading(names[cid])} ↓</a>'
        for cid in sorted(set(row.get("companies", [])) & names.keys())
    )
    cls_str = "early-signal-card is-due" if is_due else "early-signal-card"
    return (
        f'<article id="r-{escape(row["id"])}" class="{cls_str}"{attrs}>'
        f'<div class="meta-row">'
        f'<span>早期信号 · 转述调研</span>'
        f'<span>原发日期 {escape(pub_date)}</span>'
        f'<span class="{action_cls}">行动：{escape(es["effective_action"])}</span>'
        f'{due_badge_html}'
        f'</div>'
        f'<h3>{heading(row["title"])}</h3>'
        f'{downgrade_html}'
        f'<div class="es-grid">'
        f'<span><em>1. 来源与调研类型</em> {display(es["source_research_type"])}</span>'
        f'{acc_html}'
        f'<span><em>2. 核心说法</em> {display(es["core_claim"])}</span>'
        f'<span><em>3. 价格与估值位置</em> {display(es["price_valuation_position"])}{floor_html}</span>'
        f'<span><em>4. 独立侧证</em> {display(es["independent_corroboration"])}</span>'
        f'<span><em>5. 验证指标与证伪条件</em> {display(es["verification_metric"])}{v_date_note}；证伪条件：{display(es["falsification_condition"])}</span>'
        f'<span><em>6. 行动三档与试仓约束</em> {escape(es["effective_action"])}（{trial_line}）</span>'
        f'</div>'
        f'{related_html}'
        f'<div>{links(row, "来源待补")}</div>'
        f'</article>'
    )


def card(row, names, ai, extra_class="", targets=None, today_iso=""):
    current = ""
    superseded = f'<p class="history-note">已被 {escape(row["superseded_by"])} 结论取代 · 以下仅供历史复盘</p>' if row.get("superseded_by") else ""
    is_oral = oral(row)
    ver = resolve_verification(row)
    is_verified = resolve_verified(row, ai=ai)
    pub_date = resolve_published_at(row)
    chg_type = resolve_change_type(row)
    title = strip_oral_duplication(row["title"], is_title=True) if is_oral else row["title"]
    tier = source_tier(row, ai=ai)
    aliases = "".join(f'<span id="r-{escape(a)}"></span>' for a in row.get("_aliases", []))
    if ai:
        category = row.get("category") or ("内容选题" if re.search("小红书|选题|视频", title)
                                            else "商业模式" if re.search("商业|生意|SaaS|变现", title) else "系统优化")
        body = ai_summary(row.get("summary") or row["solution"])
        if row.get("active_conclusion"):
            body += f'<div class="card-contract"><span><em>生效结论</em> {display(row["active_conclusion"])}</span></div>'
        delta_html = ""
    else:
        if row.get("active_conclusion"):
            delta_text = row["active_conclusion"]
        elif is_oral and not is_verified:
            delta_text = second_hand_clue_summary(row)
        else:
            delta_text = research_delta(row)
        category = row.get("tag", "研究")
        body = ""
        for label, key, old in (("新增事实", "fact", "summary"), ("研究意义", "meaning", "science"),
                                ("验证条件", "condition", "logic")):
            content = row.get(key) or row.get(old)
            if is_oral and content:
                content = strip_oral_duplication(content, is_title=False)
            if key == "meaning" and clean(content) == clean(delta_text):
                continue
            if content:
                body += f'<p><em>{label if key in row else "历史观点" if key == "fact" else label}</em>　{display(content)}</p>'
        related = set(row.get("companies", []))
        for term, cid in (("恒生科技", "wl-hstech"), ("机器人", "wl-robotics"), ("国产算力", "wl-hk-gpu")):
            if term in category:
                related.add(cid)
        for cid in sorted(related & names.keys()):
            body += f'<a href="#c-{escape(cid)}">引用观察池结论：{heading(names[cid])} ↓</a>'
        concl_label = "生效结论" if row.get("active_conclusion") else "本文结论"
        current = f'<p><em>{concl_label}</em>　{display(delta_text)}</p>'
        # P1-5: Keep concise delta OUTSIDE the fold; fold the remaining full details inside <details class="long-node">
        paragraphs = len(re.findall(r"<p(?:\s|>)", body + current))
        if paragraphs >= 3:
            inner_count = len(re.findall(r"<p(?:\s|>)", body))
            body = f'<details class="long-node"><summary>展开完整事实与验证条件（{inner_count} 段）</summary>{body}</details>'
        delta_html = ""
    extras = _composite_extras(row, targets=targets, today_iso=today_iso)
    fallback = "原创选题" if ai and category == "内容选题" else "来源未知"
    eff_status = ver["effective_status"]
    ver_cls_map = {
        "已证实": "tag-ver verified",
        "部分证实": "tag-ver partial",
        "待验证": "tag-ver pending",
        "不可验证": "tag-ver unverifiable",
        "已证伪": "tag-ver falsified",
        "未证实": "tag-ver unverified",
    }
    ver_cls = ver_cls_map.get(eff_status, "tag-ver unverified")
    ver_txt = eff_status
    due_attrs = ""
    card_classes = [c for c in extra_class.split() if c]
    if ver["falsified"]:
        card_classes.append("card-falsified")
    if ver["pending_eligible"] and ver["verification_date"]:
        v_date = ver["verification_date"]
        is_due = bool(today_iso and v_date <= today_iso)
        if is_due:
            card_classes.append("is-due")
        due_attrs += (
            f' data-verification-date="{escape(v_date)}"'
            f' data-due-state="{"due" if is_due else "pending"}"'
            f' data-due-title="{escape(clean(title))}"'
            f' data-due-metric="{escape(clean(ver["verification_metric"]))}"'
            f' data-due-falsify="{escape(clean(ver["falsification_line"]))}"'
        )
    if ver["valid_until"]:
        due_attrs += f' data-valid-until="{escape(ver["valid_until"])}"'
    chg_html = ""
    if not ai or "change_type" in row:
        chg_label = "待核结论变更线索" if (is_oral and not is_verified and chg_type == "结论变更") else chg_type
        chg_html = f'<span>{escape(chg_label)}</span>'
    ver_html = (
        f'<span class="{ver_cls}">{escape(ver_txt)}</span>'
        if (not ai or ver["raw_status"] is not None) else ""
    )
    meta_html = (
        f'<div class="meta-row">'
        f'<span>来源：{escape(tier)}</span>'
        f'<span>原发日期 {escape(pub_date)}</span>'
        f'{ver_html}'
        f'{chg_html}'
        f'<span>{display(category)}</span>'
        f'</div>'
    )
    cls_attr = f' class="{" ".join(card_classes)}"' if card_classes else ""
    return (f'<article id="r-{escape(row["id"])}"{cls_attr}{due_attrs}>{aliases}{meta_html}'
            f'<h3>{heading(title)}</h3>{delta_html}{current}{superseded}{body}{extras}{links(row, fallback)}</article>')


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
    require(len(raw) <= 600_000, "page exceeds 600 KB")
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
    cutoff = instant(meta['as_of'] or generated)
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

    today_iso = decision_day.isoformat()
    all_targets = dict(targets)
    for r in data["research"]:
        all_targets.setdefault(r["id"], ("r-", r["title"]))

    def cards(rows, ai=False, extra_class=""):
        for r in rows:
            targets[r["id"]] = ("r-", r["title"])
            for alias in r.get("_aliases", []):
                targets[alias] = ("r-", r["title"])
        return "".join(card(r, names, ai, extra_class=extra_class, targets=all_targets, today_iso=today_iso) for r in rows)

    recent_research_50 = recent("research")[:50]

    # Three-Gate Early Signal Zone (physically isolated from core top 5)
    early_signal_rows = [
        r for r in recent_research_50
        if (es := evaluate_early_signal(r)) and es["qualified"]
    ]
    early_signal_ids = {r["id"] for r in early_signal_rows}
    for r in early_signal_rows:
        targets[r["id"]] = ("r-", r["title"])

    early_signals_html = "".join(early_signal_card(r, names, today_iso=today_iso)
                                 for r in early_signal_rows)

    all_core = [r for r in recent_research_50 if core_research(r) and r["id"] not in early_signal_ids]
    deduped_core = dedup_research_rows(all_core)
    ver_counts = count_verification_tiers(deduped_core)

    falsified_rows = [r for r in deduped_core if resolve_verification(r)["falsified"]]
    pending_rows = [r for r in deduped_core if resolve_verification(r)["pending_eligible"]]
    core_rows = [r for r in deduped_core if is_core_admissible(r)]
    core_rows.sort(
        key=lambda r: (
            r.get("date", ""),
            -VERIFICATION_RANK[resolve_verification(r)["effective_status"]],
            -TIER_RANK[canonical_source_tier(r, ai=False)],
        ),
        reverse=True,
    )
    core_ids = {r["id"] for r in core_rows}
    pending_ids = {r["id"] for r in pending_rows}
    falsified_ids = {r["id"] for r in falsified_rows}

    rest_rows = [
        r for r in deduped_core
        if r["id"] not in core_ids and r["id"] not in pending_ids and r["id"] not in falsified_ids
    ]
    archive_rows = [r for r in rest_rows if not is_active_change(r)]
    clue_rows = [r for r in rest_rows if is_active_change(r)]
    # Pin unverified conclusion-change clues at top of clue pool without ever entering core top 5
    clue_rows.sort(key=lambda r: 0 if (is_second_hand(r) and resolve_change_type(r) == "结论变更") else 1)

    core_top5 = core_rows[:5]
    core_unverified_count = sum(1 for r in core_top5 if not resolve_verification(r)["core_eligible"])
    ver_bar = (
        '<div class="verification-counts">'
        f'<span class="core-zero-badge">核心前五未证实 <b>{core_unverified_count}</b></span>'
        f'<span>已证实 <b>{ver_counts["已证实"]}</b></span>'
        f'<span>部分证实 <b>{ver_counts["部分证实"]}</b></span>'
        f'<span>待验证 <b>{ver_counts["待验证"]}</b></span>'
        f'<span>不可验证 <b>{ver_counts["不可验证"]}</b></span>'
        f'<span>已证伪 <b>{ver_counts["已证伪"]}</b></span>'
        f'<span>未证实 <b>{ver_counts["未证实"]}</b></span>'
        '</div>'
    ) if deduped_core else ""

    research_parts = [ver_bar] if ver_bar else []
    if deduped_core:
        unverified_clues = sum(resolve_verification(r)["effective_status"] == "未证实" for r in clue_rows)
        unverified_archive = sum(resolve_verification(r)["effective_status"] == "未证实" for r in archive_rows)
        research_parts.append(
            f'<small class="count-note">未证实 {ver_counts["未证实"]} 条含线索池 {unverified_clues} 条、'
            f'无新变化归档 {unverified_archive} 条；线索池共 {len(clue_rows)} 条，按有无新变化分组。</small>'
        )
    if falsified_rows:
        research_parts.append(
            f'<div class="falsified-box" id="falsified-corrections">'
            f'<h3>已证伪修正警示（{len(falsified_rows)} 条 · 回链修正旧结论）</h3>'
            f'{cards(falsified_rows)}</div>'
        )
    if core_top5:
        research_parts.append(
            f'<div class="core-top5" id="core-top5">'
            f'<h3>核心前五（仅已证实 / 分段标注部分证实 · 未证实为零）</h3>'
            f'{cards(core_top5)}</div>'
        )
    if len(core_rows) > 5:
        research_parts.append(
            f'<div class="core-more">{cards(core_rows[5:20])}</div>'
        )
    if len(core_rows) > 20:
        research_parts.append(
            f'<details><summary>查看更多历史投研（其余 {len(core_rows) - 20} 条）</summary>{cards(core_rows[20:])}</details>'
        )
    if pending_rows:
        research_parts.append(
            f'<div class="pending-ver-box" id="pending-verification">'
            f'<h3>催化剂 / 待验收栏（待验证三件齐备 · {len(pending_rows)} 条）</h3>'
            f'{cards(pending_rows, False, extra_class="pending-card")}</div>'
        )
    if clue_rows:
        clue_head = cards(clue_rows[:20], False, extra_class="clue-card")
        clue_tail = (
            f'<details><summary>查看更多历史投研（其余 {len(clue_rows) - 20} 条）</summary>'
            f'{cards(clue_rows[20:], False, extra_class="clue-card")}</details>'
            if len(clue_rows) > 20 else ""
        )
        research_parts.append(
            f'<details class="clue-pool"><summary>线索池 · 未证实 / 不可验证与历史未核投研（{len(clue_rows)} 条，默认折叠，禁入核心前五）</summary>'
            f'{clue_head}{clue_tail}</details>'
        )
    if archive_rows:
        research_parts.append(
            f'<details class="archive-pool"><summary>资料库 / 归档区 · 无四类变化（{len(archive_rows)} 条）</summary>'
            f'{cards(archive_rows, False, extra_class="archive-card")}</details>'
        )
    research = "".join(research_parts)

    ai_recent_all = recent("ai_feed", 7)
    ai_archive = [r for r in ai_recent_all if "change_type" in r and not is_active_change(r)]
    ai_active = [r for r in ai_recent_all if not ("change_type" in r and not is_active_change(r))]
    tier0, tier1, tier2 = dedup_and_prioritize_ai(ai_active)
    ai_blocks = []
    if tier0:
        ai_blocks.append(f'<div class="ai-group-title">主攻项目（优先推进 · {len(tier0)} 条）</div>' + cards(tier0, True, extra_class="ai-priority"))
    if tier1:
        ai_blocks.append(f'<div class="ai-group-title">暂缓 / 借鉴与精选（{len(tier1)} 条）</div>' + cards(tier1[:8], True))
        # Incremental chunks of 10 instead of a single 35-card dump
        rest = tier1[8:]
        for start in range(0, len(rest), 10):
            chunk = rest[start:start + 10]
            hi = 8 + start + len(chunk)
            lo = 8 + start + 1
            ai_blocks.append(f'<details><summary>展开更多精选（第 {lo}–{hi} 条，共 {len(chunk)} 条）</summary>{cards(chunk, True)}</details>')
    if tier2:
        ai_blocks.append(f'<details class="ai-skip-group"><summary>明确不做 / 排除项（{len(tier2)} 条）</summary>{cards(tier2, True)}</details>')
    if ai_archive:
        ai_blocks.append(f'<details class="archive-pool"><summary>资料库 / 归档区 · 无四类变化（{len(ai_archive)} 条）</summary>{cards(ai_archive, True, extra_class="archive-card")}</details>')
    ai = "".join(ai_blocks)
    # Preserve older records without duplicating full cards or their anchors.
    def archive(kind):
        items = []
        last_day = previous = None
        for row in recent(kind):
            if row["id"] in targets:
                continue
            if row["date"] != last_day:
                previous = None
                last_day = row["date"]
                items.append(f'<time>{last_day}</time>')
            body = " ".join(display(row[k]) for k in ("summary", "solution", "fact", "meaning", "condition")
                            if row.get(k))
            href = f' href="{escape(url(row["source"]))}"' if row.get("source") else ""
            entry = (href, heading(row["title"]), body)
            anchor = f'r-{escape(row["id"])}'
            if entry == previous:
                items.insert(-1, f'<span id="{anchor}"></span>')
            else:
                items.append(f'<a id="{anchor}"{href}>{entry[1]} {body}</a>')
                previous = entry
        return '<div class="archive">' + "".join(items) + '</div>' if items else ""

    research += archive("research")
    older_ai = archive("ai_feed")
    require(set(meta["highlights"]) <= set(names) | {r["id"] for k in ("research", "ai_feed")
                                                   for r in data[k]}, "unknown highlight")
    visible = []
    market = max((q["date"] for c in companies for code in symbols(c)
                  if valid_quote(q := prices.get(code))), default=None)
    market = market or meta.get("market_date")
    integrity_info = summarize_integrity(meta, reference_time=generated, market_date=market)
    batch_pill = integrity_info["pill_text"]
    batch_pill_cls = f' {integrity_info["severity"]}' if integrity_info["severity"] != "ok" else ""
    status_cls = f'batch-status {integrity_info["severity"]}' if integrity_info["severity"] != "ok" else "batch-status"
    tech_status = (
        f'<details class="tech-status"><summary>更新详情</summary>'
        f'<span class="batch-pill{batch_pill_cls}">{escape(batch_pill)}</span>'
        f'<p class="{status_cls}">{escape(integrity_info["status_text"])}</p></details>'
    )

    updates = {c['id']: last_change(c, data, cutoff) for c in companies}
    ordered = sorted(updates, key=lambda cid: updates[cid] or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    recent_ids = [cid for cid in ordered if updates[cid] and cutoff - updates[cid] <= timedelta(hours=48)]
    notice = ''
    if ordered and not recent_ids:
        recent_ids = [cid for cid in ordered if updates[cid] == updates[ordered[0]]]
        notice = '近 48h 无新增，已展示最近更新'
    selected = set(recent_ids[:10])
    pool_parts, empty_cards, events = [], [], []
    for c in companies:
        cid = c['id']
        rendered = company(c, data, visible, prices, decision_day, updates[cid], cid not in selected)
        events.extend((day, cid, text) for day, text in catalysts(c, cutoff.date()))
        d = c.get("decision", {})
        if d.get("empty", "").startswith(("仅跟踪收盘行情", "结论待补", "数据不足")) or d.get("reason") == "补齐首页重点行情":
            empty_cards.append(rendered)
        else:
            pool_parts.append(rendered)
    if empty_cards:
        pool_parts.append(f'<details class="pending-pool"><summary>待补观察池清单（{len(empty_cards)}）</summary>' + ''.join(empty_cards) + '</details>')
    timeline = ''.join(f'<p><time>{day}</time> <a href="#c-{escape(cid)}">{heading(short_name(names[cid]))}</a> {display(text)}</p>'
                       for day, cid, text in sorted(events))

    def fold(label, content, key):
        return f'<details id="{key}"><summary>{label}</summary>{content}</details>' if content else ""

    actions, watch, picks = [], [], []
    seen = set()

    def add(group, limit, target, title, note, ids=()):
        title = re.sub(r"（已合并 \d+ 条）| · 已合并 \d+ 条", "", clean(title))
        if not title or re.search(r"https?://|审批|原件待核|原发日期待补|去重合并|截断|三道门|四件门槛|物理隔离|未证实为零", title):
            return
        keys = set(ids) | {title} | {cid for cid, name in names.items() if short_name(name) and short_name(name) in title}
        if len(group) >= limit or keys & seen:
            return
        seen.update(keys)
        group.append(f'<a class="brief" href="#{escape(target)}"><strong>{heading(title)}</strong>'
                     f'<small>{display(note)}</small></a>')

    candidates = []
    for c in companies:
        d = effective(c, data, prices, decision_day)
        red, gap, near = signals(d)
        changed = d["date"] == today_iso and d.get("category") in ("结论变更", "新入选或剔除", "红线临近或冲突暂缓")
        if red or d["blocked"]:
            rank, note = 0, "当前判断 · 暂缓，需复核风险"
        elif d["triggered"]:
            rank, note = 1, "已到关注价格 · 复核当前判断"
        elif changed:
            rank, note = 2, "当前判断有变化"
        elif near:
            rank, note = 3, f"接近观察价 · 高于关注价格 {gap:.2f}%"
        else:
            continue
        fresh = changed or (d["quote"] and d["quote"]["date"] == today_iso)
        candidates.append((rank, c, note, fresh))

    for rank, c, note, fresh in sorted(candidates, key=lambda item: item[0]):
        action = rank < 3 and fresh and decision_day.weekday() < 5 and len(actions) < 3
        add(actions if action else watch, 3 if action else 5, "c-" + c["id"],
            short_name(c["name"]), note, [c["id"]])

    company_news = [r for r in recent_research_50 if not core_research(r)
                    and r["id"] not in early_signal_ids and is_core_admissible(r)]
    for rows, label in ((falsified_rows, "已证伪"), (core_rows + company_news, "当前判断"),
                        (early_signal_rows, "早期信号 · 尚未证实")):
        for r in rows:
            if 0 <= (decision_day - date.fromisoformat(r["date"])).days < 7 and (rows is falsified_rows or is_active_change(r)):
                add(watch, 5, "r-" + r["id"], r["title"], label, r.get("companies", []))
    for r in tier0 + tier1:
        add(picks, 2, "r-" + r["id"], r["title"], r["date"], r.get("companies", []))

    status = "行情截至 " + escape(market) if market else "行情暂缺"
    if not actions:
        status = "今日无需新增动作 · " + status
    if meta["partial"] or integrity_info["severity"] == "alert":
        status += " · 更新不完整，最近更新 " + escape(meta["as_of"])
    # Surface the latest explicitly reported premium with its original date and risk.
    # This is a historical report quote, not a live quote or a recomputed premium.
    for r in recent("research"):
        match = re.search(r"513100[^；。｜]*?溢价(?:率)?(?:约|为|高达)?\s*(\d+(?:\.\d+)?)%", r.get("fact", ""))
        if match:
            if Decimal(match[1]) > 8:
                status += (f'<p class="premium-warning"><a href="#r-{escape(r["id"])}">'
                           f'高溢价别碰：纳指 513100 报告溢价 {escape(match[1])}%'
                           f'（{escape(r["date"])}，历史数据，买前重查）。</a></p>')
            break
    for r in pending_rows + ai_active:
        due = r.get("next_check_date") or resolve_verification(r)["verification_date"]
        if due and today_iso <= due <= (decision_day + timedelta(days=7)).isoformat():
            timeline += f'<p><time>{escape(due)}</time> <a href="#r-{escape(r["id"])}">{heading(r["title"])}</a></p>'
    if early_signals_html:
        early_signals_html = "<p>转述调研不是公告，可信度要打折，仓位也要打折，等验证后再决定。</p>" + early_signals_html
    investment = (fold("早期信号", early_signals_html, "early-signals")
                  + fold("未来 30 天催化剂", timeline, "timeline")
                  + fold("历史研报", research, "research"))
    ai_detail = fold("全部 AI 记录", ai + fold("更早记录", older_ai, "older-ai"), "ai-list")
    ai_section = ('<section id="ai"><h2>AI机会</h2>' + "".join(picks) + ai_detail + "</section>"
                  if picks else "")
    if not picks:
        tech_status = tech_status.replace("</details>", fold("历史记录", ai + older_ai, "ai-history") + "</details>")
    page = Template((ROOT / "templates/index.html.tmpl").read_text()).substitute(
        generated=escape(generated), status=status, actions="".join(actions), watch="".join(watch),
        investment=investment, ai_section=ai_section, tech_status=tech_status,
        notice=notice, shown=len(selected), pool_count=len(companies), companies="".join(pool_parts))
    raw = bounded(page.encode())
    return raw, visible


if __name__ == "__main__":
    raw, _ = render(load())
    (ROOT / "dist").mkdir(exist_ok=True)
    (ROOT / "dist/index.html").write_bytes(raw)
    print(len(raw), "bytes")
