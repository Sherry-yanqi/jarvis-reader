import unittest
from unittest.mock import patch

from scripts.check_pr_body import NO_UI, SECTIONS, errors, frontend_changed
from scripts.check_reader import HOST_PATTERN, check_page
from scripts.validate import ROOT


class GateTests(unittest.TestCase):
    def test_host_patterns(self):
        root = '/{}'.format('home')
        split = ' + '.join(('"ab"', '"cd"'))
        for sample in (split, f'Path("{root}") / ({split})', f'"{root}/" + "abc"',
                       f'"{root}" + user', f'Path("{root}") / user'):
            self.assertRegex(sample, HOST_PATTERN)
        self.assertNotRegex('Path(os.environ["VAULT_DIR"]) / name', HOST_PATTERN)

    def test_receipt(self):
        template = (ROOT / '.github/PULL_REQUEST_TEMPLATE.md').read_text()
        self.assertEqual(len(list(errors(template))), 6)
        body = ''.join(f'## {title}\nvalue\n' for title in SECTIONS[:-1]) + '## 截图\n'
        self.assertFalse(list(errors(body + NO_UI)))
        self.assertTrue(list(errors(body + NO_UI, frontend=True)))
        self.assertFalse(list(errors(body + '- desktop.png', frontend=True)))
        self.assertFalse(list(errors(body + 'https://example.org/page.png', frontend=True)))
        for title in SECTIONS:
            self.assertTrue(list(errors((body + NO_UI).replace(f'## {title}', '## other'))))
        self.assertTrue(list(errors(body.replace('value', '<!-- empty -->', 1) + NO_UI)))

    def test_stale_head_sha(self):
        head = '85bcd42'.ljust(40, '0')
        body = (f'## 批次号\nbatch\n## PR号\n#14\n## head SHA\n{head[:7]}\n'
                f'## CI结果\nOK\n## 测试原始输出\nOK\n## 截图\n{NO_UI}')
        self.assertFalse(list(errors(body, head=head, pr_number='14')))
        self.assertIn('head SHA 与当前提交不一致', list(errors(body, head='a' * 40, pr_number='14')))
        self.assertIn('PR号与当前 PR 不一致', list(errors(body, head=head, pr_number='15')))

    def test_frontend_paths(self):
        with patch('subprocess.check_output', return_value=b'templates/index.html.tmpl\0'):
            self.assertTrue(frontend_changed('base', 'head'))
        with patch('subprocess.check_output', return_value=b'scripts/validate.py\0'):
            self.assertFalse(frontend_changed('base', 'head'))

    def test_page_rejects_inconsistent_counts_and_terms(self):
        data = {'meta': {'receipts': [{'batches': ['first']}], 'batches': {'first': {}}},
                'companies': [{}]}
        status = (
            '同步批次完整性：历史批次完整度 已入库 1 / 1 批（已发布回执 1 批，全部在库）；'
            '近 24 小时 [Jarvis-Sync] 源转包覆盖度 未提供源清单（无法确认是否漏转）'
        )
        page = f'<div class="company"><p class="batch-status warn">{status}</p></div>'
        check_page(page, data)
        for broken in (page * 2, page.replace('已入库 1 / 1', '已入库 0 / 1'), page.replace('company', ''),
                       page.replace('未提供源清单（无法确认是否漏转）', '无缺失'),
                       page + 'MI净息差AX', page + '平均售价（平均售价）'):
            with self.assertRaises(ValueError):
                check_page(broken, data)
        data['meta']['batches'].clear()
        with self.assertRaises(ValueError):
            check_page(page, data)
