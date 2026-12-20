import copy
import unittest
from datetime import date
from unittest.mock import patch
from scripts.build import render, decision_panel, approvals, links, company
from scripts.decisions import effective, conflicts
from scripts.fetch_prices import symbols
from scripts.validate import load, check_decision_semantics
from scripts import inbox
from tests.test_v21 import mail, SENDER, KEY

TODAY = date(2026, 12, 18)

class DecisionLoop(unittest.TestCase):
    def setUp(self):
        self.data = load()
        self.c = next(c for c in self.data['companies'] if c['id'] == 'wl-cmb')
        from scripts.fetch_prices import quote_from_bars
        from datetime import datetime, timezone
        self.prices = {'sh600036': quote_from_bars('sh600036', [('2026-12-17',42), ('2026-12-18',42.78)], 'fixture', datetime(2026,12,18,9,tzinfo=timezone.utc))}

    def test_buy_approval_and_conflict_fail_closed(self):
        self.assertTrue(effective(self.c,self.data,self.prices,TODAY)['triggered'])
        bad = copy.deepcopy(self.data)
        obs = next(o for o in bad['observations'] if o['company']=='wl-cmb' and o['metric']=='营收增速' and o['period']=='2026Q1-Q3')
        obs['value'] = 2.38
        self.assertFalse(effective(self.c,bad,self.prices,TODAY)['triggered'])
        self.assertIn('待核实',decision_panel(self.c,bad,self.prices,TODAY))
        self.assertIn('暂缓审批',approvals([self.c],bad,self.prices,TODAY))

    def test_precision_and_staleness(self):
        catl = copy.deepcopy(next(c for c in self.data['companies'] if c['id']=='wl-catl'))
        catl['financials'][0]['display']='21'
        self.assertTrue(conflicts(catl,self.data))
        self.c['decision']['date']='2026-09-18'
        d=effective(self.c,self.data,self.prices,TODAY)
        self.assertTrue(d['stale'])
        self.assertFalse(d['triggered'])
        self.assertIn('待复核',decision_panel(self.c,self.data,self.prices,TODAY))

    def test_threshold_missing_and_dual_market(self):
        c=next(c for c in self.data['companies'] if c['id']=='wl-zijin')
        d=effective(c,self.data,{},TODAY)
        self.assertIsNone(d['quote'])
        self.assertIn('H 股无明确门槛',d['buy'])
        self.assertNotIn('class="track"',decision_panel(c,self.data,{},TODAY))
        for code in ('512890','513180','513500','601816'):
            self.assertEqual(symbols({'name':code}),['sh'+code])

    def test_shared_decisions_and_history(self):
        page=render(self.data,prices=self.prices)[0].decode()
        for label in ('价格触发（待买入）','距击球上限 5% 内','距击球上限 10% 内','结论变更','红线临近或冲突暂缓','新入选或剔除','48h 只看变化','净值待补','已被 2026-12-18 结论取代','价格截至 2026-12-18','周末休市','原发日期'):
            self.assertIn(label,page)
        self.assertLessEqual(page.count(self.c['decision']['empty']),3)  # +1: PR #10 shows conclusion in collapsed summary
        self.assertIn('引用观察池结论：招商银行',page)
        self.assertNotIn('研究尚未完成',page)
        self.assertNotRegex(page, r'<summary\b[^>]*>(?:(?!</summary>).)*<details\b')

    def test_decision_field_semantics(self):
        rows = [c for c in self.data['companies'] if c['id'] in ('wl-513180','wl-mindray','wl-hstech','wl-hikvision')]
        check_decision_semantics(rows)
        fund = next(c for c in rows if c['id']=='wl-513180')
        self.assertEqual(fund['decision']['buy'], '无明确价格门槛')
        self.assertEqual(fund['decision']['sell'], '退出条件待研究')
        bad = copy.deepcopy(rows)
        bad[0]['decision']['sell'] = '等跌到 160 元再买'
        with self.assertRaisesRegex(ValueError, '卖出栏包含买入条件'):
            check_decision_semantics(bad)

    def test_near_trigger_bands(self):
        c = copy.deepcopy(next(c for c in self.data['companies'] if c['id']=='wl-cmb'))
        c['decision'].update({'date':'2026-12-18', 'upper':40, 'lower':30, 'buy':'30–40 元'})
        from datetime import date
        from scripts.fetch_prices import quote_from_bars
        from datetime import datetime, timezone
        q = quote_from_bars('sh600036', [('2026-12-17',41.5), (TODAY.isoformat(),41.6)], 'fixture',
                            datetime(2026,12,18,9,tzinfo=timezone.utc))
        page = approvals([c], self.data, {'sh600036':q}, TODAY)
        self.assertIn('距击球上限 5% 内',page)
        self.assertIn('41.60 · 12-18 收盘',page)  # PR #10 approval price/date format
        q10 = quote_from_bars('sh600036', [('2026-12-17',43.9), (TODAY.isoformat(),44.0)], 'fixture',
                              datetime(2026,12,18,9,tzinfo=timezone.utc))
        page10 = approvals([c], self.data, {'sh600036':q10}, TODAY)
        self.assertIn('距击球上限 10% 内',page10)

    def test_named_near_trigger_examples_ignore_old_decision_date(self):
        companies = copy.deepcopy(self.data['companies'])
        selected = [c for c in companies if c['id'] in ('wl-zijin','wl-innolight')]
        self.assertEqual(len(selected), 2)
        for c in selected:
            c['decision']['date'] = '2026-12-18'
        from scripts.fetch_prices import quote_from_bars
        from datetime import datetime, timezone
        stamp = datetime(2026,12,20,9,tzinfo=timezone.utc)
        prices = {'sh601899': quote_from_bars('sh601899',[('2026-12-19',24.9),('2026-12-20',25.04)],'fixture',stamp),
                  'sh300308': quote_from_bars('sh300308',[('2026-12-19',451.0),('2026-12-20',452.0)],'fixture',stamp)}
        page = approvals(selected, self.data, prices, date(2026,12,20))
        self.assertIn('距击球上限 5% 内', page)
        self.assertIn('距击球上限 10% 内', page)

    def test_duplicate_source_is_rendered_once(self):
        url = 'https://example.org/report'
        rendered = links({'source':url,'links':[{'url':url}], 'where':url})
        self.assertEqual(rendered.count('原始来源 ↗'),1)

    def test_minimax_replacement_respects_english_word_boundaries(self):
        from scripts.build import clean
        self.assertEqual(clean('MiniMax'), 'MiniMax')
        self.assertEqual(clean('MI净息差AX'), 'MiniMax')
        self.assertEqual(clean('nimble minimum'), 'nimble minimum')

    def test_new_sections_and_collapsible_approval_and_sources(self):
        page = render(self.data, prices=self.prices)[0].decode()
        for label in ('个股观察池', '核心研报', '海外 AI', '今日审批单', '同步批次完整性'):
            self.assertIn(label, page)
        self.assertNotIn('MI净息差AX', page)
        self.assertIn('MiniMax', page)
        self.assertIn('<summary>来源 ', page)
        self.assertIn('class="pending-pool"', page)

    def test_baofeng_background_source_label_once(self):
        c = next(c for c in self.data['companies'] if c['id']=='wl-baofeng')
        rendered = company(c, self.data, [], self.prices, TODAY)
        section = rendered.split('公司底色',1)[1].split('近期节点',1)[0]
        self.assertIn('<details class="source-list"><summary>来源 9 条</summary>', section)
        self.assertEqual(section.count('<details class="source-list">'),1)
        company_summary = rendered.split('</summary>', 1)[0]
        self.assertNotIn('<details class="source-list">', company_summary)
        self.assertIn('<details class="source-list">', rendered)
        self.assertNotRegex(section, r'<summary\b[^>]*>(?:(?!</summary>).)*<details\b')
        for item in c['links']:
            self.assertIn(item['url'].replace('&', '&amp;'), section)
        self.assertIn('class="source-toggle"', rendered)
        self.assertIn('data-target="sources-wl-baofeng"', rendered)

    def test_nodes_only_open_latest_and_section_names_match_tabs(self):
        rendered = company(self.c, self.data, [], self.prices, TODAY)
        nodes = rendered.split('<details class="node ')
        self.assertGreater(len(nodes), 2)
        self.assertIn(' open>', nodes[1])
        self.assertNotIn(' open>', ''.join(nodes[2:]))
        page = render(self.data, prices=self.prices)[0].decode()
        self.assertIn('<section id="pool"><h2>个股观察池', page)
        self.assertIn('<section id="research"><h2>核心研报', page)
        self.assertNotIn('离门槛还差多少：无明确门槛价', page)

    def test_conclusion_uses_related_sources_and_calendar_dates(self):
        ids = ('wl-512890', 'wl-513180', 'wl-513500', 'wl-601816')
        for cid in ids:
            c = next(row for row in self.data['companies'] if row['id'] == cid)
            rendered = company(c, self.data, [], self.prices, TODAY)
            line = rendered.split('唯一生效结论', 1)[1].split('</small>', 1)[0]
            has_explicit_source = bool(c.get('links')) or any(
                o.get('source') for o in self.data['observations'] if o['company'] == cid
            ) or any(cid in r.get('companies', []) and r.get('source') for r in self.data['research'])
            if has_explicit_source:
                self.assertIn('<a ', line, cid)
                self.assertNotIn('来源待补', line, cid)
            else:
                self.assertIn('来源待补', line, cid)
            self.assertNotIn('T00:00:00Z', line, cid)
            self.assertNotIn('T12:00:00Z', line, cid)
            self.assertNotIn('<details', line, cid)

    def test_node_summary_is_not_repeated_as_new_fact(self):
        data = copy.deepcopy(self.data)
        data['research'].append({'id':'node-dedupe','date':TODAY.isoformat(),'title':'测试节点',
            'fact':'事实甲。事实乙。事实丙。','meaning':'意义。','condition':'条件。',
            'source':'https://example.org/report','companies':['wl-cmb']})
        rendered = company(self.c, data, [], self.prices, TODAY)
        self.assertEqual(rendered.count('事实甲。事实乙。'),1)
        self.assertIn('新增事实</em>　事实丙。',rendered)

    def test_strict_signatures(self):
        raw=mail(b'{}')
        self.assertEqual(inbox.parse(raw,SENDER,KEY,strict=True),{})
        for key,message in [('',raw),('short',raw),(KEY[::-1],raw),(KEY,mail(b'{}',signed=False))]:
            with self.subTest(key=bool(key)),self.assertRaises(ValueError):
                inbox.parse(message,SENDER,key,strict=True)
        with patch.object(inbox.imaplib,'IMAP4_SSL') as connect, patch.dict('os.environ',{'REPORT_SENDER':SENDER,'PUBLIC_REVIEW_KEY':'','REQUIRE_REVIEW_SIGNATURE':'true'}):
            with self.assertRaises(ValueError):inbox.receive(self.fail)
            connect.assert_not_called()
