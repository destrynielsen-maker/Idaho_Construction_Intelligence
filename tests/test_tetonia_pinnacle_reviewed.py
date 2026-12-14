import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from idaho_permits.collectors.tetonia_pinnacle_reviewed import (
    ARCHIVE, CASE_KEY, NOTICE, NOTICE_DAY, REVIEWED_AT, SCHEDULED_HEARING_DAY, SOURCE, apply_reviewed_tetonia_planning,
)
from idaho_permits.progress import PermitProgress
from idaho_permits.progress_exports import write_progress_exports
from idaho_permits.reporting import reporting_report


REPO = Path(__file__).resolve().parents[1]


class TetoniaPinnaclePlanningTest(TestCase):
    def test_other_roots_and_mismatched_archives_cannot_add_tetonia_records(self):
        ledger = PermitProgress()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertIsNone(apply_reviewed_tetonia_planning(root, ledger, REVIEWED_AT))
            manifest = root / ARCHIVE
            manifest.parent.mkdir()
            invalid = json.loads((REPO / ARCHIVE).read_text(encoding="utf-8"))
            invalid["case_id"] = "SUB2025-1"
            manifest.write_text(json.dumps(invalid), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "exact case and document evidence"):
                apply_reviewed_tetonia_planning(root, ledger, REVIEWED_AT)
        self.assertEqual((ledger.permits, ledger.sources), ({}, {}))

    def test_reviewed_city_notice_replays_separately_from_issued_permits(self):
        ledger = PermitProgress()
        self.assertIsNone(apply_reviewed_tetonia_planning(REPO, ledger, "2026-12-14T02:30:52+00:00"))
        status = apply_reviewed_tetonia_planning(REPO, ledger, REVIEWED_AT)
        self.assertEqual(list(ledger.permits), [CASE_KEY])
        row = ledger.permits[CASE_KEY]
        self.assertEqual((row["record_kind"], row["stage"]), ("planning", "planning"))
        self.assertIsNone(row["issued_flag"])
        self.assertIsNone(row["issue_date"])
        self.assertIsNone(row["review_date"])
        self.assertIsNone(row["review_result"])
        self.assertNotIn("units", row)
        self.assertEqual((row["city"], row["county"], row["jobsite_area"]), ("Tetonia", "Teton", "municipal"))
        self.assertEqual(row["source_status_url"], NOTICE)
        evidence = row["matched_case_evidence"]
        self.assertEqual((evidence["official_case_ids"], evidence["parcel_id"]), (["SUB2025-3"], "RPC00000291201"))
        self.assertEqual((evidence["notice_date"], evidence["scheduled_hearing_date"]),
                         (NOTICE_DAY, SCHEDULED_HEARING_DAY))
        self.assertEqual(evidence["proposed_lots_by_type"], {"single_family": 90, "townhouse": 60})
        self.assertEqual(evidence["proposed_lots"], sum(evidence["proposed_lots_by_type"].values()))
        self.assertEqual(evidence["documents"][0]["source_url"], NOTICE)
        self.assertTrue(all("Valley Signal archive" in document["label"] for document in evidence["documents"][1:]))

        with TemporaryDirectory() as directory:
            root = Path(directory)
            data = root / "public" / "data"
            history = root / "history.json"
            ledger.save(history, data / "permit-progress.json")
            reloaded = PermitProgress.load(history)
            later = "2026-12-15T13:45:00+00:00"
            self.assertEqual(apply_reviewed_tetonia_planning(REPO, reloaded, later), status)
            self.assertEqual(reloaded.permits, ledger.permits)
            self.assertEqual(reloaded.sources, ledger.sources)
            self.assertEqual(reloaded.permits[CASE_KEY]["changes"], [])
            reporting = reporting_report([status], {}, [], set(), {}, later)
            (data / "sources.json").write_text("{}", encoding="utf-8")
            write_progress_exports(root / "public", reloaded, [status], reporting, later)
            [planning] = json.loads((data / "planning.json").read_text(encoding="utf-8"))["planning"]
            self.assertEqual((planning["key"], planning["matched_case_evidence"]), (CASE_KEY, evidence))
            with (data / "planning.csv").open(newline="", encoding="utf-8") as file:
                [exported] = list(csv.DictReader(file))
            self.assertEqual(json.loads(exported["matched_case_evidence"]), evidence)
            self.assertEqual(exported["issue_date"], "")
            with (data / "permit-progress.csv").open(newline="", encoding="utf-8") as file:
                self.assertEqual(list(csv.DictReader(file)), [])
            with (data / "source-health.csv").open(newline="", encoding="utf-8") as file:
                [health] = [entry for entry in csv.DictReader(file) if entry["source_name"] == SOURCE]
            self.assertEqual((health["record_kind"], health["status"]), ("planning", "manual"))
            self.assertEqual(health["latest_official_record_date"], NOTICE_DAY)
            self.assertEqual((health["last_attempt_at"], health["last_successful_refresh"]), (REVIEWED_AT, ""))
