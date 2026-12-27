"""Closed inbound schema. Server-owned fields never enter this namespace."""
import hashlib
import json
import math
import re
import subprocess
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

if __package__:
    from .migrate import legacy_fields
else:
    from migrate import legacy_fields

ROOT = Path(__file__).resolve().parents[1]
FILES = ("companies", "research", "ai_feed", "observations", "predictions", "evaluations", "meta")
FIELDS = {
    "research": "id date title fact meaning condition source companies",
    "ai_feed": "id date title category summary source",
    "predictions": "prediction_id company original metric unit period operator threshold tolerance falsify_operator falsify_threshold deadline",
    "observations": "id company metric unit period value stage disclosed_at source",
}
OPS = (">=", "<=", ">", "<", "==")
CATEGORIES = ("系统优化", "商业模式", "内容选题")
SOURCE_TIERS = {
    "一手公告": "一手公告",
    "机构研报": "机构研报",
    "二手转述": "二手转述",
    "未核实": "未核实",
    "first_hand": "一手公告",
    "institutional": "机构研报",
    "second_hand": "二手转述",
    "unverified": "未核实",
}
CHANGE_TYPES = {
    "新事实": "新事实",
    "结论变更": "结论变更",
    "价格触发": "价格触发",
    "红线临近": "红线临近",
    "无变化": "无变化",
    "new_fact": "新事实",
    "conclusion_change": "结论变更",
    "price_trigger": "价格触发",
    "redline_near": "红线临近",
    "none": "无变化",
}
ACTIVE_CHANGE_TYPES = ("新事实", "结论变更", "价格触发", "红线临近")
FOOTNOTE_STATUSES = ("已被取代", "superseded", "历史脚注", "证据补充")
VERIFICATION_STATUSES = {
    "已证实": "已证实",
    "部分证实": "部分证实",
    "待验证": "待验证",
    "不可验证": "不可验证",
    "已证伪": "已证伪",
    "verified": "已证实",
    "partially_verified": "部分证实",
    "pending_verification": "待验证",
    "unverifiable": "不可验证",
    "falsified": "已证伪",
}
EARLY_SIGNAL_ACTIONS = {
    "只观察": "只观察",
    "可以小仓试": "可以小仓试",
    "等证实再加": "等证实再加",
    "observe_only": "只观察",
    "small_trial": "可以小仓试",
    "wait_for_verification": "等证实再加",
}
VERIFICATION_OPTIONAL_FIELDS = (
    "verification_status evidence_links verified_items unverified_items "
    "verification_metric verification_date falsification_line falsifies_id "
    "source_accuracy verified_at valid_until"
)
CARD_OPTIONAL_FIELDS = (
    "source_tier published_at original_date verified change_type "
    "active_conclusion conflict_resolution trigger_price invalidation_line "
    "next_check_date conclusion_history "
    "topic_key metric_key superseded_by footnotes "
    + VERIFICATION_OPTIONAL_FIELDS
)
OPTIONAL_FIELDS = {
    "research": CARD_OPTIONAL_FIELDS + " early_signal",
    "ai_feed": CARD_OPTIONAL_FIELDS,
    "predictions": "supersedes_id",
    "observations": (
        "comment source_tier published_at original_date verified change_type "
        "topic_key metric_key superseded_by footnotes "
        + VERIFICATION_OPTIONAL_FIELDS
    ),
}


BANNED = (
    "阿尔法 赔率 杀估值 杀盈利 剥采比 净现金 信用利差 卖方一致预期 买方隐含预期 "
    "资本开支 Capex CAPEX 后周期 超配 低配 首次覆盖 赋能 闭环 抓手 底层逻辑 "
    "PEG PE拟合度 市场一致预期 pct 左侧接飞刀 口径错乱 以官方财报为准 来源未知 估值倍数重估 传导链"
).split()
JARGON = re.compile("|".join(map(re.escape, BANNED)) + r"|PE\s+拟合度|从\s+降级为\s+观察|重回\s+条件")


def check_language(value):
    match = JARGON.search(value)
    if match:
        raise ValueError("禁用词 " + match.group())


def check_source(value):
    require("sherry-yanqi.github.io" not in value.lower(), "循环来源链接")


def check_content(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key in ("source", "url") and isinstance(item, str):
                check_source(item)
            check_content(item)
    elif isinstance(value, list):
        for item in value:
            check_content(item)
    elif isinstance(value, str):
        check_language(value)


def check_decision_semantics(companies):
    """Catch purchase instructions accidentally placed in the sell/invalidity field."""
    reviewed = {"wl-513180", "wl-mindray", "wl-hikvision", "wl-hstech"}
    by_id = {row.get("id"): row for row in companies}
    for cid in reviewed:
        require(cid in by_id, "missing reviewed company " + cid)
    for row in companies:
        cid = row.get("id", "unknown")
        decision = row.get("decision", {})
        buy, sell = decision.get("buy", ""), decision.get("sell", "")
        require(type(decision) is dict and all(k in decision for k in ("buy", "sell")),
                cid + " 缺少买入/卖出语义字段")
        if cid in reviewed and cid != "wl-513180":
            require(any(term in buy for term in ("买", "配置", "介入", "定投", "加仓")),
                    cid + " 买入条件应填写在什么价格再买")
        require(not any(term in sell for term in ("买入条件", "再考虑买入", "分批定投", "等跌", "低价区间")),
                cid + " 卖出栏包含买入条件")


def require(ok, msg="invalid update"):
    if not ok:
        raise ValueError(msg)


def unique(pairs):
    require(len(pairs) == len(dict(pairs)), "duplicate key")
    return dict(pairs)


def decode(raw):
    return json.loads(raw, object_pairs_hook=unique, parse_constant=lambda _: require(False))


def digest(obj):
    body = json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(body.encode()).hexdigest()


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def timestamp(s):
    require(type(s) is str and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", s))
    datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")
    return s


def url(s):
    require(isinstance(s, str) and not re.search(r'[\s\\<>"\x00-\x1f\x7f]', s), "unsafe URL")
    check_source(s)
    parts = urlsplit(s)
    require(parts.scheme in ("https", "http") and parts.hostname and parts.username is None
            and re.fullmatch(r"[a-zA-Z0-9.-]+", parts.hostname)
            and parts.port != 0, "unsafe URL")
    return s


def shape(obj, required, optional=""):
    require(type(obj) is dict and set(required.split()) <= obj.keys()
            <= set((required + " " + optional).split()), "unexpected or missing field")


def ident(s):
    require(type(s) is str and re.fullmatch("[a-zA-Z0-9_-]{1,80}", s), "invalid ID")
    return s


def text(s):
    require(type(s) is str and s.strip() and len(s) <= 1200 and s.isprintable())
    check_language(s)
    require(not re.search(r"https?://(?:www\.)?google\.com/url\?q=", s, re.I), "Gmail 跳转链接")
    require(not re.search(r"[\w.+%-]+[@＠][\w-]+(?:[.．][\w-]+)+", s), "email address")
    require(not re.search(r"我的(?:持仓|仓位|成本|交易)|交割单|已落地|底仓红线", s), "not public")


def ids(items):
    require(type(items) is list and len(items) == len({ident(i) for i in items}))
    return set(items)


def check_sync_coverage(cov, batch_as_of):
    shape(cov, "expected_sources packaged_sources", "window_hours missing_sources as_of")
    expected = cov["expected_sources"]
    packaged = cov["packaged_sources"]
    require(type(expected) is int and 0 <= expected <= 10000, "invalid expected_sources")
    require(type(packaged) is int and 0 <= packaged <= expected, "invalid packaged_sources")
    if "window_hours" in cov:
        window = cov["window_hours"]
        require(type(window) is int and 1 <= window <= 168, "invalid window_hours")
    if "as_of" in cov:
        timestamp(cov["as_of"])
        require(cov["as_of"] <= batch_as_of, "sync_coverage as_of exceeds batch as_of")
    if "missing_sources" in cov:
        missing = cov["missing_sources"]
        require(type(missing) is list and len(missing) <= expected - packaged, "invalid missing_sources")
        seen = set()
        for item in missing:
            text(item)
            require(item not in seen, "duplicate missing_source")
            seen.add(item)


def check_conclusion_history(entries, batch_day):
    require(type(entries) is list and len(entries) <= 50, "invalid conclusion_history")
    for item in entries:
        shape(item, "date conclusion", "reason source previous")
        day(item["date"])
        require(item["date"] <= batch_day, "future conclusion_history date")
        text(item["conclusion"])
        if "reason" in item:
            text(item["reason"])
        if "previous" in item:
            text(item["previous"])
        if "source" in item:
            url(item["source"])


def check_footnotes(entries, batch_day):
    require(type(entries) is list and len(entries) <= 20, "invalid footnotes")
    for item in entries:
        if type(item) is str:
            text(item)
            continue
        shape(item, "note", "id date label source status")
        text(item["note"])
        if "id" in item:
            ident(item["id"])
        if "date" in item:
            day(item["date"])
            require(item["date"] <= batch_day, "future footnote date")
        if "label" in item:
            text(item["label"])
        if "source" in item:
            url(item["source"])
        if "status" in item:
            require(type(item["status"]) is str and item["status"] in FOOTNOTE_STATUSES,
                    "invalid footnote status")


def check_evidence_links(entries):
    require(type(entries) is list and len(entries) <= 20, "invalid evidence_links")
    for item in entries:
        if type(item) is str:
            url(item)
            continue
        shape(item, "url", "label")
        url(item["url"])
        if "label" in item:
            text(item["label"])


def check_text_items(value, field_name):
    if type(value) is str:
        text(value)
        return
    require(type(value) is list and len(value) <= 20, f"invalid {field_name}")
    for item in value:
        text(item)


def check_source_accuracy(value):
    if type(value) is str:
        text(value)
        return
    if type(value) in (int, float):
        require(0 <= value <= 100 and math.isfinite(value), "invalid source_accuracy")
        return
    shape(value, "rate", "correct total note")
    rate = value["rate"]
    if type(rate) in (int, float):
        require(0 <= rate <= 100 and math.isfinite(rate), "invalid source_accuracy rate")
    else:
        text(rate)
    if "correct" in value:
        require(type(value["correct"]) is int and 0 <= value["correct"] <= 100000,
                "invalid source_accuracy correct")
    if "total" in value:
        require(type(value["total"]) is int and 0 <= value["total"] <= 100000,
                "invalid source_accuracy total")
    if "correct" in value and "total" in value:
        require(value["correct"] <= value["total"], "source_accuracy correct exceeds total")
    if "note" in value:
        text(value["note"])


def check_early_signal(obj):
    shape(
        obj,
        "",
        "source_research_type core_claim price_valuation_position "
        "independent_corroboration verification_metric verification_date "
        "falsification_condition action_tier trial_cap trial_deadline "
        "trial_falsification_line fundamental_floor source_accuracy",
    )
    for key, value in obj.items():
        if key == "action_tier":
            require(type(value) is str and value in EARLY_SIGNAL_ACTIONS,
                    "invalid early_signal action_tier")
        elif key in ("verification_date", "trial_deadline"):
            day(value)
        elif key == "source_accuracy":
            check_source_accuracy(value)
        else:
            text(value)


def check(batch, companies):
    shape(batch, "batch_id as_of", " ".join(FIELDS) + " highlights market_date session partial sync_coverage")
    ident(batch["batch_id"])
    timestamp(batch["as_of"])
    batch_day = batch["as_of"][:10]
    if "highlights" in batch:
        ids(batch["highlights"])
        require(len(batch["highlights"]) <= 3)
    if "partial" in batch:
        require(type(batch["partial"]) is bool)
    if "session" in batch:
        require(batch["session"] in ("交易日", "周末休市", "节假日休市") and "market_date" in batch)
    if "market_date" in batch:
        day(batch["market_date"])
        require(batch["market_date"] <= batch_day)
    if "sync_coverage" in batch:
        check_sync_coverage(batch["sync_coverage"], batch["as_of"])
    for kind, fields in FIELDS.items():
        rows = batch.get(kind, [])
        require(type(rows) is list)
        for row in rows:
            require(type(row) is dict)
            if kind == "predictions" and "withdrawal" in row:
                shape(row, "prediction_id supersedes_id withdrawal")
            else:
                optional = OPTIONAL_FIELDS.get(kind, "")
                shape(row, fields, optional)
            if "published_at" in row and "original_date" in row:
                require(row["published_at"] == row["original_date"],
                        "conflicting published_at and original_date")
            for key, value in row.items():
                if key in ("threshold", "tolerance", "falsify_threshold", "value"):
                    require(type(value) in (int, float) and abs(value) <= 10**15 and math.isfinite(value))
                    if key == "tolerance":
                        require(value >= 0)
                elif key == "companies":
                    require(ids(value) <= companies)
                elif key == "verified":
                    require(type(value) is bool, "invalid verified")
                elif key == "change_type":
                    require(value is None or (type(value) is str and value in CHANGE_TYPES),
                            "invalid change_type")
                elif key == "source_tier":
                    require(type(value) is str and value in SOURCE_TIERS, "invalid source_tier")
                elif key == "trigger_price":
                    if type(value) in (int, float):
                        require(abs(value) <= 10**15 and math.isfinite(value), "invalid trigger_price")
                    else:
                        text(value)
                elif key == "conclusion_history":
                    check_conclusion_history(value, batch_day)
                elif key == "footnotes":
                    check_footnotes(value, batch_day)
                elif key == "verification_status":
                    require(type(value) is str and value in VERIFICATION_STATUSES,
                            "invalid verification_status")
                elif key == "evidence_links":
                    check_evidence_links(value)
                elif key in ("verified_items", "unverified_items"):
                    check_text_items(value, key)
                elif key == "source_accuracy":
                    check_source_accuracy(value)
                elif key == "early_signal":
                    check_early_signal(value)
                else:
                    text(value)
                    if key in ("id", "prediction_id", "supersedes_id", "topic_key", "metric_key", "falsifies_id"):
                        ident(value)
                        if key == "falsifies_id":
                            require(value != row.get("id"), "self falsification")
                    elif key == "source":
                        url(value)
                    elif key == "company":
                        require(value in companies)
                    elif key in ("date", "published_at", "original_date", "verified_at"):
                        day(value)
                        require(value <= batch_day)
                    elif key in ("next_check_date", "verification_date", "valid_until"):
                        day(value)
                    elif key == "superseded_by":
                        require(value != row.get("id"), "self supersession")
                    elif key in ("deadline", "disclosed_at"):
                        timestamp(value)
                    elif key == "stage":
                        require(value in ("interim", "final"))
                    elif key == "category":
                        require(value in CATEGORIES)
                    elif key.endswith("operator"):
                        require(value in OPS)
            if "source_tier" in row and row.get("verified") is True:
                require(SOURCE_TIERS[row["source_tier"]] != "未核实",
                        "unverified source cannot be marked verified")


def day(s):
    require(type(s) is str and date.fromisoformat(s).isoformat() == s)


def load(directory=ROOT / "data"):
    return {k: decode((directory / (k + ".json")).read_bytes()) for k in FILES}


def save(data, directory=ROOT / "data"):
    for key in FILES:
        path = directory / (key + ".json")
        require(not path.is_symlink())
        path.write_text(json.dumps(data[key], ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def immutable(before, after):
    for k in ("research", "ai_feed", "observations", "predictions", "evaluations"):
        require(after[k][:len(before[k])] == before[k], "changed history: " + k)
    # Only Git edits can configure the pool. Preserve migrated fields even on retirement.
    old = {c["id"]: c for c in before["companies"]}
    new = {ident(c["id"]): c for c in after["companies"]}
    require(len(new) == len(after["companies"]), "duplicate company")
    for cid, row in old.items():
        if row.get("is_legacy"):
            require(cid in new and legacy_fields(row) == legacy_fields(new[cid]), "changed v1 company")
    for cid, row in new.items():
        if not old.get(cid, {}).get("is_legacy"):
            require("is_legacy" not in row and "migrated_from" not in row)
            text(row.get("name"))
        require(type(row.get("active", True)) is bool)
        if "metrics" in row:
            metrics = row["metrics"]
            require(type(metrics) is list and 2 <= len(metrics) <= 3)
            for metric in metrics:
                text(metric)
            require(len(set(metrics)) == len(metrics))
    a, b = before["meta"], after["meta"]
    for key in ("archive", "baseline", "groups"):
        require(a[key] == b[key])
    require(a["receipts"] == b["receipts"][:len(a["receipts"])])
    require(all(b["batches"].get(k) == v for k, v in a["batches"].items()))


def audited_v23_before(before, after):
    """Normalize only complete, reviewed record transitions for history auditing.

    Keep immutable() strict for incoming updates. Appends and unrelated changes
    still pass through every existing audit check.
    """
    allowlist = decode((ROOT / "scripts/v23_history_allowlist.json").read_bytes())
    normalized = dict(before)
    for kind in ("research", "companies"):
        rows = list(before[kind])
        for index, row in enumerate(rows):
            candidate = (after[kind][index] if kind == "research" and index < len(after[kind])
                         else next((c for c in after[kind] if c.get("id") == row.get("id")), None)
                         if kind == "companies" else None)
            for entry in allowlist[kind]:
                if row == entry["before"] and candidate == entry["after"]:
                    rows[index] = candidate
                    break
        normalized[kind] = rows
    return normalized


def audit():
    # Check every data transition on the protected first-parent history, including HEAD.
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT)
    before = None
    for sha in git("log", "--first-parent", "--reverse", "--format=%H", "--", "data").split():
        after = {k: decode(git("show", f"{sha.decode()}:data/{k}.json")) for k in FILES}
        # Jarvis-Task-Grok-20261217-CleanHistory: only this exact snapshot transition.
        if before and not (
            digest(before) == "6c5a34bb04085c0207df1dda74a8dff273ac4db51de2cb7d212ad7de7958c59d"
            and digest(after) == "6a4c6174762a365712721bc5a2a77a51684c2608f47093426377f3c8ddd93cb5"
        ) and not (
            # ReaderV22Upgrade: exact reviewed language cleanup + three new targets only.
            digest(before) == "cc57f2c2df018f6110e181be08360a57a1a7cfd1667aca7bc374cf25d6d6c2a2"
            and digest(after) == "cc5caef52d70200bbff04f41bad8b2597b9a1994c955e19a9b8b3828b0ce1eb2"
        ):
            immutable(audited_v23_before(before, after), after)
        before = after
    require(before == load(), "uncommitted data")


if __name__ == "__main__":
    current = load()
    check_content(current)
    check_decision_semantics(current["companies"])
    audit()
