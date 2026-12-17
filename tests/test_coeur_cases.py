"""CDA Assessor index controls. Use --official only in the isolated acceptance job."""

import csv
from datetime import date, datetime, timezone
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from idaho_permits import pipeline
from idaho_permits.collectors import coeur_cases as cases


TODAY = date(2026, 12, 16)
NUMBER = '153387-B'
ADDRESS = '100 EXAMPLE ST'
DETAIL = f'''
<h2 class="art-postheader">Building Permit: {NUMBER} (Issued)</h2>
<div id="TabStrip-1"><div>
<div class="column_bold">Project:</div><div>SFD W/GARAGE</div>
<div class="column_bold">Address:</div><div>{ADDRESS}</div>
<div class="column_bold">Type:</div><div>Building</div>
<div class="column_bold">Valuation:</div><div>$100000.50</div>
<div class="column_bold">Status:</div><div>Issued</div>
<div class="column_bold">Approved Date:</div><div>10/2/2026</div>
<div class="column_bold">Issued Date:</div><div>10/9/2026</div>
<div class="column_bold">Closed Date:</div><div></div>
</div><div class="column_bold">Address:</div><div>MAILING ADDRESS</div></div>'''


def candidate(number=NUMBER, description='SFD W/GARAGE', row_id=10):
    return {'attributes': dict(permit_ref=number + ' ', permit_source='CDA ', id=row_id,
                               filing_date=1791590400000,
                               permit_desc=f'{ADDRESS}, {description}, Building, Single-Family')}


class TestCoeurCases(unittest.TestCase):
    def test_date_basis_partial_scope_and_replay(self):
        pages = [{'count': 2}, {'features': [candidate()]},
                 {'features': [candidate('153276-B', 'REMODEL SFD W/GARAGE', 11)]}, {'count': 2}]
        collector = cases.CoeurCaseCollector()
        detail = SimpleNamespace(content=DETAIL.encode())
        with patch.object(cases, 'PAGE_SIZE', 1), patch.object(cases, '_query', side_effect=pages*2) as query, \
                patch.object(cases, '_get', return_value=detail) as get:
            result = collector.collect(retained={}, reports={}, today=TODAY)
            self.assertEqual(query.call_args_list[2].kwargs['resultOffset'], 1)
            self.assertEqual(result.status, 'degraded')
            row, = result.progress
            self.assertEqual(row['issue_date'], '2026-10-09')
            self.assertEqual(row['source_evidence']['assessor_filing_date'], '2026-10-10')
            self.assertEqual((row['address'],row['valuation']), (ADDRESS,100000.5))
            replay = collector.collect(retained={f"ID:COEUR D'ALENE:{NUMBER}": row}, reports={}, today=TODAY)
            self.assertEqual(replay.progress, [])
            get.assert_called_once_with(cases.CASE + NUMBER)

    def test_incomplete_and_conflicting_results_fail_before_publication(self):
        for pages in ([{'count': 2}, {'features': [candidate()]}],
                      [{'count': 2}, {'features': [candidate(), candidate()]}],
                      [{'count': 1}, {'features': [candidate()]}, {'count': 2}]):
            with patch.object(cases, '_query', side_effect=pages), self.assertRaises(ValueError):
                cases._discover(date(2026, 8, 19), TODAY)
        for mismatch in (DETAIL.replace(NUMBER, '153388-B'), DETAIL.replace('Issued', 'Approved'),
                         DETAIL.replace('10/9/2026', 'invalid'), DETAIL.replace(ADDRESS, 'OTHER JOBSITE'),
                         DETAIL.replace('SFD W/GARAGE', 'REMODEL SFD W/GARAGE')):
            with patch.object(cases, '_get', return_value=SimpleNamespace(content=mismatch.encode())), \
                    self.assertRaises(ValueError):
                cases._case(NUMBER, ADDRESS, TODAY, TODAY, None)

    def test_verified_exclusions_do_not_block_newer_issued_cases(self):
        later = datetime(2026, 12, 17, tzinfo=timezone.utc)
        recent = candidate('154000-B', row_id=11)
        recent['attributes']['filing_date'] = int(later.timestamp()*1000)
        pages = [{'count': 2}, {'features': [candidate(), recent]}, {'count': 2}]
        valid = DETAIL.replace(NUMBER, '154000-B').replace('10/9/2026', '12/16/2026')
        closed = DETAIL.replace('(Issued)', '(Closed)').replace('>Issued<', '>Closed<')
        pending = DETAIL.replace('(Issued)', '(Processing)').replace('>Issued<', '>Processing<')
        for excluded in (closed, pending, DETAIL.replace('10/9/2026', '')):
            replies = [SimpleNamespace(content=page.encode()) for page in (excluded, valid)]
            with patch.object(cases, '_query', side_effect=pages) as query, \
                    patch.object(cases, '_get', side_effect=replies), patch.object(cases, 'sleep'):
                result = cases.CoeurCaseCollector().collect(retained={}, reports={}, today=later.date())
            self.assertIn("filing_date < DATE '2026-12-18'", query.call_args.args[0])
            self.assertEqual(result.progress_latest_record_date, '2026-12-17')
            self.assertEqual(result.latest_issued_date, '2026-12-16')
            self.assertIn('Held cases: 1', result.note)
            self.assertEqual([row['permit_id'] for row in result.progress], ['154000-B'])

    def test_held_cases_cannot_starve_the_next_page(self):
        observed = set()
        candidates = {number:(ADDRESS,TODAY) for number in ('154000-B','154001-B')}
        with patch.object(cases, 'MAX_CASES', 1), \
                patch.object(cases, '_discover', return_value=(candidates,2,TODAY)), \
                patch.object(cases, '_case', return_value=(None,'Closed')) as lookup:
            for day in (TODAY,date(2026,12,17)):
                result = cases.CoeurCaseCollector().collect(retained={}, reports={}, today=day)
                observed.add(lookup.call_args.args[0])
                self.assertFalse(result.progress_complete)
        self.assertEqual(observed, candidates.keys())

    def test_no_further_requests_after_access_error(self):
        for status in (302, 403, 429, 500):
            with patch.object(cases.requests, 'get', return_value=SimpleNamespace(status_code=status)) as get, \
                    self.assertRaisesRegex(RuntimeError, f'HTTP {status}'):
                cases.CoeurCaseCollector().collect(retained={}, reports={}, today=TODAY)
            get.assert_called_once()


def official():
    controls = {
        '152665-B': '2026-08-25', '153387-B': '2026-10-09',
        **{f'{number}-B': '2026-09-16' for number in range(153272, 153276)},
        **{f'{number}-B': '2026-09-21' for number in (153278, 153311)},
        **{f'{number}-B': '2026-09-25' for number in (153091, 153094, 153159, 153217)},
    }
    with TemporaryDirectory() as tmp, patch.object(pipeline, 'COLLECTORS', [cases.CoeurCaseCollector()]):
        root = Path(tmp)
        (root / 'data').mkdir()
        for name in ('permit-progress.json', 'permits.json', 'rss-publications.json'):
            shutil.copyfile(Path('data') / name, root / 'data' / name)
        ledger = root / 'data/permit-progress.json'

        def read():
            return {r['key']: r for r in json.loads(ledger.read_text(encoding='utf-8'))['permits']}

        before = read()
        status, = pipeline.run(root)['sources']
        print(status['status'], status['note'], flush=True)
        assert status['status'] == 'degraded' and status['progress_complete']
        rows = read()
        additions = {k: v for k, v in rows.items() if k not in before}
        assert {r['permit_id']: r['issue_date'] for r in additions.values()} == controls
        assert all(r['building_subtype'] == 'single_family' and r['work_scope'] == 'new_construction'
                   and r['source_url'] == cases.CASE + r['permit_id'] and r['issued_flag'] is True
                   and r['issuer'] == cases.ISSUER and not r['changes'] and r['named_parties']
                   and r['county'] == 'Kootenai' for r in additions.values())
        assert all(rows[k]['changes'] == row['changes'] and rows[k]['first_observed_at'] == row['first_observed_at']
                   for k,row in before.items())
        scout = json.loads((root / 'public/data/scout-coeur-d-alene.json').read_text(encoding='utf-8'))
        bounded = {number: day for number, day in controls.items()
                   if scout['issue_date_start'] <= day <= scout['issue_date_end']}
        assert {r['permit_id']:r['issue_date'] for r in scout['permits'] if r['permit_id'] in controls} == bounded
        for name, expected in [('permit-progress.csv', controls), ('scout-coeur-d-alene.csv', bounded)]:
            with (root / 'public/data' / name).open(encoding='utf-8-sig') as stream:
                exported = {r['permit_id']:r['issue_date'] for r in csv.DictReader(stream)
                            if r['permit_id'] in controls}
            assert exported == expected
        replay, = pipeline.run(root)['sources']
        assert replay['status'] == 'degraded' and replay['records_seen'] == 0 and read() == rows
        health = json.loads((root / 'public/data/sources.json').read_bytes())['source_health']
        case_health, = [item for item in health if item['source_name'] == cases.SOURCE]
        assert case_health['status'] == 'partial' and case_health['last_successful_refresh']
        assert case_health['latest_qualifying_issued_permit_date'] == '2026-10-09'
        assert case_health['latest_official_record_date'] >= '2026-11-30'
        with patch.object(cases, '_get', side_effect=RuntimeError('HTTP 500')):
            failure, = pipeline.run(root)['sources']
        assert failure['status'] == 'error' and read() == rows
        health = json.loads((root / 'public/data/sources.json').read_bytes())['source_health']
        failed, = [item for item in health if item['source_name'] == cases.SOURCE]
        assert failed['status'] == 'failed'
        for field in ('last_successful_refresh','latest_official_record_date','latest_qualifying_issued_permit_date'):
            assert failed[field] == case_health[field]
        print('Verified', len(additions), 'historical City issues. Repeated lookup and failed refresh preserved',
              len(rows), 'ledger records.')


if __name__ == '__main__':
    if sys.argv[1:] == ['--official']:
        official()
    else:
        unittest.main()
