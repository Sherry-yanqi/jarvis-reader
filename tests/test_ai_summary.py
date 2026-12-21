import unittest

from scripts.build import ai_summary, display, load, render


class AiSummaryTests(unittest.TestCase):
    def test_plain_and_unclosed_text_keep_original_rendering(self):
        for text in ("中文 & <示例> 🚀" * 40, "保留【未闭合", "空括号【】"):
            with self.subTest(text=text):
                self.assertEqual(ai_summary(text), display(text))

    def test_legacy_labels_keep_prefix_and_escape_all_text(self):
        self.assertEqual(
            ai_summary("前言&【能省什么事：<工具>】<script>【另一段】尾文"),
            '前言&amp;<p class="ai-part"><strong>【能省什么事：&lt;工具&gt;】</strong>'
            '&lt;script&gt;</p><p class="ai-part"><strong>【另一段】</strong>尾文</p>',
        )

    def test_build_three_sections_in_one_ai_card(self):
        data = load()
        data["ai_feed"].append({
            "date": data["meta"]["as_of"][:10], "id": "ai-test",
            "category": "系统优化", "title": "【示例】会议纪要",
            "summary": "【值不值用】值得【核心招数】提取待办【咱们怎么用】核对原文",
        })
        page = render(data)[0].decode()
        card = page.split('<section id="ai">')[1].split('<article id="r-ai-test">')[1].split("</article>")[0]
        self.assertIn("系统优化", card)
        self.assertIn(
            '<h3>【示例】会议纪要</h3>'
            '<p class="ai-part"><strong>【值不值用】</strong>值得</p>'
            '<p class="ai-part"><strong>【核心招数】</strong>提取待办</p>'
            '<p class="ai-part"><strong>【咱们怎么用】</strong>核对原文</p>', card,
        )
        self.assertIn(".ai-part strong{display:block", page)
