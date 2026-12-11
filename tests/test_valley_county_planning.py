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

from idaho_permits.collectors.valley_county import (
    ISSUER, LANDING, SOURCE, ValleyCountyPlanningCollector, _case_rows, _meetings,
)
from idaho_permits.progress import PermitProgress


TODAY = date(2026, 12, 11)
NOVEMBER = date(2026, 11, 19)
DECEMBER = date(2026, 12, 10)
NOVEMBER_URL = 'https://www.valleycountyid.gov/meetingfiles/17687/agendas/706d5ba7ca844f4981e7a3c5b982754d.pdf'
DECEMBER_URL = 'https://www.valleycountyid.gov/meetingfiles/13774/agendas/57be5566224143cf920915e711d4a9cb.pdf'
CASE = 'PUD 26-001'


def observation(day, url, digest):
    return {'meeting_date': day.isoformat(), 'source_url': url + '#page=1', 'pdf_sha256': digest}


def case_row(document):
    return dict(state='ID', issuer=ISSUER, permit_id=CASE, record_kind='planning', stage='planning',
                source_status=f'Listed on County agenda for {document["meeting_date"]}',
                source_url=document['source_url'], source_evidence={'planning_agendas': [document]})


class ValleyCountyPlanningTest(TestCase):
    def test_agenda_requires_local_authority_date_and_docket_item(self):
        page = ('Valley County Planning and Zoning Commission\nA G E N D A\nNovember 19, 2026\n'
                'B. P.U.D 26-001 Red Ridge Village: proposed conceptual development.\n'
                'The existing SUB 22-02 was referenced in the discussion.\n'
                '• CUP 26-027 Listed under future agenda discussion')
        expected = (CASE, 'Red Ridge Village', observation(NOVEMBER, NOVEMBER_URL, 'a'*64))
        self.assertEqual(_case_rows([page], NOVEMBER, NOVEMBER_URL, 'a'*64), [expected])
        with self.assertRaisesRegex(ValueError, 'authority, date or document type'):
            _case_rows([page], DECEMBER, NOVEMBER_URL, 'a'*64)

    def test_public_notice_padding_variants_keep_the_same_legacy_identity(self):
        header = 'Valley County Planning and Zoning Commission\nA G E N D A\nDecember 10, 2026\n'
        rows = ('1. CUP 21-27 Timber Creek Reserve Subdivision Phase 2 & 3: extension.\n'
                '2. CUP 21-027 Timber Creek Reserve Subdivision Phase 2 & 3: extension.\n'
                '3. P.U.D 98-01 Tamarack Resort Planned Unit Development Amendment\n'
                '4. PUD 98- 1 Tamarack Resort Planned Unit Development Amendment\n'
                '5. SUB 26-013 Tamarack Resort Planned Unit Development Phase 4.1')
        cases = _case_rows([header + rows], DECEMBER, DECEMBER_URL, 'a'*64)
        self.assertEqual([case[0] for case in cases],
                         ['CUP 21-27', 'CUP 21-27', 'PUD 98-01', 'PUD 98-01', 'SUB 26-013'])

    def test_replay_preserves_distinct_agenda_dates_and_same_date_pdf_revisions(self):
        previous = observation(NOVEMBER, NOVEMBER_URL, 'a'*64)
        current = observation(DECEMBER, DECEMBER_URL, 'b'*64)
        revision = observation(DECEMBER, DECEMBER_URL, 'c'*64)
        key = f'ID:VALLEY COUNTY:{CASE}'
        with TemporaryDirectory() as directory:
            stored = Path(directory)/'progress.json'
            ledger = PermitProgress()
            for document in (previous, current, current, revision, previous):
                ledger.observe(SOURCE, LANDING, [case_row(document)], '2026-12-11T20:00:00+00:00', complete=True)
                ledger.save(stored, Path(directory)/'public.json')
                ledger = PermitProgress.load(stored)
            permit = ledger.permits[key]
            self.assertEqual(permit['source_evidence']['planning_agendas'], [previous, current, revision])
            self.assertEqual(permit['source_url'], current['source_url'])
            self.assertEqual(permit['source_status'], 'Listed on County agenda for 2026-12-10')
            self.assertIsNone(permit['received_date'])
            self.assertIsNone(permit['issue_date'])
            corrupt = dict(current, source_url='https://example.com/unrelated.pdf')
            with self.assertRaisesRegex(ValueError, 'evidence URL'):
                ledger.observe(SOURCE, LANDING, [case_row(corrupt)], '2026-12-11T21:00:00+00:00')
            self.assertEqual(ledger.permits[key], permit)


def hosted():
    from idaho_permits import pipeline

    windows = ((date(2026, 10, 1), date(2026, 10, 31)), (date(2026, 11, 1), date(2026, 11, 30)),
               (date(2026, 12, 1), TODAY))
    monthly = [event['id'] for start, end in windows for event in _meetings(start, end)]
    quarter = [event['id'] for event in _meetings(windows[0][0], TODAY)]
    assert set(monthly) == set(quarter) == {17615, 13773, 17687, 13774}
    assert len(monthly) == len(quarter) == 4
    report = ValleyCountyPlanningCollector().collect(TODAY)
    by_id = {r['permit_id']: r for r in report.progress}
    assert report.progress_complete and report.status == 'ok' and not report.permits and not report.latest_issued_date
    assert report.progress_latest_record_date == DECEMBER.isoformat()
    assert {'CUP 21-27', 'PUD 98-01', 'SUB 25-013'} <= by_id.keys()
    control = by_id[CASE]['source_evidence']['planning_agendas']
    assert {document['meeting_date'] for document in control} >= {NOVEMBER.isoformat(), DECEMBER.isoformat()}
    assert any(row['source_url'].startswith(DECEMBER_URL) for row in by_id['SUB 26-013']['source_evidence']['planning_agendas'])
    collector = SimpleNamespace(name=ISSUER, landing_url=LANDING, progress_only=True, progress_kind='planning',
                                collect=Mock(side_effect=[report, report, OSError('offline')]))
    with TemporaryDirectory() as directory, patch.object(pipeline, 'COLLECTORS', [collector]):
        work = Path(directory)
        for _ in range(2):
            result = pipeline.run(work)
            assert result['sources'][0]['status'] == 'ok'
        data = work/'public'/'data'
        before = (data/'planning.json').read_bytes()
        published = {row['permit_id']: row for row in json.loads(before)['planning']}
        with (data/'planning.csv').open(encoding='utf-8', newline='') as stream:
            export = {row['permit_id']: row for row in csv.DictReader(stream)}
        assert published.keys() == export.keys() == by_id.keys()
        assert json.loads(export[CASE]['source_evidence']) == published[CASE]['source_evidence']
        assert not published[CASE]['issue_date']
        sources = json.loads((data/'sources.json').read_text(encoding='utf-8'))['reporting_v1']['sources']
        health, = [source for source in sources if source['id'] == 'valley-county-agendas']
        assert health['latest_date_kind'] == 'planning' and health['latest_authoritative_date'] == '2026-12-10'
        snapshot = (data/'permit-progress.json').read_bytes()
        failed = pipeline.run(work)
        assert failed['sources'][0]['status'] == 'error' and (data/'permit-progress.json').read_bytes() == snapshot
        for feed in (work/'public'/'feeds').glob('*.xml'):
            assert all('VALLEY COUNTY' not in guid.text for guid in ElementTree.parse(feed).findall('./channel/item/guid'))
    print(f'Valley County four meeting controls, {len(by_id)} planning cases, preserved revisions and no issued-feed entries')


if __name__ == '__main__' and sys.argv[1:] == ['--official']:
    hosted()
