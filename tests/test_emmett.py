from datetime import date
from email.message import Message
import re
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from idaho_permits.collectors import emmett


TODAY = date(2026, 11, 28)
SEPTEMBER = f'https://{emmett.CITY_HOST}/_files/ugd/ee05ca_{"1" * 32}.pdf'
OCTOBER = f'https://{emmett.CITY_HOST}/_files/ugd/ee05ca_{"2" * 32}.pdf'
NOVEMBER = f'https://{emmett.CITY_HOST}/_files/ugd/ee05ca_{"3" * 32}.pdf'
OCTOBER_CDN = OCTOBER.replace(f'{emmett.CITY_HOST}/_files', emmett.CDN_HOST)
SEPARATOR = '----------  -------- ------------------------------ --------------- ----------------------------------   ------------  ----------'
CITY_ROBOTS = f'https://{emmett.CITY_HOST}/robots.txt'
CDN_ROBOTS = f'https://{emmett.CDN_HOST}/robots.txt'


def _index(links):
    links = ''.join(f'<h5><a href="{url}"><span>{label}</span></a></h5>' for label, url in links)
    return f'<main id="PAGES_CONTAINER"><h5>2026</h5>{links}</main>'.encode()


def _layout(period, *rows, label='Approval'):
    starts = [match.start() for match in re.finditer(r'-+', SEPARATOR)]
    widths = [end - start for start, end in zip(starts, starts[1:])]
    lines = [
        '11/06/26       CITY OF EMMETT         Page: 1 of 1',
        f'13:23:01  Permit Detail by Type For Permits Approved from {period}  Report ID: P100A2',
        f'            {label}',
        ' Permit      Date          Property Address             Type                    Applicant                 Valuation    Exp. Date',
        SEPARATOR,
    ]
    for number, approved, kind in rows:
        values = number, approved, '100 EXAMPLE STREET', kind, 'EXAMPLE APPLICANT', '20,000'
        lines.append(''.join(value.ljust(width) for value, width in zip(values, widths)) + '03/09/27')
    return '\n'.join(lines)


def _grouped_layout(*permit_groups):
    separator = '--------  ---------- ------------------------------ --------------- ----------------------------------   ------------  ----------'
    starts = [match.start() for match in re.finditer(r'-+', separator)]
    widths = [end - start for start, end in zip(starts, starts[1:])]
    lines = [
        '12/07/26        CITY OF EMMETT         Page: 1 of 1',
        '08:50:00 Permit Detail by Permit Type For Permits Approved from 11/01/26 to 11/30/26 For Permits   Report ID: P100F',
        'Approval                   Property Address',
        ' Date      Permit             Property #                Type                    Applicant                 Valuation    Exp. Date',
        separator,
    ]
    for category, kind, rows in permit_groups:
        lines.extend([f' {category}', f'   {kind}'])
        for number, approved in rows:
            values = approved, number, '100 EXAMPLE STREET', kind, 'EXAMPLE APPLICANT', '20,000'
            lines.append(''.join(value.ljust(width) for value, width in zip(values, widths)) + '05/09/27')
        lines.append(f'   Total Permits:    {len(rows)}')
    return '\n'.join(lines)


def _http_error(url, status, location=None):
    headers = Message()
    if location:
        headers['Location'] = location
    return HTTPError(url, status, 'Publisher response', headers, None)


class EmmettApprovalTests(unittest.TestCase):
    def test_recent_reports_publish_new_home_approval_rows_only(self):
        index = _index([('November', NOVEMBER), ('September\u200b', SEPTEMBER), ('October', OCTOBER)])
        responses = {CITY_ROBOTS: b'User-agent: *\nAllow: /', CDN_ROBOTS: b'User-agent: *\nAllow: /',
                     emmett.INDEX: index, OCTOBER: b'october', SEPTEMBER: b'september'}
        layouts = {
            b'october': _layout('10/01/26 to 10/31/26', ('12906', '10/08/26', 'NEW HOME'),
                                ('12907', '10/08/26', 'ADDITION'), ('12909', '10/12/26', 'COMMERCIAL')),
            b'september': _layout('09/01/26 to 09/30/26', ('12899', '09/23/26', 'NEW HOME')),
        }
        with (patch.object(emmett, '_get', side_effect=lambda url, **kwargs: responses[url]) as fetch,
              patch.object(emmett, 'pdf_layout', side_effect=lambda value: iter([layouts[value]]))):
            result = emmett.EmmettApprovalCollector().collect(today=TODAY)

        self.assertTrue(emmett.EmmettApprovalCollector.progress_only)
        self.assertEqual(emmett.EmmettApprovalCollector.progress_kind, 'approval')
        self.assertEqual([call.args[0] for call in fetch.call_args_list],
                         [CITY_ROBOTS, emmett.INDEX, CDN_ROBOTS, OCTOBER, SEPTEMBER])
        self.assertEqual(result.permits, [])
        self.assertIsNone(result.latest_issued_date)
        self.assertTrue(result.progress_complete)
        self.assertEqual(result.progress_coverage_end, '2026-10-31')
        self.assertEqual(result.progress_source_name, emmett.SOURCE_NAME)
        self.assertEqual([row['permit_id'] for row in result.progress], ['12906', '12899'])
        approval = result.progress[0]
        self.assertEqual((approval['issuer'], approval['record_kind'], approval['stage']),
                         ('Emmett', 'building_permit', 'review_approved_no_issue'))
        self.assertEqual((approval['review_date'], approval['review_result'], approval['source_status']),
                         ('2026-10-08', 'Approved', 'Permits Approved'))
        self.assertEqual(approval['source_url'], OCTOBER + '#page=1')
        self.assertEqual(approval['inspection_status'], 'unknown')
        self.assertIsNone(approval.get('issued_flag'))
        self.assertIsNone(approval.get('issue_date'))

    def test_grouped_november_report_reconciles_and_keeps_approvals_out_of_issued(self):
        layout = _grouped_layout(
            ('COMM COMMERCIAL', 'APARTMENTS', [('12769', '11/03/26')]),
            ('RESI RESIDENTIAL', 'NEW HOME', [('12919', '11/16/26'), ('12920', '11/16/26')]),
        )
        index = _index([('October', OCTOBER), ('November', NOVEMBER)])
        layouts = {
            NOVEMBER: layout,
            OCTOBER: _layout('10/01/26 to 10/31/26', ('12906', '10/08/26', 'NEW HOME')),
        }
        with (patch.object(emmett, '_get', return_value=index),
              patch.object(emmett, '_report', side_effect=lambda url, *args: url),
              patch.object(emmett, 'pdf_layout', side_effect=lambda url: iter([layouts[url]]))):
            result = emmett.EmmettApprovalCollector().collect(today=date(2026, 12, 7))

        self.assertEqual(result.permits, [])
        self.assertIsNone(result.latest_issued_date)
        self.assertTrue(result.progress_complete)
        self.assertEqual(result.progress_coverage_end, '2026-11-30')
        self.assertEqual({row['permit_id']: row['review_date'] for row in result.progress},
                         {'12919': '2026-11-16', '12920': '2026-11-16', '12906': '2026-10-08'})
        self.assertTrue(all(row['stage'] == 'review_approved_no_issue' for row in result.progress))

    def test_grouped_report_rejects_missing_rows_and_mislabeled_group(self):
        layout = _grouped_layout(('RESI RESIDENTIAL', 'NEW HOME', [('12919', '11/16/26')]))
        for invalid in (layout.replace('Total Permits:    1', 'Total Permits:    2'),
                        layout.replace('   NEW HOME\n', '   ADDITION\n'),
                        layout.removesuffix('   Total Permits:    1')):
            with (self.subTest(layout=invalid),
                  patch.object(emmett, 'pdf_layout', return_value=iter([invalid]))):
                with self.assertRaisesRegex(ValueError, 'Emmett approval report group'):
                    emmett._approval_rows(b'pdf', NOVEMBER, date(2026, 11, 1), date(2026, 12, 7))

    def test_report_header_and_approval_dates_must_match_month(self):
        for layout in (_layout('10/01/26 to 10/31/26', ('12906', '10/08/26', 'NEW HOME'), label='Issued'),
                       _layout('10/01/26 to 10/31/26', ('12906', '09/08/26', 'NEW HOME'))):
            with (self.subTest(layout=layout),
                  patch.object(emmett, 'pdf_layout', return_value=iter([layout]))):
                with self.assertRaises(ValueError):
                    emmett._approval_rows(b'pdf', OCTOBER, date(2026, 10, 1), TODAY)

    def test_duplicate_permit_identity_across_months_fails(self):
        index = _index([('September', SEPTEMBER), ('October', OCTOBER)])
        permit = {'permit_id': '12906'}
        with (patch.object(emmett, '_get', return_value=index),
              patch.object(emmett, '_report', return_value=b'pdf'),
              patch.object(emmett, '_approval_rows', return_value={'12906': permit})):
            with self.assertRaisesRegex(ValueError, 'Duplicate Emmett permit identity'):
                emmett.EmmettApprovalCollector().collect(today=TODAY)

    def test_only_exact_publisher_asset_can_follow_a_normal_redirect(self):
        with patch.object(emmett, '_get', side_effect=[_http_error(OCTOBER, 301, OCTOBER_CDN), b'pdf']) as fetch:
            self.assertEqual(emmett._report(OCTOBER, None, None), b'pdf')
            self.assertEqual([call.args[0] for call in fetch.call_args_list], [OCTOBER, OCTOBER_CDN])
        for location in ('https://other.example/' + OCTOBER_CDN.split('/')[-1], OCTOBER_CDN + '?download=1',
                         OCTOBER_CDN.replace('22222222', '11111111')):
            with (self.subTest(location=location),
                  patch.object(emmett, '_get', side_effect=_http_error(OCTOBER, 302, location)) as fetch):
                with self.assertRaises(HTTPError):
                    emmett._report(OCTOBER, None, None)
                fetch.assert_called_once_with(OCTOBER)

    def test_disallowed_report_path_or_asset_denial_is_not_retried(self):
        with patch.object(emmett, '_get', return_value=b'User-agent: *\nDisallow: /ugd/'):
            cdn_rules = emmett._robots(emmett.CDN_HOST)
        with patch.object(emmett, '_get', side_effect=_http_error(OCTOBER, 302, OCTOBER_CDN)) as fetch:
            with self.assertRaisesRegex(ValueError, 'policy disallows'):
                emmett._report(OCTOBER, None, cdn_rules)
            fetch.assert_called_once_with(OCTOBER)
        with patch.object(emmett, '_get', side_effect=_http_error(OCTOBER, 403)) as fetch:
            with self.assertRaises(HTTPError):
                emmett._report(OCTOBER, None, None)
            fetch.assert_called_once_with(OCTOBER)


if __name__ == '__main__':
    unittest.main()
