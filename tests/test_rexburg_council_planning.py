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

from idaho_permits.collectors.rexburg import LANDING, SOURCE, RexburgCouncilPlanningCollector, _cases, _meetings
from idaho_permits.progress import PermitProgress


TODAY = date(2026, 12, 11)
NOVEMBER = date(2026, 11, 4)
DECEMBER = date(2026, 12, 2)
NEWSLETTERS = 'https://rexburg.edurooms.com/newsletters/city-of-rexburg/newsletters'
NOVEMBER_URL = NEWSLETTERS + '/city-council-meeting-november-4-2026'
DECEMBER_URL = NEWSLETTERS + '/city-council-meeting-december-2-2026'
ANNEXATION = '26-00321'
TAMANA = '26-00537'
CONTROL_CASES = {'26-00034', '26-00073', ANNEXATION, TAMANA, '26-00541', '26-00649'}


def agenda(day, contents, *, title_suffix='', after=''):
    title = f'City Council Meeting {day.strftime("%B")} {day.day}, {day.year}{title_suffix}'
    return (f'<title>{title}</title><main><h1>City of Rexburg</h1>'
            f'<svg><title></title></svg><ul>{contents}</ul>{after}</main>').encode()


class RexburgCouncilPlanningTest(TestCase):
    def test_index_is_authority_scoped_and_excludes_future(self):
        mock = (
            f'<a href="{DECEMBER_URL}">December</a>'
            f'<a href="{DECEMBER_URL}">Duplicate</a>'
            f'<a href="{NEWSLETTERS}/city-council-meeting-december-16-2026">Future</a>'
            f'<a href="{DECEMBER_URL.replace("rexburg.edurooms.com", "unrelated.example")}">Foreign</a>'
            f'<a href="{DECEMBER_URL}-other-page">Outside the agenda route</a>'
        ).encode()
        self.assertEqual(_meetings(mock, TODAY), [(DECEMBER, DECEMBER_URL)])
        with self.assertRaisesRegex(ValueError, 'agenda count'):
            _meetings(b'<h1>Sign in</h1>', TODAY)

    def test_only_complete_city_agendas_with_exact_case_numbers(self):
        body = agenda(
            DECEMBER,
            f'<li>Tabled Items:<ul><li>Annexation of 80 E 7th N ({ANNEXATION})</li></ul></li>'
            '<li>Discussion of subdivision code</li><li>Contract award 26-99001</li><li>Adjournment:</li>',
            after='<ul><li>Plat referenced in a newsletter footer 26-99002</li></ul>',
        )
        self.assertEqual(list(_cases(body, DECEMBER, DECEMBER_URL)), [ANNEXATION])
        with self.assertRaisesRegex(ValueError, 'does not match'):
            _cases(body, NOVEMBER, NOVEMBER_URL)
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            _cases(agenda(DECEMBER, f'<li>Annexation {ANNEXATION}</li>'), DECEMBER, DECEMBER_URL)
        self.assertEqual(_cases(agenda(DECEMBER, '', title_suffix=' - Cancelled'), DECEMBER, DECEMBER_URL), {})
        self.assertEqual(
            _cases(body, DECEMBER, DECEMBER_URL),
            _cases(body.replace(b'newsletter footer', b'new footer text'), DECEMBER, DECEMBER_URL),
        )

    def test_replay_retains_distinct_editions_without_issue_events(self):
        november = agenda(NOVEMBER, f'<li>Annexation ({ANNEXATION})</li><li>Adjournment</li>')
        december = agenda(DECEMBER, f'<li>Annexation tabled ({ANNEXATION})</li><li>Adjournment</li>')
        landing = f'"{NOVEMBER_URL}" "{DECEMBER_URL}"'.encode()
        with patch('idaho_permits.collectors.rexburg._get', side_effect=[landing, november, december]):
            result = RexburgCouncilPlanningCollector().collect(TODAY)
        self.assertEqual(result.permits, [])
        self.assertIsNone(result.latest_issued_date)
        self.assertEqual(result.progress_latest_record_date, DECEMBER.isoformat())
        ledger = PermitProgress()
        for _ in range(2):
            ledger.observe(SOURCE, LANDING, result.progress, '2026-12-11T20:00:00+00:00', complete=True)
        entry, = ledger.permits.values()
        self.assertIsNone(entry['issue_date'])
        self.assertIsNone(entry['issued_flag'])
        self.assertEqual([item['meeting_date'] for item in entry['source_evidence']['planning_agendas']],
                         [NOVEMBER.isoformat(), DECEMBER.isoformat()])
        self.assertEqual(entry['changes'], [])
        bogus = dict(result.progress[0], issuer='Madison County')
        with self.assertRaisesRegex(ValueError, 'only to supported planning cases'):
            ledger.observe(SOURCE, LANDING, [bogus], '2026-12-11T20:00:00+00:00')


def hosted():
    from idaho_permits import pipeline

    collector = RexburgCouncilPlanningCollector()
    result = collector.collect(TODAY)
    assert result == collector.collect(TODAY), 'The City index or normalized agenda fingerprint did not repeat'
    by_id = {row['permit_id']: row for row in result.progress}
    assert set(by_id) == CONTROL_CASES and len(result.progress) == 6
    assert result.progress_complete and not result.permits and result.latest_issued_date is None
    assert result.progress_coverage_start == '2026-08-05' and result.progress_coverage_end == DECEMBER.isoformat()
    assert result.progress_latest_record_date == DECEMBER.isoformat()
    assert by_id[TAMANA]['source_url'] == NOVEMBER_URL and '601 University Blvd' in by_id[TAMANA]['project_name']
    annexation = by_id[ANNEXATION]['source_evidence']['planning_agendas']
    assert len(annexation) == 7 and annexation[-1]['source_url'] == DECEMBER_URL
    assert sum(len(row['source_evidence']['planning_agendas']) for row in by_id.values()) == 12

    replay = SimpleNamespace(name=collector.name, landing_url=LANDING, progress_only=True, progress_kind='planning',
                             collect=Mock(side_effect=[result, result, OSError('official source unavailable')]))
    with TemporaryDirectory() as directory, patch.object(pipeline, 'COLLECTORS', [replay]):
        work = Path(directory)
        for _ in range(2):
            attempt = pipeline.run(work)
            assert attempt['sources'][0]['status'] == 'ok'
        public = work/'public'/'data'
        planning = (public/'planning.json').read_bytes()
        published = {row['permit_id']: row for row in json.loads(planning)['planning']}
        with (public/'planning.csv').open(encoding='utf-8', newline='') as stream:
            exported = {row['permit_id']: row for row in csv.DictReader(stream)}
        assert published.keys() == exported.keys() == by_id.keys()
        assert json.loads(exported[ANNEXATION]['source_evidence']) == published[ANNEXATION]['source_evidence']
        assert all(row['issue_date'] is None and row['issued_flag'] is None for row in published.values())
        progress_snapshot = (public/'permit-progress.json').read_bytes()
        assert pipeline.run(work)['sources'][0]['status'] == 'error'
        assert (public/'permit-progress.json').read_bytes() == progress_snapshot
        for feed in (work/'public'/'feeds').glob('*.xml'):
            assert not any(case in (node.text or '') for case in CONTROL_CASES
                           for node in ElementTree.parse(feed).findall('./channel/item/guid'))
    print('Rexburg: 9 official agendas, 6 planning case IDs, 12 distinct agenda observations and no issued-feed entries')


if __name__ == '__main__' and sys.argv[1:] == ['--official']:
    hosted()
