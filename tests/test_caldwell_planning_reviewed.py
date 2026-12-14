import csv
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from idaho_permits.collectors.caldwell_planning_reviewed import (
    ARCHIVE_FILE, SOURCE, apply_reviewed_caldwell_planning,
)
from idaho_permits.progress import PermitProgress
from idaho_permits.progress_exports import write_progress_exports
from idaho_permits.reporting import reporting_report


REPO = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((REPO / ARCHIVE_FILE).read_text(encoding="utf-8"))
REVIEWED_AT = MANIFEST["reviewed_at"]
LATER = (datetime.fromisoformat(REVIEWED_AT) + timedelta(days=1)).isoformat()


class CaldwellReviewedPlanningTest(TestCase):
    def test_exact_cases_are_replayed_only_in_planning_exports(self):
        ledger = PermitProgress()
        with patch('socket.socket.connect', side_effect=AssertionError('Review must replay offline')):
            status = apply_reviewed_caldwell_planning(REPO, ledger, REVIEWED_AT)
        self.assertEqual((len(ledger.permits), status["latest_planning_date"]), (11, "2026-10-27"))
        approved = ledger.permits["ID:CALDWELL:SSP26-000001"]
        under_review = ledger.permits["ID:CALDWELL:SFP26-000029"]
        self.assertEqual((approved["source_status"], under_review["source_status"]), ("Approved", "Under Review"))
        self.assertEqual(under_review["source_evidence"]["caldwell_planning_case_date"], "2026-10-27")
        self.assertIn("2 total dwelling units", approved["source_evidence"]["caldwell_planning_description"])
        for row in ledger.permits.values():
            self.assertEqual((row["record_kind"], row["stage"], row["changes"]), ("planning", "planning", []))
            self.assertIsNone(row["issued_flag"])
            self.assertIsNone(row["issue_date"])
            self.assertIsNone(row["review_date"])
            self.assertNotIn("units", row)

        with TemporaryDirectory() as directory:
            root = Path(directory)
            data = root / "public" / "data"
            history = root / "history.json"
            ledger.save(history, data / "permit-progress.json")
            reloaded = PermitProgress.load(history)
            self.assertEqual(apply_reviewed_caldwell_planning(REPO, reloaded, LATER), status)
            self.assertEqual(reloaded.permits, ledger.permits)
            self.assertEqual(reloaded.sources, ledger.sources)
            reporting = reporting_report([status], {}, [], set(), {}, LATER)
            (data / "sources.json").write_text("{}", encoding="utf-8")
            write_progress_exports(root / "public", reloaded, [status], reporting, LATER)
            plan = json.loads((data / "planning.json").read_text(encoding="utf-8"))["planning"]
            self.assertEqual({row["key"] for row in plan}, set(ledger.permits))
            with (data / "planning.csv").open(newline="", encoding="utf-8") as file:
                exported = {row["key"]: row for row in csv.DictReader(file)}
            self.assertEqual(set(exported), set(ledger.permits))
            for row in plan:
                csv_record = exported[row["key"]]
                self.assertEqual(json.loads(csv_record["source_evidence"]), row["source_evidence"])
                self.assertEqual(csv_record["source_status"], row["source_status"])
                self.assertEqual(csv_record["issue_date"], "")
            with (data / "permit-progress.csv").open(newline="", encoding="utf-8") as file:
                self.assertEqual(list(csv.DictReader(file)), [])
            self.assertFalse((data / "scout-caldwell.json").exists())
            with (data / "source-health.csv").open(newline="", encoding="utf-8") as file:
                [health] = [row for row in csv.DictReader(file) if row["source_name"] == SOURCE]
            self.assertEqual((health["record_kind"], health["status"]), ("planning", "manual"))
            self.assertEqual((health["latest_official_record_date"], health["last_successful_refresh"]),
                             ("2026-10-27", ""))

    def test_bad_section_subtotal_cannot_mutate_the_ledger(self):
        ledger = PermitProgress()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertIsNone(apply_reviewed_caldwell_planning(root, ledger, REVIEWED_AT))
            wrong = json.loads((REPO / ARCHIVE_FILE).read_text(encoding="utf-8"))
            wrong["rows"][0]["fees_as_printed"] = "1097.01"
            archive = root / ARCHIVE_FILE
            archive.parent.mkdir(parents=True)
            archive.write_text(json.dumps(wrong), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "printed scope"):
                apply_reviewed_caldwell_planning(root, ledger, REVIEWED_AT)
        self.assertEqual((ledger.permits, ledger.sources), ({}, {}))
