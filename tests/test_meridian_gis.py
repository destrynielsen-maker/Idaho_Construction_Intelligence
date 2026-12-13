from datetime import date
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import Mock, patch

from idaho_permits.collectors.meridian_gis import MeridianGISCollector


ISSUED_DAY = date(2026, 12, 4)
HOME = 'R-NEW-2026-1030'
HOME_ROW = {
    'OBJECTID': 1, 'B1_ALT_ID': HOME, 'B1_PER_TYPE': 'DS Residential',
    'B1_PER_SUB_TYPE': 'New', 'issue_date': 1796367600000, 'Permit_Issued_Task': 'Issue Permit',
    'Permit_Issued_Status': 'Issue Permit', 'Permit_Issued_Date': '2026-12-04',
    'job_address': 'Example Way', 'unit_count': 0,
}


class MeridianGISTest(TestCase):
    @patch('idaho_permits.collectors.meridian_gis._json')
    def test_verified_issue_metadata_and_scope(self, query):
        ids = {'objectIdFieldName': 'OBJECTID', 'objectIds': [1, 2, 3]}
        approval = {
            **HOME_ROW, 'OBJECTID': 2, 'B1_ALT_ID': 'R-NEW-2026-1031',
            'Permit_Issued_Status': 'Ready to Issue',
        }
        multifamily = {
            **HOME_ROW, 'OBJECTID': 3, 'B1_ALT_ID': 'C-MULTI-2025-0019',
            'B1_PER_TYPE': 'DS Commercial', 'job_address': ' 3445 W ARETE LN ', 'unit_count': 42,
        }
        features = [{'attributes': row} for row in (HOME_ROW, approval, multifamily)]
        query.side_effect = [ids, {'features': features}, ids]
        result = MeridianGISCollector().collect(today=ISSUED_DAY, session=Mock())
        self.assertEqual(result.permits, [])
        self.assertEqual(result.latest_issued_date, '2026-12-04')
        self.assertEqual([row['permit_id'] for row in result.progress], [HOME, 'C-MULTI-2025-0019'])
        evidence = result.progress[0]
        self.assertTrue(evidence['issued_flag'])
        self.assertEqual(evidence['inspection_status'], 'unknown')
        self.assertEqual(evidence['source_evidence']['permit_type'], 'New residential building')
        self.assertIn(HOME, evidence['source_url'])
        self.assertEqual(evidence['address'], 'Example Way')
        self.assertEqual(evidence['source_evidence']['site_address'], 'Example Way')
        self.assertEqual(evidence['source_evidence']['unit_count'], 0)
        self.assertNotIn('units', evidence)
        multifamily_record = result.progress[1]
        self.assertEqual(multifamily_record['address'], '3445 W ARETE LN')
        self.assertEqual(multifamily_record['units'], 42)
        self.assertEqual(multifamily_record['source_evidence']['unit_count'], 42)

    @patch('idaho_permits.collectors.meridian_gis._json')
    def test_rejects_incomplete_page_or_results_without_a_verified_issue(self, query):
        ids = {'objectIdFieldName': 'OBJECTID', 'objectIds': [1]}
        query.side_effect = [ids, {'features': []}]
        with self.assertRaisesRegex(RuntimeError, 'page did not reconcile'):
            MeridianGISCollector().collect(today=ISSUED_DAY, session=Mock())
        query.side_effect = [ids, {'features': [{'attributes': {
            **HOME_ROW, 'Permit_Issued_Date': '2026-12-03',
        }}]}, ids]
        with self.assertRaisesRegex(RuntimeError, 'did not verify any'):
            MeridianGISCollector().collect(today=ISSUED_DAY, session=Mock())


def verify_official_controls():
    controls = (
        (date(2026, 11, 29), 7, {
            'C-MULTI-2025-0019': ('2026-11-24', '3445 W ARETE LN', 42, 42),
            'C-MULTI-2025-0020': ('2026-11-24', '3436 W ARETE LN', 42, 42),
        }),
        (date(2026, 12, 12), 9, {'R-NEW-2026-1078': ('2026-12-11', '4244 W QUINTALE ST', None, 0)}),
    )
    for end, span, expected in controls:
        collector = MeridianGISCollector()
        collector.window_days = span
        collector.page_size = 5
        result = collector.collect(today=end)
        actual = {row['permit_id']: (row['issue_date'], row.get('address'), row.get('units'),
                                    row['source_evidence']['unit_count']) for row in result.progress}
        if not expected.items() <= actual.items() or result.permits:
            raise AssertionError(f'Meridian official controls did not reconcile through {end}')
        print(result.note, sorted(expected.items()), flush=True)

    from idaho_permits import pipeline

    repo = Path(__file__).resolve().parents[1]
    with TemporaryDirectory() as scratch:
        destination = Path(scratch)
        copytree(repo / 'data', destination / 'data')
        copytree(repo / 'public' / 'data', destination / 'public' / 'data')
        ledger = destination / 'data' / 'permit-progress.json'

        def progress():
            return {row['key']: row for row in json.loads(ledger.read_text())['permits']}

        original = progress()
        collector = MeridianGISCollector()
        collected = collector.collect()  # Exercise the same current rolling window as production.
        with patch.object(pipeline, 'COLLECTORS', [collector]), patch.object(collector, 'collect', return_value=collected):
            report = pipeline.run(destination)
        after = progress()
        if report['sources'][0]['status'] != 'ok' or not original.keys() <= after.keys():
            raise AssertionError('Meridian production entry point did not retain permit progress')
        home = after['ID:MERIDIAN:R-NEW-2026-1078']
        if (home['issue_date'] != '2026-12-11' or home['issued_flag'] is not True
                or home['address'] != '4244 W QUINTALE ST' or home.get('units') is not None
                or home['source_evidence']['unit_count'] != 0
                or home['field_evidence']['address']['source_url'] != home['source_url']):
            raise AssertionError('Verified December issue address or unit evidence was not exported accurately')
        retained_report_fields = ('source_name', 'source_url', 'source_status_url', 'issue_date',
                                  'stage', 'named_parties', 'first_observed_at', 'last_observed_at', 'changes')
        for number in ('C-MULTI-2025-0019', 'C-MULTI-2025-0020'):
            key = 'ID:MERIDIAN:' + number
            if any(after[key][field] != original[key][field] for field in retained_report_fields):
                raise AssertionError(f'Meridian GIS changed the priority report evidence for {number}')
        with patch.object(pipeline, 'COLLECTORS', [collector]), patch.object(collector, 'collect', side_effect=OSError):
            failed = pipeline.run(destination)
        if failed['sources'][0]['status'] != 'error' or progress() != after:
            raise AssertionError('Failed Meridian replay changed previously verified permit observations')
        print(f'Meridian scratch publication retained all {len(original)} prior progress IDs and failed safely.')


if __name__ == '__main__':
    import sys

    if sys.argv[1:] == ['--official']:
        verify_official_controls()
    else:
        main()
