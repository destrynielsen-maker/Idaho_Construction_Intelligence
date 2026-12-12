import csv
from datetime import date
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from xml.etree import ElementTree

from idaho_permits.collectors.mccall import (
    ISSUER, LANDING, SOURCE, McCallPlanningCollector, _case_rows, _meeting_pages, _pdf_url,
)
from idaho_permits.progress import PermitProgress


TODAY = date(2026, 12, 11)
DECEMBER = date(2026, 12, 1)
AGENDA = 'https://www.mccall.id.us/AgendaCenter/ViewFile/Item/1052?fileID=5194'
HEADER = ('MCCALL\nPLANNING AND ZONING COMMISSION\nMeeting Agenda\n'
          'City of McCall Planning and Zoning Commission Page 1 of 1\nDecember 1st, 2026 Agenda\n')
EXPECTED = {'CUP-26-02', 'DR-26-02', 'DR-26-04', 'DR-26-05', 'DR-26-08', 'DR-26-09', 'FP-26-02',
            'FP-26-03', 'MPA-26-01', 'PPUD-26-02', 'PRE-APPLICATION-26-0005', 'PUDF-26-02',
            'PUDF-26-03', 'ROS-26-05', 'SH-26-02', 'SH-26-03', 'SH-26-04', 'SR-26-006', 'SR-26-05', 'SUB-26-03'}


class McCallPlanningTest(TestCase):
    def test_index_deduplicates_the_regular_html_links_and_bounds_dates(self):
        current = '<a href="/AgendaCenter/ViewFile/Agenda/_12012026-484?html=true">Agenda</a>'
        outside = '<a href="/AgendaCenter/ViewFile/Agenda/_09202025-290?html=true">Old agenda</a>'
        future = '<a href="/AgendaCenter/ViewFile/Agenda/_01052027-500?html=true">Future agenda</a>'
        self.assertEqual(_meeting_pages((current + outside + current + future).encode(), TODAY), [
            (DECEMBER, 'https://www.mccall.id.us/AgendaCenter/ViewFile/Agenda/_12012026-484?html=true')])
        self.assertEqual(_pdf_url(
            b'<a href="/AgendaCenter/ViewFile/Item/1052?fileID=5194">2026-12-01 Agenda.pdf</a>'
            b'<a href="/AgendaCenter/ViewFile/Item/1070?fileID=5313">P-Z Packet.pdf</a>'), AGENDA)
        with self.assertRaisesRegex(ValueError, 'one agenda PDF'):
            _pdf_url(b'<a href="https://example.test/AgendaCenter/ViewFile/Item/1052?fileID=5194">Agenda.pdf</a>')

    def test_only_legal_city_items_produce_planning_observations_and_keep_distinct_cases(self):
        business = ('1. NEW BUSINESS\n'
                    'DR-26-02 & SH-26-03 – 1301 East Lake Street (ACTION ITEM)\n'
                    'City of McCall, Valley County, Idaho.\n'
                    'PUDF-26-02 & FP-26-02 – Checked scope\n'
                    'County-jurisdiction parcel in the McCall Area of Impact, Valley County, Idaho.\n'
                    '2. ADJOURNMENT\n'
                    'SH-26-04 – Outside the active docket\n'
                    'City of McCall, Valley County, Idaho.')
        rows, withheld = _case_rows([HEADER + business], DECEMBER, AGENDA, 'a'*64)
        self.assertEqual([row[0] for row in rows], ['DR-26-02', 'SH-26-03'])
        self.assertEqual(withheld, {'PUDF-26-02', 'FP-26-02'})
        self.assertEqual(rows[0][1], '1301 East Lake Street')
        self.assertEqual(rows[0][3]['source_url'], AGENDA+'#page=1')
        with self.assertRaisesRegex(ValueError, 'date or publishing authority'):
            _case_rows([HEADER + business], TODAY, AGENDA, 'a'*64)
        with self.assertRaisesRegex(ValueError, 'unreadable PDF page'):
            _case_rows([HEADER + business, ''], DECEMBER, AGENDA, 'a'*64)

    def test_saved_agenda_history_retains_revisions_and_disallows_other_issuer(self):
        entry = dict(state='ID', issuer=ISSUER, permit_id='PUDF-26-02', record_kind='planning', stage='planning',
                     source_url=AGENDA+'#page=1', source_status='Listed on City consent agenda for 2026-12-01')
        with TemporaryDirectory() as directory:
            file = Path(directory)/'ledger.json'
            project = PermitProgress()
            for hour, digest in enumerate(('a'*64, 'a'*64, 'b'*64)):
                observation = dict(meeting_date='2026-12-01', source_url=entry['source_url'], pdf_sha256=digest)
                project.observe(SOURCE, LANDING, [{**entry, 'source_evidence': {'planning_agendas': [observation]}}],
                                f'2026-12-11T{hour:02}:00:00+00:00', complete=True)
                project.save(file, Path(directory)/'public.json')
                project = PermitProgress.load(file)
        saved = project.permits['ID:MCCALL:PUDF-26-02']
        self.assertEqual([item['pdf_sha256'] for item in saved['source_evidence']['planning_agendas']], ['a'*64,'b'*64])
        self.assertIsNone(saved['issue_date'])
        with self.assertRaisesRegex(ValueError, 'does not belong'):
            project.observe(SOURCE, LANDING,
                            [{**entry, 'issuer':'Valley County', 'source_evidence': saved['source_evidence']}],
                            '2026-12-11T04:00:00+00:00')


def hosted():
    from idaho_permits import pipeline

    collector = McCallPlanningCollector()
    report = collector.collect(TODAY)
    assert report.progress == collector.collect(TODAY).progress
    assert report.status == 'ok' and not report.permits and not report.latest_issued_date
    assert report.progress_coverage_start == '2026-09-01' and report.progress_coverage_end == '2026-12-01'
    assert report.progress_latest_record_date == '2026-12-01'
    assert '5 agendas' in report.note and '20 official case IDs' in report.note
    records = {row['permit_id']: row for row in report.progress}
    assert records.keys() == EXPECTED and len(report.progress) == len(EXPECTED)
    for code in ('DR-26-02', 'SH-26-03'):
        items = records[code]['source_evidence']['planning_agendas']
        assert [item['meeting_date'] for item in items] == ['2026-09-01','2026-10-06','2026-12-01']
        assert items[-1]['source_url'] == AGENDA+'#page=2'
        assert records[code]['project_name'] == '1301 East Lake Street'
    for code in ('PUDF-26-02', 'FP-26-02'):
        items = records[code]['source_evidence']['planning_agendas']
        assert [item['meeting_date'] for item in items] == ['2026-11-03','2026-12-01']
        assert items[-1]['source_url'] == AGENDA+'#page=2'
        assert records[code]['project_name'] == 'Dawson Trails'

    with TemporaryDirectory() as directory, patch.object(pipeline, 'COLLECTORS', [collector]):
        work = Path(directory)
        with patch.object(collector, 'collect', return_value=report):
            for _ in range(2):
                assert pipeline.run(work)['sources'][0]['status'] == 'ok'
        data = work/'public'/'data'
        json_rows = json.loads((data/'planning.json').read_text(encoding='utf-8'))['planning']
        with (data/'planning.csv').open(encoding='utf-8', newline='') as stream:
            csv_rows = {row['permit_id']: row for row in csv.DictReader(stream)}
        assert {row['permit_id'] for row in json_rows} == csv_rows.keys() == EXPECTED
        assert all(row['stage'] == 'planning' and row['issue_date'] is None
                   and row['source_evidence'] == json.loads(csv_rows[row['permit_id']]['source_evidence'])
                   for row in json_rows)
        snapshot = (data/'permit-progress.json').read_bytes()
        with patch('idaho_permits.collectors.mccall._get', side_effect=OSError('official source offline')):
            assert pipeline.run(work)['sources'][0]['status'] == 'error'
        assert (data/'permit-progress.json').read_bytes() == snapshot
        for feed in (work/'public'/'feeds').glob('*.xml'):
            assert all('ID:MCCALL:' not in guid.text for guid in ElementTree.parse(feed).findall('./channel/item/guid'))
    print('McCall: 20 City planning cases from five agendas, expected history and retained exports after failure')


if __name__ == '__main__' and sys.argv[1:] == ['--official']:
    hosted()
