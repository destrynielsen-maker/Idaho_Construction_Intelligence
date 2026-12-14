import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from idaho_permits.collectors.post_falls_maplewood_reviewed import (
    ARCHIVE, CASE_KEY, NOTICE_DAY, REVIEWED_AT, SCHEDULED_HEARING_DAY, SOURCE, apply_reviewed_maplewood_planning,
)
from idaho_permits.progress import PermitProgress
from idaho_permits.progress_exports import write_progress_exports
from idaho_permits.reporting import reporting_report


REPO = Path(__file__).resolve().parents[1]


class MaplewoodPlanningTest(TestCase):
    def test_unrelated_roots_and_unverified_archives_do_not_publish_case(self):
        ledger = PermitProgress()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertIsNone(apply_reviewed_maplewood_planning(root, ledger, REVIEWED_AT))
            archive = root / ARCHIVE
            archive.parent.mkdir()
            archive.write_text('{"schema_version":1,"case_ids":["ANNX-26-14"]}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "exact case and document evidence"):
                apply_reviewed_maplewood_planning(root, ledger, REVIEWED_AT)
        self.assertEqual((ledger.permits, ledger.sources), ({}, {}))

    def test_reviewed_notice_replays_once_and_stays_out_of_issued_exports(self):
        ledger = PermitProgress()
        self.assertIsNone(apply_reviewed_maplewood_planning(REPO, ledger, "2026-12-14T00:31:59+00:00"))
        self.assertEqual(ledger.permits, {})
        status = apply_reviewed_maplewood_planning(REPO, ledger, REVIEWED_AT)
        self.assertEqual(list(ledger.permits), [CASE_KEY])
        row = ledger.permits[CASE_KEY]
        self.assertEqual((row["record_kind"], row["stage"]), ("planning", "planning"))
        self.assertIsNone(row["issued_flag"])
        self.assertIsNone(row["issue_date"])
        self.assertIsNone(row["review_date"])
        self.assertIsNone(row["review_result"])
        self.assertNotIn("city", row)
        self.assertNotIn("units", row)
        details = row["matched_case_evidence"]
        self.assertEqual(details["official_case_ids"], ["SUBD-26-7", "ANNX-26-14"])
        self.assertEqual((details["notice_date"], details["scheduled_hearing_date"]),
                         (NOTICE_DAY, SCHEDULED_HEARING_DAY))
        self.assertEqual(details["proposed_lots"], 28)
        self.assertEqual([(p["name"], p["source_role"]) for p in details["named_parties"]],
                         [("Chubbs LLC", "Owner"), ("Whipple Consulting Engineers", "Applicant")])
        self.assertEqual(len(details["documents"]), 4)

        with TemporaryDirectory() as directory:
            root = Path(directory)
            data = root / "public" / "data"
            history = root / "history.json"
            ledger.save(history, data / "permit-progress.json")
            reloaded = PermitProgress.load(history)
            later = "2026-12-15T13:45:00+00:00"
            self.assertEqual(apply_reviewed_maplewood_planning(REPO, reloaded, later), status)
            self.assertEqual(reloaded.permits, ledger.permits)
            self.assertEqual(reloaded.sources, ledger.sources)
            self.assertEqual(reloaded.permits[CASE_KEY]["changes"], [])
            reporting = reporting_report([status], {}, [], set(), {}, later)
            (data / "sources.json").write_text("{}", encoding="utf-8")
            write_progress_exports(root / "public", reloaded, [status], reporting, later)

            [planning] = json.loads((data / "planning.json").read_text(encoding="utf-8"))["planning"]
            self.assertEqual((planning["key"], planning["matched_case_evidence"]), (CASE_KEY, details))
            with (data / "planning.csv").open(newline="", encoding="utf-8") as file:
                [planning_csv] = list(csv.DictReader(file))
            self.assertEqual(json.loads(planning_csv["matched_case_evidence"]), details)
            self.assertEqual(planning_csv["issue_date"], "")
            with (data / "permit-progress.csv").open(newline="", encoding="utf-8") as file:
                self.assertEqual(list(csv.DictReader(file)), [])
            with (data / "source-health.csv").open(newline="", encoding="utf-8") as file:
                [health] = [entry for entry in csv.DictReader(file) if entry["source_name"] == SOURCE]
            self.assertEqual((health["record_kind"], health["status"]), ("planning", "manual"))
            self.assertEqual(health["latest_official_record_date"], NOTICE_DAY)
            self.assertEqual((health["last_attempt_at"], health["last_successful_refresh"]), (REVIEWED_AT, ""))
