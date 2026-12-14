from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import csv
import json
import unittest
from unittest.mock import patch

from idaho_permits.collectors.nampa_commercial import (
    COLLECTOR, REVIEWED_ARCHIVE, REVIEWED_AT, REVIEWED_SOURCE, SOURCE, SITE,
    NampaCommercialCollector, apply_reviewed_nampa_commercial, parse_batches,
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


class NampaReviewedCommercialTests(unittest.TestCase):
    def test_reviewed_controls_replay_without_refresh_or_duplicate_events(self):
        root = Path(__file__).resolve().parents[1]
        progress = PermitProgress()
        later = '2026-12-13T12:30:00+00:00'
        live = parse_batches(fixture(), START, END).progress[0]
        live = {**live, 'permit_id': 'COM-05665-2026', 'issue_date': '2026-12-03'}
        progress.observe(SOURCE, SITE + '#/search', [live], '2026-12-07T22:40:00+00:00',
                         complete=True, coverage_start='2026-12-01', coverage_end='2026-12-07')
        prior_live = progress.permits['ID:NAMPA:COM-05665-2026'].copy()
        prior_live_health = progress.sources[('ID', 'NAMPA', SOURCE)].copy()

        self.assertIsNone(apply_reviewed_nampa_commercial(root, progress, '2026-12-07T21:42:36+00:00'))
        with patch('idaho_permits.collectors.nampa_commercial.subprocess.run') as run:
            status = apply_reviewed_nampa_commercial(root, progress, later)
            self.assertEqual((status['records_seen'], status['qualifying_records'],
                              status['latest_issued_date'], status['status']), (2, 0, '2026-11-18', 'manual'))
            self.assertEqual(progress.permits['ID:NAMPA:COM-05665-2026'], prior_live)
            self.assertEqual(progress.sources[('ID', 'NAMPA', SOURCE)], prior_live_health)
            for row in fixture():
                expected, = row['rows']
                record = progress.permits['ID:NAMPA:' + expected['id']]
                self.assertEqual((record['record_kind'], record['stage'], record['issued_flag'],
                                  record['issue_date'], record['source_url'], record['source_evidence']),
                                 ('building_permit', 'issued', True, expected['issued'],
                                  expected['url'], {'permit_type': expected['type']}))
                self.assertEqual((record['first_observed_at'], record['last_observed_at'], record['changes'],
                                  record['project_name'], record['named_parties']), (REVIEWED_AT, REVIEWED_AT, [], None, []))
                self.assertIsNone(record.get('address'))
                self.assertIsNone(record.get('work_scope'))
            reviewed = progress.sources[('ID', 'NAMPA', REVIEWED_SOURCE)]
            self.assertIsNone(reviewed['last_successful_refresh'])
            self.assertEqual((reviewed['coverage_start'], reviewed['coverage_end']), (None, None))

            from idaho_permits.progress_exports import write_progress_exports
            from idaho_permits.reporting import reporting_report

            with TemporaryDirectory() as directory:
                canonical = Path(directory) / 'history.json'
                public = Path(directory) / 'public'
                data = public / 'data'
                progress.save(canonical, data / 'permit-progress.json')
                restored = PermitProgress.load(canonical)
                self.assertEqual(apply_reviewed_nampa_commercial(root, restored, later), status)
                self.assertEqual((restored.permits, restored.sources), (progress.permits, progress.sources))
                (data / 'sources.json').write_text('{}', encoding='utf-8')
                report = reporting_report([status], {}, [], set(), {}, later)
                write_progress_exports(public, restored, [status], report, later)
                with (data / 'permit-progress.csv').open(encoding='utf-8', newline='') as file:
                    records = {row['key']: row for row in csv.DictReader(file)}
                scout = json.loads((data / 'scout-nampa-issue-ids.json').read_text(encoding='utf-8'))
                with (data / 'scout-nampa-issue-ids.csv').open(encoding='utf-8', newline='') as file:
                    scout_csv = [[row[field] for field in scout['fields']] for row in csv.DictReader(file)]
                self.assertEqual(scout_csv, scout['rows'])
                for row in fixture():
                    expected, = row['rows']
                    record = records['ID:NAMPA:' + expected['id']]
                    self.assertEqual((record['issue_date'], record['source_url'], record['address']),
                                     (expected['issued'], expected['url'], ''))
                    self.assertIn([expected['id'], 'building_permit', expected['issued']], scout_csv)
                events = json.loads((data / 'permit-events.json').read_text(encoding='utf-8'))
                self.assertEqual(events['events'], [])
            run.assert_not_called()

    def test_archive_rejects_other_cases_and_leaves_prior_case_intact(self):
        checkout = Path(__file__).resolve().parents[1]
        progress = PermitProgress()
        prior = parse_batches(fixture(), START, END).progress[0]
        progress.observe(SOURCE, SITE + '#/search', [prior], '2026-12-07T22:40:00+00:00')
        retained = progress.permits['ID:NAMPA:' + SHELL].copy()
        expect = json.loads((checkout / REVIEWED_ARCHIVE).read_text(encoding='utf-8'))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertIsNone(apply_reviewed_nampa_commercial(root, progress, REVIEWED_AT))
            archive = root / REVIEWED_ARCHIVE
            archive.parent.mkdir()
            invalid = json.loads(json.dumps(expect))
            invalid['cases'][1]['id'] = 'COM-05375-2026'
            archive.write_text(json.dumps(invalid), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'hosted controls'):
                apply_reviewed_nampa_commercial(root, progress, REVIEWED_AT)
            self.assertEqual(progress.permits, {'ID:NAMPA:' + SHELL: retained})
            archive.write_text(json.dumps(expect), encoding='utf-8')
            status = apply_reviewed_nampa_commercial(root, progress, REVIEWED_AT)
            self.assertEqual(status['progress_retained_records'], 1)
            self.assertEqual(progress.permits['ID:NAMPA:' + SHELL], retained)
            self.assertEqual(progress.permits['ID:NAMPA:' + COMPLETE]['source_name'], REVIEWED_SOURCE)
