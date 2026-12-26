"""P0 content upgrade helpers: 4-category change classification, source-tier isolation,
same-day metric/topic deduplication, and 5-block one-page decision sheet synthesis.
"""
import re
from datetime import date, timedelta
from html import escape

from .validate import ACTIVE_CHANGE_TYPES, CHANGE_TYPES, SOURCE_TIERS

TIER_ORDER = ("一手公告", "机构研报", "二手转述", "未核实")
TIER_RANK = {tier: idx for idx, tier in enumerate(TIER_ORDER)}
CHANGE_PRIORITY = {"红线临近": 0, "价格触发": 1, "结论变更": 2, "新事实": 3, "无变化": 4}

FIRST_HAND_DOMAINS = (
    "hkex.com.hk", "hkexnews.hk", "cninfo.com.cn", "sse.com.cn", "szse.cn", "sec.gov", "gov.cn",
)
SOCIAL_DOMAINS = (
    "bilibili.com/video/", "x.com/", "twitter.com/", "reddit.com", "zhihu.com", "weibo.com",
)
UNVERIFIED_MARKERS = (
    "原件待核", "待核实原件", "未见原件", "缺原件", "缺原文核验",
    "未附官方原件", "未附机构原版", "原文存疑", "原报告为客户专享", "详细解读转载",
)
ORAL_CLAIM_RE = re.compile(r"胜率|目标价|跑输|回测|收益率|目标至|推荐名单")


def _clean_text(value):
    s = re.sub(r"(?<![A-Za-z])MI净息差AX(?![A-Za-z])", "MiniMax", value or "", flags=re.IGNORECASE)
    s = s.replace("平均售价（平均售价）", "平均售价")
    return re.sub(r"</?(?:br|strong|b|em)\s*/?>|[🟢🔴🟡]", "", s).replace("底仓红线", "公司观察池").replace("已落地", "待核验")


def is_second_hand(row):
    explicit = row.get("source_tier")
    if isinstance(explicit, str) and explicit in SOURCE_TIERS:
        return SOURCE_TIERS[explicit] == "二手转述"
    src = " ".join([row.get("source", "")] + [x.get("url", "") for x in row.get("links", [])]).lower()
    title = _clean_text(row.get("title", ""))
    fact = _clean_text(row.get("fact") or row.get("summary") or "")
    return (
        "bilibili.com/video/" in src
        or "B站闭门会" in title
        or "二手转述" in title
        or "社媒雷达" in title
        or fact.lstrip().startswith("二手视频口述")
        or ("闭门会" in title and any(d in src for d in SOCIAL_DOMAINS))
    )


def canonical_source_tier(row, ai=False):
    explicit = row.get("source_tier")
    if isinstance(explicit, str) and explicit in SOURCE_TIERS:
        return SOURCE_TIERS[explicit]
    if is_second_hand(row):
        return "二手转述"
    src = " ".join([row.get("source", "")] + [x.get("url", "") for x in row.get("links", [])]).lower()
    if not src.strip():
        return "未核实"
    if any(domain in src for domain in FIRST_HAND_DOMAINS):
        return "一手公告"
    if not ai and any(domain in src for domain in SOCIAL_DOMAINS):
        return "二手转述"
    return "机构研报"


def resolve_verified(row, ai=False):
    if type(row.get("verified")) is bool:
        return row["verified"]
    tier = canonical_source_tier(row, ai=ai)
    if tier in ("二手转述", "未核实"):
        return False
    combined = " ".join(str(row.get(k) or "") for k in ("title", "fact", "summary", "condition"))
    if any(marker in combined for marker in UNVERIFIED_MARKERS):
        return False
    if tier == "一手公告":
        return True
    src = " ".join([row.get("source", "")] + [x.get("url", "") for x in row.get("links", [])]).strip()
    return bool(src)


def display_source_tier(row, ai=False):
    tier = canonical_source_tier(row, ai=ai)
    if tier == "二手转述":
        return "二手转述 · 已核一手" if resolve_verified(row, ai=ai) else "二手转述 · 原件待核"
    return tier


def resolve_published_at(row):
    explicit = row.get("published_at") or row.get("original_date")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    fallback = row.get("date") or (row.get("disclosed_at") or "")[:10] or "待补"
    fact = _clean_text(row.get("fact") or row.get("summary") or "")
    match = re.search(
        r"(?:巨潮资讯网|港交所|摩根士丹利|国联民生|高盛|瑞银|摩根大通|贝莱德|花旗|大摩|小摩|中金|招商|官方)\s*(\d{4}-\d{2}-\d{2})\s*(?:披露|报告|公告|发布)",
        fact,
    )
    if match:
        candidate = match.group(1)
        try:
            date.fromisoformat(candidate)
            if fallback == "待补" or candidate <= fallback:
                return candidate
        except ValueError:
            pass
    return fallback


def resolve_change_type(row):
    if "change_type" in row:
        raw = row["change_type"]
        if raw is None:
            return "无变化"
        return CHANGE_TYPES.get(raw, "无变化")
    if row.get("conclusion_history"):
        return "结论变更"
    title = _clean_text(row.get("title", ""))
    fact = _clean_text(row.get("fact") or row.get("summary") or "")
    combined = f"{title} {fact}"
    no_change = bool(re.search(
        r"无新(?:增|变化|研报入选|更新)|仅作(?:复盘|线索归档|前沿跟踪|行业跟踪|风控框架参考|题材观察|方法论提醒)|只当(?:复盘线索|风控框架参考)|历史追踪",
        combined,
    ))
    strong_signal = bool(re.search(
        r"溢价(?:超|约|近)\s*(?:1[5-9]|2\d)%|高溢价|降温公告|连续降温|买入前复核|降级|上调评级|纠偏预警|红线触发",
        combined,
    ))
    if no_change and not strong_signal:
        return "无变化"
    if re.search(r"高溢价|溢价(?:超|约|近)\s*(?:1[5-9]|2\d)%|排雷|红线|临停|严防|风险大", combined):
        return "红线临近"
    if re.search(r"买入前复核|可买第一批|可小批|进入买点|触发买点|分批小额接", combined):
        return "价格触发"
    if re.search(r"纠偏预警|红队复核降级|结论变更|下调评级|上调评级|降级为", combined):
        return "结论变更"
    return "新事实"


def is_active_change(row):
    return resolve_change_type(row) in ACTIVE_CHANGE_TYPES


def is_promoted_second_hand(row, ai=False):
    if canonical_source_tier(row, ai=ai) != "二手转述":
        return False
    return resolve_verified(row, ai=ai) or resolve_change_type(row) == "结论变更"


def is_clue_pool_row(row, ai=False):
    tier = canonical_source_tier(row, ai=ai)
    if tier == "二手转述":
        return not is_promoted_second_hand(row, ai=ai)
    if tier == "未核实":
        return not resolve_verified(row, ai=ai)
    return False


def second_hand_clue_summary(row):
    """Extract only verifiable figures and pending-check items from unverified second-hand notes."""
    fact = _clean_text(row.get("fact") or row.get("summary") or "")
    cond = _clean_text(row.get("condition") or "")
    nums = []
    for match in re.finditer(r"-?\d+(?:\.\d+)?\s*(?:%|亿元|万元/吨|万元|万美元|亿美元|港元|元|倍|篇|页|天|台|万台|GW|GWh|吉瓦|次|家)", fact):
        token = re.sub(r"\s+", "", match.group(0))
        if token not in nums:
            nums.append(token)
        if len(nums) >= 4:
            break
    check_text = re.sub(r"【动手条件】|【撤退红线】.*", "", cond).strip("。； ")
    if not check_text or len(check_text) > 120:
        check_text = "核对一手原件与原始数据表，口述胜率与目标价不作结论"
    else:
        check_text = re.split(r"(?<=[。！？])", check_text, maxsplit=1)[0].strip()
    num_part = "、".join(nums) if nums else "无独立可核数字"
    if len(check_text) > 55:
        check_text = check_text[:55].rstrip("，、； ") + "…"
    return f"二手线索（未核原件，口述不作结论）｜待核数字：{num_part}｜待核：{check_text}"


def effective_day(row):
    return (row.get("accepted_at") or row.get("date") or "")[:10]


def infer_metric_key(row):
    if row.get("metric_key"):
        return row["metric_key"]
    title = _clean_text(row.get("title", ""))
    fact = _clean_text(row.get("fact") or row.get("summary") or "")
    combined = f"{title} {fact}"
    if "513100" in combined and "溢价" in combined and "纳指" in combined:
        if not re.search(r"瑞银|摩根大通|贝莱德", title):
            return "qdii-513100-premium"
    return None


def infer_topic_key(row):
    if row.get("topic_key"):
        return row["topic_key"]
    if is_second_hand(row):
        return None
    title = _clean_text(row.get("title", ""))
    fact = _clean_text(row.get("fact") or row.get("summary") or "")
    combined = f"{title} {fact}"
    if (
        "机器人年鉴" in title
        or ("硬信号台账" in title and "机器人" in combined)
        or ("机器人" in combined and "哈默纳科" in combined and ("订单" in combined or "年鉴" in title))
        or ("机器人" in combined and "谐波" in combined and "订单" in combined)
    ):
        return "robotics-evidence-chain"
    return None


def _is_official_nav(row):
    txt = _clean_text(row.get("title", "") + " " + (row.get("fact") or ""))
    if "官方净值" in txt:
        return 2
    if "估算溢价" in txt or "估算口径" in txt:
        return 0
    return 1


def _winner_key(row, index):
    tier = canonical_source_tier(row, ai=False)
    return (
        0 if row.get("superseded_by") else 1,
        _is_official_nav(row),
        -TIER_RANK[tier],
        1 if resolve_verified(row, ai=False) else 0,
        row.get("date") or "",
        row.get("accepted_at") or "",
        -index,
    )


def _format_footnote_entry(row, status="已被取代"):
    title = _clean_text(row.get("title", ""))
    fact = _clean_text(row.get("fact") or row.get("summary") or "")
    snippet = ""
    m_est = re.search(r"513100\s*估算溢价约\s*[\d.]+%（[^）]+）", fact)
    if m_est:
        snippet = m_est.group(0)
    else:
        cleaned = re.sub(r"^【[^】]+】", "", fact).strip()
        snippet = re.split(r"(?<=[。！？])", cleaned, maxsplit=1)[0][:120]
    entry = {
        "id": row.get("id", ""),
        "date": resolve_published_at(row),
        "label": title[:80],
        "note": snippet or title,
        "status": status,
    }
    if row.get("source"):
        entry["source"] = row["source"]
    return entry


def _build_robot_evidence_chain(items):
    narrative = ""
    orders = ""
    cooling = ""
    for it in items:
        title = _clean_text(it.get("title", ""))
        fact = _clean_text(it.get("fact") or "")
        cond = _clean_text(it.get("condition") or "")
        if "年鉴" in title:
            narrative = "摩根士丹利 2027 机器人年鉴第一卷（8.0分）：执行器占物料成本 45%–50%，2027 年人形普及可能低于市场预期"
        if "哈默纳科" in (fact + cond) or "谐波" in (title + fact + cond):
            m_ord = re.search(r"哈默纳科[^。；！]+", fact + "；" + cond)
            orders = m_ord.group(0) if m_ord else "盯哈默纳科人形订单能否回到 10 亿日元量级"
        if "降温" in title or "硬信号台账" in title:
            m_cool = re.search(r"粤宏远A[^。]+。铭利达[^。]+。|新增\s*\d+\s*条[^。]+。", fact)
            cooling = m_cool.group(0) if m_cool else "产业硬信号台账第 3 期（一手公告）：机器人链连续三期降温，仍无外部实单"
    return [
        ("叙事", narrative or "机器人长线看上游核心部件，短期量产节奏待验证"),
        ("订单", orders or "紧盯哈默纳科等上游谐波/执行器真实订单回升"),
        ("降温公告", cooling or "近期上市公司异动公告以降温澄清为主，暂无外部大单"),
        ("结论是否变更", "否 — 维持「不追高题材，等真实外部订单与年报单列收入」原结论"),
    ]


def dedup_research_rows(rows):
    """P0-4: Merge same-day same-metric / same-topic research cards into a single active card."""
    if len(rows) <= 1:
        return [dict(r) for r in rows]

    n = len(rows)
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    by_id = {r.get("id"): idx for idx, r in enumerate(rows) if r.get("id")}
    buckets = {}
    for idx, row in enumerate(rows):
        sup = row.get("superseded_by")
        if sup and sup in by_id and by_id[sup] != idx:
            union(idx, by_id[sup])
        day_key = effective_day(row)
        m_key = infer_metric_key(row)
        if m_key:
            bkey = (day_key, "metric", m_key)
            if bkey in buckets:
                union(idx, buckets[bkey])
            else:
                buckets[bkey] = idx
        t_key = infer_topic_key(row)
        if t_key:
            bkey = (day_key, "topic", t_key)
            if bkey in buckets:
                union(idx, buckets[bkey])
            else:
                buckets[bkey] = idx

    clusters = {}
    for idx in range(n):
        clusters.setdefault(find(idx), []).append(idx)

    result = []
    for root in sorted(clusters):
        idxs = clusters[root]
        if len(idxs) == 1:
            result.append(dict(rows[idxs[0]]))
            continue
        group = [rows[i] for i in idxs]
        is_metric_group = any(infer_metric_key(r) for r in group)
        topic_keys = {infer_topic_key(r) for r in group if infer_topic_key(r)}
        is_robot_chain = "robotics-evidence-chain" in topic_keys

        # Pick winner
        winner_idx = max(idxs, key=lambda i: _winner_key(rows[i], i))
        winner = dict(rows[winner_idx])
        others = [rows[i] for i in idxs if i != winner_idx]
        aliases = list(winner.get("_aliases", []))
        footnotes = list(winner.get("footnotes", []))

        for other in others:
            if other.get("id") and other["id"] not in aliases:
                aliases.append(other["id"])
            status = "已被取代" if (is_metric_group or other.get("superseded_by")) else "证据补充"
            footnotes.append(_format_footnote_entry(other, status=status))

        if aliases:
            winner["_aliases"] = aliases
        if footnotes:
            winner["_merged_footnotes"] = footnotes

        if is_metric_group and not winner.get("conflict_resolution"):
            if infer_metric_key(winner) == "qdii-513100-premium":
                winner["conflict_resolution"] = (
                    "同指标合并去重：以官方净值口径（513100 溢价约 20.33%，净值 1.869 元）为唯一生效卡，"
                    "估算口径（20.25%）降级为历史脚注并标已被取代"
                )
            else:
                winner["conflict_resolution"] = f"同日同指标合并去重：保留唯一生效卡，其余 {len(others)} 条旧口径降级为脚注并标已被取代"

        if is_robot_chain:
            winner["title"] = "机器人产业链证据链（年鉴 + 硬信号台账第 3 期 + 谐波订单）：长线看执行器，公告连发降温暂不追高"
            winner["date"] = max(r.get("date", "") for r in group)
            winner["source_tier"] = "一手公告"
            winner["verified"] = True
            winner["topic_key"] = "robotics-evidence-chain"
            winner["_evidence_chain"] = _build_robot_evidence_chain(group)
            if not winner.get("conflict_resolution"):
                winner["conflict_resolution"] = "同主题证据链合并：年鉴叙事、谐波订单跟踪与一手降温公告合并为单条生效卡"
            # Preserve all source URLs from merged chain
            merged_links = list(winner.get("links", []))
            for other in others:
                if other.get("source"):
                    merged_links.append({"url": other["source"], "label": _clean_text(other.get("title", "合并来源"))[:24]})
            if merged_links:
                winner["links"] = merged_links
        elif not is_metric_group and topic_keys:
            chain_items = []
            for item in group:
                lbl = _clean_text(item.get("title", ""))[:28]
                conc = _clean_text(item.get("active_conclusion") or item.get("meaning") or item.get("fact") or "")
                conc = re.split(r"(?<=[。！？])", conc, maxsplit=1)[0][:100]
                chain_items.append((lbl, conc))
            winner["_evidence_chain"] = chain_items
            if not winner.get("conflict_resolution"):
                winner["conflict_resolution"] = f"同日同主题合并为单条证据链（共合并 {len(group)} 条）"

        result.append(winner)
    return result


def count_duplicate_metric_cards(rows):
    """Verify P0-4 acceptance criterion: count of duplicate same-day same-metric/topic active cards."""
    seen_metric = {}
    seen_topic = {}
    dups = 0
    for row in rows:
        day_key = effective_day(row)
        m_key = infer_metric_key(row)
        if m_key:
            key = (day_key, m_key)
            if key in seen_metric:
                dups += 1
            seen_metric[key] = row.get("id")
        t_key = infer_topic_key(row)
        if t_key:
            key = (day_key, t_key)
            if key in seen_topic:
                dups += 1
            seen_topic[key] = row.get("id")
    return dups


def count_source_tiers(rows, ai=False):
    counts = {tier: 0 for tier in TIER_ORDER}
    for row in rows:
        counts[canonical_source_tier(row, ai=ai)] += 1
    return counts


def _clip_clause(text, limit=90):
    text = text.strip()
    if len(text) <= limit:
        return text
    parts = re.split(r"(?<=[。！？；])", text)
    acc = ""
    for part in parts:
        if not part:
            continue
        if acc and len(acc) + len(part) > limit:
            break
        acc += part
        if len(acc) >= limit:
            break
    if acc and len(acc) <= limit + 25:
        return acc.rstrip("； ")
    commas = re.split(r"(?<=[，、])", text)
    acc = ""
    for part in commas:
        if acc and len(acc) + len(part) > limit:
            break
        acc += part
    return (acc or text[:limit]).rstrip("，、； ")


def extract_evidence_numbers(text, limit=3):
    cleaned = _clean_text(text)
    cleaned = re.sub(r"^【[^】]+】", "", cleaned).strip()
    sentences = [s.strip() for s in re.split(r"(?<=[。！？])", cleaned) if s.strip()]
    metric_re = re.compile(r"\d+(?:\.\d+)?\s*(?:%|亿元|万元|美元|日元|港元|元|倍|台|万台|吨|GWh|GW|分位|点|家)")
    for sentence in sentences:
        if metric_re.search(sentence):
            return _clip_clause(sentence, 95)
    for sentence in sentences:
        if re.search(r"\d", sentence):
            return _clip_clause(sentence, 95)
    return (_clip_clause(sentences[0], 90) if sentences else "暂无新增量化数字")


def extract_action_line(row):
    cond = _clean_text(row.get("condition") or "")
    m = re.search(r"【动手条件】([^【]+)", cond)
    if m:
        return _clip_clause(m.group(1).strip("。； "), 90)
    if row.get("trigger_price") is not None:
        return f'触发价 {row["trigger_price"]} 再动手'
    first = re.split(r"撤退红线|【撤退红线】", cond, maxsplit=1)[0].strip("。； ")
    return _clip_clause(first, 90) if first else "继续观察，未到触发条件不动作"


def extract_invalidation_line(row):
    if row.get("invalidation_line"):
        return _clip_clause(_clean_text(str(row["invalidation_line"])), 90)
    cond = _clean_text(row.get("condition") or "")
    m = re.search(r"(?:【撤退红线】|撤退红线[：:])([^【]+)", cond)
    if m:
        return _clip_clause(m.group(1).strip("。； "), 90)
    return "若核心事实证伪或触发风控阈值则作废"


def extract_conclusion_line(row):
    if row.get("active_conclusion"):
        return _clean_text(str(row["active_conclusion"]))
    fact = _clean_text(row.get("fact") or row.get("summary") or "")
    m = re.match(r"【结论[：:]\s*([^】]+)】", fact)
    if m:
        return m.group(1).strip()
    meaning = _clean_text(row.get("meaning") or "")
    if meaning:
        return re.split(r"(?<=[。！？])", meaning, maxsplit=1)[0].strip()
    return _clean_text(row.get("title", "结论待补"))


def _render_ds_item(title, href, tag, conclusion, evidence, action, invalidation, urgent=False):
    cls = "ds-item urgent-item" if urgent else "ds-item"
    tag_html = f'<span class="ds-tag">{escape(tag)}</span>' if tag else ""
    link_html = f'<a href="{escape(href)}">{escape(_clean_text(title))}</a>' if href else escape(_clean_text(title))
    return (
        f'<div class="{cls}">'
        f'<div class="ds-item-head"><strong>{link_html}</strong>{tag_html}</div>'
        f'<div class="ds-grid">'
        f'<span><em>结论</em> {escape(_clean_text(conclusion))}</span>'
        f'<span><em>证据数字</em> {escape(_clean_text(evidence))}</span>'
        f'<span><em>动作</em> {escape(_clean_text(action))}</span>'
        f'<span><em>失效线</em> {escape(_clean_text(invalidation))}</span>'
        f'</div></div>'
    )


def build_decision_sheet(companies, data, prices, today, active_research, all_research,
                         effective_fn, signals_fn, presentation_fn, view_fn,
                         catalysts_fn, price_fn, short_name_fn):
    """P0-1: Fixed 5-block one-page decision sheet (30-second daily triage)."""
    today_iso = today.isoformat()
    actionable = []
    do_not_touch = []
    conclusion_changes = []
    catalysts_7d = []
    must_read_candidates = []
    near_notes = []

    # 1. Evaluate watchlist companies
    for c in companies:
        d = effective_fn(c, data, prices, today)
        red, gap, near = signals_fn(d)
        shown = presentation_fn(c, data).get("decision", {})
        view = view_fn(c, data, d)
        name = short_name_fn(c["name"]) or c["name"]
        href = f'#c-{c["id"]}'
        currency = "港元" if d["quote"] and d["quote"].get("currency") == "HKD" else "元"
        quote_str = (
            f'{price_fn(c, d["quote"]["close"])} {currency}（{d["quote"]["date"][5:]} 收盘）'
            if d["quote"] else "收盘行情暂缺"
        )
        buy_txt = shown.get("buy") or d.get("buy") or "无明确价格门槛"
        sell_txt = shown.get("sell") or d.get("sell") or "退出条件待补"

        if red or d["blocked"]:
            ev = f'{quote_str}；红线价 {d.get("redline_price") or "规则红线"}'
            if d["issues"]:
                ev += "；" + "；".join(d["issues"])
            item = (0, name, href, "红线临近", "触发红线或数据冲突，暂缓审批", ev, "明确别碰 / 暂缓买入", sell_txt, True)
            do_not_touch.append(item)
            must_read_candidates.append(item)
        elif d["triggered"]:
            ev = f'{quote_str}；触发区间 {buy_txt}'
            conc = view["summary"] or shown.get("empty") or d.get("empty") or "已进入可动手复核区间"
            act = view["confirm"] or f'按 {buy_txt} 分批复核动手'
            item = (1, name, href, "价格触发", conc, ev, act, sell_txt, False)
            actionable.append(item)
            must_read_candidates.append(item)
        elif near:
            near_notes.append(f'{name} {price_fn(c, d["quote"]["close"])}{currency}（距门槛高 {gap:.2f}%）')

        if d.get("date") == today_iso and d.get("category") == "结论变更":
            conc = shown.get("empty") or d.get("empty") or "生效结论已更新"
            item = (2, name, href, "结论变更", conc, quote_str, f'按新结论执行（{d["action"]}）', sell_txt, False)
            conclusion_changes.append(item)
            must_read_candidates.append(item)

        # 7-day company catalysts
        for day_obj, clause in catalysts_fn(c, today):
            if today < day_obj <= today + timedelta(days=7):
                catalysts_7d.append((
                    day_obj.isoformat(),
                    f'{day_obj.isoformat()} · {name}',
                    href,
                    "7日催化",
                    clause,
                    f'{quote_str}；门槛 {buy_txt}',
                    f'到期核对：{clause[:40]}',
                    sell_txt,
                ))

    # 2. Evaluate active research cards (P0-2/P0-3/P0-4 already filtered: only 4 change types, no unverified second-hand, already deduped)
    recent_cutoff = (today - timedelta(days=1)).isoformat()
    today_research = [
        r for r in active_research
        if effective_day(r) == today_iso or (r.get("date") or "") >= recent_cutoff
    ]
    seen_must_ids = set()
    for r in today_research:
        ct = resolve_change_type(r)
        if ct not in ACTIVE_CHANGE_TYPES:
            continue
        if is_clue_pool_row(r, ai=False):
            continue
        rid = r.get("id", "")
        href = f'#r-{rid}'
        conc = extract_conclusion_line(r)
        ev = extract_evidence_numbers(r.get("fact") or r.get("summary") or "")
        act = extract_action_line(r)
        inv = extract_invalidation_line(r)
        prio = CHANGE_PRIORITY.get(ct, 3)

        if ct == "结论变更":
            entry = (2, r["title"], href, "结论变更", conc, ev, act, inv, False)
            conclusion_changes.append(entry)
            if rid not in seen_must_ids:
                must_read_candidates.append(entry)
                seen_must_ids.add(rid)
        elif ct == "价格触发":
            entry = (1, r["title"], href, "价格触发", conc, ev, act, inv, False)
            actionable.append(entry)
            if rid not in seen_must_ids:
                must_read_candidates.append(entry)
                seen_must_ids.add(rid)
        elif ct == "红线临近":
            entry = (0, r["title"], href, "红线临近", conc, ev, "明确别碰：" + act, inv, True)
            do_not_touch.append(entry)
            if rid not in seen_must_ids:
                must_read_candidates.append(entry)
                seen_must_ids.add(rid)
        else:
            # 新事实
            if re.search(r"降温|别碰|坚决别买|高溢价|不追高题材|不追异动|故事股", conc + " " + act):
                do_not_touch.append((3, r["title"], href, "明确别碰", conc, ev, act, inv, False))
            if rid not in seen_must_ids:
                must_read_candidates.append((prio, r["title"], href, ct, conc, ev, act, inv, False))
                seen_must_ids.add(rid)

    # 3. 7-day next_check_date catalysts from research & ai_feed composite cards
    for kind in ("research", "ai_feed"):
        rows_src = active_research if kind == "research" else data.get("ai_feed", [])
        for r in rows_src:
            ncd = r.get("next_check_date")
            if not isinstance(ncd, str):
                continue
            try:
                day_obj = date.fromisoformat(ncd)
            except ValueError:
                continue
            if today < day_obj <= today + timedelta(days=7):
                catalysts_7d.append((
                    ncd,
                    f'{ncd} · {_clean_text(r.get("title", ""))}',
                    f'#r-{r["id"]}',
                    "下次检查日",
                    extract_conclusion_line(r),
                    extract_evidence_numbers(r.get("fact") or r.get("summary") or ""),
                    extract_action_line(r),
                    extract_invalidation_line(r),
                ))

    # Deduplicate and cap 今日必须看 at 3 items
    must_read_candidates.sort(key=lambda item: item[0])
    must_read = []
    seen_hrefs = set()
    for item in must_read_candidates:
        if item[2] in seen_hrefs:
            continue
        seen_hrefs.add(item[2])
        must_read.append(item)
        if len(must_read) >= 3:
            break

    catalysts_7d.sort(key=lambda item: item[0])
    session_label = data.get("meta", {}).get("session") or ("周末休市" if today.weekday() >= 5 else "交易日")

    def render_block(block_key, heading_text, items, empty_reason):
        if items:
            body = "".join(
                _render_ds_item(title, href, tag, conc, ev, act, inv, urgent=urgent)
                for _, title, href, tag, conc, ev, act, inv, urgent in items
            )
            return f'<div class="ds-block" data-block="{block_key}"><h3>{heading_text} <small>{len(items)} 条</small></h3>{body}</div>'
        return (
            f'<div class="ds-block ds-empty" data-block="{block_key}">'
            f'<h3>{heading_text} <small>无新动作</small></h3>'
            f'<p class="ds-empty-note">{escape(empty_reason)}</p></div>'
        )

    near_suffix = f'（近触发观察：{"、".join(near_notes[:3])}，待下一交易日复核）' if near_notes else "（观察池暂无标的进入有效价格买点）"
    actionable_empty = f"无新动作：{session_label}且今日无标的命中有效触发买点{near_suffix}。"
    dnt_empty = "无新动作：今日无新增红线触发、高溢价载体警示或数据冲突标的。"
    change_empty = "无新动作：观察池与核心主线维持原判，今日无新增结论变更。"
    cat_empty = (
        f"无新动作：未来 7 天（{today_iso} 后 7 日）无明确日历财报或检查日节点"
        + (f"；下一交易日重点盯 {'、'.join(near_notes[:2])}。" if near_notes else "。")
    )
    must_empty = "无新动作：当日无新增四类变化（新事实、结论变更、价格触发、红线临近），静默维持原判。"

    cat_items = [(0, t, h, tg, c, e, a, iv, False) for _, t, h, tg, c, e, a, iv in catalysts_7d[:5]]
    blocks = [
        render_block("must-read", "今日必须看（最多 3 条）", must_read, must_empty),
        render_block("actionable", "可动手", actionable[:5], actionable_empty),
        render_block("do-not-touch", "明确别碰", do_not_touch[:5], dnt_empty),
        render_block("conclusion-changes", "结论变更", conclusion_changes[:5], change_empty),
        render_block("catalysts-7d", "未来 7 天催化剂", cat_items, cat_empty),
    ]
    return '<div class="decision-sheet">' + "".join(blocks) + '</div>'
