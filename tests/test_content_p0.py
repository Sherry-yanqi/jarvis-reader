import copy
import json
import re
import subprocess
import unittest
from pathlib import Path

from scripts.build import card, core_research, render
from scripts.content_p0 import (
    _canonical_url_key,
    canonical_source_tier,
    count_duplicate_metric_cards,
    dedup_research_rows,
    evaluate_early_signal,
    extract_invalidation_line,
    is_core_admissible,
    resolve_change_type,
    resolve_published_at,
    resolve_verification,
    resolve_verified,
)
from scripts.merge_update import merge
from scripts.validate import ROOT, check, check_content, load
from tests.test_v21 import O, P, article, batch


def _verified_card(cid, day, **extra):
    base = dict(
        article(cid, day),
        companies=[],
        verification_status="已证实",
        evidence_links=["https://www.cninfo.com.cn/new/disclosure/detail?id=100"],
        verified_items=["官方年报确认订单同比增长 28%"],
        change_type="新事实",
        active_conclusion=f"已证实核心结论 {cid}",
        invalidation_line="订单增速跌破 10% 失效",
    )
    base.update(extra)
    return base


def _extract_div(html, div_id):
    marker = f'id="{div_id}"'
    start = html.index(marker)
    open_pos = html.rindex("<div", 0, start)
    depth = 0
    pos = open_pos
    for m in re.finditer(r"<div\b|</div>", html[open_pos:]):
        if m.group(0) == "</div>":
            depth -= 1
            if depth == 0:
                return html[open_pos : open_pos + m.end()]
        else:
            depth += 1
    raise AssertionError(f"Unclosed div {div_id}")


class ContentP0Tests(unittest.TestCase):
    def setUp(self):
        self.data = load()
        self.companies = {c["id"] for c in self.data["companies"] if c.get("active", True)}

    def test_p0_1_decision_sheet_floor_legacy_pool_and_footer_tech_status(self):
        page = render(self.data)[0].decode()
        check_content(page)
        today_sec = page.split('<section id="today">', 1)[1].split("</section>", 1)[0]
        header_sec = page.split("<header>", 1)[1].split("</header>", 1)[0]
        footer_sec = page.split("<footer>", 1)[1].split("</footer>", 1)[0]
        pool_sec = page.split('<section id="pool">', 1)[1].split("</section>", 1)[0]
        res_sec = page.split('<section id="research">', 1)[1].split("</section>", 1)[0]

        # Five fixed blocks in exact order
        blocks = re.findall(r'data-block="([^"]+)"', today_sec)
        self.assertEqual(
            blocks,
            ["must-read", "actionable", "do-not-touch", "conclusion-changes", "catalysts-7d"],
        )
        # On historical batches without verification_status:
        # front screen clearly states 今日无新增已证实结论变更 while mechanical floor stays visible
        self.assertIn("今日无新增已证实结论变更", today_sec)
        self.assertIn("机械行情近触发", today_sec)
        self.assertIn("红线临近", today_sec)
        self.assertIn("无新动作：", today_sec)

        # Historical batches NEVER enter core top 5 (0 articles in core-top5)
        core_top5 = _extract_div(res_sec, "core-top5")
        self.assertEqual(core_top5.count("<article"), 0)
        self.assertIn("核心前五未证实 <b>0</b>", res_sec)

        # Watchlist long-term effective conclusions preserved & marked 历史结论待复核 + 复核日期
        active_count = sum(1 for c in self.data["companies"] if c.get("active", True))
        self.assertEqual(pool_sec.count("历史结论待复核 · 复核日期"), active_count)

        # Technical status stays folded in footer
        self.assertNotIn("同步批次完整性", header_sec)
        self.assertNotIn("batch-pill", header_sec)
        self.assertNotIn("同步批次完整性", today_sec)
        self.assertIn('<details class="tech-status">', footer_sec)
        self.assertIn("同步批次完整性", footer_sec)

        # Zero old boilerplate invalidation text anywhere on page
        self.assertNotIn("若核心事实证伪或触发风控阈值则作废", page)

    def test_core_admission_five_tiers_and_hard_downgrade_gates(self):
        data = copy.deepcopy(self.data)
        day = "2026-12-27"
        at = "2026-12-27T12:00:00Z"

        rows = [
            # 1. Missing verification_status (even with cninfo URL + verified=True + high source_accuracy) -> FORBIDDEN from core
            dict(
                article("gate-no-status", day),
                title="行业专题：缺证实状态的一手公告链接",
                source="https://www.cninfo.com.cn/new/disclosure/detail?id=1",
                source_tier="一手公告",
                verified=True,
                source_accuracy=99,
                change_type="结论变更",
                companies=[],
            ),
            # 2. Claimed 已证实 WITHOUT evidence_links -> DOWNGRADED, FORBIDDEN from core
            dict(
                article("gate-claimed-no-ev", day),
                title="行业专题：标已证实但无独立证据链接",
                source="https://www.cninfo.com.cn/new/disclosure/detail?id=2",
                verification_status="已证实",
                verified_items=["某指标增长 20%"],
                change_type="新事实",
                companies=[],
            ),
            # 3. Claimed 已证实 WITHOUT verified_items -> DOWNGRADED, FORBIDDEN from core
            dict(
                article("gate-claimed-no-vi", day),
                title="行业专题：标已证实但缺已证实项",
                verification_status="已证实",
                evidence_links=["https://www.cninfo.com.cn/new/disclosure/detail?id=3"],
                change_type="新事实",
                companies=[],
            ),
            # 4. Claimed 部分证实 missing unverified_items -> DOWNGRADED, FORBIDDEN from core
            dict(
                article("gate-partial-missing", day),
                title="行业专题：部分证实缺未证实段",
                verification_status="部分证实",
                evidence_links=["https://www.hkexnews.hk/listedco/listconews/sehk/2026/1227/partial-m.pdf"],
                verified_items=["已核对出货量同比增 15%"],
                change_type="新事实",
                companies=[],
            ),
            # 4b. Blocker 1: Claimed 部分证实 WITHOUT evidence_links (even with verified+unverified items) -> FORBIDDEN
            dict(
                article("gate-partial-no-ev", day),
                title="行业专题：部分证实缺独立证据链接禁入核心",
                verification_status="部分证实",
                verified_items=["自述已核对订单增长 18%"],
                unverified_items=["明年产能扩张待披露"],
                change_type="新事实",
                companies=[],
            ),
            # 4c. Blocker 1: Claimed 部分证实 with evidence_links == card source (self-citation) -> FORBIDDEN
            dict(
                article("gate-partial-self-cite", day),
                title="行业专题：部分证实自引 source 禁入核心",
                source="https://www.hkexnews.hk/listedco/listconews/sehk/2026/1227/self.pdf",
                verification_status="部分证实",
                evidence_links=["https://www.hkexnews.hk/listedco/listconews/sehk/2026/1227/self.pdf"],
                verified_items=["披露三季报收入增长 12%"],
                unverified_items=["管理层口述明年翻倍"],
                change_type="新事实",
                companies=[],
            ),
            # 4d. Blocker 1: Claimed 已证实 with evidence_links == card source (including fragment/slash normalization) -> FORBIDDEN
            dict(
                article("gate-verified-self-cite", day),
                title="行业专题：已证实自引 source 禁入核心",
                source="https://www.cninfo.com.cn/new/disclosure/detail?id=999",
                verification_status="已证实",
                evidence_links=["https://www.cninfo.com.cn/new/disclosure/detail?id=999#sec1"],
                verified_items=["自引自身链接试图洗白"],
                change_type="新事实",
                companies=[],
            ),
            # 4e. Blocker 1: Claimed 已证实 with evidence_links mixing card source + another link -> FORBIDDEN
            dict(
                article("gate-verified-mixed-self", day),
                title="行业专题：已证实混入自身 source 禁入核心",
                source="https://example.org/self-post",
                verification_status="已证实",
                evidence_links=[
                    "https://example.org/self-post/",
                    "https://www.cninfo.com.cn/new/disclosure/detail?id=101",
                ],
                verified_items=["混入自引链接"],
                change_type="新事实",
                companies=[],
            ),
            # 5. Valid 已证实 (both evidence_links + verified_items) -> ADMITTED to core top 5
            _verified_card(
                "gate-valid-verified",
                day,
                title="行业专题：完整独立证据链已证实",
                source_accuracy={"rate": 20, "correct": 1, "total": 5, "note": "低样本仅展示"},
            ),
            # 6. Valid 部分证实 (both verified_items + unverified_items) -> ADMITTED with segmented markup
            dict(
                article("gate-valid-partial", day),
                title="行业专题：分段标注部分证实",
                verification_status="部分证实",
                evidence_links=["https://www.hkexnews.hk/listedco/listconews/sehk/2026/1227/test.pdf"],
                verified_items=["交易所披露三季报毛利率回升 1.8 个百分点"],
                unverified_items=["管理层口述明年出货翻倍尚未签单"],
                change_type="新事实",
                active_conclusion="仅基于已核毛利率修复维持观察",
                invalidation_line="毛利率回落至 18% 以下失效",
                companies=[],
            ),
            # 7. 待验证 with all 3 fields -> pending-verification & catalysts-7d (NOT core top 5)
            dict(
                article("gate-pending-complete", day),
                title="行业专题：三件齐备待验证预测",
                verification_status="待验证",
                verification_metric="四季度单季订单金额 >= 10 亿元",
                verification_date="2026-12-30",
                falsification_line="订单低于 6 亿元证伪",
                change_type="新事实",
                companies=[],
            ),
            # 8. 待验证 missing falsification_line -> demoted to clue pool
            dict(
                article("gate-pending-incomplete", day),
                title="行业专题：缺证伪线待验证",
                verification_status="待验证",
                verification_metric="出货量增长",
                verification_date="2026-12-30",
                change_type="新事实",
                companies=[],
            ),
            # 9. 不可验证 -> clue pool folded
            dict(
                article("gate-unverifiable", day),
                title="行业专题：纯情绪观点不可验证",
                verification_status="不可验证",
                change_type="新事实",
                companies=[],
            ),
            # 10. 已证伪 -> red-flagged & back-linked to old card
            dict(
                article("gate-falsified", day),
                title="行业专题：与官方公告冲突已证伪",
                verification_status="已证伪",
                falsifies_id="gate-valid-verified",
                change_type="结论变更",
                active_conclusion="旧传闻与交易所公告冲突，原结论作废",
                invalidation_line="已证伪立即退出",
                companies=[],
            ),
        ]

        merged = merge(data, batch("sync-five-gates", as_of=at, research=rows), at)
        page = render(merged)[0].decode()
        check_content(page)

        res_sec = page.split('<section id="research">', 1)[1].split("</section>", 1)[0]
        core_top5 = _extract_div(res_sec, "core-top5")
        pending_box = _extract_div(res_sec, "pending-verification")
        falsified_box = _extract_div(res_sec, "falsified-corrections")
        clue_part = res_sec.split('<details class="clue-pool">', 1)[1]

        # Direct unit checks on Blocker 1 self-citation and partial-without-evidence gates
        by_rid = {r["id"]: r for r in rows}
        v_p_no_ev = resolve_verification(by_rid["gate-partial-no-ev"])
        self.assertFalse(v_p_no_ev["core_eligible"])
        self.assertTrue(v_p_no_ev["downgraded"])
        self.assertIn("缺独立证据链接", v_p_no_ev["downgrade_reason"])
        for sc_id in ("gate-partial-self-cite", "gate-verified-self-cite", "gate-verified-mixed-self"):
            v_sc = resolve_verification(by_rid[sc_id])
            self.assertFalse(v_sc["core_eligible"], sc_id)
            self.assertTrue(v_sc["downgraded"], sc_id)
            self.assertTrue(v_sc["self_cited_evidence"], sc_id)
            self.assertIn("与卡片 source 相同", v_sc["downgrade_reason"], sc_id)

        # ONLY valid 已证实 and valid 部分证实 enter core top 5
        self.assertIn('id="r-gate-valid-verified"', core_top5)
        self.assertIn('id="r-gate-valid-partial"', core_top5)
        for forbidden in (
            "gate-no-status",
            "gate-claimed-no-ev",
            "gate-claimed-no-vi",
            "gate-partial-missing",
            "gate-partial-no-ev",
            "gate-partial-self-cite",
            "gate-verified-self-cite",
            "gate-verified-mixed-self",
            "gate-pending-complete",
            "gate-pending-incomplete",
            "gate-unverifiable",
            "gate-falsified",
        ):
            self.assertNotIn(f'id="r-{forbidden}"', core_top5, forbidden)

        self.assertIn("核心前五未证实 <b>0</b>", res_sec)
        # source_accuracy rendered strictly as display-only
        self.assertIn("源历史正确率", core_top5)
        self.assertIn("仅展示，不参与准入", core_top5)
        # 部分证实 segmented markup
        self.assertIn("已证实项", core_top5)
        self.assertIn("未证实项（不参与动作建议）", core_top5)

        # Downgraded & unverifiable & incomplete pending reside in clue-pool with explicit downgrade note
        for in_clue in (
            "gate-no-status",
            "gate-claimed-no-ev",
            "gate-claimed-no-vi",
            "gate-partial-missing",
            "gate-partial-no-ev",
            "gate-partial-self-cite",
            "gate-verified-self-cite",
            "gate-verified-mixed-self",
            "gate-pending-incomplete",
            "gate-unverifiable",
        ):
            self.assertIn(f'id="r-{in_clue}"', clue_part, in_clue)
        self.assertIn("标已证实但缺独立证据链接，已自动降级禁入核心", clue_part)
        self.assertIn("标部分证实但缺独立证据链接，已自动降级禁入核心", clue_part)
        self.assertIn("标部分证实但独立证据链接与卡片 source 相同（禁止自引），已自动降级禁入核心", clue_part)
        self.assertIn("标已证实但独立证据链接与卡片 source 相同（禁止自引），已自动降级禁入核心", clue_part)
        self.assertIn("待验证缺证伪线，降入线索池", clue_part)

        # Complete 待验证 enters pending-verification & catalysts-7d
        self.assertIn('id="r-gate-pending-complete"', pending_box)
        today_sec = page.split('<section id="today">', 1)[1].split("</section>", 1)[0]
        cat_block = today_sec.split('data-block="catalysts-7d"', 1)[1].split('<details class="approval-drawer">', 1)[0]
        self.assertIn('href="#r-gate-pending-complete"', cat_block)

        # 已证伪 rendered red with back-link to falsifies_id
        self.assertIn('id="r-gate-falsified"', falsified_box)
        self.assertIn("card-falsified", falsified_box)
        self.assertIn("已证伪 · 回链修正旧结论", falsified_box)
        self.assertIn('href="#r-gate-valid-verified"', falsified_box)

    def test_anti_whitewashing_unknown_domains_robot_chain_and_keyword_block(self):
        # 1. Unknown domain / repost site NEVER classified as 机构研报; URL never implies verified
        for raw_url, expected_tier in (
            ("https://unhidea.com/en/articles/repost-1", "二手转述"),
            ("https://www.starlumi.cn/article/3393/", "二手转述"),
            ("https://random-repost-blog.example/post/1", "未核实"),
            ("https://example.org/report", "未核实"),
            ("https://www.goldmansachs.com/insights/report.pdf", "机构研报"),
            ("https://www.cninfo.com.cn/new/disclosure/detail?id=9", "一手公告"),
        ):
            row = dict(article("dom-test", "2026-12-27"), source=raw_url, companies=[])
            self.assertEqual(canonical_source_tier(row), expected_tier, raw_url)
            self.assertFalse(resolve_verified(row), raw_url)
            self.assertFalse(is_core_admissible(row), raw_url)

        # 2. Robot evidence chain containing second-hand almanac repost must NEVER be whitewashed as 一手公告 / 已证实 / 已核
        day = "2026-12-27"
        at = "2026-12-27T12:00:00Z"
        robot_group = [
            dict(
                article("rb-almanac", day),
                title="摩根士丹利 2027 机器人年鉴第一卷：详细解读转载",
                source="https://unhidea.com/en/articles/robot-almanac",
                fact="执行器占物料成本 45%–50%，详细解读转载原件待核。",
                topic_key="robotics-evidence-chain",
                companies=[],
            ),
            dict(
                article("rb-cooling", day),
                title="产业硬信号台账：机器人链降温公告",
                source="https://www.cninfo.com.cn/new/disclosure/detail?id=123",
                fact="新增 2 条上市公司降温公告。",
                topic_key="robotics-evidence-chain",
                companies=[],
            ),
        ]
        deduped = dedup_research_rows(robot_group)
        self.assertEqual(len(deduped), 1)
        merged_robot = deduped[0]
        self.assertEqual(canonical_source_tier(merged_robot), "二手转述")
        self.assertNotEqual(merged_robot.get("source_tier"), "一手公告")
        self.assertFalse(resolve_verified(merged_robot))
        self.assertNotEqual(resolve_verification(merged_robot)["effective_status"], "已证实")

        # 3. Unverified second-hand containing 降级 / 纠偏预警 keywords NEVER enters core top 5
        kw_second_hand = dict(
            article("sh-kw-attack", day),
            title="B站二手转述：红队复核降级与纠偏预警",
            fact="二手视频口述称某龙头被降级，发布纠偏预警。",
            source="https://www.bilibili.com/video/BV1attack999",
            source_tier="second_hand",
            verified=False,
            change_type="结论变更",
            companies=[],
        )
        merged = merge(
            copy.deepcopy(self.data),
            batch("sync-anti-whitewash", as_of=at, research=robot_group + [kw_second_hand]),
            at,
        )
        page = render(merged)[0].decode()
        res_sec = page.split('<section id="research">', 1)[1].split("</section>", 1)[0]
        core_top5 = _extract_div(res_sec, "core-top5")
        clue_part = res_sec.split('<details class="clue-pool">', 1)[1]

        self.assertNotIn('id="r-sh-kw-attack"', core_top5)
        self.assertIn('id="r-sh-kw-attack"', clue_part)
        self.assertIn("待核结论变更线索", clue_part)

        # Check rendered merged robot card has NO 一手公告 / 已核 whitewash
        rb_id = merged_robot["id"]
        rb_card = clue_part.split(f'id="r-{rb_id}"', 1)[1].split("</article>", 1)[0]
        rb_meta = rb_card.split('<div class="meta-row">', 1)[1].split("</div>", 1)[0]
        self.assertNotIn("一手公告", rb_meta)
        self.assertNotIn(">已证实<", rb_meta)
        self.assertNotIn(">已核<", rb_meta)
        self.assertIn("详细解读转载", rb_card)
        self.assertIn("原件待核", rb_card)

    def test_dynamic_513100_conflict_resolution_and_zero_hardcoded_constants(self):
        # 1. Verify zero hardcoded 20.33 / 1.869 / 20.25 anywhere in scripts/ or templates/
        for folder in (ROOT / "scripts", ROOT / "templates"):
            for path in folder.rglob("*"):
                if path.is_file() and path.suffix in (".py", ".tmpl", ".html"):
                    content = path.read_text(encoding="utf-8", errors="ignore")
                    for forbidden in ("20.33", "1.869", "20.25"):
                        self.assertNotIn(forbidden, content, f"{path}: hardcoded {forbidden}")

        # 2. Construct new sample with completely different numbers -> resolution tracks sample dynamically
        day = "2026-12-27"
        rows = [
            dict(
                article("m-new-est", day),
                title="纳指 513100 估算溢价",
                fact="513100 估算溢价约 14.52%（现价 2.403 元，净值 2.098 元）。",
                metric_key="qdii-513100-premium",
                companies=[],
            ),
            dict(
                article("m-new-off", day),
                title="纳指 513100 官方净值溢价",
                fact="513100 收盘 2.418 元，官方净值 2.105 元，溢价约 14.88%。",
                metric_key="qdii-513100-premium",
                companies=[],
            ),
        ]
        deduped = dedup_research_rows(rows)
        self.assertEqual(len(deduped), 1)
        self.assertEqual(count_duplicate_metric_cards(deduped), 0)
        cr = deduped[0]["conflict_resolution"]
        self.assertIn("14.88%", cr)
        self.assertIn("2.105 元", cr)
        self.assertIn("14.52%", cr)
        self.assertNotIn("20.33", cr)
        self.assertNotIn("1.869", cr)
        self.assertNotIn("20.25", cr)

        # 3. Sample with no numeric figures -> clean generic wording without fabricated numbers
        no_num_rows = [
            dict(article("m-nonum-1", day), title="口径甲", fact="旧口径待核。", metric_key="k-nonum", companies=[]),
            dict(article("m-nonum-2", day), title="口径乙官方净值", fact="官方净值新口径。", metric_key="k-nonum", companies=[]),
        ]
        cr2 = dedup_research_rows(no_num_rows)[0]["conflict_resolution"]
        self.assertIn("口径裁决", cr2)
        self.assertNotRegex(cr2, r"\d+\.\d+%")

    def test_three_gate_early_signal_zone_and_physical_isolation(self):
        day = "2026-12-27"
        at = "2026-12-27T12:00:00Z"
        es_trial_ok = dict(
            article("es-trial-ok", day),
            title="早期信号：上游核心部件低位试仓观察",
            companies=[],
            source_accuracy="75% (6/8)",
            early_signal={
                "source_research_type": "券商首席转述供应链一线草根调研",
                "core_claim": "核心大客户四季度排产环比提升 30%，一季度有望放量",
                "price_valuation_position": "现价 18.2 元，近五年市盈率 12% 分位，原主业现金流覆盖市值 80%",
                "independent_corroboration": "同行两家模具厂交付周期同步拉长",
                "verification_metric": "2027Q1 公告合同负债环比增长 >= 25%",
                "verification_date": "2027-01-15",
                "falsification_condition": "若一季报合同负债下滑或大客户切源则证伪",
                "action_tier": "可以小仓试",
                "trial_cap": "单标的试仓不超过总观察额度 2%",
                "trial_deadline": "2027-01-15",
                "trial_falsification_line": "跌破 16.5 元或合同负债转负即刻退出",
                "fundamental_floor": "原主业年经营现金流 8 亿元、无大额有息负债",
            },
        )
        # Gate 2 incomplete: 可以小仓试 missing trial_cap -> auto-downgraded to 只观察
        es_trial_downgrade = dict(
            article("es-trial-down", day),
            title="早期信号：缺试仓上限自动降档",
            companies=[],
            early_signal={
                "source_research_type": "行业专家访谈纪要转述",
                "core_claim": "新品良率爬坡至 85%",
                "price_valuation_position": "历史估值 18% 分位",
                "independent_corroboration": "下游两家封装厂反馈良率同步改善",
                "fundamental_floor": "主业经营现金流连续四年为正",
                "verification_metric": "下月月度出货量 >= 50 万件",
                "verification_date": "2027-01-10",
                "falsification_condition": "出货量低于 30 万件证伪",
                "action_tier": "可以小仓试",
                "trial_deadline": "2027-01-10",
                "trial_falsification_line": "良率回落至 70% 以下退出",
            },
        )
        # Blocker 2: 可以小仓试 missing fundamental_floor -> auto-downgraded to 只观察, NEVER shows 可以小仓试
        es_trial_no_floor = dict(
            article("es-trial-no-floor", day),
            title="早期信号：缺基本面兜底不得试仓",
            companies=[],
            early_signal={
                "source_research_type": "产业调研纪要转述",
                "core_claim": "新客户打样进入终审",
                "price_valuation_position": "股价处于近三年 15% 分位",
                "independent_corroboration": "上游设备商交货单印证扩产",
                "verification_metric": "下月拿到正式量产定点公告",
                "verification_date": "2027-01-12",
                "falsification_condition": "下月底前未公告定点则证伪",
                "action_tier": "可以小仓试",
                "trial_cap": "单标的试仓不超过 2%",
                "trial_deadline": "2027-01-12",
                "trial_falsification_line": "跌破 12 元或延期即退出",
            },
        )
        # Blocker 2: 可以小仓试 missing independent_corroboration -> auto-downgraded to 只观察, NEVER shows 可以小仓试
        es_trial_no_corr = dict(
            article("es-trial-no-corr", day),
            title="早期信号：缺独立侧证不得试仓",
            companies=[],
            early_signal={
                "source_research_type": "券商路演纪要转述",
                "core_claim": "出口订单四季度超预期",
                "price_valuation_position": "市盈率处于历史 14% 分位",
                "fundamental_floor": "账面净资产覆盖市值 90% 且股息率 4%",
                "verification_metric": "海关出口月度数据同比增长 >= 20%",
                "verification_date": "2027-01-14",
                "falsification_condition": "海关出口数据转负即证伪",
                "action_tier": "可以小仓试",
                "trial_cap": "单标的试仓不超过 2%",
                "trial_deadline": "2027-01-14",
                "trial_falsification_line": "出口同比转负即退出",
            },
        )
        # Blocker 2: Gate 1 missing verification_date -> demoted directly to clue pool
        es_missing_vdate = dict(
            article("es-missing-vdate", day),
            title="早期信号：缺验证日期直接降线索池",
            companies=[],
            early_signal={
                "source_research_type": "供应链访谈转述",
                "core_claim": "某环节加工费触底企稳",
                "price_valuation_position": "估值处于近五年 20% 分位",
                "independent_corroboration": "行业报价平台周度报价止跌",
                "fundamental_floor": "现金流覆盖短期负债",
                "verification_metric": "月度加工费反弹 >= 5%",
                "falsification_condition": "加工费跌破前期低点证伪",
                "action_tier": "只观察",
            },
        )
        # Gate 1 incomplete: missing price_valuation_position & verification_date -> demoted to clue-pool
        es_gossip = dict(
            article("es-gossip", day),
            title="早期信号：缺价格估值位置降入线索池",
            companies=[],
            early_signal={
                "source_research_type": "匿名转述",
                "core_claim": "传闻拿到新项目",
                "verification_metric": "中标公告",
                "falsification_condition": "无公告证伪",
                "action_tier": "等证实再加",
            },
        )

        # Direct unit checks on evaluate_early_signal for Blocker 2
        ev_no_vdate = evaluate_early_signal(es_missing_vdate)
        self.assertFalse(ev_no_vdate["qualified"])
        self.assertIn("验证日期", ev_no_vdate["missing_gate1"])
        ev_no_floor = evaluate_early_signal(es_trial_no_floor)
        self.assertTrue(ev_no_floor["qualified"])
        self.assertEqual(ev_no_floor["effective_action"], "只观察")
        self.assertTrue(ev_no_floor["trial_downgraded"])
        self.assertIn("基本面兜底", ev_no_floor["trial_downgrade_reason"])
        ev_no_corr = evaluate_early_signal(es_trial_no_corr)
        self.assertTrue(ev_no_corr["qualified"])
        self.assertEqual(ev_no_corr["effective_action"], "只观察")
        self.assertTrue(ev_no_corr["trial_downgraded"])
        self.assertIn("独立侧证", ev_no_corr["trial_downgrade_reason"])

        merged = merge(
            copy.deepcopy(self.data),
            batch(
                "sync-early-signals",
                as_of=at,
                research=[
                    es_trial_ok,
                    es_trial_downgrade,
                    es_trial_no_floor,
                    es_trial_no_corr,
                    es_missing_vdate,
                    es_gossip,
                ],
            ),
            at,
        )
        page = render(merged)[0].decode()
        check_content(page)

        es_sec = page.split('<section id="early-signals">', 1)[1].split("</section>", 1)[0]
        res_sec = page.split('<section id="research">', 1)[1].split("</section>", 1)[0]
        core_top5 = _extract_div(res_sec, "core-top5")
        today_sec = page.split('<section id="today">', 1)[1].split("</section>", 1)[0]
        ds = today_sec.split('<details class="approval-drawer">', 1)[0]

        # Mandatory disclaimer + physical isolation from core-top5 and today's confirmed conclusion changes
        self.assertIn("转述调研不是公告", es_sec)
        self.assertIn("与核心前五物理隔离", es_sec)
        for in_es in ("es-trial-ok", "es-trial-down", "es-trial-no-floor", "es-trial-no-corr"):
            self.assertIn(f'id="r-{in_es}"', es_sec, in_es)
        for out_es in ("es-missing-vdate", "es-gossip"):
            self.assertNotIn(f'id="r-{out_es}"', es_sec, out_es)

        # Neither early signal card leaks into core-top5 or today's confirmed conclusion changes
        for eid in ("es-trial-ok", "es-trial-down", "es-trial-no-floor", "es-trial-no-corr", "es-missing-vdate", "es-gossip"):
            self.assertNotIn(f'id="r-{eid}"', core_top5)
            self.assertNotIn(f'href="#r-{eid}"', ds)

        # All 6 fixed fields & source_accuracy display-only on es-trial-ok
        card_ok = es_sec.split('id="r-es-trial-ok"', 1)[1].split("</article>", 1)[0]
        for expected in (
            "1. 来源与调研类型",
            "2. 核心说法",
            "3. 价格与估值位置",
            "4. 独立侧证",
            "5. 验证指标与证伪条件",
            "6. 行动三档与试仓约束",
            "行动：可以小仓试",
            "验证日期 2027-01-15",
            "试仓上限：单标的试仓不超过总观察额度 2%",
            "试仓期限：2027-01-15",
            "试仓证伪线：跌破 16.5 元或合同负债转负即刻退出",
            "75% (6/8)",
            "仅展示，不参与准入",
        ):
            self.assertIn(expected, card_ok)

        # Gate 2 auto-downgrade: missing trial_cap / fundamental_floor / independent_corroboration NEVER display 可以小仓试
        for cid, expected_reason in (
            ("es-trial-down", "缺试仓上限，已自动降档为「只观察」"),
            ("es-trial-no-floor", "缺基本面兜底，已自动降档为「只观察」"),
            ("es-trial-no-corr", "缺独立侧证，已自动降档为「只观察」"),
        ):
            card_html = es_sec.split(f'id="r-{cid}"', 1)[1].split("</article>", 1)[0]
            self.assertIn("行动：只观察", card_html, cid)
            self.assertIn(expected_reason, card_html, cid)
            self.assertNotIn("可以小仓试", card_html, cid)

        # Gate 1 failures (missing verification_date or price_valuation_position) demoted to clue pool
        clue_part = res_sec.split('<details class="clue-pool">', 1)[1]
        self.assertIn('id="r-es-missing-vdate"', clue_part)
        self.assertIn("早期信号入池四件不全（缺验证日期），降入线索池", clue_part)
        self.assertIn('id="r-es-gossip"', clue_part)
        self.assertIn("早期信号入池四件不全", clue_part)

    def test_client_side_beijing_time_due_date_without_new_batch(self):
        """Hard acceptance test: static HTML built on Day T (2026-12-27) automatically marks
        a card due on Day T+1 (2026-12-28) as 到期需验收 in Beijing Time without rebuilding."""
        day = "2026-12-27"
        at = "2026-12-27T12:00:00Z"
        rows = [
            dict(
                article("due-tomorrow", day),
                title="行业预测：明日到期验收样例",
                verification_status="待验证",
                verification_metric="次日交易所公告披露订单金额 >= 5 亿元",
                verification_date="2026-12-28",
                falsification_line="公告金额低于 3 亿元证伪",
                change_type="新事实",
                companies=[],
            ),
            dict(
                article("due-later", day),
                title="行业预测：两周后到期验收样例",
                verification_status="待验证",
                verification_metric="1 月中旬出货数据同比 >= 20%",
                verification_date="2027-01-10",
                falsification_line="出货同比转负证伪",
                change_type="新事实",
                companies=[],
            ),
            _verified_card(
                "ver-expiring",
                day,
                title="行业专题：有效期次日过期的已证实卡",
                verified_at="2026-12-27",
                valid_until="2026-12-27",
            ),
        ]
        merged = merge(copy.deepcopy(self.data), batch("sync-due-js", as_of=at, research=rows), at)
        page = render(merged, generated=at)[0].decode()

        # At static build time (2026-12-27): due-tomorrow is still pending, NOT yet 到期需验收
        today_sec = page.split('<section id="today">', 1)[1].split("</section>", 1)[0]
        self.assertIn('data-verification-date="2026-12-28" data-due-state="pending"', today_sec)
        self.assertNotIn("到期需验收（2026-12-28）", today_sec)

        # Extract the real inline <script> from the generated static HTML and execute it in Node
        # at 2026-12-27T16:05:00Z (which is 2026-12-28 00:05:00 Beijing Time, while UTC is STILL Dec 27!)
        script_src = page.split("<script>", 1)[1].split("</script>", 1)[0]
        harness = r"""
const fs = require('fs');
const scriptSrc = fs.readFileSync(0, 'utf8');

function makeClassList(initial = []) {
  const s = new Set(initial);
  return {
    add: (...c) => c.forEach(x => s.add(x)),
    remove: (...c) => c.forEach(x => s.delete(x)),
    toggle: (x, force) => { if (force === undefined) { s.has(x) ? s.delete(x) : s.add(x); } else if (force) s.add(x); else s.delete(x); },
    contains: x => s.has(x),
    list: () => Array.from(s),
  };
}
function makeEl(tag, opts = {}) {
  const el = {
    tagName: tag.toUpperCase(),
    id: opts.id || '',
    dataset: Object.assign({}, opts.dataset || {}),
    classList: makeClassList(opts.classes || []),
    textContent: opts.textContent || '',
    children: opts.children || [],
    hidden: false,
    className: (opts.classes || []).join(' '),
    setAttribute: () => {},
    getAttribute: () => 'true',
    removeAttribute: () => {},
    addEventListener: () => {},
    append: (...nodes) => el.children.push(...nodes),
    replaceChildren: () => { el.children = []; },
    querySelector: (sel) => {
      for (const c of el.children) {
        if (sel === '.due-badge' && c.classList.contains('due-badge')) return c;
        if (sel === '.ver-expiry-badge' && c.classList.contains('ver-expiry-badge')) return c;
        if (sel === '.ds-empty-note' && c.classList.contains('ds-empty-note')) return c;
        if (sel === 'h3' && c.tagName === 'H3') return c;
      }
      return null;
    },
    getBoundingClientRect: () => ({ top: 100 }),
  };
  return el;
}

const badgeTomorrow = makeEl('span', { classes: ['ds-tag', 'due-badge'], textContent: '待验证 · 2026-12-28' });
const itemTomorrow = makeEl('div', {
  classes: ['ds-item'],
  dataset: { verificationDate: '2026-12-28', dueState: 'pending', itemHref: '#r-due-tomorrow' },
  children: [badgeTomorrow],
});
const badgeLater = makeEl('b', { classes: ['due-badge'], textContent: '验证日 2027-01-10' });
const artLater = makeEl('article', {
  id: 'r-due-later',
  dataset: { verificationDate: '2027-01-10', dueState: 'pending', dueTitle: '行业预测：两周后到期验收样例', dueMetric: '出货>=20%', dueFalsify: '同比转负' },
  children: [badgeLater],
});
const expBadge = makeEl('b', { classes: ['ver-expiry-badge'], textContent: '有效期至 2026-12-27' });
const artExpiring = makeEl('article', {
  id: 'r-ver-expiring',
  dataset: { validUntil: '2026-12-27' },
  children: [expBadge],
});
const host = makeEl('div', { classes: ['dynamic-due-host'] });
const catEmptyNote = makeEl('p', { classes: ['ds-empty-note'] });
const catBlock = makeEl('div', { classes: ['ds-block', 'ds-empty'], children: [catEmptyNote] });
const stamp = makeEl('time', { id: 'stamp', textContent: '2026-12-27T12:00:00Z' });
const age = makeEl('div', { id: 'age' });
const toggleBtn = makeEl('button', { id: 'changes-only' });
const shown = makeEl('span', { id: 'shown' });
const notice = makeEl('small', { id: 'notice' });

global.document = {
  documentElement: { scrollHeight: 1000 },
  createElement: (tag) => makeEl(tag),
  getElementById: () => null,
  addEventListener: () => {},
  querySelector: (sel) => ({
    '#changes-only': toggleBtn,
    '#shown': shown,
    '#notice': notice,
    '#stamp': stamp,
    '#age': age,
    '.dynamic-due-host': host,
    '[data-block="catalysts-7d"]': catBlock,
  }[sel] || null),
  querySelectorAll: (sel) => {
    if (sel === '[data-verification-date]') return [itemTomorrow, artLater];
    if (sel === '[data-block="catalysts-7d"] [data-item-href]') return [itemTomorrow];
    if (sel === '[data-valid-until]') return [artExpiring];
    return [];
  },
};
global.location = { hash: '', pathname: '/', search: '' };
global.history = { pushState: () => {}, replaceState: () => {} };
global.addEventListener = () => {};
global.scrollTo = () => {};
global.innerHeight = 800;
global.scrollY = 0;
global.setInterval = () => {};

// Mock Date.now() to 2026-12-27T16:05:00Z == 2026-12-28 00:05:00 Asia/Shanghai
let mockedNow = Date.parse('2026-12-27T16:05:00Z');
Date.now = () => mockedNow;

eval(scriptSrc);
const day1 = {
  bjt: beijingTodayIso(),
  tomorrowState: itemTomorrow.dataset.dueState,
  tomorrowBadge: badgeTomorrow.textContent,
  tomorrowIsDue: itemTomorrow.classList.contains('is-due'),
  laterState: artLater.dataset.dueState,
  expBadge: expBadge.textContent,
  expClass: artExpiring.classList.contains('is-expired-ver'),
  hostCountDay1: host.children.length,
};

// Advance to 2027-01-10T01:00:00Z == 2027-01-10 09:00:00 Asia/Shanghai
mockedNow = Date.parse('2027-01-10T01:00:00Z');
updateDueStatuses();
const day2 = {
  bjt: beijingTodayIso(),
  laterState: artLater.dataset.dueState,
  laterBadge: badgeLater.textContent,
  hostCountDay2: host.children.length,
  hostInjectedDue: host.children[0] ? host.children[0].dataset.dueState : null,
};
console.log(JSON.stringify({ day1, day2 }));
"""
        proc = subprocess.run(
            ["node", "-e", harness],
            input=script_src,
            text=True,
            capture_output=True,
            check=True,
        )
        res = json.loads(proc.stdout)
        self.assertEqual(res["day1"]["bjt"], "2026-12-28")
        self.assertEqual(res["day1"]["tomorrowState"], "due")
        self.assertEqual(res["day1"]["tomorrowBadge"], "到期需验收（2026-12-28）")
        self.assertTrue(res["day1"]["tomorrowIsDue"])
        self.assertEqual(res["day1"]["laterState"], "pending")
        self.assertEqual(res["day1"]["expBadge"], "证实已过期 · 待复核（有效期 2026-12-27）")
        self.assertTrue(res["day1"]["expClass"])
        self.assertEqual(res["day1"]["hostCountDay1"], 0)

        self.assertEqual(res["day2"]["bjt"], "2027-01-10")
        self.assertEqual(res["day2"]["laterState"], "due")
        self.assertEqual(res["day2"]["laterBadge"], "到期需验收（2027-01-10）")
        self.assertEqual(res["day2"]["hostCountDay2"], 1)
        self.assertEqual(res["day2"]["hostInjectedDue"], "due")

    def test_secondary_fixes_cross_block_dedup_yesterday_separation_and_invalidation(self):
        # 1. Missing invalidation line returns 失效线待补 (never template boilerplate)
        bare = dict(article("no-inv", "2026-12-27"), condition="继续观察。", companies=[])
        self.assertEqual(extract_invalidation_line(bare), "失效线待补")

        # 2. Cross-block dedup + Yesterday vs Today separation
        data = copy.deepcopy(self.data)
        today = "2026-12-27"
        yesterday = "2026-12-26"
        at = "2026-12-27T12:00:00Z"

        # Inject a confirmed yesterday card directly into baseline research (accepted on 2026-12-26)
        y_card = _verified_card(
            "yday-confirmed",
            yesterday,
            title="昨日遗留已证实研报",
            change_type="结论变更",
            accepted_at="2026-12-26T10:00:00Z",
        )
        data["research"].append(y_card)

        today_cards = [
            _verified_card("td-red", today, title="今日红线临近已证实", change_type="红线临近"),
            _verified_card("td-price", today, title="今日价格触发已证实", change_type="价格触发"),
            _verified_card("td-chg", today, title="今日结论变更已证实", change_type="结论变更"),
            _verified_card("td-chg-2", today, title="今日第二条结论变更已证实", change_type="结论变更"),
            _verified_card("td-fact", today, title="今日新事实已证实", change_type="新事实", condition="继续跟踪。", invalidation_line=None),
        ]
        # Remove None invalidation_line key before validation
        today_cards[-1].pop("invalidation_line")

        merged = merge(data, batch("sync-dedup-yday", as_of=at, research=today_cards), at)
        page = render(merged, generated=at)[0].decode()
        today_sec = page.split('<section id="today">', 1)[1].split("</section>", 1)[0]
        ds = today_sec.split('<details class="approval-drawer">', 1)[0]

        # Every data-item-href across the entire decision sheet appears AT MOST ONCE (strict cross-block dedup)
        hrefs = re.findall(r'data-item-href="([^"]+)"', ds)
        self.assertGreaterEqual(len(hrefs), 4)
        self.assertEqual(len(hrefs), len(set(hrefs)), f"Duplicate hrefs across decision blocks: {hrefs}")

        # Must-read capped at <= 3
        must_block = ds.split('data-block="must-read"', 1)[1].split('data-block="actionable"', 1)[0]
        self.assertEqual(len(re.findall(r'<div class="ds-item(?:\s|")', must_block)), 3)

        # Yesterday confirmed card is NOT mixed into today's 5 blocks; lives in yesterday-carryover
        five_blocks = ds.split('data-block="yesterday-carryover"', 1)[0]
        yday_block = ds.split('data-block="yesterday-carryover"', 1)[1]
        self.assertNotIn("yday-confirmed", five_blocks)
        self.assertIn("yday-confirmed", yday_block)
        self.assertIn("昨日遗留（2026-12-26", yday_block)

    def test_strict_validation_for_verification_and_early_signal_and_legacy_compat(self):
        day = "2026-12-27"
        at = "2026-12-27T12:00:00Z"

        full_card = dict(
            _verified_card("val-full-01", day),
            source_tier="一手公告",
            published_at="2026-12-26",
            original_date="2026-12-26",
            verified=True,
            conflict_resolution="以交易所正式公告为准",
            trigger_price="40–43 元",
            next_check_date="2026-12-30",
            verified_at="2026-12-27",
            valid_until="2027-01-27",
            source_accuracy={"rate": 80, "correct": 8, "total": 10, "note": "仅展示"},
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
                {
                    "id": "old-est-1",
                    "date": "2026-12-25",
                    "label": "旧估算口径",
                    "note": "估算口径已被正式公告取代",
                    "source": "https://example.org/old",
                    "status": "已被取代",
                }
            ],
        )
        full_obs = dict(
            O,
            id="val-obs-01",
            disclosed_at="2026-12-27T10:00:00Z",
            verification_status="已证实",
            evidence_links=["https://www.cninfo.com.cn/new/disclosure/detail?id=11"],
            verified_items=["披露净息差 1.9%"],
        )
        check(batch("sync-val-ok", as_of=at, research=[full_card], observations=[full_obs]), self.companies)

        # Negative validation checks (both 10 composite-card fields AND verification / early_signal fields)
        bad_cases = [
            # Verification & early_signal negative cases
            dict(full_card, verification_status="非法档位"),
            dict(full_card, evidence_links=["https://sherry-yanqi.github.io/loop"]),
            dict(full_card, evidence_links=[{"url": "https://example.org/x", "unknown": 1}]),
            dict(full_card, verified_items=["我的持仓加仓"]),
            dict(full_card, unverified_items=["联系 test@example.org"]),
            dict(full_card, falsifies_id="val-full-01"),
            dict(full_card, verified_at="2026-12-28"),
            dict(full_card, valid_until="2026-13-40"),
            dict(full_card, verification_date="not-a-date"),
            dict(full_card, source_accuracy=105),
            dict(full_card, source_accuracy=-1),
            dict(full_card, source_accuracy=True),
            dict(full_card, source_accuracy={"rate": 50, "correct": 6, "total": 5}),
            dict(full_card, early_signal={"action_tier": "直接满仓"}),
            dict(full_card, early_signal={"unknown_key": "bad"}),
            dict(full_card, early_signal={"core_claim": "我的成本价 10 元"}),
            dict(full_card, source_tier="未核实", verified=True),
            # Composite card 10-field & dedup negative cases (retained from original P0 suite)
            dict(full_card, source_tier="未知等级"),
            dict(full_card, verified="yes"),
            dict(full_card, published_at="2026-12-28", original_date="2026-12-28"),
            dict(full_card, published_at="2026-12-25", original_date="2026-12-26"),
            dict(full_card, change_type="随便分类"),
            dict(full_card, trigger_price=True),
            dict(full_card, trigger_price=float("nan")),
            dict(full_card, next_check_date="2026-13-40"),
            dict(full_card, active_conclusion="我的持仓加仓"),
            dict(full_card, invalidation_line="联系 test@example.org"),
            dict(full_card, superseded_by="val-full-01"),
            dict(full_card, topic_key="bad key with spaces"),
            dict(full_card, conclusion_history=[{"date": "2026-12-28", "conclusion": "未来日期"}]),
            dict(full_card, conclusion_history=[{"date": "2026-12-20", "conclusion": "ok", "source": "https://sherry-yanqi.github.io/x"}]),
            dict(full_card, conclusion_history=[{"date": "2026-12-20", "conclusion": "ok", "unknown": "x"}]),
            dict(full_card, footnotes=[{"note": "ok", "status": "非法状态"}]),
            dict(full_card, footnotes=[{"note": "ok", "unknown": 1}]),
        ]
        for bad_row in bad_cases:
            with self.subTest(bad_row=bad_row), self.assertRaises(ValueError):
                check(batch("bad-val", as_of=at, research=[bad_row]), self.companies)

        # Verify full composite card renders all 10 composite fields + verification fields cleanly
        merged_comp = merge(copy.deepcopy(self.data), batch("sync-val-render", as_of=at, research=[full_card]), at)
        page_comp = render(merged_comp, generated=at)[0].decode()
        rendered_card = page_comp.split('<article id="r-val-full-01"', 1)[1].split("</article>", 1)[0]
        for expected in (
            "来源：一手公告",
            "原发日期 2026-12-26",
            ">已证实<",
            "40–43 元",
            "订单增速跌破 10% 失效",
            "2026-12-30",
            "以交易所正式公告为准",
            "结论变更记录（1 条）",
            "三季报现金流转正",
            "估算口径已被正式公告取代",
        ):
            self.assertIn(expected, rendered_card)

        # Predictions must STILL reject published_at
        with self.assertRaises(ValueError):
            check(batch("bad-pred", as_of=at, predictions=[dict(P, published_at="2026-12-26")]), self.companies)

        # Backward compatibility: legacy batch without new fields still validates & merges,
        # defaults to 未证实, and does NOT enter core top 5
        legacy_row = article("legacy-compat-01", day)
        legacy_batch = batch("sync-legacy-compat", as_of=at, research=[legacy_row])
        check(legacy_batch, self.companies)
        merged = merge(copy.deepcopy(self.data), legacy_batch, at)
        self.assertEqual(merged["research"][-1]["id"], "legacy-compat-01")
        self.assertEqual(resolve_change_type(legacy_row), "新事实")
        self.assertEqual(resolve_published_at(legacy_row), day)
        self.assertFalse(resolve_verified(legacy_row))
        self.assertFalse(is_core_admissible(legacy_row))
        html = card(legacy_row, {}, False)
        self.assertIn("来源：未核实", html)
        self.assertIn(">未证实<", html)

    def test_p0_2_archive_sinking_and_p0_4_explicit_metric_topic_superseded_merge(self):
        """Retains valid P0-2 no-change archive sinking, 7d next_check_date window,
        and P0-4 explicit metric_key / topic_key / superseded_by merge assertions."""
        day = "2026-12-27"
        at = "2026-12-27T12:00:00Z"

        # 1. Real baseline dedup keeps duplicate same-day metric/topic active cards at 0
        core = [r for r in reversed(self.data["research"]) if core_research(r)][:50]
        deduped_real = dedup_research_rows(core)
        self.assertEqual(count_duplicate_metric_cards(deduped_real), 0)

        # 2. P0-2 no-change archive sinking (research + ai_feed) & 7d next_check_date catalyst window
        rows = [
            dict(article("p0-chg-none", day), title="常规周度综述无变化", change_type="无变化", companies=[]),
            dict(article("p0-chg-null", day), title="空变化归档条目", change_type=None, companies=[]),
            _verified_card(
                "p0-cat-in",
                day,
                title="七日内检查节点样例",
                next_check_date="2026-12-30",
            ),
            _verified_card(
                "p0-cat-out",
                day,
                title="超七日检查节点样例",
                next_check_date="2027-01-20",
            ),
            # 3. P0-4 explicit metric_key / topic_key / superseded_by merge
            dict(
                article("m-est", day),
                title="纳指估算溢价 14.1%",
                fact="估算溢价约 14.1%。",
                metric_key="etf-513100-prem",
                source_tier="机构研报",
                verified=False,
                companies=[],
            ),
            dict(
                article("m-off", day),
                title="纳指官方净值溢价 14.4%",
                fact="官方净值计算溢价约 14.4%。",
                metric_key="etf-513100-prem",
                source_tier="一手公告",
                verified=True,
                companies=[],
            ),
            dict(article("t-1", day), title="机器人上游叙事", topic_key="robot-chain-test", companies=[]),
            dict(
                article("t-2", day),
                title="机器人降温公告",
                topic_key="robot-chain-test",
                source="https://www.cninfo.com.cn/new/disclosure/detail?id=9",
                source_tier="一手公告",
                companies=[],
            ),
            dict(article("s-old", day), title="旧版估算口径", superseded_by="s-new", companies=[]),
            dict(article("s-new", day), title="新版官方口径", companies=[]),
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
            ),
            dict(
                id="p0-ai-cat-in",
                date=day,
                title="七日内检查节点样例",
                category="系统优化",
                summary="【值不值用】待 12-30 复核。",
                source="https://example.org/ai-cat-in",
                next_check_date="2026-12-30",
            ),
            dict(
                id="p0-ai-cat-out",
                date=day,
                title="超七日检查节点样例",
                category="系统优化",
                summary="【值不值用】明年 1 月下旬复核。",
                source="https://example.org/ai-cat-out",
                next_check_date="2027-01-20",
            ),
        ]

        deduped = dedup_research_rows(rows[4:])
        self.assertEqual(count_duplicate_metric_cards(deduped), 0)
        self.assertEqual({r["id"] for r in deduped}, {"m-off", "t-2", "s-new"})
        m_card = next(r for r in deduped if r["id"] == "m-off")
        self.assertIn("m-est", m_card["_aliases"])
        self.assertEqual(m_card["_merged_footnotes"][0]["status"], "已被取代")

        merged = merge(copy.deepcopy(self.data), batch("sync-p0-arch-dedup", as_of=at, research=rows, ai_feed=ai_rows), at)
        page = render(merged, generated=at)[0].decode()
        today_sec = page.split('<section id="today">', 1)[1].split("</section>", 1)[0]
        ds = today_sec.split('<details class="approval-drawer">', 1)[0]
        self.assertNotIn("常规周度综述无变化", ds)
        self.assertNotIn("空变化归档条目", ds)
        cat_block = ds.split('data-block="catalysts-7d"', 1)[1]
        self.assertIn("2026-12-30", cat_block)
        self.assertNotIn("2027-01-20", cat_block)

        res_sec = page.split('<section id="research">', 1)[1].split("</section>", 1)[0]
        archive_part = res_sec.split('<details class="archive-pool">', 1)[1]
        self.assertIn("p0-chg-none", archive_part)
        self.assertIn("p0-chg-null", archive_part)
        self.assertIn('id="r-m-off"', res_sec)
        self.assertNotIn('<article id="r-m-est"', res_sec)
        self.assertNotIn('<article id="r-s-old"', res_sec)

        ai_sec = page.split('<section id="ai">', 1)[1].split("</section>", 1)[0]
        self.assertIn("p0-ai-none", ai_sec.split('<details class="archive-pool">', 1)[1])

    def test_blocker1_self_citation_canonical_normalization_anti_bypass(self):
        """Blocker 1: scheme switch (https vs http), www vs bare domain, and tracking
        query (?utm=1 / arbitrary query) MUST all be treated as self-citations (fail-closed)
        and barred from core top 5."""
        # Direct unit probes on _canonical_url_key
        self.assertEqual(
            _canonical_url_key("https://example.com/a"),
            _canonical_url_key("http://example.com/a"),
        )
        self.assertEqual(
            _canonical_url_key("https://www.example.com/a"),
            _canonical_url_key("https://example.com/a"),
        )
        self.assertEqual(
            _canonical_url_key("https://example.com/a"),
            _canonical_url_key("https://example.com/a?utm=1"),
        )
        self.assertEqual(
            _canonical_url_key("https://WWW.Example.COM:443/a/?utm_source=x&fbclid=9#top"),
            _canonical_url_key("http://example.com:80/a"),
        )
        # Distinct path or distinct host remain distinct (no false collision on unrelated evidence)
        self.assertNotEqual(
            _canonical_url_key("https://example.com/a"),
            _canonical_url_key("https://example.com/b"),
        )
        self.assertNotEqual(
            _canonical_url_key("https://example.com/a"),
            _canonical_url_key("https://www.cninfo.com.cn/new/disclosure/detail?id=100"),
        )

        day = "2026-12-27"
        at = "2026-12-27T12:00:00Z"
        bypass_rows = [
            # Variant 1: https vs http
            dict(
                article("bypass-scheme-v", day),
                title="行业专题：协议切换自引绕过样例",
                source="https://example.com/a",
                verification_status="已证实",
                evidence_links=["http://example.com/a"],
                verified_items=["试图用 http 绕过 https 自引检查"],
                change_type="新事实",
                companies=[],
            ),
            # Variant 2: www vs bare domain (both directions, tested on 部分证实 too)
            dict(
                article("bypass-www-p", day),
                title="行业专题：www 前缀自引绕过样例",
                source="https://www.example.com/a",
                verification_status="部分证实",
                evidence_links=["https://example.com/a"],
                verified_items=["试图去掉 www 绕过自引检查"],
                unverified_items=["尚未核验的远期指引"],
                change_type="新事实",
                companies=[],
            ),
            dict(
                article("bypass-bare-to-www", day),
                title="行业专题：裸域加 www 自引绕过样例",
                source="https://example.com/a",
                verification_status="已证实",
                evidence_links=["https://www.example.com/a"],
                verified_items=["试图加 www 绕过自引检查"],
                change_type="新事实",
                companies=[],
            ),
            # Variant 3: tracking parameter ?utm=1 (and combined scheme+www+query)
            dict(
                article("bypass-utm-v", day),
                title="行业专题：跟踪参数自引绕过样例",
                source="https://example.com/a",
                verification_status="已证实",
                evidence_links=["https://example.com/a?utm=1"],
                verified_items=["试图加 ?utm=1 绕过自引检查"],
                change_type="新事实",
                companies=[],
            ),
            dict(
                article("bypass-combined-p", day),
                title="行业专题：组合变体自引绕过样例",
                source="https://example.com/a",
                verification_status="部分证实",
                evidence_links=["http://www.example.com/a/?utm=1&ref=share#frag"],
                verified_items=["试图组合变体绕过自引检查"],
                unverified_items=["待披露细节"],
                change_type="新事实",
                companies=[],
            ),
            # Control: genuinely independent evidence link MUST still pass into core top 5
            _verified_card(
                "bypass-control-valid",
                day,
                title="行业专题：真实独立证据对照组",
                source="https://example.com/a",
                evidence_links=["https://www.cninfo.com.cn/new/disclosure/detail?id=888"],
            ),
        ]

        for row in bypass_rows[:-1]:
            ver = resolve_verification(row)
            self.assertTrue(ver["self_cited_evidence"], row["id"])
            self.assertFalse(ver["core_eligible"], row["id"])
            self.assertTrue(ver["downgraded"], row["id"])
            self.assertIn("禁止自引", ver["downgrade_reason"], row["id"])
            self.assertFalse(is_core_admissible(row), row["id"])

        ctrl_ver = resolve_verification(bypass_rows[-1])
        self.assertFalse(ctrl_ver["self_cited_evidence"])
        self.assertTrue(ctrl_ver["core_eligible"])

        merged = merge(copy.deepcopy(self.data), batch("sync-self-cite-bypass", as_of=at, research=bypass_rows), at)
        page = render(merged, generated=at)[0].decode()
        check_content(page)

        res_sec = page.split('<section id="research">', 1)[1].split("</section>", 1)[0]
        core_top5 = _extract_div(res_sec, "core-top5")
        clue_part = res_sec.split('<details class="clue-pool">', 1)[1]

        self.assertIn('id="r-bypass-control-valid"', core_top5)
        for blocked_id in (
            "bypass-scheme-v",
            "bypass-www-p",
            "bypass-bare-to-www",
            "bypass-utm-v",
            "bypass-combined-p",
        ):
            self.assertNotIn(f'id="r-{blocked_id}"', core_top5, blocked_id)
            self.assertIn(f'id="r-{blocked_id}"', clue_part, blocked_id)
        self.assertIn("核心前五未证实 <b>0</b>", res_sec)

    def test_blocker2_ai_feed_window_60_dedup_priority_before_truncate_and_notice(self):
        """Blocker 2: ai_feed restores [:60] window AFTER deduplication and priority sorting,
        displays explicit truncation count when > 60, and leaves core & early-signal zones intact."""
        # 1. Real 45-batch baseline: 68 raw recent-7-day items dedup to 59 <= 60 -> 0 silent drops
        raw_base, _ = render(self.data)
        self.assertLessEqual(len(raw_base), 600_000)
        page_base = raw_base.decode()
        ai_base = page_base.split('<section id="ai">', 1)[1].split("</section>", 1)[0]
        self.assertIn("近 7 天共 68 条（去重合并后 59 条），已全部展示 59 条，截断 0 条", ai_base)
        self.assertEqual(ai_base.count("<article "), 59)
        # 12-21 & 12-22 items are preserved instead of being silently cut at [:45]
        self.assertIn("Avoca（唯一主攻 · 已合并 3 条）", ai_base)
        self.assertIn("EliseAI（已合并 3 条）", ai_base)

        # 2. Synthetic >60 dataset: verify dedup & priority sorting happen BEFORE [:60] truncation,
        #    explicit notice '近 7 天共 N 条，已展示 60 条，截断 M 条' renders, and core/early-signal unaffected.
        data = copy.deepcopy(self.data)
        data["ai_feed"] = []
        data["meta"]["highlights"] = []
        day = "2026-12-27"
        at = "2026-12-27T12:00:00Z"

        synth_ai = []
        # 1 oldest-date (6 days ago) Tier-0 主攻项目 — MUST survive [:60] even though 64 newer items exist!
        synth_ai.append(
            dict(
                id="ai-prio0-oldest",
                date="2026-12-21",
                title="主攻项目：最早期高优条目不得被日期截断",
                category="商业模式",
                summary="唯一主攻，先做这个试点验证。",
                source="https://example.org/ai-prio0-oldest",
            )
        )
        # 2 duplicate items on the same date & same URL -> should merge into 1 BEFORE counting/truncating
        for suffix in ("a", "b"):
            synth_ai.append(
                dict(
                    id=f"ai-dup-{suffix}",
                    date="2026-12-26",
                    title=f"重复条目样例 {suffix}",
                    category="系统优化",
                    summary="同源同日重复条目，应先去重合并。",
                    source="https://example.org/ai-dup-same",
                )
            )
        # 61 distinct newer Tier-1 items (dates 2026-12-24..2026-12-27)
        for i in range(1, 62):
            d_str = "2026-12-27" if i <= 20 else ("2026-12-26" if i <= 40 else "2026-12-25")
            synth_ai.append(
                dict(
                    id=f"ai-t1-{i:02d}",
                    date=d_str,
                    title=f"海外精选条目 {i:02d}",
                    category="商业模式",
                    summary=f"精选商业模式拆解样本 {i:02d}。",
                    source=f"https://example.org/ai-t1-{i:02d}",
                )
            )
        # 3 newest-date Tier-2 明确不做 items — MUST be truncated first (lowest priority) despite newest date!
        for j in range(1, 4):
            synth_ai.append(
                dict(
                    id=f"ai-t2-skip-{j}",
                    date=day,
                    title=f"明确不做条目 {j}",
                    category="商业模式",
                    summary="结论：不做，直接排除。",
                    source=f"https://example.org/ai-t2-skip-{j}",
                )
            )

        # Total raw active = 1 + 2 + 61 + 3 = 67; after dedup (2 -> 1) = 66; shown = 60; truncated = 6
        # Also include 1 verified core card + 1 qualified early signal to confirm both zones stay unaffected
        core_card = _verified_card("b2-core-ok", day, title="行业专题：ai截断不影响核心前五")
        es_card = dict(
            article("b2-es-ok", day),
            title="早期信号：ai截断不影响早期信号区",
            companies=[],
            early_signal={
                "source_research_type": "供应链草根调研转述",
                "core_claim": "核心客户排产上修",
                "price_valuation_position": "估值处于近五年 15% 分位",
                "independent_corroboration": "上游设备交付周期同步拉长",
                "verification_metric": "下季订单同比 >= 20%",
                "verification_date": "2027-01-20",
                "falsification_condition": "订单同比转负证伪",
                "action_tier": "只观察",
            },
        )

        merged = merge(
            data,
            batch("sync-ai-window-60", as_of=at, research=[core_card, es_card], ai_feed=synth_ai),
            at,
        )
        raw, _ = render(merged, generated=at)
        self.assertLessEqual(len(raw), 600_000)
        page = raw.decode()
        check_content(page)

        ai_sec = page.split('<section id="ai">', 1)[1].split("</section>", 1)[0]
        res_sec = page.split('<section id="research">', 1)[1].split("</section>", 1)[0]
        es_sec = page.split('<section id="early-signals">', 1)[1].split("</section>", 1)[0]
        core_top5 = _extract_div(res_sec, "core-top5")

        # Exact truncation notice required by Blocker 2
        self.assertIn('class="ai-window-note truncated"', ai_sec)
        self.assertIn("近 7 天共 66 条，已展示 60 条，截断 6 条", ai_sec)
        self.assertEqual(ai_sec.count("<article "), 60)

        # Priority-0 oldest-date item survived truncation; deduped pair merged before counting;
        # all 3 newest-date Tier-2 items were truncated because priority sort precedes truncation!
        self.assertIn('id="r-ai-prio0-oldest"', ai_sec)
        self.assertIn("已合并 2 条", ai_sec)
        for j in range(1, 4):
            self.assertNotIn(f'id="r-ai-t2-skip-{j}"', ai_sec)

        # Core top 5 and Early Signal Zone are completely unaffected
        self.assertIn('id="r-b2-core-ok"', core_top5)
        self.assertIn("核心前五未证实 <b>0</b>", res_sec)
        self.assertIn('id="r-b2-es-ok"', es_sec)
