from datetime import date
import unittest
from unittest.mock import patch

from idaho_permits.collectors.victor import INDEX, SOURCE_NAME, VictorPlanningCollector
from idaho_permits.progress import PermitProgress


TODAY = date(2026, 11, 28)


def row(title, status):
    return f'<p><a href="https://example.invalid/document">{title}</a> - {status}</p>'


def panel(key, heading, body):
    return (f'<div><button aria-controls="{key}"><h4>{heading}</h4></button>'
            f'<div id="{key}"><div>{body}</div></div></div>')


def tracker(status='Pending', *, old_subdivisions=True, extra=''):
    current_land = row('LU2026-01 &amp; LU2026-02 Annexation and rezoning', 'Approved')
    current_land += row('LU2026-03 Variance application', status) + extra
    old_land = row('LU2025-10 Annexation', 'Withdrawn') + row('LU2025-13 &amp; 14 Rezoning', 'Withdraw/Denied')
    source = (panel('lu26', '2026 Land Use Applications', current_land)
              + panel('sd26', '2026 Subdivision Applications', row('SD2026-04 Concept Plan', 'Approved'))
              + panel('lu25', '2025 Land Use Applications', old_land)
              + panel('lu24', '2024 Land Use Applications', row('LU2024-09 Annexation', 'Approved')))
    if old_subdivisions:
        source += panel('sd25', '2025 Subdivision Applications', row('SD2025-13&amp; 14 Short Plat', 'Approved'))
    return source.encode()


class VictorPlanningTests(unittest.TestCase):
    def setUp(self):
        self.collector = VictorPlanningCollector()

    def collect(self, document):
        with patch('idaho_permits.collectors.victor._get', return_value=document) as get:
            result = self.collector.collect(TODAY)
        get.assert_called_once_with(INDEX, limit=1_500_000)
        return result

    def test_observes_only_two_planning_cohorts_and_no_official_dates(self):
        result = self.collect(tracker())
        cases = {record['permit_id']: record for record in result.progress}
        self.assertEqual(set(cases), {'LU2026-01', 'LU2026-02', 'LU2026-03', 'SD2026-04',
                                      'LU2025-10', 'SD2025-13', 'SD2025-14'})
        self.assertEqual(cases['LU2026-01']['source_status'], 'Approved')
        self.assertEqual(cases['LU2026-03']['source_status'], 'Pending')
        self.assertEqual(cases['LU2025-10']['source_status'], 'Withdrawn')
        self.assertTrue(self.collector.progress_only)
        self.assertEqual(self.collector.progress_kind, 'planning')
        self.assertTrue(result.progress_complete)
        self.assertEqual(result.progress_source_name, SOURCE_NAME)
        self.assertEqual(result.permits, [])
        self.assertIsNone(result.report_period_end)
        self.assertIsNone(result.progress_coverage_end)
        self.assertIsNone(result.latest_issued_date)
        self.assertIn('2 case IDs with combined statuses omitted', result.note)
        for case in cases.values():
            self.assertEqual((case['issuer'], case['record_kind'], case['stage'], case['source_url']),
                             ('Victor', 'planning', 'planning', INDEX))
            self.assertIsNone(case.get('received_date'))
            self.assertIsNone(case.get('review_date'))
            self.assertIsNone(case.get('issue_date'))
            self.assertIsNone(case.get('closed_date'))

    def test_changed_raw_status_logs_once_without_an_inferred_event_date(self):
        ledger = PermitProgress()
        before, after = self.collect(tracker()), self.collect(tracker('Approved'))
        ledger.observe(SOURCE_NAME, INDEX, before.progress, '2026-11-26T17:00:00+00:00', complete=True)
        ledger.observe(SOURCE_NAME, INDEX, after.progress, '2026-11-27T17:00:00+00:00', complete=True)
        ledger.observe(SOURCE_NAME, INDEX, after.progress, '2026-11-28T17:00:00+00:00', complete=True)
        changes = ledger.permits['ID:VICTOR:LU2026-03']['changes']
        self.assertEqual(changes, [{'field': 'source_status', 'previous_value': 'Pending', 'new_value': 'Approved',
                                    'observed_at': '2026-11-27T17:00:00+00:00', 'event_date': None}])
        self.assertEqual(ledger.permits['ID:VICTOR:LU2026-03']['stage'], 'planning')
        self.assertIsNone(next(iter(ledger.sources.values()))['latest_date_covered'])

    def test_missing_panel_or_duplicate_identity_fails_closed(self):
        missing = tracker(old_subdivisions=False)
        duplicate = tracker(extra=row('LU2026-03 Duplicate', 'Pending'))
        for case in (missing, duplicate):
            with self.subTest(case=case), self.assertRaises(ValueError):
                self.collect(case)

    def test_requires_a_separate_status_and_rejects_an_unknown_combination(self):
        title_only = '<p><a href="https://example.invalid/doc">LU2026-04 Pending</a></p>'
        conflicting = row('LU2026-04 &amp; 05 Two cases', 'Approved / Pending')
        for case in (title_only, conflicting):
            with self.subTest(case=case), self.assertRaises(ValueError):
                self.collect(tracker(extra=case))
