from collections import Counter
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from idaho_permits.collectors.caldwell_reviewed import (
    EDITIONS_DIR, JUNE_REPORT_URL, _reviewed_edition, apply_reviewed_caldwell,
)
from idaho_permits.progress import PermitProgress


ROOT = Path(__file__).resolve().parents[1]
JUNE = ROOT / EDITIONS_DIR / "2026-06.json"
REVIEW = json.loads(JUNE.read_bytes())
OBSERVED = datetime.fromisoformat(REVIEW["reviewed_at"])


class CaldwellJuneTest(TestCase):
    def test_full_section_and_original_evidence_survive_replay(self):
        ledger, opportunities = PermitProgress(), {}
        before = (OBSERVED - timedelta(seconds=1)).isoformat()
        apply_reviewed_caldwell(ROOT, opportunities, ledger, before)
        previous, old_leads = dict(ledger.permits), dict(opportunities)
        self.assertEqual(len(previous), 537)
        status = apply_reviewed_caldwell(ROOT, opportunities, ledger, OBSERVED.isoformat())
        self.assertEqual({key: ledger.permits[key] for key in previous}, previous)
        self.assertEqual(opportunities, old_leads)
        self.assertEqual(status["status"], "manual")
        self.assertEqual(status["latest_issued_date"], "2026-11-30")
        self.assertIn("2026-06 (137 building issues from 139 reviewed section rows)", status["note"])
        added = {row["permit_id"]: row for key, row in ledger.permits.items() if key not in previous}
        self.assertEqual(Counter(row["building_subtype"] for row in added.values()),
                         {"single_family": 133, "townhome": 4})
        self.assertNotIn("BR26-000839", added)
        self.assertNotIn("BR26-000767", added)
        self.assertEqual(added["BR26-000637"]["building_subtype"], "townhome")
        self.assertEqual(added["BR26-000700"]["issue_date"], "2026-06-30")
        self.assertEqual(added["BR26-000527"]["issue_date"], "2026-06-01")
        for item in REVIEW["sections"][0]["rows"]:
            if "withheld_reason" in item:
                continue
            record = added[item["permit_id"]]
            page = item["page"]
            self.assertEqual(record["changes"], [])
            self.assertEqual(record["issue_date"], item["issue_date"])
            self.assertEqual(record["source_evidence"]["reported_valuation"], item["valuation_as_printed"])
            self.assertEqual(record["source_evidence"]["caldwell_report_type_url"], f"{JUNE_REPORT_URL}#page={page-41}")
            self.assertEqual(record["source_url"], f"{JUNE_REPORT_URL}#page={page}")
            self.assertEqual(record["source_status_url"], f"{JUNE_REPORT_URL}#page={page+123}")
            self.assertEqual(record["named_parties"][0]["source_url"], record["source_status_url"])
            self.assertEqual(record["field_evidence"]["units"]["source_url"], f"{JUNE_REPORT_URL}#page={page+164}")
        with TemporaryDirectory() as folder:
            path = Path(folder)
            ledger.save(path / "state.json", path / "public.json")
            replay = PermitProgress.load(path / "state.json")
            apply_reviewed_caldwell(ROOT, opportunities, replay, OBSERVED.isoformat())
            self.assertEqual(replay.permits, ledger.permits)

    def test_rejects_shifted_issue_panel_and_review_date_as_issuance(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / JUNE.name
            for invalid in ("issue panel", "review date", "subtotal"):
                with self.subTest(invalid=invalid):
                    report = json.loads(JUNE.read_bytes())
                    section = report["sections"][0]
                    if invalid == "issue panel":
                        section["rows"][0]["evidence_panels"]["issue"] += 1
                    elif invalid == "review date":
                        row = next(row for row in section["rows"] if row["status"] == "Under Review")
                        row["issue_date"] = row["reported_issue_column_date"]
                    else:
                        section["printed_totals"]["valuation"] = "28303263.86"
                    path.write_text(json.dumps(report), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        _reviewed_edition(path, OBSERVED)
