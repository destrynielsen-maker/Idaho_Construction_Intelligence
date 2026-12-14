from collections import Counter
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from idaho_permits.collectors.caldwell_reviewed import ARCHIVE_FILE, EDITIONS_DIR, SUPPLEMENT_FILE, apply_reviewed_caldwell
from idaho_permits.progress import PermitProgress


ROOT = Path(__file__).resolve().parents[1]
OCTOBER = Path(EDITIONS_DIR) / '2026-10.json'
EDITION = json.loads((ROOT / OCTOBER).read_text(encoding='utf-8'))
NOW = EDITION['reviewed_at']
UTILITY = {
    'ID:CALDWELL:BC26-000095': ('2026-10-13', 'Arrowrock Farm SUB #1', 15000),
    'ID:CALDWELL:BC26-000136': ('2026-10-16', "Wager's Acres", 12000),
}


class CaldwellEditionTest(TestCase):
    def test_october_building_issues_replay_without_advancing_latest_issue_or_leads(self):
        progress, opportunities = PermitProgress(), {}
        with patch('socket.socket.connect', side_effect=AssertionError('manual replay attempted network')):
            prior = apply_reviewed_caldwell(ROOT, opportunities, progress, '2026-12-13T12:00:00+00:00')
            prior_rows = dict(progress.permits)
            prior_opps = dict(opportunities)
            self.assertEqual((len(prior_rows), prior['progress_retained_records']), (90, 90))
            current = apply_reviewed_caldwell(ROOT, opportunities, progress, NOW)
            added = {key: row for key, row in progress.permits.items() if key not in prior_rows}
            self.assertEqual(len(added), 95)
            self.assertLessEqual(UTILITY.keys(), added.keys())
            dwelling = [row for row in added.values() if 'units' in row]
            self.assertEqual(Counter(row['building_subtype'] for row in dwelling),
                             Counter(single_family=55, multifamily=11, townhome=10))
            self.assertEqual(sum(row['units'] for row in dwelling), 87)
            self.assertTrue(all(row['work_scope'] == 'new_construction' and row['changes'] == [] for row in dwelling))
            residential = EDITION['sections'][1]['rows']
            self.assertEqual({row['permit_id'] for row in residential if row.get('withheld_reason')},
                             {'BR26-001163', 'BR26-001164', 'BR26-001165', 'BR26-001166', 'BR26-001168', 'BR26-001169'})
            for record in residential:
                key = 'ID:CALDWELL:' + record['permit_id']
                if record.get('withheld_reason'):
                    self.assertNotIn(key, progress.permits)
                else:
                    self.assertEqual((added[key]['issue_date'], added[key]['units'], added[key]['address']),
                                     (record['issue_date'], record['reported_units'], record['address']))
            self.assertEqual((opportunities, {key: progress.permits[key] for key in prior_rows}), (prior_opps, prior_rows))
            self.assertEqual((current['status'], current['progress_complete'], current['report_period_end'],
                              current['latest_issued_date'], current['progress_retained_records'], current['records_seen']),
                             ('manual', False, '2026-11-30', '2026-11-30', 185, 208))
            self.assertIn('2026-10 (95 building issues from 109 reviewed section rows)', current['note'])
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
            commercial = added['ID:CALDWELL:BC25-000210']
            self.assertEqual((commercial['building_subtype'], commercial['work_scope'], commercial['issue_date']),
                             ('commercial', 'new_construction', '2026-10-07'))
            self.assertEqual(commercial['source_evidence']['caldwell_design_review_case'], 'DR25-000023')
            self.assertTrue(commercial['source_evidence']['caldwell_design_review_url'].endswith('february-2026-city-website.pdf#page=2'))
            self.assertNotIn('units', commercial)
            self.assertNotIn('ID:CALDWELL:BC26-000075', progress.permits)
            self.assertNotIn('ID:CALDWELL:DP26-000022', progress.permits)
            self.assertEqual(Counter(row['work_scope'] for row in added.values() if 'units' not in row),
                             Counter(accessory_structure=7, repair=3, tenant_improvement=2, addition=1,
                                     remodel_alteration=1, trade_work=2, utility_structure=2, new_construction=1))
            before_replay = dict(progress.permits)
            next_day = (datetime.fromisoformat(NOW) + timedelta(days=1)).isoformat()
            self.assertEqual(apply_reviewed_caldwell(ROOT, opportunities, progress, next_day), current)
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

            bad = json.loads((ROOT / OCTOBER).read_text(encoding='utf-8'))
            case = next(row for row in bad['sections'][0]['rows'] if row['permit_id'] == 'BC25-000210')
            case['matched_design_review']['jobsite_address'] = '2809 S 11TH AVE'
            target.write_text(json.dumps(bad), encoding='utf-8')
            progress, opportunities = PermitProgress(), {}
            with self.assertRaises(ValueError):
                apply_reviewed_caldwell(root, opportunities, progress, NOW)
            self.assertEqual((progress.permits, progress.sources, opportunities), ({}, {}, {}))
