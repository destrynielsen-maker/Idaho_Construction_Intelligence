from datetime import date
import unittest
from unittest.mock import call, patch
from urllib.error import HTTPError

from idaho_permits.collectors.moscow import HEADER, MoscowPermitCollector
from idaho_permits.collectors.bannock import BannockCountyPermitCollector


OCTOBER = date(2026, 10, 1)
TODAY = date(2026, 11, 27)
LINK = 'https://www.ci.moscow.id.us/Archive.aspx?ADID=558'
PDF = 'https://www.ci.moscow.id.us/ArchiveCenter/ViewFile/Item/558'


def row(number, issue, permit_type):
    return '   '.join((number, issue, 'Test Owner', '1', 'Builder LLC', '10 Test Way', permit_type, '$125,000.00'))


def report(*rows):
    return ['\n'.join(('OCTOBER 2026', '   '.join(HEADER), *rows))]


class MoscowMonthlyTest(unittest.TestCase):
    def setUp(self):
        self.collector = MoscowPermitCollector()

    def test_archive_link_is_scoped_to_official_issued_file(self):
        title = '2026 October Building Permits Issued (PDF)'
        self.assertEqual(self.collector.report_month(title, LINK), OCTOBER)
        self.assertEqual(self.collector.report_url(LINK), PDF)
        self.assertIsNone(self.collector.report_month(title, LINK.replace('www.ci.moscow.id.us', 'example.com')))

    def test_issued_scope_filters_out_existing_building_work(self):
        pages = report(row('BLD2026-0001', '10/30/2026', 'NEW COMMERCIAL'),
                       row('BLD2026-0002', '10/29/2026', 'COMMERCIAL ALTERATION'), '2   $250,000.00')
        permits, identities = self.collector.parse_pages(pages, OCTOBER, TODAY, PDF)
        self.assertEqual(len(identities), 2)
        permit, = permits
        self.assertEqual((permit.jurisdiction, permit.stage, permit.valuation), ('Moscow', 'PERMITTED', 125000.0))
        self.assertTrue(permit.raw['issue_date_verified'])
        self.assertIsNone(permit.owner)

    def test_contractor_role_and_page_come_from_report_column(self):
        public = row('BLD2026-0001', '10/30/2026', 'NEW COMMERCIAL')
        private = row('BLD2026-0002', '10/30/2026', 'NEW SINGLE FAMILY').replace('Builder LLC', 'Owner')
        permits, _ = self.collector.parse_pages(report(public, private, '2   $250,000.00'), OCTOBER, TODAY, PDF)
        first, second = [self.collector.progress_row(p) for p in permits]
        self.assertEqual(first['named_parties'], [dict(name='Builder LLC', role='contractor',
                                                       source_role='Contractor', source_url=PDF+'#page=1')])
        self.assertEqual(first['source_evidence']['permit_type'], 'NEW COMMERCIAL')
        self.assertEqual(second['named_parties'], [])

    @patch('idaho_permits.collectors.monthly_reports.sleep')
    @patch('idaho_permits.collectors.monthly_reports._get')
    def test_timeout_retry_reuses_same_request_once_across_index_and_report(self, get, sleep):
        index = f'<a href="{LINK}">2026 October Building Permits Issued (PDF)</a>'.encode()
        pages = report(row('BLD2026-0001', '10/30/2026', 'NEW COMMERCIAL'), '1    $    125,000.00')
        for sequence in ([TimeoutError(), index, b'pdf'], [index, TimeoutError(), b'pdf']):
            get.reset_mock()
            get.side_effect = sequence
            with patch('idaho_permits.collectors.moscow.pdf_layout', return_value=pages):
                result = self.collector.collect(TODAY)
            self.assertEqual(len(result.permits), 1)
            self.assertIn('timeout retry', result.note)
            request = call(self.collector.landing_url, limit=1_200_000)
            self.assertEqual(get.call_args_list, [request, request, call(PDF)] if sequence[1] == index
                             else [request, call(PDF), call(PDF)])
            sleep.assert_any_call(10)
        for sequence in ([TimeoutError(), TimeoutError()], [TimeoutError(), index, TimeoutError()],
                         [index, TimeoutError(), TimeoutError()]):
            get.reset_mock()
            get.side_effect = sequence
            with self.assertRaises(TimeoutError):
                self.collector.collect(TODAY)
            self.assertEqual(get.call_count, len(sequence))
        for sequence in ([403], [index, 403], [index, 429], [index, 500]):
            get.reset_mock()
            get.side_effect = [*sequence[:-1], HTTPError(PDF, sequence[-1], 'blocked', {}, None)]
            with self.assertRaises(HTTPError) as response:
                self.collector.collect(TODAY)
            response.exception.close()
            self.assertEqual(get.call_count, len(sequence))
        get.reset_mock()
        get.side_effect = [TimeoutError()]
        with self.assertRaises(TimeoutError):
            BannockCountyPermitCollector().collect(TODAY)
        self.assertEqual(get.call_count, 1)

    def test_each_month_requires_its_own_detailed_rows_and_totals(self):
        detail = row('BLD2026-0001', '10/30/2026', 'NEW COMMERCIAL')
        for rows in ([], [detail], [detail, '2   $125,000.00'], [detail, '1   $124,999.99']):
            with patch('idaho_permits.collectors.moscow.pdf_layout', return_value=report(*rows)):
                with self.assertRaisesRegex(ValueError, 'no individual issues|do not reconcile'):
                    self.collector.parse_report(b'pdf', OCTOBER, TODAY, PDF)

    def test_rejects_conflicting_identity_or_report_date(self):
        original = row('BLD2026-0001', '10/30/2026', 'NEW COMMERCIAL')
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            self.collector.parse_pages(report(original, original), OCTOBER, TODAY, PDF)
        with self.assertRaisesRegex(ValueError, 'outside'):
            self.collector.parse_pages(report(original.replace('10/30', '11/01')), OCTOBER, TODAY, PDF)


class BannockMonthlyTest(unittest.TestCase):
    def test_keeps_arimo_jobsite_and_county_issuer_separate(self):
        collector = BannockCountyPermitCollector()
        pages = ['\n'.join((
            'Record Type    Record #    Issued Date    Applicant    Parcel    Project Description',
            'Residential    RDP-26-80    10/1/2026    Example    Parcel    New Dwelling    Single-Family    $700,000.00',
            'City of Arimo    A-26-2    10/6/2026    Example    Parcel    New Dwelling    Single-Family    $120,000.00',
            'City of Other    A-26-3    10/6/2026    Example    Parcel    New Dwelling    Single-Family    $120,000.00',
            'City of Arimo    A-26-4    10/6/2026    Example    Parcel    Accessory Building    Shop    $30,000.00',
            'Accessory    RAS-26-85    10/6/2026    Example    Parcel    Accessory Building    Shop    $30,000.00',
        ))]
        permits, observed = collector.parse_pages(pages, OCTOBER, TODAY, collector.landing_url)
        self.assertEqual(set(observed), {'RDP-26-80', 'A-26-2', 'A-26-4', 'RAS-26-85'})
        detached, arimo = permits
        self.assertEqual(detached.address, '')
        self.assertEqual(detached.valuation, 700000.0)
        self.assertEqual((arimo.key, arimo.county, arimo.city, arimo.issued_date),
                         ('ID:BANNOCK COUNTY:A-26-2', 'Bannock', 'Arimo', '2026-10-06'))
        self.assertEqual(arimo.source_url, collector.landing_url + '#page=1')
        self.assertFalse(any((arimo.owner, arimo.contractor, arimo.address)))

    def test_older_city_record_requires_effective_county_agreement(self):
        collector = BannockCountyPermitCollector()
        period = date(2024, 12, 1)
        lines = ['Record Type    Record #    Issued Date    Applicant    Parcel    Project Description',
                 'City of Arimo    A-24-2    12/16/2024    Example    Parcel    New Dwelling    Single-Family    $100,000']
        self.assertEqual(collector.parse_pages(['\n'.join(lines)], period, TODAY, collector.landing_url), ([], {}))
