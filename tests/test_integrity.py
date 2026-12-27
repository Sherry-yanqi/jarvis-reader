import copy
import unittest
from datetime import date, datetime, timedelta, timezone

from scripts.build import approvals, render
from scripts.check_reader import check_page
from scripts.integrity import summarize_integrity
from scripts.merge_update import merge
from scripts.validate import check, load
from tests.test_v21 import batch


def _utc_iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _base_as_of(data):
    return datetime.fromisoformat(data["meta"]["as_of"].replace("Z", "+00:00")).astimezone(timezone.utc)


class IntegrityTests(unittest.TestCase):
    def test_pre_confirm_build_reflects_newly_ingested_batch_without_lag(self):
        """Simulate publish.prepare() right after ingesting the latest batch before its receipt is appended."""
        data = copy.deepcopy(load())
        data["meta"].pop("sync_coverage", None)
        base_count = len(data["meta"]["batches"])
        self.assertGreater(base_count, 1)
        latest_bid = list(data["meta"]["batches"])[-1]
        # Multiple publishes may acknowledge the same batch.
        while latest_bid in data["meta"]["receipts"][-1]["batches"]:
            data["meta"]["receipts"].pop()
        prev_receipt_count = len(dict.fromkeys(data["meta"]["receipts"][-1]["batches"]))
        delta = base_count - prev_receipt_count
        self.assertGreaterEqual(delta, 1)
        self.assertNotIn(latest_bid, data["meta"]["receipts"][-1]["batches"])

        page = render(data)[0].decode()
        self.assertIn(
            f"已入库 {base_count} / {base_count} 批（已发布回执 {prev_receipt_count} 批，较上次发布新增 {delta} 批）",
            page,
        )
        self.assertIn(f"历史批次 {base_count}/{base_count} · 近24h覆盖未提供", page)
        self.assertNotIn(f"应到 {prev_receipt_count} 批", page)
        self.assertNotIn("无缺失", page)
        check_page(page, data)

    def test_missing_historical_receipt_batch_is_flagged_and_rejected(self):
        data = copy.deepcopy(load())
        data["meta"].pop("sync_coverage", None)
        base_count = len(data["meta"]["batches"])
        dropped = list(data["meta"]["batches"])[-1]
        del data["meta"]["batches"][dropped]

        page = render(data)[0].decode()
        self.assertIn(f"历史批次完整度 已入库 {base_count - 1} / {base_count} 批（历史缺失：{dropped}）", page)
        self.assertIn(f"历史批次 {base_count - 1}/{base_count} 缺 1 批 · 近24h覆盖未提供", page)
        self.assertIn('class="batch-pill alert"', page)
        self.assertIn('class="batch-status alert"', page)
        with self.assertRaisesRegex(ValueError, "历史同步批次缺失"):
            check_page(page, data)

    def test_current_repo_without_24h_manifest_never_claims_no_missing(self):
        real_data = load()
        real_page = render(real_data)[0].decode()
        check_page(real_page, real_data)

        data = copy.deepcopy(real_data)
        data["meta"].pop("sync_coverage", None)
        base_count = len(data["meta"]["batches"])
        receipt_count = len(dict.fromkeys(data["meta"]["receipts"][-1]["batches"]))
        page = render(data)[0].decode()
        if base_count == receipt_count:
            expected_history = f"已入库 {base_count} / {base_count} 批（已发布回执 {receipt_count} 批，全部在库）"
        else:
            expected_history = (
                f"已入库 {base_count} / {base_count} 批"
                f"（已发布回执 {receipt_count} 批，较上次发布新增 {base_count - receipt_count} 批）"
            )
        self.assertIn(
            f"同步批次完整性：历史批次完整度 {expected_history}；"
            "近 24 小时 [Jarvis-Sync] 源转包覆盖度 未提供源清单（无法确认是否漏转）",
            page,
        )
        self.assertIn(f'<span class="batch-pill warn">历史批次 {base_count}/{base_count} · 近24h覆盖未提供</span>', page)
        self.assertNotIn("无缺失", page)
        check_page(page, data)

    def test_protocol_accepts_optional_sync_coverage_and_keeps_legacy_compatible(self):
        companies = {c["id"] for c in load()["companies"] if c.get("active", True)}
        legacy = batch("legacy-01", as_of="2026-12-26T06:00:00Z")
        check(legacy, companies)

        with_cov = batch(
            "cov-01",
            as_of="2026-12-26T06:00:00Z",
            sync_coverage={
                "window_hours": 24,
                "expected_sources": 5,
                "packaged_sources": 4,
                "missing_sources": ["sync-20261226-0900"],
                "as_of": "2026-12-26T05:55:00Z",
            },
        )
        check(with_cov, companies)

        invalid_payloads = [
            {"expected_sources": 3},
            {"expected_sources": -1, "packaged_sources": 0},
            {"expected_sources": 3, "packaged_sources": 4},
            {"expected_sources": True, "packaged_sources": 0},
            {"expected_sources": 3, "packaged_sources": 3, "window_hours": 0},
            {"expected_sources": 3, "packaged_sources": 3, "window_hours": 200},
            {"expected_sources": 3, "packaged_sources": 3, "missing_sources": ["extra"]},
            {"expected_sources": 3, "packaged_sources": 1, "missing_sources": ["a", "a"]},
            {"expected_sources": 3, "packaged_sources": 2, "missing_sources": ["user@example.org"]},
            {"expected_sources": 3, "packaged_sources": 3, "as_of": "2026-12-26T06:00:01Z"},
            {"expected_sources": 3, "packaged_sources": 3, "unknown": 1},
        ]
        for cov in invalid_payloads:
            with self.subTest(cov=cov), self.assertRaises(ValueError):
                check(batch("bad", as_of="2026-12-26T06:00:00Z", sync_coverage=cov), companies)

    def test_merge_and_render_24h_coverage_complete_missing_zero_partial_and_cleared(self):
        base = load()
        base_count = len(base["meta"]["batches"])
        receipt_count = len(dict.fromkeys(base["meta"]["receipts"][-1]["batches"]))
        t0 = _base_as_of(base)

        # 1. Complete 24h coverage (4/4) -> only case where 无缺失 is permitted.
        t1 = t0 + timedelta(hours=1)
        complete_batch = batch(
            "sync-test-cov-complete",
            as_of=_utc_iso(t1),
            partial=False,
            sync_coverage={"window_hours": 24, "expected_sources": 4, "packaged_sources": 4},
        )
        d_complete = merge(base, complete_batch, _utc_iso(t1 + timedelta(minutes=5)))
        page_complete = render(d_complete)[0].decode()
        n1 = base_count + 1
        self.assertIn(
            f"已入库 {n1} / {n1} 批（已发布回执 {receipt_count} 批，较上次发布新增 {n1 - receipt_count} 批）",
            page_complete,
        )
        self.assertIn("近 24 小时 [Jarvis-Sync] 源转包覆盖度 应转 4 源 / 已转 4 源（无缺失）", page_complete)
        self.assertIn(f'<span class="batch-pill">批次 {n1}/{n1} · 近24h源 4/4 无缺失</span>', page_complete)
        check_page(page_complete, d_complete)

        # 2. Missing 24h sources (3/5) -> rendered as alert and rejected by check_page.
        t2 = t0 + timedelta(hours=2)
        missing_batch = batch(
            "sync-test-cov-missing",
            as_of=_utc_iso(t2),
            partial=False,
            sync_coverage={
                "window_hours": 24,
                "expected_sources": 5,
                "packaged_sources": 3,
                "missing_sources": ["sync-a", "sync-b"],
            },
        )
        d_missing = merge(d_complete, missing_batch, _utc_iso(t2 + timedelta(minutes=5)))
        page_missing = render(d_missing)[0].decode()
        n2 = base_count + 2
        self.assertIn("应转 5 源 / 已转 3 源（缺失 2 源：sync-a、sync-b）", page_missing)
        self.assertIn(f'<span class="batch-pill alert">历史批次 {n2}/{n2} · 近24h缺 2 源</span>', page_missing)
        self.assertNotIn("无缺失", page_missing)
        with self.assertRaisesRegex(ValueError, "源转包缺失"):
            check_page(page_missing, d_missing)

        # 3. Zero expected sources in window (0/0) -> honest zero-source display.
        t3 = t0 + timedelta(hours=3)
        zero_batch = batch(
            "sync-test-cov-zero",
            as_of=_utc_iso(t3),
            partial=False,
            sync_coverage={"window_hours": 24, "expected_sources": 0, "packaged_sources": 0},
        )
        d_zero = merge(d_missing, zero_batch, _utc_iso(t3 + timedelta(minutes=5)))
        page_zero = render(d_zero)[0].decode()
        n3 = base_count + 3
        self.assertIn("应转 0 源 / 已转 0 源（窗口内无待转源）", page_zero)
        self.assertIn(f"历史批次 {n3}/{n3} · 近24h无待转源", page_zero)
        check_page(page_zero, d_zero)

        # 4. Partial batch with 4/4 sources -> warn, never 无缺失.
        t4 = t0 + timedelta(hours=4)
        partial_batch = batch(
            "sync-test-cov-partial",
            as_of=_utc_iso(t4),
            partial=True,
            sync_coverage={"window_hours": 24, "expected_sources": 4, "packaged_sources": 4},
        )
        d_partial = merge(d_zero, partial_batch, _utc_iso(t4 + timedelta(minutes=5)))
        page_partial = render(d_partial)[0].decode()
        self.assertIn("应转 4 源 / 已转 4 源（本批标注部分未更新）", page_partial)
        self.assertNotIn("无缺失", page_partial)
        check_page(page_partial, d_partial)

        # 5. Newer batch without sync_coverage clears old coverage instead of reusing stale counts.
        t5 = t0 + timedelta(hours=5)
        no_cov_batch = batch("sync-test-cov-cleared", as_of=_utc_iso(t5), partial=False)
        d_cleared = merge(d_complete, no_cov_batch, _utc_iso(t5 + timedelta(minutes=5)))
        self.assertIsNone(d_cleared["meta"]["sync_coverage"])
        page_cleared = render(d_cleared)[0].decode()
        self.assertIn("未提供源清单（无法确认是否漏转）", page_cleared)
        self.assertNotIn("无缺失", page_cleared)
        check_page(page_cleared, d_cleared)

        # 6. Late older batch without sync_coverage does not clobber newer snapshot coverage.
        late_batch = batch("sync-20261220-0001", as_of="2026-12-20T00:00:00Z")
        d_late = merge(d_complete, late_batch, _utc_iso(t5 + timedelta(minutes=5)))
        self.assertEqual(d_late["meta"]["sync_coverage"]["expected_sources"], 4)

    def test_long_outage_marks_old_coverage_as_stale_and_never_reports_no_missing(self):
        base = load()
        base_count = len(base["meta"]["batches"])
        t0 = _base_as_of(base)
        t1 = t0 + timedelta(hours=1)
        cov_batch = batch(
            "sync-test-cov-outage",
            as_of=_utc_iso(t1),
            partial=False,
            sync_coverage={"window_hours": 24, "expected_sources": 4, "packaged_sources": 4},
        )
        data = merge(base, cov_batch, _utc_iso(t1 + timedelta(minutes=5)))
        n1 = base_count + 1

        # Case A: rendered 3 days later (explicit generated timestamp).
        page_later = render(data, generated=_utc_iso(t1 + timedelta(days=3)))[0].decode()
        self.assertIn("已过期", page_later)
        self.assertIn("旧快照 4/4 源，无法确认当前是否漏转", page_later)
        self.assertIn(f'<span class="batch-pill warn">历史批次 {n1}/{n1} · 近24h覆盖已过期</span>', page_later)
        self.assertNotIn("无缺失", page_later)

        # Case B: daily closing prices moved on to 2026-12-25 while sync stayed stalled at 2026-12-22.
        from scripts.fetch_prices import quote_from_bars
        stalled_data = copy.deepcopy(data)
        stalled_data["meta"]["as_of"] = "2026-12-22T06:00:00Z"
        stalled_data["meta"]["sync_coverage"]["as_of"] = "2026-12-22T06:00:00Z"
        stale_prices = {
            "sh600036": quote_from_bars(
                "sh600036",
                [("2026-12-24", 41.5), ("2026-12-25", 42.0)],
                "fixture",
                datetime(2026, 12, 25, 9, tzinfo=timezone.utc),
            )
        }
        page_price_ahead = render(stalled_data, prices=stale_prices)[0].decode()
        self.assertIn("落后于行情日 2026-12-25", page_price_ahead)
        self.assertIn("无法确认当前是否漏转", page_price_ahead)
        self.assertNotIn("无缺失", page_price_ahead)
        check_page(page_price_ahead, stalled_data, prices=stale_prices)

    def test_first_publish_with_empty_receipts_and_empty_batches(self):
        meta_first = {"batches": {"first": {"hash": "h", "accepted_at": "2026-12-26T06:00:00Z"}}, "receipts": []}
        info_first = summarize_integrity(meta_first)
        self.assertEqual(info_first["expected_history_count"], 1)
        self.assertEqual(info_first["received_history_count"], 1)
        self.assertIn("已入库 1 / 1 批（已发布回执 0 批，较上次发布新增 1 批）", info_first["status_text"])

        meta_empty = {"batches": {}, "receipts": []}
        info_empty = summarize_integrity(meta_empty)
        self.assertEqual(info_empty["severity"], "alert")
        self.assertIn("暂无已入库批次（0 / 0 批）", info_empty["status_text"])
        html = approvals([], dict(load(), meta=dict(load()["meta"], batches={}, receipts=[])), {}, date(2026, 12, 26))
        self.assertIn("暂无已入库批次（0 / 0 批）", html)
