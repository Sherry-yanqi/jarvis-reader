import copy
import unittest

from scripts.validate import ROOT, audited_v23_before, decode, immutable, load


class V23AllowlistTests(unittest.TestCase):
    def test_exact_records_with_appends_and_reject_tampering(self):
        entries = decode((ROOT / 'scripts/v23_history_allowlist.json').read_bytes())
        self.assertEqual([len(entries[k]) for k in ('research', 'companies')], [40, 15])
        for kind, changes in entries.items():
            for entry in changes:
                before = load()
                before[kind] = [copy.deepcopy(entry['before'])]
                after = copy.deepcopy(before)
                after[kind][0] = copy.deepcopy(entry['after'])
                if kind == 'research':
                    after[kind].append({'id': 'future-increment'})
                immutable(audited_v23_before(before, after), after)
                for side in ('before', 'after'):
                    a, b = copy.deepcopy(before), copy.deepcopy(after)
                    target = a if side == 'before' else b
                    target[kind][0]['title' if kind == 'research' else 'name'] = 'unauthorized'
                    with self.assertRaises(ValueError):
                        immutable(audited_v23_before(a, b), b)
                with self.assertRaises(ValueError):
                    immutable(before, after)
