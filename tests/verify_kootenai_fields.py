"""Post-import check for five opportunity corrections. All writes are disposable."""
import json
import os
from pathlib import Path
from shutil import copy2, copytree
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch

from idaho_permits import pipeline
from idaho_permits.collectors.kootenai_county import KootenaiCountyCollector
from idaho_permits.collectors.kootenai_weekly_review import (
    ARCHIVE, HELD, SOURCE, apply_weekly_review, verified_issues,
)
from idaho_permits.progress import PermitProgress
from idaho_permits.storage import load_permits
from verify_kootenai_weekly import checked_documents
from verify_moscow_reports import ROOT, feeds, permits
from verify_weekly_coordinates import verify_coordinates

PREFIX = 'ID:KOOTENAI COUNTY:'
REPAIRS = {PREFIX + 'RES26-' + n for n in ('0220', '0714', '0870', '1176', '1463')}
BLANK_SITE = PREFIX + 'RES26-1463'


def read(path):
    return json.loads(path.read_bytes())


def check_builders(public, shown):
    builders = read(public / 'builders.json')
    by_name = {r['contractor']: r for r in builders}
    assert len(builders) == len(by_name)
    assert by_name.keys() == {r['contractor'] for r in shown.values() if r['contractor']}
    for key in (PREFIX + 'RES26-0870', BLANK_SITE):
        firm = shown[key]['contractor']
        members = [r for r in shown.values() if r['contractor'] == firm]
        assert firm and by_name[firm]['count'] == len(members)
        assert by_name[firm]['score_total'] == sum(r['score'] for r in members)
        assert round(by_name[firm]['valuation_total'], 2) == round(sum(r['valuation'] or 0 for r in members), 2)


def replay(root, issues):
    (root / 'data').mkdir()
    public = root / 'public/data'
    public.mkdir(parents=True)
    for f in ('permit-progress.json', 'permits.json', 'rss-publications.json'):
        copy2(ROOT / 'data' / f, root / 'data' / f)
    copy2(ROOT / ARCHIVE, root / ARCHIVE)
    copy2(ROOT / 'public/data/builders.json', public)
    copytree(ROOT / 'public/feeds', root / 'public/feeds')
    before = permits(ROOT / 'data/permits.json')
    prior = permits(ROOT / 'public/data/permits.json')
    rss = feeds(ROOT)
    records = permits(ROOT / 'data/permit-progress.json')
    assert len(rss) == 6 and len(issues) == 88 and issues.keys() <= records.keys()
    assert sum(k.startswith(PREFIX) for k in records) == 169
    assert not any(PREFIX + n in records for n in HELD)
    for key, issue in issues.items():
        for field in ('issue_date', 'named_parties', 'source_url', 'source_status_url', 'address', 'valuation'):
            assert issue[field] == records[key][field], (key, field)
    assert sum(bool(records[k]['named_parties']) for k in issues) == 58
    baseline = None
    for attempt in range(3):
        collector = KootenaiCountyCollector()
        with patch.object(collector, 'collect', side_effect=TimeoutError('fixture')), \
                patch.object(pipeline, 'COLLECTORS', [collector] if attempt == 2 else []):
            outcome = pipeline.run(root)
        assert outcome['total_collected_this_run'] == 0
        status = outcome['sources'][-1]
        assert status['source'] == SOURCE and status['status'] == 'manual'
        assert status['progress_retained_records'] == 88 and not status['progress_complete']
        if attempt == 2:
            failure, manual = read(public / 'sources.json')['collector_status']
            assert failure['source'] == collector.name and failure['status'] == 'error'
            assert 'TimeoutError' in failure['note'] and manual == status
        for f in ('data/permit-progress.json', 'public/data/permit-progress.json', 'data/rss-publications.json'):
            assert read(root / f) == read(ROOT / f), f
        for name, field in [('planning', 'planning'), ('permit-events', 'events'),
                            ('scout-kootenai-county', 'permits'), ('scout-kootenai-county-issue-ids', 'rows')]:
            asset = name + '.json'
            rows = read(public / asset)[field]
            assert rows == read(ROOT / 'public/data' / asset)[field]
            if name.startswith('scout-'):
                for ext in ('.json', '.csv'):
                    assert not any(n in (public / (name + ext)).read_text(encoding='utf-8') for n in HELD)
        assert feeds(root) == rss
        for path in (root / 'public/feeds').glob('*.xml'):
            assert not any(n in path.read_text(encoding='utf-8') for n in HELD)
        history = permits(root / 'data/permits.json')
        shown = permits(public / 'permits.json')
        for original, updated in ((before, history), (prior, shown)):
            assert updated.keys() == original.keys()
            assert {k for k in updated if original[k] != updated[k]} == REPAIRS
            for key in REPAIRS:
                allowed = {'address', 'contractor', 'raw'}
                if key == BLANK_SITE:
                    allowed = {'address', 'valuation', 'score', 'owner', 'raw', 'project_name'}
                assert all(updated[key][k] == v for k, v in original[key].items() if k not in allowed)
        site = shown[BLANK_SITE]
        assert site['address'] == '' and site['owner'] is None and site['valuation'] == 580771.78
        assert before[BLANK_SITE]['score'] == 20 and site['score'] == 25
        assert before[BLANK_SITE]['address'] not in json.dumps(site, ensure_ascii=False)
        assert 'context' not in site['raw'] and '|' not in site['project_name']
        check_builders(public, shown)
        current = history, shown, read(public / 'builders.json')
        if baseline is None:
            baseline = current
            subprocess.run(['node', '--test', '--test-name-pattern=reviewed opportunities',
                            'tests/test_dashboard_records.cjs'], check=True, cwd=ROOT,
                           env={**os.environ, 'REVIEWED_COUNTY_DATA': str(public / 'permits.json')})
        else:
            assert current == baseline


def verify():
    archive = read(ROOT / ARCHIVE)
    saved = load_permits(ROOT / 'data/permits.json')
    issues = verified_issues(archive, saved)
    apply_weekly_review(ROOT, saved, PermitProgress(), archive['reviewed_at'])
    checked = set()
    for doc, pdf in checked_documents(archive):
        checked.update(verify_coordinates(doc, pdf, saved))
    assert {PREFIX + n for n in checked} == REPAIRS
    with TemporaryDirectory() as tmp:
        replay(Path(tmp), issues)
    print('11 PDFs, five repairs, 88 prior issues, 58 roles, eight exclusions, two replays, '
          'one timeout, dashboard, filtered export and six RSS feeds reconciled.')


if __name__ == '__main__':
    verify()
