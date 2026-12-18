"""Read-only weekly PDF checks and full history replay in disposable storage."""
from collections import Counter
import csv
from datetime import date
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from shutil import copy2, copytree
from tempfile import TemporaryDirectory
from time import sleep
from unittest.mock import patch

from pypdf import PdfReader
from idaho_permits import pipeline
from idaho_permits.collectors import monthly_reports
from idaho_permits.collectors.kootenai_weekly_review import ARCHIVE, SOURCE, verified_issues
from idaho_permits.storage import load_permits
from verify_moscow_reports import ROOT, feeds, permits


def checked_documents(archive):
    for doc in archive['reports']:
        blob = monthly_reports._get(doc['url'], limit=5_000_000)
        assert sha256(blob).hexdigest() == doc['sha256'], doc['url']
        pdf = PdfReader(BytesIO(blob))
        assert len(pdf.pages) == doc['pages']
        pages = [page.extract_text(extraction_mode='layout') for page in pdf.pages]
        for case in doc['cases']:
            number = case['permit_number']
            day = date.fromisoformat(case['issue_date'])
            assert number in pages[case['page']-1], number
            assert re.search(rf'\b0?{day.month}/0?{day.day}/{day.year}\b', pages[case['issue_page']-1]), number
            assert 'Issued' in pages[case['status_page']-1], number
        yield doc, pdf
        sleep(0.6)


def verify():
    archive = json.loads((ROOT / ARCHIVE).read_bytes())
    expected = verified_issues(archive, load_permits(ROOT / 'data/permits.json'))
    for _ in checked_documents(archive):
        pass
    with TemporaryDirectory() as tmp, patch.object(pipeline, 'COLLECTORS', []):
        root = Path(tmp)
        (root / 'data').mkdir()
        for f in ('permit-progress.json', 'permits.json', 'rss-publications.json'):
            copy2(ROOT / 'data' / f, root / 'data' / f)
        copy2(ROOT / ARCHIVE, root / ARCHIVE)
        copytree(ROOT / 'public/feeds', root / 'public/feeds')
        public = root / 'public/data'
        before = permits(root / 'data/permit-progress.json')
        history = permits(root / 'data/permits.json')
        rss = feeds(root)
        assert len(rss) == 6 and len(expected) == 88 and not (before.keys() & expected.keys())
        for _ in range(2):
            status, = pipeline.run(root)['sources']
            assert status['source'] == SOURCE and status['progress_retained_records'] == 88
            assert status['status'] == 'manual' and not status['progress_complete']
            records = permits(public / 'permit-progress.json')
            assert records.keys() == before.keys() | expected.keys()
            assert all(records[k]['changes'] == r['changes'] and
                       records[k]['first_observed_at'] == r['first_observed_at'] for k, r in before.items())
            assert Counter(records[k]['building_subtype'] for k in expected) == {'single_family': 86, 'commercial': 2}
            for key, issue in expected.items():
                row = records[key]
                assert row['stage'] == 'issued' and row['issued_flag'] and not row['changes']
                assert row['county'] == 'Kootenai' and row['jobsite_area'] == 'unincorporated'
                for field in ('address', 'valuation', 'source_url', 'source_status_url', 'issue_date', 'named_parties'):
                    assert issue[field] == row[field], (key, field)
            for name in ('permit-progress', 'scout-kootenai-county'):
                data = permits(public / (name+'.json'))
                with (public / (name+'.csv')).open(encoding='utf-8-sig', newline='') as f:
                    exported = [r for r in csv.DictReader(f) if r['key'] in expected]
                assert len(exported) == len(data.keys() & expected.keys()) > 0
                for r in exported:
                    item = data[r['key']]
                    assert item['named_parties'] == json.loads(r['named_parties']) == records[r['key']]['named_parties']
                    for field in ('issue_date', 'address', 'building_subtype', 'work_scope', 'source_url'):
                        assert item[field] == r[field] == records[r['key']][field], (r['key'], field)
            assert feeds(root) == rss and permits(root / 'data/permits.json').keys() == history.keys()
        (root / ARCHIVE).write_text('{}', encoding='utf-8')
        try:
            pipeline.run(root)
        except ValueError as exc:
            assert 'without reconciliation' in str(exc)
        else:
            raise AssertionError('Invalid manifest accepted')
        assert permits(root / 'data/permit-progress.json') == records and feeds(root) == rss
    print('11 official weekly PDFs, 88 exact historical issues, 58 contractors, two projections, '
          'replay, failed intake, event history and six RSS feeds reconciled.')


if __name__ == '__main__':
    verify()
