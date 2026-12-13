import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from idaho_permits.collectors.bonner_planning_reviewed import (
    ARCHIVE_FILE, CASE_KEY, DECISION_DAY, DECISION_MINUTES, ISSUER, apply_reviewed_bonner_planning,
)
from idaho_permits.progress import PermitProgress
from idaho_permits.progress_exports import write_progress_exports
from idaho_permits.reporting import reporting_report


REPO = Path(__file__).resolve().parents[1]
REVIEWED_AT = "2026-12-13T05:46:02+00:00"


class BonnerReviewedPlanningTest(TestCase):
    def test_missing_or_wrong_archive_does_not_publish_case(self):
        ledger = PermitProgress()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertIsNone(apply_reviewed_bonner_planning(root, ledger, REVIEWED_AT))
            archive = root / ARCHIVE_FILE
            archive.parent.mkdir()
            wrong = json.loads((REPO / ARCHIVE_FILE).read_text(encoding="utf-8"))
            wrong["case_id"] = "S0003-26"
            archive.write_text(json.dumps(wrong), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "verified scope"):
                apply_reviewed_bonner_planning(root, ledger, REVIEWED_AT)
            self.assertEqual((ledger.permits, ledger.sources), ({}, {}))

    def test_single_case_replays_without_widening_scope_or_claiming_issuance(self):
        ledger = PermitProgress()
        self.assertIsNone(apply_reviewed_bonner_planning(REPO, ledger, "2026-12-13T05:46:01+00:00"))
        self.assertFalse(ledger.permits)
        status = apply_reviewed_bonner_planning(REPO, ledger, REVIEWED_AT)
        self.assertEqual(list(ledger.permits), [CASE_KEY])
        row = ledger.permits[CASE_KEY]
        self.assertEqual((row["stage"], row["record_kind"], row["review_date"]),
                         ("planning", "planning", DECISION_DAY))
        self.assertIsNone(row["issued_flag"])
        self.assertIsNone(row["issue_date"])
        self.assertEqual(row["source_status_url"], DECISION_MINUTES + "#page=8")
        self.assertIn("22 residential lots", row["source_status"])
        reviewed = row["matched_case_evidence"]
        self.assertEqual([(party["name"], party["source_role"]) for party in reviewed["named_parties"]], [
            ("NICD Development, LLC", "Applicant"),
            ("NICD Development, LLC", "Landowner"),
            ("Whiskey Rock Planning + Consulting", "Project Representative"),
        ])
        self.assertEqual(len(reviewed["documents"]), 6)
        self.assertTrue(any(doc["source_url"] == DECISION_MINUTES + "#page=8"
                            and doc["document_date"] == DECISION_DAY for doc in reviewed["documents"]))
        self.assertNotIn("units", row)
        self.assertEqual([agenda["meeting_date"] for agenda in row["source_evidence"]["planning_agendas"]],
                         ["2026-08-27", "2026-11-17", "2026-12-03"])

        with TemporaryDirectory() as directory:
            root = Path(directory)
            canonical = root / "history.json"
            public = root / "public"
            progress_path = public / "data" / "permit-progress.json"
            ledger.save(canonical, progress_path)
            reloaded = PermitProgress.load(canonical)
            later = "2026-12-13T06:17:03+00:00"
            self.assertEqual(apply_reviewed_bonner_planning(REPO, reloaded, later), status)
            self.assertEqual(reloaded.permits, ledger.permits)
            self.assertEqual(reloaded.sources, ledger.sources)
            self.assertEqual(reloaded.permits[CASE_KEY]["changes"], [])
            reporting = reporting_report([status], {}, [], set(), {}, later)
            data = public / "data"
            (data / "sources.json").write_text("{}", encoding="utf-8")
            write_progress_exports(public, reloaded, [status], reporting, later)
            [planning] = json.loads((data / "planning.json").read_text(encoding="utf-8"))["planning"]
            self.assertEqual(planning["key"], CASE_KEY)
            with (data / "planning.csv").open(newline="", encoding="utf-8") as file:
                [exported] = list(csv.DictReader(file))
            self.assertEqual(json.loads(exported["source_evidence"]), row["source_evidence"])
            self.assertEqual(exported["issue_date"], "")
            self.assertEqual(json.loads(exported["matched_case_evidence"]), reviewed)
            self.assertEqual(planning["matched_case_evidence"], reviewed)
            with (data / "permit-progress.csv").open(newline="", encoding="utf-8") as file:
                self.assertEqual(list(csv.DictReader(file)), [])
            self.assertEqual(json.loads((data / "permit-events.json").read_text(encoding="utf-8"))["events"], [])
            with (data / "source-health.csv").open(newline="", encoding="utf-8") as file:
                [health] = [row for row in csv.DictReader(file) if row["issuer"] == ISSUER]
            self.assertEqual((health["record_kind"], health["status"], health["latest_official_record_date"]),
                             ("planning", "manual", DECISION_DAY))
            self.assertEqual((health["last_attempt_at"], health["last_successful_refresh"]), (REVIEWED_AT, ""))
            self.assertEqual((health["coverage_start"], health["coverage_end"]), ("", ""))
            self.assertFalse((data / "scout-bonner-county.json").exists())
