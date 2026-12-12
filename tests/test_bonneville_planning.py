from datetime import date
import csv
import json
from pathlib import Path
from shutil import copytree
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from idaho_permits.collectors.bonneville import BonnevillePlanningCollector, parse_hearing_tabs


TODAY = date(2026, 12, 11)
PLAT = 'PLT26-1985'
REZONE = 'RZN26-2180'


def fixture(*entries):
    sections = {'primary': {'views': [str(index) for index in range(len(entries))]}}
    views = {}
    layouts = {}
    widgets = {}
    for index, (label, detail) in enumerate(entries):
        item = str(index)
        views[item] = {'label': label, 'layout': {'LARGE': item}}
        layouts[item] = {'content': {'1': {'widgetId': item}}}
        widgets[item] = {'uri': 'widgets/common/text/', 'config': {'text': detail}}
    return dict(sections=sections, views=views, layouts=layouts, widgets=widgets)


class BonnevillePlanningTest(TestCase):
    def test_preserves_agenda_day_and_deduplicates_plat_document_views(self):
        index = fixture(
            ('December 2 2026 Agenda', 'Meeting notice'),
            (PLAT + ': Ellis Acres notice', PLAT + ': NOTICE - Ellis Acres Subdivision - Preliminary Plat'),
            (PLAT + ': Ellis Acres Pg 2 of 2', PLAT + ': Ellis Acres Subdivision Preliminary Plat Page 2 of 2'),
            (PLAT + ': Ellis Acres Pg 1 of 2', PLAT + ': Ellis Acres Subdivision - Preliminary Plat Page 1 of 2'),
            ('December 9 2026 Agenda', 'Schedule'),
            ('APL26-2282: Zoning appeal', 'An appeal beyond the supported new-project cases'),
            ('December 16 2026 Agenda', 'Future hearing'),
            (REZONE + ': Private Applicant', REZONE + ': Rezone from Grazing G-1 to Residential RA-1'),
        )
        days, records = parse_hearing_tabs(index, TODAY)
        self.assertEqual(days, [date(2026, 12, 2), date(2026, 12, 9)])
        self.assertEqual(list(records), [PLAT])
        title, primary, evidence = records[PLAT][days[0]]
        self.assertEqual(title, 'Ellis Acres Subdivision preliminary plat')
        self.assertTrue(primary)
        self.assertIn('Pg-1-of-2', evidence['source_url'])

    def test_rezone_details_and_public_title_exclude_applicant_name(self):
        index = fixture(('December 2 2026 Agenda', 'Meeting notice'),
                        (REZONE + ': Private Applicant', REZONE + ': Private Applicant for a Rezone from A-1 zone to C-2 zone'))
        _, records = parse_hearing_tabs(index, TODAY)
        self.assertEqual(records[REZONE][date(2026, 12, 2)][0], 'Rezone from A-1 zone to C-2 zone')

    def test_unpaired_site_specific_case_fails_closed(self):
        with self.assertRaisesRegex(ValueError, 'matching official case'):
            parse_hearing_tabs(fixture(('December 2 2026 Agenda', 'Meeting notice'),
                                       (REZONE + ': Applicant', PLAT + ': unrelated description')), TODAY)


def hosted():
    from idaho_permits import pipeline

    collector = BonnevillePlanningCollector()
    first = collector.collect(TODAY)
    second = collector.collect(TODAY)
    assert first == second and not first.permits
    ids = {PLAT, REZONE, 'RZN26-2043'}
    assert {row['permit_id'] for row in first.progress} == ids
    assert (first.progress_coverage_start, first.progress_coverage_end, first.progress_latest_record_date) == (
        '2026-12-02', '2026-12-09', '2026-12-02')
    assert all(len(row['source_evidence']['planning_agendas']) == 1 for row in first.progress)
    checkout = Path(__file__).resolve().parents[1]
    with TemporaryDirectory() as temp, patch.object(pipeline, 'COLLECTORS', [collector]), \
            patch.object(collector, 'collect', side_effect=[first, second, OSError('offline')]):
        root = Path(temp)
        copytree(checkout / 'data', root / 'data')
        copytree(checkout / 'public' / 'feeds', root / 'public' / 'feeds')
        first_run = pipeline.run(root)
        assert first_run['sources'][0]['status'] == 'ok'
        public = root / 'public' / 'data'
        rows = json.loads((public / 'planning.json').read_text(encoding='utf-8'))['planning']
        expected = {row['permit_id']: row['source_evidence'] for row in rows if row['issuer'] == collector.name}
        assert expected.keys() == ids
        with (public / 'planning.csv').open(encoding='utf-8', newline='') as stream:
            csv_rows = {row['permit_id']: json.loads(row['source_evidence']) for row in csv.DictReader(stream)
                        if row['issuer'] == collector.name}
        assert expected == csv_rows
        assert not any(row['jurisdiction'] == collector.name for row in
                       json.loads((public / 'permits.json').read_text(encoding='utf-8'))['permits'])
        assert all('ID:BONNEVILLE COUNTY:' not in path.read_text(encoding='utf-8')
                   for path in (root / 'public' / 'feeds').glob('*.xml'))
        pipeline.run(root)
        retained = (public / 'permit-progress.json').read_bytes()
        assert pipeline.run(root)['sources'][0]['status'] == 'error'
        assert (public / 'permit-progress.json').read_bytes() == retained
    print('Bonneville: three County planning case IDs and three dated observations; repeat, CSV/JSON and failure checks passed')


if __name__ == '__main__' and sys.argv[1:] == ['--official']:
    hosted()
