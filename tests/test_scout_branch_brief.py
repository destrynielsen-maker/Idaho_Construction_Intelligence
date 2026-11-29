import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from scripts.scout_branch_brief import ISSUERS, main, render_brief


AS_OF = '2026-11-29T16:00:00Z'
BRANCH = 'fixture-boise-branch'
SOURCE = 'https://permits.example/building'
COMPANY = 'Synthetic Timberframe LLC'


def permit(number, *, issuer='Canyon County', stage='issued', official='2026-11-24',
           first=None, last='2026-11-27T18:00:00Z', name=COMPANY, role='contractor'):
    return {
        'key': f'ID:{issuer}:{number}'.upper(), 'state': 'ID', 'issuer': issuer,
        'permit_id': number, 'record_kind': 'building_permit', 'stage': stage,
        'project_name': 'Synthetic project', 'source_name': 'Fixture public source',
        'source_url': SOURCE, 'first_observed_at': first, 'last_observed_at': last,
        'received_date': None, 'review_date': None, 'review_result': None,
        'issue_date': official, 'issued_flag': stage == 'issued',
        'named_parties': [{'name': name, 'role': role, 'source_role': role, 'source_url': SOURCE}],
    }


def event(subject, before, after, *, official=None, observed='2026-11-27T18:00:00Z'):
    return {
        'event_id': f'{subject["key"]}:{observed}', 'permit_key': subject['key'],
        'field': 'stage', 'previous_value': before, 'new_value': after,
        'observed_at': observed, 'event_date': official, 'source_url': SOURCE, 'verified': True,
    }


def sample_fixture():
    receipt = permit('FIXTURE-100', official='2026-11-24')
    issued = permit('FIXTURE-101', issuer='Boise')
    older = permit('FIXTURE-102', official='2026-10-20', first='2026-11-25T19:00:00Z')
    review = permit('FIXTURE-103', stage='review_approved_no_issue', official=None)
    approvals = [event(issued, 'review_approved_no_issue', 'issued', official='2026-11-24'),
                 event(review, 'application_under_review', 'review_approved_no_issue')]
    sources = {'source_health': [
        {'state': 'ID', 'issuer': issuer, 'source_name': f'{issuer} fixture source', 'source_url': SOURCE,
         'status': 'success' if issuer != 'Nampa' else 'partial',
         'last_successful_refresh': '2026-11-29T13:00:00Z', 'last_attempt_at': '2026-11-29T13:05:00Z',
         'coverage_start': '2026-11-23', 'coverage_end': '2026-11-29',
         'latest_official_record_date': '2026-11-28',
         'limitation': 'Commercial issue coverage unresolved' if issuer == 'Nampa' else 'Fixture dates only'}
        for issuer in ISSUERS
    ]}
    register = {
        'is_test_fixture': True,
        'branches': [{'id': BRANCH, 'label': 'Synthetic Boise lumberyard'}],
        'relationships': [{
            'branch_id': BRANCH, 'company_id': 'fixture-company', 'company_name': COMPANY,
            'evidence': 'Synthetic evidence for this exact branch', 'verified_on': '2026-11-21',
            'source_identities': [
                {'issuer': issuer, 'name': COMPANY, 'role': 'contractor', 'verified_on': '2026-11-21',
                 'evidence': 'Synthetic evidence for permit-source company and contractor role'}
                for issuer in ('Canyon County', 'Boise')
            ],
        }],
    }
    return {'permits': [receipt, issued, older, review]}, {'events': approvals}, sources, register


class ScoutBranchBriefTest(unittest.TestCase):
    def test_brief_labels_recent_older_and_unknown_dates_separately(self):
        permits, events, sources, register = sample_fixture()
        events['events'].append(events['events'][0].copy())
        report = render_brief(permits, events, sources, register, BRANCH, AS_OF)
        recent, older = report.split('## Newly discovered older activity')
        older, unknown = older.split('## Newly observed changes with unknown official dates')
        self.assertIn('SYNTHETIC TEST FIXTURE', report)
        self.assertIn('2026-11-23T00:00:00-07:00', report)
        self.assertIn('2026-11-29T09:00:00-07:00', report)
        self.assertIn('Permit issued (source-reported milestone). Official date 2026-11-24', recent)
        self.assertEqual(recent.count('issuance not recorded → Issued'), 1)
        self.assertIn('FIXTURE-102', older)
        self.assertIn('Official date 2026-10-20. Observed 2026-11-25T12:00:00-07:00', older)
        self.assertIn('FIXTURE-103', unknown)
        self.assertIn('Official date Unknown. Observed 2026-11-27T11:00:00-07:00', unknown)
        self.assertIn('Branch relationship verified 2026-11-21', report)
        self.assertIn('ask', report.lower())
        self.assertEqual(report.count('**Ask**'), 4)
        self.assertIn('Coverage is incomplete', report)
        self.assertIn('Commercial issue coverage unresolved', report)

    def test_exact_branch_issuer_role_and_confirmed_company_identity_are_required(self):
        _, _, sources, register = sample_fixture()
        register['branches'].append({'id': 'fixture-other-branch', 'label': 'Synthetic other branch'})
        register['relationships'].append({
            **register['relationships'][0], 'branch_id': 'fixture-other-branch',
            'company_id': 'other-company', 'company_name': 'Other Fixture Company',
            'source_identities': [{**register['relationships'][0]['source_identities'][0],
                                   'name': 'Other Fixture Company'}],
        })
        alias = {**register['relationships'][0]['source_identities'][0], 'name': 'Fixture Verified Alias'}
        register['relationships'][0]['source_identities'].extend([
            alias, {**alias, 'name': 'Fixture Future Alias', 'verified_on': '2026-11-30'},
        ])
        subjects = [
            permit('WRONG-ROLE', role='owner'), permit('WRONG-ISSUER', issuer='Nampa'),
            permit('WRONG-SUFFIX', name='Synthetic Timberframe Inc.'),
            permit('WRONG-BRANCH', name='Other Fixture Company'),
            permit('FUTURE-ALIAS', name='Fixture Future Alias'),
            permit('VERIFIED-ALIAS', name='Fixture Verified Alias'),
        ]
        report = render_brief({'permits': subjects}, {'events': []}, sources, register, BRANCH, AS_OF)
        self.assertIn('VERIFIED-ALIAS', report)
        self.assertNotIn('WRONG-', report)
        self.assertNotIn('FUTURE-ALIAS', report)

    def test_timing_excludes_old_baseline_future_and_planning(self):
        _, _, sources, register = sample_fixture()
        review = permit('OFFICIAL-REVIEW', official=None, stage='review_approved_no_issue')
        review.update(review_result='Approved', review_date='2026-11-23')
        old = permit('OLD-BASELINE', official='2026-11-19')
        out_of_window = permit('BEFORE-MOUNTAIN-WINDOW', official='2026-11-22', first='2026-11-23T06:59:00Z')
        after_cutoff = permit('AFTER-CUTOFF', official='2026-11-29', last='2026-11-29T16:01:00Z')
        unverified = permit('UNVERIFIED-TRANSITION', official=None, stage='application_under_review')
        planning = permit('PLANNING-CASE')
        planning['record_kind'] = 'planning'
        subjects = [review, old, out_of_window, after_cutoff, unverified, planning]
        changes = [event(unverified, 'unknown', 'application_under_review'),
                   event(unverified, 'application_under_review', 'issued', observed='2026-11-29T16:01:00Z')]
        report = render_brief({'permits': subjects}, {'events': changes}, sources, register, BRANCH, AS_OF)
        self.assertIn('OFFICIAL-REVIEW', report)
        self.assertIn('Building review approved (source-reported milestone)', report)
        self.assertNotIn('Permit issued', report)
        for subject in subjects[1:]:
            self.assertNotIn(subject['permit_id'], report)

    def test_empty_reports_distinguish_relationships_coverage_and_no_activity(self):
        _, _, sources, register = sample_fixture()
        blank_permits, blank_events = {'permits': []}, {'events': []}
        no_relationships = {**register, 'relationships': []}
        empty = render_brief(blank_permits, blank_events, sources, no_relationships, BRANCH, AS_OF)
        self.assertIn('No verified relationships are available', empty)
        self.assertIn('Coverage is incomplete', empty)
        self.assertNotIn('No qualifying activity found', empty)
        relationship_without_identity = copy.deepcopy(register)
        relationship_without_identity['relationships'][0]['source_identities'] = []
        empty = render_brief(blank_permits, blank_events, sources, relationship_without_identity, BRANCH, AS_OF)
        self.assertIn('Verified branch relationships are available', empty)
        self.assertIn('company identity evidence needed for permit matching is missing', empty)

        healthy = copy.deepcopy(sources)
        for row in healthy['source_health']:
            row['status'] = 'success'
        empty = render_brief(blank_permits, blank_events, healthy, register, BRANCH, AS_OF)
        self.assertIn('No qualifying activity found', empty)
        self.assertNotIn('Coverage is incomplete', empty)
        healthy['source_health'][-1]['coverage_end'] = None
        empty = render_brief(blank_permits, blank_events, healthy, register, BRANCH, AS_OF)
        self.assertIn('Coverage is incomplete', empty)
        self.assertNotIn('No qualifying activity found', empty)

    def test_unavailable_and_ambiguous_roles_do_not_produce_a_match(self):
        _, _, sources, register = sample_fixture()
        unavailable = permit('MISSING-ROLE')
        unavailable['named_parties'] = []
        ambiguous = permit('AMBIGUOUS-ROLE')
        register['relationships'].append({**register['relationships'][0], 'company_id': 'ambiguous-company'})
        report = render_brief({'permits': [unavailable, ambiguous]}, {'events': []}, sources, register, BRANCH, AS_OF)
        self.assertIn('Company and role evidence is unavailable for 1 activity record', report)
        self.assertIn('Company identity is ambiguous for 1 named role', report)
        self.assertNotIn('AMBIGUOUS-ROLE', report)
        self.assertNotIn('No qualifying activity found', report)

    def test_conflicted_baseline_is_withheld_but_verified_event_is_preserved(self):
        _, _, sources, register = sample_fixture()
        for row in sources['source_health']:
            row['status'] = 'successful'
        baseline = permit('CONFLICTED-BASELINE')
        historic = permit('VERIFIED-HISTORIC-EVENT')
        unrelated = permit('UNRELATED-CONFLICT', role='owner')
        for subject in (baseline, historic, unrelated):
            subject['evidence_conflicts'] = ['Official issue date differs between observations']
        unverified = event(baseline, 'review_approved_no_issue', 'issued', official='2026-11-24')
        unverified['verified'] = False
        verified = event(historic, 'review_approved_no_issue', 'issued', official='2026-11-24')
        brief = render_brief({'permits': [baseline, historic, unrelated]}, {'events': [unverified, verified]},
                             sources, register, BRANCH, AS_OF)
        self.assertNotIn('CONFLICTED-BASELINE', brief)
        self.assertNotIn('UNRELATED-CONFLICT', brief)
        self.assertIn('VERIFIED-HISTORIC-EVENT', brief)
        self.assertIn('Withheld source-reported activity for 1 branch-matched permit', brief)
        empty = render_brief({'permits': [baseline]}, {'events': [unverified]}, sources, register, BRANCH, AS_OF)
        self.assertNotIn('No qualifying activity found', empty)

    def test_cutoff_compares_actual_instants_during_mountain_fall_back(self):
        _, _, sources, register = sample_fixture()
        relationship = register['relationships'][0]
        relationship['verified_on'] = '2026-10-26'
        for identity in relationship['source_identities']:
            identity['verified_on'] = '2026-10-26'
        included = permit('BEFORE-CUTOFF', last='2026-11-01T01:45:00-06:00', official=None)
        excluded = permit('FUTURE-OBSERVATION', last='2026-11-01T01:30:00-07:00', official=None)
        changes = [event(subject, 'review_approved_no_issue', 'issued', observed=subject['last_observed_at'])
                   for subject in (included, excluded)]
        report = render_brief({'permits': [included, excluded]}, {'events': changes}, sources, register, BRANCH,
                              '2026-11-01T01:15:00-07:00')
        self.assertIn('2026-10-26T00:00:00-06:00', report)
        self.assertIn('BEFORE-CUTOFF', report)
        self.assertNotIn('FUTURE-OBSERVATION', report)

    def test_cli_reads_snapshots_and_register_without_writing_a_report_file(self):
        permits, events, sources, register = sample_fixture()
        with tempfile.TemporaryDirectory() as name:
            path = Path(name)
            for filename, data in {'permit-progress.json': permits, 'permit-events.json': events,
                                   'sources.json': sources, 'register.json': register}.items():
                (path / filename).write_text(json.dumps(data), encoding='utf-8')
            expected = sorted(entry.name for entry in path.iterdir())
            output = io.StringIO()
            with redirect_stdout(output):
                main(['--public-data', name, '--register', str(path / 'register.json'),
                      '--branch-id', BRANCH, '--as-of', AS_OF])
            self.assertIn('SYNTHETIC TEST FIXTURE', output.getvalue())
            self.assertEqual(sorted(entry.name for entry in path.iterdir()), expected)


if __name__ == '__main__':
    unittest.main()
