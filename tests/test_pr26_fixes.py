import copy
import re
import unittest

from scripts.build import presentation, render
from scripts.validate import load


class Pr26Fixes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load()
        cls.page = render(cls.data)[0].decode()

    def test_report_premium_warning_is_explicit_and_dated(self):
        today = self.page.split('<section id="today">')[1].split('</section>')[0]
        self.assertIn('高溢价别碰：纳指 513100 报告溢价 20.33%', today)
        self.assertIn('2026-12-26，历史数据，买前重查', today)
        target = re.search(r'class="premium-warning"><a href="#([^"]+)"', today)[1]
        self.assertIn(f'id="{target}"', self.page)
        data = copy.deepcopy(self.data)
        data['research'].append(dict(id='premium-new', date='2026-12-27',
                                    title='溢价更新', fact='513100 溢价约 2.5%。', companies=[]))
        page = render(data)[0].decode()
        self.assertNotIn('高溢价别碰：纳指 513100', page.split('</section>')[0])

    def test_nav_is_bound_to_security_clause(self):
        row = next(r for r in self.data['research'] if r['id'] == 'res-20261221-etf-p0-fix')
        data = dict(self.data, research=[row])
        for code in ('513100', '513500', '513180'):
            c = dict(id='test-' + code, name='ETF（' + code + '）',
                     decision={'empty': '结论待补', 'buy': '无明确价格门槛'})
            # Exercise this previously unsafe path even when company metadata is present.
            data['research'] = [dict(row, companies=[c['id']])]
            view = presentation(c, data)
            if code == '513180':
                self.assertEqual(view['nav_label'], '净值 0.4441（实际净值日期 12-18）')
            else:
                self.assertNotIn('nav_label', view)
        # Original public report still associates 0.4441 with 513180.
        self.assertIn('513180)12月18日净值0.4441元', self.page)

    def test_rendered_conflict_keeps_nav_with_its_security(self):
        self.assertNotIn('513100 溢价约 19.22%，净值 0.4441', self.page)
        self.assertIn('<em>冲突裁决</em> 同日同指标口径裁决：以生效口径（'
                      '513100 溢价约 19.22%；513180 净值 0.4441 元）', self.page)

    def test_paused_project_never_in_main_direction(self):
        ai = self.page.split('<section id="ai">')[1].split('</section>')[0]
        self.assertNotIn('标书', ai.split('<details id="ai-list">')[0])
        main = ai.split('主攻项目（')[1].split('暂缓 / 借鉴与精选')[0]
        self.assertNotIn('标书', main)
        self.assertIn('标书审查（已暂停，仅供历史参考）', ai)
        self.assertIn('30 天 AI 流程改造', ai)
        self.assertEqual(self.page.count('id="r-ai-20261222-cn-bid-review"'), 1)

    def test_count_explanation_is_in_research_details(self):
        note = '未证实 43 条含线索池 37 条、无新变化归档 6 条'
        self.assertIn(note, self.page.split('<details id="research">')[1])
        self.assertNotIn(note, self.page.split('<section id="today">')[1].split('</section>')[0])
        self.assertIn('核心前五未证实 <b>0</b>', self.page)

    def test_early_signal_plain_language_risk(self):
        from tests.test_v21 import article
        data = copy.deepcopy(self.data)
        row = dict(article('risk-signal', '2026-12-27'), companies=[], early_signal={
            'source_research_type': '供应链草根调研转述',
            'core_claim': '核心客户排产上修',
            'price_valuation_position': '估值处于近五年 15% 分位',
            'independent_corroboration': '上游设备交付周期同步拉长',
            'verification_metric': '下季订单同比 >= 20%',
            'verification_date': '2027-01-20',
            'falsification_condition': '订单同比转负证伪',
            'action_tier': '只观察',
        })
        data['research'].append(row)
        page = render(data)[0].decode()
        early = page.split('<details id="early-signals">')[1].split('<details id="research">')[0]
        self.assertIn('转述调研不是公告，可信度要打折，仓位也要打折，等验证后再决定。', early)
        self.assertIn('id="r-risk-signal"', early)
