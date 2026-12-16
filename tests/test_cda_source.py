from pathlib import Path
from datetime import date
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from requests import HTTPError, Response

from idaho_permits import pipeline
from idaho_permits.collectors.coeur_dalene import CoeurDAleneCollector, REPORT_URL
from idaho_permits.models import Permit
from idaho_permits.storage import load_permits, save_permits


def response(status, content, content_type='text/html'):
    result = Response()
    result.status_code = status
    result.headers['Content-Type'] = content_type
    result._content = content
    result.url = REPORT_URL
    return result


MODULE = 'idaho_permits.collectors.coeur_dalene'


class FixedDate(date):
    @classmethod
    def today(cls):
        return cls(2026, 8, 28)



class TestCdaPublicSource(unittest.TestCase):
    def test_city_500_is_not_parsed(self):
        with patch(MODULE + '.requests.post', return_value=response(500, b'<html>Error</html>')) as post, \
                patch(MODULE + '.sleep') as delay, \
                patch(MODULE + '.pdf_text') as pdf:
            with self.assertRaisesRegex(RuntimeError, r'HTTP 500 .*no report parsed'):
                CoeurDAleneCollector().collect()
            self.assertEqual(post.call_count, 2)
            self.assertEqual(post.call_args_list[0], post.call_args_list[1])
            delay.assert_called_once()
            pdf.assert_not_called()

    def test_single_same_request_recovers_a_verified_report_after_500(self):
        text = ('Issued Building Permits\nFrom 7/25/2026 to 9/7/2026\n'
                'Address: 412 W LINDEN AVE Project: DUPLEX W/GARAGE\nIssued: Valuation: Type:\n'
                '152695-B\nDuplex08/17/2026Example Owner LLC $450,000.00\n')
        valid = response(200, b'%PDF-1.4 fixture', 'application/pdf')
        with patch(MODULE + '.requests.post', side_effect=[response(500, b'error'), valid]) as post, \
                patch(MODULE + '.sleep'), patch(MODULE + '.pdf_text', return_value=text) as pdf:
            result = CoeurDAleneCollector().collect(today=date(2026, 9, 7))
        self.assertEqual(post.call_args_list[0], post.call_args_list[1])
        pdf.assert_called_once_with(valid.content)
        self.assertTrue(result.progress_complete)
        self.assertIn('verified after one retry', result.note)
        self.assertEqual((result.latest_issued_date, result.progress_coverage_end), ('2026-08-17', '2026-09-07'))

    def test_other_errors_and_unverified_retry_responses_leave_the_source_failed(self):
        for status in (401, 403, 429, 503):
            with self.subTest(status=status), patch(MODULE + '.requests.post',
                    return_value=response(status, b'error')) as post, patch(MODULE + '.sleep') as delay:
                with self.assertRaises((HTTPError, RuntimeError)):
                    CoeurDAleneCollector().collect()
                post.assert_called_once()
                delay.assert_not_called()
        valid_magic = response(200, b'%PDF-1.4 fixture', 'application/pdf')
        with patch(MODULE + '.requests.post', side_effect=[response(500, b'error'), valid_magic]) as post, \
                patch(MODULE + '.sleep'), patch(MODULE + '.pdf_text', return_value='Wrong issue-report date'):
            with self.assertRaisesRegex(RuntimeError, 'did not verify the requested issue-report period'):
                CoeurDAleneCollector().collect(today=date(2026, 9, 7))
            self.assertEqual(post.call_count, 2)

    def test_html_200_even_with_pdf_mime_is_not_empty_success(self):
        with patch(MODULE + '.requests.post', return_value=response(200, b'<html>Error</html>', 'application/pdf')), \
                patch(MODULE + '.pdf_text') as pdf:
            with self.assertRaisesRegex(RuntimeError, r'did not return a PDF'):
                CoeurDAleneCollector().collect()
            pdf.assert_not_called()

    def test_pipeline_preserves_last_good_history_and_marks_error(self):
        collector = CoeurDAleneCollector()
        historical = Permit('ID', collector.name, 'Fixture-B', '2026-08-17',
                            'Duplex', 'Fixture Address', collector.name, REPORT_URL,
                            contractor='EXAMPLE HOMES LLC', first_seen_at='2026-08-18',
                            last_seen_at='2026-08-22')
        with TemporaryDirectory() as root, \
                patch.object(pipeline, 'COLLECTORS', [collector]), \
                patch(MODULE + '.sleep'), \
                patch(MODULE + '.requests.post', return_value=response(500, b'<html>Error</html>')):
            root = Path(root)
            store = root / 'data' / 'permits.json'
            save_permits(store, [historical], '2026-08-22')
            status, = pipeline.run(root)['sources']
            retained, = load_permits(store).values()
        self.assertEqual(status['status'], 'error')
        self.assertEqual(status['records_seen'], 0)
        self.assertEqual(retained.key, historical.key)
        self.assertEqual(retained.contractor, historical.contractor)
        self.assertEqual(retained.issued_date, historical.issued_date)
        self.assertEqual(retained.last_seen_at, historical.last_seen_at)

    def test_valid_pdf_magic_passes_to_existing_parser_despite_mime(self):
        text = '''
Permit Num:
Owner:
Address: 412 W LINDEN AVE Project: DUPLEX W/GARAGE
Issued: Valuation: Type:
152695-B
Duplex08/17/2026Example Owner LLC $450,000.00
Contractor: EXAMPLE HOMES LLC
'''
        content = b'%PDF-1.4 fixture; pdf_text mocked'
        with patch(MODULE + '.requests.post', return_value=response(200, content, 'application/octet-stream')), \
                patch(MODULE + '.pdf_text', return_value=text) as pdf, \
                patch(MODULE + '.date', FixedDate):
            results = CoeurDAleneCollector().collect()
            pdf.assert_called_once_with(content)
        self.assertEqual(len(results.permits), 1)
        permit, = results.permits
        self.assertEqual((permit.permit_number, permit.issued_date, permit.contractor), (
            '152695-B', '2026-08-17', 'EXAMPLE HOMES LLC'))
        self.assertEqual(permit.owner, 'Example Owner LLC')


    def test_progress_requires_the_exact_requested_period_regardless_of_date_padding(self):
        current = date(2026, 9, 7)
        text = (
            'Issued Building Permits\n{period}\n'
            'Address: 412 W LINDEN AVE Project: DUPLEX W/GARAGE\n'
            'Issued: Valuation: Type:\n152695-B\n'
            'Duplex08/17/2026Example Owner LLC $450,000.00\n'
        )
        official = response(200, b'%PDF-1.4 fixture', 'application/pdf')
        periods = (
            ('From 07/25/2026 to 09/07/2026', True),
            ('From 7/25/2026 to 9/7/2026', True),
            ('From 7/25/2026 to 9/6/2026', False),
            ('From 7/24/2026 to 9/7/2026', False),
            ('From 7/25/2026 to 9/7/2026\nFrom 7/25/2026 to 9/6/2026', False),
            ('From 7/25/2026 to 9/31/2026', False),
        )
        for period, matches in periods:
            with self.subTest(period=period), \
                    patch(MODULE + '.requests.post', return_value=official), \
                    patch(MODULE + '.pdf_text', return_value=text.format(period=period)):
                result = CoeurDAleneCollector().collect(today=current)
                self.assertEqual(len(result.permits), 1)
                self.assertEqual(result.progress_complete, matches)
                if matches:
                    self.assertEqual(result.progress[0]['permit_id'], '152695-B')
                    self.assertEqual(result.latest_issued_date, '2026-08-17')
                    self.assertEqual(result.progress_coverage_start, '2026-07-25')
                    self.assertEqual(result.progress_coverage_end, '2026-09-07')
                else:
                    self.assertIsNone(result.progress)
                    self.assertIsNone(result.latest_issued_date)
                    self.assertIsNone(result.progress_coverage_start)
                    self.assertIsNone(result.progress_coverage_end)


if __name__ == '__main__':
    unittest.main()
