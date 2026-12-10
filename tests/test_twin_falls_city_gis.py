import csv
from datetime import date, datetime
import json
from pathlib import Path
from shutil import copytree
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch
import xml.etree.ElementTree as ET

from idaho_permits.classify import classify_permit
from idaho_permits.collectors import twin_falls_city_gis as gis


CHECK_DAY = date(2026, 12, 10)
DETACHED = '26-3238'
CONTROL = {
    DETACHED: ('2026-11-25', '587 Moonbeam Way', 'SINGLE_FAMILY'),
    '26-2950': ('2026-11-30', '121 & 119 Ibex Loop', 'MULTIFAMILY'),
    '26-2963': ('2026-11-30', '101 Ibex Loop', 'MULTIFAMILY'),
    '26-2967': ('2026-12-02', '118 Ibex Loop', 'MULTIFAMILY'),
    '26-2214': ('2026-11-25', '1916 Floral Ave', 'COMMERCIAL'),
}


def sample(number=DETACHED, oid=54481, timestamp='2026-11-25T16:30:46+00:00', **attrs):
    return {'CaObjectId': oid, 'CaseNumber': number, 'IsIssued': 1, 'CaseStatus': 'ISSUED',
            'DateIssued': int(datetime.fromisoformat(timestamp).timestamp() * 1000),
            'Location': '587 Moonbeam Way', 'CaseTypeDesc': 'Residential Building Permit',
            'SubTypeDesc': 'Single-family Residential (detached)',
            'BusCaseDesc': 'Single Family Residential', 'CaseName': 'Single Family Dwelling',
            'ProjectDesc': None, **attrs}


def metadata(layer):
    return {'name': gis.LAYERS[layer], 'objectIdField': 'CaObjectId',
            'advancedQueryCapabilities': {'supportsPagination': True},
            'fields': [{'name': name, 'type': 'esriFieldTypeDate' if name == 'DateIssued' else 'other'}
                       for name in gis.FIELDS]}


class TwinFallsGISControls(TestCase):
    def test_exact_scope_and_local_issue_date(self):
        row = sample(timestamp='2026-12-01T00:09:00+00:00')
        endpoint = gis.MONTHLY_LAYER + '/query'
        other = sample(CaseTypeDesc='Mechanical Building Permit')
        detail = sample(CaseName='Foundation only')
        with patch.object(gis, '_json', side_effect=[
            metadata(gis.MONTHLY_LAYER), {'count': 1},
            {'features': [{'attributes': row}], 'exceededTransferLimit': False}, {'count': 1},
            metadata(gis.COMMERCIAL_LAYER), {'count': 0}, {'count': 0},
        ]):
            result = gis.TwinFallsCityGISCollector().collect(CHECK_DAY)
        permit, = result.permits
        self.assertEqual(permit.key, 'ID:TWIN FALLS:' + DETACHED)
        self.assertEqual(permit.issued_date, '2026-11-30')
        self.assertIn(DETACHED, permit.source_url)
        self.assertTrue(classify_permit(permit).qualifies)
        self.assertEqual(result.progress[0]['inspection_status'], 'unknown')
        self.assertIsNone(gis._verified_permit(other, CHECK_DAY, endpoint))
        self.assertIsNone(gis._verified_permit(detail, CHECK_DAY, endpoint))

    def test_incomplete_page_and_conflicting_views_fail(self):
        with patch.object(gis, '_json', side_effect=[
            metadata(gis.MONTHLY_LAYER), {'count': 1},
            {'features': [], 'exceededTransferLimit': False},
        ]), self.assertRaisesRegex(ValueError, 'incomplete page'):
            gis.TwinFallsCityGISCollector().collect(CHECK_DAY)

        original = sample()
        conflict = sample(timestamp='2026-11-26T16:30:46+00:00')
        with patch.object(gis, '_read_layer', side_effect=[
            {DETACHED: (original, date(2026, 11, 25), gis.MONTHLY_LAYER)},
            {DETACHED: (conflict, date(2026, 11, 26), gis.COMMERCIAL_LAYER)},
        ]), self.assertRaisesRegex(ValueError, 'conflicting issuance'):
            gis.TwinFallsCityGISCollector().collect(CHECK_DAY)


def verify_official():
    collector = gis.TwinFallsCityGISCollector()
    first = collector.collect(CHECK_DAY)
    second = collector.collect(CHECK_DAY)
    actual = {p.permit_number: (p.issued_date, p.address, classify_permit(p).classification) for p in first.permits}
    assert len(first.permits) >= 25 and len(first.permits) == len(actual)
    assert actual == {
        p.permit_number: (p.issued_date, p.address, classify_permit(p).classification) for p in second.permits
    }
    assert CONTROL.items() <= actual.items(), actual
    assert '26-2743' not in actual and '26-2638' not in actual
    assert first.report_period_end == '2026-11-30'
    for permit in first.permits:
        if permit.permit_number in {DETACHED, '26-2967'}:
            linked = json.loads(gis._get(permit.source_url))['features']
            assert [row['attributes']['CaseNumber'] for row in linked] == [permit.permit_number]
    print(first.note, sorted(CONTROL.items()), flush=True)
    return collector, first


def replay_official_publication(collector, result):
    from idaho_permits import pipeline
    from idaho_permits.storage import load_permits

    repo = Path(__file__).resolve().parents[1]
    with TemporaryDirectory() as scratch:
        dest = Path(scratch)
        copytree(repo / 'data', dest / 'data')
        copytree(repo / 'public' / 'data', dest / 'public' / 'data')
        copytree(repo / 'public' / 'feeds', dest / 'public' / 'feeds')
        public = dest / 'public'
        ledger = dest / 'data' / 'permit-progress.json'
        db = dest / 'data' / 'permits.json'
        publications = dest / 'data' / 'rss-publications.json'
        original_permits = load_permits(db)
        original_ids = set(original_permits)
        history = json.loads(publications.read_text(encoding='utf-8'))

        def progress():
            return {row['key']: row for row in json.loads(ledger.read_text(encoding='utf-8'))['permits']}

        original_progress = progress()
        with patch.object(pipeline, 'COLLECTORS', [collector]), patch.object(collector, 'collect', return_value=result):
            assert pipeline.run(dest)['sources'][0]['status'] == 'ok'
            first_rows = progress()
            assert pipeline.run(dest)['sources'][0]['status'] == 'ok'
        checked = progress()
        permits = load_permits(db)
        assert original_ids <= permits.keys()
        assert all(permits[key].first_seen_at == original_permits[key].first_seen_at for key in original_ids)
        assert original_progress.keys() <= checked.keys()
        assert checked.keys() == first_rows.keys() and all(
            checked[key]['changes'] == first_rows[key]['changes'] for key in first_rows
        )
        public_permits = {record['key']: record for record in
                          json.loads((public / 'data' / 'permits.json').read_text(encoding='utf-8'))['permits']}
        with (public / 'data' / 'permit-progress.csv').open(encoding='utf-8', newline='') as handle:
            csv_permits = {row['permit_id']: row['issue_date'] for row in csv.DictReader(handle)
                           if row['issuer'] == gis.ISSUER}
        rss = {item.findtext('guid') for item in
               ET.parse(public / 'feeds' / 'verified-issued.xml').findall('./channel/item')}
        for number, (issue_date, _, _) in CONTROL.items():
            key = f'ID:TWIN FALLS:{number}'
            assert public_permits[key]['issued_date'] == checked[key]['issue_date'] == csv_permits[number] == issue_date
        assert 'ID:TWIN FALLS:26-2967' in rss
        new_history = json.loads(publications.read_text(encoding='utf-8'))
        for filename, entries in history.items():
            assert entries.items() <= new_history[filename].items(), filename
        with patch.object(pipeline, 'COLLECTORS', [collector]), patch.object(collector, 'collect', side_effect=OSError):
            assert pipeline.run(dest)['sources'][0]['status'] == 'error'
        assert load_permits(db) == permits and progress() == checked
        print(f'Retained {len(original_ids)} permit IDs and {len(original_progress)} progress IDs. '
              'Verified repeatability, failure retention, public JSON/CSV and issued RSS parity.', flush=True)


if __name__ == '__main__':
    if sys.argv[1:] == ['--official']:
        replay_official_publication(*verify_official())
    else:
        main()
