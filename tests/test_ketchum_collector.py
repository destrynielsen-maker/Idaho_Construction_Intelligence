import csv
import json
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from xml.etree import ElementTree

from idaho_permits.collectors.ketchum import HEADERS, ISSUER, LANDING, KetchumApplicationCollector, _official_pdf, _parse_tables


NOVEMBER = 'https://ketchumidaho.gov/DocumentCenter/View/659/November-2026-Construction-Activity-Report?bidId='
DIGEST = '3ed1b23d243d6c5a594a0986c53db014c7f8430ede5ff527c0cc2d3f8b4ff06d'
TODAY = date(2026, 12, 11)


def report_row(first, second='', project='', address='', contractor='', kind='', cost=''):
    return (first, second, project, address, contractor, kind, cost, '', '', '', '', '')


class KetchumCollectorTest(TestCase):
    def test_exact_column_and_totals_with_separate_milestone(self):
        rows = [HEADERS, report_row('January'),
                report_row('26-KET-00001', '1/8/26', 'Primary buildings', '100 Site Ave', 'City listed LLC',
                           'New Construction Multi-Family', '$5.00'),
                report_row('26-KET-00002', '1/8/26', 'Repair', '101 Site Ave', 'Owner', 'Re-Roof', '$5.00'),
                report_row('26-KET-00003', '2/20/26', 'Inconsistent date', '102 Site Ave', 'TBD',
                           'Residential New Construction', '$7.00'),
                report_row('January Total', '3', cost='$17.00')]
        arguments = (date(2026, 1, 1), TODAY, NOVEMBER, DIGEST)
        records, count, withheld, latest = _parse_tables([[rows]], *arguments)
        self.assertEqual((count, withheld, latest), (3, 1, date(2026, 1, 8)))
        permit, = records
        self.assertEqual(permit['source_evidence']['application_complete_date'], '2026-01-08')
        self.assertEqual(permit['source_evidence']['site_address'], '100 Site Ave')
        self.assertEqual(permit['source_url'], NOVEMBER + '#page=1')
        self.assertEqual(permit['named_parties'][0]['role'], 'contractor')
        self.assertEqual(permit['stage'], 'unknown')
        self.assertFalse(any(permit.get(field) for field in ('received_date', 'issue_date', 'issued_flag', 'review_date')))
        with self.assertRaisesRegex(ValueError, 'subtotal'):
            _parse_tables([[rows[:2] + rows[3:]]], *arguments)
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            _parse_tables([[rows[:3] + [rows[2]] + rows[3:]]], *arguments)
        with self.assertRaisesRegex(ValueError, 'application completion column'):
            _parse_tables([[[(HEADERS[0], 'Issue Date', *HEADERS[2:]), *rows[1:]]]], *arguments)

    def test_access_denials_stop_at_first_request(self):
        url = 'https://ketchumidaho.gov/DocumentCenter/View/659'
        for code, location in ((403, NOVEMBER), (301, 'https://other.invalid/DocumentCenter/View/659'),
                               (301, 'https://ketchumidaho.gov/DocumentCenter/View/660')):
            with self.subTest(code=code, location=location), patch('idaho_permits.collectors.ketchum._get') as get:
                get.side_effect = HTTPError(url, code, 'fixture', {'Location': location}, None)
                with self.assertRaises(HTTPError):
                    _official_pdf(url)
                get.assert_called_once_with(url)


def hosted():
    from idaho_permits import pipeline
    from idaho_permits.models import Permit
    from idaho_permits.storage import save_permits

    batch = KetchumApplicationCollector().collect(today=TODAY)
    assert len(batch.progress) == 16 and not batch.permits and not batch.latest_issued_date
    assert batch.status == 'degraded' and '159 City report rows reconciled' in batch.note
    assert 'One date disagrees' in batch.note
    assert (batch.progress_coverage_start, batch.progress_coverage_end, batch.progress_latest_record_date) == (
        '2026-01-01', '2026-11-30', '2026-11-30')
    by_id = {row['permit_id']: row for row in batch.progress}
    assert set(by_id) == {'25-KET-00413', '25-KET-00414', '26-KET-00004', '26-KET-00081', '26-KET-00106',
                         '26-KET-00221', '26-KET-00238', '26-KET-00321', '26-KET-00322', '26-KET-00288',
                         '26-KET-00303', '26-KET-00304', '26-KET-00305', '26-KET-00306', '26-KET-00307', '26-KET-00378'}
    assert all(row['source_evidence']['pdf_sha256'] == DIGEST for row in by_id.values())
    assert by_id['26-KET-00378']['source_evidence']['application_complete_date'] == '2026-10-20'
    assert by_id['26-KET-00288']['source_evidence']['site_address'] == '108-110 RITCHIE DR BLDG 1'
    assert by_id['26-KET-00307']['source_url'] == NOVEMBER + '#page=2'
    revised = batch.progress[-1]
    conflicting = replace(batch, progress=[dict(revised, source_evidence={**revised['source_evidence'],
                         'application_complete_date': '2026-10-21'})])
    collector = SimpleNamespace(name=ISSUER, progress_only=True, landing_url=LANDING,
                                collect=Mock(side_effect=[batch, batch, conflicting, OSError('offline')]))
    with TemporaryDirectory() as temp, patch.object(pipeline, 'COLLECTORS', [collector]), \
            patch.object(pipeline, 'datetime', wraps=datetime) as clock:
        root = Path(temp)
        published = root/'public'/'data'
        sample = Permit('ID', 'Nampa', 'IDFIXTURE', '2026-12-02', 'New single-family dwelling', 'Fixture Site',
                        'Fixture source', 'https://example.invalid/report', first_seen_at='2026-12-03T08:00:00+00:00')
        save_permits(root/'data'/'permits.json', [sample], '2026-12-03T08:00:00+00:00')
        for day in (11, 12):
            clock.now.return_value = datetime(2026, 12, day, 8, tzinfo=timezone.utc)
            result = pipeline.run(root)
            assert result['total_stored'] == 1 and result['sources'][0]['status'] == 'degraded'
        before = (published/'permit-progress.json').read_bytes()
        payload = json.loads(before)
        assert len(payload['permits']) == 16
        with (published/'permit-progress.csv').open(encoding='utf-8', newline='') as report:
            csv_rows = {row['permit_id']: row for row in csv.DictReader(report)}
        for row in payload['permits']:
            assert row['first_observed_at'] == '2026-12-11T08:00:00+00:00' and not row['changes']
            assert row['issue_date'] is None and row['received_date'] is None
            matching = csv_rows[row['permit_id']]
            assert json.loads(matching['source_evidence']) == row['source_evidence']
        assert payload['sources'][0]['latest_official_record_date'] == '2026-11-30'
        for day in (13, 14):
            clock.now.return_value = datetime(2026, 12, day, 8, tzinfo=timezone.utc)
            result = pipeline.run(root)
            assert result['sources'][0]['status'] == 'error'
            assert (published/'permit-progress.json').read_bytes() == before
        assert all('KETCHUM' not in (guid.text or '') for feed in (root/'public'/'feeds').glob('*.xml')
                   for guid in ElementTree.parse(feed).findall('./channel/item/guid'))
    print('Ketchum official 159-row subtotal reconciliation, 16 completion records, preserved ledger and RSS gates passed')


if __name__ == '__main__' and sys.argv[1:] == ['--official']:
    hosted()
