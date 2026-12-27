import re
import unittest
from unittest.mock import patch

from scripts.build import load, render


class PhaseOne(unittest.TestCase):
    def setUp(self):
        self.data = load()

    def test_weekend_snapshot(self):
        page = render(self.data, generated="2026-12-27T09:00:00Z")[0].decode()
        self.assertEqual(re.findall(r'<section id="(.*?)">', page), ['today', 'invest', 'ai', 'history'])
        today = page.split('</section>')[0]
        self.assertIn('今日无需新增动作 · 行情截至', today)
        self.assertNotIn('class="brief"', today)
        self.assertIn('尚无已验收结论', page)
        self.assertNotIn('命中率', page.split('<section id="history">')[1].split('</section>')[0])
        briefs = re.findall(r'<a class="brief".*?</a>', page)
        self.assertEqual(sum('招商银行' in b for b in briefs), 1)
        for brief in briefs:
            self.assertNotRegex(brief, '审批|合并|原件待核|截断|三道门|物理隔离')
            self.assertIn('id="' + brief.split('href="#')[1].split('"')[0] + '"', page)

    def test_no_updates_and_partial_snapshot(self):
        self.data.update(ai_feed=[], research=[])
        self.data['meta'].update(highlights=[], partial=True)
        with patch('scripts.build.catalysts', return_value=[]):
            page = render(self.data, prices={})[0].decode()
        for key in ('early-signals', 'research', 'timeline', 'ai', 'ai-list'):
            self.assertNotIn(f'id="{key}"', page)
        self.assertNotIn('class="brief"', page)
        self.assertIn('更新不完整，最近更新 ' + self.data['meta']['as_of'], page)
        self.assertEqual(page.count('class="company"'), sum(c.get('active', True) for c in self.data['companies']))

    def test_weekday_limits_and_cross_section_dedup(self):
        day = '2026-12-28'
        for c in self.data['companies']:
            c.setdefault('decision', {}).update(date=day, category='结论变更')
        page = render(self.data, generated=day + 'T09:00:00Z', prices={})[0].decode()
        for key, count in [('today', 3), ('invest', 5), ('ai', 2)]:
            section = page.split(f'<section id="{key}">')[1].split('</section>')[0]
            self.assertEqual(section.count('class="brief"'), count)
        targets = re.findall(r'class="brief" href="#([^"]+)"', page)
        self.assertEqual(len(targets), len(set(targets)))
