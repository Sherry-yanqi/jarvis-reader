"""Static HTML only. Never splice data into JavaScript, styles or markup."""
import re
import sys
from datetime import date
from html import escape
from string import Template
from .validate import ROOT, load, now, require, url

METRICS = {
    "wl-catl": ("单季毛利率", "经营现金流净额", "全球份额"),
    "wl-cmb": ("净息差", "信用成本", "不良率"),
    "wl-mindray": ("海外营收增速", "经营现金流净额"),
    "wl-baofeng": ("烯烃价差", "气化煤采购价"),
    "wl-inovance": ("通用自动化收入", "工控毛利率"),
    "wl-hikvision": ("应收周转天数", "经营现金流净额"),
    "wl-robotics": ("整机出货量", "单机成本"),
    "wl-hstech": ("市盈率", "盈利增速"),
    "wl-hk-gpu": ("交付量", "研发费用率"),
    "wl-hk-robotics": ("订单金额", "量产交付量"),
    "wl-hk-llm": ("推理成本", "付费客户数"),
}


def clean(s):
    return re.sub(r"</?(?:br|strong|b|em)\s*/?>|[🟢🔴🟡]", "", s or "").replace("底仓红线", "公司观察池").replace("已落地", "待核验")


def short(s, n=100):
    s = clean(s)
    return escape(s[:n-1] + "…" if len(s) > n else s)


def source(s):
    try:
        return f'<a rel="noreferrer" href="{escape(url(s))}">原始来源 ↗</a>'
    except ValueError:
        return ""


def links(row):
    values = [row.get("source", "")] + [l["url"] for l in row.get("links", [])]
    values.extend(re.findall(r'https?://[\w./?=&%#-]+', row.get("where", ""), re.ASCII))
    return " ".join(filter(None, map(source, dict.fromkeys(values)))) or "来源未知"


def company(c, data, visible):
    cid = c["id"]
    facts = sorted((o for o in data["observations"] if o["company"] == cid),
                   key=lambda o: o["disclosed_at"], reverse=True)
    parts = [f'<details id="c-{escape(cid)}"><summary><b>{short(c["name"], 36)}</b>'
             f'<span>{short(c["statusLabel"])}</span><span>{short(c["indicator"])}</span></summary><aside>']
    for metric in METRICS[cid]:
        o = next((x for x in facts if x["metric"] == metric), None)
        value = f'{o["value"]}{escape(o["unit"])} · {escape(o["period"])} {source(o["source"])}' if o else "数据不足"
        parts.append(f'<div>{metric}　{value}</div>')
    parts.append(f'</aside><p><em>关注条件</em>　{short(c["indicator"], 240)}</p>'
                 f'<p><em>假设失效条件</em>　{short(c["redline"].partition("排雷红线：")[2] or "数据不足", 260)}</p>'
                 f'<p><em>公司底色</em>　{short(c["business"])}</p>{links(c)}')
    history = [(u["date"], short(u.get("title", "") + u.get("detail", u.get("text", "")), 200))
               for u in c["updates"]]
    for o in facts:
        note = " · 定性评价，未独立核验：" + short(o["comment"]) if "comment" in o else ""
        stage = "阶段" if o["stage"] == "interim" else "最终"
        history.append((o["disclosed_at"], f'{stage} · {short(o["metric"])} {o["value"]}{short(o["unit"])}'
                        f'（{short(o["period"])}）{note} {source(o["source"])}'))
    parts.append("<h3>近期节点</h3>" if history else "<small>暂无历史节点</small>")
    for stamp, body in sorted(history, key=lambda item: item[0], reverse=True)[:3]:
        parts.append(f'<p><small>{escape(stamp)}</small>{body}</p>')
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
        visible.append(pid)
        parts.append(f'<aside><small>{escape(status)} · 原判 {escape(pid)} · {escape(p["accepted_at"])}</small>'
                     f'{escape(p["original"])}<small>{escape(p["metric"])} · {escape(p["period"])} '
                     f'{escape(p["operator"])} {p["threshold"]} {escape(p["unit"])} ±{p["tolerance"]}；'
                     f'证伪 {escape(p["falsify_operator"])} {p["falsify_threshold"]} · 截止 {escape(p["deadline"])}</small></aside>')
    return "".join(parts) + "</details>"


def card(row, names, ai):
    title = row["title"]
    if ai:
        category = row.get("category") or ("内容选题" if re.search("小红书|选题|视频", title)
                                            else "商业模式" if re.search("商业|生意|SaaS|变现", title) else "系统优化")
        body = short(row.get("summary") or row["solution"], 420)
    else:
        category = row.get("tag", "研究")
        body = ""
        for label, key, old in (("新增事实", "fact", "summary"), ("研究意义", "meaning", "science"),
                                ("验证条件", "condition", "logic")):
            content = row.get(key) or row.get(old)
            if content:
                body += f'<p><em>{label if key in row else "历史观点" if key == "fact" else label}</em>　{short(content, 310)}</p>'
        related = set(row.get("companies", []))
        for cid, name in names.items():
            if name.split("（")[0] in str(row):
                related.add(cid)
        for term, cid in (("恒生科技", "wl-hstech"), ("机器人", "wl-robotics"), ("国产算力", "wl-hk-gpu")):
            if term in category:
                related.add(cid)
        for cid in sorted(related):
            body += f'<a href="#c-{escape(cid)}">{short(names[cid], 15)} ↓</a>'
    return (f'<article id="r-{escape(row["id"])}"><small>{escape(row["date"])} · {short(category)}</small>'
            f'<h3>{short(title, 150)}</h3>{body}<div>{links(row)}</div></article>')


def bounded(raw):
    require(len(raw) <= 500_000, "page exceeds 500 KB")
    if len(raw) > 350_000:
        print("::warning::page exceeds 350 KB", file=sys.stderr)
    return raw


def render(data, generated=None):
    meta = data["meta"]
    generated = generated or meta["as_of"] or now()
    today = date.fromisoformat(generated[:10])
    names = {c["id"]: c["name"] for c in data["companies"]}
    require(list(names) == list(METRICS), "unexpected pool")
    targets = {cid: ("c-", name) for cid, name in names.items()}

    def feed(kind, limit):
        rows = sorted(reversed(data[kind]), key=lambda x: x["date"], reverse=True)
        rows = [r for r in rows if 0 <= (today - date.fromisoformat(r["date"])).days < 7]
        rows.sort(key=lambda r: r["id"] not in meta["highlights"])
        rows = rows[:limit]
        targets.update({r["id"]: ("r-", r["title"]) for r in rows})
        return "".join(card(r, names, kind == "ai_feed") for r in rows) or "<p>近七天暂无条目</p>"

    research, ai = feed("research", 20), feed("ai_feed", 15)
    changes = ""
    for key in meta["highlights"]:
        require(key in targets, "highlight outside visible feed")
        prefix, title = targets[key]
        changes += f'<div><a href="#{prefix}{escape(key)}">{short(title, 80)}</a></div>'
    if meta["partial"]:
        changes += "<p>部分未更新</p>"
    if not changes:
        changes = "今日无重要变化" if meta["partial"] is False else "暂无确认的变化摘要"
    visible = []
    page = Template((ROOT / "templates/index.html.tmpl").read_text()).substitute(
        generated=escape(generated), changes=changes, research=research, ai=ai,
        market=escape(meta["market_date"] or "未知"), session=escape(meta["session"] or ""),
        research_time=escape(max((r.get("accepted_at", r["date"]) for r in data["research"]), default="未知")),
        published=escape(meta["receipts"][-1]["published_at"] if meta["receipts"] else "未知"),
        companies="".join(company(c, data, visible) for c in data["companies"]))
    return bounded(page.encode()), visible


if __name__ == "__main__":
    raw, _ = render(load())
    (ROOT / "dist").mkdir(exist_ok=True)
    (ROOT / "dist/index.html").write_bytes(raw)
    print(len(raw), "bytes")
