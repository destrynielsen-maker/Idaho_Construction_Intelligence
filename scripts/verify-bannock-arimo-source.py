import csv
from datetime import date
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree import ElementTree

from idaho_permits import pipeline
from idaho_permits.collectors.bannock import BannockCountyPermitCollector
from idaho_permits.storage import load_permits


SOURCE_DATE = date(2026, 10, 31)
PUBLISHED_IDS = {'ID:BANNOCK COUNTY:A-26-1': '2026-09-10', 'ID:BANNOCK COUNTY:A-26-2': '2026-10-06'}
CHECKOUT = Path(__file__).resolve().parents[1]


def keyed(path):
    return {row['key']: row for row in json.loads(path.read_text(encoding='utf-8'))['permits']}


def rss_feeds(folder):
    return {
        file.name: {
            item.findtext('guid'): (item.findtext('pubDate'), item.findtext('link'))
            for item in ElementTree.parse(file).findall('./channel/item')
        }
        for file in folder.glob('*.xml')
    }


def main():
    collector = BannockCountyPermitCollector()
    first = collector.collect(SOURCE_DATE)
    second = collector.collect(SOURCE_DATE)
    assert first == second
    assert len(first.permits) == 12 and first.note.startswith('36 issued permits checked')
    assert (first.progress_coverage_start, first.progress_coverage_end, first.latest_issued_date) == (
        '2026-10-01', '2026-10-31', '2026-10-29')
    arimo = {permit.key: permit for permit in first.permits if permit.city == 'Arimo'}
    assert {key: permit.issued_date for key, permit in arimo.items()} == PUBLISHED_IDS
    assert all(permit.county == 'Bannock' and permit.source_url.endswith('#page=1') for permit in arimo.values())

    with TemporaryDirectory() as temporary, patch.object(pipeline, 'COLLECTORS', [collector]), \
            patch.object(collector, 'collect', side_effect=[first, second, OSError('offline')]):
        root = Path(temporary)
        copytree(CHECKOUT / 'data', root / 'data')
        copytree(CHECKOUT / 'public' / 'feeds', root / 'public' / 'feeds')
        store = root / 'data' / 'permits.json'
        public = root / 'public' / 'data'
        old_permits = load_permits(store)
        old_rss = rss_feeds(root / 'public' / 'feeds')
        run = pipeline.run(root)
        assert run['sources'][0]['status'] == 'ok'
        current = load_permits(store)
        assert current.keys() - old_permits.keys() == PUBLISHED_IDS.keys()
        assert all(current[key].issued_date == prior.issued_date and current[key].first_seen_at == prior.first_seen_at
                   for key, prior in old_permits.items())
        opportunities = keyed(public / 'permits.json')
        progress = keyed(public / 'permit-progress.json')
        with (public / 'permit-progress.csv').open(newline='', encoding='utf-8') as stream:
            exported = {row['key']: row for row in csv.DictReader(stream)}
        for key, issue_date in PUBLISHED_IDS.items():
            assert opportunities[key]['city'] == 'Arimo'
            assert progress[key]['issue_date'] == exported[key]['issue_date'] == issue_date
            assert progress[key]['issuer'] == exported[key]['issuer'] == 'Bannock County'
            assert not progress[key]['changes']
        for name, old in old_rss.items():
            new = rss_feeds(root / 'public' / 'feeds')[name]
            assert all(new[key] == old[key] for key in old.keys() & new.keys())
            assert new.keys() - old.keys() <= PUBLISHED_IDS.keys()
        repeated = pipeline.run(root)
        assert repeated['total_stored'] == run['total_stored']
        before_failure = (public / 'permit-progress.json').read_bytes()
        failed = pipeline.run(root)
        assert failed['sources'][0]['status'] == 'error'
        assert failed['total_stored'] == run['total_stored']
        assert (public / 'permit-progress.json').read_bytes() == before_failure
    print('Bannock: 36 source IDs, 12 detached permits, two County-issued Arimo controls, public export and retention checks')


if __name__ == '__main__':
    main()
