import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from idaho_permits.collectors.nampa_css import (
    REVIEWED_ARCHIVE, REVIEWED_SOURCE, SITE, apply_reviewed_nampa_residential,
)
from idaho_permits.permit_facts import enrich_building_fields
from idaho_permits.progress import PermitProgress
from idaho_permits.progress_exports import write_progress_exports
from idaho_permits.reporting import reporting_report


ROOT = Path(__file__).resolve().parents[1]
AFTER_REVIEW = '2026-12-14T06:15:00+00:00'


class NampaReviewedResidentialTests(unittest.TestCase):
    def test_replay_preserves_existing_state_and_exposes_verified_facts(self):
        archive = json.loads((ROOT / REVIEWED_ARCHIVE).read_text(encoding='utf-8'))
        expected = {'ID:NAMPA:' + row['id']: row for window in archive['windows'] for row in window['rows']}
        self.assertEqual((len(expected), sum(w['observedCount'] for w in archive['windows'])), (32, 32))
        self.assertEqual(sum(w.get('detailUnavailable', 0) for w in archive['windows']), 0)

        progress = PermitProgress()
        prior_key = 'ID:NAMPA:RES-19071-2026'
        row = expected[prior_key]
        live_source = 'Nampa Civic Access (issued new dwellings only)'
        progress.observe(live_source, SITE + '#/search', [
            dict(state='ID', issuer='Nampa', permit_id=row['id'], record_kind='building_permit',
                 stage='issued', source_status='Issued', issued_flag=True, issue_date=row['issued'],
                 address=row['address'], source_url=row['url']),
        ], '2026-11-22T14:00:00+00:00', complete=True, coverage_start='2026-11-16', coverage_end='2026-11-22')
        prior = progress.permits[prior_key].copy()
        prior_source = progress.sources[('ID', 'NAMPA', live_source)].copy()
        self.assertIsNone(apply_reviewed_nampa_residential(ROOT, progress, '2026-12-14T05:00:00+00:00'))

        with patch('idaho_permits.collectors.nampa_css.subprocess.run', side_effect=AssertionError('Unexpected live pull')):
            status = apply_reviewed_nampa_residential(ROOT, progress, AFTER_REVIEW)
            self.assertEqual((status['records_seen'], status['progress_retained_records'],
                              status['qualifying_records'], status['status']), (32, 31, 0, 'manual'))
            self.assertEqual(set(progress.permits), set(expected))
            self.assertEqual(progress.permits[prior_key], prior)
            self.assertEqual(progress.sources[('ID', 'NAMPA', live_source)], prior_source)
            self.assertIsNone(progress.sources[('ID', 'NAMPA', REVIEWED_SOURCE)]['last_successful_refresh'])
            for key, item in expected.items():
                if key == prior_key:
                    continue
                record = progress.permits[key]
                self.assertEqual((record['issue_date'], record['address'], record['source_url']),
                                 (item['issued'], item['address'], item['url']))
                self.assertEqual((record['stage'], record['issued_flag'], record['building_subtype'],
                                  record['work_scope']), ('issued', True, 'single_family', 'new_construction'))
                self.assertEqual(record['named_parties'], [
                    dict(name=item['contractor'], role='contractor', source_role='Registered Building Contractor',
                         source_url=item['url']),
                ])
                self.assertFalse(record['changes'])
                self.assertIsNone(record.get('units'))
                self.assertIsNone(record.get('valuation'))

            enrich_building_fields(progress, [])
            with TemporaryDirectory() as directory:
                public = Path(directory) / 'public'
                data = public / 'data'
                canonical = Path(directory) / 'history.json'
                progress.save(canonical, data / 'permit-progress.json')
                restored = PermitProgress.load(canonical)
                self.assertEqual(apply_reviewed_nampa_residential(ROOT, restored, AFTER_REVIEW), status)
                self.assertEqual((restored.permits, restored.sources), (progress.permits, progress.sources))

                (data / 'sources.json').write_text('{}', encoding='utf-8')
                report = reporting_report([status], {}, [], set(), {}, AFTER_REVIEW)
                write_progress_exports(public, restored, [status], report, AFTER_REVIEW)
                with (data / 'permit-progress.csv').open(encoding='utf-8', newline='') as stream:
                    records = {item['key']: item for item in csv.DictReader(stream)}
                with (data / 'scout-nampa-issue-ids.csv').open(encoding='utf-8', newline='') as stream:
                    scout = {item['permit_id']: item['issue_date'] for item in csv.DictReader(stream)}
                self.assertEqual(scout, {item['id']: item['issued'] for item in expected.values()})
                control = records['ID:NAMPA:RES-19031-2026']
                self.assertEqual((control['address'], control['issue_date'], control['county'], control['city']),
                                 ('964 S Maximus Ave Nampa ID 83687', '2026-11-10', 'Canyon', 'Nampa'))
                events = json.loads((data / 'permit-events.json').read_text(encoding='utf-8'))
                self.assertFalse(events['events'])
