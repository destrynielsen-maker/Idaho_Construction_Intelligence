import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from idaho_permits.collectors.jefferson_county import JeffersonCountyApplicationCollector, _report_month


ROOT = 'https://www.jcgov.us/DocumentCenter/View/'
OCT_URL = ROOT + '6550/October-2026-Monthly-Building-Statistic-Report'
SEP_URL = ROOT + '6509/9-September-2026-Monthly-Building-Statistic-Report'
OCT = date(2026, 10, 1)
TODAY = date(2026, 11, 28)
HEADER = ['Case Number', 'Permit Type', 'Type Description', 'Location', 'Applicant Name',
          'Contractor Name', 'Contractor Address', 'Accepted\nDate', 'Valuation']


def row(number, kind='BPR-NEW', title='Single Family Dwelling', accepted='10/15/2026'):
    return [number, kind, title, '', 'Applicant', '', '', accepted, '$100,000']


def pdf(rows, *, period='October 2026', header=HEADER, extra_text=''):
    page = MagicMock()
    page.extract_tables.return_value = [[header, *rows]]
    page.extract_text.return_value = '\n'.join([
        'Jefferson County', 'Planning, Zoning & Building Department', period, 'Building Permits',
        *(item[0] for item in rows), extra_text,
    ])
    document = MagicMock()
    document.__enter__.return_value.pages = [page]
    return document


def index():
    return (f'<a href="{OCT_URL}">October 2026 Monthly Building Statistic Report</a>'
            f'<a href="{SEP_URL}">September 2026 Monthly Building Statistic Report</a>').encode()


class JeffersonCountyTests(unittest.TestCase):
    def setUp(self):
        self.collector = JeffersonCountyApplicationCollector()

    def test_report_links_require_exact_county_host_period_and_asset(self):
        title = 'October 2026 Monthly Building Statistic Report'
        self.assertEqual(_report_month(title, OCT_URL), OCT)
        self.assertEqual(_report_month('September 2026 Monthly Building Statistic Report', SEP_URL), date(2026, 9, 1))
        for url in (SEP_URL, OCT_URL + '?download=1', OCT_URL.replace('jcgov.us', 'example.org'),
                    OCT_URL.replace('/October-', '/9-October-')):
            with self.subTest(url=url):
                self.assertIsNone(_report_month(title, url))

    def test_collects_verified_application_receipts_and_omits_competing_cases(self):
        october = pdf([
            row('26-0464'), row('26-0507', 'BPC-NEW', 'Commercial - New Construction', '10/30/2026'),
            row('26-0508', 'RIGBY-RES', 'Rigby - Resid. New Construction & Additn'),
            row('HVC26-0509', 'HVAC-RESID', 'HVAC (Non-Commercial) Permit'),
        ])
        september = pdf([
            row('26-0464', accepted='9/28/2026'),
            row('26-0420', 'MN-RESNEW', 'Menan- Residential New Construction', '9/12/2026'),
            row('26-0421', 'LW-RESNEW', 'Lewisville- Residential New Construct.', '9/20/2026'),
        ], period='September 2026')
        with patch('pdfplumber.open', side_effect=[october, september]), \
                patch('idaho_permits.collectors.jefferson_county._get', side_effect=[index(), b'%PDF-', b'%PDF-']), \
                patch('idaho_permits.collectors.jefferson_county.sleep') as wait:
            result = self.collector.collect(TODAY)
        self.assertEqual(wait.call_count, 2)
        self.assertEqual(result.source, 'Jefferson County')
        self.assertEqual(result.status, 'degraded')
        self.assertFalse(result.progress_complete)
        self.assertEqual(result.permits, [])
        self.assertIsNone(result.latest_issued_date)
        self.assertEqual(result.progress_coverage_end, '2026-10-30')
        self.assertEqual(result.report_period_end, '2026-10-31')
        self.assertEqual(self.collector.progress_kind, 'received')
        self.assertEqual([p['permit_id'] for p in result.progress], ['26-0507', '26-0420', '26-0421'])
        self.assertEqual(result.progress[0]['source_url'], OCT_URL + '#page=1')
        self.assertIn('6 building application rows across 5 distinct case IDs', result.note)
        self.assertIn('1 scoped case IDs with competing observations omitted', result.note)
        for permit in result.progress:
            self.assertEqual((permit['issuer'], permit['stage'], permit['inspection_status']),
                             ('Jefferson County', 'unknown', 'unknown'))
            self.assertIsNone(permit.get('source_status'))
            self.assertIsNone(permit.get('issue_date'))
            self.assertIsNone(permit.get('issued_flag'))

    def test_nonstructural_repeats_do_not_degrade_structural_scope(self):
        october = pdf([row('26-0491', 'BP-SOLAR', 'Solar Permit'), row('26-0521')])
        september = pdf([row('26-0491', 'BP-SOLAR', 'Solar Permit', '9/22/2026')], period='September 2026')
        with patch('pdfplumber.open', side_effect=[october, september]), \
                patch('idaho_permits.collectors.jefferson_county._get', side_effect=[index(), b'%PDF-', b'%PDF-']), \
                patch('idaho_permits.collectors.jefferson_county.sleep'):
            result = self.collector.collect(TODAY)
        self.assertEqual(result.status, 'ok')
        self.assertTrue(result.progress_complete)
        self.assertEqual([p['permit_id'] for p in result.progress], ['26-0521'])

    def test_known_conflicts_remain_excluded_after_a_report_rolls_out(self):
        october = pdf([row('26-0464'), row('26-0467', accepted='10/19/2026')])
        october_index = f'<a href="{OCT_URL}">October 2026 Monthly Building Statistic Report</a>'.encode()
        with patch('pdfplumber.open', return_value=october), \
                patch('idaho_permits.collectors.jefferson_county._get', side_effect=[october_index, b'%PDF-']), \
                patch('idaho_permits.collectors.jefferson_county.sleep'):
            result = self.collector.collect(TODAY)
        self.assertEqual(result.status, 'degraded')
        self.assertEqual([p['permit_id'] for p in result.progress], ['26-0467'])

    def test_missing_or_changed_scope_is_omitted_without_claiming_complete_refresh(self):
        october = pdf([row('26-0501', accepted=''), row('26-0502', title='Residential remodel'), row('26-0503')])
        with patch('pdfplumber.open', return_value=october), \
                patch('idaho_permits.collectors.jefferson_county._get',
                      side_effect=[f'<a href="{OCT_URL}">October 2026 Monthly Building Statistic Report</a>'.encode(), b'%PDF-']), \
                patch('idaho_permits.collectors.jefferson_county.sleep'):
            result = self.collector.collect(TODAY)
        self.assertFalse(result.progress_complete)
        self.assertEqual(result.status, 'degraded')
        self.assertEqual([p['permit_id'] for p in result.progress], ['26-0503'])
        self.assertIn('2 lacked a matched type or accepted date', result.note)

    def test_rejects_report_period_schema_and_identity_mismatches(self):
        building = row('26-0481')
        cases = [
            pdf([building], period='September 2026'),
            pdf([building], header=[*HEADER[:7], 'Issued Date', *HEADER[8:]]),
            pdf([building], extra_text='26-0482'),
            pdf([building, building]),
            pdf([row(building[0], accepted='9/25/2026')]),
        ]
        for document in cases:
            with patch('pdfplumber.open', return_value=document), self.assertRaises(ValueError):
                self.collector.parse_report(b'%PDF-', OCT, TODAY, OCT_URL)
