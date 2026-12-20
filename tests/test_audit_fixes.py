import unittest
from datetime import date
from scripts.build import render, approvals, price_strip, presentation, company
from scripts.validate import load


class AuditFixes(unittest.TestCase):
    def test_research_isolated(self):
        raw, _ = render(load())
        research = raw.decode().split('<article')[1:]
        self.assertTrue(research)
        for card in research:
            self.assertNotIn('现在怎么办', card.split('</article>')[0])

    def test_pool_conclusions_and_background(self):
        data = load()
        data = dict(data, companies=[presentation(c, data) for c in data['companies']])
        for c in data['companies']:
            self.assertNotEqual(c.get('decision', {}).get('empty'), '等待关注条件兑现后复核')
            self.assertNotIn('新纳入观察池，研究资料尚待补充', c.get('business', ''))
        for cid, text in [('wl-512890', '1.200'), ('wl-513180', '0.4400'), ('wl-513500', '2%')]:
            c = next(c for c in data['companies'] if c['id'] == cid)
            self.assertIn(text, c['decision']['buy'])

    def test_new_research_visible(self):
        data = load()
        html = approvals([], data, {}, date(2026, 12, 18))
        self.assertIn('当日新增研究', html)
        self.assertIn('res-radar-hstech-20261218', html)

    def test_precision_and_price_date(self):
        from scripts.fetch_prices import symbols
        data = load()
        c = next(c for c in data['companies'] if c['id'] == 'wl-512890')
        import json
        from scripts.validate import ROOT
        prices = json.loads((ROOT / 'data/prices.json').read_text())['quotes']
        q = prices[symbols(c)[0]]
        self.assertIn(format(q['close'], '.4f'), price_strip(c, prices))
        self.assertIn("净值待补", price_strip(c, {}))
        c = dict(c, decision=dict(c['decision'], upper=100, lower=0))
        html = approvals([c], data, prices, date(2026, 12, 19))
        self.assertIn(format(q["close"], ".4f"), html)
        panel = company(c, data, [], prices, date(2026, 12, 19))
        self.assertIn("现价 " + format(q["close"], ".4f"), panel)
        self.assertIn("击球上限 100.0000", panel)
        self.assertIn(q['date'][5:] + ' 收盘', html)
        self.assertIn('上一交易日收盘，下一交易日复核', html)

    def test_article_link_after_body(self):
        from scripts.build import card
        html = card(dict(id='r', title='报告', date='2026-12-18', companies=['x'],
                         meaning='独立结论', condition='正文末尾'), {'x': '甲公司'}, False)
        self.assertLess(html.index('本文结论'), html.index('正文末尾'))
        self.assertLess(html.index('正文末尾'), html.index('引用观察池结论：甲公司'))

    def test_specific_entry_conditions(self):
        data = load()
        cards = {c['id']: presentation(c, data) for c in data['companies']}
        self.assertRegex(cards['wl-mindray']['decision']['buy'], '160')  # PR #11 reviewed buy text: 约 160 元附近
        self.assertNotIn('京沪高铁', cards['wl-512890']['decision']['buy'])
        self.assertIn('5.2 元', cards['wl-601816']['decision']['buy'])
        self.assertIn('12-16', cards['wl-512890']['nav_label'])
        self.assertNotIn('nav_label', cards['wl-513180'])

    def test_missing_and_duplicate_conclusions(self):
        data = load()
        c = next(c for c in data['companies'] if c['id'] == 'wl-512890')
        self.assertIn('结论待补', company(c, dict(data, research=[]), []).split('</summary>')[0])
        same = dict(c, decision=dict(c['decision'], empty='分批观察', buy='分批观察'))
        self.assertEqual(company(same, data, []).split('</summary>')[0].count('分批观察'), 1)

    def test_latest_background_without_mutation(self):
        data = load()
        c = next(c for c in data['companies'] if c['id'] == 'wl-zijin')
        c = dict(c, updates=[dict(date='2026-12-20', text='最新公告摘要'),
                             dict(date='2026-12-19', text='旧公告摘要')])
        self.assertEqual(presentation(c, data)['business'], '最新公告摘要')
        self.assertIn('新纳入观察池，研究资料尚待补充', c['business'])
