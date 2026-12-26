"""Shared batch and 24h [Jarvis-Sync] source-coverage integrity calculation."""
from datetime import datetime, timedelta, timezone

from .fetch_prices import symbols, valid_quote


def _instant(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return stamp.astimezone(timezone.utc) if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def resolve_market_date(data, prices=None):
    companies = [c for c in data.get("companies", []) if c.get("active", True)]
    quotes = prices if isinstance(prices, dict) else {}
    market = max(
        (q["date"] for c in companies for code in symbols(c) if valid_quote(q := quotes.get(code))),
        default=None,
    )
    return market or data.get("meta", {}).get("market_date")


def summarize_integrity(meta, reference_time=None, market_date=None):
    """Compute historical batch integrity separately from 24h [Jarvis-Sync] source coverage."""
    meta = meta or {}
    batches_map = meta.get("batches") or {}
    ingested_ids = list(batches_map.keys())
    ingested_set = set(ingested_ids)

    receipts = meta.get("receipts") or []
    latest_receipt_raw = receipts[-1].get("batches", []) if receipts else []
    has_duplicate_receipt_batches = len(latest_receipt_raw) != len(set(latest_receipt_raw))
    all_receipt_ids = list(dict.fromkeys(bid for r in receipts for bid in r.get("batches", [])))
    published_receipt_ids = list(dict.fromkeys(latest_receipt_raw))
    published_receipt_set = set(published_receipt_ids)

    expected_history = list(dict.fromkeys([*all_receipt_ids, *ingested_ids]))
    missing_history = [bid for bid in expected_history if bid not in ingested_set]
    expected_history_count = len(expected_history)
    received_history_count = expected_history_count - len(missing_history)
    published_receipt_count = len(published_receipt_ids)
    unpublished_ingested = [bid for bid in ingested_ids if bid not in published_receipt_set]

    if expected_history_count == 0:
        history_text = "历史批次完整度 暂无已入库批次（0 / 0 批）"
    elif missing_history:
        history_text = (
            f"历史批次完整度 已入库 {received_history_count} / {expected_history_count} 批"
            f"（历史缺失：{'、'.join(missing_history)}）"
        )
    elif unpublished_ingested:
        history_text = (
            f"历史批次完整度 已入库 {received_history_count} / {expected_history_count} 批"
            f"（已发布回执 {published_receipt_count} 批，较上次发布新增 {len(unpublished_ingested)} 批）"
        )
    else:
        history_text = (
            f"历史批次完整度 已入库 {received_history_count} / {expected_history_count} 批"
            f"（已发布回执 {published_receipt_count} 批，全部在库）"
        )

    cov = meta.get("sync_coverage")
    partial = meta.get("partial") is True
    window_hours = 24
    expected_sources = None
    packaged_sources = None
    missing_sources = []
    missing_source_count = None
    stale_reason = None

    valid_cov = (
        isinstance(cov, dict)
        and type(cov.get("expected_sources")) is int
        and type(cov.get("packaged_sources")) is int
    )
    if not valid_cov:
        coverage_state = "unprovided"
        coverage_text = "近 24 小时 [Jarvis-Sync] 源转包覆盖度 未提供源清单（无法确认是否漏转）"
    else:
        window_hours = cov.get("window_hours", 24)
        expected_sources = cov["expected_sources"]
        packaged_sources = cov["packaged_sources"]
        missing_sources = list(cov.get("missing_sources") or [])
        missing_source_count = expected_sources - packaged_sources
        cov_as_of = cov.get("as_of") or meta.get("as_of")
        if cov_as_of:
            cov_dt = _instant(cov_as_of)
            ref_stamp = reference_time or meta.get("as_of")
            if ref_stamp:
                ref_dt = _instant(ref_stamp) if isinstance(ref_stamp, str) else ref_stamp
                if ref_dt - cov_dt > timedelta(hours=window_hours):
                    stale_reason = f"统计截至 {cov_as_of[:16].replace('T', ' ')}Z，已超 {window_hours}h 窗口"
            if stale_reason is None and market_date:
                market_start = datetime.fromisoformat(f"{market_date}T00:00:00+00:00")
                if market_start - cov_dt > timedelta(hours=window_hours):
                    stale_reason = f"统计截至 {cov_as_of[:10]}，落后于行情日 {market_date}"

        if stale_reason:
            coverage_state = "stale"
            coverage_text = (
                f"近 {window_hours} 小时 [Jarvis-Sync] 源转包覆盖度 已过期"
                f"（{stale_reason}；旧快照 {packaged_sources}/{expected_sources} 源，无法确认当前是否漏转）"
            )
        elif missing_source_count > 0:
            coverage_state = "missing"
            missing_detail = f"：{'、'.join(missing_sources)}" if missing_sources else ""
            coverage_text = (
                f"近 {window_hours} 小时 [Jarvis-Sync] 源转包覆盖度 "
                f"应转 {expected_sources} 源 / 已转 {packaged_sources} 源"
                f"（缺失 {missing_source_count} 源{missing_detail}）"
            )
        elif expected_sources == 0:
            coverage_state = "zero"
            coverage_text = (
                f"近 {window_hours} 小时 [Jarvis-Sync] 源转包覆盖度 "
                f"应转 0 源 / 已转 0 源（窗口内无待转源）"
            )
        elif partial:
            coverage_state = "partial"
            coverage_text = (
                f"近 {window_hours} 小时 [Jarvis-Sync] 源转包覆盖度 "
                f"应转 {expected_sources} 源 / 已转 {packaged_sources} 源（本批标注部分未更新）"
            )
        else:
            coverage_state = "complete"
            coverage_text = (
                f"近 {window_hours} 小时 [Jarvis-Sync] 源转包覆盖度 "
                f"应转 {expected_sources} 源 / 已转 {packaged_sources} 源（无缺失）"
            )

    status_text = f"同步批次完整性：{history_text}；{coverage_text}"

    if expected_history_count == 0:
        pill_text = "历史批次 0/0 · 暂无入库"
        severity = "alert"
    elif missing_history:
        cov_suffix = (
            f" · 近{window_hours}h缺 {missing_source_count} 源" if coverage_state == "missing"
            else f" · 近{window_hours}h覆盖未提供" if coverage_state == "unprovided"
            else f" · 近{window_hours}h覆盖已过期" if coverage_state == "stale"
            else ""
        )
        pill_text = f"历史批次 {received_history_count}/{expected_history_count} 缺 {len(missing_history)} 批{cov_suffix}"
        severity = "alert"
    elif coverage_state == "missing":
        pill_text = f"历史批次 {received_history_count}/{expected_history_count} · 近{window_hours}h缺 {missing_source_count} 源"
        severity = "alert"
    elif coverage_state == "unprovided":
        pill_text = f"历史批次 {received_history_count}/{expected_history_count} · 近{window_hours}h覆盖未提供"
        severity = "warn"
    elif coverage_state == "stale":
        pill_text = f"历史批次 {received_history_count}/{expected_history_count} · 近{window_hours}h覆盖已过期"
        severity = "warn"
    elif coverage_state == "partial":
        pill_text = f"历史批次 {received_history_count}/{expected_history_count} · 近{window_hours}h部分未更新"
        severity = "warn"
    elif coverage_state == "zero":
        pill_text = f"历史批次 {received_history_count}/{expected_history_count} · 近{window_hours}h无待转源"
        severity = "ok"
    else:
        pill_text = f"批次 {received_history_count}/{expected_history_count} · 近{window_hours}h源 {packaged_sources}/{expected_sources} 无缺失"
        severity = "ok"

    return {
        "expected_history": expected_history,
        "expected_history_count": expected_history_count,
        "received_history_count": received_history_count,
        "missing_history": missing_history,
        "published_receipt_count": published_receipt_count,
        "unpublished_ingested": unpublished_ingested,
        "has_duplicate_receipt_batches": has_duplicate_receipt_batches,
        "window_hours": window_hours,
        "expected_sources": expected_sources,
        "packaged_sources": packaged_sources,
        "missing_sources": missing_sources,
        "missing_source_count": missing_source_count,
        "coverage_state": coverage_state,
        "stale_reason": stale_reason,
        "history_text": history_text,
        "coverage_text": coverage_text,
        "status_text": status_text,
        "pill_text": pill_text,
        "severity": severity,
    }
