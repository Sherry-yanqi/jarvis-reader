import os
import re
import subprocess
import sys


SECTIONS = ('批次号', 'PR号', 'head SHA', 'CI结果', '测试原始输出', '截图')
NO_UI = '无前端改动（N/A）'


def frontend_changed(base, head):
    paths = subprocess.check_output([
        'git', 'diff', '--no-renames', '--name-only', '-z', f'{base}...{head}', '--'
    ]).decode().split('\0')
    return any(path.startswith(('templates/', 'assets/', 'static/')) or
               path.endswith(('.html', '.css', '.js', '.jsx', '.ts', '.tsx', '.vue', '.svg')) or
               path == 'scripts/build.py' for path in paths)


def errors(body, frontend=False, head=None, pr_number=None):
    sections = {}
    current = None
    fence = None
    for line in re.sub(r'<!--.*?(?:-->|\Z)', '', body, flags=re.S).splitlines():
        line = line.strip()
        if fence:
            if line.startswith(fence) and not line.strip(fence[0]):
                fence = None
                continue
        elif marker := re.match(r'`{3,}|~{3,}', line):
            fence = marker.group()
            continue
        elif heading := re.fullmatch(r'#{1,6}\s+(.+)', line):
            current = heading[1] if line.startswith('## ') else None
            if current in SECTIONS:
                if current in sections:
                    yield f'重复区块：{current}'
                sections[current] = []
            continue
        if current in sections and line and line not in ('-', '*', '---', '- [ ]'):
            sections[current].append(line)
    for title in SECTIONS:
        if not sections.get(title):
            yield f'缺失或为空：{title}'
    sha = '\n'.join(sections.get('head SHA', []))
    if sha.startswith('`') and sha.endswith('`'):
        sha = sha[1:-1]
    if head is not None and (not re.fullmatch(r'[0-9a-fA-F]+', sha) or not head.lower().startswith(sha.lower())):
        yield 'head SHA 与当前提交不一致'
    number = '\n'.join(sections.get('PR号', [])).removeprefix('#')
    if pr_number is not None and (not number or number != pr_number):
        yield 'PR号与当前 PR 不一致'
    shots = '\n'.join(sections.get('截图', []))
    if shots and not (shots == NO_UI and not frontend):
        if NO_UI in shots or not re.search(r'https?://[^\s)]+|^(?:[-*+] |\d+\. )\s*\S', shots, re.M):
            yield '截图必须提供链接或清单'


if __name__ == '__main__':
    base, head = os.getenv('BASE_SHA'), os.getenv('HEAD_SHA')
    frontend = frontend_changed(base, head) if base and head else False
    problems = list(errors(os.getenv('PR_BODY', ''), frontend, head or '', os.getenv('PR_NUMBER', '')))
    print('\n'.join(problems) or 'PR 正文六项校验通过')
    sys.exit(int(bool(problems)))
