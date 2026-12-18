"""The County archive must stay a bounded manual projection of known identities."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from idaho_permits.collectors.kootenai_weekly_review import (
    ARCHIVE, HELD, apply_weekly_review, public_opportunity, verified_issues,
)
from idaho_permits.progress import PermitProgress
from idaho_permits.storage import load_permits

ROOT = Path(__file__).resolve().parents[1]


class WeeklyReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = json.loads((ROOT / ARCHIVE).read_bytes())
        cls.baseline = load_permits(ROOT / 'data/permits.json')

    def setUp(self):
        self.saved = deepcopy(self.baseline)

    def test_field_repair_and_reload(self):
        from idaho_permits.storage import save_permits

        fields = {'RES26-0220': {'address'}, 'RES26-0714': {'address'}, 'RES26-1176': {'address'},
                  'RES26-0870': {'contractor'}, 'RES26-1463': {'address', 'valuation', 'owner'}}
        target = {'ID:KOOTENAI COUNTY:' + n: names for n, names in fields.items()}
        stamp = self.archive['reviewed_at']
        ledger = PermitProgress()
        apply_weekly_review(ROOT, self.saved, ledger, stamp)
        self.assertEqual(self.saved.keys(), self.baseline.keys())
        changed = {k for k in self.saved if self.saved[k] != self.baseline[k]}
        already_applied = all('weekly_field_review' in self.baseline[k].raw for k in target)
        self.assertEqual(changed, set() if already_applied else set(target))
        for key, names in target.items():
            row, old = self.saved[key], self.baseline[key]
            self.assertIn('weekly_field_review', row.raw)
            self.assertEqual({k for k in vars(old) if vars(row)[k] != vars(old)[k]},
                             set() if already_applied else names | {'raw'})
            self.assertTrue(row.raw['context'] == old.raw['context'])
        self.assertTrue(self.saved['ID:KOOTENAI COUNTY:RES26-0870'].contractor.endswith(' CONSTRUCTION'))
        item = self.saved['ID:KOOTENAI COUNTY:RES26-1463']
        projected = public_opportunity(item)
        self.assertTrue(projected.address == '' and projected.owner is None and projected.valuation == 580771.78)
        self.assertTrue('context' not in projected.raw and '|' not in projected.project_name)
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'permits.json'
            save_permits(path, self.saved.values(), stamp)
            reloaded = load_permits(path)
            for _ in range(2):
                apply_weekly_review(ROOT, reloaded, ledger, stamp)
                self.assertTrue(reloaded == self.saved)

    def test_fifth_conflict_is_atomic(self):
        key = 'ID:KOOTENAI COUNTY:RES26-1463'
        stamp = self.archive['reviewed_at']
        for field, value in [('jurisdiction', 'kootenai county'), ('project_name', 'Changed'),
                             ('source_url', ''), ('status', 'Pending'), ('stage', 'OTHER'),
                             ('issued_date', '2026-09-23'), ('valuation', 1), ('missing', None),
                             ('raw.status', 'Pending'), ('raw.subtype', 'OTHER'), ('raw.extra', 'unexpected'),
                             ('raw.context', ''), ('raw.weekly_field_review', {})]:
            with self.subTest(field=field):
                saved = self.saved.copy()
                bad = saved[key] = deepcopy(saved[key])
                if field == 'missing':
                    saved.pop(key)
                elif field.startswith('raw.'):
                    bad.raw[field[4:]] = value
                else:
                    setattr(bad, field, value)
                before = deepcopy({k: v for k, v in saved.items() if v.permit_number in HELD})
                ledger = PermitProgress()
                with self.assertRaises(ValueError):
                    apply_weekly_review(ROOT, saved, ledger, stamp)
                self.assertFalse(ledger.permits)
                self.assertTrue(all(saved[k] == v for k, v in before.items()))
        ledger = PermitProgress()
        apply_weekly_review(ROOT, self.saved, ledger, stamp)
        self.saved[key].raw.pop('weekly_field_review')
        with self.assertRaises(ValueError):
            apply_weekly_review(ROOT, self.saved, ledger, stamp)
        ledger.permits[key] = {}
        with self.assertRaises(ValueError):
            apply_weekly_review(ROOT, deepcopy(self.baseline), ledger, stamp)

    def test_exact_issues_and_idempotence(self):
        ledger = PermitProgress()
        stamp = self.archive['reviewed_at']
        status = apply_weekly_review(ROOT, self.saved, ledger, stamp)
        self.assertEqual((status['status'], status['records_seen'], status['progress_retained_records']),
                         ('manual', 96, 88))
        rows = list(ledger.permits.values())
        self.assertEqual(Counter(r['building_subtype'] for r in rows), {'single_family': 86, 'commercial': 2})
        self.assertEqual({r['permit_id'] for r in rows if r['permit_id'].startswith('RES25')},
                         {'RES25-1007', 'RES25-0832', 'RES25-1767', 'RES25-1636'})
        self.assertFalse(HELD.intersection(r['permit_id'] for r in rows))
        self.assertEqual(sum(bool(r['named_parties']) for r in rows), 58)
        self.assertEqual(sum(r['source_url'] != r['source_status_url'] for r in rows), 5)
        self.assertTrue(all(r['work_scope'] == 'new_construction' and not r['changes'] for r in rows))
        prior = deepcopy(ledger.permits)
        apply_weekly_review(ROOT, self.saved, ledger, stamp)
        self.assertEqual(prior, ledger.permits)
        with TemporaryDirectory() as temp:
            path = Path(temp) / ARCHIVE
            self.assertIsNone(apply_weekly_review(Path(temp), self.saved, ledger, stamp))
            path.parent.mkdir()
            path.write_text('{}', encoding='utf-8')
            with self.assertRaises(ValueError):
                apply_weekly_review(Path(temp), self.saved, ledger, stamp)
            self.assertEqual(prior, ledger.permits)

    def test_conflicts_and_unverified_building_classes_do_not_pass(self):
        for field, value in [('scope', 'NEW SFR | NEW ALU'), ('scope', 'SFR FOUNDATION ONLY'),
                             ('source_status', 'Approved'), ('address', ''), ('issue_date', '2026-08-24'),
                             ('page', 0), ('valuation', '0'), ('permit_number', 'RES26-0911')]:
            bad = deepcopy(self.archive)
            bad['reports'][0]['cases'][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                verified_issues(bad, self.saved)
        bad = deepcopy(self.archive)
        rows = bad['reports'][0]['cases']
        rows[1] = rows[0]
        with self.assertRaises(ValueError):
            verified_issues(bad, self.saved)
        ledger = PermitProgress()
        key = 'ID:KOOTENAI COUNTY:COM26-0036'
        ledger.permits[key] = {'issue_date': '2026-09-21', 'issued_flag': True}
        with self.assertRaises(ValueError):
            apply_weekly_review(ROOT, self.saved, ledger, self.archive['reviewed_at'])
        self.assertEqual(list(ledger.permits), [key])


if __name__ == '__main__':
    unittest.main()
