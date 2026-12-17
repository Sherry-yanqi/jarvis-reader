import unittest

from scripts.build import render
from scripts.validate import BANNED, check, check_content, immutable, load, text


class CleanHistoryTests(unittest.TestCase):
    def test_language(self):
        for term in BANNED:
            with self.subTest(term=term), self.assertRaisesRegex(ValueError, "禁用词"):
                text("观点" + term + "。")
        text("性价比")

    def test_source(self):
        row = dict(id="item", date="2026-12-17", title="标题", category="商业模式",
                   summary="摘要", source="https://example.org/?to=Sherry-Yanqi.GitHub.io")
        with self.assertRaisesRegex(ValueError, "循环来源"):
            check(dict(batch_id="test", as_of="2026-12-17T00:00:00Z", ai_feed=[row]), set())
        with self.assertRaisesRegex(ValueError, "循环来源"):
            check_content({"links": [{"url": row["source"]}]})

    def test_archive_and_page(self):
        data = load()
        check_content(data)
        archive = [r for r in data["research"] if "-bili-" in r["id"]
                   and "2026-11-22" <= r["date"] <= "2026-12-14"]
        self.assertEqual(len(archive), 28)
        for row in archive:
            self.assertRegex(row["fact"], "^【(观望|逢跌看[^】]*|仅作行业追踪)】历史追踪")
        page = render(data)[0].decode()
        check_content(page)
        self.assertIn("277.57 吨", page)

    def test_history_still_locked(self):
        data = load()
        data["research"][0]["title"] = "修改"
        with self.assertRaisesRegex(ValueError, "changed history"):
            immutable(load(), data)
