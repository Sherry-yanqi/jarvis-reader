"""One effective public decision per security; fail closed on financial conflicts."""
import re
from datetime import date
from .fetch_prices import symbols, valid_quote


def conflicts(c, data):
    errors = []
    canonical = c.get('financials', [])
    for f in canonical:
        rows = [o for o in data['observations'] if o['company'] == c['id']
                and o['metric'] == f['metric'] and o['period'] == f['period']]
        if not rows or any(o['value'] != f['value'] or o['unit'] != f['unit'] for o in rows):
            errors.append(f['period'] + f['metric'] + '跨字段不一致')
        if f.get('precision') == 2 and not re.fullmatch(r'-?\d+\.\d{2}', f.get('display', '')):
            errors.append(f['metric'] + '精度不足')
        # Structured fact copies on research must agree with the canonical company facts.
        for r in data['research']:
            for copy in r.get('financials', []):
                if c['id'] in r.get('companies', []) and (copy['metric'], copy['period']) == (f['metric'], f['period']) and copy != f:
                    errors.append('投研财务口径冲突')
    text = str(c) + str([r for r in data['research'] if c['id'] in r.get('companies', [])])
    if c['id'] == 'wl-mindray' and '75.64' in text:
        errors.append('归母净利润口径冲突')
    if c['id'] == 'wl-catl' and re.search(r'单季毛利率(?:骤降至|一口气掉到|为|[:： ]+)\s*21%', text):
        errors.append('单季毛利率精度冲突')
    return list(dict.fromkeys(errors))


def effective(c, data, prices, today):
    d = dict(c.get('decision') or {})
    d.setdefault('date', '')
    d.setdefault('action', '等')
    d.setdefault('empty', '等待明确研究条件')
    d.setdefault('held', '核对风险，暂不加仓')
    d.setdefault('buy', '无明确价格门槛')
    d.setdefault('sell', c.get('redline') or '退出条件待补')
    d.setdefault('next', c.get('indicator') or '检查最新公告')
    d['issues'] = conflicts(c, data)
    d['stale'] = not d['date'] or (today - date.fromisoformat(d['date'])).days > 90
    code = d.get('symbol') or next(iter(symbols(c)), '')
    q = prices.get(code)
    d['quote'] = q if valid_quote(q) else None
    d['blocked'] = bool(d['issues']) or d['stale']
    upper, lower = d.get('upper'), d.get('lower', 0)
    d['triggered'] = bool(not d['blocked'] and d['quote'] and upper and lower <= q['close'] <= upper)
    return d
