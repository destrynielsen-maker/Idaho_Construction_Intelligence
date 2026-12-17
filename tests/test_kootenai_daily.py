"""County native report controls. Network access requires the explicit official check."""
import csv
from copy import deepcopy
from datetime import date
import json
from pathlib import Path
from shutil import copytree
import sys
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from idaho_permits.collectors.kootenai_daily import (
    KootenaiDailyCollector, SOURCE, _guest_links, new_building_use, project_report,
)
from idaho_permits.collectors.kootenai_workbook import parse_rows
from idaho_permits.collectors.kootenai_history import ARCHIVE, SOURCE as HISTORY, verified_history


START, END = date(2026, 12, 14), date(2026, 12, 16)
CONTROLS = {
    'RES26-1644': ('2026-12-14', '705562449'),
    'RES26-1645': ('2026-12-14', '705562442'),
    'RES26-1878': ('2026-12-14', '705579795'),
    'RES26-1975': ('2026-12-14', '705585122'),
    'RES26-1858': ('2026-12-15', '705579102'),
    'RES26-1619': ('2026-12-16', '705561882'),
    'RES26-1847': ('2026-12-16', '705578794'),
    'COM26-0067': ('2026-12-16', '705542331'),
}
SHEET = {
    1: {0: 'iMS', 3: 'Activity Report - Permits\nDate Issued from 12/14/2026 to 12/16/2026'},
    4: {2: 'Number'}, 5: {2: 'Location'}, 6: {2: 'Description', 4: 'Milestone', 5: 'Issued'},
    7: {0: 'RESIDENTIAL BUILDING (1)'}, 8: {1: 'NEW ONE FAMILY DWELLING (1)'},
    9: {2: 'RES26-1858', 4: 'Issued', 5: '12/15/26'},
    10: {2: '30364 [TEMP] N Archer Road, Rathdrum, ID 83858'}, 11: {2: 'NEW SFR | 2 STORY'},
    12: {0: 'Total Permits Issued: 1'},
}


class DailyReportTests(unittest.TestCase):
    def test_issue_date_subtotals_duplicates_and_incomplete_case_link(self):
        rows = parse_rows(SHEET, START, END)
        self.assertEqual(rows[0]['issue_date'], '2026-12-15')
        with self.assertRaisesRegex(ValueError, 'case link'):
            project_report(rows, 'f' * 64, {}, START, END)
        with self.assertRaises(ValueError):
            parse_rows(SHEET, END, END)
        for index, column, value in [
            (7, 0, 'RESIDENTIAL BUILDING (2)'), (8, 1, 'NEW ONE FAMILY DWELLING (2)'),
            (12, 0, 'Total Permits Issued: 0'), (9, 4, 'Approved'), (9, 5, '12/17/26'),
        ]:
            invalid = deepcopy(SHEET)
            invalid[index][column] = value
            with self.assertRaises(ValueError):
                parse_rows(invalid, START, END)
        with self.assertRaises(ValueError):
            parse_rows({**SHEET, 13: SHEET[9], 14: SHEET[10], 15: SHEET[11]}, START, END)

    def test_new_work_requires_explicit_scope_and_type(self):
        self.assertEqual(new_building_use('COMMERCIAL BUILDING', 'STRUCTURE', 'NEW STRUCTURE | OFFICE'), 'commercial')
        self.assertIsNone(new_building_use('COMMERCIAL BUILDING', 'STRUCTURE', 'NEW STRUCTURE | SIGN'))
        self.assertIsNone(new_building_use('RESIDENTIAL BUILDING', 'ACCESSORY STRUCTURE', 'NEW SFR GARAGE'))
        self.assertIsNone(new_building_use('RESIDENTIAL BUILDING', 'NEW ONE FAMILY DWELLING', 'NEW SFR | REMODEL'))

    def test_finaled_milestone_is_permitted_only_for_verified_excluded_types(self):
        sheet = deepcopy(SHEET)
        sheet[9][4] = 'Finaled'
        with self.assertRaises(ValueError):
            parse_rows(sheet, START, END)
        for subtype in ('AG EXEMPT', 'BUILDING EXTERIOR'):
            sheet[8][1] = subtype + ' (1)'
            rows = parse_rows(sheet, START, END)
            self.assertEqual(rows[0]['milestone'], 'Finaled')
            self.assertEqual(project_report(rows, '1' * 64, {}, START, END).progress, [])

    def test_scoped_zero_has_report_window_and_latest_raw_issue(self):
        rows = parse_rows({**SHEET, 8: {1: 'BUILDING EXTERIOR (1)'}, 11: {2: 'RE-ROOF'}}, START, END)
        result = project_report(rows, 'a' * 64, {}, START, END)
        self.assertEqual(result.progress, [])
        self.assertEqual(result.progress_latest_record_date, '2026-12-15')
        self.assertIsNone(result.latest_issued_date)
        self.assertIn('2026-12-14 through 2026-12-16', result.note)

    def test_reviewed_scope_counts_and_distinct_storage_ids(self):
        manifest = json.loads((Path(__file__).resolve().parents[1] / ARCHIVE).read_bytes())
        cases = verified_history(manifest)
        self.assertEqual(len(cases), 15)
        self.assertEqual(len({case['source_status_url'] for case in cases.values()}), 15)
        self.assertNotIn('RES25-0982', cases)  # as-built
        self.assertNotIn('COM26-0068', cases)  # canopy
        self.assertNotIn('RES26-1707', cases)  # prior review
        self.assertTrue(cases['COM26-0092']['evidence_conflicts'])
        self.assertIn('24 X 35', cases['COM26-0092']['source_evidence']['reported_scope_of_work'])
        for field, value in [('printed_total', 20), ('start', '2026-12-01'), ('prior_ids', [])]:
            changed = deepcopy(manifest)
            changed['windows'][2][field] = value
            with self.assertRaises(ValueError):
                verified_history(changed)


def feed_history(root):
    return {path.name: [(item.findtext('guid'), item.findtext('pubDate'))
                        for item in ET.parse(path).findall('./channel/item')]
            for path in (root / 'public/feeds').glob('*.xml')}


def ledger(root):
    data = json.loads((root / 'data/permit-progress.json').read_bytes())
    return {row['key']: row for row in data['permits']}


def verify_publication(first, second):
    from idaho_permits import pipeline

    expected = {number: (day, 'https://ims.kcgov.us/ims/Base/Details?EncrID=' + link)
                for number, (day, link) in CONTROLS.items()}
    for result in (first, second):
        assert result.progress_complete and not result.permits
        assert result.progress_latest_record_date == '2026-12-16'
        assert '12 building report rows reconciled' in result.note
        assert len(result.progress) == len(expected)
        assert {row['permit_id']: (row['issue_date'], row['source_status_url'])
                for row in result.progress} == expected
    checkout = Path(__file__).resolve().parents[1]
    history = verified_history(json.loads((checkout / ARCHIVE).read_bytes()))
    historical_keys = {'ID:KOOTENAI COUNTY:' + number for number in history}
    collector = KootenaiDailyCollector()
    omitted = deepcopy(second)
    omitted.progress = [row for row in omitted.progress if row['permit_id'] != 'COM26-0067']
    with TemporaryDirectory() as folder, patch.object(pipeline, 'COLLECTORS', [collector]), \
            patch.object(collector, 'collect', side_effect=[first, second, omitted, OSError('offline')]):
        root = Path(folder)
        copytree(checkout / 'data', root / 'data')
        copytree(checkout / 'public/feeds', root / 'public/feeds')
        original, rss = ledger(root), feed_history(root)
        public = root / 'public/data'
        keys = {'ID:KOOTENAI COUNTY:' + number for number in expected}
        for _ in range(2):
            assert pipeline.run(root)['sources'][0]['status'] == 'ok'
            current = ledger(root)
            assert current.keys() == original.keys() | keys | historical_keys
            assert all(current[key]['changes'] == row['changes'] for key, row in original.items())
            assert all(current[key] == original[key] for key in keys & original.keys()
                       if original[key]['source_name'] != SOURCE)
            assert feed_history(root) == rss
            with (public / 'permit-progress.csv').open(encoding='utf-8', newline='') as stream:
                exported = {row['key']: row for row in csv.DictReader(stream) if row['key'] in keys | historical_keys}
            assert exported.keys() == keys | historical_keys
            for key, row in exported.items():
                if key in historical_keys:
                    archived = history[row['permit_id']]
                    assert row['source_name'] == HISTORY
                    assert row['issue_date'] == archived['issue_date']
                    assert row['source_status_url'] == archived['source_status_url']
                    assert current[key]['changes'] == []
                else:
                    assert (row['issue_date'], row['source_status_url']) == expected[row['permit_id']]
                assert row['building_subtype'] == ('commercial' if row['permit_id'].startswith('COM') else 'single_family')
                assert row['work_scope'] == 'new_construction'
                assert row['county'] == 'Kootenai' and not row['city']
                assert row['issue_date'] == current[key]['issue_date']
        retained = (public / 'permit-progress.json').read_bytes()
        for _ in range(2):
            assert pipeline.run(root)['sources'][0]['status'] == 'error'
            assert (public / 'permit-progress.json').read_bytes() == retained
            health = json.loads((public / 'sources.json').read_bytes())['source_health']
            assert next(row for row in health if row['source_name'] == SOURCE)['status'] == 'failed'
            assert feed_history(root) == rss
    print('Kootenai County reconciled 12 official rows and 8 qualifying IDs twice. '
          'Issue dates, case URLs, prior records, failure retention, exports and six RSS histories passed.')


if __name__ == '__main__' and sys.argv[1:] == ['--official']:
    live = KootenaiDailyCollector()
    holiday = live.collect(today=date(2026, 11, 28))
    assert holiday.progress_complete and holiday.progress == []
    assert holiday.progress_latest_record_date == '2026-11-27'
    assert holiday.latest_issued_date is None and '1 building report rows reconciled' in holiday.note
    mixed = live.collect(today=date(2026, 12, 13))
    assert [row['permit_id'] for row in mixed.progress] == ['RES26-1299']
    assert '6 building report rows reconciled' in mixed.note
    storage = live.collect(today=date(2026, 12, 4))
    history = verified_history(json.loads((Path(__file__).resolve().parents[1] / ARCHIVE).read_bytes()))
    assert '21 building report rows reconciled' in storage.note
    assert {row['permit_id'] for row in storage.progress} == {
        'RES26-1707', 'RES26-1759', 'RES26-1743', 'RES26-1888', 'COM26-0090', 'COM26-0091', 'COM26-0092'}
    for row in storage.progress:
        if row['permit_id'] in {'RES26-1707', 'RES26-1759'}:
            assert row['issue_date'] == '2026-12-02'
        if row['permit_id'].startswith('COM'):
            assert row['source_status_url'] == history[row['permit_id']]['source_status_url']
            assert row['issue_date'] == '2026-12-03'
    with TemporaryDirectory() as scratch:
        try:
            _guest_links(scratch, date(2026, 12, 2), date(2026, 12, 4), [('2026-12-04', 'COM26-0092')])
        except CalledProcessError as error:
            assert b'single case issue date (not accepted, last navigation HTTP 200)' in error.stderr
        else:
            raise AssertionError('An incorrect single-result case date was accepted')
    print('Kootenai holiday, Finaled exclusions, exact storage case searches and prior issuances passed.')
    weekend = live.collect(today=START)
    assert weekend.progress_coverage_start == '2026-12-12'
    assert {row['permit_id'] for row in weekend.progress} == {
        number for number, (day, _) in CONTROLS.items() if day == START.isoformat()}
    verify_publication(live.collect(today=END), live.collect(today=END))
