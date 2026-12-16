import csv
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from idaho_permits.collectors.nampa_commercial import SOURCE, apply_reviewed_nampa_commercial
from idaho_permits.collectors.nampa_css import PROGRESS_SOURCE
from idaho_permits.nampa_case_details import enrich_reviewed_nampa_cases
from idaho_permits.progress import PermitProgress


REPO = Path(__file__).resolve().parents[1]
REVIEW = '2026-12-14T02:28:49+00:00'
SCOPE_REVIEW = '2026-12-14T05:42:36.551Z'
PLAN_REVIEW = '2026-12-14T06:00:00Z'
SHELL = 'ID:NAMPA:COM-05001-2025'
COMPLETE = 'ID:NAMPA:COM-05552-2026'
ORIGINAL_FIELDS = ('issue_date', 'issued_flag', 'stage', 'received_date', 'source_status', 'source_status_url',
                   'first_observed_at', 'last_observed_at', 'changes')


class NampaCaseDetailsTest(unittest.TestCase):
    def test_december_commercial_facts_enrich_only_verified_existing_issues(self):
        archive = json.loads((REPO / 'data/nampa-reviewed-december-commercial-case-details.json').read_text('utf-8'))
        cases = archive['cases']
        observed = '2026-12-07T18:30:00+00:00'
        reviewed = '2026-12-16T17:11:00+00:00'
        progress = PermitProgress()
        enrich_reviewed_nampa_cases(REPO, progress, reviewed)
        self.assertEqual(progress.permits, {})

        for case in cases:
            progress.observe(SOURCE, case['source_url'], [
                dict(issuer='Nampa', state='ID', permit_id=case['permit_id'], source_url=case['source_url'],
                     record_kind='building_permit', stage='issued', issued_flag=True,
                     issue_date=case['issue_date']),
            ], observed)

        before = deepcopy(progress.permits)
        enrich_reviewed_nampa_cases(REPO, progress, observed)
        self.assertEqual(progress.permits, before)
        enrich_reviewed_nampa_cases(REPO, progress, reviewed)
        values = {'COM-05596-2026': (900000, '3800', 'Double R Construction'),
                  'COM-05648-2026': (7050000, '36200', 'Adler Industrial Construction')}
        self.assertEqual(set(progress.permits), set(before))
        for case in cases:
            key = f'ID:NAMPA:{case["permit_id"]}'
            row = progress.permits[key]
            contractor, = [party['name'] for party in row['named_parties'] if party['role'] == 'contractor']
            self.assertEqual((row['valuation'], row['source_evidence']['new_building_square_feet'], contractor),
                             values[case['permit_id']])
            self.assertEqual(row['field_evidence']['valuation']['source_url'], case['source_url'])
            self.assertEqual({field: row[field] for field in ORIGINAL_FIELDS},
                             {field: before[key][field] for field in ORIGINAL_FIELDS})
        enriched = deepcopy(progress.permits)
        enrich_reviewed_nampa_cases(REPO, progress, reviewed)
        self.assertEqual(progress.permits, enriched)
        gas = progress.permits['ID:NAMPA:COM-05648-2026']
        self.assertEqual(gas['source_evidence']['related_foundation_permit'], 'COM-05642-2026')
        self.assertEqual(gas['source_evidence']['related_foundation_issue_date'], '2026-11-05')
        self.assertNotIn('ID:NAMPA:COM-05642-2026', progress.permits)

    def test_residential_review_enriches_only_the_same_issued_case(self):
        review = '2026-12-15T18:00:00+00:00'
        url = 'https://nampaid-energovpub.tylerhost.net/Apps/SelfService#/permit/75ff133a-6355-4a63-ba7b-26e47ad7ce77'
        issue = '2026-12-14'
        key = 'ID:NAMPA:RES-18865-2026'
        progress = PermitProgress()
        enrich_reviewed_nampa_cases(REPO, progress, review)
        self.assertEqual(progress.permits, {})
        progress.observe(PROGRESS_SOURCE, url, [
            dict(issuer='Nampa', state='ID', permit_id='RES-18865-2026', source_url=url,
                 record_kind='building_permit', stage='issued', issued_flag=True, issue_date=issue,
                 address='4627 E Patricia Ct, Nampa, ID 83687'),
        ], review)
        before = deepcopy(progress.permits)
        for field, incompatible in [('issue_date', '2026-12-13'), ('address', 'Different jobsite')]:
            with self.subTest(field=field):
                progress.permits[key] = {**before[key], field: incompatible}
                different = deepcopy(progress.permits)
                enrich_reviewed_nampa_cases(REPO, progress, review)
                self.assertEqual(progress.permits, different)
        progress.permits = deepcopy(before)
        enrich_reviewed_nampa_cases(REPO, progress, review)
        row = progress.permits[key]
        self.assertEqual((row['valuation'], row['source_evidence']['parcel_number']), (150000, 'R24709012A0'))
        self.assertEqual([(party['name'], party['role']) for party in row['named_parties']],
                         [('Imperial Homes of Idaho', 'applicant'), ('Imperial Homes of Idaho', 'owner')])
        self.assertEqual(row['field_evidence']['valuation']['source_url'], url)
        self.assertEqual({field: row[field] for field in ORIGINAL_FIELDS},
                         {field: before[key][field] for field in ORIGINAL_FIELDS})
        enriched = deepcopy(progress.permits)
        enrich_reviewed_nampa_cases(REPO, progress, review)
        self.assertEqual(progress.permits, enriched)

    def test_accepted_case_facts_preserve_milestones_across_restore(self):
        progress = PermitProgress()
        status = apply_reviewed_nampa_commercial(REPO, progress, REVIEW)
        before = deepcopy(progress.permits)
        enrich_reviewed_nampa_cases(REPO, progress, '2026-12-14T02:28:48+00:00')
        self.assertEqual(progress.permits, before)
        enrich_reviewed_nampa_cases(REPO, progress, REVIEW)
        self.assertEqual(list(progress.permits), list(before))
        for key, record in progress.permits.items():
            self.assertEqual({k: record[k] for k in ORIGINAL_FIELDS}, {k: before[key][k] for k in ORIGINAL_FIELDS})
            self.assertEqual(record['field_evidence']['address']['source_url'], before[key]['source_url'])
            self.assertEqual(record['field_evidence']['valuation']['basis'], 'source_reported')
        shell, complete = progress.permits[SHELL], progress.permits[COMPLETE]
        self.assertEqual((shell['project_name'], shell['address'], shell['valuation']),
                         ('Cherry Business Center #4 Building "C"', '17159 N Figjam Ave, Nampa, ID 83687', 2126440))
        self.assertEqual((complete['project_name'], complete['address'], complete['valuation']),
                         ('Nova Auto Group', '2450 W Karcher Rd, Nampa, ID 83651', 250000))
        self.assertEqual((len(shell['named_parties']), len(complete['named_parties'])), (9, 7))
        self.assertIn(('Straight-Line Building Solutions, LLC', 'contractor', 'Registered Building Contractor'),
                      [(row['name'], row['role'], row['source_role']) for row in shell['named_parties']])
        self.assertEqual([(row['role'], row['source_role']) for row in complete['named_parties']
                          if row['name'] == 'Idaho Contracting Experts'], [('agency_to_notify', 'Agency to Notify')])
        self.assertEqual(shell['source_evidence']['reported_applied_date'], '2025-08-12')
        self.assertEqual(complete['source_evidence']['reported_expiration_date'], '2027-06-07')
        self.assertEqual((shell['source_evidence']['parcel_number'], complete['source_evidence']['parcel_number']),
                         ('R3085601000', 'R2445600700'))

        self.assertNotIn('reported_scope_of_work', shell['source_evidence'])
        enrich_reviewed_nampa_cases(REPO, progress, SCOPE_REVIEW)
        self.assertEqual(shell['source_evidence']['new_building_square_feet'], '25200')
        self.assertEqual(shell['source_evidence']['total_building_square_feet'], '25200')
        self.assertIn('Permit is only for Shell', shell['source_evidence']['reported_scope_of_work'])
        self.assertEqual(complete['source_evidence']['new_building_square_feet'], '1775')
        self.assertNotIn('total_building_square_feet', complete['source_evidence'])
        self.assertIn('2 detailing shops', complete['source_evidence']['reported_scope_of_work'])
        self.assertNotIn('related_design_review_url', complete['source_evidence'])
        enrich_reviewed_nampa_cases(REPO, progress, PLAN_REVIEW)
        self.assertNotIn('related_design_review_url', shell['source_evidence'])
        self.assertEqual(complete['source_evidence']['related_design_review_case'], 'DR-00433-2026')
        self.assertTrue(complete['source_evidence']['related_design_review_url'].endswith(
            '/plan/26548a4b-7dbb-4978-98fc-a1fc9535b808'))
        self.assertEqual(complete['source_evidence']['related_design_review_status'], 'Approved with Conditions')
        self.assertEqual(complete['source_evidence']['related_design_review_decision_date'], '2026-04-29')
        self.assertIn('A1.0 Plans, Elevations.pdf', complete['source_evidence']['related_design_review_attachments'])
        self.assertEqual(complete['source_evidence']['related_design_review_drawing_address'],
                         '2409 Sundance Rd, Nampa, Idaho')
        self.assertEqual({key: {field: row[field] for field in ORIGINAL_FIELDS} for key, row in progress.permits.items()},
                         {key: {field: row[field] for field in ORIGINAL_FIELDS} for key, row in before.items()})

        from idaho_permits.progress_exports import write_progress_exports
        from idaho_permits.reporting import reporting_report

        with TemporaryDirectory() as directory:
            root = Path(directory)
            public = root / 'public'
            data = public / 'data'
            canonical = root / 'history.json'
            progress.save(canonical, data / 'permit-progress.json')
            restored = PermitProgress.load(canonical)
            enrich_reviewed_nampa_cases(REPO, restored, '2026-12-15T01:00:00+00:00')
            self.assertEqual((restored.permits, restored.sources), (progress.permits, progress.sources))
            (data / 'sources.json').write_text('{}', encoding='utf-8')
            report = reporting_report([status], {}, [], set(), {}, REVIEW)
            write_progress_exports(public, restored, [status], report, REVIEW)
            self.assertEqual(json.loads((data / 'permit-events.json').read_text(encoding='utf-8'))['events'], [])
            for filename in ('permit-progress.csv', 'scout-nampa.csv'):
                with (data / filename).open(newline='', encoding='utf-8') as stream:
                    rows = {record['key']: record for record in csv.DictReader(stream)}
                self.assertEqual(set(rows), {SHELL, COMPLETE})
                self.assertEqual(rows[SHELL]['address'], shell['address'])
                self.assertEqual(float(rows[COMPLETE]['valuation']), complete['valuation'])
                self.assertEqual(json.loads(rows[COMPLETE]['named_parties']), complete['named_parties'])
                if filename == 'permit-progress.csv':
                    self.assertEqual(json.loads(rows[SHELL]['source_evidence']), shell['source_evidence'])
                    self.assertEqual(json.loads(rows[COMPLETE]['source_evidence']), complete['source_evidence'])

    def test_matched_review_does_not_replace_stronger_values_or_create_missing_records(self):
        progress = PermitProgress()
        enrich_reviewed_nampa_cases(REPO, progress, REVIEW)
        self.assertEqual(progress.permits, {})
        apply_reviewed_nampa_commercial(REPO, progress, REVIEW)
        progress.permits[SHELL]['address'] = 'Manually confirmed jobsite'
        progress.permits[COMPLETE]['issue_date'] = '2026-11-19'
        conflict = deepcopy(progress.permits[COMPLETE])
        enrich_reviewed_nampa_cases(REPO, progress, REVIEW)
        self.assertEqual(progress.permits[SHELL]['address'], 'Manually confirmed jobsite')
        self.assertEqual(progress.permits[COMPLETE], conflict)
