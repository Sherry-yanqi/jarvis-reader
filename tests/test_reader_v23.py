import copy
import unittest
from datetime import date
from unittest.mock import patch
from scripts.build import render, decision_panel, approvals
from scripts.decisions import effective, conflicts
from scripts.fetch_prices import symbols
from scripts.validate import load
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
        for label in ('价格触发（待买入）','结论变更','红线临近或冲突暂缓','新入选或剔除','48h 只看变化','净值待补','已被 2026-12-18 结论取代'):
            self.assertIn(label,page)
        self.assertGreater(page.count(self.c['decision']['empty']),2)
        self.assertNotIn('研究尚未完成',page)

    def test_strict_signatures(self):
        raw=mail(b'{}')
        self.assertEqual(inbox.parse(raw,SENDER,KEY,strict=True),{})
        for key,message in [('',raw),('short',raw),(KEY[::-1],raw),(KEY,mail(b'{}',signed=False))]:
            with self.subTest(key=bool(key)),self.assertRaises(ValueError):
                inbox.parse(message,SENDER,key,strict=True)
        with patch.object(inbox.imaplib,'IMAP4_SSL') as connect, patch.dict('os.environ',{'REPORT_SENDER':SENDER,'PUBLIC_REVIEW_KEY':'','REQUIRE_REVIEW_SIGNATURE':'true'}):
            with self.assertRaises(ValueError):inbox.receive(self.fail)
            connect.assert_not_called()
