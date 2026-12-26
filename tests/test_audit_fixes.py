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

    def test_explicit_research_links_and_batch_status(self):
        from scripts.build import card
        from scripts.validate import check
        data = load()
        names = {c['id']: c['name'] for c in data['companies']}
        row = next(r for r in data['research'] if r['id'] == 'res-20261220-gigadevice-gs')
        html = card(row, names, False)
        self.assertNotIn('wl-512890', html)
        self.assertIn('同步批次完整性', approvals([], data, {}, date(2026, 12, 20)))
        incoming = {'batch_id': 'test', 'as_of': '2026-12-20T00:00:00Z',
                    'research': [{'id': 'r', 'date': '2026-12-20', 'title': 'T', 'fact': 'F',
                                  'meaning': 'M', 'condition': 'C',
                                  'source': 'https://www.google.com/url?q=https://example.com', 'companies': []}]}
        with self.assertRaisesRegex(ValueError, 'Gmail 跳转链接'):
            check(incoming, set(names))

    def test_pool_conclusions_and_background(self):
        data = load()
        data = dict(data, companies=[presentation(c, data) for c in data['companies']])
        for c in data['companies']:
            self.assertNotEqual(c.get('decision', {}).get('empty'), '等待关注条件兑现后复核')
            self.assertNotIn('新纳入观察池，研究资料尚待补充', c.get('business', ''))
        for cid in ('wl-513180', 'wl-513500'):
            c = next(c for c in data['companies'] if c['id'] == cid)
            self.assertEqual(c['decision']['buy'], '无明确价格门槛')
        # res-20261220-gigadevice-gs has no companies field membership and must
        # not rewrite the dividend ETF's buy condition by mentioning its name.
        dividend = next(c for c in data['companies'] if c['id'] == 'wl-512890')
        self.assertEqual(dividend['decision']['buy'], '无明确价格门槛')

    def test_new_research_visible(self):
        data = load()
        html = approvals([], data, {}, date(2026, 12, 18))
        self.assertIn('当日新增研究', html)
        self.assertIn('href="#r-res-radar-hstech-20261218"', html)

    def test_core_boundary_and_long_node_threshold(self):
        from scripts.build import card, core_research
        data = load()
        by_id = {r['id']: r for r in data['research']}
        for rid in ('v23-financial-wl-catl', 'res-dec-cmb-20261217',
                    'res-forecast-catl-20261217', 'res-new-zijin-20261217',
                    'res-hikvision-deep-20261217', 'res-lead-baofeng-pe-20261218'):
            self.assertFalse(core_research(by_id[rid]), rid)
        for rid in ('res-silver-economy-20261217', 'res-bili-us-grid-clean-20261218',
                    'res-20261220-ai-power-semi', 'res-20261218-robot-signal-moons'):
            self.assertTrue(core_research(by_id[rid]), rid)
        short = card(dict(id='short', title='T', date='2026-12-18', meaning='结论', fact='事实'), {}, False)
        long = card(dict(id='long', title='T', date='2026-12-18', meaning='结论', fact='事实', logic='条件'), {}, False)
        self.assertNotIn('class="long-node"', short)
        self.assertIn('class="long-node"', long)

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
        from datetime import timedelta
        next_day = date.fromisoformat(q['date']) + timedelta(days=1)
        c = dict(c, decision=dict(c['decision'], upper=100, lower=0))
        html = approvals([c], data, prices, next_day)
        self.assertIn(format(q["close"], ".4f"), html)
        panel = company(c, data, [], prices, next_day)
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
        self.assertEqual(cards['wl-601816']['decision']['buy'], '无明确价格门槛')
        self.assertNotIn('nav_label', cards['wl-512890'])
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
