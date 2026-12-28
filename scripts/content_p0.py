"""P0 content upgrade helpers: correctness-first 5-tier verification admission,
three-gate early signal zone, anti-whitewashing evidence chain merge, dynamic
same-day metric deduplication, and 5-block one-page decision sheet synthesis.
"""
import re
from datetime import date, timedelta
from html import escape
from urllib.parse import urlsplit

from .validate import (
    ACTIVE_CHANGE_TYPES,
    CHANGE_TYPES,
    EARLY_SIGNAL_ACTIONS,
    SOURCE_TIERS,
    VERIFICATION_STATUSES,
    url as validate_url,
)

TIER_ORDER = ("一手公告", "机构研报", "二手转述", "未核实")
TIER_RANK = {tier: idx for idx, tier in enumerate(TIER_ORDER)}
VERIFICATION_ORDER = ("已证实", "部分证实", "待验证", "不可验证", "已证伪", "未证实")
VERIFICATION_RANK = {status: idx for idx, status in enumerate(VERIFICATION_ORDER)}
CHANGE_PRIORITY = {"红线临近": 0, "价格触发": 1, "结论变更": 2, "新事实": 3, "无变化": 4}

FIRST_HAND_DOMAINS = (
    "hkex.com.hk",
    "hkexnews.hk",
    "cninfo.com.cn",
    "sse.com.cn",
    "szse.cn",
    "sec.gov",
    "gov.cn",
    "federalreserve.gov",
    "stats.gov.cn",
    "pbc.gov.cn",
    "csrc.gov.cn",
)
INSTITUTIONAL_DOMAINS = (
    "goldmansachs.com",
    "morganstanley.com",
    "jpmorgan.com",
    "jpmorganchase.com",
    "ubs.com",
    "blackrock.com",
    "citigroup.com",
    "citivelocity.com",
    "bankofamerica.com",
    "barclays.com",
    "hsbc.com",
    "cicc.com",
    "citics.com",
    "gtja.com",
    "htsc.com.cn",
    "cmschina.com",
    "guosen.com.cn",
    "spglobal.com",
    "moodys.com",
    "fitchratings.com",
)
SOCIAL_OR_REPOST_DOMAINS = (
    "bilibili.com",
    "x.com",
    "twitter.com",
    "reddit.com",
    "zhihu.com",
    "weibo.com",
    "youtube.com",
    "youtu.be",
    "mp.weixin.qq.com",
    "xueqiu.com",
    "unhidea.com",
    "starlumi.cn",
    "substack.com",
    "medium.com",
)
UNVERIFIED_MARKERS = (
    "原件待核",
    "待核实原件",
    "未见原件",
    "缺原件",
    "缺原文核验",
    "未附官方原件",
    "未附机构原版",
    "原文存疑",
    "原报告为客户专享",
    "详细解读转载",
)


def _clean_text(value):
    s = re.sub(r"(?<![A-Za-z])MI净息差AX(?![A-Za-z])", "MiniMax", value or "", flags=re.IGNORECASE)
    s = s.replace("平均售价（平均售价）", "平均售价")
    return re.sub(r"</?(?:br|strong|b|em)\s*/?>|[🟢🔴🟡]", "", s).replace("底仓红线", "公司观察池").replace("已落地", "待核验")


def _extract_hosts(row):
    urls = []
    if isinstance(row.get("source"), str) and row["source"].strip():
        urls.append(row["source"].strip())
    for item in row.get("links", []) or []:
        if isinstance(item, dict) and isinstance(item.get("url"), str) and item["url"].strip():
            urls.append(item["url"].strip())
    hosts = []
    for raw in urls:
        try:
            host = (urlsplit(raw).hostname or "").lower()
        except ValueError:
            host = ""
        if host:
            hosts.append(host)
    return hosts


def _host_matches(hosts, domains):
    for host in hosts:
        for domain in domains:
            if host == domain or host.endswith("." + domain):
                return True
    return False


def is_second_hand(row):
    explicit = row.get("source_tier")
    if isinstance(explicit, str) and explicit in SOURCE_TIERS:
        return SOURCE_TIERS[explicit] == "二手转述"
    hosts = _extract_hosts(row)
    title = _clean_text(row.get("title", ""))
    fact = _clean_text(row.get("fact") or row.get("summary") or "")
    return (
        _host_matches(hosts, SOCIAL_OR_REPOST_DOMAINS)
        or "B站闭门会" in title
        or "二手转述" in title
        or "社媒雷达" in title
        or "详细解读转载" in (title + " " + fact)
        or fact.lstrip().startswith("二手视频口述")
    )


def canonical_source_tier(row, ai=False):
    """Classify source tier strictly; unknown domains & repost sites NEVER default to 机构研报."""
    explicit = row.get("source_tier")
    if isinstance(explicit, str) and explicit in SOURCE_TIERS:
        return SOURCE_TIERS[explicit]
    hosts = _extract_hosts(row)
    if _host_matches(hosts, FIRST_HAND_DOMAINS) and not is_second_hand(row):
        return "一手公告"
    if is_second_hand(row):
        return "二手转述"
    if _host_matches(hosts, INSTITUTIONAL_DOMAINS):
        return "机构研报"
    # Unknown domains / aggregator sites / missing URLs default to 未核实, never 机构研报.
    return "未核实"


def normalize_text_items(value):
    if isinstance(value, str):
        cleaned = value.strip()
        return [cleaned] if cleaned else []
    if isinstance(value, list):
        return [item.strip() for item in value if isinstance(item, str) and item.strip()]
    return []


def _canonical_url_key(raw_url):
    """Fail-closed canonical URL key for self-citation detection.

    Unifies http/https schemes, lowercases host, strips leading 'www.' and
    default ports (80/443), normalizes path slashes, and drops query & fragment
    so same-host same-path variants (scheme switch, www prefix, ?utm=1 or other
    query parameters) are always treated as self-citations (may over-downgrade,
    never whitewashes).
    """
    if not isinstance(raw_url, str) or not raw_url.strip():
        return ""
    try:
        parts = urlsplit(raw_url.strip())
    except ValueError:
        return raw_url.strip()
    scheme = (parts.scheme or "").lower()
    if scheme in ("http", "https"):
        scheme = "http"
    host = (parts.hostname or "").lower().rstrip(".")
    if host.startswith("www.") and len(host) > 4:
        host = host[4:]
    try:
        port = parts.port
    except ValueError:
        port = None
    if scheme == "http" and port in (80, 443):
        port = None
    netloc = f"{host}:{port}" if port else host
    path = re.sub(r"/{2,}", "/", parts.path or "").rstrip("/") or "/"
    return f"{scheme}://{netloc}{path}" if scheme else f"{netloc}{path}"


def audit_evidence_links(row):
    """Extract independent evidence_links and detect self-citation against card source."""
    raw = row.get("evidence_links")
    if not isinstance(raw, list):
        return [], False
    source_key = _canonical_url_key(row.get("source"))
    result = []
    seen = set()
    self_cited = False
    for idx, item in enumerate(raw):
        if isinstance(item, str):
            candidate, label = item.strip(), f"独立证据 {idx + 1}"
        elif isinstance(item, dict) and isinstance(item.get("url"), str):
            candidate = item["url"].strip()
            label = (item.get("label") or f"独立证据 {idx + 1}").strip()
        else:
            continue
        try:
            normalized = validate_url(candidate)
        except ValueError:
            continue
        norm_key = _canonical_url_key(normalized)
        if source_key and norm_key == source_key:
            self_cited = True
            continue
        if norm_key not in seen:
            seen.add(norm_key)
            result.append({"url": normalized, "label": label})
    return result, self_cited


def normalize_evidence_links(row):
    """Extract strictly explicit independent evidence_links; never allow card source."""
    independent, _ = audit_evidence_links(row)
    return independent


def format_source_accuracy(value):
    """Display-only formatter for source_accuracy. Never participates in admission."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if type(value) in (int, float):
        return f"{value:g}%"
    if isinstance(value, dict):
        rate = value.get("rate")
        rate_str = f"{rate:g}%" if type(rate) in (int, float) else str(rate or "").strip()
        bits = [rate_str] if rate_str else []
        if isinstance(value.get("correct"), int) and isinstance(value.get("total"), int):
            bits.append(f'({value["correct"]}/{value["total"]})')
        if value.get("note"):
            bits.append(str(value["note"]).strip())
        return " ".join(bits)
    return ""


def evaluate_early_signal(row):
    """Three-gate evaluation for transmuted first-hand research (早期信号区).

    Gate 1 (入池四件): source_research_type, core_claim, price_valuation_position,
        and verification_metric + verification_date + falsification_condition.
        Missing any -> demoted directly to clue pool.
    Gate 2 (试仓硬校验): action_tier == '可以小仓试' requires fundamental_floor,
        independent_corroboration, trial_cap, trial_deadline, and trial_falsification_line.
        Missing any -> auto-downgraded to '只观察' with explicit reason.
    Gate 3 (物理隔离): Early signal cards NEVER enter core top 5.
    """
    es = row.get("early_signal")
    if not isinstance(es, dict):
        return None
    source_type = (es.get("source_research_type") or "").strip()
    core_claim = (es.get("core_claim") or "").strip()
    price_pos = (es.get("price_valuation_position") or "").strip()
    raw_corroboration = (es.get("independent_corroboration") or "").strip()
    v_metric = (es.get("verification_metric") or row.get("verification_metric") or "").strip()
    v_date = (es.get("verification_date") or row.get("verification_date") or "").strip()
    falsify_cond = (es.get("falsification_condition") or row.get("falsification_line") or "").strip()
    fundamental_floor = (es.get("fundamental_floor") or "").strip()

    placeholders = {"待补", "待补独立侧证", "无", "暂无"}
    has_corroboration = bool(raw_corroboration and raw_corroboration not in placeholders)
    has_fundamental_floor = bool(fundamental_floor and fundamental_floor not in placeholders)

    missing_gate1 = []
    if not source_type:
        missing_gate1.append("来源与调研类型")
    if not core_claim:
        missing_gate1.append("核心说法")
    if not price_pos:
        missing_gate1.append("价格与估值位置")
    if not v_metric:
        missing_gate1.append("验证指标")
    if not v_date:
        missing_gate1.append("验证日期")
    if not falsify_cond:
        missing_gate1.append("证伪条件")

    raw_action = EARLY_SIGNAL_ACTIONS.get(es.get("action_tier"), "只观察")
    trial_cap = (es.get("trial_cap") or "").strip()
    trial_deadline = (es.get("trial_deadline") or "").strip()
    trial_falsify = (es.get("trial_falsification_line") or "").strip()

    effective_action = raw_action
    trial_downgraded = False
    trial_downgrade_reason = ""
    if raw_action == "可以小仓试":
        missing_trial = []
        if not has_fundamental_floor:
            missing_trial.append("基本面兜底")
        if not has_corroboration:
            missing_trial.append("独立侧证")
        if not trial_cap:
            missing_trial.append("试仓上限")
        if not trial_deadline:
            missing_trial.append("试仓期限")
        if not trial_falsify:
            missing_trial.append("试仓证伪线")
        if missing_trial:
            effective_action = "只观察"
            trial_downgraded = True
            trial_downgrade_reason = f"缺{'、'.join(missing_trial)}，已自动降档为「只观察」"

    accuracy_raw = es.get("source_accuracy") if "source_accuracy" in es else row.get("source_accuracy")
    due_date = trial_deadline or v_date
    return {
        "qualified": len(missing_gate1) == 0,
        "missing_gate1": missing_gate1,
        "source_research_type": source_type,
        "core_claim": core_claim,
        "price_valuation_position": price_pos,
        "independent_corroboration": raw_corroboration or "待补独立侧证",
        "has_independent_corroboration": has_corroboration,
        "verification_metric": v_metric,
        "verification_date": v_date,
        "falsification_condition": falsify_cond,
        "fundamental_floor": fundamental_floor,
        "has_fundamental_floor": has_fundamental_floor,
        "raw_action": raw_action,
        "effective_action": effective_action,
        "trial_cap": trial_cap,
        "trial_deadline": trial_deadline,
        "trial_falsification_line": trial_falsify,
        "trial_downgraded": trial_downgraded,
        "trial_downgrade_reason": trial_downgrade_reason,
        "due_date": due_date,
        "source_accuracy_display": format_source_accuracy(accuracy_raw),
    }


def resolve_verification(row):
    """Correctness-first 5-tier verification evaluation.

    - Missing verification_status -> defaults to 未证实, forbidden from core top 5.
    - 已证实 requires independent evidence_links (none equal to card source) AND verified_items;
      missing or self-cited -> auto-downgrade, forbidden from core top 5.
    - 部分证实 requires independent evidence_links (none equal to card source) AND BOTH
      verified_items and unverified_items; missing or self-cited -> auto-downgrade, forbidden from core top 5.
    - 待验证 requires ALL THREE of verification_metric, verification_date, falsification_line;
      missing any -> demote to clue pool.
    - 不可验证 -> clue pool (folded).
    - 已证伪 -> red-flagged falsification correction with back-link.
    - source_accuracy is display-only and NEVER participates in admission.
    """
    raw = row.get("verification_status")
    raw_status = VERIFICATION_STATUSES.get(raw) if isinstance(raw, str) else None
    ev_links, self_cited_evidence = audit_evidence_links(row)
    v_items = normalize_text_items(row.get("verified_items"))
    u_items = normalize_text_items(row.get("unverified_items"))
    v_metric = (row.get("verification_metric") or "").strip()
    v_date = (row.get("verification_date") or "").strip()
    f_line = (row.get("falsification_line") or "").strip()
    pending_complete = bool(v_metric and v_date and f_line)
    es_eval = evaluate_early_signal(row)
    is_early_qualified = bool(es_eval and es_eval["qualified"])

    effective_status = "未证实"
    downgraded = False
    downgrade_reason = ""
    core_eligible = False
    pending_eligible = False
    falsified = False
    clue_pool = False

    if raw_status is None:
        effective_status = "未证实"
        if es_eval and not es_eval["qualified"]:
            downgraded = True
            downgrade_reason = f"早期信号入池四件不全（缺{'、'.join(es_eval['missing_gate1'])}），降入线索池"
            clue_pool = True
        elif not is_early_qualified:
            clue_pool = True
    elif raw_status == "已证实":
        reasons = []
        if self_cited_evidence:
            reasons.append("独立证据链接与卡片 source 相同（禁止自引）")
        elif not ev_links:
            reasons.append("缺独立证据链接")
        if not v_items:
            reasons.append("缺已证实项")
        if not reasons:
            effective_status = "已证实"
            core_eligible = not is_early_qualified
        else:
            downgraded = True
            downgrade_reason = f"标已证实但{'且'.join(reasons)}，已自动降级禁入核心"
            if pending_complete:
                effective_status = "待验证"
                pending_eligible = not is_early_qualified
            else:
                effective_status = "不可验证"
                clue_pool = not is_early_qualified
    elif raw_status == "部分证实":
        reasons = []
        if self_cited_evidence:
            reasons.append("独立证据链接与卡片 source 相同（禁止自引）")
        elif not ev_links:
            reasons.append("缺独立证据链接")
        if not v_items:
            reasons.append("缺已证实项")
        if not u_items:
            reasons.append("缺未证实项")
        if not reasons:
            effective_status = "部分证实"
            core_eligible = not is_early_qualified
        else:
            downgraded = True
            downgrade_reason = f"标部分证实但{'且'.join(reasons)}，已自动降级禁入核心"
            if pending_complete:
                effective_status = "待验证"
                pending_eligible = not is_early_qualified
            else:
                effective_status = "不可验证"
                clue_pool = not is_early_qualified
    elif raw_status == "待验证":
        if pending_complete:
            effective_status = "待验证"
            pending_eligible = not is_early_qualified
        else:
            downgraded = True
            missing = []
            if not v_metric:
                missing.append("验证指标")
            if not v_date:
                missing.append("验证日期")
            if not f_line:
                missing.append("证伪线")
            downgrade_reason = f"待验证缺{'、'.join(missing)}，降入线索池"
            effective_status = "不可验证"
            clue_pool = not is_early_qualified
    elif raw_status == "不可验证":
        effective_status = "不可验证"
        clue_pool = not is_early_qualified
    elif raw_status == "已证伪":
        effective_status = "已证伪"
        falsified = True

    return {
        "raw_status": raw_status,
        "effective_status": effective_status,
        "downgraded": downgraded,
        "downgrade_reason": downgrade_reason,
        "core_eligible": core_eligible,
        "pending_eligible": pending_eligible,
        "falsified": falsified,
        "clue_pool": clue_pool,
        "early_signal": es_eval,
        "is_early_qualified": is_early_qualified,
        "evidence_links": ev_links,
        "self_cited_evidence": self_cited_evidence,
        "verified_items": v_items,
        "unverified_items": u_items,
        "verification_metric": v_metric,
        "verification_date": v_date,
        "falsification_line": f_line,
        "falsifies_id": (row.get("falsifies_id") or "").strip(),
        "verified_at": (row.get("verified_at") or "").strip(),
        "valid_until": (row.get("valid_until") or "").strip(),
        "source_accuracy_display": format_source_accuracy(row.get("source_accuracy")),
    }


def resolve_verified(row, ai=False):
    """True ONLY when correctness-first verification resolves to 已证实.

    Never derives verified=True from having a URL or source_tier.
    """
    return resolve_verification(row)["effective_status"] == "已证实"


def is_core_admissible(row):
    """True ONLY when card passes 5-tier correctness gate AND has an active change."""
    ver = resolve_verification(row)
    return ver["core_eligible"] and is_active_change(row)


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


def is_clue_pool_row(row, ai=False):
    if ai:
        return False
    ver = resolve_verification(row)
    return ver["clue_pool"]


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
    title = _clean_text(row.get("title", ""))
    fact = _clean_text(row.get("fact") or row.get("summary") or "")
    combined = f"{title} {fact}"
    if "B站二手转述" in title or "B站闭门会" in title or fact.lstrip().startswith("二手视频口述"):
        return None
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
    ver = resolve_verification(row)
    return (
        0 if row.get("superseded_by") else 1,
        1 if ver["core_eligible"] else 0,
        _is_official_nav(row),
        -TIER_RANK[tier],
        row.get("date") or "",
        row.get("accepted_at") or "",
        -index,
    )


def _format_footnote_entry(row, status="已被取代"):
    title = _clean_text(row.get("title", ""))
    fact = _clean_text(row.get("fact") or row.get("summary") or "")
    cleaned = re.sub(r"^【[^】]+】", "", fact).strip()
    m_est = re.search(r"[\dA-Za-z]*\s*估算溢价(?:约|为)?\s*[\d.]+%（[^）]+）", cleaned)
    if m_est:
        snippet = m_est.group(0).strip()
    else:
        snippet = re.split(r"(?<=[。！？])", cleaned, maxsplit=1)[0][:120]
    tier = display_source_tier(row, ai=False)
    entry = {
        "id": row.get("id", ""),
        "date": resolve_published_at(row),
        "label": title[:80],
        "note": f"[{tier}] {snippet or title}",
        "status": status,
    }
    if row.get("source"):
        entry["source"] = row["source"]
    return entry


def _extract_metric_clause(row):
    """Dynamically extract premium/NAV figures from a row without hardcoded constants."""
    fact = _clean_text(row.get("fact") or row.get("summary") or "")
    title = _clean_text(row.get("title") or "")
    txt = f"{fact} {title}"
    code_pattern = re.compile(r"(?<!\d)\d{6}(?!\d)")
    codes = set(code_pattern.findall(txt))

    def owner(match):
        # Commas can separate metrics for one ETF. Never carry a code
        # across a security list separator in a multi-security report.
        before = match.string[:match.start()]
        clause = re.split(r"[｜|；;。！？\n]", before)[-1]
        local = code_pattern.findall(clause)
        if local:
            return local[-1]
        return next(iter(codes)) if len(codes) == 1 else ""

    m_prem = (
        re.search(r"溢价(?:率)?(?:约|超|为|达)?\s*(-?\d+\.\d+%)", fact)
        or re.search(r"溢价(?:率)?(?:约|超|为|达)?\s*(-?\d+(?:\.\d+)?%)", fact)
        or re.search(r"溢价(?:率)?(?:约|超|为|达)?\s*(-?\d+(?:\.\d+)?%)", title)
    )
    m_nav = (
        re.search(r"(?:官方)?净值(?:约|为)?\s*(\d+(?:\.\d+)?)\s*元?", fact)
        or re.search(r"(?:官方)?净值(?:约|为)?\s*(\d+(?:\.\d+)?)\s*元?", title)
    )
    premium_code = owner(m_prem) if m_prem else ""
    nav_code = owner(m_nav) if m_nav else ""
    bits = []
    if m_prem:
        bits.append(f"{premium_code} 溢价约 {m_prem.group(1)}".strip())
    if m_nav and (nav_code or len(codes) <= 1):
        nav = f"净值 {m_nav.group(1)} 元"
        if nav_code and nav_code != premium_code:
            nav = f"{nav_code} {nav}"
        bits.append(nav)
    return ("；" if nav_code != premium_code else "，").join(bits)


def _build_metric_conflict_resolution(winner, others):
    """Assemble metric conflict resolution text dynamically from current-batch data only."""
    win_clause = _extract_metric_clause(winner)
    other_clauses = []
    for other in others:
        clause = _extract_metric_clause(other)
        if clause and clause not in other_clauses:
            other_clauses.append(clause)
    if win_clause and other_clauses:
        return (
            f"同日同指标口径裁决：以生效口径（{win_clause}）为唯一生效卡，"
            f"旧口径（{'；'.join(other_clauses)}）降级为历史脚注并标已被取代"
        )
    if win_clause:
        return (
            f"同日同指标口径裁决：以生效口径（{win_clause}）为唯一生效卡，"
            f"其余 {len(others)} 条旧口径降级为脚注并标已被取代"
        )
    return f"同日同指标口径裁决：保留唯一生效卡，其余 {len(others)} 条旧口径降级为脚注并标已被取代"


def _segment_tag(row, extra_note=""):
    tier = display_source_tier(row, ai=False)
    ver = resolve_verification(row)["effective_status"]
    parts = [tier, ver]
    if extra_note and extra_note not in tier:
        parts.append(extra_note)
    return "【" + " · ".join(parts) + "】"


def _build_robot_evidence_chain(items):
    """Build segment-annotated evidence chain without whitewashing second-hand narrative."""
    narrative = ""
    orders = ""
    cooling = ""
    for it in items:
        title = _clean_text(it.get("title", ""))
        fact = _clean_text(it.get("fact") or "")
        cond = _clean_text(it.get("condition") or "")
        if "年鉴" in title:
            extra = "详细解读转载" if not resolve_verified(it) else ""
            snippet = re.sub(r"^【[^】]+】", "", fact).strip()
            snippet = re.split(r"(?<=[。！？])", snippet, maxsplit=1)[0][:110] or title
            narrative = f"{_segment_tag(it, extra)} {snippet}"
        if "哈默纳科" in (fact + cond) or "谐波" in (title + fact + cond):
            m_ord = re.search(r"哈默纳科[^。；！]+", fact + "；" + cond)
            body = m_ord.group(0) if m_ord else "跟踪上游谐波/执行器真实订单回升"
            orders = f"{_segment_tag(it)} {body}"
        if "降温" in title or "硬信号台账" in title:
            m_cool = re.search(r"粤宏远A[^。]+。铭利达[^。]+。|新增\s*\d+\s*条[^。]+。", fact)
            body = m_cool.group(0) if m_cool else title
            cooling = f"{_segment_tag(it)} {body}"
    return [
        ("叙事", narrative or "【未核实】机器人长线叙事原件待核"),
        ("订单", orders or "【未核实】上游谐波与执行器真实订单待核"),
        ("降温公告", cooling or "【待核】近期上市公司异动降温公告"),
        ("结论是否变更", "否 — 维持「不追高题材，等真实外部订单与年报单列收入」原结论"),
    ]


def _merge_group_verification(winner, group):
    """Never whitewash a merged evidence chain: take lowest source tier, and require ALL segments verified for 已证实."""
    lowest_tier = max((canonical_source_tier(r, ai=False) for r in group), key=lambda t: TIER_RANK[t])
    winner["source_tier"] = lowest_tier

    vers = [(r, resolve_verification(r)) for r in group]
    winner_source_key = _canonical_url_key(winner.get("source"))
    all_confirmed = all(v["effective_status"] == "已证实" for _, v in vers)
    any_confirmed = any(v["effective_status"] in ("已证实", "部分证实") and v["verified_items"] for _, v in vers)

    def _collect_ev():
        merged_ev = []
        seen_keys = set()
        for _, v in vers:
            for link in v["evidence_links"]:
                key = _canonical_url_key(link["url"])
                if winner_source_key and key == winner_source_key:
                    continue
                if key not in seen_keys:
                    seen_keys.add(key)
                    merged_ev.append(link)
        return merged_ev

    merged_ev = _collect_ev()
    if all_confirmed and merged_ev:
        winner["verification_status"] = "已证实"
        winner["verified"] = True
        merged_vi = []
        for _, v in vers:
            for item in v["verified_items"]:
                if item not in merged_vi:
                    merged_vi.append(item)
        winner["evidence_links"] = merged_ev
        winner["verified_items"] = merged_vi
    elif any_confirmed and merged_ev:
        winner["verification_status"] = "部分证实"
        winner["verified"] = False
        merged_vi = []
        merged_ui = []
        for r, v in vers:
            for item in v["verified_items"]:
                if item not in merged_vi:
                    merged_vi.append(item)
            if v["unverified_items"]:
                for item in v["unverified_items"]:
                    if item not in merged_ui:
                        merged_ui.append(item)
            elif v["effective_status"] != "已证实":
                note = f"{_clean_text(r.get('title', '未核段'))[:48]}（{display_source_tier(r)} · 未证实）"
                if note not in merged_ui:
                    merged_ui.append(note)
        winner["evidence_links"] = merged_ev
        winner["verified_items"] = merged_vi
        winner["unverified_items"] = merged_ui
    else:
        winner["verified"] = False
        winner.pop("verification_status", None)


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
            winner["conflict_resolution"] = _build_metric_conflict_resolution(winner, others)

        if is_robot_chain:
            winner["title"] = "机器人产业链证据链（年鉴解读 + 硬信号台账 + 谐波订单）：分段标注来源，长线看执行器暂不追高"
            winner["date"] = max(r.get("date", "") for r in group)
            winner["topic_key"] = "robotics-evidence-chain"
            winner["_evidence_chain"] = _build_robot_evidence_chain(group)
            _merge_group_verification(winner, group)
            if not winner.get("conflict_resolution"):
                winner["conflict_resolution"] = (
                    "同主题证据链合并：各分段分别标注来源等级与证实状态，"
                    "整体来源等级取组内最低可信等级（年鉴为详细解读转载、原件待核）"
                )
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
                chain_items.append((lbl, f"{_segment_tag(item)} {conc}"))
            winner["_evidence_chain"] = chain_items
            _merge_group_verification(winner, group)
            if not winner.get("conflict_resolution"):
                winner["conflict_resolution"] = (
                    f"同日同主题合并为单条证据链（共合并 {len(group)} 条，整体取组内最低可信等级）"
                )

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


def count_verification_tiers(rows):
    counts = {status: 0 for status in VERIFICATION_ORDER}
    for row in rows:
        counts[resolve_verification(row)["effective_status"]] += 1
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
    return _clip_clause(sentences[0], 90) if sentences else "暂无新增量化数字"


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
    """Never fabricate template boilerplate; return 失效线待补 when missing."""
    if row.get("invalidation_line"):
        return _clip_clause(_clean_text(str(row["invalidation_line"])), 90)
    if row.get("falsification_line"):
        return _clip_clause(_clean_text(str(row["falsification_line"])), 90)
    cond = _clean_text(row.get("condition") or "")
    m = re.search(r"(?:【撤退红线】|撤退红线[：:]|失效线[：:]|证伪线[：:])([^【]+)", cond)
    if m:
        return _clip_clause(m.group(1).strip("。； "), 90)
    return "失效线待补"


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


def _render_ds_item(
    title,
    href,
    tag,
    conclusion,
    evidence,
    action,
    invalidation,
    urgent=False,
    item_date="",
    due_date="",
    due_label="",
    is_due=False,
):
    cls_bits = ["ds-item"]
    if urgent:
        cls_bits.append("urgent-item")
    if is_due:
        cls_bits.append("is-due")
    attrs = ""
    if due_date:
        attrs += f' data-verification-date="{escape(due_date)}"'
        attrs += f' data-due-state="{"due" if is_due else "pending"}"'
    if href:
        attrs += f' data-item-href="{escape(href)}"'
    tag_cls = "ds-tag due-badge due-alert" if is_due else ("ds-tag due-badge" if due_date else "ds-tag")
    tag_text = due_label or tag
    tag_html = f'<span class="{tag_cls}">{escape(tag_text)}</span>' if tag_text else ""
    date_html = f'<span class="ds-date">{escape(item_date)}</span>' if item_date else ""
    link_html = f'<a href="{escape(href)}">{escape(_clean_text(title))}</a>' if href else escape(_clean_text(title))
    return (
        f'<div class="{" ".join(cls_bits)}"{attrs}>'
        f'<div class="ds-item-head"><strong>{link_html}</strong>'
        f'<span class="ds-head-tags">{date_html}{tag_html}</span></div>'
        f'<div class="ds-grid">'
        f'<span><em>结论</em> {escape(_clean_text(conclusion))}</span>'
        f'<span><em>证据数字</em> {escape(_clean_text(evidence))}</span>'
        f'<span><em>动作</em> {escape(_clean_text(action))}</span>'
        f'<span><em>失效线</em> {escape(_clean_text(invalidation))}</span>'
        f'</div></div>'
    )


def build_decision_sheet(
    companies,
    data,
    prices,
    today,
    active_research,
    all_research,
    effective_fn,
    signals_fn,
    presentation_fn,
    view_fn,
    catalysts_fn,
    price_fn,
    short_name_fn,
    pending_research=None,
    falsified_research=None,
):
    """P0-1: Fixed 5-block one-page decision sheet with:
    - Correctness-first core admission (0 unverified items in confirmed blocks)
    - Strict cross-block deduplication (each href appears at most once across the 5 blocks)
    - Today vs Yesterday separation
    - Mechanical near-trigger/redline floor & 7d catalysts/due verification always surfaced
    - Dynamic Beijing-time due-date hooks for client-side JS
    """
    today_iso = today.isoformat()
    yesterday_iso = (today - timedelta(days=1)).isoformat()

    actionable = []
    do_not_touch = []
    conclusion_changes = []
    catalysts_7d = []
    must_read_candidates = []
    yesterday_carryover = []
    near_links = []
    red_links = []
    near_notes = []

    # 1. Watchlist companies (mechanical price signals + today explicit conclusion changes)
    for c in companies:
        d = effective_fn(c, data, prices, today)
        red, gap, near = signals_fn(d)
        shown = presentation_fn(c, data).get("decision", {})
        view = view_fn(c, data, d)
        name = short_name_fn(c["name"]) or c["name"]
        href = f'#c-{c["id"]}'
        currency = "港元" if d["quote"] and d["quote"].get("currency") == "HKD" else "元"
        q_date = d["quote"]["date"] if d["quote"] else ""
        quote_str = (
            f'{price_fn(c, d["quote"]["close"])} {currency}（{q_date[5:]} 收盘）'
            if d["quote"] else "收盘行情暂缺"
        )
        buy_txt = shown.get("buy") or d.get("buy") or "无明确价格门槛"
        raw_sell = (shown.get("sell") or d.get("sell") or "").strip()
        sell_txt = raw_sell if raw_sell and raw_sell not in ("退出条件待补", "退出条件待研究") else "失效线待补"
        date_badge = q_date or d.get("date") or ""

        if red or d["blocked"]:
            ev = f'{quote_str}；红线价 {d.get("redline_price") or "规则红线"}'
            if d["issues"]:
                ev += "；" + "；".join(d["issues"])
            item = {
                "prio": 0, "title": name, "href": href, "tag": "红线临近",
                "conclusion": "触发红线或数据冲突，暂缓审批", "evidence": ev,
                "action": "明确别碰 / 暂缓买入", "invalidation": sell_txt,
                "urgent": True, "item_date": date_badge,
            }
            do_not_touch.append(item)
            must_read_candidates.append(item)
            if red:
                red_links.append(f'<a href="{href}" class="urgent">{escape(name)} 红线触发（{escape(q_date[5:])}）</a>')
        elif d["triggered"]:
            ev = f'{quote_str}；触发区间 {buy_txt}'
            conc = view["summary"] or shown.get("empty") or d.get("empty") or "已进入可动手复核区间"
            act = view["confirm"] or f'按 {buy_txt} 分批复核动手'
            item = {
                "prio": 1, "title": name, "href": href, "tag": "价格触发",
                "conclusion": conc, "evidence": ev,
                "action": act, "invalidation": sell_txt,
                "urgent": False, "item_date": date_badge,
            }
            actionable.append(item)
            must_read_candidates.append(item)
        elif near:
            note = f'{name} {price_fn(c, d["quote"]["close"])}{currency}（距门槛高 {gap:.2f}%，{q_date[5:]}）'
            near_notes.append(note)
            near_links.append(f'<a href="{href}">{escape(name)} 距门槛高 {gap:.2f}%（{escape(q_date[5:])}）</a>')

        if d.get("date") == today_iso and d.get("category") == "结论变更":
            conc = shown.get("empty") or d.get("empty") or "生效结论已更新"
            item = {
                "prio": 2, "title": name, "href": href, "tag": "结论变更",
                "conclusion": conc, "evidence": quote_str,
                "action": f'按新结论执行（{d["action"]}）', "invalidation": sell_txt,
                "urgent": False, "item_date": today_iso,
            }
            conclusion_changes.append(item)
            must_read_candidates.append(item)

        for day_obj, clause in catalysts_fn(c, today):
            if today < day_obj <= today + timedelta(days=7):
                catalysts_7d.append({
                    "sort_key": day_obj.isoformat(),
                    "title": f'{day_obj.isoformat()} · {name}',
                    "href": href,
                    "tag": "7日催化",
                    "conclusion": clause,
                    "evidence": f'{quote_str}；门槛 {buy_txt}',
                    "action": f'到期核对：{clause[:40]}',
                    "invalidation": sell_txt,
                    "urgent": False,
                    "item_date": day_obj.isoformat(),
                })

    # 2. Correctness-first confirmed research cards (strictly today vs yesterday separation)
    for r in active_research:
        ver = resolve_verification(r)
        if not ver["core_eligible"]:
            continue
        ct = resolve_change_type(r)
        if ct not in ACTIVE_CHANGE_TYPES:
            continue
        eff_day = effective_day(r)
        rid = r.get("id", "")
        href = f'#r-{rid}'
        conc = extract_conclusion_line(r)
        if ver["effective_status"] == "部分证实" and ver["verified_items"]:
            ev = "已证实：" + "；".join(ver["verified_items"][:2])
            act = extract_action_line(r) + "（动作仅基于已证实项，未证实项不参与动作建议）"
        else:
            ev = (
                ("；".join(ver["verified_items"][:2]) if ver["verified_items"] else "")
                or extract_evidence_numbers(r.get("fact") or r.get("summary") or "")
            )
            act = extract_action_line(r)
        inv = extract_invalidation_line(r)
        prio = CHANGE_PRIORITY.get(ct, 3)
        status_tag = f'{ct} · {ver["effective_status"]}'

        entry = {
            "prio": prio,
            "title": r["title"],
            "href": href,
            "tag": status_tag,
            "conclusion": conc,
            "evidence": ev,
            "action": act,
            "invalidation": inv,
            "urgent": ct == "红线临近",
            "item_date": eff_day,
        }

        if eff_day == today_iso:
            if ct == "结论变更":
                conclusion_changes.append(entry)
            elif ct == "价格触发":
                actionable.append(entry)
            elif ct == "红线临近":
                entry = dict(entry, action="明确别碰：" + act)
                do_not_touch.append(entry)
            else:
                if re.search(r"降温|别碰|坚决别买|高溢价|不追高题材|不追异动|故事股", conc + " " + act):
                    do_not_touch.append(dict(entry, prio=3, tag=f'明确别碰 · {ver["effective_status"]}'))
            must_read_candidates.append(entry)
        elif eff_day == yesterday_iso:
            yesterday_carryover.append(entry)

    # 2b. Today falsified corrections (标红并回链修正旧结论)
    for r in (falsified_research or []):
        eff_day = effective_day(r)
        if eff_day != today_iso:
            continue
        rid = r.get("id", "")
        href = f'#r-{rid}'
        conc = extract_conclusion_line(r)
        ev = extract_evidence_numbers(r.get("fact") or r.get("summary") or "")
        inv = extract_invalidation_line(r)
        target_id = r.get("falsifies_id") or r.get("superseded_by") or ""
        act = f"已证伪修正旧结论{f'（回链 {target_id}）' if target_id else ''}，作废原判断"
        entry = {
            "prio": 0,
            "title": r["title"],
            "href": href,
            "tag": "已证伪 · 修正",
            "conclusion": conc,
            "evidence": ev,
            "action": act,
            "invalidation": inv,
            "urgent": True,
            "item_date": eff_day,
        }
        conclusion_changes.append(entry)
        must_read_candidates.append(entry)

    # 3. Pending-verification cards (待验证三件齐备 -> 催化剂/待验收栏, with dynamic due date)
    seen_pending_hrefs = set()
    for r in (pending_research or []):
        ver = resolve_verification(r)
        if not ver["pending_eligible"]:
            continue
        v_date = ver["verification_date"]
        try:
            day_obj = date.fromisoformat(v_date)
        except ValueError:
            continue
        if day_obj <= today + timedelta(days=7):
            is_due = day_obj <= today
            href = f'#r-{r["id"]}'
            seen_pending_hrefs.add(href)
            catalysts_7d.append({
                "sort_key": ("0-" if is_due else "1-") + v_date,
                "title": f'{v_date} · {_clean_text(r.get("title", ""))}',
                "href": href,
                "tag": "到期需验收" if is_due else "待验证",
                "conclusion": extract_conclusion_line(r),
                "evidence": f'验证指标：{ver["verification_metric"]}（与今日已证实结论分开标注）',
                "action": "到期需验收：核对硬数据与证伪线" if is_due else f'等待 {v_date} 按验证指标验收',
                "invalidation": ver["falsification_line"],
                "urgent": is_due,
                "item_date": f'验证日 {v_date}',
                "due_date": v_date,
                "due_label": f'到期需验收（{v_date}）' if is_due else f'待验证 · {v_date}',
                "is_due": is_due,
            })

    # 3b. 7-day next_check_date catalysts from research & ai_feed composite cards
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
            if today <= day_obj <= today + timedelta(days=7):
                href = f'#r-{r["id"]}'
                if href in seen_pending_hrefs:
                    continue
                is_due = day_obj <= today
                catalysts_7d.append({
                    "sort_key": ("0-" if is_due else "1-") + ncd,
                    "title": f'{ncd} · {_clean_text(r.get("title", ""))}',
                    "href": href,
                    "tag": "到期需验收" if is_due else "下次检查日",
                    "conclusion": extract_conclusion_line(r),
                    "evidence": extract_evidence_numbers(r.get("fact") or r.get("summary") or ""),
                    "action": extract_action_line(r),
                    "invalidation": extract_invalidation_line(r),
                    "urgent": is_due,
                    "item_date": f'检查日 {ncd}',
                    "due_date": ncd,
                    "due_label": f'到期需验收（{ncd}）' if is_due else f'下次检查日 · {ncd}',
                    "is_due": is_due,
                })

    # 4. Strict cross-block deduplication across the 5 fixed blocks
    # Priority order: must-read (<=3) > do-not-touch > actionable > conclusion-changes > catalysts-7d
    placed_hrefs = set()

    must_read_candidates.sort(key=lambda item: item["prio"])
    must_read = []
    for item in must_read_candidates:
        if item["href"] in placed_hrefs:
            continue
        placed_hrefs.add(item["href"])
        must_read.append(item)
        if len(must_read) >= 3:
            break

    def dedup_bucket(items, limit=5):
        kept = []
        deduped_count = 0
        for item in items:
            if item["href"] in placed_hrefs:
                deduped_count += 1
                continue
            placed_hrefs.add(item["href"])
            kept.append(item)
            if len(kept) >= limit:
                break
        return kept, deduped_count

    dnt_kept, dnt_moved = dedup_bucket(do_not_touch, 5)
    act_kept, act_moved = dedup_bucket(actionable, 5)
    chg_kept, chg_moved = dedup_bucket(conclusion_changes, 5)
    catalysts_7d.sort(key=lambda item: item["sort_key"])
    cat_kept, cat_moved = dedup_bucket(catalysts_7d, 8)

    session_label = data.get("meta", {}).get("session") or ("周末休市" if today.weekday() >= 5 else "交易日")
    has_today_confirmed_change = bool(conclusion_changes)

    def render_block(block_key, heading_text, items, empty_reason, extra_html=""):
        if items:
            body = "".join(
                _render_ds_item(
                    it["title"], it["href"], it["tag"], it["conclusion"],
                    it["evidence"], it["action"], it["invalidation"],
                    urgent=it.get("urgent", False),
                    item_date=it.get("item_date", ""),
                    due_date=it.get("due_date", ""),
                    due_label=it.get("due_label", ""),
                    is_due=it.get("is_due", False),
                )
                for it in items
            )
            return (
                f'<div class="ds-block" data-block="{block_key}">'
                f'<h3>{heading_text} <small>{len(items)} 条</small></h3>'
                f'{body}{extra_html}</div>'
            )
        return (
            f'<div class="ds-block ds-empty" data-block="{block_key}">'
            f'<h3>{heading_text} <small>无新动作</small></h3>'
            f'<p class="ds-empty-note">{escape(empty_reason)}</p>{extra_html}</div>'
        )

    # Mechanical market floor banner (always visible even when today has 0 confirmed changes)
    near_html = "、".join(near_links[:4]) if near_links else "暂无"
    red_html = "、".join(red_links[:4]) if red_links else "暂无"
    floor_status = "" if has_today_confirmed_change else '<span class="floor-banner">今日无新增已证实结论变更</span>'
    mechanical_floor = (
        f'<div class="mechanical-floor" data-today="{escape(today_iso)}">'
        f'{floor_status}'
        f'<div class="floor-metrics">'
        f'<span><em>机械行情近触发</em>（{len(near_links)} 条）：{near_html}</span>'
        f'<span class="{"urgent" if red_links else ""}"><em>红线临近</em>（{len(red_links)} 条）：{red_html}</span>'
        f'</div></div>'
    )

    near_suffix = f'（机械行情近触发：{"、".join(near_notes[:3])}，待下一交易日复核）' if near_notes else "（观察池暂无标的进入有效价格买点）"
    actionable_empty = (
        f"已并入上方「今日必须看」（{act_moved} 条，跨块去重不重复陈列）。"
        if act_moved else f"无新动作：{session_label}且今日无标的命中有效触发买点{near_suffix}。"
    )
    dnt_empty = (
        f"已并入上方「今日必须看」（{dnt_moved} 条，跨块去重不重复陈列）。"
        if dnt_moved else "无新动作：今日无新增红线触发、高溢价载体警示或数据冲突标的。"
    )
    change_empty = (
        f"本日 {chg_moved} 条已证实结论变更已置顶于「今日必须看」（跨块去重不重复陈列）。"
        if chg_moved else "今日无新增已证实结论变更（观察池与核心主线维持原判；未证实与早期信号不改正式结论）。"
    )
    cat_empty = (
        f"已并入上方「今日必须看」（{cat_moved} 条，跨块去重不重复陈列）。"
        if cat_moved else (
            f"无新动作：未来 7 天（{today_iso} 起 7 日）无明确日历财报或待验证到期节点"
            + (f"；机械行情重点盯 {'、'.join(near_notes[:2])}。" if near_notes else "。")
        )
    )
    must_empty = (
        "今日无新增已证实结论变更，亦无当日新增已证实动作；"
        "机械行情近触发/红线临近与未来 7 天催化剂/到期需验收见上下保底栏。"
    )

    dynamic_due_host = f'<div class="dynamic-due-host" data-rendered-day="{escape(today_iso)}"></div>'
    blocks = [
        mechanical_floor,
        render_block("must-read", "今日必须看（最多 3 条）", must_read, must_empty),
        render_block("actionable", "可动手", act_kept, actionable_empty),
        render_block("do-not-touch", "明确别碰", dnt_kept, dnt_empty),
        render_block("conclusion-changes", "结论变更", chg_kept, change_empty),
        render_block(
            "catalysts-7d",
            "未来 7 天催化剂 / 到期需验收",
            cat_kept,
            cat_empty,
            extra_html=dynamic_due_host,
        ),
    ]

    if yesterday_carryover:
        y_items = []
        for it in yesterday_carryover[:5]:
            if it["href"] not in placed_hrefs:
                placed_hrefs.add(it["href"])
                y_items.append(it)
        if y_items:
            blocks.append(
                render_block(
                    "yesterday-carryover",
                    f"昨日遗留（{yesterday_iso}，与今日变化分离）",
                    y_items,
                    "",
                )
            )

    return '<div class="decision-sheet">' + "".join(blocks) + '</div>'
