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
from idaho_permits.models import Permit
from idaho_permits.storage import save_permits


class ProgressPipelineTest(TestCase):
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
