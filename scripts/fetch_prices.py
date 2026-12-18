"""Independent, best-effort daily close cache. No changes to the inbound schema.

Tencent unadjusted daily bars, Yahoo chart fallback; stdlib only. A cached quote
is replaced atomically only by a validated quote at least as recent as itself.
"""
import json
import math
import os
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]


def symbols(company):
    """Extract each security in a basket, never pretend it is one instrument."""
    result = []
    for code in re.findall(r'(?<!\d)(\d{6}|\d{5}|\d{4})(?!\d)', company.get('name', '')):
        if len(code) == 6:
            market = 'sh' if code.startswith(('5', '6', '9')) else 'bj' if code.startswith(('4', '8')) else 'sz'
            symbol = market + code
        else:
            symbol = 'hk' + code.zfill(5)
        if symbol not in result:
            result.append(symbol)
    return result


def request_json(endpoint):
    request = Request(endpoint, headers={'User-Agent': 'Mozilla/5.0 JarvisReader/2.2', 'Accept': 'application/json'})
    with urlopen(request, timeout=8) as response:
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError('price response too large')
    return json.loads(raw.decode('utf-8'))


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def valid_quote(quote):
    try:
        stamp = quote['date']
        if date.fromisoformat(stamp).isoformat() != stamp or stamp > date.today().isoformat():
            return False
        history = quote['history']
        if not 2 <= len(history) <= 30 or not number(quote['close']) or quote['close'] <= 0:
            return False
        if not number(quote['change_pct']) or quote['currency'] not in ('CNY', 'HKD'):
            return False
        previous = ''
        for row in history:
            day = row['date']
            if date.fromisoformat(day).isoformat() != day or not previous < day <= stamp:
                return False
            if not number(row['close']) or row['close'] <= 0:
                return False
            previous = day
        return history[-1]['date'] == stamp and history[-1]['close'] == quote['close']
    except (KeyError, TypeError, ValueError):
        return False


def completed(day, symbol, current):
    local = current.astimezone(ZoneInfo('Asia/Shanghai'))
    # Exclude today's still-forming daily candle. Hong Kong auction ends 16:10.
    cutoff = (16, 10) if symbol.startswith('hk') else (15, 0)
    return day < local.date().isoformat() or (day == local.date().isoformat() and (local.hour, local.minute) >= cutoff)


def quote_from_bars(symbol, bars, provider, current):
    days = {}
    for day, close in bars:
        close = float(close)
        date.fromisoformat(day)
        if completed(day, symbol, current) and math.isfinite(close) and close > 0:
            days[day] = close
    rows = [{'date': d, 'close': v} for d, v in sorted(days.items())]
    if len(rows) < 2:
        raise ValueError('not enough completed sessions')
    last, previous = rows[-1], rows[-2]
    quote = dict(date=last['date'], close=last['close'],
                 change_pct=round((last['close'] / previous['close'] - 1) * 100, 4),
                 currency='HKD' if symbol.startswith('hk') else 'CNY',
                 history=rows[-30:], source=provider)
    if not valid_quote(quote):
        raise ValueError('invalid daily quote')
    return quote


def tencent(symbol, current):
    endpoint = 'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?' + urlencode({'param': f'{symbol},day,,,40,'})
    payload = request_json(endpoint)
    bars = payload['data'][symbol]['day']  # Unadjusted actual daily closes.
    return quote_from_bars(symbol, [(r[0], r[2]) for r in bars], 'Tencent', current)


def yahoo(symbol, current):
    if symbol.startswith('hk'):
        ticker = symbol[2:].lstrip('0').zfill(4) + '.HK'
    else:
        ticker = symbol[2:] + { 'sh': '.SS', 'sz': '.SZ', 'bj': '.BJ'}[symbol[:2]]
    payload = request_json(f'https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?range=3mo&interval=1d')
    result = payload['chart']['result'][0]
    closes = result['indicators']['quote'][0]['close']
    bars = [(datetime.fromtimestamp(stamp, ZoneInfo('Asia/Shanghai')).date().isoformat(), close)
            for stamp, close in zip(result['timestamp'], closes) if close is not None]
    return quote_from_bars(symbol, bars, 'Yahoo Finance', current)


def fetch(companies, cached=None, current=None, providers=None):
    current = current or datetime.now(timezone.utc)
    cached = cached if isinstance(cached, dict) else {}
    quotes = dict(cached.get('quotes', {})) if isinstance(cached.get('quotes', {}), dict) else {}
    errors = {}
    for symbol in dict.fromkeys(s for c in companies if c.get('active', True) for s in symbols(c)):
        old = quotes.get(symbol)
        if old is not None and not valid_quote(old):
            quotes.pop(symbol)
            old = None
        failures = []
        for provider in providers or (tencent, yahoo):
            try:
                quote = provider(symbol, current)
                if not valid_quote(quote) or not all(completed(r['date'], symbol, current) for r in quote['history']):
                    raise ValueError('invalid or unfinished daily quote')
                if old and quote['date'] < old['date']:
                    raise ValueError('source is older than cache')
                quotes[symbol] = quote
                break
            except Exception as exc:
                failures.append(type(exc).__name__)
        else:
            errors[symbol] = ' / '.join(failures) + ('; retained last valid close' if old else '; no cached close')
    return dict(version=1, attempted_at=current.isoformat(), quotes=quotes, errors=errors)


def update(path=ROOT / 'data/prices.json', companies=None):
    try:
        cached = json.loads(path.read_text())
    except (OSError, ValueError):
        cached = {}
    companies = companies if companies is not None else json.loads((ROOT / 'data/companies.json').read_text())
    result = fetch(companies, cached)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n')
    os.replace(temp, path)
    print(f'prices: {len(result["quotes"])} cached, {len(result["errors"])} unavailable')
    return result


if __name__ == '__main__':
    try:
        update()
    except Exception as exc:
        # Price connectivity or filesystem failure must not stop report publication.
        print('::warning::price refresh failed: ' + type(exc).__name__, file=sys.stderr)
