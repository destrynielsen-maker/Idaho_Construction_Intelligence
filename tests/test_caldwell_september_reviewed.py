from collections import Counter
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from idaho_permits.collectors.caldwell_reviewed import (
    ARCHIVE_FILE, EDITIONS_DIR, SUPPLEMENT_FILE, apply_reviewed_caldwell,
)
from idaho_permits.progress import PermitProgress


ROOT = Path(__file__).resolve().parents[1]
SEPTEMBER = Path(EDITIONS_DIR) / '2026-09.json'
MANIFEST = json.loads((ROOT / SEPTEMBER).read_bytes())
NOW = MANIFEST['reviewed_at']
SUMMARY = {'records': 85, 'units': 86, 'square_feet': 220243, 'valuation': '16580280.75', 'fees': '2052023.17'}


class CaldwellSeptemberEditionTest(TestCase):
    def test_split_panel_issued_scope_preserves_history_and_source_status(self):
        ledger, opportunities = PermitProgress(), {}
        before_time = (datetime.fromisoformat(NOW) - timedelta(seconds=1)).isoformat()
        with patch('socket.socket.connect', side_effect=AssertionError('manual archive attempted network')):
            apply_reviewed_caldwell(ROOT, opportunities, ledger, before_time)
            previous, previous_opportunities = dict(ledger.permits), dict(opportunities)
            self.assertEqual(len(previous), 185)
            status = apply_reviewed_caldwell(ROOT, opportunities, ledger, NOW)
        self.assertEqual({key: ledger.permits[key] for key in previous}, previous)
        self.assertEqual(opportunities, previous_opportunities)
        additions = {key: row for key,row in ledger.permits.items() if key not in previous}
        self.assertEqual(len(additions), 75)
        self.assertEqual(sum(row['units'] for row in additions.values()), 76)
        self.assertEqual(Counter(row['building_subtype'] for row in additions.values()),
                         Counter(single_family=72, multifamily=1, townhome=2))
        self.assertTrue(all(row['stage']=='issued' and row['source_status']=='Issued' and row['changes']==[]
                            for row in additions.values()))
        self.assertEqual(MANIFEST['sections'][0]['printed_totals'], SUMMARY)
        held = [row for row in MANIFEST['sections'][0]['rows'] if row.get('withheld_reason')]
        self.assertEqual(len(held), 10)
        self.assertTrue(all('ID:CALDWELL:' + row['permit_id'] not in ledger.permits for row in held))
        [pending] = (row for row in held if row['status']=='Under Review')
        self.assertEqual((pending['permit_id'], pending['issue_date'], pending['reported_issue_column_date'],
                          pending['withheld_kind']), ('BR26-001324',None,'2026-09-16','non_issued_status'))
        row = additions['ID:CALDWELL:BR26-001257']
        self.assertEqual((row['issue_date'], row['address'], row['building_subtype'], row['valuation']),
                         ('2026-09-28','15425 MISTWOOD AVE','single_family',253515.34))
        self.assertTrue(row['source_url'].endswith('#page=45'))
        self.assertTrue(row['source_status_url'].endswith('#page=91'))
        self.assertTrue(row['source_evidence']['caldwell_report_description_url'].endswith('#page=68'))
        self.assertTrue(row['source_evidence']['caldwell_report_issue_url'].endswith('#page=114'))
        self.assertEqual(row['source_evidence']['caldwell_reported_square_feet'], '3396')
        self.assertEqual(row['source_evidence']['reported_valuation'], '253515.34')
        self.assertEqual(row['field_evidence']['valuation']['source_url'],
                         row['source_evidence']['caldwell_report_issue_url'])
        duplex = additions['ID:CALDWELL:BR26-001082']
        self.assertEqual((duplex['units'], duplex['issue_date'], duplex['building_subtype']),
                         (2,'2026-09-28','multifamily'))
        self.assertEqual((status['latest_issued_date'], status['report_period_end'], status['progress_retained_records'],
                          status['records_seen']), ('2026-11-30','2026-11-30',260,293))
        self.assertIn('2026-09 (75 building issues from 85 reviewed section rows)', status['note'])
        with TemporaryDirectory() as directory:
            saved = Path(directory) / 'ledger.json'
            ledger.save(saved, Path(directory) / 'public.json')
            replay = PermitProgress.load(saved)
            self.assertEqual(apply_reviewed_caldwell(ROOT, opportunities, replay, NOW),status)
            self.assertEqual(replay.permits, ledger.permits)

    def test_untyped_pending_or_wrong_panel_fails_before_mutation(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for relative in (ARCHIVE_FILE, SUPPLEMENT_FILE):
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((ROOT / relative).read_bytes())
            target = root / SEPTEMBER
            target.parent.mkdir()
            for control in ('pending_kind', 'pending_issue', 'panel', 'total'):
                with self.subTest(control=control):
                    manifest = json.loads((ROOT / SEPTEMBER).read_bytes())
                    rows = manifest['sections'][0]['rows']
                    pending = next(row for row in rows if row['permit_id']=='BR26-001324')
                    if control == 'pending_kind':
                        del pending['withheld_kind']
                    elif control == 'pending_issue':
                        pending['issue_date'] = '2026-09-16'
                    elif control == 'panel':
                        pending['evidence_panels']['issue'] -= 1
                    else:
                        pending['fees_as_printed'] = '27861.43'
                    target.write_text(json.dumps(manifest),encoding='utf-8')
                    progress, existing = PermitProgress(), {}
                    with self.assertRaises(ValueError):
                        apply_reviewed_caldwell(root, existing, progress, NOW)
                    self.assertEqual((progress.permits, progress.sources, existing), ({}, {}, {}))
