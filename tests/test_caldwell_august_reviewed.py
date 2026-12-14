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
AUGUST = Path(EDITIONS_DIR) / '2026-08.json'
MANIFEST = json.loads((ROOT / AUGUST).read_bytes())
NOW = MANIFEST['reviewed_at']


class CaldwellAugustEditionTest(TestCase):
    def test_six_panel_review_preserves_other_editions_and_raw_evidence(self):
        ledger, opportunities = PermitProgress(), {}
        earlier = (datetime.fromisoformat(NOW) - timedelta(seconds=1)).isoformat()
        with patch('socket.socket.connect', side_effect=AssertionError('manual archive attempted network')):
            old_status = apply_reviewed_caldwell(ROOT, opportunities, ledger, earlier)
            previous, leads = dict(ledger.permits), dict(opportunities)
            self.assertEqual(old_status['progress_retained_records'], 260)
            status = apply_reviewed_caldwell(ROOT, opportunities, ledger, NOW)
        self.assertEqual({key: ledger.permits[key] for key in previous}, previous)
        self.assertEqual(opportunities, leads)
        additions = {key: row for key, row in ledger.permits.items() if key not in previous}
        self.assertEqual(len(additions), 151)
        self.assertEqual(Counter(row['building_subtype'] for row in additions.values()),
                         Counter(single_family=136, townhome=15))
        self.assertTrue(all(row['units'] == 1 and row['issued_flag'] and row['changes'] == []
                            for row in additions.values()))
        control = additions['ID:CALDWELL:BR26-001179']
        self.assertEqual((control['address'], control['issue_date'], control['valuation'], control['building_subtype']),
                         ('13806 Gipson CT', '2026-08-31', 168990, 'single_family'))
        self.assertTrue(control['source_url'].endswith('#page=23'))
        self.assertTrue(control['source_status_url'].endswith('#page=92'))
        self.assertTrue(control['field_evidence']['address']['source_url'].endswith('#page=46'))
        self.assertTrue(control['field_evidence']['units']['source_url'].endswith('#page=115'))
        self.assertTrue(control['field_evidence']['valuation']['source_url'].endswith('#page=138'))
        self.assertTrue(control['source_evidence']['caldwell_report_description_url'].endswith('#page=69'))
        self.assertEqual(control['source_evidence']['caldwell_report_structure_as_printed'], 'Single Family Dwe')
        self.assertEqual(control['source_evidence']['caldwell_reported_square_feet'], '2813')
        self.assertEqual(control['source_evidence']['reported_valuation'], '168990')
        org = additions['ID:CALDWELL:BR26-001009']['named_parties'][0]
        self.assertEqual(org['name'], 'Berkeley Building Co')
        self.assertTrue(org['source_url'].endswith('#page=114'))
        [section] = MANIFEST['sections']
        self.assertEqual(section['printed_totals'], {'records': 155, 'units': 155, 'square_feet': 438186,
                                                    'valuation':'33590292.13', 'fees':'3936364.41'})
        held = {row['permit_id']: row for row in section['rows'] if row.get('withheld_reason')}
        self.assertEqual({ident: row['withheld_kind'] for ident, row in held.items()}, {
            'BR26-000952':'revision_or_routing', 'BR26-001061':'conflicting_structure',
            'BR26-001113':'missing_structure', 'BR26-001244':'non_issued_status',
        })
        self.assertTrue(all(f'ID:CALDWELL:{ident}' not in ledger.permits for ident in held))
        pending = held['BR26-001244']
        self.assertEqual((pending['status'], pending['issue_date'], pending['reported_issue_column_date']),
                         ('Under Review', None, '2026-08-31'))
        self.assertEqual((status['latest_issued_date'], status['progress_retained_records'], status['records_seen']),
                         ('2026-11-30', 411, 448))
        self.assertIn('2026-08 (151 building issues from 155 reviewed section rows)', status['note'])
        with TemporaryDirectory() as directory:
            saved = Path(directory) / 'ledger.json'
            ledger.save(saved, Path(directory) / 'public.json')
            replay = PermitProgress.load(saved)
            self.assertEqual(apply_reviewed_caldwell(ROOT, opportunities, replay, NOW), status)
            self.assertEqual(replay.permits, ledger.permits)

    def test_wrong_source_layout_or_panel_fails_before_mutation(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for relative in (ARCHIVE_FILE, SUPPLEMENT_FILE):
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((ROOT / relative).read_bytes())
            target = root / AUGUST
            target.parent.mkdir()
            for variant in ('missing_layout', 'source_hash', 'identity_page', 'address_panel', 'pending_issue'):
                with self.subTest(variant=variant):
                    review = json.loads((ROOT / AUGUST).read_bytes())
                    rows = review['sections'][0]['rows']
                    if variant == 'missing_layout':
                        del review['panel_layout']
                    elif variant == 'source_hash':
                        review['report_sha256'] = '0' * 64
                    elif variant == 'identity_page':
                        rows[0]['page'] = 19
                        rows[0]['evidence_panels'] = {name:page-1 for name,page in rows[0]['evidence_panels'].items()}
                    elif variant == 'address_panel':
                        rows[0]['evidence_panels']['address'] += 1
                    else:
                        pending = next(row for row in rows if row['permit_id']=='BR26-001244')
                        pending['issue_date'] = pending['reported_issue_column_date']
                    target.write_text(json.dumps(review), encoding='utf-8')
                    ledger, opportunities = PermitProgress(), {}
                    with self.assertRaises(ValueError):
                        apply_reviewed_caldwell(root, opportunities, ledger, NOW)
                    self.assertEqual((ledger.permits, ledger.sources, opportunities), ({}, {}, {}))
