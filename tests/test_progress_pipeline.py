import csv
import json
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from xml.etree import ElementTree

from idaho_permits import pipeline
from idaho_permits.collectors.base import CollectorResult
from idaho_permits.collectors.nampa_commercial import SOURCE as NAMPA_COMMERCIAL_SOURCE
from idaho_permits.collectors.nampa_css import (
    PROGRESS_SOURCE, REVIEWED_ARCHIVE, REVIEWED_SOURCE, SEARCH_TYPE, SITE, parse_batch,
)
from idaho_permits.progress import PermitProgress
from idaho_permits.models import Permit
from idaho_permits.storage import save_permits


class ProgressPipelineTest(TestCase):
    def test_nampa_residential_empty_checks_retained_and_reviewed_issuance(self):
        from datetime import date

        def browser_row(permit_id, issued, case_suffix):
            return dict(id=permit_id, issued=issued, address='1 Example Way', type=SEARCH_TYPE,
                        status='Issued', description='NEW SFD LOT 1', contractor=None,
                        url=SITE + '#/permit/11111111-1111-1111-1111-' + case_suffix)

        def period(start, end):
            return dict(lo=start, hi=end)

        def empty(start, end):
            payload = dict(scope=SEARCH_TYPE, period=period(start, end), rows=[], count=0,
                           observedCount=0, detailUnavailable=0, emptyResult=True)
            return parse_batch(payload, date.fromisoformat(start), date.fromisoformat(end), allow_empty=True)

        dated_row = browser_row('RES-10000-2026', '2026-11-24', '111111111110')
        dated_window = dict(scope=SEARCH_TYPE, period=period('2026-11-22', '2026-11-28'), count=1, rows=[dated_row])
        positive = parse_batch(dated_window, date(2026, 11, 22), date(2026, 11, 28))
        clean = empty('2026-11-28', '2026-12-04')
        automatic_conflict = empty('2026-11-22', '2026-11-28')
        reviewed_conflict = empty('2026-11-09', '2026-11-15')
        source = SimpleNamespace(
            name='Nampa', landing_url=SITE+'#/search',
            collect=Mock(side_effect=[positive, clean, automatic_conflict, reviewed_conflict, reviewed_conflict]),
        )
        with TemporaryDirectory() as directory, patch.object(pipeline, 'COLLECTORS', [source]), \
                patch.object(pipeline, 'datetime', wraps=datetime) as clock:
            root = Path(directory)
            data = root/'public'/'data'
            ledger = root/'data'/'permit-progress.json'
            reviewed = root/REVIEWED_ARCHIVE
            reviewed.parent.mkdir(parents=True)
            reviewed.write_text(json.dumps({
                'reviewed_at': '2026-11-27T10:00:00+00:00',
                'windows': [dict(scope=SEARCH_TYPE, period=period('2026-11-09', '2026-11-15'), count=1,
                                 rows=[browser_row('RES-10001-2026', '2026-11-12', '111111111111')])],
            }), encoding='utf-8')
            # A commercial issue in the clean window must not disqualify a residential zero.
            retained = PermitProgress()
            retained.observe(NAMPA_COMMERCIAL_SOURCE, SITE+'#/search', [
                dict(state='ID', issuer='Nampa', permit_id='COM-10000-2026', record_kind='building_permit',
                     stage='issued', issue_date='2026-11-29', source_url=SITE+'#/permit/11111111-1111-1111-1111-111111111112')
            ], '2026-11-29T12:00:00+00:00')
            retained.save(ledger, data/'permit-progress.json')
            clock.now.return_value = datetime(2026, 11, 29, 17, tzinfo=timezone.utc)
            pipeline.run(root)
            accepted_rows = json.loads(ledger.read_bytes())['permits']
            self.assertEqual({row['source_name'] for row in accepted_rows},
                             {PROGRESS_SOURCE, REVIEWED_SOURCE, NAMPA_COMMERCIAL_SOURCE})

            clock.now.return_value = datetime(2026, 12, 4, 17, tzinfo=timezone.utc)
            result = pipeline.run(root)
            status = result['sources'][0]
            self.assertEqual((status['status'], status['records_seen'], status['progress_success_at']),
                             ('degraded', 0, '2026-12-04T17:00:00+00:00'))
            snapshot = ledger.read_bytes()
            self.assertEqual(json.loads(snapshot)['permits'], accepted_rows)
            self.assertEqual((data/'permit-progress.json').read_bytes(), snapshot)
            snapshots = json.loads((data/'sources.json').read_text(encoding='utf-8'))
            report = next(row for row in snapshots['reporting_v1']['sources'] if row['id'] == 'nampa')
            self.assertEqual((report['collection_outcome'], report['observed_records'], report['last_success_at']),
                             ('success', 0, '2026-12-04T17:00:00+00:00'))

            def health():
                with (data/'source-health.csv').open(encoding='utf-8', newline='') as stream:
                    return next(row for row in csv.DictReader(stream) if row['source_name'] == PROGRESS_SOURCE)

            initial_health = health()
            self.assertEqual(initial_health['status'], 'partial')
            preserved = {key: initial_health[key] for key in (
                'last_successful_refresh', 'latest_official_record_date', 'coverage_start', 'coverage_end')}
            self.assertEqual(preserved, dict(last_successful_refresh='2026-12-04T17:00:00+00:00',
                latest_official_record_date='2026-11-24', coverage_start='2026-11-28', coverage_end='2026-12-04'))

            for day, permit_id in ((5, 'RES-10000-2026'), (6, 'RES-10001-2026')):
                with self.subTest(permit_id=permit_id):
                    clock.now.return_value = datetime(2026, 12, day, 17, tzinfo=timezone.utc)
                    rejected = pipeline.run(root)['sources'][0]
                    self.assertEqual(rejected['status'], 'error')
                    self.assertIn(f'conflicts with verified permit {permit_id}', rejected['note'])
                    self.assertEqual(ledger.read_bytes(), snapshot)
                    self.assertEqual((data/'permit-progress.json').read_bytes(), snapshot)
                    health_after = health()
                    self.assertEqual(health_after['status'], 'failed')
                    self.assertEqual({key: health_after[key] for key in preserved}, preserved)

            # A fresh checkout may have the validated archive before its reviewed rows are in the ledger.
            with TemporaryDirectory() as new_directory:
                fresh = Path(new_directory)
                fresh_archive = fresh/REVIEWED_ARCHIVE
                fresh_archive.parent.mkdir(parents=True)
                fresh_archive.write_bytes(reviewed.read_bytes())
                rejected = pipeline.run(fresh)['sources'][0]
                self.assertEqual(rejected['status'], 'error')
                self.assertIn('conflicts with verified permit RES-10001-2026', rejected['note'])
                rows = json.loads((fresh/'data'/'permit-progress.json').read_bytes())['permits']
                self.assertEqual([row['source_name'] for row in rows], [REVIEWED_SOURCE])

    def test_planning_status_only_records_change_once_and_preserves_absent_cases(self):
        url = 'https://example.invalid/city-planning'
        row = dict(state='ID', issuer='Victor', permit_id='LU2026-01', record_kind='planning', stage='planning',
                   source_url=url, source_status='Pending')
        previous = dict(row, permit_id='SD2026-01')
        batch = CollectorResult('Victor', url, [], progress=[row, previous], progress_complete=True)
        approved = replace(batch, progress=[dict(row, source_status='Approved')])
        malformed = replace(batch, progress=[dict(row, source_status='Issued', issue_date='2026-11-25')])
        source = SimpleNamespace(name='Victor', landing_url=url, progress_only=True, progress_kind='planning',
                                 collect=Mock(side_effect=[batch, approved, approved, malformed]))
        with TemporaryDirectory() as directory, patch.object(pipeline, 'COLLECTORS', [source]), \
                patch.object(pipeline, 'datetime', wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 11, 26, 8, tzinfo=timezone.utc)
            root = Path(directory)
            self.assertEqual(pipeline.run(root)['sources'][0]['status'], 'ok')
            clock.now.return_value = datetime(2026, 11, 27, 8, tzinfo=timezone.utc)
            pipeline.run(root)
            clock.now.return_value = datetime(2026, 11, 28, 8, tzinfo=timezone.utc)
            pipeline.run(root)
            public = root / 'public' / 'data'
            progress_file = public / 'permit-progress.json'
            before = progress_file.read_bytes()
            progress = json.loads(before)
            first, absent = progress['permits']
            self.assertEqual(first['changes'], [dict(field='source_status', previous_value='Pending',
                new_value='Approved', observed_at='2026-11-27T08:00:00+00:00', event_date=None)])
            self.assertEqual((absent['source_status'], absent['changes']), ('Pending', []))
            self.assertIsNone(progress['sources'][0]['latest_date_covered'])
            self.assertEqual(progress['sources'][0]['last_successful_refresh'], '2026-11-28T08:00:00+00:00')
            result = pipeline.run(root)
            self.assertEqual(result['sources'][0]['status'], 'error')
            self.assertEqual(progress_file.read_bytes(), before)
            self.assertEqual(result['total_stored'], 0)
            for feed in (root / 'public' / 'feeds').glob('*.xml'):
                self.assertEqual(ElementTree.parse(feed).findall('./channel/item/guid'), [])

    def test_issued_progress_source_preserves_issue_evidence_without_leads(self):
        issuer = 'Bingham County'
        url = 'https://example.invalid/county-issued-reports'
        stamp = datetime(2026, 11, 28, 8, tzinfo=timezone.utc)
        issue_date = '2026-10-28'
        row = dict(state='ID', issuer=issuer, permit_id='BPR-26-01', record_kind='building_permit', stage='issued',
                   issue_date=issue_date, issued_flag=True, source_url=url)
        batch = CollectorResult(issuer, url, [], latest_issued_date=issue_date, progress=[row],
                                progress_complete=True, progress_coverage_end='2026-10-31')
        lead = Permit('ID', issuer, 'WRONG-LEAD', issue_date, 'New single-family building', 'Example', 'Example', url)
        source = SimpleNamespace(name=issuer, landing_url=url, progress_only=True, progress_kind='issued',
            collect=Mock(side_effect=[batch, replace(batch, permits=[lead]), replace(batch, latest_issued_date='2026-10-29'),
                                      replace(batch, progress=[dict(row, issued_flag=None)]),
                                      replace(batch, progress=[dict(row, issuer='Blackfoot')]),
                                      replace(batch, progress=[dict(row, source_disposition='closed')]),
                                      replace(batch, progress=[dict(row, closed_date='2026-11-02')])]))
        with TemporaryDirectory() as directory, patch.object(pipeline, 'COLLECTORS', [source]), \
                patch.object(pipeline, 'datetime', wraps=datetime) as clock:
            clock.now.return_value = stamp
            root = Path(directory)
            public = root/'public'/'data'
            result = pipeline.run(root)
            self.assertEqual(result['total_stored'], 0)
            status, = result['sources']
            self.assertEqual((status['records_seen'], status['qualifying_records']), (1, 0))
            self.assertEqual(status['latest_issued_date'], issue_date)
            self.assertNotIn('latest_application_date', status)
            source_report = json.loads((public/'sources.json').read_text(encoding='utf-8'))['reporting_v1']['sources'][0]
            self.assertEqual((source_report['latest_date_kind'], source_report['latest_authoritative_date']), ('issued', issue_date))
            self.assertEqual((source_report['observed_records'], source_report['retained_records']), (1, 1))
            before = (public/'permit-progress.json').read_bytes()
            progress = json.loads(before)
            self.assertEqual(progress['sources'][0]['latest_date_covered'], '2026-10-31')
            self.assertEqual((progress['permits'][0]['issued_flag'], progress['permits'][0]['issue_date']), (True, issue_date))
            for malformed in ('unexpected lead', 'wrong summary date', 'unverified issue flag', 'wrong issuer',
                              'unverified terminal disposition', 'unverified closure date'):
                with self.subTest(malformed=malformed):
                    result = pipeline.run(root)
                    self.assertEqual(result['sources'][0]['status'], 'error')
                    self.assertEqual((public/'permit-progress.json').read_bytes(), before)
                    self.assertEqual(result['total_stored'], 0)
            for feed in (root/'public'/'feeds').glob('*.xml'):
                self.assertEqual(ElementTree.parse(feed).findall('./channel/item/guid'), [])

    def test_application_only_source_reports_coverage_without_publishing_leads(self):
        url = 'https://example.invalid/county-building-applications'
        stamp = datetime(2026, 11, 28, 8, tzinfo=timezone.utc)
        batch = CollectorResult('Ada County', url, [], progress_complete=True, progress_coverage_end='2026-11-27',
            progress=[dict(state='ID', issuer='Ada County', permit_id='APP-001', record_kind='building_permit',
                           stage='application_under_review', received_date='2026-11-27', source_url=url)])
        unexpected_lead = Permit('ID', 'Ada County', 'UNAUTHORIZED-LEAD', '2026-11-27',
                                 'New single-family building', 'Fixture address', 'Fixture', url)
        invalid = CollectorResult('Ada County', url, [unexpected_lead], progress=batch.progress)
        issue = CollectorResult('Ada County', url, [], progress=[dict(batch.progress[0], issue_date='2026-11-27')])
        wrong_issuer = CollectorResult('Ada County', url, [], progress=[dict(batch.progress[0], issuer='Boise')])
        source = SimpleNamespace(name='Ada County', landing_url=url, progress_only=True,
                                 collect=Mock(side_effect=[batch, invalid, issue, wrong_issuer]))
        with TemporaryDirectory() as directory, patch.object(pipeline, 'COLLECTORS', [source]), \
                patch.object(pipeline, 'datetime', wraps=datetime) as clock:
            clock.now.return_value = stamp
            root = Path(directory)
            data = root/'public'/'data'
            result = pipeline.run(root)
            status, = result['sources']
            self.assertEqual((status['records_seen'], status['qualifying_records']), (1, 0))
            self.assertEqual(result['total_stored'], 0)
            report = json.loads((data/'sources.json').read_text(encoding='utf-8'))['reporting_v1']['sources'][0]
            self.assertEqual((report['observed_records'], report['retained_records']), (1, 1))
            self.assertEqual((report['collection_outcome'], report['latest_date_kind']), ('success', 'application'))
            self.assertEqual(report['latest_authoritative_date'], '2026-11-27')
            before = (data/'permit-progress.json').read_bytes()
            self.assertEqual(json.loads(before)['permits'][0]['permit_id'], 'APP-001')
            for malformed in ('lead', 'issuance', 'issuer'):
                with self.subTest(malformed=malformed):
                    result = pipeline.run(root)
                    self.assertEqual(result['sources'][0]['status'], 'error')
                    self.assertEqual(result['total_stored'], 0)
                    self.assertEqual((data/'permit-progress.json').read_bytes(), before)
            feed = root/'public'/'feeds'/'new-construction.xml'
            self.assertEqual(ElementTree.parse(feed).findall('./channel/item/guid'), [])

    def test_failed_scoped_refresh_preserves_progress_and_existing_lead_guids(self):
        url = 'https://example.invalid/county-issue-source'
        collect = Mock(side_effect=[
            CollectorResult('Canyon County', url, [], status='degraded', progress_complete=True,
                report_period_end='2026-11-24', progress_coverage_end='2026-11-25',
                progress_source_name='Canyon County verified issue window', progress=[
                    dict(state='ID', issuer='Canyon County', permit_id='PROGRESS-001', record_kind='building_permit',
                         stage='issued', issue_date='2026-11-24', source_url=url)]),
            RuntimeError('County source unavailable'),
        ])
        source = SimpleNamespace(name='Canyon County', landing_url=url, collect=collect)
        now = [datetime(2026, 11, day, 2, tzinfo=timezone.utc) for day in (25, 26)]
        observed_at = now[0].replace(minute=3)
        with TemporaryDirectory() as directory, patch.object(pipeline, 'COLLECTORS', [source]), \
                patch.object(pipeline, 'datetime', wraps=datetime) as clock:
            clock.now.side_effect = [now[0], observed_at, now[1]]
            root = Path(directory)
            lead_store = root/'data'/'permits.json'
            progress_store = root/'data'/'permit-progress.json'
            public_progress = root/'public'/'data'/'permit-progress.json'
            public_feed = root/'public'/'feeds'/'new-construction.xml'
            prior = Permit('ID', 'Canyon County', 'LEGACY-001', '2026-11-20', 'New single-family building',
                           'Test project address', 'Fixture', url, first_seen_at='2026-11-21T02:00:00+00:00')
            save_permits(lead_store, [prior], now[0].isoformat())

            pipeline.run(root)
            baseline = progress_store.read_bytes()
            progress = json.loads(baseline)
            source_name = 'Canyon County verified issue window'
            self.assertEqual(progress['sources'][0]['source_name'], source_name)
            self.assertEqual(progress['permits'][0]['source_name'], source_name)
            self.assertEqual(progress['sources'][0]['last_successful_refresh'], observed_at.isoformat())
            self.assertEqual(progress['permits'][0]['last_observed_at'], observed_at.isoformat())
            self.assertEqual(progress['sources'][0]['latest_date_covered'], '2026-11-25')
            self.assertEqual(baseline, public_progress.read_bytes())
            before = json.loads(lead_store.read_text(encoding='utf-8'))['permits']
            guids = [element.text for element in ElementTree.parse(public_feed).findall('./channel/item/guid')]
            self.assertEqual(guids, [prior.key])
            self.assertEqual([p['key'] for p in before], [prior.key])
            self.assertEqual(before[0]['first_seen_at'], prior.first_seen_at)

            result = pipeline.run(root)
            self.assertEqual(result['sources'][0]['status'], 'error')
            self.assertEqual(progress_store.read_bytes(), baseline)
            self.assertEqual(public_progress.read_bytes(), baseline)
            self.assertEqual(json.loads(lead_store.read_text(encoding='utf-8'))['permits'], before)
            self.assertEqual([element.text for element in ElementTree.parse(public_feed).findall('./channel/item/guid')], guids)
