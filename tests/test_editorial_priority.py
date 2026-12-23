from datetime import date
import unittest
from scripts.build import dedup_and_prioritize_ai, source_tier, render
from scripts.validate import load


class EditorialTests(unittest.TestCase):
    def setUp(self):
        self.row = dict(id="a", date="2026-12-22", source="https://example.org", title="唯一主攻", summary="候选")
        self.rule = dict(ids=["a","b"], status="active", title="测试", date="2026-12-22",
                         until="2026-12-23", basis="事实", next="复核", stop="过期")

    def test_priority_comes_from_plan_only_and_expires(self):
        plan = {"decisions": [self.rule]}
        cards = [self.row,dict(self.row,id="b"),dict(self.row,id="c")]
        active, other, _ = dedup_and_prioritize_ai(cards, date(2026,12,22), plan)
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["_aliases"], ["b"])
        self.assertEqual(other[0]["id"], "c")
        self.assertFalse(dedup_and_prioritize_ai(cards, date(2026,12,24), plan)[0])
        self.assertNotIn("_aliases",self.row)

    def test_conflicting_decisions_fail_closed(self):
        plan = {"decisions":[self.rule,dict(self.rule,ids=["c"])]}
        with self.assertRaisesRegex(ValueError, "multiple current"):
            dedup_and_prioritize_ai([self.row],date(2026,12,22),plan)

    def test_sources_and_empty_manifest(self):
        self.assertEqual(source_tier(dict(self.row,source="https://www.sec.gov/news")), "一手公告")
        self.assertEqual(source_tier(dict(self.row,source="https://other.example/sec.gov")), "来源待核")
        data = load()
        data["meta"]["receipts"] = []
        html = render(data)[0].decode()
        self.assertNotIn("0/0 无缺失", html)
        self.assertIn("缺少发布清单", html)
