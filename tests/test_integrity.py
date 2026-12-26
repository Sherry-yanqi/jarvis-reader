import copy
import unittest
from datetime import date

from scripts.build import approvals, render
from scripts.check_reader import check_page
from scripts.integrity import summarize_integrity
from scripts.merge_update import merge
from scripts.validate import check, load
from tests.test_v21 import batch


class IntegrityTests(unittest.TestCase):
    def test_pre_confirm_build_reflects_newly_ingested_batch_without_lag(self):
        """Simulate publish.prepare() right after ingesting batch #43 before receipt #43 is appended."""
        data = copy.deepcopy(load())
        latest_bid = list(data["meta"]["batches"])[-1]
        self.assertEqual(len(data["meta"]["batches"]), 43)
        # Drop the final receipt so receipts[-1] only has 42 batches while meta.batches has 43.
        data["meta"]["receipts"].pop()
        self.assertEqual(len(data["meta"]["receipts"][-1]["batches"]), 42)
        self.assertNotIn(latest_bid, data["meta"]["receipts"][-1]["batches"])

        page = render(data)[0].decode()
        self.assertIn("已入库 43 / 43 批（已发布回执 42 批，较上次发布新增 1 批）", page)
        self.assertIn("历史批次 43/43 · 近24h覆盖未提供", page)
        self.assertNotIn("应到 42 批", page)
        self.assertNotIn("无缺失", page)
        check_page(page, data)

    def test_missing_historical_receipt_batch_is_flagged_and_rejected(self):
        data = copy.deepcopy(load())
        dropped = list(data["meta"]["batches"])[-1]
        del data["meta"]["batches"][dropped]

        page = render(data)[0].decode()
        self.assertIn(f"历史批次完整度 已入库 42 / 43 批（历史缺失：{dropped}）", page)
        self.assertIn("历史批次 42/43 缺 1 批 · 近24h覆盖未提供", page)
        self.assertIn('class="batch-pill alert"', page)
        self.assertIn('class="batch-status alert"', page)
        with self.assertRaisesRegex(ValueError, "历史同步批次缺失"):
            check_page(page, data)

    def test_current_repo_without_24h_manifest_never_claims_no_missing(self):
        data = load()
        self.assertNotIn("sync_coverage", data["meta"])
        page = render(data)[0].decode()
        self.assertIn(
            "同步批次完整性：历史批次完整度 已入库 43 / 43 批（已发布回执 43 批，全部在库）；"
            "近 24 小时 [Jarvis-Sync] 源转包覆盖度 未提供源清单（无法确认是否漏转）",
            page,
        )
        self.assertIn('<span class="batch-pill warn">历史批次 43/43 · 近24h覆盖未提供</span>', page)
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

        # 1. Complete 24h coverage (4/4) -> only case where 无缺失 is permitted.
        complete_batch = batch(
            "sync-20261226-1400",
            as_of="2026-12-26T06:00:00Z",
            partial=False,
            sync_coverage={"window_hours": 24, "expected_sources": 4, "packaged_sources": 4},
        )
        d_complete = merge(base, complete_batch, "2026-12-26T06:05:00Z")
        page_complete = render(d_complete)[0].decode()
        self.assertIn("已入库 44 / 44 批（已发布回执 43 批，较上次发布新增 1 批）", page_complete)
        self.assertIn("近 24 小时 [Jarvis-Sync] 源转包覆盖度 应转 4 源 / 已转 4 源（无缺失）", page_complete)
        self.assertIn('<span class="batch-pill">批次 44/44 · 近24h源 4/4 无缺失</span>', page_complete)
        check_page(page_complete, d_complete)

        # 2. Missing 24h sources (3/5) -> rendered as alert and rejected by check_page.
        missing_batch = batch(
            "sync-20261226-1500",
            as_of="2026-12-26T07:00:00Z",
            partial=False,
            sync_coverage={
                "window_hours": 24,
                "expected_sources": 5,
                "packaged_sources": 3,
                "missing_sources": ["sync-a", "sync-b"],
            },
        )
        d_missing = merge(d_complete, missing_batch, "2026-12-26T07:05:00Z")
        page_missing = render(d_missing)[0].decode()
        self.assertIn("应转 5 源 / 已转 3 源（缺失 2 源：sync-a、sync-b）", page_missing)
        self.assertIn('<span class="batch-pill alert">历史批次 45/45 · 近24h缺 2 源</span>', page_missing)
        self.assertNotIn("无缺失", page_missing)
        with self.assertRaisesRegex(ValueError, "源转包缺失"):
            check_page(page_missing, d_missing)

        # 3. Zero expected sources in window (0/0) -> honest zero-source display.
        zero_batch = batch(
            "sync-20261226-1600",
            as_of="2026-12-26T08:00:00Z",
            partial=False,
            sync_coverage={"window_hours": 24, "expected_sources": 0, "packaged_sources": 0},
        )
        d_zero = merge(d_missing, zero_batch, "2026-12-26T08:05:00Z")
        page_zero = render(d_zero)[0].decode()
        self.assertIn("应转 0 源 / 已转 0 源（窗口内无待转源）", page_zero)
        self.assertIn("历史批次 46/46 · 近24h无待转源", page_zero)
        check_page(page_zero, d_zero)

        # 4. Partial batch with 4/4 sources -> warn, never 无缺失.
        partial_batch = batch(
            "sync-20261226-1700",
            as_of="2026-12-26T09:00:00Z",
            partial=True,
            sync_coverage={"window_hours": 24, "expected_sources": 4, "packaged_sources": 4},
        )
        d_partial = merge(d_zero, partial_batch, "2026-12-26T09:05:00Z")
        page_partial = render(d_partial)[0].decode()
        self.assertIn("应转 4 源 / 已转 4 源（本批标注部分未更新）", page_partial)
        self.assertNotIn("无缺失", page_partial)
        check_page(page_partial, d_partial)

        # 5. Newer batch without sync_coverage clears old coverage instead of reusing stale counts.
        no_cov_batch = batch("sync-20261226-1800", as_of="2026-12-26T10:00:00Z", partial=False)
        d_cleared = merge(d_complete, no_cov_batch, "2026-12-26T10:05:00Z")
        self.assertIsNone(d_cleared["meta"]["sync_coverage"])
        page_cleared = render(d_cleared)[0].decode()
        self.assertIn("未提供源清单（无法确认是否漏转）", page_cleared)
        self.assertNotIn("无缺失", page_cleared)
        check_page(page_cleared, d_cleared)

        # 6. Late older batch without sync_coverage does not clobber newer snapshot coverage.
        late_batch = batch("sync-20261220-0001", as_of="2026-12-20T00:00:00Z")
        d_late = merge(d_complete, late_batch, "2026-12-26T10:05:00Z")
        self.assertEqual(d_late["meta"]["sync_coverage"]["expected_sources"], 4)

    def test_long_outage_marks_old_coverage_as_stale_and_never_reports_no_missing(self):
        base = load()
        cov_batch = batch(
            "sync-20261226-1400",
            as_of="2026-12-26T06:00:00Z",
            partial=False,
            sync_coverage={"window_hours": 24, "expected_sources": 4, "packaged_sources": 4},
        )
        data = merge(base, cov_batch, "2026-12-26T06:05:00Z")

        # Case A: rendered 3 days later (explicit generated timestamp).
        page_later = render(data, generated="2026-12-29T06:00:00Z")[0].decode()
        self.assertIn("已过期", page_later)
        self.assertIn("旧快照 4/4 源，无法确认当前是否漏转", page_later)
        self.assertIn('<span class="batch-pill warn">历史批次 44/44 · 近24h覆盖已过期</span>', page_later)
        self.assertNotIn("无缺失", page_later)

        # Case B: daily closing prices moved on to 2026-12-25 while sync stayed stalled at 2026-12-22.
        from datetime import datetime, timezone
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
