import csv
from datetime import date
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree

from idaho_permits.collectors.driggs import DriggsPlanningCollector, GROUPS, INDEX, read_cases, read_status


TODAY = date(2026, 12, 11)
CONTROL = 'AX25-1'


class DriggsPlanningTest(unittest.TestCase):
    def test_shared_tributary_detail_needs_both_index_identities(self):
        annexation = '<p>AX26-2 <a href="/projects/sub26-2">Tributary Master Plan - Phase XV</a></p>'
        subdivision = '<p>SUB26-2 <a href="/projects/sub26-2">Tributary - North Highland Ph XV</a></p>'
        groups = {
            'Annexations': annexation,
            'Subdivisions': subdivision,
            'Conditional Use Permits': '<p>CUP25-1-B <a href="/projects/cup25-1-b">Hotel Driggs</a></p>',
        }
        catalogue = '<h5>Quasi-Judicial Projects</h5>' + ''.join(
            f'<h5>{group}</h5>{groups.get(group, "")}' for group in sorted(GROUPS)
        )
        cases = read_cases(catalogue)
        self.assertEqual(cases['AX26-2'], ('Tributary Master Plan - Phase XV', 'Annexations', INDEX))
        self.assertEqual(cases['SUB26-2'][2], INDEX + 'sub26-2/')
        self.assertEqual(cases['CUP25-1-B'][2], INDEX + 'cup25-1-b/')
        for invalid in (
            catalogue.replace(subdivision, ''),
            catalogue.replace('North Highland', 'Other'),
            catalogue.replace('sub26-2', 'sub26-3', 1),
            catalogue.replace('AX26-2', 'AX26-5'),
            catalogue.replace(annexation, annexation * 2),
            catalogue.replace('/projects/sub26-2', 'https://example.org/projects/sub26-2', 1),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                read_cases(invalid)

    def test_index_checks_case_links_and_excludes_county_references(self):
        rows = """<p><strong>SUB22-1</strong> <a href="/projects/sub221">Flats at Teton Peaks</a><br>
        <strong>SUB24-8</strong> <a href="/projects/sub24-8">Quiet Side Park</a> (Teton County)</p>"""
        catalogue = '<h5>Quasi-Judicial Projects</h5>' + ''.join(
            f'<h5>{group}</h5>' + (rows if group == 'Subdivisions' else '<p>-</p>')
            for group in sorted(GROUPS)
        ) + '<h4>City-Initiated Planning &amp; Zoning Projects</h4>'
        self.assertEqual(read_cases(catalogue),
                         {'SUB22-1': ('Flats at Teton Peaks', 'Subdivisions', INDEX + 'sub221/')})
        with self.assertRaisesRegex(ValueError, 'conflicting official identity'):
            read_cases(catalogue.replace('href="/projects/sub221"', 'href="https://example.org/projects/sub221"'))

    def test_explicit_hearing_date_stays_separate_from_issuance(self):
        document = ('<h2>AX25-1 Annexation and Zone Map Amendment</h2>'
                    '<p><strong>Current Status:</strong> The Commission held a public hearing on December 9, 2026, '
                    'and recommended denial.</p>')
        title, official_day = read_status(document, CONTROL, TODAY)
        self.assertIn('recommended denial', title)
        self.assertEqual(official_day, date(2026, 12, 9))
        with self.assertRaisesRegex(ValueError, 'unexpected identity'):
            read_status(document, 'AX26-1', TODAY)


def hosted():
    from idaho_permits import pipeline

    collector = DriggsPlanningCollector()
    first, second = collector.collect(TODAY), collector.collect(TODAY)
    assert first == second
    cases = {row['permit_id']: row for row in first.progress}
    assert len(cases) == len(first.progress) == 29 and first.progress_complete and not first.permits
    assert cases['AX26-2']['source_url'] == INDEX
    assert cases['SUB26-2']['source_url'] == INDEX + 'sub26-2/'
    assert cases['CUP25-1-B']['source_url'] == INDEX + 'cup25-1-b/'
    assert {'DR26-4', 'DR26-5'} <= cases.keys()
    assert first.progress_latest_record_date == '2026-12-09' and first.progress_coverage_end is None
    assert 'recommending denial' in cases[CONTROL]['source_status']
    assert 'City Council' in cases[CONTROL]['source_status']
    assert cases[CONTROL]['source_url'] == INDEX + 'ax25-1/'
    assert 'SUB24-8' not in cases

    frozen = SimpleNamespace(name=collector.name, landing_url=INDEX, progress_only=True, progress_kind='planning',
                             collect=Mock(side_effect=[first, second, OSError('Official planning source unavailable')]))
    with TemporaryDirectory() as directory, patch.object(pipeline, 'COLLECTORS', [frozen]):
        destination = Path(directory)
        for _ in range(2):
            source = pipeline.run(destination)['sources'][0]
            assert source['status'] == 'ok', source['note']
        data = destination / 'public' / 'data'
        progress = (data / 'permit-progress.json').read_bytes()
        published = {row['permit_id']: row for row in json.loads((data / 'planning.json').read_bytes())['planning']}
        with (data / 'planning.csv').open(encoding='utf-8', newline='') as stream:
            exported = {row['permit_id']: row for row in csv.DictReader(stream)}
        assert published.keys() == exported.keys() == cases.keys()
        assert published[CONTROL]['source_status'] == exported[CONTROL]['source_status']
        assert all(row['issue_date'] is None and row['issued_flag'] is None for row in published.values())
        assert pipeline.run(destination)['sources'][0]['status'] == 'error'
        assert (data / 'permit-progress.json').read_bytes() == progress
        for feed in (destination / 'public' / 'feeds').glob('*.xml'):
            assert not ElementTree.parse(feed).findall('./channel/item/guid')
    print(f'Driggs: {len(cases)} official case IDs, selected source status, preserved failure state and no RSS issue entries')


if __name__ == '__main__' and sys.argv[1:] == ['--official']:
    hosted()
