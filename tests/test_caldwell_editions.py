import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from idaho_permits.collectors.caldwell_reviewed import ARCHIVE_FILE, EDITIONS_DIR, SUPPLEMENT_FILE, apply_reviewed_caldwell
from idaho_permits.progress import PermitProgress


ROOT = Path(__file__).resolve().parents[1]
OCTOBER = Path(EDITIONS_DIR) / '2026-10.json'
NOW = '2026-12-14T00:35:00+00:00'
UTILITY = {
    'ID:CALDWELL:BC26-000095': ('2026-10-13', 'Arrowrock Farm SUB #1', 15000),
    'ID:CALDWELL:BC26-000136': ('2026-10-16', "Wager's Acres", 12000),
}


class CaldwellEditionTest(TestCase):
    def test_october_utility_issues_replay_without_advancing_latest_issue_or_leads(self):
        progress, opportunities = PermitProgress(), {}
        with patch('socket.socket.connect', side_effect=AssertionError('manual replay attempted network')):
            prior = apply_reviewed_caldwell(ROOT, opportunities, progress, '2026-12-13T12:00:00+00:00')
            prior_rows = dict(progress.permits)
            prior_opps = dict(opportunities)
            self.assertEqual((len(prior_rows), prior['progress_retained_records']), (90, 90))
            current = apply_reviewed_caldwell(ROOT, opportunities, progress, NOW)
            self.assertEqual(set(progress.permits) - set(prior_rows), UTILITY.keys())
            self.assertEqual((opportunities, {key: progress.permits[key] for key in prior_rows}), (prior_opps, prior_rows))
            self.assertEqual((current['status'], current['progress_complete'], current['report_period_end'],
                              current['latest_issued_date'], current['progress_retained_records'], current['records_seen']),
                             ('manual', False, '2026-11-30', '2026-11-30', 92, 110))
            self.assertIn('2026-10 (2 building issues from 11 reviewed section rows)', current['note'])
            for key, values in UTILITY.items():
                row = progress.permits[key]
                self.assertEqual(tuple(row[field] for field in ('issue_date', 'address', 'valuation')), values)
                self.assertEqual((row['building_subtype'], row['work_scope'], row['issued_flag']),
                                 ('accessory_other', 'utility_structure', True))
                self.assertNotIn('units', row)
                self.assertEqual(row['source_evidence']['caldwell_reported_square_feet'], '280')
                self.assertEqual(row['named_parties'][0]['name'], 'STOR MOR SHEDS')
                self.assertTrue(row['source_url'].endswith('october-2026-building-report.pdf#page=1'))
                self.assertEqual(row['changes'], [])
            before_replay = dict(progress.permits)
            self.assertEqual(apply_reviewed_caldwell(ROOT, opportunities, progress, '2026-12-15T00:30:00+00:00'), current)
            self.assertEqual(progress.permits, before_replay)

    def test_mismatched_printed_section_or_conflicting_id_fails_before_mutation(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            for relative in (ARCHIVE_FILE, SUPPLEMENT_FILE):
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((ROOT / relative).read_bytes())
            target = root / OCTOBER
            target.parent.mkdir()
            for field, value in (('square_feet', 281), ('permit_id', 'BC26-000127')):
                with self.subTest(field=field):
                    review = json.loads((ROOT / OCTOBER).read_text(encoding='utf-8'))
                    row = next(row for row in review['sections'][0]['rows'] if row['permit_id'] == 'BC26-000095')
                    row[field] = value
                    target.write_text(json.dumps(review), encoding='utf-8')
                    progress, opportunities = PermitProgress(), {}
                    with self.assertRaises(ValueError):
                        apply_reviewed_caldwell(root, opportunities, progress, NOW)
                    self.assertEqual((progress.permits, progress.sources, opportunities), ({}, {}, {}))
