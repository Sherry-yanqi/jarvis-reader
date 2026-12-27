import copy
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from scripts.build import badge, dated_research, heading, company, excerpt, price_strip, render, tone
from scripts.fetch_prices import (fetch, quote_from_bars, symbols, tencent, yahoo,
                                 update, valid_quote)
from scripts.validate import check_language, load

NOW = datetime(2026, 12, 18, 9, tzinfo=timezone.utc)
BARS = [('2026-12-16', 100), ('2026-12-17', 102), ('2026-12-18', 105)]


def quote(symbol='sz300750'):
    return quote_from_bars(symbol, BARS, 'fixture', NOW)


class Prices(unittest.TestCase):
    def test_symbols_and_new_targets(self):
        self.assertEqual(symbols({'name': '腾讯 0700 / 阿里 9988 / 美团 3690'}),
                         ['hk00700', 'hk09988', 'hk03690'])
        actual = {s for c in load()['companies'] for s in symbols(c)}
        self.assertTrue({'sz300750', 'sh601899', 'hk02899', 'sz300308', 'sh601872'} <= actual)
        self.assertEqual(symbols({'name': '人形机器人板块'}), [])

    def test_provider_payloads_and_percentage(self):
        with patch('scripts.fetch_prices.request_json', return_value={
                'data': {'sz300750': {'day': [[d, '1', str(c), '1', '1'] for d, c in BARS]}}}) as request:
            q = tencent('sz300750', NOW)
            self.assertIn('param=', request.call_args.args[0])
            self.assertEqual(q['close'], 105)
            self.assertAlmostEqual(q['change_pct'], 2.9412)
        times = [int(datetime.fromisoformat(d+'T08:00:00+00:00').timestamp()) for d, _ in BARS]
        with patch('scripts.fetch_prices.request_json', return_value={'chart': {'result': [{
                'timestamp': times, 'indicators': {'quote': [{'close': [100, 102, 105]}]}}]}}) as request:
            self.assertEqual(yahoo('hk00700', NOW)['currency'], 'HKD')
            self.assertIn('/0700.HK?', request.call_args.args[0])

    def test_intraday_removed_and_history_bounded(self):
        early = datetime(2026, 12, 18, 7, 35, tzinfo=timezone.utc)
        self.assertEqual(quote_from_bars('hk00700', BARS, 'test', early)['date'], '2026-12-17')
        self.assertEqual(quote_from_bars('sz300750', BARS, 'test', early)['date'], '2026-12-18')
        bars = [(f'2026-11-{i:02}', 100+i) for i in range(1, 31)] + BARS
        self.assertEqual(len(quote_from_bars('sz300750', bars, 'test', NOW)['history']), 30)

    def test_fallback_failure_and_stale(self):
        c = [{'name': '公司 300750'}]
        old = quote()
        def fail(*args):
            raise OSError('offline')
        result = fetch(c, current=NOW, providers=[fail, lambda *_: old])
        self.assertEqual(result['quotes']['sz300750'], old)
        cached = copy.deepcopy(result)
        result = fetch(c, cached, NOW, [fail, fail])
        self.assertEqual(result['quotes'], cached['quotes'])
        self.assertIn('retained', result['errors']['sz300750'])
        stale = quote_from_bars('sz300750', BARS[:2], 'old', NOW)
        result = fetch(c, cached, NOW, [lambda *_: stale, fail])
        self.assertEqual(result['quotes'], cached['quotes'])
        self.assertEqual(cached['quotes']['sz300750'], old)
        fresh = fetch(c, current=NOW, providers=[fail, fail])
        self.assertEqual(fresh['quotes'], {})

    def test_corrupt_quote_and_atomic_cache(self):
        for key, value in [('close', float('nan')), ('date', '2099-01-01'), ('currency', '<script>')]:
            q = dict(quote(), **{key: value})
            self.assertFalse(valid_quote(q))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'prices.json'
            with patch('scripts.fetch_prices.fetch', return_value={'quotes': {'sz300750': quote()}, 'errors': {}}):
                update(path, [])
            self.assertTrue(valid_quote(json.loads(path.read_text())['quotes']['sz300750']))
            self.assertFalse(path.with_suffix('.tmp').exists())


class ReaderV22(unittest.TestCase):
    def test_full_sentences_legacy_and_escaping(self):
        text = '第一句' * 200 + '。第二句完整。第三句。'
        self.assertEqual(excerpt(text), '第一句' * 200 + '。第二句完整。')
        data = load()
        c = data['companies'][0]
        data['observations'] = []
        data['research'] = [dict(id='x', date='2026-12-18', title='<script>标题</script>', companies=[c['id']],
                                 summary=text, science='完整意义 & 结尾', logic='旧字段条件。', source='https://example.org')]
        html = company(c, data, [])
        self.assertEqual(html.count(c['indicator'].replace('>', '&gt;')), 1)
        self.assertIn('新增事实', html)
        self.assertIn('完整意义 &amp; 结尾', html)
        self.assertIn('旧字段条件。', html)
        self.assertIn('历史记录', html)
        self.assertNotIn('<script>标题', html)
        self.assertNotIn('T00:00:00Z', html)

    def test_observation_details_not_truncated(self):
        data = load()
        c = data['companies'][0]
        data['research'] = []
        html = company(c, data, [])
        self.assertIn('主因营业成本增速高于营收增速。', html)
        self.assertIn('20.69%', html)
        self.assertIn('2026Q3', html)
        self.assertNotIn('定性评价，未独立核验：', html)
        self.assertNotIn('最终 ·', html)

    def test_semantics_prices_and_escape(self):
        for value in ['正向新增', '业绩兑现', '上调评级', '进入买点区间']:
            self.assertEqual(tone(value), 'positive')
        for value in ['口径校准', '买点收紧', '继续观察等待']:
            self.assertEqual(tone(value), 'neutral')
        for value in ['增长但不及预期', '反方排雷', '下调评级', '暂不介入']:
            self.assertEqual(tone(value), 'negative')
        html = price_strip({'name': '宁德时代 300750'}, {'sz300750': quote()})
        self.assertIn('class="quote up"', html)
        self.assertIn('+2.94%', html)
        self.assertIn('12-18 收盘', html)
        self.assertNotIn('<svg', html)
        self.assertIn('▲+2.94%', html)
        self.assertIn('行情暂缺', price_strip({'name': '公司 300750'}, {}))
        self.assertIn('-webkit-line-clamp:2', render(load())[0].decode())

    def test_mobile_labels(self):
        self.assertEqual(badge("复核通过")[0], "positive")
        self.assertEqual(badge("等待披露")[0], "neutral")
        self.assertEqual(badge("门槛校准")[0], "caution")
        self.assertEqual(badge("通过但严防陷阱")[0], "negative")
        self.assertEqual(heading("MI净息差AX 市销率（市值相当于年收入的倍数） 平均售价（平均售价）"),
                         "MiniMax 市销率 平均售价")
        html = price_strip({"name": "紫金矿业（601899 / 02899）"},
                           {"sh601899": quote("sh601899"), "hk02899": quote("hk02899")})
        self.assertIn("紫金矿业 A股 <code>601899", html)
        self.assertIn("紫金矿业 H股 <code>02899", html)
        self.assertEqual(html.count("12-18 收盘"), 2)
        self.assertIn("MiniMax", price_strip({"name": "组合（智谱 02513 / MiniMax 00100）"}, {}))

    def test_historical_price_is_dated_once(self):
        row = dict(date="2026-12-18", companies=["x"], title="102.00 元不追",
                   fact="现价 102.00 元", meaning="现价 102.00 元")
        result = dated_research(row, {"x": {"name": "公司（300750）"}}, {"sz300750": quote()})
        self.assertEqual(result["title"], "12-17 收盘 102.00 元不追")
        self.assertEqual(result["fact"], "12-17 收盘 102.00 元")
        self.assertEqual(row["fact"], "现价 102.00 元")

    def test_language_gate(self):
        for value in ['PEG', 'PE 拟合度', 'PE拟合度', '市场一致预期', 'pct', '左侧接飞刀', '从 降级为 观察', '重回 条件']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                check_language(value)
        check_language('聚乙烯（PE）和PEEK材料、OPEC公告')

class Publication(unittest.TestCase):
    def test_price_only_change_triggers_release_without_new_mail(self):
        import scripts.publish as publish
        data = load()
        old = quote_from_bars('sz300750', BARS[:2], 'fixture', NOW)
        new = {'quotes': {'sz300750': quote()}, 'errors': {}}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'data').mkdir()
            (root/'data/prices.json').write_text(json.dumps({'quotes': {'sz300750': old}}))
            def update_cache(path, companies):
                path.write_text(json.dumps(new))
                return new
            def git(*args):
                if args[0] == 'rev-parse':
                    return 'price-revision'
                if args[0] == 'diff':
                    return 'data/prices.json'
                return ''
            with patch.object(publish, 'ROOT', root), patch.object(publish, 'refresh', return_value='head'), \
                    patch.object(publish, 'load', return_value=data), patch.object(publish, 'evaluate'), \
                    patch.object(publish, 'git', side_effect=git) as calls, patch.object(publish, 'guard'), \
                    patch.object(publish, 'render', return_value=(b'<html>prices</html>', [])), \
                    patch('scripts.fetch_prices.update', side_effect=update_cache), \
                    patch.dict('os.environ', {'FETCH_PRICES': 'true'}):
                result = publish.prepare(root/'pages')
            self.assertEqual(result['revision'], 'price-revision')
            self.assertTrue((root/'pages/index.html').exists())
            self.assertIn('data/prices.json', next(c.args for c in calls.call_args_list if c.args[0] == 'diff'))

    def test_named_legacy_research_reaches_new_company(self):
        data = load()
        c = next(c for c in data['companies'] if c['id'] == 'wl-zijin')
        html = company(c, data, [])
        self.assertIn('深度反方排雷', html)
        self.assertIn('历史记录', html)
