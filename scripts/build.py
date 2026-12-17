"""Static HTML only. Never splice data into JavaScript, styles or markup."""
import re
import sys
from datetime import date
from html import escape
from string import Template
from .validate import ROOT, load, now, require, url

def clean(s):
    return re.sub(r"</?(?:br|strong|b|em)\s*/?>|[🟢🔴🟡]", "", s or "").replace("底仓红线", "公司观察池").replace("已落地", "待核验")


def display(s):
    return escape(clean(s))


def oral(row):
    return ("bilibili.com/video/" in row.get("source", "") or "B站闭门会" in row["title"]
            or clean(row.get("fact") or row.get("summary")).lstrip().startswith("二手视频口述"))


def source(s):
    try:
        return f'<a rel="noreferrer" href="{escape(url(s))}">原始来源 ↗</a>'
    except ValueError:
        return ""


def links(row, fallback="来源未知"):
    values = [row.get("source", "")] + [l["url"] for l in row.get("links", [])]
    values.extend(re.findall(r'https?://[\w./?=&%#-]+', row.get("where", ""), re.ASCII))
    return " ".join(filter(None, map(source, dict.fromkeys(values)))) or fallback


def company(c, data, visible):
    cid = c["id"]
    facts = sorted((o for o in data["observations"] if o["company"] == cid),
                   key=lambda o: o["disclosed_at"], reverse=True)
    parts = [f'<details id="c-{escape(cid)}"><summary><b>{display(c["name"])}</b>'
             f'<span>{display(c.get("statusLabel", "暂无动态"))}</span><span>{display(c.get("indicator", "数据不足"))}</span></summary><aside>']
    for metric in c.get("metrics", []):
        o = next((x for x in facts if x["metric"] == metric), None)
        value = f'{o["value"]}{escape(o["unit"])} · {escape(o["period"])} {source(o["source"])}' if o else "数据不足"
        parts.append(f'<div>{escape(metric)}　{value}</div>')
    parts.append(f'</aside><p><em>关注条件</em>　{display(c.get("indicator", "数据不足"))}</p>'
                 f'<p><em>假设失效条件</em>　{display(c.get("redline") or "数据不足")}</p>'
                 f'<p><em>公司底色</em>　{display(c.get("business", "数据不足"))}</p>{links(c, "")}')
    history = [(u["date"], "指标/公告", display(u.get("title", "") + u.get("detail", u.get("text", ""))))
               for u in c.get("updates", [])]
    for o in facts:
        note = " · 定性评价，未独立核验：" + display(o["comment"]) if "comment" in o else ""
        stage = "阶段" if o["stage"] == "interim" else "最终"
        history.append((o["disclosed_at"], "指标/公告", f'{stage} · {display(o["metric"])} {o["value"]}{display(o["unit"])}'
                        f'（{display(o["period"])}）{note} {source(o["source"])}'))
    for row in reversed(data["research"]):
        if cid in row.get("companies", []):
            label = "二手口述" if oral(row) else "研报"
            history.append((row["date"], label, display(row["title"]) + " " + links(row)))
    parts.append("<h3>近期节点</h3>" if history else "<small>暂无历史节点</small>")
    for stamp, label, body in sorted(history, key=lambda item: item[0], reverse=True)[:5]:
        parts.append(f'<p><small>{escape(stamp)} · {label}</small>{body}</p>')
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
    return "".join(parts) + "</details>"


def card(row, names, ai):
    title = row["title"]
    if ai:
        category = row.get("category") or ("内容选题" if re.search("小红书|选题|视频", title)
                                            else "商业模式" if re.search("商业|生意|SaaS|变现", title) else "系统优化")
        body = display(row.get("summary") or row["solution"])
    else:
        category = row.get("tag", "研究")
        if oral(row):
            category += " · 二手口述"
        body = ""
        for label, key, old in (("新增事实", "fact", "summary"), ("研究意义", "meaning", "science"),
                                ("验证条件", "condition", "logic")):
            content = row.get(key) or row.get(old)
            if content:
                body += f'<p><em>{label if key in row else "历史观点" if key == "fact" else label}</em>　{display(content)}</p>'
        related = set(row.get("companies", []))
        for cid, name in names.items():
            if name.split("（")[0] in str(row):
                related.add(cid)
        for term, cid in (("恒生科技", "wl-hstech"), ("机器人", "wl-robotics"), ("国产算力", "wl-hk-gpu")):
            if term in category:
                related.add(cid)
        for cid in sorted(related & names.keys()):
            body += f'<a href="#c-{escape(cid)}">{display(names[cid])} ↓</a>'
    fallback = "原创选题" if ai and category == "内容选题" else "来源未知"
    return (f'<article id="r-{escape(row["id"])}"><small>{escape(row["date"])} · {display(category)}</small>'
            f'<h3>{display(title)}</h3>{body}<div>{links(row, fallback)}</div></article>')


def bounded(raw):
    require(len(raw) <= 500_000, "page exceeds 500 KB")
    if len(raw) > 350_000:
        print("::warning::page exceeds 350 KB", file=sys.stderr)
    return raw


def render(data, generated=None):
    meta = data["meta"]
    generated = generated or meta["as_of"] or now()
    today = date.fromisoformat(generated[:10])
    companies = [c for c in data["companies"] if c.get("active", True)]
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
            changes += (f'<details><summary>{display(row["title"])}</summary>'
                        f'{card(row, names, is_ai)}</details>')
            continue
        prefix, title = targets[key]
        changes += f'<div><a href="#{prefix}{escape(key)}">{display(title)}</a></div>'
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
        pool_count=len(companies), companies="".join(company(c, data, visible) for c in companies))
    return bounded(page.encode()), visible


if __name__ == "__main__":
    raw, _ = render(load())
    (ROOT / "dist").mkdir(exist_ok=True)
    (ROOT / "dist/index.html").write_bytes(raw)
    print(len(raw), "bytes")
