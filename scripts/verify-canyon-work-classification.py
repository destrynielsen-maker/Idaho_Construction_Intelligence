"""Replay official Canyon control records without updating production data."""

import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

import requests

from idaho_permits.collectors.canyon_progress import LAYER_URL, progress_from_tracker_attributes
from idaho_permits.feeds import write_all_feeds
from idaho_permits.progress import PermitProgress
from idaho_permits.progress_exports import write_progress_exports
from idaho_permits.storage import load_permits


ROOT = Path(__file__).resolve().parents[1]
SOURCE = 'Canyon County DSD Building Permit Tracker'
BASE_URL = 'https://destrynielsen-maker.github.io/Idaho_Construction_Intelligence/'
RECENT = {
    'BP2026-0839': ('single_family', 'new_construction', 'issued', '2026-11-12', None),
    'BP2026-0879': ('single_family', 'unspecified', 'review_approved_no_issue', None, None),
}
RETAINED = {
    'BP2023-0982': ('single_family', 'new_construction', 'closed', '2023-12-28', '2024-10-30'),
    'BP2023-0980': ('single_family', 'addition', 'closed', '2023-12-27', '2024-11-22'),
    'BP2023-0981': ('unknown', 'unspecified', 'closed', '2023-12-18', '2025-08-22'),
}
FACTS = 'building_subtype', 'work_scope', 'stage', 'issue_date', 'closed_date'


def get_current():
    response = requests.get(LAYER_URL + '/query', timeout=45, params={
        'where': "BP_PermitNumber IN ('BP2026-0839','BP2026-0879')",
        'outFields': ('BP_PermitNumber,BP_ProjectInfo,BP_SubType,BP_Classficiation,BP_Status,'
                      'BP_Approval_Status,BP_ReceivedDate,BP_Building_Review_Result,BP_Building_Review_ResultDate,'
                      'PemitIssued,PermitIssuedDate,BP_DateClosed'),
        'returnGeometry': 'false',
        'f': 'json',
    })
    response.raise_for_status()
    result = response.json()
    assert not result.get('error') and not result.get('exceededTransferLimit'), result.get('error')
    features = [feature['attributes'] for feature in result['features']]
    assert sorted(row['BP_PermitNumber'] for row in features) == sorted(RECENT), features
    return sorted(features, key=lambda row: row['BP_PermitNumber'])


def indexed(url, key_field):
    with url.open(newline='', encoding='utf-8') as stream:
        return {row[key_field]: row for row in csv.DictReader(stream)}


def keyed(ledger, permit_id):
    return ledger.permits[f'ID:CANYON COUNTY:{permit_id}']


def rss_items(path):
    xml = ElementTree.parse(path)
    items = [(item.findtext('guid'), item.findtext('pubDate')) for item in xml.findall('./channel/item')]
    assert len(items) == len({guid for guid, _ in items}), path.name
    return items


def verify_rss(temporary, baseline, candidate, now):
    permits = load_permits(ROOT / 'data/permits.json').values()
    for name, progress in (('before', baseline), ('after', candidate)):
        dest = temporary / name
        shutil.copytree(ROOT / 'public/feeds', dest)
        publications = temporary / f'{name}-publications.json'
        shutil.copyfile(ROOT / 'data/rss-publications.json', publications)
        write_all_feeds(dest, permits, BASE_URL, progress=progress,
                        publication_path=publications, generated_at=now)
    for initial in sorted((temporary / 'before').glob('*.xml')):
        assert rss_items(initial) == rss_items(temporary / 'after' / initial.name), initial.name


def main():
    initial = get_current()
    assert get_current() == initial, 'Two narrow County reads returned different source observations'
    now = datetime.now(timezone.utc)
    rows = [progress_from_tracker_attributes(attrs, now.date()) for attrs in initial]
    canonical = ROOT / 'data/permit-progress.json'
    candidate = PermitProgress.load(canonical)
    baseline = {key: {field: value for field, value in row.items()
                      if field not in {'building_subtype', 'work_scope'}}
                for key, row in candidate.permits.items()}
    for permit_id in RETAINED:
        assert keyed(candidate, permit_id)['last_observed_at']
    candidate.observe(SOURCE, LAYER_URL, rows, now.isoformat(), complete=True)
    candidate.observe(SOURCE, LAYER_URL, rows, now.isoformat(), complete=True)
    assert set(candidate.permits) == set(baseline), 'Replay changed the set of permit and planning IDs'

    with TemporaryDirectory() as name:
        temporary = Path(name)
        public = temporary / 'public'
        data = public / 'data'
        data.mkdir(parents=True)
        (data / 'sources.json').write_text('{}', encoding='utf-8')
        archived = temporary / 'canonical.json'
        candidate.save(archived, data / 'permit-progress.json')
        restored = PermitProgress.load(archived)
        write_progress_exports(public, restored, [], {'sources': []}, now.isoformat())
        ledger_csv = indexed(data / 'permit-progress.csv', 'permit_id')
        json_rows = json.loads((data / 'permit-progress.json').read_text(encoding='utf-8'))['permits']
        json_by_key = {row['key']: row for row in json_rows}
        for permit_id, facts in (RECENT | RETAINED).items():
            row = keyed(restored, permit_id)
            actual = tuple(row.get(field) for field in FACTS)
            assert actual == facts, (permit_id, facts, actual)
            assert row['record_kind'] == 'building_permit' and row['inspection_status'] == 'unknown', permit_id
            assert row['changes'] == baseline[row['key']]['changes'], permit_id
            assert tuple(json_by_key[row['key']].get(field) for field in FACTS) == facts, permit_id
            assert tuple(ledger_csv[permit_id][field] for field in FACTS) == tuple(value or '' for value in facts)
            if permit_id in RETAINED:
                assert row['last_observed_at'] == baseline[row['key']]['last_observed_at'], permit_id
            print(permit_id, *facts)

        scout = {row['permit_id']: row for row in json.loads(
            (data / 'scout-canyon-county.json').read_text(encoding='utf-8'))['permits']}
        scout_csv = indexed(data / 'scout-canyon-county.csv', 'permit_id')
        assert 'BP2026-0879' not in scout and 'BP2026-0879' not in scout_csv
        for field in ('building_subtype', 'work_scope', 'issue_date'):
            assert scout['BP2026-0839'][field] == scout_csv['BP2026-0839'][field] == ledger_csv['BP2026-0839'][field]
        verify_rss(temporary, baseline, restored.permits, now.isoformat())
    print('Five controls reconcile across retained state, JSON, CSV and Scout. Six RSS sets and item dates match.')


if __name__ == '__main__':
    main()
