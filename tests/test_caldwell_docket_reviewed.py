import csv
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from idaho_permits.collectors.caldwell_docket_reviewed import (
    ARCHIVE_FILE, DOCKET_URL, HEARING_DAY, REVIEWED_AT, SOURCE, apply_reviewed_caldwell_docket,
)
from idaho_permits.progress import PermitProgress
from idaho_permits.progress_exports import write_progress_exports
from idaho_permits.reporting import reporting_report


REPO = Path(__file__).resolve().parents[1]
LATER = "2026-12-17T16:53:00+00:00"
COMPASS = "COMPASS Development Review"
EXPECTED_IDS = {"ANN26-000019", "SPP26-000017", "ANN26-000017", "SPP26-000014"}


class CaldwellReviewedHearingDocketTest(TestCase):
    def test_offline_replay_exports_four_cases_as_two_planning_proposals(self):
        progress = PermitProgress()
        with patch("socket.socket.connect", side_effect=AssertionError("Docket replay must stay offline")):
            status = apply_reviewed_caldwell_docket(REPO, progress, LATER)
        self.assertEqual(status["records_seen"], 4)
        self.assertEqual(status["latest_planning_date"], HEARING_DAY)
        self.assertEqual({row["permit_id"] for row in progress.permits.values()}, EXPECTED_IDS)
        self.assertEqual({row["project_name"] for row in progress.permits.values()},
                         {"Cope Ridge Subdivision", "Montana Ridge Subdivision"})
        for row in progress.permits.values():
            self.assertEqual((row["record_kind"], row["stage"], row["changes"]), ("planning", "planning", []))
            self.assertEqual(row["source_status_url"], f"{DOCKET_URL}#page=2")
            self.assertIsNone(row["issue_date"])
            self.assertIsNone(row["review_date"])
            self.assertIsNone(row["issued_flag"])
            self.assertIsNone(row["received_date"])
            self.assertNotIn("units", row)
        cope = progress.permits["ID:CALDWELL:SPP26-000017"]
        montana = progress.permits["ID:CALDWELL:SPP26-000014"]
        self.assertIn("80 single-family buildable lots", cope["source_evidence"]["caldwell_planning_description"])
        self.assertIn("35 detached and 22 attached", montana["source_evidence"]["caldwell_planning_description"])
        self.assertEqual(cope["source_evidence"]["pdf_page"], "11")
        self.assertEqual(montana["source_evidence"]["pdf_page"], "304")

        with TemporaryDirectory() as folder:
            root = Path(folder)
            public = root / "public"
            data = public / "data"
            canonical = root / "history.json"
            progress.save(canonical, data / "permit-progress.json")
            restored = PermitProgress.load(canonical)
            self.assertEqual(apply_reviewed_caldwell_docket(REPO, restored, LATER), status)
            self.assertEqual(restored.permits, progress.permits)
            self.assertEqual(restored.sources, progress.sources)
            (data / "sources.json").write_text("{}", encoding="utf-8")
            reporting = reporting_report([status], {}, [], set(), {}, LATER)
            write_progress_exports(public, restored, [status], reporting, LATER)
            projected = json.loads((data / "planning.json").read_text(encoding="utf-8"))["planning"]
            with (data / "planning.csv").open(encoding="utf-8", newline="") as file:
                tabular = {row["permit_id"]: row for row in csv.DictReader(file)}
            self.assertEqual(set(tabular), {row["permit_id"] for row in projected})
            for row in projected:
                control = tabular[row["permit_id"]]
                self.assertEqual(control["source_status"], row["source_status"])
                self.assertEqual(control["source_url"], row["source_url"])
                self.assertEqual(json.loads(control["source_evidence"]), row["source_evidence"])
                self.assertEqual(control["issue_date"], "")
            with (data / "permit-progress.csv").open(encoding="utf-8", newline="") as file:
                self.assertEqual(list(csv.DictReader(file)), [])
            with (data / "source-health.csv").open(encoding="utf-8", newline="") as file:
                [health] = [row for row in csv.DictReader(file) if row["source_name"] == SOURCE]
            self.assertEqual((health["status"], health["record_kind"], health["last_successful_refresh"]),
                             ("manual", "planning", ""))

    def test_other_source_observation_for_same_case_is_preserved(self):
        progress = PermitProgress()
        public_url = "https://compassidaho.org/developmenttracking/"
        case = {"state": "ID", "issuer": "Caldwell", "permit_id": "ANN26-000017",
                "record_kind": "planning", "stage": "planning", "source_status": "Approved",
                "source_url": public_url}
        compass_key = ("ID", "CALDWELL", COMPASS)
        progress.observe(COMPASS, public_url, [case], "2026-12-15T16:53:00+00:00")
        previous_row = deepcopy(progress.permits["ID:CALDWELL:ANN26-000017"])
        previous_source = deepcopy(progress.sources[compass_key])
        status = apply_reviewed_caldwell_docket(REPO, progress, LATER)
        self.assertEqual(status["records_seen"], 3)
        self.assertEqual(progress.permits["ID:CALDWELL:ANN26-000017"], previous_row)
        self.assertEqual(progress.sources[compass_key], previous_source)

    def test_unreviewed_packet_does_not_modify_the_ledger(self):
        progress = PermitProgress()
        archive = json.loads((REPO / ARCHIVE_FILE).read_text(encoding="utf-8"))
        archive["projects"][1]["case_ids"][0] = "ANN26-000018"
        with TemporaryDirectory() as folder:
            root = Path(folder)
            manifest = root / ARCHIVE_FILE
            manifest.parent.mkdir(parents=True)
            manifest.write_text(json.dumps(archive), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "reviewed cases"):
                apply_reviewed_caldwell_docket(root, progress, REVIEWED_AT)
        self.assertEqual((progress.permits, progress.sources), ({}, {}))
