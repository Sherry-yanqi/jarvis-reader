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

    def test_frontend_paths(self):
        with patch('subprocess.check_output', return_value=b'templates/index.html.tmpl\0'):
            self.assertTrue(frontend_changed('base', 'head'))
        with patch('subprocess.check_output', return_value=b'scripts/validate.py\0'):
            self.assertFalse(frontend_changed('base', 'head'))

    def test_page_rejects_inconsistent_counts_and_terms(self):
        data = {'meta': {'receipts': [{'batches': ['first']}], 'batches': {'first': {}}},
                'companies': [{}]}
        page = '<div class="company">同步批次完整性：应到 1 批 / 实到 1 批；无缺失</div>'
        for broken in (page * 2, page.replace('实到 1', '实到 0'), page.replace('company', ''),
                       page + 'MI净息差AX', page + '平均售价（平均售价）'):
            with self.assertRaises(ValueError):
                check_page(broken, data)
        data['meta']['batches'].clear()
        with self.assertRaises(ValueError):
            check_page(page, data)
