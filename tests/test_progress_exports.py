import csv
from html import unescape
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from idaho_permits.collectors.nampa_css import PROGRESS_SOURCE, RESIDENTIAL_VERSION, SEARCH_TYPE, SITE
from idaho_permits.models import Permit
from idaho_permits.permit_facts import enrich_building_fields
from idaho_permits.progress import PermitProgress
from idaho_permits.progress_exports import write_progress_exports


NOW = '2026-11-29T18:21:13+00:00'
PRIOR_REFRESH = '2026-11-28T18:35:06+00:00'
URL = 'https://example.gov/permits'


def record(issuer, permit_id, *, record_kind='building_permit', **values):
    return dict(key=f'ID:{issuer}:{permit_id}'.upper(), state='ID', issuer=issuer, permit_id=permit_id,
                record_kind=record_kind, stage='planning' if record_kind == 'planning' else 'issued',
                source_url=URL, source_name='Official register', last_observed_at=NOW, changes=[], **values)


def event(event_id, **values):
    return dict(dict(event_id=event_id, field='stage', previous_value='review_approved_no_issue',
                     new_value='issued', observed_at=NOW, event_date='2026-11-29', source_name='Official register',
                     source_url=URL, source_status='Active / In Progress', verified=True), **values)


class ProgressExportsTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.public = Path(directory.name)
        self.data = self.public / 'data'
        self.data.mkdir()
        self.sources = dict(generated_at=NOW, collector_status=[], directory=[], reporting_v1={'schema_version': 1})
        (self.data / 'sources.json').write_text(json.dumps(self.sources), encoding='utf-8')
        (self.data / 'permit-progress.json').write_bytes(b'{"compatibility":"preserve legacy dashboard"}')

    def read_json(self, name):
        return json.loads((self.data / name).read_text(encoding='utf-8'))

    def read_csv(self, name):
        with (self.data / name).open(encoding='utf-8', newline='') as stream:
            return list(csv.DictReader(stream))

    def export(self, permits=(), sources=(), statuses=(), reports=()):
        ledger = SimpleNamespace(permits={entry['key']: entry for entry in permits}, sources=dict(enumerate(sources)))
        write_progress_exports(self.public, ledger, statuses, {'sources': reports}, NOW)

    def test_source_health_separates_retained_issuance_from_other_official_dates(self):
        eagle = 'City of Eagle weekly building permit report'
        alternate = 'Eagle historical archive'
        ada = 'Ada County building application tracker'
        sources = [
            dict(state='ID', issuer=issuer, source_name=source, source_url=URL,
                 latest_official_record_date='2026-11-29', last_successful_refresh=PRIOR_REFRESH)
            for issuer, source in [('Eagle', eagle), ('Eagle', alternate), ('Ada County', ada)]
        ]
        permits = [
            {**record('Eagle', 'ISSUED', issue_date='2026-11-22', issued_flag=True), 'source_name': eagle},
            {**record('Eagle', 'APPROVED', review_date='2026-11-29', issued_flag=False), 'source_name': eagle},
            {**record('Eagle', 'ARCHIVED', issue_date='2026-11-26', issued_flag=True), 'source_name': alternate},
            {**record('Ada County', 'APPLICATION', received_date='2026-11-29'), 'source_name': ada},
        ]
        self.export(permits, sources, [
            dict(source='Eagle', source_url=URL, status='error', progress_issuer='Eagle',
                 progress_source_name=eagle, note='Could not read the current report.')
        ])
        fields = ('latest_official_record_date', 'latest_qualifying_issued_permit_date')
        by_source = {row['source_name']: row for row in self.read_json('sources.json')['source_health']}
        csv_rows = {row['source_name']: row for row in self.read_csv('source-health.csv')}
        for name, issue in [(eagle, '2026-11-22'), (alternate, '2026-11-26'), (ada, None)]:
            self.assertEqual(tuple(by_source[name][field] for field in fields), ('2026-11-29', issue))
            self.assertEqual(tuple(csv_rows[name][field] for field in fields), ('2026-11-29', issue or ''))
        self.assertEqual(by_source[eagle]['status'], 'failed')
        self.assertEqual(by_source[eagle]['last_successful_refresh'], PRIOR_REFRESH)

    def test_exports_preserve_compatibility_and_split_planning_by_stable_key(self):
        issued = record('Canyon County', 'SAME-ID', issued_flag=True, issue_date='2026-11-12',
                        evidence_conflicts=['Source status is generic.'], project_name='  =2+2',
                        source_evidence={'PemitIssued': 'True', 'PermitIssuedDate': '2026-11-12',
                                         'private_notes': 'private specimen'},
                        named_parties=[dict(name='Example Builder LLC', role='general_contractor', source_url=URL,
                                            source_role='Registered builder', account_notes='private specimen')],
                        branch_relationship='private specimen')
        planning = record('Boise', 'SAME-ID', record_kind='planning', source_status='Pending',
                          project_name='Plan A, Phase 3', private_note='private specimen')
        unknown = record('Canyon County', 'NO-ISSUE')
        self.export([issued, planning, unknown])

        building_rows = {row['key']: row for row in self.read_csv('permit-progress.csv')}
        self.assertEqual(set(building_rows), {issued['key'], unknown['key']})
        published = building_rows[issued['key']]
        self.assertEqual((published['issue_date'], published['issued_flag'], published['first_observed_at']),
                         ('2026-11-12', 'true', ''))
        self.assertEqual(published['project_name'], "'  =2+2")
        self.assertEqual(json.loads(published['source_evidence']),
                         {'PemitIssued': 'True', 'PermitIssuedDate': '2026-11-12'})
        self.assertEqual(json.loads(published['evidence_conflicts']), issued['evidence_conflicts'])
        self.assertEqual(json.loads(published['named_parties']), [dict(name='Example Builder LLC',
                         role='general_contractor', source_url=URL, source_role='Registered builder')])
        self.assertEqual(building_rows[unknown['key']]['issued_flag'], '')
        self.assertEqual(building_rows[unknown['key']]['named_parties'], '[]')

        plan, = self.read_json('planning.json')['planning']
        csv_plan, = self.read_csv('planning.csv')
        self.assertEqual(plan['key'], planning['key'])
        self.assertEqual(csv_plan['key'], plan['key'])
        self.assertEqual(csv_plan['project_name'], plan['project_name'])
        self.assertEqual(csv_plan['source_status'], plan['source_status'])
        self.assertIsNone(plan['issue_date'])
        sources = self.read_json('sources.json')
        self.assertEqual({key: sources[key] for key in self.sources}, self.sources)
        self.assertEqual((self.data / 'permit-progress.json').read_bytes(), b'{"compatibility":"preserve legacy dashboard"}')
        for path in self.data.iterdir():
            self.assertNotIn('private specimen', path.read_text(encoding='utf-8'))

    def test_scout_exports_small_matching_issued_records_and_reader_views(self):
        issued = record('Boise', 'BLD-A', issued_flag=True, issue_date='2026-11-21',
                        project_name='A & B <division>')
        self.export([
            issued,
            record('Boise', 'OLD', issued_flag=True, issue_date='2026-08-01'),
            record('Boise', 'INTAKE', issued_flag=False, received_date='2026-11-21'),
            record('Boise', 'PLAN', record_kind='planning', issued_flag=True, issue_date='2026-11-21'),
            record('Eagle', 'SAME-DATE', issued_flag=True, issue_date='2026-11-21'),
        ])

        payload = self.read_json('scout-boise.json')
        json_row, = payload['permits']
        csv_row, = self.read_csv('scout-boise.csv')
        self.assertEqual(json_row['key'], issued['key'])
        for field in ('record_kind', 'issue_date', 'issuer', 'permit_id', 'project_name', 'source_url'):
            self.assertEqual(json_row[field], csv_row[field])
        reader = (self.data / 'scout-boise.csv.html').read_text(encoding='utf-8')
        self.assertIn('A &amp; B &lt;division&gt;', reader)
        self.assertEqual(unescape(reader.split('<pre>', 1)[1].split('</pre>', 1)[0]),
                         (self.data / 'scout-boise.csv').read_text(encoding='utf-8'))
        health = (self.data / 'source-health.csv.html').read_text(encoding='utf-8')
        self.assertEqual(unescape(health.split('<pre>', 1)[1].split('</pre>', 1)[0]),
                         (self.data / 'source-health.csv').read_text(encoding='utf-8'))
        self.assertIn('scout-boise.json', (self.data / 'scout-index.html').read_text(encoding='utf-8'))
        identity = self.read_json('scout-boise-issue-ids.json')
        self.assertEqual(identity['issuer'], 'Boise')
        identity_row, = identity['rows']
        identity_csv, = self.read_csv('scout-boise-issue-ids.csv')
        self.assertEqual(dict(zip(identity['fields'], identity_row)), identity_csv)
        self.assertEqual(identity_csv, {field: json_row[field] for field in identity['fields']})
        identity_reader = (self.data / 'scout-boise-issue-ids.csv.html').read_text(encoding='utf-8')
        self.assertEqual(unescape(identity_reader.split('<pre>', 1)[1].split('</pre>', 1)[0]),
                         (self.data / 'scout-boise-issue-ids.csv').read_text(encoding='utf-8'))

    def test_exact_building_facts_survive_history_and_both_scout_formats(self):
        ledger = PermitProgress()
        source_url = 'https://official.example.gov/report'
        duration = dict(issue_date='2026-11-12', issued_flag=True)
        ledger.observe('Official register', URL, [
            record('Boise', 'SAME', **duration),
            record('Eagle', 'SAME', **duration),
            record('Boise', 'PLAN', record_kind='planning'),
            record('Boise', 'DIRECT', units=0, **duration),
        ], NOW)
        def opportunity(number, units, **fields):
            return Permit('ID', 'Boise', number, '2026-11-12', 'Building', '41 Example Way',
                          'Official opportunity report', source_url, units=units, valuation=301056.72,
                          qualifies=True, **fields)
        enrich_building_fields(ledger, [opportunity('SAME', 24), opportunity('DIRECT', 12),
                                        opportunity('PLAN', 90, stage='PLANNING')])
        canonical = self.public / 'history.json'
        public = self.data / 'permit-progress.json'
        ledger.save(canonical, public)
        restored = PermitProgress.load(canonical)
        self.assertEqual(ledger.permits, restored.permits)
        self.assertEqual(ledger.permits['ID:BOISE:DIRECT']['units'], 0)
        self.assertNotIn('units', ledger.permits['ID:EAGLE:SAME'])
        self.assertNotIn('units', ledger.permits['ID:BOISE:PLAN'])
        self.assertEqual(canonical.read_bytes(), public.read_bytes())
        self.export(restored.permits.values())

        expected = {'address': '41 Example Way', 'units': 24, 'valuation': 301056.72}
        saved = restored.permits['ID:BOISE:SAME']
        scout = next(row for row in self.read_json('scout-boise.json')['permits'] if row['key'] == saved['key'])
        for field, value in expected.items():
            self.assertEqual((saved[field], scout[field]), (value, value))
            self.assertEqual(scout['field_evidence'][field]['basis'], 'exact_opportunity_match')
        for name in ('permit-progress.csv', 'scout-boise.csv'):
            row = next(row for row in self.read_csv(name) if row['key'] == saved['key'])
            self.assertEqual({field: row[field] for field in expected},
                             {field: str(value) for field, value in expected.items()})
            self.assertEqual(json.loads(row['field_evidence']), saved['field_evidence'])
        self.assertNotIn('units', self.read_json('planning.json')['planning'][0])

    def test_nampa_case_description_classifies_a_pooled_search_result(self):
        descriptions = {
            'RES-18865-2026': ('NEW SFD LT02 BLK01 La Paloma Blanca', 'single_family'),
            'RES-10001-2026': ('New townhouse Lot 2', 'townhome'),
            'RES-10002-2026': ('New Duplex Lot 3', 'multifamily'),
            'RES-15758-2024': ('New SFD-Duplex LT48 BLK44 Nampa Original', None),
        }
        history = self.public / 'history.json'
        public = self.data / 'permit-progress.json'
        cases = [
            record('Nampa', permit_id, project_name=description, issued_flag=True, issue_date='2026-11-12',
                   source_evidence={'permit_type': SEARCH_TYPE}, progress_evidence_version=RESIDENTIAL_VERSION)
            for permit_id, (description, _) in descriptions.items()
        ]
        # Replay history written before the canonical use and work fields existed.
        history.write_text(json.dumps({'permits': cases, 'sources': []}), encoding='utf-8')
        restored = PermitProgress.load(history)
        restored.observe(PROGRESS_SOURCE, SITE + '#/search', cases, NOW, complete=False)
        restored.save(history, public)
        self.export(PermitProgress.load(history).permits.values())
        for name, rows in (
            ('permit-progress.json', self.read_json('permit-progress.json')['permits']),
            ('scout-nampa.json', self.read_json('scout-nampa.json')['permits']),
            ('permit-progress.csv', self.read_csv('permit-progress.csv')),
            ('scout-nampa.csv', self.read_csv('scout-nampa.csv')),
        ):
            with self.subTest(export=name):
                self.assertEqual({row['permit_id'] for row in rows}, set(descriptions))
                self.assertEqual({row['permit_id']: (row.get('building_subtype') or None, row.get('work_scope') or None)
                                  for row in rows},
                                 {permit_id: (subtype, 'new_construction' if subtype else None)
                                  for permit_id, (_, subtype) in descriptions.items()})
                self.assertTrue(all(row['issue_date'] == '2026-11-12' for row in rows))

    def test_red_ridge_reviewed_evidence_matches_only_one_case_and_survives_export(self):
        source_name = 'Valley County Planning and Zoning Commission agendas'
        url = 'https://www.valleycountyid.gov/meetingfiles/13774/agendas/57be5566224143cf920915e711d4a9cb.pdf#page=1'
        agendas = [dict(meeting_date='2026-12-10', source_url=url, pdf_sha256='a' * 64)]
        source_status = 'Listed on County agenda for 2026-12-10'
        inputs = [dict(record('Valley County', number, record_kind='planning', project_name='Red Ridge Village',
                              source_evidence={'planning_agendas': agendas}, source_status=source_status),
                       source_url=url, matched_case_evidence={'private_note': 'untrusted input'})
                  for number in ('PUD 26-001', 'PUD 26-002')]
        first = '2026-12-10T23:30:00+00:00'
        second = '2026-12-11T23:30:00+00:00'
        failure = '2026-12-12T23:30:00+00:00'
        canonical = self.public / 'history.json'
        public = self.data / 'permit-progress.json'
        ledger = PermitProgress()
        ledger.observe(source_name, url, inputs, first)
        ledger.save(canonical, public)

        restored = PermitProgress.load(canonical)
        key = inputs[0]['key']
        reviewed = restored.permits[key]['matched_case_evidence']
        self.assertEqual({(party['name'], party['role']) for party in reviewed['named_parties']}, {
            ('DF Development, LLC', 'applicant'), ('DF Development, LLC', 'owner'),
            ('GSBS Architects', 'planner'), ('GSBS Architects', 'landscape_architect'), ('Kimley Horn', 'engineer'),
        })
        self.assertEqual(len(reviewed['documents']), 5)
        self.assertEqual(reviewed['documents'][0]['source_url'],
                         'https://www.valleycountyid.gov/departments/PlanningZoning/RedRidgeVillage')
        self.assertNotIn('matched_case_evidence', restored.permits[inputs[1]['key']])

        restored.observe(source_name, url, inputs, second)
        before_failure = dict(restored.permits[key])
        restored.observe(source_name, url, [], failure, complete=False, default_issuer=('ID', 'Valley County'))
        self.assertEqual(restored.permits[key], before_failure)
        restored.save(canonical, public)
        self.assertEqual(canonical.read_bytes(), public.read_bytes())
        self.export(restored.permits.values())
        saved, other = self.read_json('planning.json')['planning']
        csv_row, csv_other = self.read_csv('planning.csv')
        self.assertEqual(saved['matched_case_evidence'], reviewed)
        self.assertEqual(json.loads(csv_row['matched_case_evidence']), reviewed)
        self.assertEqual(csv_other['matched_case_evidence'], '')
        self.assertNotIn('matched_case_evidence', other)
        self.assertEqual(saved['source_evidence'], {'planning_agendas': agendas})
        self.assertEqual(saved['source_status'], source_status)
        self.assertEqual(saved['stage'], 'planning')
        self.assertIsNone(saved['issue_date'])
        self.assertEqual(restored.permits[key]['changes'], [])
        self.assertEqual(self.read_csv('permit-progress.csv'), [])
        self.assertEqual(self.read_json('permit-events.json')['events'], [])

    def test_only_verified_building_transitions_receive_standalone_events(self):
        permit = record('Canyon County', 'T-1')
        transition = event('event-1', dealer_branch='private specimen',
                           source_evidence={'pdf_page': '7', 'pdf_sha256': 'a' * 64})
        no_date = event('event-2', field='source_status', previous_value='Old status', new_value='New status',
                        event_date=None)
        permit['changes'] = [event('legacy', verified=None), transition, transition, no_date]
        plan = record('Boise', 'PLAN-1', record_kind='planning')
        plan['changes'] = [event('plan-status')]
        self.export([permit, plan])

        payload = self.read_json('permit-events.json')
        self.assertEqual(payload['generated_at'], NOW)
        self.assertEqual([row['event_id'] for row in payload['events']], ['event-1', 'event-2'])
        for json_row, csv_row in zip(payload['events'], self.read_csv('permit-events.csv'), strict=True):
            self.assertEqual(json_row['permit_key'], permit['key'])
            for field in ('event_id', 'permit_key', 'observed_at', 'source_url', 'source_status'):
                self.assertEqual(json_row[field], csv_row[field])
            self.assertEqual(csv_row['event_date'], json_row['event_date'] or '')
            self.assertEqual(json.loads(csv_row['previous_value']), json_row['previous_value'])
            self.assertEqual(json.loads(csv_row['new_value']), json_row['new_value'])
            self.assertEqual(json.loads(csv_row['source_evidence']), json_row['source_evidence'])
            self.assertNotIn('dealer_branch', json_row)

    def test_conflicting_event_ids_fail_before_any_public_file_changes(self):
        first = record('Canyon County', 'T-1')
        second = record('Boise', 'T-2')
        first['changes'] = [event('same-id')]
        second['changes'] = [event('same-id')]
        with self.assertRaisesRegex(ValueError, 'different verified events'):
            self.export([first, second])
        self.assertEqual(self.read_json('sources.json'), self.sources)
        self.assertFalse((self.data / 'permit-events.csv').exists())

    def test_source_health_preserves_verified_history_without_widening_coverage(self):
        tracker = dict(state='ID', issuer='Canyon County', source_name='Canyon County DSD Building Permit Tracker',
                       source_url=URL, last_successful_refresh=PRIOR_REFRESH, latest_date_covered='2026-11-27')
        boise_issue = dict(state='ID', issuer='Boise', source_name='Boise Accela (issued new buildings, 45-day window)',
                           source_url=URL, last_successful_refresh=PRIOR_REFRESH,
                           latest_official_record_date='2026-11-24', coverage_start='2026-10-15', coverage_end='2026-11-28')
        boise_plan = dict(state='ID', issuer='Boise', source_name='Boise Development Tracker (planning cases)',
                          source_url=URL, last_successful_refresh=None)
        statuses = [dict(source='Canyon County', status='error', note='Tracker timed out', source_url=URL),
                    dict(source='Boise Issued Building Permits', status='ok', source_url=URL),
                    dict(source='Boise', status='ok', progress_complete=False, source_url=URL),
                    dict(source='Nampa', status='degraded', note='Issued residential fallback only', source_url=URL)]
        reports = [dict(id='canyon-county', mode='automatic', last_attempt_at=NOW, collection_outcome='error',
                        latest_authoritative_date='2026-11-24'),
                   dict(id='boise-planning', mode='automatic', last_success_at=NOW),
                   dict(id='coverage-gap', label='Uncollected issuer', mode='lookup', coverage='Search by known permit')]
        self.export(sources=[boise_plan, boise_issue, tracker], statuses=statuses, reports=reports)

        rows = self.read_json('sources.json')['source_health']
        by_name = {row['source_name']: row for row in rows}
        canyon = by_name[tracker['source_name']]
        self.assertEqual((canyon['status'], canyon['last_attempt_at'], canyon['last_successful_refresh']),
                         ('failed', NOW, PRIOR_REFRESH))
        self.assertEqual(canyon['latest_official_record_date'], '2026-11-24')
        self.assertIsNone(canyon['coverage_start'])
        self.assertIsNone(canyon['coverage_end'])
        self.assertEqual(canyon['limitation'], 'Tracker timed out')
        issued = by_name[boise_issue['source_name']]
        self.assertEqual((issued['issuer'], issued['status'], issued['coverage_start'], issued['coverage_end']),
                         ('Boise', 'successful', '2026-10-15', '2026-11-28'))
        self.assertEqual(issued['record_kind'], 'building_permit')
        self.assertEqual(by_name[boise_plan['source_name']]['status'], 'partial')
        self.assertEqual(by_name[boise_plan['source_name']]['record_kind'], 'planning')
        self.assertIsNone(by_name[boise_plan['source_name']]['last_successful_refresh'])
        self.assertEqual(by_name['Nampa']['status'], 'partial')
        self.assertEqual(by_name['Uncollected issuer']['status'], 'lookup_only')
        csv_rows = self.read_csv('source-health.csv')
        self.assertEqual(len(csv_rows), len(rows))
        for json_row, csv_row in zip(rows, csv_rows, strict=True):
            self.assertEqual(csv_row, {key: '' if value is None else value for key, value in json_row.items()})

    def test_alternate_scope_does_not_inherit_current_attempt_or_coverage(self):
        fallback = dict(state='ID', issuer='Nampa', source_name='Nampa Civic Access (issued new dwellings only)',
                        source_url=URL, last_successful_refresh=PRIOR_REFRESH, coverage_start='2026-11-22',
                        coverage_end='2026-11-28')
        status = dict(source='Nampa', status='degraded', progress_source_name='Nampa weekly PDF',
                      note='The latest PDF was incomplete.', source_url=URL)
        self.export(sources=[fallback], statuses=[status])
        health = {row['source_name']: row for row in self.read_json('sources.json')['source_health']}
        retained = health[fallback['source_name']]
        current = health[status['progress_source_name']]
        self.assertEqual((retained['status'], retained['last_attempt_at'], retained['last_successful_refresh']),
                         ('unknown', None, PRIOR_REFRESH))
        self.assertEqual(retained['coverage_end'], '2026-11-28')
        self.assertEqual((current['status'], current['last_attempt_at'], current['last_successful_refresh']),
                         ('partial', NOW, None))
        self.assertIsNone(current['coverage_end'])
