import re
import unittest

from scripts.build import card, company, render
from scripts.merge_update import merge
from scripts.migrate import baseline
from tests.test_v21 import T, article, batch


class Reader(unittest.TestCase):
    def test_retained_highlights_and_archive(self):
        rows = [article(f"news-{i}", "2027-01-01") for i in range(51)]
        data = merge(baseline(), batch(as_of="2027-01-01T12:00:00Z", research=rows, highlights=["news-0"]), T)
        for fields in ({}, {"highlights": []}):
            updated = merge(data, batch("next", as_of=T, **fields), T)
            self.assertEqual(updated["meta"]["highlights"], ["news-0"])
            page = render(updated)[0].decode()
            self.assertEqual(page.count('id="r-news-0"'), 1)
            feed = page.split('<details id="research">')[1].split("</section>")[0]
            latest, archive = feed.split("<details><summary>查看更多历史投研（其余 30 条）</summary>")
            self.assertEqual(latest.count("<article "), 20)
            self.assertEqual(archive.count("<article "), 30)
            self.assertIn('id="r-news-31"', latest)
            self.assertIn('id="r-news-30"', archive)
            self.assertIn('id="r-news-0"', archive)
            # All 51 retained rows have exactly one destination across cards and archive.
            ids = re.findall(r'id="r-(news-\d+)"', page)
            self.assertEqual(len(ids), 51)
            self.assertEqual(len(set(ids)), 51)
            self.assertEqual(set(ids), {r["id"] for r in rows})
            self.assertEqual(feed.count("<article "), 50)

    def test_full_text_and_labels(self):
        long = "长文" * 250 + "&结尾"
        escaped = long.replace("&", "&amp;")
        row = dict(article("test", T[:10]), title=long, fact="二手视频口述" + long,
                   meaning=long, condition=long)
        html = card(row, {"wl-cmb": long}, False)
        self.assertEqual(html.count(escaped), 5)
        self.assertIn("二手转述 · 原件待核", html)
        self.assertIn("二手转述 · 原件待核", card(dict(row, title="B站闭门会", fact="正文"), {}, False))
        idea = dict(row, category="内容选题", source="", summary=long)
        self.assertIn("原创选题", card(idea, {}, True))
        self.assertIn("来源未知", card(dict(idea, category="商业模式"), {}, True))
        self.assertIn("原始来源", card(dict(idea, source=row["source"]), {}, True))

    def test_company_timeline(self):
        data = baseline()
        long = "完整" * 200 + "结尾"
        pool = dict(id="wl-cmb", name="招行", business=long, indicator=long, redline=long,
                    updates=[dict(date="2026-12-03", detail=long)])
        data["research"] = [dict(article(str(i), f"2026-12-0{i}"), title=f"报告{i}")
                            for i in (1, 2, 4, 6)]
        data["observations"] = [dict(company="wl-cmb", disclosed_at="2026-12-05T00:00:00Z",
                                     metric="收入", value=1, unit="亿元", period="Q3",
                                     stage="final", source="https://example.org")]
        html = company(pool, data, [])
        self.assertEqual(html.count(long), 4)
        timeline = html.split("近期节点")[1]
        self.assertEqual(timeline.count("<small>"), 5)
        self.assertNotIn("报告1", timeline)
        positions = [timeline.index(x) for x in ("报告6", "指标/公告", "报告4", long, "报告2")]
        self.assertEqual(positions, sorted(positions))
