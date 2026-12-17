"""Read-only replay of the monthly City report release against checked-in production history."""
from collections import Counter
from copy import deepcopy
import csv
from datetime import date
import json
from pathlib import Path
from shutil import copy2, copytree
from tempfile import TemporaryDirectory
from unittest.mock import patch

from idaho_permits import pipeline
from idaho_permits.collectors import monthly_reports
from idaho_permits.collectors.hayden import HaydenPermitCollector
from idaho_permits.collectors.twin_falls_city import TwinFallsCityPermitCollector
from verify_moscow_reports import feeds, permits, ROOT


EXCLUDED = {'PB26-0348', 'PB26-0415', 'PB25-0475', '26-3003'}


def reconcile(collector, report_count, expected_count):
    snapshot = {}
    real_get = monthly_reports._get
    today = date(2026, 12, 17)

    def capture(url, **options):
        snapshot[url] = real_get(url, **options)
        return snapshot[url]

    with patch.object(monthly_reports, '_get', side_effect=capture):
        first = collector.collect(today)
    assert len(snapshot) == 1 + report_count and len(first.permits) == expected_count
    with patch.object(monthly_reports, '_get', side_effect=lambda url, **kw: snapshot[url]), \
            patch.object(monthly_reports, 'sleep'):
        assert first == collector.collect(today)
    print(first.source, first.note)
    return first


def verify():
    collectors = [HaydenPermitCollector(), TwinFallsCityPermitCollector()]
    results = [reconcile(collectors[0], 3, 37), reconcile(collectors[1], 2, 30)]
    saved = permits(ROOT / 'data/permits.json')
    keys = {p.key for result in results for p in result.permits}
    assert len(keys) == 67
    for result in results:
        for p in result.permits:
            old = saved[p.key]
            for field in ('issued_date', 'contractor', 'project_name', 'source_url', 'address', 'valuation'):
                assert getattr(p, field) == old[field], (field, p.key)
            assert p.raw['source_type'] == old['raw']['source_type']

    with TemporaryDirectory() as temp, patch.object(pipeline, 'COLLECTORS', collectors):
        root = Path(temp)
        (root/'data').mkdir()
        for name in ('permit-progress.json', 'permits.json', 'rss-publications.json'):
            copy2(ROOT/'data'/name, root/'data'/name)
        copytree(ROOT/'public/feeds', root/'public/feeds')
        base = permits(root/'data/permit-progress.json')
        rss = feeds(root)
        assert len(rss) == 6
        public = root/'public/data'
        for _ in range(2):
            with patch.object(collectors[0], 'collect', return_value=deepcopy(results[0])), \
                    patch.object(collectors[1], 'collect', return_value=deepcopy(results[1])):
                stats = pipeline.run(root)['sources']
            assert [x['status'] for x in stats] == ['ok', 'ok'], stats
            rows = permits(public/'permit-progress.json')
            assert rows.keys() == base.keys() and permits(root/'data/permits.json').keys() == saved.keys()
            for key, previous in base.items():
                assert rows[key]['changes'] == previous['changes']
                assert rows[key]['first_observed_at'] == previous['first_observed_at']
                if key not in keys and previous['issuer'] == 'Twin Falls':
                    assert rows[key]['named_parties'] == previous['named_parties']
            assert Counter(rows[k]['building_subtype'] for k in keys) == {
                'single_family': 42, 'commercial': 17, 'townhome': 8}
            assert {rows[k]['permit_id'] for k in keys if not rows[k]['named_parties']} == EXCLUDED
            for key in keys:
                record, old = rows[key], saved[key]
                assert record['issue_date'] == old['issued_date'] and record['work_scope'] == 'new_construction'
                assert record['stage'] == 'issued' and record['issued_flag'] is True
                assert len(record['source_evidence']['pdf_sha256']) == 64
                assert record['source_url'] == old['source_url']
                for party in record['named_parties']:
                    assert party == dict(role='contractor', name=old['contractor'], source_role='Contractor',
                                         source_url=old['source_url'])
            for reader in ('permit-progress', 'scout-hayden', 'scout-twin-falls'):
                data = permits(public/(reader+'.json'))
                with (public/(reader+'.csv')).open(encoding='utf-8-sig', newline='') as f:
                    exported = [r for r in csv.DictReader(f) if r['key'] in keys]
                assert len(exported) == len(keys & data.keys()) > 0
                for item in exported:
                    k = item['key']
                    assert rows[k]['named_parties'] == data[k]['named_parties'] == json.loads(item['named_parties'])
                    assert rows[k]['building_subtype'] == item['building_subtype'] == data[k]['building_subtype']
            assert feeds(root) == rss
        stable = permits(root/'data/permit-progress.json')
        with patch.object(collectors[0], 'collect', side_effect=TimeoutError('control')), \
                patch.object(collectors[1], 'collect', side_effect=ValueError('control')):
            stats = pipeline.run(root)['sources']
        assert [r['status'] for r in stats] == ['error', 'error']
        assert permits(root/'data/permit-progress.json') == stable and feeds(root) == rss
    print('Two City sources, five reports, 67 unchanged IDs, 63 contractor roles and four blanks. Replay and failure passed.')


if __name__ == '__main__':
    verify()
