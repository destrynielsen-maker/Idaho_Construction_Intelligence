"""The County archive must stay a bounded manual projection of known identities."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from idaho_permits.collectors.kootenai_weekly_review import (
    ARCHIVE, HELD, apply_weekly_review, verified_issues,
)
from idaho_permits.progress import PermitProgress
from idaho_permits.storage import load_permits

ROOT = Path(__file__).resolve().parents[1]


class WeeklyReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = json.loads((ROOT / ARCHIVE).read_bytes())
        cls.saved = load_permits(ROOT / 'data/permits.json')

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
