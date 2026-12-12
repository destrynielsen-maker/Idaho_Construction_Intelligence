import csv
from datetime import date
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from xml.etree import ElementTree

from idaho_permits.collectors.elmore_county import (
    ISSUER, LANDING, SOURCE, ElmoreCountyPlanningCollector, _bulletin, _case_rows,
)
from idaho_permits.collectors.monthly_reports import _get
from idaho_permits.progress import PermitProgress


TODAY = date(2026, 12, 11)
NOVEMBER = date(2026, 11, 18)
DECEMBER = date(2026, 12, 17)
NOVEMBER_URL = 'https://elmorecounty.org/wp-content/uploads/0.-PZ-Agenda-November-18-2026.pdf'
DECEMBER_URL = 'https://elmorecounty.org/wp-content/uploads/0.-PZ-Agenda-December-17-2026.pdf'
NOVEMBER_IDS = {
    'CUP-2024-01', 'CUP-2025-04', 'CUP-2026-06', 'CUP-2026-08', 'CUP-2026-13',
    'PP-2026-02', 'PP-2026-11', 'PP-2026-12', 'VAR-2026-04', 'ZOA-2026-02',
}
DECEMBER_IDS = {'PP-2026-02', 'CUP-2026-07', 'ZOA-2026-01', 'CUP-2024-01'}
CASE = 'PP-2026-02'
KEY = f'ID:ELMORE COUNTY:{CASE}'
HEADER = ('PLANNING AND ZONING COMMISSION\nElmore County Public Services Building #1\n'
          'Meeting Agenda\nPublic Meeting, Thursday*, December 17, 2026, at 5:00 p.m.\n')
END = '\nITEMS FROM THE PUBLIC:\nMEETING ADJOURN:'


def bulletin(month, day, url):
    return (f'<p><span>Planning and Zoning Hearing {month} {day},2026</span>'
            f'<br />(<a href="{url}">Agenda</a>)</p>').encode()


class ElmoreCountyPlanningTest(TestCase):
    def test_bulletin_requires_one_matching_date_and_official_pdf(self):
        page = bulletin('Dec', 17, DECEMBER_URL)
        self.assertEqual(_bulletin(b'<p><a href="/notices/">Agenda</a></p>' + page), (DECEMBER, DECEMBER_URL))
        with self.assertRaisesRegex(ValueError, 'one dated current agenda'):
            _bulletin(page * 2)
        with self.assertRaisesRegex(ValueError, 'unexpected agenda source'):
            _bulletin(bulletin('Dec', 17, 'https://example.test/other.pdf'))

    def test_case_items_span_pages_and_agenda_date_is_only_a_schedule(self):
        pages = [HEADER + 'PUBLIC HEARING – ACTION ITEMS:\n'
                 '1. Preliminary Plat (PP-2026-02) for a 2-lot subdivision for Jane Example.\n'
                 'CONSENT – ACTION ITEMS:\n1. Findings of Facts for Conditional Use Permit, CUP-2024-',
                 '01 with Master Site Plan.\n2. Approve prior minutes. ' + END + '\nCUP-2026-01']
        rows = {row['permit_id']: row for row in _case_rows(pages, DECEMBER, DECEMBER_URL, 'a'*64)}
        self.assertEqual(rows.keys(), {'PP-2026-02', 'CUP-2024-01'})
        self.assertIn('2-lot subdivision', rows[CASE]['project_name'])
        self.assertNotIn('Jane Example', rows[CASE]['project_name'])
        self.assertIn('agenda for 2026-12-17', rows['CUP-2024-01']['source_status'])
        self.assertEqual(rows['CUP-2024-01']['source_url'], DECEMBER_URL + '#page=1')
        self.assertTrue(all(row['stage'] == 'planning' and not row.get('issue_date') for row in rows.values()))
        with self.assertRaisesRegex(ValueError, 'authority'):
            _case_rows(pages, NOVEMBER, DECEMBER_URL, 'a'*64)
        with self.assertRaisesRegex(ValueError, 'missing its ending'):
            _case_rows(pages[:1], DECEMBER, DECEMBER_URL, 'a'*64)

    def test_replay_keeps_case_and_revision_history_across_current_bulletins(self):
        before = _case_rows([HEADER.replace('December 17', 'November 18') +
                             'PUBLIC HEARING:\n1. Preliminary Plat (PP-2026-02)' + END],
                            NOVEMBER, NOVEMBER_URL, 'a'*64)[0]
        current = HEADER + 'PUBLIC HEARING:\n1. Preliminary Plat (PP-2026-02)' + END
        after = _case_rows([current], DECEMBER, DECEMBER_URL, 'b'*64)[0]
        revision = _case_rows([current], DECEMBER, DECEMBER_URL, 'c'*64)[0]
        with TemporaryDirectory() as directory:
            canonical = Path(directory)/'canonical.json'
            public = Path(directory)/'public.json'
            ledger = PermitProgress()
            for hour, row in enumerate((before, after, after, revision, before)):
                ledger.observe(SOURCE, LANDING, [row], f'2026-12-11T{hour:02}:00:00+00:00', complete=True)
                ledger.save(canonical, public)
                ledger = PermitProgress.load(canonical)
        stored = ledger.permits[KEY]
        self.assertEqual(stored['source_evidence']['planning_agendas'], [
            row['source_evidence']['planning_agendas'][0] for row in (before, after, revision)])
        self.assertEqual(stored['source_status'], after['source_status'])
        self.assertEqual(stored['source_url'], stored['source_status_url'])
        self.assertEqual(stored['first_observed_at'], '2026-12-11T00:00:00+00:00')
        self.assertIsNone(stored['issue_date'])
        self.assertIsNone(stored['received_date'])
        foreign = dict(after, issuer='Valley County')
        with self.assertRaisesRegex(ValueError, 'does not belong'):
            ledger.observe(SOURCE, LANDING, [foreign], '2026-12-11T23:00:00+00:00')
        distant = dict(after, source_evidence={'planning_agendas': [{
            **after['source_evidence']['planning_agendas'][0], 'meeting_date': '2027-07-01'}]})
        with self.assertRaisesRegex(ValueError, 'later than observation'):
            ledger.observe(SOURCE, LANDING, [distant], '2026-12-11T23:00:00+00:00')


def hosted():
    from idaho_permits import pipeline

    collector = ElmoreCountyPlanningCollector()
    december = collector.collect(TODAY)
    assert december.progress == collector.collect(TODAY).progress
    assert {row['permit_id'] for row in december.progress} == DECEMBER_IDS
    assert december.progress_latest_record_date is None
    current = {row['permit_id']: row for row in december.progress}
    assert '4 duplexes in Night Sky View Subdivision' in current['CUP-2026-07']['project_name']
    assert '2-lot subdivision' in current[CASE]['project_name']
    assert all(row['source_url'] == DECEMBER_URL + '#page=1' for row in current.values())
    assert december.progress_complete and december.status == 'degraded' and not december.permits
    with patch('idaho_permits.collectors.elmore_county._get',
               side_effect=[bulletin('Nov', 18, NOVEMBER_URL), _get(NOVEMBER_URL)]):
        november = collector.collect(TODAY)
    assert {row['permit_id'] for row in november.progress} == NOVEMBER_IDS
    assert november.progress_latest_record_date == '2026-11-18'
    assert next(row['source_url'] for row in november.progress if row['permit_id'] == CASE).endswith('#page=2')

    replay = SimpleNamespace(name=ISSUER, landing_url=LANDING, progress_only=True, progress_kind='planning',
                             collect=Mock(side_effect=[november, december, december, OSError('offline')]))
    with TemporaryDirectory() as directory, patch.object(pipeline, 'COLLECTORS', [replay]):
        work = Path(directory)
        for _ in range(3):
            result = pipeline.run(work)
            assert result['sources'][0]['status'] == 'degraded'
        data = work/'public'/'data'
        published = {row['permit_id']: row for row in json.loads((data/'planning.json').read_text(encoding='utf-8'))['planning']}
        with (data/'planning.csv').open(encoding='utf-8', newline='') as stream:
            exported = {row['permit_id']: row for row in csv.DictReader(stream)}
        assert published.keys() == exported.keys() == NOVEMBER_IDS | DECEMBER_IDS
        assert all(row['stage'] == 'planning' and row['issue_date'] is None for row in published.values())
        assert all(json.loads(exported[key]['source_evidence']) == published[key]['source_evidence'] for key in published)
        assert [row['meeting_date'] for row in published[CASE]['source_evidence']['planning_agendas']] == ['2026-11-18', '2026-12-17']
        assert published[CASE]['source_url'] == DECEMBER_URL + '#page=1'

        def health():
            with (data/'source-health.csv').open(encoding='utf-8', newline='') as stream:
                return next(row for row in csv.DictReader(stream) if row['issuer'] == ISSUER)

        accepted = health()
        assert accepted['status'] == 'partial' and accepted['last_successful_refresh']
        assert accepted['latest_official_record_date'] == '2026-11-18'
        assert accepted['record_kind'] == 'planning' and not accepted['coverage_end']
        snapshot = (data/'permit-progress.json').read_bytes()
        assert pipeline.run(work)['sources'][0]['status'] == 'error'
        assert health()['status'] == 'failed' and health()['last_successful_refresh'] == accepted['last_successful_refresh']
        assert (data/'permit-progress.json').read_bytes() == snapshot
        for feed in (work/'public'/'feeds').glob('*.xml'):
            assert all('ELMORE COUNTY' not in guid.text for guid in ElementTree.parse(feed).findall('./channel/item/guid'))
    print('Elmore County: four current case IDs, ten prior IDs, twelve retained after replay, and no issued-feed entries')


if __name__ == '__main__' and sys.argv[1:] == ['--official']:
    hosted()
