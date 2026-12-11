import csv
from dataclasses import replace
from datetime import date
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from xml.etree import ElementTree

from idaho_permits.collectors.post_falls_reports import (
    COLLECTOR, LANDING, REQUIRED_FIELDS, _parse_export, _published_counts, parse_reports,
    PostFallsMonthlyReportCollector,
)


STORY = 'https://stories.opengov.com/postfalls/published/_qUc5c-jb'
TODAY = date(2026, 12, 11)


def _csv(rows):
    output = io.StringIO()
    writer = csv.DictWriter(output, sorted(REQUIRED_FIELDS))
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode('utf-8')


class PostFallsMonthlyReportTest(TestCase):
    def test_report_row_proves_multifamily_without_treating_accessory_as_primary(self):
        month = date(2026, 11, 1)
        counts = [['Building Type', 'November 2026'], ['Count', ''],
                  ['Multi-Family', '1'], ['Accessory Structure', '1'], ['COUNT', '2']]
        expected = _published_counts(counts, [month])
        row = {'Record #': 'BLDC-26-4', 'Record Type': 'Commercial Building Permit',
               'Address': '100 Fixture Ln', 'Permit/License Issued Date': '2026-11-05',
               'Type of Work': 'New Construction', 'Building Type': 'Multi-Family',
               'Contractor Name': 'Fixture Builder', 'Multifamily Units': '24'}
        accessory = dict(row, **{'Record #': 'BLDC-26-5', 'Building Type': 'Accessory Structure'})
        permit, = _parse_export('Commercial', STORY, _csv([row, accessory]), [month], expected)
        self.assertEqual((permit.key, permit.issued_date, permit.units), ('ID:POST FALLS:BLDC-26-4', '2026-11-05', 24))
        self.assertEqual(permit.permit_type, 'New Multifamily Building')
        self.assertEqual(permit.contractor, 'Fixture Builder')
        with self.assertRaisesRegex(ValueError, 'reconcile'):
            _parse_export('Commercial', STORY, _csv([row]), [month], expected)
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            _parse_export('Commercial', STORY, _csv([row, row]), [month], expected)
        with self.assertRaisesRegex(ValueError, 'printed monthly subtotal'):
            _published_counts([*counts[:-1], ['COUNT', '3']], [month])

    @patch('idaho_permits.collectors.post_falls_reports._source_data')
    def test_absent_browser_is_a_collection_failure(self, collect):
        with patch.dict('os.environ', {'POST_FALLS_REPORTS_ENABLED': '0'}):
            with self.assertRaisesRegex(RuntimeError, 'browser dependencies unavailable'):
                PostFallsMonthlyReportCollector().collect()
        collect.assert_not_called()


def hosted():
    from idaho_permits import pipeline
    from idaho_permits.classify import classify_permit
    from idaho_permits.feeds import ISSUED_FEED
    from idaho_permits.storage import load_permits, save_permits

    batch = PostFallsMonthlyReportCollector().collect()
    again = PostFallsMonthlyReportCollector().collect()
    if batch.report_period_end == '2026-11-30':
        assert len(batch.permits) == 58 and '62 exported records reconcile' in batch.note
        assert batch.progress_coverage_start == '2026-10-01' and batch.latest_issued_date == '2026-11-25'
        controls = {'BLDR-26-924': ('2026-11-25', 'New Single Family Residential'),
                    'BLDC-26-91': ('2026-11-23', 'New Commercial Building')}
        by_id = {permit.permit_number: (permit.issued_date, permit.permit_type) for permit in batch.permits}
        assert all(by_id[permit_id] == evidence for permit_id, evidence in controls.items())
        assert sum(permit.permit_type == 'New Multifamily Building' for permit in batch.permits) == 9
    observed = {permit.key: permit.issued_date for permit in batch.permits}
    assert observed == {permit.key: permit.issued_date for permit in again.permits}
    assert all(row['issued_flag'] is True and row['stage'] == 'issued' for row in batch.progress)
    checkout = Path(__file__).resolve().parents[1]
    gis = [p for p in load_permits(checkout/'data'/'permits.json').values() if p.jurisdiction == 'Post Falls']
    original = {p.key: (p.issued_date, p.source_url, p.first_seen_at) for p in gis}
    monthly = next(p for p in reversed(batch.permits) if p.key not in original and classify_permit(p).qualifies)
    conflicting = replace(batch, permits=[replace(monthly, issued_date='2026-10-01')])
    collector = SimpleNamespace(name=COLLECTOR, landing_url=LANDING,
                                collect=Mock(side_effect=[batch, again, conflicting, OSError('offline')]))
    with TemporaryDirectory() as directory, patch.object(pipeline, 'COLLECTORS', [collector]):
        root = Path(directory)
        data = root/'data'/'permits.json'
        published = root/'public'/'data'
        save_permits(data, gis, '2026-12-11T08:00:00+00:00')
        first = pipeline.run(root)
        assert first['sources'][0]['status'] == 'ok'
        assert first['total_stored'] == len(observed.keys() | original.keys())
        final = load_permits(data)
        for key, prior in original.items():
            permit = final[key]
            assert (permit.issued_date, permit.source_url, permit.first_seen_at) == prior
        second = pipeline.run(root)
        assert second['total_stored'] == first['total_stored']
        before = (published/'permit-progress.json').read_bytes()
        progress = json.loads(before)['permits']
        with (published/'permit-progress.csv').open(encoding='utf-8', newline='') as stream:
            csv_records = {row['permit_id']: row['issue_date'] for row in csv.DictReader(stream)}
        assert csv_records == {row['permit_id']: row['issue_date'] for row in progress}
        assert all(not row['changes'] for row in progress)
        rss = root/'public'/'feeds'/ISSUED_FEED
        assert any(monthly.permit_number in item.text for item in ElementTree.parse(rss).findall('./channel/item/guid'))
        for _ in range(2):
            failure = pipeline.run(root)
            assert failure['sources'][0]['status'] == 'error'
            assert failure['total_stored'] == first['total_stored']
            assert (published/'permit-progress.json').read_bytes() == before
    print(f'Post Falls reconciled {len(observed)} primary issued buildings in two public collections; retained GIS and RSS passed')


if __name__ == '__main__' and sys.argv[1:] == ['--official']:
    hosted()
