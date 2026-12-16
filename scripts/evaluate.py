"""Require public sources and chronology. Explicit review entries are binding."""
import operator
from decimal import Decimal
from .validate import ROOT, decode, digest, now, timestamp, url

OPS = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le, "==": operator.eq}


def decide(p, fact, publication, evidence):
    if not publication or p["batch"] == fact["batch"]:
        return "无法验证"
    try:
        url(fact.get("source"))
    except ValueError:
        return "无法验证"
    disclosure = fact["disclosed_at"]
    if (evidence.get(digest(fact), disclosure) != disclosure or
            not p["accepted_at"] <= publication < disclosure <= p["deadline"]):
        return "无法验证"
    if fact["stage"] != "final":
        return "待验证"
    value = Decimal(str(fact["value"]))
    if OPS[p["falsify_operator"]](value, Decimal(str(p["falsify_threshold"]))):
        return "已证伪"
    target, tolerance = Decimal(str(p["threshold"])), Decimal(str(p["tolerance"]))
    op = p["operator"]
    if op == "==":
        ok = abs(value - target) <= tolerance
    else:
        bound = target - tolerance if op.startswith(">") else target + tolerance
        ok = OPS[op](value, bound)
    return "符合预期" if ok else "出现偏差"


def evaluate(data, at=None):
    at = timestamp(at or now())
    try:
        approved = decode((ROOT / "scripts/disclosures.json").read_bytes())
    except FileNotFoundError:
        approved = {}
    published = {}
    for receipt in data["meta"]["receipts"]:
        for pid in receipt["visible"]:
            published.setdefault(pid, receipt["published_at"])
    old = {x["prediction_id"]: x for x in data["evaluations"]}
    replaced = {p.get("supersedes_id") for p in data["predictions"]}
    for p in data["predictions"]:
        pid = p["prediction_id"]
        matches = [o for o in data["observations"]
                   if all(o[k] == p[k] for k in ("company", "metric", "unit", "period"))
                   and o["disclosed_at"] <= at] if "withdrawal" not in p else []
        fact = max(matches, key=lambda o: (o["stage"] == "final", o["disclosed_at"], o["id"]), default=None)
        if pid in replaced or "withdrawal" in p:
            status = "已撤销"
        elif fact:
            status = decide(p, fact, published.get(pid), approved)
        else:
            status = "待验证"
        if status == "待验证" and at >= p["deadline"]:
            status = "无法验证"
        event = dict(prediction_id=pid, status=status, observation_id=fact and fact["id"])
        if any(old.get(pid, {}).get(k) != v for k, v in event.items()):
            data["evaluations"].append(dict(event, evaluated_at=at))
