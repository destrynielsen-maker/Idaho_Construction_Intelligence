from collections import Counter
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from idaho_permits.collectors.caldwell_reviewed import (
    ARCHIVE_FILE, EDITIONS_DIR, SUPPLEMENT_FILE, apply_reviewed_caldwell,
    reviewed_new_residential_use,
)
from idaho_permits.progress import PermitProgress


REPO = Path(__file__).resolve().parents[1]
JULY = Path(EDITIONS_DIR) / '2026-07.json'
AUGUST = Path(EDITIONS_DIR) / '2026-08.json'
MANIFEST = json.loads((REPO / JULY).read_bytes())
REVIEWED_AT = MANIFEST['reviewed_at']


class CaldwellJulyEditionTest(TestCase):
    def test_preserves_existing_editions_and_the_exact_july_issue_facts(self):
        ledger, opportunities = PermitProgress(), {}
        prior_time = (datetime.fromisoformat(REVIEWED_AT) - timedelta(seconds=1)).isoformat()
        with patch('socket.socket.connect', side_effect=AssertionError('manual archive attempted network')):
            prior_status = apply_reviewed_caldwell(REPO, opportunities, ledger, prior_time)
            existing = dict(ledger.permits)
            previous_opportunities = dict(opportunities)
            self.assertEqual(prior_status['progress_retained_records'], 411)
            status = apply_reviewed_caldwell(REPO, opportunities, ledger, REVIEWED_AT)
        self.assertEqual({key: ledger.permits[key] for key in existing}, existing)
        self.assertEqual(opportunities, previous_opportunities)
        added = {key: row for key, row in ledger.permits.items() if key not in existing}
        self.assertEqual(len(added), 126)
        self.assertEqual(Counter(row['building_subtype'] for row in added.values()), Counter(single_family=119, townhome=7))
        self.assertTrue(all(row['units'] == 1 and row['issued_flag'] and row['changes'] == []
                            for row in added.values()))
        self.assertEqual((status['latest_issued_date'], status['progress_retained_records'], status['records_seen']),
                         ('2026-11-30', 537, 584))
        self.assertIn('2026-07 (126 building issues from 136 reviewed section rows)', status['note'])

        final = added['ID:CALDWELL:BR26-000961']
        self.assertEqual((final['issue_date'], final['address'], final['valuation'], final['units']),
                         ('2026-07-31','11310 ROCK FACE LOOP',207786,1))
        self.assertTrue(final['source_url'].endswith('#page=24'))
        self.assertTrue(final['source_status_url'].endswith('#page=96'))
        self.assertTrue(final['field_evidence']['address']['source_url'].endswith('#page=48'))
        self.assertTrue(final['field_evidence']['units']['source_url'].endswith('#page=120'))
        self.assertTrue(final['field_evidence']['valuation']['source_url'].endswith('#page=144'))
        self.assertEqual(final['source_evidence']['caldwell_report_structure_as_printed'], 'Single Family Dwellin')
        self.assertEqual(final['source_evidence']['caldwell_reported_square_feet'], '3206')
        self.assertEqual(final['source_evidence']['reported_valuation'], '207786')

        for permit, date in [('BR26-000853','2026-07-07'), ('BR26-000832','2026-07-10')]:
            lot_first = added[f'ID:CALDWELL:{permit}']
            self.assertEqual((lot_first['issue_date'], lot_first['building_subtype'], lot_first['work_scope']),
                             (date,'single_family','new_construction'))
            self.assertIsNone(reviewed_new_residential_use(lot_first['project_name'], 'Single Family Dwelling'))

        [section] = MANIFEST['sections']
        self.assertEqual(section['printed_totals'], {'records':136,'units':136,'square_feet':356867,
                                                    'valuation':'27024450.66','fees':'3169666.26'})
        held = [row for row in section['rows'] if row.get('withheld_reason')]
        self.assertEqual(Counter(row['withheld_kind'] for row in held), {
            'revision_or_routing':7,'accessory_dwelling_scope':1,'non_issued_status':2,
        })
        self.assertTrue(all('ID:CALDWELL:'+row['permit_id'] not in ledger.permits for row in held))
        approvals = {row['permit_id']:(row['issue_date'],row['reported_issue_column_date'])
                     for row in held if row['status']=='Approved'}
        self.assertEqual(approvals, {'BR26-000974':(None,'2026-07-17'), 'BR26-000982':(None,'2026-07-17')})

        with TemporaryDirectory() as directory:
            path = Path(directory)
            ledger.save(path/'canonical.json', path/'public.json')
            reloaded = PermitProgress.load(path/'canonical.json')
            self.assertEqual(apply_reviewed_caldwell(REPO, opportunities, reloaded, REVIEWED_AT), status)
            self.assertEqual(reloaded.permits, ledger.permits)

    def test_invalid_layout_or_approval_evidence_fails_before_mutation(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for relative in (ARCHIVE_FILE, SUPPLEMENT_FILE):
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((REPO / relative).read_bytes())
            target = root / JULY
            target.parent.mkdir()
            for mutation in ('layout', 'panel', 'approval_event', 'untyped_approval'):
                with self.subTest(mutation=mutation):
                    report = json.loads((REPO/JULY).read_bytes())
                    rows = report['sections'][0]['rows']
                    if mutation=='layout':
                        report['panel_layout'] = 'august-2026-six-panel'
                    elif mutation=='panel':
                        rows[0]['evidence_panels']['status'] += 1
                    else:
                        approved = next(row for row in rows if row['status']=='Approved')
                        if mutation=='approval_event':
                            approved['issue_date'] = approved['reported_issue_column_date']
                        else:
                            del approved['withheld_kind']
                    target.write_text(json.dumps(report), encoding='utf-8')
                    ledger, opportunities = PermitProgress(), {}
                    with self.assertRaises(ValueError):
                        apply_reviewed_caldwell(root, opportunities, ledger, REVIEWED_AT)
                    self.assertEqual((ledger.permits, ledger.sources, opportunities), ({},{},{}))

            target = root / AUGUST
            (root/JULY).unlink()
            report = json.loads((REPO/AUGUST).read_bytes())
            approved = next(row for row in report['sections'][0]['rows'] if row['status']=='Under Review')
            approved['status']='Approved'
            target.write_text(json.dumps(report),encoding='utf-8')
            ledger, opportunities = PermitProgress(), {}
            with self.assertRaisesRegex(ValueError, 'source status validation'):
                apply_reviewed_caldwell(root, opportunities, ledger, REVIEWED_AT)
            self.assertEqual((ledger.permits, ledger.sources, opportunities), ({},{},{}))
