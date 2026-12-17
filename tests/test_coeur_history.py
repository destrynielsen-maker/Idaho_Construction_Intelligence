"""Recheck the historical City manifest without writing production state."""
from collections import Counter
from copy import deepcopy
import csv
from datetime import datetime
import json
from pathlib import Path
from shutil import copy2, copytree
import sys
from tempfile import TemporaryDirectory
from time import sleep
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup

from idaho_permits import pipeline
from idaho_permits.collectors.coeur_cases import CASE, ISSUER, _get
from idaho_permits.collectors.coeur_dalene import CoeurDAleneCollector
from idaho_permits.collectors.coeur_history import ARCHIVE, SOURCE, WITHHELD, verified_cases
from idaho_permits.storage import load_permits

ROOT = Path(__file__).resolve().parents[1]


def controls():
    archive = json.loads((ROOT / ARCHIVE).read_bytes())
    return archive, load_permits(ROOT / 'data/permits.json')


class ReviewedCityTests(unittest.TestCase):
    def test_identity_issue_date_scope_and_role(self):
        archive, reports = controls()
        rows = verified_cases(archive, reports)
        self.assertEqual(len(rows), 23)
        self.assertEqual({r['permit_id'] for r in rows.values() if not r['named_parties']}, WITHHELD)
        self.assertEqual(sum(bool(reports[k].qualifies) for k in rows), 9)
        for name, value in [('permit_id', '152686-EN1'), ('issue_date', '2026-08-01'), ('status', 'Approved'),
                            ('project', 'REMODEL SFD W/GARAGE'), ('contractor', 'HOMEOWNER'),
                            ('address', 'Unconfirmed'), ('valuation', '$0.00')]:
            changed = deepcopy(archive)
            changed['cases'][0][name] = value
            with self.assertRaises(ValueError):
                verified_cases(changed, reports)
        archive['cases'].append(archive['cases'][0])
        with self.assertRaises(ValueError):
            verified_cases(archive, reports)


def published_feeds(root):
    return {f.name: [(r.findtext('guid'), r.findtext('pubDate'), r.findtext('link'))
                     for r in ET.parse(f).findall('./channel/item')] for f in (root / 'public/feeds').glob('*.xml')}


def verify_projection(archive, cases):
    with TemporaryDirectory() as temp, patch.object(pipeline, 'COLLECTORS', []):
        root = Path(temp)
        (root / 'data').mkdir()
        for name in ('permit-progress.json', 'permits.json', 'rss-publications.json', Path(ARCHIVE).name):
            copy2(ROOT / 'data' / name, root / 'data' / name)
        copytree(ROOT / 'public/feeds', root / 'public/feeds')
        public = root / 'public/data'

        def ledger():
            return {r['key']: r for r in json.loads((root / 'data/permit-progress.json').read_bytes())['permits']}

        before, feeds = ledger(), published_feeds(root)
        reports = load_permits(root / 'data/permits.json')
        assert len(feeds) == 6 and not cases.keys() & before.keys()
        first, = pipeline.run(root)['sources']
        assert first['status'] == 'manual' and first['progress_retained_records'] == 23
        after = ledger()
        assert after.keys() == before.keys() | cases.keys()
        assert all(after[key]['changes'] == r['changes'] and after[key]['first_observed_at'] == r['first_observed_at']
                   for key, r in before.items())
        assert published_feeds(root) == feeds
        current = load_permits(root / 'data/permits.json')
        assert current.keys() == reports.keys()
        assert all(current[key] == reports[key] for key in cases)
        public_rows = json.loads((public / 'permit-progress.json').read_bytes())['permits']
        assert {r['key'] for r in public_rows} == after.keys()
        values = [r for r in public_rows if r['key'] in cases]
        assert Counter(r['building_subtype'] for r in values) == {
            'single_family': 13, 'townhome': 3, 'multifamily': 6, 'commercial': 1}
        with (public / 'permit-progress.csv').open(encoding='utf-8-sig', newline='') as stream:
            sheet = {r['key']: r for r in csv.DictReader(stream) if r['key'] in cases}
        assert len(values) == len(sheet) == 23
        for row in values:
            expected, exported = cases[row['key']], sheet[row['key']]
            assert row['issued_flag'] is True and row['stage'] == 'issued' and row['changes'] == []
            assert row['work_scope'] == 'new_construction' and row['county'] == 'Kootenai' and row['city'] == ISSUER
            assert row['named_parties'] == expected['named_parties'] == json.loads(exported['named_parties'])
            for field in ('permit_id', 'address', 'project_name', 'issue_date', 'source_url'):
                assert row[field] == expected[field] == exported[field]
            assert row['valuation'] == expected['valuation'] == float(exported['valuation'])
        scout = json.loads((public / 'scout-coeur-d-alene.json').read_bytes())
        bounded = {k for k, r in cases.items() if scout['issue_date_start'] <= r['issue_date'] <= scout['issue_date_end']}
        assert {r['key'] for r in scout['permits'] if r['key'] in cases} == bounded
        with (public / 'scout-coeur-d-alene.csv').open(encoding='utf-8-sig', newline='') as stream:
            assert {r['key'] for r in csv.DictReader(stream) if r['key'] in cases} == bounded
        assert {r['key'] for r in json.loads((public / 'planning.json').read_bytes())['planning']}.isdisjoint(cases)
        retained = (public / 'permit-progress.json').read_bytes()
        pipeline.run(root)
        collector = CoeurDAleneCollector()
        with patch.object(pipeline, 'COLLECTORS', [collector]), \
                patch.object(collector, 'collect', side_effect=RuntimeError('HTTP 500')):
            failed, review = pipeline.run(root)['sources']
            assert failed['status'] == 'error' and review == first
        assert (public / 'permit-progress.json').read_bytes() == retained
        assert published_feeds(root) == feeds
        health = json.loads((public / 'sources.json').read_bytes())['source_health']
        manual, = [r for r in health if r['source_name'] == SOURCE]
        assert manual['status'] == 'manual' and manual['last_attempt_at'] == archive['reviewed_at']
        assert manual['latest_official_record_date'] == '2026-09-25'
        print('Reviewed 23 issues and 21 named contractors. Replay, failed City report, exports and six feeds passed.')


def verify_city(case):
    number = case['permit_id']
    soup = BeautifulSoup(_get(CASE + number).content, 'html.parser')
    assert soup.select_one('h2.art-postheader').get_text(strip=True) == f'Building Permit: {number} (Issued)'
    panel = soup.select_one('#TabStrip-1')
    fields = {}
    for label in panel.find('div', recursive=False).select('.column_bold'):
        key = label.get_text(strip=True).rstrip(':')
        assert key not in fields
        fields[key] = label.find_next_sibling('div').get_text(strip=True)
    assert fields['Type'] == 'Building' and fields['Status'] == 'Issued' and not fields['Closed Date']
    assert datetime.strptime(fields['Issued Date'], '%m/%d/%Y').date().isoformat() == case['issue_date']
    for label, field in [('Address', 'address'), ('Project', 'project'), ('Valuation', 'valuation')]:
        assert fields[label] == case[field], (number, label)
    if case['contractor']:
        title, = [tag for tag in panel.select('.sub_title') if tag.get_text(strip=True) == 'Contractors']
        table = title.find_next_sibling('div').find('table')
        assert [e.get_text(strip=True) for e in table.select('th')][:2] == ['Work Type', 'Name']
        entries = [[cell.get_text(strip=True) for cell in row.select('td')][:2] for row in table.select('tr')]
        assert entries.count(['Contractor', case['contractor']]) == 1, number


if __name__ == '__main__' and sys.argv[1:] == ['--official']:
    manifest, prior = controls()
    verified = verified_cases(manifest, prior)
    verify_projection(manifest, verified)
    for position, case in enumerate(manifest['cases']):
        if position:
            sleep(1)
        verify_city(case)
    print('Confirmed all 23 exact City building cases and dates against signed-out permit pages.')
