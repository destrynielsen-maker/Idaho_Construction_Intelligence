from datetime import date
import csv
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import unquote
from xml.etree import ElementTree

from idaho_permits import pipeline
from idaho_permits.collectors.garden_city import GardenCityPermitCollector
from idaho_permits.storage import load_permits


REPORT_DATE = date(2026, 11, 30)
NUMBER_SET = {'BLDFY2026-0148'} | {f'BLDFY2027-{i:04d}' for i in range(9, 17)}
DATE = '2026-11-24'
CHECKOUT = Path(__file__).resolve().parents[1]


def rss_records(path):
    return {item.findtext('guid'): (item.findtext('pubDate'), item.findtext('link'))
            for item in ElementTree.parse(path).findall('./channel/item')}


def main():
    collector = GardenCityPermitCollector()
    first = collector.collect(REPORT_DATE)
    second = collector.collect(REPORT_DATE)
    assert first == second
    assert len(first.permits) == 11 and first.note.startswith('35 issued permits checked')
    assert (first.progress_coverage_start, first.progress_coverage_end, first.latest_issued_date) == (
        '2026-11-01', '2026-11-30', DATE)
    november = {permit.permit_number: permit for permit in first.permits if permit.issued_date == DATE}
    assert november.keys() == NUMBER_SET and all(unquote(permit.source_url).endswith('November 2026-1.csv')
                                                and permit.contractor is None for permit in november.values())

    with TemporaryDirectory() as temporary, patch.object(pipeline, 'COLLECTORS', [collector]), \
            patch.object(collector, 'collect', side_effect=[first, second, OSError('offline')]):
        root = Path(temporary)
        copytree(CHECKOUT / 'data', root / 'data')
        copytree(CHECKOUT / 'public' / 'feeds', root / 'public' / 'feeds')
        store = root / 'data' / 'permits.json'
        old = load_permits(store)
        run = pipeline.run(root)
        assert run['sources'][0]['status'] == 'ok'
        current = load_permits(store)
        assert current.keys() - old.keys() == {permit.key for permit in november.values()}
        assert all(current[key].issued_date == prior.issued_date for key, prior in old.items())

        new_keys = {permit.key for permit in november.values()}
        for previous in (CHECKOUT / 'public' / 'feeds').glob('*.xml'):
            old_rss = rss_records(previous)
            new_rss = rss_records(root / 'public' / 'feeds' / previous.name)
            assert new_rss.keys() - old_rss.keys() <= new_keys
            assert all(old_rss[key] == new_rss[key] for key in old_rss.keys() & new_rss.keys())

        public = root / 'public' / 'data'
        progress = {row['permit_id']: row for row in
                    json.loads((public / 'permit-progress.json').read_text(encoding='utf-8'))['permits']
                    if row['issuer'] == collector.name}
        with (public / 'permit-progress.csv').open(newline='', encoding='utf-8') as stream:
            exported = {row['permit_id']: row for row in csv.DictReader(stream) if row['issuer'] == collector.name}
        for number in NUMBER_SET:
            assert progress[number]['issue_date'] == exported[number]['issue_date'] == DATE
            assert progress[number]['issued_flag'] and progress[number]['source_url'] == exported[number]['source_url']
            assert not progress[number]['changes']
        repeated = pipeline.run(root)
        assert repeated['total_stored'] == run['total_stored']
        retained = (public / 'permit-progress.json').read_bytes()
        failure = pipeline.run(root)
        assert failure['sources'][0]['status'] == 'error'
        assert failure['total_stored'] == run['total_stored']
        assert (public / 'permit-progress.json').read_bytes() == retained
    print('Garden City: 35 issued source rows, 11 accepted across two reports, nine official Nov. 24 new-home IDs')


if __name__ == '__main__':
    main()
