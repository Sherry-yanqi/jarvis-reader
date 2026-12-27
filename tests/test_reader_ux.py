import re
import unittest
from datetime import date, datetime, timezone
from html.parser import HTMLParser

from scripts.build import approvals, catalysts, company, render, signals
from scripts.fetch_prices import quote_from_bars
from scripts.validate import load
from tests.test_v21 import O, P


class ReaderCounts(HTMLParser):
    def __init__(self, raw):
        super().__init__()
        self.cards = {}
        self.visible = []
        self.panels = set()
        self.labels = []
        self.badges = self.interactive = self.depth = 0
        self.current = self.in_summary = self.in_label = None
        self.feed(raw.decode())
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = attrs.get('class', '').split()
        if self.in_summary and tag in ('a', 'button', 'details', 'input', 'select', 'textarea', 'summary'):
            self.interactive += 1
        if tag == 'summary':
            self.in_summary = True
        if tag == 'details':
            self.depth += 1
            if 'company' in classes:
                self.current = attrs['id']
                self.card_depth = self.depth
                self.cards[self.current] = 0
                if 'hidden' not in attrs:
                    self.visible.append(self.current)
        if self.current and 'decision' in classes and not self.in_summary:
            self.panels.add(self.current)
        if 'badge' in classes:
            self.badges += 1
            if self.current:
                self.cards[self.current] += 1
                if self.in_summary:
                    self.in_label = True
                    self.labels.append('')

    def handle_data(self, text):
        if self.in_label:
            self.labels[-1] += text

    def handle_endtag(self, tag):
        if tag == 'summary':
            self.in_summary = False
        if tag == 'span':
            self.in_label = False
        if tag == 'details':
            if self.current and self.depth == self.card_depth:
                self.current = None
            self.depth -= 1


class ReaderUX(unittest.TestCase):
    def test_counts(self):
        data = load()
        raw, _ = render(data)
        counts = ReaderCounts(raw)
        expected = {'c-' + row['id'] for row in data['companies'] if row.get('active', True)}
        maximum = max(counts.cards.values())
        labeled = sum(bool(re.search('红线|接近|有效|过期|待复核', text)) for text in counts.labels)
        print(f'Reader UX: cards={len(expected)} details={len(counts.panels)} default={len(counts.visible)} '
              f'badges={counts.badges} max_per_card={maximum} summary_interactive={counts.interactive} '
              f'labeled_dots={labeled}/{len(counts.labels)} bytes={len(raw)}')
        self.assertEqual(set(counts.cards), expected)
        self.assertEqual(counts.panels, expected)
        self.assertEqual(labeled, len(counts.labels))
        self.assertEqual(labeled, len(expected))
        self.assertLessEqual(maximum, 2)
        self.assertLessEqual(counts.badges, 38)
        self.assertTrue(0 < len(counts.visible) <= 10)
        self.assertEqual(counts.interactive, 0)
        # 350 KB is a warning threshold in build.bounded(); 600 KB is the hard ceiling.
        self.assertLessEqual(len(raw), 600_000)
        self.assertIn('aria-pressed="true"', raw.decode())
        self.assertEqual(raw.count(b'<table'), raw.count(b'<div class="table-scroll"><table'))

    def test_snapshot_filter_and_fallback(self):
        data = load()
        data['meta']['as_of'] = '2026-12-22T00:00:00Z'
        data['meta']['highlights'] = []
        data.update(research=[], observations=[], predictions=[], evaluations=[])
        for row in data['companies']:
            row['updates'] = []
            row['decision']['date'] = '2026-12-20'
        self.assertEqual(len(ReaderCounts(render(data)[0]).visible), 10)
        data['companies'][0]['decision']['date'] = '2026-12-21'
        data['meta']['as_of'] = '2026-12-22T00:00:01Z'
        raw = render(data)[0]
        self.assertEqual(ReaderCounts(raw).visible, ['c-' + data['companies'][0]['id']])
        self.assertNotIn('近 48h 无新增', raw.decode())
        data['meta']['as_of'] = '2027-01-04T12:00:00Z'
        raw = render(data)[0]
        self.assertIn('近 48h 无新增，已展示最近更新', raw.decode())
        self.assertEqual(ReaderCounts(raw).visible, ['c-' + data['companies'][0]['id']])
        self.assertNotIn('过期', ReaderCounts(raw).labels[0])
        self.assertIn('过期 1 天', ReaderCounts(raw).labels[1])

    def test_thresholds_and_redline(self):
        for close, expected in ((100, False), (105, True), (110, True), (110.01, False)):
            decision = dict(quote={'close': close}, upper=100, blocked=False)
            red, gap, near = signals(decision)
            self.assertEqual(near, expected)
            self.assertFalse(red)
            if close == 105:
                self.assertEqual(gap, 5)
        self.assertEqual(signals(dict(decision, quote=None)), (False, None, False))
        self.assertEqual(signals(dict(decision, upper=None)), (False, None, False))
        self.assertTrue(signals(dict(decision, redline_price=111))[0])
        self.assertFalse(signals(dict(decision, blocked=True, quote={'close': 105}))[2])

    def test_report_pending_until_evaluation(self):
        data = load()
        bank = next(row for row in data['companies'] if row['id'] == P['company'])
        data['meta']['as_of'] = '2027-01-03T00:00:00Z'
        data['predictions'] = [dict(P, accepted_at='2026-12-21T00:00:00Z')]
        data['evaluations'] = [dict(prediction_id='p', status='待验证')]
        self.assertNotIn('待验收', company(bank, data, []))
        data['observations'].append(O)
        self.assertIn('待验收', company(bank, data, []).split('</summary>')[0])
        data['evaluations'].append(dict(prediction_id='p', status='符合预期'))
        self.assertNotIn('待验收', company(bank, data, []))

    def test_overview_uses_quotes_not_category(self):
        data = load()
        bank = next(row for row in data['companies'] if row['id'] == 'wl-cmb')
        bank['decision'].update(upper=40, lower=30, category='距击球上限 5% 内')
        stamp = datetime(2026, 12, 18, 9, tzinfo=timezone.utc)
        prices = {'sh600036': quote_from_bars('sh600036', [('2026-12-17', 41), ('2026-12-18', 42)], 'fixture', stamp)}
        self.assertIn('近触发 · 0', approvals([bank], data, {}, stamp.date()))
        html = approvals([bank], data, prices, stamp.date())
        self.assertIn('近触发 · 1', html)
        self.assertIn('<a href="#c-wl-cmb">招商银行距门槛高 5.00%</a>', html)
        self.assertNotIn('class="urgent">招商银行', html)
        bank['decision'].update(upper=43, redline_price=42)
        html = approvals([bank], data, prices, stamp.date())
        self.assertIn('红线触发 · 1', html)
        self.assertNotIn('待买入复核', html)
        self.assertIn('badge red">红线触发', company(bank, data, [], prices, stamp.date()))

    def test_explicit_event_window(self):
        text = '2027年1月19日年报；2026-12-20 当天；2027-01-20 超期；2026-12-21 发布；2026-12-32 无效；明年一月'
        events = catalysts({'decision': {'next': text}}, date(2026, 12, 20))
        self.assertEqual([day.isoformat() for day, _ in events], ['2026-12-21', '2027-01-19'])
