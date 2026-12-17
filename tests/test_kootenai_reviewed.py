import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from idaho_permits.collectors.kootenai_reviewed import (
    ARCHIVE, ISSUER, NEW_DWELLING, PORTAL, SOURCE, apply_reviewed_kootenai,
)
from idaho_permits.permit_facts import enrich_building_fields
from idaho_permits.progress import PermitProgress
from idaho_permits.progress_exports import write_progress_exports
from idaho_permits.reporting import reporting_report


ROOT = Path(__file__).resolve().parents[1]
NOW = '2026-12-16T18:00:00+00:00'
COUNTY_REPORT = 'Kootenai County weekly building permit report'
COUNTY_REPORT_URL = 'https://kcgov.us/Archive/ViewFile/Item/3630'
CONTROL = 'ID:KOOTENAI COUNTY:RES26-1707'


class KootenaiReviewedTests(unittest.TestCase):
    def test_preserves_automated_record_and_writes_only_scoped_manual_evidence(self):
        archive = json.loads((ROOT / ARCHIVE).read_text(encoding='utf-8'))
        expected = {f"ID:KOOTENAI COUNTY:{row['permit_id']}": row
                    for report in archive['days'] for row in report['rows'] if row['permit_subtype'] == NEW_DWELLING}
        self.assertEqual(len(expected), 7)
        progress = PermitProgress()
        control = expected[CONTROL]
        progress.observe(COUNTY_REPORT, COUNTY_REPORT_URL, [
            dict(state='ID', issuer=ISSUER, permit_id=control['permit_id'], record_kind='building_permit',
                 stage='issued', source_status='Issued', issued_flag=True, issue_date=control['issue_date'],
                 address=control['address'], source_url=COUNTY_REPORT_URL),
        ], '2026-12-06T19:00:00+00:00', complete=True, coverage_start='2026-11-29', coverage_end='2026-12-05')
        prior = progress.permits[CONTROL].copy()
        source_key = ('ID', ISSUER.upper(), COUNTY_REPORT)
        prior_source = progress.sources[source_key].copy()
        self.assertIsNone(apply_reviewed_kootenai(ROOT, progress, '2026-12-14T19:00:00+00:00'))
        status = apply_reviewed_kootenai(ROOT, progress, NOW)
        self.assertEqual(status['records_seen'], 10)
        self.assertEqual(status['progress_retained_records'], 6)
        self.assertEqual(status['status'], 'manual')
        self.assertIn('2026-12-02, 2026-12-14, 2026-12-15 only', status['note'])
        self.assertEqual(set(progress.permits), set(expected))
        self.assertEqual(progress.permits[CONTROL], prior)
        self.assertEqual(progress.sources[source_key], prior_source)
        manual_source = progress.sources[('ID', ISSUER.upper(), SOURCE)]
        self.assertIsNone(manual_source['last_successful_refresh'])
        self.assertIsNone(manual_source['coverage_start'])
        self.assertIsNone(manual_source['coverage_end'])

        enrich_building_fields(progress, [])
        with TemporaryDirectory() as folder:
            public = Path(folder) / 'public'
            data = public / 'data'
            canonical = Path(folder) / 'history.json'
            progress.save(canonical, data / 'permit-progress.json')
            restored = PermitProgress.load(canonical)
            self.assertEqual(apply_reviewed_kootenai(ROOT, restored, NOW), status)
            self.assertEqual(restored.permits, progress.permits)
            report = reporting_report([status], {}, [], set(), {}, NOW)
            (data / 'sources.json').write_text('{}', encoding='utf-8')
            write_progress_exports(public, restored, [status], report, NOW)
            with (data / 'permit-progress.csv').open(encoding='utf-8', newline='') as stream:
                records = {item['key']: item for item in csv.DictReader(stream)}
            with (data / 'scout-kootenai-county-issue-ids.csv').open(encoding='utf-8', newline='') as stream:
                scout = {item['permit_id']: item['issue_date'] for item in csv.DictReader(stream)}
            self.assertEqual(scout, {item['permit_id']: item['issue_date'] for item in expected.values()})
            for key, source_row in expected.items():
                row = records[key]
                self.assertEqual(row['issue_date'], source_row['issue_date'])
                self.assertEqual(row['county'], 'Kootenai')
                self.assertEqual(row['city'], '')
                self.assertEqual(row['jobsite_area'], 'unincorporated')
                if key != CONTROL:
                    self.assertEqual(row['source_url'], PORTAL)
                    self.assertEqual(row['source_status_url'], source_row['case_url'])
                    self.assertEqual(row['building_subtype'], 'single_family')
                    self.assertEqual(row['work_scope'], 'new_construction')
                    self.assertEqual(json.loads(row['source_evidence'])['report_worksheet_row'], str(source_row['row']))
            self.assertFalse(json.loads((data / 'permit-events.json').read_text(encoding='utf-8'))['events'])

    def test_bad_official_issue_date_rejects_full_review_before_changes(self):
        archive = json.loads((ROOT / ARCHIVE).read_text(encoding='utf-8'))
        archive['days'][1]['rows'][-1]['issue_date'] = '2026-12-13'
        with TemporaryDirectory() as folder:
            root = Path(folder)
            manifest = root / ARCHIVE
            manifest.parent.mkdir()
            manifest.write_text(json.dumps(archive), encoding='utf-8')
            progress = PermitProgress()
            with self.assertRaisesRegex(ValueError, 'issue evidence'):
                apply_reviewed_kootenai(root, progress, NOW)
            self.assertEqual(progress.permits, {})
            self.assertEqual(progress.sources, {})
