"""Pure merge: mutate neither the caller's baseline nor disk on rejection."""
from copy import deepcopy
from .evaluate import evaluate
from .validate import FIELDS, check, digest, immutable, now, require, timestamp


def merge(data, batch, at=None):
    at = timestamp(at or now())
    companies = {c["id"] for c in data["companies"] if c.get("active", True)}
    check(batch, companies)
    bid, fingerprint = batch["batch_id"], digest(batch)
    previous = data["meta"]["batches"].get(bid)
    if previous:
        require(previous["hash"] == fingerprint, "batch conflict")
        return data
    require(batch["as_of"] <= at, "future snapshot")
    result = deepcopy(data)
    meta = result["meta"]
    records = {}
    for kind in FIELDS:
        for row in result[kind]:
            records[row.get("id") or row["prediction_id"]] = (kind, row)
    replaced = {p.get("supersedes_id") for p in result["predictions"]}
    for kind in FIELDS:
        for row in batch.get(kind, []):
            key = row.get("id") or row["prediction_id"]
            require(all(key != c["id"] for c in data["companies"]))
            if key in records:
                table, existing = records[key]
                raw = {k: v for k, v in existing.items() if k not in ("batch", "accepted_at")}
                require(table == kind and digest(raw) == digest(row), "record conflict")
                continue
            if "supersedes_id" in row:
                prior = row["supersedes_id"]
                require(prior in records and records[prior][0] == "predictions"
                        and prior not in replaced, "invalid supersession")
                original = records[prior][1]
                require("withdrawal" not in original and
                        row.get("company", original["company"]) == original["company"])
                replaced.add(prior)
            if "superseded_by" in row:
                require(row["superseded_by"] != key, "self supersession")
            if kind == "observations":
                require(row["disclosed_at"] <= at)
            stored = dict(row, batch=bid, accepted_at=at)
            result[kind].append(stored)
            records[key] = kind, stored

    highlights = batch.get("highlights", [])
    require(all(i in companies or (i in records and records[i][0] in ("research", "ai_feed"))
                for i in highlights), "unknown highlight")
    if batch["as_of"] > (meta["as_of"] or ""):
        meta.update(as_of=batch["as_of"], partial=batch.get("partial"))
        if highlights:
            meta["highlights"] = highlights
        if batch.get("market_date", "") >= (meta["market_date"] or ""):
            meta.update(market_date=batch.get("market_date"), session=batch.get("session"))
        else:
            meta["session"] = None
        if "sync_coverage" in batch:
            cov = batch["sync_coverage"]
            meta["sync_coverage"] = {
                "window_hours": cov.get("window_hours", 24),
                "expected_sources": cov["expected_sources"],
                "packaged_sources": cov["packaged_sources"],
                "missing_sources": list(cov.get("missing_sources", [])),
                "as_of": cov.get("as_of", batch["as_of"]),
                "batch_id": bid,
            }
        elif "sync_coverage" in meta:
            meta["sync_coverage"] = None
    meta["batches"][bid] = dict(hash=fingerprint, accepted_at=at)
    evaluate(result, at)
    immutable(data, result)
    return result
