import re
import subprocess
import sys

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


def check_page(page, data):
    meta = data['meta']
    receipt_batches = meta['receipts'][-1]['batches']
    require(len(receipt_batches) > 0 and len(receipt_batches) == len(set(receipt_batches)), '应到批次为空或重复')
    expected = list(dict.fromkeys([*receipt_batches, *meta['batches']]))
    count = len(expected)
    received = len(set(expected).intersection(meta['batches']))
    require(received == count, f'同步批次缺失：应到 {count}，实到 {received}')
    status = f'同步批次完整性：应到 {count} 批 / 实到 {received} 批；无缺失'
    require(page.count('同步批次完整性') == 1 and status in page, '同步批次完整性显示错误')
    companies = page.count('class="company"')
    require(companies == len(data['companies']), '观察池卡片数不符')
    for term in ('MI净息差AX', '平均售价（平均售价）'):
        require(term.casefold() not in page.casefold(), f'术语误替换：{term}')
    print(f'{status}；观察池 {companies}；术语误替换 0')


if __name__ == '__main__':
    if sys.argv[1:] == ['scan']:
        sys.exit(scan())
    if sys.argv[1:] != ['page']:
        sys.exit('usage: python -m scripts.check_reader scan|page')
    check_page((ROOT / 'dist/index.html').read_text(), load())
