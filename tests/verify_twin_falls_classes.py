"""PR only: verify two City PDFs, then replay in a temporary copy of production history."""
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
from idaho_permits.collectors.city_issued_roles import TWIN_FALLS_MONTHLY
from idaho_permits.collectors.twin_falls_city import TwinFallsCityPermitCollector
from verify_city_issued_roles import reconcile
from verify_moscow_reports import feeds, permits, ROOT


PREFIX = 'ID:TWIN FALLS:'
IBEX = 'Elevated Homes LLC'
DIGEST = {'3492': '48c31eb155f1c40ea491c3bab3e7a1140de76d2d1618280b9b17922b8bee480b',
          '3493': '4f7abda711cf3c12de2891f90f8e10af43b14e429773c24b9289ed1e5034ecb6'}
FOURPLEX = [('25-2080', 185), ('25-2178', 182), ('25-2180', 174), ('25-2181', 173), ('25-2182', 167),
            ('25-2183', 166), ('25-2184', 161), ('25-2185', 158), ('25-2186', 150), ('25-2179', 179)]
TOWNHOMES = ['26-1552', '26-1890', '26-1891', '26-1892', '26-1893']
EXPECTED = {
    **{n: ('09-09', 1 + i//5, f'{site} Ibex Loop', 4, IBEX) for i, (n, site) in enumerate(FOURPLEX)},
    **{n: ('09-17' if i == 1 else '09-22', 5, f'730 3rd Ave W #{i}', None, 'Grace Construction')
       for i, n in enumerate(TOWNHOMES, 1)},
    '26-1393': ('09-08', 4, '3043 & 3045 4th Ave E', 2, 'TENSCO INC'),
    '26-2360': ('09-09', 4, '155 & 157 Ibex Loop', 2, IBEX),
    '26-2945': ('10-30', 7, '145 & 143 Ibex Loop', 2, IBEX),
    '26-2947': ('10-30', 7, '139 & 137 Ibex Loop', 2, IBEX),
}
NEW = {PREFIX + n for n in EXPECTED}


def controls(result):
    assert result.note.startswith('81 issued permits checked across 2 monthly reports; 49 accepted')
    assert result.latest_issued_date == '2026-10-30' and result.report_period_end == '2026-10-31'
    records = {p.permit_number: p for p in result.permits}
    assert len(records) == 49 and not records.keys() & {'26-2455', '26-2785'}
    assert Counter(p.permit_type for p in records.values()) == {
        'New single-family building': 30, 'New fourplex': 10, 'New duplex': 4, 'New townhome': 5}
    for n, (day, page, site, units, contractor) in EXPECTED.items():
        p = records[n]
        report = '3492' if day.startswith('09') else '3493'
        assert p.source_url == f'https://www.tfid.org/Archive/ViewFile/Item/{report}#page={page}'
        assert p.raw['source_pdf_sha256'] == DIGEST[report] and p.raw['application_date'] <= p.issued_date
        assert (p.issued_date, p.address, p.units, p.contractor) == ('2026-' + day, site, units, contractor), n
        assert p.status == 'Issued' and p.owner is None and p.raw['contractor_role'] == 'City-reported contractor'
    return {p.key: p for p in records.values()}


def verify_exports(folder, rows):
    for stem in ('permit-progress', 'scout-twin-falls'):
        packet = json.loads((folder / (stem + '.json')).read_bytes())
        expected = NEW
        if stem.startswith('scout'):
            expected = {k for k in NEW if packet['issue_date_start'] <= rows[k]['issue_date'] <= packet['issue_date_end']}
        by_key = permits(folder / (stem + '.json'))
        assert NEW & by_key.keys() == expected
        with (folder / (stem + '.csv')).open(encoding='utf-8-sig', newline='') as f:
            actual = [r for r in csv.DictReader(f) if r['key'] in NEW]
        assert len(actual) == len(expected) and {r['key'] for r in actual} == expected
        for item in actual:
            row = rows[item['key']]
            assert json.loads(item['named_parties']) == row['named_parties'] == by_key[item['key']]['named_parties']
            for key in ('issue_date', 'building_subtype', 'address', 'source_url', 'units'):
                assert item[key] == str(row.get(key) or '') and row.get(key) == by_key[item['key']].get(key)
    source_rows = json.loads((folder/'sources.json').read_bytes())['source_health']
    monthly, = [r for r in source_rows if r['issuer'] == 'Twin Falls' and r['source_url'] == TwinFallsCityPermitCollector.landing_url]
    assert monthly['source_name'] == TWIN_FALLS_MONTHLY and monthly['latest_qualifying_issued_permit_date'] == '2026-10-30'


def verify():
    collector = TwinFallsCityPermitCollector()
    result = reconcile(collector, 2, 49)
    observed = controls(result)
    saved = permits(ROOT/'data/permits.json')
    base = permits(ROOT/'data/permit-progress.json')
    retained = {k for k, p in saved.items() if p['source_name'] == collector.source_name}
    assert len(retained) == 30 and observed.keys() == retained | NEW and not NEW.intersection(saved.keys() | base.keys())
    for k in retained:
        for field in ('issued_date', 'contractor', 'address', 'source_url', 'valuation', 'units'):
            assert getattr(observed[k], field) == saved[k][field], (field, k)
    with TemporaryDirectory() as temp, patch.object(pipeline, 'COLLECTORS', [collector]):
        root = Path(temp)
        store, public = root/'data', root/'public/data'
        store.mkdir()
        for name in ('permit-progress.json', 'permits.json', 'rss-publications.json'):
            copy2(ROOT/'data'/name, store/name)
        copytree(ROOT/'public/feeds', root/'public/feeds')
        before = feeds(root)
        assert len(before) == 6
        for attempt in range(2):
            with patch.object(collector, 'collect', return_value=deepcopy(result)):
                status, = pipeline.run(root)['sources']
                assert status['status'] == 'ok' and not status.get('progress_error'), status
            rows = permits(public/'permit-progress.json')
            ledger = permits(store/'permits.json')
            assert ledger.keys() == saved.keys() | NEW and rows.keys() == base.keys() | NEW
            for k, old in base.items():
                assert (old['changes'], old['first_observed_at']) == (rows[k]['changes'], rows[k]['first_observed_at'])
                if old['issuer'] == 'Twin Falls':
                    for field in ('source_url', 'issue_date', 'named_parties', 'source_evidence'):
                        assert old.get(field) == rows[k].get(field), (k, field)
            for k in NEW:
                r, p = rows[k], observed[k]
                assert r['issue_date'] == p.issued_date and r['issued_flag'] is True and not r['changes']
                assert r['building_subtype'] == ('townhome' if p.permit_number in TOWNHOMES else 'multifamily')
                assert r['work_scope'] == 'new_construction' and not r['evidence_conflicts']
                assert r['named_parties'] == [dict(name=p.contractor, role='contractor',
                                                    source_role='Contractor', source_url=p.source_url)]
                assert r.get('units') == p.units and ledger[k]['classification'] == 'MULTIFAMILY'
                assert ledger[k]['qualifies'] is True and ledger[k]['source_url'] == r['source_url'] == p.source_url
            verify_exports(public, rows)
            rss = feeds(root)
            for name, items in rss.items():
                old, new = dict(before[name]), dict(items)
                assert len(new) == len(items) and new.keys() - old.keys() <= NEW
                assert all(old[k] == new[k] for k in old.keys() & new.keys())
                assert not old.keys() - new.keys() or (len(items) == 200 and new.keys() - old.keys())
                if name in ('single-family.xml', 'commercial.xml'):
                    assert items == before[name]
            if attempt:
                assert rss == replay and prior == {k: rows[k]['first_observed_at'] for k in NEW}
            replay = rss
            prior = {k: rows[k]['first_observed_at'] for k in NEW}
        with patch.object(collector, 'collect', side_effect=ValueError('incomplete official control')):
            status, = pipeline.run(root)['sources']
            assert status['status'] == 'error'
        assert permits(store/'permit-progress.json') == rows and permits(store/'permits.json') == ledger
        assert feeds(root) == replay
        print('19 historical City additions. RSS membership', {f: len(set(dict(v)) & NEW) for f, v in replay.items()})


if __name__ == '__main__':
    verify()
