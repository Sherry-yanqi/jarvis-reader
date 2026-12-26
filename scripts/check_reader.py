from html import escape
import json
import re
import subprocess
import sys

from .fetch_prices import symbols
from .integrity import resolve_market_date, summarize_integrity
from .validate import ROOT, load, require


HOST_PATTERN = re.compile(
    r'''/(?:home|Users)(?=/|["'`$\\{\s]|$)|[A-Za-z]:\\+Users\\+'''
    r'''|["'][a-zA-Z0-9_.-]+["']\s*\+\s*["'][a-zA-Z0-9_.-]+["']'''
    r'''|["']/["']\s*\+\s*["'](?:home|Users)'''
)


def scan():
    paths = subprocess.check_output(['git', 'ls-files', '-z', '--cached', '--others',
                                     '--exclude-standard'], cwd=ROOT).split(b'\0')
    hits = 0
    for name in filter(None, paths):
        path = ROOT / name.decode()
        if path.is_symlink() or not path.is_file():
            continue
        text = path.read_bytes().decode('utf-8', errors='replace')
        for match in HOST_PATTERN.finditer(text):
            line = text.count('\n', 0, match.start()) + 1
            print(f'{path.relative_to(ROOT)}:{line}: host path or split username')
            hits += 1
    print(f'Sensitive scan: {hits} matches')
    return int(bool(hits))


def check_page(page, data, prices=None):
    meta = data['meta']
    if prices is None and any(symbols(c) for c in data.get('companies', [])):
        try:
            prices = json.loads((ROOT / 'data/prices.json').read_text()).get('quotes', {})
        except (OSError, ValueError, AttributeError):
            prices = {}
    market = resolve_market_date(data, prices)
    info = summarize_integrity(meta, reference_time=meta.get('as_of'), market_date=market)
    require(not info['has_duplicate_receipt_batches'], '回执批次存在重复')
    require(info['expected_history_count'] > 0 and info['received_history_count'] > 0, '已入库批次为空')
    require(
        not info['missing_history'],
        f"历史同步批次缺失：应到 {info['expected_history_count']}，实到 {info['received_history_count']}，缺失：{'、'.join(info['missing_history'])}",
    )
    expected_status = escape(info['status_text'])
    require(page.count('同步批次完整性') == 1 and expected_status in page, '同步批次完整性显示错误')
    if 'class="batch-pill' in page:
        require(escape(info['pill_text']) in page, '页头批次覆盖状态显示错误')
    if info['coverage_state'] != 'complete':
        require(
            not re.search(r'<p class="batch-status[^"]*">[^<]*无缺失', page)
            and not re.search(r'<span class="batch-pill[^"]*">[^<]*无缺失', page),
            '未确认近 24 小时源转包覆盖度时不得标注无缺失',
        )
    if info['coverage_state'] == 'missing':
        require(
            False,
            f"近 {info['window_hours']} 小时 [Jarvis-Sync] 源转包缺失：应转 {info['expected_sources']} 源，已转 {info['packaged_sources']} 源",
        )
    companies = page.count('class="company"')
    active_companies = sum(1 for c in data['companies'] if c.get('active', True))
    require(companies == active_companies, '观察池卡片数不符')
    for term in ('MI净息差AX', '平均售价（平均售价）'):
        require(term.casefold() not in page.casefold(), f'术语误替换：{term}')
    print(f"{info['status_text']}；观察池 {companies}；术语误替换 0")


if __name__ == '__main__':
    if sys.argv[1:] == ['scan']:
        sys.exit(scan())
    if sys.argv[1:] != ['page']:
        sys.exit('usage: python -m scripts.check_reader scan|page')
    check_page((ROOT / 'dist/index.html').read_text(), load())
