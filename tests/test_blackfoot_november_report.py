from datetime import date
import unittest
from unittest.mock import patch

from idaho_permits.collectors.blackfoot import BlackfootPermitCollector


OCTOBER = date(2026, 10, 1)
NOVEMBER = date(2026, 11, 1)
TODAY = date(2026, 12, 5)
REPORT = ('https://www.cityofblackfoot.org/DocumentCenter/View/2360/'
          'Building-Permit-Report-November-2026')
NOVEMBER_HEADER = ('Record #  Record Type                   Applicant Name  Address        '
                   'Issued Date  Description                                         Sq. Ft.')
LEGACY_HEADER = ('Record #  Record Type                   Applicant Name  Address        '
                 'Description                                         Square Feet  Date')


def november_row(number, issued, work, size):
    return f'{number}  Residential Building Permit  Test Applicant  10 Test Street  {issued}  {work}  {size}'


class BlackfootNovemberReportTest(unittest.TestCase):
    def parse_layout(self, lines, period=NOVEMBER, today=TODAY):
        collector = BlackfootPermitCollector()
        with patch('idaho_permits.collectors.blackfoot.pdf_layout', return_value=['\n'.join(lines)]):
            return collector.parse_report(b'', period, today, REPORT)

    def test_explicit_issued_date_header_keeps_only_the_stick_built_home(self):
        permits, observed = self.parse_layout([
            NOVEMBER_HEADER,
            november_row('RES-26-59', '11/16/2026', 'Twin home with attached garage', '1,500'),
            november_row('RES-26-64', '11/20/2026', 'Accessory structure (shop)', '2,400'),
            november_row('RES-26-50', '11/30/2026', 'Stick built home with attached garage', '2,656'),
        ])

        self.assertEqual(observed, {'RES-26-59': date(2026, 11, 16), 'RES-26-64': date(2026, 11, 20),
                                    'RES-26-50': date(2026, 11, 30)})
        permit, = permits
        self.assertEqual((permit.permit_number, permit.issued_date, permit.area), ('RES-26-50', '2026-11-30', '2656'))
        self.assertEqual(permit.source_url, REPORT + '#page=1')
        self.assertTrue(permit.raw['issue_date_verified'])

    def test_legacy_date_column_still_requires_the_issued_report_marker(self):
        row = ('RES-26-43  Residential Building Permit  Test Applicant  10 Test Street  '
               'Stick built house  1,500  10/6/2026')
        permits, observed = self.parse_layout(
            ['Certificate of Occupancy/Completion                Permit Issued', LEGACY_HEADER, row],
            period=OCTOBER,
        )
        permit, = permits
        self.assertEqual((permit.permit_number, permit.issued_date), ('RES-26-43', '2026-10-06'))
        self.assertEqual(observed['RES-26-43'], date(2026, 10, 6))
        with self.assertRaisesRegex(ValueError, 'report headers'):
            self.parse_layout([LEGACY_HEADER, row], period=OCTOBER)

    def test_new_layout_rejects_ambiguous_headers_misplaced_and_out_of_period_dates(self):
        row = november_row('RES-26-50', '11/30/2026', 'Stick built home', '2,656')
        wrong_column = row.replace('11/30/2026  Stick built home', 'Stick built home  11/30/2026')
        for header, line, today, error in [
            (NOVEMBER_HEADER.replace('Issued Date', 'Date'), row, TODAY, 'report headers'),
            (NOVEMBER_HEADER, wrong_column, TODAY, 'unexpected table column'),
            (NOVEMBER_HEADER, row.replace('11/30/2026', '10/30/2026'), TODAY, 'outside the recognized report period'),
            (NOVEMBER_HEADER, row, date(2026, 11, 29), 'outside the recognized report period'),
        ]:
            with self.subTest(header=header, line=line, today=today):
                with self.assertRaisesRegex(ValueError, error):
                    self.parse_layout([header, line], today=today)


if __name__ == '__main__':
    unittest.main()
