import copy
import re
import unittest
from datetime import date, datetime, timezone

from scripts.build import card, core_research, render
from scripts.content_p0 import (
    count_duplicate_metric_cards,
    dedup_research_rows,
    resolve_change_type,
    resolve_published_at,
    resolve_verified,
)
from scripts.fetch_prices import quote_from_bars
from scripts.merge_update import merge
from scripts.validate import check, load
from tests.test_v21 import O, P, article, batch


class ContentP0Tests(unittest.TestCase):
    def setUp(self):
        self.data = load()
        self.companies = {c["id"] for c in self.data["companies"] if c.get("active", True)}

    def test_p0_1_one_page_decision_sheet_and_bottom_tech_status(self):
        page = render(self.data)[0].decode()
        today_sec = page.split('<section id="today">', 1)[1].split("</section>", 1)[0]
        header_sec = page.split("<header>", 1)[1].split("</header>", 1)[0]
        footer_sec = page.split("<footer>", 1)[1].split("</footer>", 1)[0]

        # Five fixed blocks in exact order
        blocks = re.findall(r'data-block="([^"]+)"', today_sec)
        self.assertEqual(
            blocks,
            ["must-read", "actionable", "do-not-touch", "conclusion-changes", "catalysts-7d"],
        )
        for heading_text in ("今日必须看（最多 3 条）", "可动手", "明确别碰", "结论变更", "未来 7 天催化剂"):
            self.assertIn(heading_text, today_sec)

        # Must-read capped at <= 3 items, each carrying 结论 / 证据数字 / 动作 / 失效线
        must_block = today_sec.split('data-block="must-read"', 1)[1].split('data-block="actionable"', 1)[0]
        items = re.split(r'<div class="ds-item(?:\s|")', must_block)[1:]
        self.assertTrue(1 <= len(items) <= 3)
        for item in items:
            for field in ("<em>结论</em>", "<em>证据数字</em>", "<em>动作</em>", "<em>失效线</em>"):
                self.assertIn(field, item)

        # Empty blocks show concise 无新动作 + reason rather than empty placeholder cards
        self.assertIn("无新动作：", today_sec)

        # Technical integrity status folded in footer, not competing in header or decision sheet
        self.assertNotIn("同步批次完整性", header_sec)
        self.assertNotIn("batch-pill", header_sec)
        self.assertNotIn("同步批次完整性", today_sec)
        self.assertIn('<details class="tech-status">', footer_sec)
        self.assertIn("同步批次完整性", footer_sec)

    def test_p0_1_must_read_cap_and_7d_catalysts(self):
        data = copy.deepcopy(self.data)
        day = "2026-12-27"
        at = "2026-12-27T12:00:00Z"
        many = [
            dict(
                article(f"p0-must-{i}", day),
                title=f"行业专题更新 {i}",
                change_type="新事实",
                active_conclusion=f"核心结论 {i}",
                invalidation_line=f"失效条件 {i}",
                next_check_date="2026-12-30" if i == 0 else "2027-01-20",
                companies=[],
            )
            for i in range(6)
        ]
        merged = merge(data, batch("sync-p0-cap", as_of=at, research=many), at)
        page = render(merged)[0].decode()
        today_sec = page.split('<section id="today">', 1)[1].split("</section>", 1)[0]
        must_block = today_sec.split('data-block="must-read"', 1)[1].split('data-block="actionable"', 1)[0]
        self.assertEqual(len(re.findall(r'<div class="ds-item(?:\s|")', must_block)), 3)

        cat_block = today_sec.split('data-block="catalysts-7d"', 1)[1].split('<details class="approval-drawer">', 1)[0]
        self.assertIn("2026-12-30", cat_block)
        self.assertNotIn("2027-01-20", cat_block)

    def test_p0_2_four_change_types_and_archive_sinking(self):
        data = copy.deepcopy(self.data)
        day = "2026-12-27"
        at = "2026-12-27T12:00:00Z"
        rows = [
            dict(
                article("p0-chg-none", day),
                title="常规周度综述无变化",
                change_type="无变化",
                companies=[],
            ),
            dict(
                article("p0-chg-null", day),
                title="空变化归档条目",
                change_type=None,
                companies=[],
            ),
            dict(
                article("p0-chg-concl", day),
                title="行业结论上调触发变更",
                change_type="结论变更",
                active_conclusion="由观望上调为分批跟踪",
                invalidation_line="订单增速低于 15% 失效",
                companies=[],
            ),
            dict(
                article("p0-chg-price", day),
                title="价格触发行业买点",
                change_type="price_trigger",
                trigger_price="40–43 元",
                active_conclusion="价格触及分批买点",
                invalidation_line="基本面转负失效",
                companies=[],
            ),
            dict(
                article("p0-chg-red", day),
                title="红线临近高溢价风险",
                change_type="redline_near",
                active_conclusion="溢价超 20% 远离",
                invalidation_line="溢价高于 15% 坚决不碰",
                companies=[],
            ),
        ]
        ai_rows = [
            dict(
                id="p0-ai-none",
                date=day,
                title="日常工具无变化记录",
                category="系统优化",
                summary="常规维护记录。",
                source="https://example.org/ai-none",
                change_type="none",
            )
        ]
        merged = merge(data, batch("sync-p0-chg", as_of=at, research=rows, ai_feed=ai_rows), at)
        page = render(merged)[0].decode()
        today_sec = page.split('<section id="today">', 1)[1].split("</section>", 1)[0]
        decision_sheet = today_sec.split('<details class="approval-drawer">', 1)[0]

        # No-change items must NEVER enter the daily front screen decision sheet
        self.assertNotIn("常规周度综述无变化", decision_sheet)
        self.assertNotIn("空变化归档条目", decision_sheet)

        # Active change types route to the proper decision blocks
        concl_block = decision_sheet.split('data-block="conclusion-changes"', 1)[1].split('data-block="catalysts-7d"', 1)[0]
        action_block = decision_sheet.split('data-block="actionable"', 1)[1].split('data-block="do-not-touch"', 1)[0]
        dnt_block = decision_sheet.split('data-block="do-not-touch"', 1)[1].split('data-block="conclusion-changes"', 1)[0]
        self.assertIn("行业结论上调触发变更", concl_block)
        self.assertIn("价格触发行业买点", action_block)
        self.assertIn("红线临近高溢价风险", dnt_block)

        # No-change research & ai cards sink into archive-pool
        res_sec = page.split('<section id="research">', 1)[1].split("</section>", 1)[0]
        self.assertIn('<details class="archive-pool">', res_sec)
        archive_part = res_sec.split('<details class="archive-pool">', 1)[1]
        self.assertIn("p0-chg-none", archive_part)
        self.assertIn("p0-chg-null", archive_part)

        ai_sec = page.split('<section id="ai">', 1)[1].split("</section>", 1)[0]
        self.assertIn('<details class="archive-pool">', ai_sec)
        self.assertIn("p0-ai-none", ai_sec.split('<details class="archive-pool">', 1)[1])

    def test_p0_3_source_tiers_first_line_and_clue_pool_isolation(self):
        # Verify real 2026-12-26 data keeps all unverified B站 cards out of top 5 core research
        page = render(self.data)[0].decode()
        res_sec = page.split('<section id="research">', 1)[1].split("</section>", 1)[0]
        self.assertIn('<div class="tier-counts">', res_sec)
        for tier_label in ("一手公告", "机构研报", "二手转述", "未核实"):
            self.assertIn(tier_label, res_sec.split('<div class="tier-counts">', 1)[1].split("</div>", 1)[0])

        primary_part = res_sec.split('<details class="clue-pool">', 1)[0]
        clue_part = res_sec.split('<details class="clue-pool">', 1)[1]
        top_articles = re.findall(r'<article id="([^"]+)"[^>]*>.*?<div class="meta-row">(.*?)</div>', primary_part, re.S)
        self.assertGreaterEqual(len(top_articles), 5)
        for aid, meta_html in top_articles[:5]:
            self.assertNotIn("二手转述 · 原件待核", meta_html, aid)
            self.assertIn("来源：", meta_html, aid)
            self.assertIn("原发日期", meta_html, aid)
            self.assertRegex(meta_html, r">(?:已核|未核)<", aid)

        # Real 2026-12-26 B站 cards live inside clue-pool and never state oral win-rate/target-price as conclusion
        for bili_id in ("res-20261226-laura-wang-review", "res-20261226-bili-rare-earth", "res-20261226-bili-goldman-cn-review"):
            self.assertIn(f'id="r-{bili_id}"', clue_part)
            self.assertNotIn(f'id="r-{bili_id}"', primary_part)
        self.assertIn("二手线索（未核原件，口述不作结论）", clue_part)

        # Verify sorting & promotion exception: verified or conclusion-changing second-hand gets promoted
        data = copy.deepcopy(self.data)
        day = "2026-12-27"
        at = "2026-12-27T12:00:00Z"
        test_rows = [
            dict(
                article("p0-t-unver-bili", day),
                title="B站闭门会：未经核实口述目标价",
                source="https://www.bilibili.com/video/BV1test001",
                source_tier="second_hand",
                verified=False,
                change_type="new_fact",
                companies=[],
            ),
            dict(
                article("p0-t-ver-bili", day),
                title="B站闭门会：已核一手原件结论",
                source="https://www.bilibili.com/video/BV1test002",
                source_tier="二手转述",
                verified=True,
                change_type="新事实",
                companies=[],
            ),
            dict(
                article("p0-t-inst", day),
                title="机构研报深度拆解",
                source="https://example.org/inst-report",
                source_tier="institutional",
                published_at="2026-12-26",
                verified=True,
                change_type="新事实",
                companies=[],
            ),
            dict(
                article("p0-t-first", day),
                title="交易所一手公告原文",
                source="https://www.cninfo.com.cn/new/disclosure/detail?id=1",
                source_tier="first_hand",
                published_at="2026-12-27",
                verified=True,
                change_type="新事实",
                companies=[],
            ),
        ]
        merged = merge(data, batch("sync-p0-tier", as_of=at, research=test_rows), at)
        page2 = render(merged)[0].decode()
        res2 = page2.split('<section id="research">', 1)[1].split("</section>", 1)[0]
        pri2 = res2.split('<details class="clue-pool">', 1)[0]
        clue2 = res2.split('<details class="clue-pool">', 1)[1]

        self.assertIn('id="r-p0-t-unver-bili"', clue2)
        self.assertNotIn('id="r-p0-t-unver-bili"', pri2)
        self.assertIn('id="r-p0-t-ver-bili"', pri2)
        self.assertIn("二手转述 · 已核一手", pri2)
        # Same-day order: 一手公告 before 机构研报 before 已核二手
        self.assertLess(pri2.index('id="r-p0-t-first"'), pri2.index('id="r-p0-t-inst"'))
        self.assertLess(pri2.index('id="r-p0-t-inst"'), pri2.index('id="r-p0-t-ver-bili"'))

    def test_p0_4_real_data_dedup_nasdaq_and_robot_chain(self):
        core = [r for r in reversed(self.data["research"]) if core_research(r)][:50]
        deduped = dedup_research_rows(core)
        self.assertEqual(count_duplicate_metric_cards(deduped), 0)

        page = render(self.data)[0].decode()
        res_sec = page.split('<section id="research">', 1)[1].split("</section>", 1)[0]

        # Nasdaq QDII: only 20.33% official NAV active card remains; 20.25% estimation demoted as 已被取代 footnote
        self.assertEqual(res_sec.count('<article id="r-res-20261226-nasdaq-qdii-premium"'), 1)
        self.assertEqual(res_sec.count('<article id="r-res-20261225-nasdaq-qdii-premium"'), 0)
        nasdaq_card = res_sec.split('<article id="r-res-20261226-nasdaq-qdii-premium"', 1)[1].split("</article>", 1)[0]
        self.assertIn("20.33%", nasdaq_card)
        self.assertIn("20.25%", nasdaq_card)
        self.assertIn("已被取代", nasdaq_card)
        self.assertIn('id="r-res-20261225-nasdaq-qdii-premium"', nasdaq_card)

        # Robot evidence chain: almanac + cooling ledger + harmonic orders merged into ONE active card
        robot_cards = [
            r for r in deduped
            if (r.get("accepted_at") or r["date"])[:10] == "2026-12-26"
            and r.get("topic_key") == "robotics-evidence-chain"
        ]
        self.assertEqual(len(robot_cards), 1)
        self.assertIn("合并证据链", res_sec)
        for dim in ("叙事", "订单", "降温公告", "结论是否变更"):
            self.assertIn(f"<em>{dim}</em>", res_sec)

    def test_p0_4_explicit_metric_topic_and_superseded_by_merge(self):
        day = "2026-12-27"
        at = "2026-12-27T12:00:00Z"
        rows = [
            dict(
                article("m-est", day),
                title="纳指估算溢价 20.1%",
                fact="估算溢价约 20.1%。",
                metric_key="etf-513100-prem",
                source_tier="机构研报",
                verified=False,
                companies=[],
            ),
            dict(
                article("m-off", day),
                title="纳指官方净值溢价 20.4%",
                fact="官方净值计算溢价约 20.4%。",
                metric_key="etf-513100-prem",
                source_tier="一手公告",
                verified=True,
                companies=[],
            ),
            dict(
                article("t-1", day),
                title="机器人上游叙事",
                topic_key="robot-chain-test",
                companies=[],
            ),
            dict(
                article("t-2", day),
                title="机器人降温公告",
                topic_key="robot-chain-test",
                source="https://www.cninfo.com.cn/new/disclosure/detail?id=9",
                source_tier="一手公告",
                companies=[],
            ),
            dict(
                article("s-old", day),
                title="旧版估算口径",
                superseded_by="s-new",
                companies=[],
            ),
            dict(
                article("s-new", day),
                title="新版官方口径",
                companies=[],
            ),
        ]
        deduped = dedup_research_rows(rows)
        self.assertEqual(count_duplicate_metric_cards(deduped), 0)
        ids = {r["id"] for r in deduped}
        self.assertEqual(ids, {"m-off", "t-2", "s-new"})
        m_card = next(r for r in deduped if r["id"] == "m-off")
        self.assertIn("m-est", m_card["_aliases"])
        self.assertEqual(m_card["_merged_footnotes"][0]["status"], "已被取代")

        merged = merge(copy.deepcopy(self.data), batch("sync-p0-dedup", as_of=at, research=rows), at)
        page = render(merged)[0].decode()
        self.assertIn('id="r-m-off"', page)
        self.assertNotIn('<article id="r-m-est"', page)
        self.assertNotIn('<article id="r-s-old"', page)

    def test_composite_card_all_ten_fields_and_strict_validation(self):
        day = "2026-12-27"
        at = "2026-12-27T12:00:00Z"
        full_card = dict(
            article("comp-01", day),
            companies=[],
            source_tier="一手公告",
            published_at="2026-12-26",
            original_date="2026-12-26",
            verified=True,
            change_type="结论变更",
            active_conclusion="盈利质量修复，进入右侧观察",
            conflict_resolution="以巨潮正式年报为准，作废媒体估算",
            trigger_price="40–43 元",
            invalidation_line="毛利率跌破 20% 即刻失效",
            next_check_date="2026-12-30",
            conclusion_history=[
                {
                    "date": "2026-12-20",
                    "previous": "暂缓观察",
                    "conclusion": "右侧分批跟踪",
                    "reason": "三季报现金流转正",
                    "source": "https://www.cninfo.com.cn/new/disclosure/detail?id=88",
                }
            ],
            topic_key="comp-topic",
            metric_key="comp-metric",
            footnotes=[
                "补充说明文本",
                {
                    "id": "old-est-1",
                    "date": "2026-12-25",
                    "label": "旧估算口径",
                    "note": "估算口径已被正式公告取代",
                    "source": "https://example.org/old",
                    "status": "已被取代",
                },
            ],
        )
        full_ai = dict(
            id="comp-ai-01",
            date=day,
            title="AI 复合卡测试",
            category="系统优化",
            summary="【值不值用】值得尝试",
            source="https://example.org/ai-comp",
            source_tier="institutional",
            published_at="2026-12-26",
            verified=True,
            change_type="new_fact",
            active_conclusion="可小范围试点",
            conflict_resolution="以官方文档为准",
            trigger_price=99.5,
            invalidation_line="转化率低于 5% 停做",
            next_check_date="2027-01-02",
        )
        full_obs = dict(
            O,
            id="comp-obs-01",
            disclosed_at="2026-12-27T10:00:00Z",
            source_tier="一手公告",
            published_at="2026-12-27",
            verified=True,
            change_type="新事实",
            metric_key="cmb-nim-2026q4",
            topic_key="cmb-earnings",
        )
        b = batch("sync-comp-01", as_of=at, research=[full_card], ai_feed=[full_ai], observations=[full_obs])
        check(b, self.companies)
        merged = merge(copy.deepcopy(self.data), b, at)
        page = render(merged)[0].decode()

        rendered_card = page.split('<article id="r-comp-01"', 1)[1].split("</article>", 1)[0]
        for expected in (
            "来源：一手公告",
            "原发日期 2026-12-26",
            ">已核<",
            ">结论变更<",
            "盈利质量修复，进入右侧观察",
            "40–43 元",
            "毛利率跌破 20% 即刻失效",
            "2026-12-30",
            "以巨潮正式年报为准，作废媒体估算",
            "结论变更记录（1 条）",
            "三季报现金流转正",
            "估算口径已被正式公告取代",
        ):
            self.assertIn(expected, rendered_card)

        # Negative validation checks
        bad_cases = [
            dict(full_card, source_tier="未知等级"),
            dict(full_card, source_tier="未核实", verified=True),
            dict(full_card, verified="yes"),
            dict(full_card, published_at="2026-12-28", original_date="2026-12-28"),
            dict(full_card, published_at="2026-12-25", original_date="2026-12-26"),
            dict(full_card, change_type="随便分类"),
            dict(full_card, trigger_price=True),
            dict(full_card, trigger_price=float("nan")),
            dict(full_card, next_check_date="2026-13-40"),
            dict(full_card, active_conclusion="我的持仓加仓"),
            dict(full_card, invalidation_line="联系 test@example.org"),
            dict(full_card, superseded_by="comp-01"),
            dict(full_card, topic_key="bad key with spaces"),
            dict(full_card, conclusion_history=[{"date": "2026-12-28", "conclusion": "未来日期"}]),
            dict(full_card, conclusion_history=[{"date": "2026-12-20", "conclusion": "ok", "source": "https://sherry-yanqi.github.io/x"}]),
            dict(full_card, conclusion_history=[{"date": "2026-12-20", "conclusion": "ok", "unknown": "x"}]),
            dict(full_card, footnotes=[{"note": "ok", "status": "非法状态"}]),
            dict(full_card, footnotes=[{"note": "ok", "unknown": 1}]),
        ]
        for bad_row in bad_cases:
            with self.subTest(bad_row=bad_row), self.assertRaises(ValueError):
                check(batch("bad-comp", as_of=at, research=[bad_row]), self.companies)

        # Predictions must STILL reject published_at (forged clock guard)
        with self.assertRaises(ValueError):
            check(batch("bad-pred", as_of=at, predictions=[dict(P, published_at="2026-12-26")]), self.companies)

    def test_backward_compatibility_legacy_batch_without_new_fields(self):
        legacy_at = "2026-12-27T12:00:00Z"
        legacy_row = article("legacy-res-01", "2026-12-27")
        legacy_batch = batch("sync-legacy-compat", as_of=legacy_at, research=[legacy_row])
        check(legacy_batch, self.companies)
        merged = merge(copy.deepcopy(self.data), legacy_batch, legacy_at)
        self.assertEqual(merged["research"][-1]["id"], "legacy-res-01")
        self.assertEqual(resolve_change_type(legacy_row), "新事实")
        self.assertEqual(resolve_published_at(legacy_row), "2026-12-27")
        self.assertTrue(resolve_verified(legacy_row))
        html = card(legacy_row, {}, False)
        self.assertIn("来源：机构研报", html)
        self.assertIn("原发日期 2026-12-27", html)
        self.assertIn(">已核<", html)
