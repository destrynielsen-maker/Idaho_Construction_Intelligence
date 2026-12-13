import csv
from datetime import datetime
import json
from pathlib import Path
from shutil import copy, copytree
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from xml.etree import ElementTree

from idaho_permits.collectors.caldwell_reviewed import ARCHIVE_FILE, COLLECTOR, REPORT_URL, SOURCE, SUPPLEMENT_FILE, apply_reviewed_caldwell
from idaho_permits.progress import PermitProgress


REPO = Path(__file__).resolve().parents[1]
REVIEWED = "2026-12-13T03:42:34+00:00"
RUNS = ("2026-12-13T03:50:00+00:00", "2026-12-13T04:50:00+00:00")
EVIDENCE = f"{REPORT_URL}#page=16"
ISSUES = {
    "ID:CALDWELL:BR26-001353": ("2026-11-02", "2817 Martin ST", "154990"),
    "ID:CALDWELL:BR26-001354": ("2026-11-02", "808 Proclamation AVE", "17390"),
    "ID:CALDWELL:BR26-001369": ("2026-11-02", "3313 Tekulve ST", "210995.23"),
    "ID:CALDWELL:BR26-001371": ("2026-11-02", "3318 Tekulve ST", "162219.91"),
    "ID:CALDWELL:BR26-001382": ("2026-11-02", "4417 Tropic WAY", "368872.5"),
    "ID:CALDWELL:BR26-001413": ("2026-11-04", "11334 CARIBOU RIDGE DR", "256502.47"),
}
CONTRACTORS = {
    "ID:CALDWELL:BR26-001353": "COREY BARTON HOMES INC",
    "ID:CALDWELL:BR26-001354": "COREY BARTON HOMES INC",
    "ID:CALDWELL:BR26-001369": "Hayden homes, LLC",
    "ID:CALDWELL:BR26-001371": "Hayden homes, LLC",
    "ID:CALDWELL:BR26-001382": "(TH Construction LLC) DBA Tresidio Homes",
    "ID:CALDWELL:BR26-001413": "KB Home Idaho LLC",
}


def expected_parties(key):
    return [{"name": CONTRACTORS[key], "role": "contractor", "source_role": "Contractor", "source_url": EVIDENCE}]


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def keyed_rows(path):
    return {row["key"]: row for row in read_json(path)["permits"]}


def feed_items(directory):
    return {
        path.name: {item.findtext("guid"): (item.findtext("pubDate"), item.findtext("link"))
                    for item in ElementTree.parse(path).findall("./channel/item")}
        for path in directory.glob("*.xml")
    }


class CaldwellReviewedTest(TestCase):
    def test_exact_selected_rows_and_fixed_partial_review(self):
        permits, ledger = {}, PermitProgress()
        self.assertIsNone(apply_reviewed_caldwell(REPO, permits, ledger, "2026-12-12T11:00:00+00:00"))
        self.assertEqual((permits, ledger.permits, ledger.sources), ({}, {}, {}))
        for run_at in RUNS:
            status = apply_reviewed_caldwell(REPO, permits, ledger, run_at)
            self.assertEqual((status["source"], status["status"], status["manual_review_at"], status["progress_complete"]),
                             (COLLECTOR, "manual", REVIEWED, False))
            self.assertEqual((status["progress_issuer"], status["records_seen"], status["latest_issued_date"]),
                             ("Caldwell", 6, "2026-11-04"))
            self.assertIn("next December edition", status["note"])
            self.assertEqual(set(permits), set(ISSUES))
            for key, (issue, address, printed_value) in ISSUES.items():
                permit, row = permits[key], ledger.permits[key]
                self.assertEqual((permit.issued_date, permit.address, permit.valuation, permit.units),
                                 (issue, address, float(printed_value), 1))
                self.assertEqual((permit.raw["source_valuation"], permit.city, permit.contractor),
                                 (printed_value, "Caldwell", CONTRACTORS[key]))
                self.assertEqual(row["named_parties"], expected_parties(key))
                self.assertEqual((permit.source_name, permit.source_url, permit.classification, permit.first_seen_at),
                                 (SOURCE, EVIDENCE, "SINGLE_FAMILY", REVIEWED))
                self.assertEqual((row["record_kind"], row["stage"], row["issued_flag"], row["issue_date"]),
                                 ("building_permit", "issued", True, issue))
                self.assertEqual((row["address"], row["units"], row["valuation"], row["city"], row["county"],
                                  row["jobsite_area"]), (address, 1, float(printed_value), "Caldwell", "Canyon", "municipal"))
                for field in ("address", "units", "valuation"):
                    self.assertEqual(row["field_evidence"][field], {
                        "source_name": SOURCE, "source_url": EVIDENCE, "basis": "source_reported",
                    })
                self.assertEqual((row["source_url"], row["inspection_status"], row["last_observed_at"], row["changes"]),
                                 (EVIDENCE, "unknown", REVIEWED, []))
                self.assertEqual(row["source_evidence"], {
                    "pdf_page": "16",
                    "pdf_sha256": "209792c1b77d6e3727f543d252cb329f0f672854def74ee2390d77c56e67d9e3",
                })
            source, = ledger.sources.values()
            self.assertEqual((source["coverage_start"], source["coverage_end"], source["last_successful_refresh"],
                              source["latest_official_record_date"]), (None, None, None, "2026-11-04"))

    def test_supplement_keeps_the_printed_structure_type_and_held_rows_separate(self):
        review = read_json(REPO / SUPPLEMENT_FILE)
        permits, ledger = {}, PermitProgress()
        observed = review["reviewed_at"]
        status = apply_reviewed_caldwell(REPO, permits, ledger, observed)
        self.assertEqual((status["records_seen"], status["qualifying_records"], status["latest_issued_date"]),
                         (99, 60, "2026-11-30"))
        self.assertEqual((status["status"], status["progress_complete"]), ("manual", False))
        self.assertEqual(len(permits), 60)
        self.assertEqual(len(ledger.permits), 90)
        self.assertEqual(status["progress_retained_records"], 90)
        townhome = ledger.permits["ID:CALDWELL:BR26-001338"]
        self.assertEqual((townhome["building_subtype"], townhome["work_scope"], townhome["issued_flag"],
                          townhome["source_evidence"]["permit_type"]), ("townhome", "new_construction", True, "Townhome"))
        self.assertNotIn(townhome["key"], permits)
        party, = townhome["named_parties"]
        self.assertEqual((party["role"], party["source_role"], party["source_url"]),
                         ("contractor", "Contractor", townhome["source_url"]))
        for row in review["withheld"]:
            self.assertNotIn(f'ID:CALDWELL:{row["permit_id"]}', ledger.permits)
        utility = ledger.permits["ID:CALDWELL:BC26-000127"]
        self.assertEqual((utility["address"], utility["work_scope"], utility["building_subtype"]),
                         ("Hoshaw Subdivision", "utility_structure", "accessory_other"))
        for record in review["secondary_issues"]:
            key = "ID:CALDWELL:" + record["permit_id"]
            row = ledger.permits[key]
            self.assertNotIn(key, permits)
            self.assertNotIn("units", row)
            self.assertEqual((row["stage"], row["issue_date"], row["issued_flag"]),
                             ("issued", record["issue_date"], True))
            self.assertEqual((row["building_subtype"], row["work_scope"]), tuple(record["reviewed_classification"]))
        solar = ledger.permits["ID:CALDWELL:BR26-001415"]
        self.assertEqual((solar["work_scope"], solar["source_evidence"]["caldwell_reported_units"]),
                         ("trade_work", "17"))
        self.assertEqual(len(ledger.permits["ID:CALDWELL:BR26-001478"]["evidence_conflicts"]), 1)

        old = ledger.permits["ID:CALDWELL:BR26-001382"]
        self.assertEqual((old["last_observed_at"], old["building_subtype"], old["work_scope"], old["changes"]),
                         (REVIEWED, "single_family", "new_construction", []))
        self.assertEqual(old["named_parties"], expected_parties(old["key"]))
        final = ledger.permits["ID:CALDWELL:BR26-001500"]
        self.assertEqual((final["issue_date"], final["address"], final["source_url"]),
                         ("2026-11-30", "13376 Dentata ST", f"{REPORT_URL}#page=18"))

        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "ledger.json"
            ledger.save(path, root / "public.json")
            restored = PermitProgress.load(path)
            apply_reviewed_caldwell(REPO, permits, restored, observed)
            self.assertEqual(restored.permits, ledger.permits)
            self.assertEqual(restored.sources, ledger.sources)

    def test_supplement_rejects_duplicate_or_changed_review_before_publication(self):
        review = read_json(REPO / SUPPLEMENT_FILE)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "data").mkdir()
            copy(REPO / ARCHIVE_FILE, root / ARCHIVE_FILE)
            for field, value in (("permit_id", "BR26-001382"), ("square_feet", 10),
                                 ("building_subtype", "single_family")):
                with self.subTest(field=field):
                    bad = read_json(REPO / SUPPLEMENT_FILE)
                    bad["additional_issues"][0][field] = value
                    (root / SUPPLEMENT_FILE).write_text(json.dumps(bad), encoding="utf-8")
                    permits, ledger = {}, PermitProgress()
                    with self.assertRaises(ValueError):
                        apply_reviewed_caldwell(root, permits, ledger, review["reviewed_at"])
                    self.assertEqual((permits, ledger.permits, ledger.sources), ({}, {}, {}))

    def test_rejects_unverified_changes_before_writing(self):
        permits, ledger = {}, PermitProgress()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / ARCHIVE_FILE
            manifest.parent.mkdir()
            for field, bad_value in (("issue_date", "2026-10-08"), ("permit_id", "BR26-001353"),
                                     ("description", "NEW FIREWALL"), ("status", "Pending"),
                                     ("contractor_company", "")):
                with self.subTest(field=field):
                    bad = read_json(REPO / ARCHIVE_FILE)
                    bad["issued_new_buildings"][0][field] = bad_value
                    manifest.write_text(json.dumps(bad), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        apply_reviewed_caldwell(root, permits, ledger, RUNS[0])
                    self.assertEqual((permits, ledger.permits, ledger.sources), ({}, {}, {}))

    def test_offline_publication_and_restore_preserve_prior_history(self):
        from idaho_permits import pipeline

        with TemporaryDirectory() as directory:
            root = Path(directory)
            copytree(REPO / "data", root / "data")
            feed_dir = root / "public" / "feeds"
            copytree(REPO / "public" / "feeds", feed_dir)
            before_feeds = feed_items(feed_dir)
            before_issued = keyed_rows(root / "data" / "permits.json")
            before_progress_path = root / "data" / "permit-progress.json"
            before_progress = keyed_rows(before_progress_path)
            # The fixture clock exercises the initial six-row review even when
            # the checked-in ledger already carries the accepted later review.
            retained_dates = [source["latest_official_record_date"]
                              for source in read_json(before_progress_path)["sources"]
                              if source["issuer"] == "Caldwell" and source["source_name"] == SOURCE
                              and source["latest_official_record_date"]]
            expected_latest = max(["2026-11-04", *retained_dates])
            output = root / "public" / "data"
            self.assertTrue(any(row["jurisdiction"] == "Caldwell" and row["stage"] == "PLANNING"
                                for row in before_issued.values()))
            with (patch.object(pipeline, "COLLECTORS", []),
                  patch.object(pipeline, "datetime", wraps=datetime) as clock,
                  patch("socket.socket.connect", side_effect=AssertionError("network during offline replay")) as connect):
                first_feeds = None
                for run_at in RUNS:
                    clock.now.return_value = datetime.fromisoformat(run_at)
                    pipeline.run(root)
                    canonical = keyed_rows(root / "data" / "permits.json")
                    live_issued = keyed_rows(output / "permits.json")
                    live_progress = keyed_rows(output / "permit-progress.json")
                    with (output / "permit-progress.csv").open(encoding="utf-8", newline="") as stream:
                        live_csv = {row["key"]: row for row in csv.DictReader(stream)}
                    with (output / "scout-caldwell.csv").open(encoding="utf-8", newline="") as stream:
                        scout_csv = {row["key"]: row for row in csv.DictReader(stream)}
                    scout = keyed_rows(output / "scout-caldwell.json")
                    self.assertEqual(set(canonical) - set(before_issued), set(ISSUES) - set(before_issued))
                    for key, row in before_issued.items():
                        self.assertEqual((canonical[key]["issued_date"], canonical[key]["first_seen_at"]),
                                         (row["issued_date"], row["first_seen_at"]))
                    for key, row in before_progress.items():
                        current = live_progress[key]
                        self.assertEqual({field: current[field] for field in row}, row)
                    for key, (issue, address, printed_value) in ISSUES.items():
                        self.assertEqual((live_issued[key]["issued_date"], live_issued[key]["address"],
                                          live_issued[key]["valuation"], live_issued[key]["units"]),
                                         (issue, address, float(printed_value), 1))
                        self.assertEqual(live_issued[key]["contractor"], CONTRACTORS[key])
                        for row in (live_progress[key], live_csv[key], scout[key], scout_csv[key]):
                            parties = row["named_parties"]
                            if isinstance(parties, str):
                                parties = json.loads(parties)
                            self.assertEqual(parties, expected_parties(key))
                            self.assertEqual((row["address"], int(row["units"]), float(row["valuation"]),
                                              row["city"], row["county"], row["jobsite_area"]),
                                             (address, 1, float(printed_value), "Caldwell", "Canyon", "municipal"))
                            self.assertEqual((row["issuer"], row["record_kind"], row["stage"], row["issue_date"],
                                              row["source_url"]), ("Caldwell", "building_permit", "issued", issue, EVIDENCE))
                    with (output / "source-health.csv").open(encoding="utf-8", newline="") as stream:
                        health, = [row for row in csv.DictReader(stream) if row["source_name"] == SOURCE]
                    self.assertEqual((health["record_kind"], health["status"], health["last_attempt_at"]),
                                     ("building_permit", "manual", REVIEWED))
                    self.assertEqual((health["last_successful_refresh"], health["coverage_start"],
                                      health["coverage_end"], health["latest_official_record_date"]),
                                     ("", "", "", expected_latest))
                    self.assertIn("Partial reviewed November 2026 edition", health["limitation"])
                    after_feeds = feed_items(feed_dir)
                    self.assertEqual(after_feeds.keys(), before_feeds.keys())
                    for filename, items in before_feeds.items():
                        after = after_feeds[filename]
                        added = after.keys() - items.keys()
                        self.assertLessEqual(added, ISSUES.keys())
                        self.assertLessEqual(len(items.keys() - after.keys()), len(added))
                        for guid in after.keys() & items.keys():
                            self.assertEqual(after[guid], items[guid])
                    if first_feeds is not None:
                        self.assertEqual(after_feeds, first_feeds)
                    first_feeds = after_feeds
                connect.assert_not_called()
