from datetime import date
from types import SimpleNamespace
import json
import unittest
from unittest.mock import patch

from idaho_permits.collectors.nampa_commercial import (
    COLLECTOR, SOURCE, SITE, NampaCommercialCollector, parse_batches,
)
from idaho_permits.progress import PermitProgress


START, END = date(2026, 11, 12), date(2026, 11, 18)
TYPE_SHELL = 'Commercial New Building Shell'
TYPE_COMPLETE = 'Commercial New Complete Building With Tenant'
SHELL = 'COM-05001-2025'
COMPLETE = 'COM-05552-2026'


def search_batch(kind, number, issue_date, uuid, status='Issued'):
    return {
        'scope': kind, 'period': {'lo': START.isoformat(), 'hi': END.isoformat()},
        'count': 1, 'observedCount': 1, 'detailUnavailable': 0,
        'rows': [{'id': number, 'issued': issue_date, 'type': kind, 'status': status,
                  'url': SITE + '#/permit/' + uuid, 'description': 'Official case label'}],
    }


def fixture():
    return [
        search_batch(TYPE_SHELL, SHELL, '2026-11-12', '1a7b62f0-ce01-4744-aa55-9c395aa83648'),
        search_batch(TYPE_COMPLETE, COMPLETE, '2026-11-18', '912ee993-1c03-4933-bcc8-5e9b15305fe1'),
    ]


class NampaCommercialTests(unittest.TestCase):
    def test_progress_keeps_issuer_and_official_type_without_publishing_leads(self):
        result = parse_batches(fixture(), START, END)
        self.assertEqual((result.source, result.progress_source_name, result.permits), (COLLECTOR, SOURCE, []))
        self.assertEqual((result.status, result.latest_issued_date), ('degraded', END.isoformat()))
        self.assertTrue(result.progress_complete)
        ledger = PermitProgress()
        ledger.observe(SOURCE, result.source_url, result.progress, '2026-11-18T23:00:00+00:00',
                       complete=True, default_issuer=('ID', 'Nampa'))
        ids = {key: row['source_evidence']['permit_type'] for key, row in ledger.permits.items()}
        self.assertEqual(ids, {f'ID:NAMPA:{SHELL}': TYPE_SHELL, f'ID:NAMPA:{COMPLETE}': TYPE_COMPLETE})
        self.assertTrue(all(row['issued_flag'] and row['inspection_status'] == 'unknown'
                            for row in ledger.permits.values()))

    def test_an_explicit_empty_type_is_valid(self):
        shell, complete = fixture()
        complete.update(count=0, observedCount=0, rows=[])
        result = parse_batches([shell, complete], START, END)
        self.assertEqual([row['permit_id'] for row in result.progress], [SHELL])
        self.assertTrue(result.progress_complete)

    def test_incomplete_or_wrong_source_is_rejected(self):
        for corrupt in (
            lambda b: b[1].update(detailUnavailable=1, observedCount=2),
            lambda b: b[1]['rows'][0].update(id=SHELL),
            lambda b: b[1]['rows'][0].update(issued='2026-11-19'),
            lambda b: b[1]['rows'][0].update(url='https://example.invalid/permit'),
            lambda b: b[1]['rows'][0].update(status='Under Review'),
        ):
            with self.subTest(corrupt=corrupt):
                payload = fixture()
                corrupt(payload)
                with self.assertRaises(ValueError):
                    parse_batches(payload, START, END)

    def test_collect_passes_one_bounded_window_to_the_public_browser(self):
        with (patch('idaho_permits.collectors.nampa_commercial.enabled', return_value=True),
              patch('idaho_permits.collectors.nampa_commercial.subprocess.run',
                    return_value=SimpleNamespace(stdout=json.dumps(fixture()).encode())) as browser):
            self.assertEqual(NampaCommercialCollector().collect(today=END).latest_issued_date, END.isoformat())
        self.assertEqual(browser.call_args.args[0][-2:], ['11/12/2026', '11/18/2026'])
        self.assertNotIn('shell', browser.call_args.kwargs)
