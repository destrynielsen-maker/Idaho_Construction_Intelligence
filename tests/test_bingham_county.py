import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from idaho_permits.collectors.bingham_county import BinghamCountyPermitCollector, _report_link


BASE = 'https://www.binghamid.gov'
FOLDER = '/media/Departments/PlanningandDevelopment/Building%20Permit%20Activity%20Reports/2026%20Reports/'
OCT_URL = BASE + FOLDER + 'October%20BP%20Y2026.pdf'
SEP_URL = BASE + FOLDER + 'September%20BP%20Y2026.pdf'
CO_URL = BASE + FOLDER + 'October%20CO%20Log%20Y2026.pdf'
OCT = date(2026, 10, 1)
TODAY = date(2026, 11, 28)
HEADER = ['Record #', 'Title', 'Type', 'Date Issued', 'Owner Name', 'Full Address', 'Value']
RESIDENTIAL = 'Building & Mechanical Permit'
COMMERCIAL = 'Building Permit-Commercial Bldg Permit'
FLOODPLAIN = 'Floodplain Development Permit'


def row(number, title, issue='10/14/2026', kind='Permit/License'):
    return [number, title, kind, issue, 'Example owner', '100 Example Avenue', '$225,000.00']


def document(rows, *, header=HEADER, extra_text=''):
    page = MagicMock()
    page.extract_tables.return_value = [[header, *rows]]
    page.extract_text.return_value = '\n'.join([*(row[0] for row in rows), extra_text])
    pdf = MagicMock()
    pdf.__enter__.return_value.pages = [page]
    return pdf


def links(*items):
    return ''.join(f'<a href="{url}">{month}</a>' for month, url in items).encode()


class BinghamCountyTests(unittest.TestCase):
    def setUp(self):
        self.collector = BinghamCountyPermitCollector()

    def test_uses_month_matched_county_building_reports_and_ignores_certificates(self):
        landing = self.collector.landing_url
        self.assertEqual(_report_link('October', OCT_URL, landing), (OCT, OCT_URL))
        self.assertEqual(_report_link('October', OCT_URL.replace('%20', ' '), landing), (OCT, OCT_URL))
        march = BASE + FOLDER + 'March-BP-Y2026.pdf'
        self.assertEqual(_report_link('March', march, landing), (date(2026, 3, 1), march))
        for invalid in (CO_URL, SEP_URL, OCT_URL.replace('Y2026', 'Y2025'), OCT_URL + '?download=1',
                        OCT_URL.replace(BASE, 'https://example.org')):
            with self.subTest(url=invalid):
                self.assertIsNone(_report_link('October', invalid, landing))

    def test_reconciles_multiple_components_and_projects_only_matching_structural_titles(self):
        mock = document([
            row('BPR-26-88', RESIDENTIAL), row('BPR-26-88', FLOODPLAIN),
            row('BPC-26-11', COMMERCIAL), row('BPAL-26-12', RESIDENTIAL),
            row('BPA-26-13', 'Building Permit-Accessory Building'),
        ])
        with patch('pdfplumber.open', return_value=mock):
            progress, components = self.collector.parse_report(b'%PDF-', OCT, TODAY, OCT_URL)
        self.assertEqual(len(components), 5)
        self.assertEqual(set(progress), {'BPR-26-88', 'BPC-26-11'})
        event = progress['BPR-26-88']
        self.assertEqual((event['issuer'], event['stage'], event['issue_date']),
                         ('Bingham County', 'issued', '2026-10-14'))
        self.assertEqual(event['source_url'], OCT_URL + '#page=1')
        self.assertEqual(event['source_status'], 'Issued')
        self.assertTrue(event['issued_flag'])
        self.assertIsNone(event['received_date'])
        self.assertEqual(event['inspection_status'], 'unknown')

    def test_rejects_malformed_structure_duplicate_components_and_unverified_issuance(self):
        valid = row('BPR-26-88', RESIDENTIAL)
        invalid = [
            document([valid], header=[*HEADER[:3], 'Date Submitted', *HEADER[4:]]),
            document([valid], extra_text='BPR-26-99'),
            document([valid, row(valid[0], valid[1], '10/28/2026')]),
            document([row(valid[0], valid[1], kind='Certificate')]),
            document([row(valid[0], valid[1], '9/29/2026')]),
        ]
        for pdf in invalid:
            with patch('pdfplumber.open', return_value=pdf), self.assertRaises(ValueError):
                self.collector.parse_report(b'%PDF-', OCT, TODAY, OCT_URL)

    def test_collects_two_reports_only_into_progress_and_caps_open_month_coverage(self):
        index = links(('October', CO_URL), ('September', SEP_URL), ('October', OCT_URL))
        october = document([row('BPR-26-88', RESIDENTIAL), row('BPR-26-88', FLOODPLAIN),
                            row('BPA-26-95', 'Building Permit-Accessory Building', '10/30/2026')])
        september = document([row('BPC-26-11', COMMERCIAL, '9/10/2026')])
        for today, covered in ((date(2026, 10, 30), '2026-10-30'), (TODAY, '2026-10-31')):
            with self.subTest(today=today), patch('pdfplumber.open', side_effect=[october, september]), \
                    patch('idaho_permits.collectors.bingham_county._get', side_effect=[index, b'%PDF-', b'%PDF-']) as get:
                result = self.collector.collect(today)
                self.assertEqual(result.progress_coverage_end, covered)
                self.assertEqual([call.args[0] for call in get.call_args_list],
                                 [self.collector.landing_url, OCT_URL, SEP_URL])
        self.assertTrue(self.collector.progress_only)
        self.assertEqual(self.collector.progress_kind, 'issued')
        self.assertEqual(result.permits, [])
        self.assertEqual(result.latest_issued_date, '2026-10-14')
        self.assertEqual(result.report_period_end, '2026-10-31')
        self.assertTrue(result.progress_complete)
        self.assertEqual(result.progress_source_name, self.collector.source_name)
        self.assertEqual([item['permit_id'] for item in result.progress], ['BPR-26-88', 'BPC-26-11'])
        self.assertIn('4 issued components across 3 distinct record IDs', result.note)

    def test_rejects_repeated_structural_identity_across_reports(self):
        index = links(('September', SEP_URL), ('October', OCT_URL))
        october = document([row('BPR-26-88', RESIDENTIAL)])
        september = document([row('BPR-26-88', RESIDENTIAL, '9/10/2026')])
        with patch('pdfplumber.open', side_effect=[october, september]), \
                patch('idaho_permits.collectors.bingham_county._get', side_effect=[index, b'%PDF-', b'%PDF-']), \
                self.assertRaisesRegex(ValueError, 'across report periods'):
            self.collector.collect(TODAY)
