"""Read-only hosted reconciliation for the Moscow monthly-report change."""
from collections import Counter
from copy import deepcopy
import csv
from datetime import date
import json
from pathlib import Path
from shutil import copy2, copytree
from tempfile import TemporaryDirectory
from unittest.mock import patch
import xml.etree.ElementTree as ET

from idaho_permits import pipeline
from idaho_permits.collectors import monthly_reports
from idaho_permits.collectors.moscow import MoscowPermitCollector


ROOT = Path(__file__).resolve().parents[1]


def permits(path):
    data = json.loads(path.read_bytes())['permits']
    rows = {r['key']: r for r in data}
    assert len(rows) == len(data)
    return rows


def feeds(root):
    return {p.name: [(i.findtext('guid'), i.findtext('pubDate')) for i in ET.parse(p).findall('./channel/item')]
            for p in (root / 'public/feeds').glob('*.xml')}


def verify():
    collected = {}
    collector = MoscowPermitCollector()
    download = monthly_reports._get

    def capture(url, **options):
        collected[url] = download(url, **options)
        return collected[url]

    with patch.object(monthly_reports, '_get', side_effect=capture):
        current = collector.collect(date(2026, 12, 17))
    assert len(collected) == 4 and current.note.startswith('60 issued permits checked across 3 monthly reports')
    with patch.object(monthly_reports, '_get', side_effect=lambda url, **kw: collected[url]), \
            patch.object(monthly_reports, 'sleep'):
        assert current == collector.collect(date(2026, 12, 17))
    saved = permits(ROOT / 'data/permits.json')
    previous = {k: r for k, r in saved.items() if r['jurisdiction'] == 'Moscow'}
    assert {p.key for p in current.permits} == previous.keys() and len(current.permits) == 24
    for p in current.permits:
        old = previous[p.key]
        for field in ('address', 'contractor', 'units', 'valuation', 'issued_date', 'source_url'):
            assert getattr(p, field) == old[field], (p.key, field)
    with TemporaryDirectory() as tmp, patch.object(pipeline, 'COLLECTORS', [collector]):
        root = Path(tmp)
        (root / 'data').mkdir()
        for f in ('permit-progress.json', 'permits.json', 'rss-publications.json'):
            copy2(ROOT / 'data' / f, root / 'data' / f)
        copytree(ROOT / 'public/feeds', root / 'public/feeds')
        baseline = permits(root / 'data/permit-progress.json')
        rss = feeds(root)
        assert len(rss) == 6
        public = root / 'public/data'
        for _ in range(2):
            with patch.object(collector, 'collect', return_value=deepcopy(current)):
                status, = pipeline.run(root)['sources']
                assert status['status'] == 'ok', status.get('note')
            actual = permits(public / 'permit-progress.json')
            assert actual.keys() == baseline.keys() and permits(root / 'data/permits.json').keys() == saved.keys()
            assert all(actual[k]['changes'] == old['changes'] and
                       actual[k]['first_observed_at'] == old['first_observed_at'] for k, old in baseline.items())
            scoped = [actual[k] for k in previous]
            assert Counter(r['building_subtype'] for r in scoped) == {'single_family': 20, 'commercial': 4}
            assert sum(bool(r['named_parties']) for r in scoped) == 18
            for row in scoped:
                old = previous[row['key']]
                assert row['work_scope'] == 'new_construction' and row['issue_date'] == old['issued_date']
                assert row['stage'] == 'issued' and row['issued_flag'] is True
                assert len(row['source_evidence']['pdf_sha256']) == 64
                assert len(row['named_parties']) == int(bool(old['contractor']))
                for party in row['named_parties']:
                    assert (party['name'], party['role'], party['source_role']) == (old['contractor'], 'contractor', 'Contractor')
                    assert party['source_url'].startswith(old['source_url']+'#page=')
            for name in ('permit-progress', 'scout-moscow'):
                rows = permits(public / (name+'.json'))
                with (public / (name+'.csv')).open(encoding='utf-8-sig', newline='') as f:
                    csv_rows = [r for r in csv.DictReader(f) if r['key'] in previous]
                assert len(csv_rows) == len(previous.keys() & rows.keys()) > 0
                for exported in csv_rows:
                    r = rows[exported['key']]
                    assert r['named_parties'] == actual[r['key']]['named_parties'] == json.loads(exported['named_parties'])
                    for field in ('issue_date', 'building_subtype', 'work_scope'):
                        assert r[field] == actual[r['key']][field] == exported[field]
            assert feeds(root) == rss

        stable = permits(root / 'data/permit-progress.json')
        conflict = deepcopy(current)
        conflict.permits[0].issued_date = '2026-01-01'
        for settings in (dict(side_effect=TimeoutError('read timeout')), dict(return_value=conflict)):
            with patch.object(collector, 'collect', **settings):
                failure, = pipeline.run(root)['sources']
                assert failure['status'] == 'error'
            assert permits(root / 'data/permit-progress.json') == stable and feeds(root) == rss
        print('60 official rows. 24 retained issues. 18 contractor roles. JSON, CSV, readers, replay, six feeds, timeout and conflict passed.')


if __name__ == '__main__':
    verify()
