import csv
from datetime import datetime, timezone
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from xml.etree import ElementTree

from idaho_permits.collectors.fruitland_reviewed import ARCHIVE_FILE, SOURCE, apply_reviewed_archive
from idaho_permits.collectors.nampa_css import PROGRESS_SOURCE, RESIDENTIAL_VERSION, residential_work_fields
from idaho_permits.progress import PermitProgress


REPO = Path(__file__).resolve().parents[1]
REVIEW = "2026-12-11T08:49:28+00:00"
RUNS = (
    datetime(2026, 12, 11, 9, tzinfo=timezone.utc),
    datetime(2026, 12, 12, 12, tzinfo=timezone.utc),
)
ISSUES = {
    "ID:FRUITLAND:BLD2026-00077": ("2026-10-08", "SINGLE_FAMILY", "2002 Allen Avenue"),
    "ID:FRUITLAND:COM2026-00008": ("2026-10-26", "COMMERCIAL", "2219 N Whitley Drive"),
}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def permit_rows(path):
    return {row["key"]: row for row in read_json(path)["permits"]}


def feeds(directory):
    return {
        path.name: {e.findtext("guid"): e.findtext("pubDate")
                    for e in ElementTree.parse(path).findall("./channel/item")}
        for path in directory.glob("*.xml")
    }


class FruitlandReviewedTest(TestCase):
    def test_archived_reports_validate_before_any_changes_and_replay_at_fixed_review(self):
        snapshot = read_json(REPO / ARCHIVE_FILE)
        ledger, permits = PermitProgress(), {}
        with TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / ARCHIVE_FILE
            manifest.parent.mkdir()
            for corrupt_field in ("issue_date", "permit_id"):
                bad = read_json(REPO / ARCHIVE_FILE)
                rows = bad["reports"][0]["issued_new_buildings"]
                rows[1][corrupt_field] = "2026-11-26" if corrupt_field == "issue_date" else rows[0]["permit_id"]
                manifest.write_text(json.dumps(bad), encoding="utf-8")
                with self.assertRaises(ValueError):
                    apply_reviewed_archive(root, permits, ledger, RUNS[0].isoformat())
                self.assertEqual((permits, ledger.permits, ledger.sources), ({}, {}, {}))
            manifest.write_text(json.dumps(snapshot), encoding="utf-8")
            for run_at in RUNS:
                status = apply_reviewed_archive(root, permits, ledger, run_at.isoformat())
                self.assertEqual((status["status"], status["last_attempt_at"], status["records_seen"]),
                                 ("manual", REVIEW, 32))
                self.assertEqual(set(permits), set(ISSUES))
                for key, (issue, classification, address) in ISSUES.items():
                    permit, row = permits[key], ledger.permits[key]
                    self.assertEqual((permit.issued_date, permit.classification, permit.address),
                                     (issue, classification, address))
                    self.assertEqual((permit.first_seen_at, permit.last_seen_at, permit.contractor),
                                     (REVIEW, REVIEW, None))
                    self.assertEqual((row["stage"], row["issued_flag"], row["issue_date"]), ("issued", True, issue))
                    self.assertEqual((row["first_observed_at"], row["last_observed_at"], row["changes"]),
                                     (REVIEW, REVIEW, []))
                    self.assertTrue(row["source_url"].endswith("October_2026_Building_Report.pdf#page=1"))
                    self.assertEqual(row["named_parties"], [])
                    self.assertEqual(row["source_evidence"], {
                        "pdf_page": "1", "pdf_sha256": snapshot["reports"][0]["sha256"],
                    })

    def test_hosted_publication_replay_preserves_live_identities_and_is_offline(self):
        from idaho_permits import pipeline

        with TemporaryDirectory() as directory:
            root = Path(directory)
            copytree(REPO / "data", root / "data")
            copytree(REPO / "public" / "feeds", root / "public" / "feeds")
            feed_dir = root / "public" / "feeds"
            before_feeds = feeds(feed_dir)
            before_permits = permit_rows(root / "data" / "permits.json")
            before_progress = permit_rows(root / "data" / "permit-progress.json")
            with (patch.object(pipeline, "COLLECTORS", []),
                  patch.object(pipeline, "datetime", wraps=datetime) as clock,
                  patch("requests.sessions.Session.request") as request):
                first_feeds = None
                for run_at in RUNS:
                    clock.now.return_value = run_at
                    pipeline.run(root)
                    output = root / "public" / "data"
                    actual_permits = permit_rows(output / "permits.json")
                    canonical = permit_rows(root / "data" / "permits.json")
                    after_progress = permit_rows(output / "permit-progress.json")
                    self.assertEqual(set(canonical) - set(before_permits), ISSUES.keys() - before_permits.keys())
                    for key, row in before_permits.items():
                        self.assertEqual(canonical[key]["issued_date"], row["issued_date"])
                        self.assertEqual(canonical[key]["first_seen_at"], row["first_seen_at"])
                    for key, row in before_progress.items():
                        current = after_progress[key]
                        self.assertEqual({field: current[field] for field in row}, row)
                        permitted_additions = {
                            'address', 'city', 'county', 'jobsite_area', 'geography_source_url',
                            'units', 'valuation', 'field_evidence',
                        } if row['record_kind'] == 'building_permit' else set()
                        if row['record_kind'] == 'building_permit' and (
                                row['issuer'], row.get('progress_evidence_version')) in {
                                    ('Canyon County', 'canyon-tracker-v1'), ('Caldwell', 'caldwell-reviewed-v1')}:
                            permitted_additions.update({'building_subtype', 'work_scope'})
                        if (
                            row['state'] == 'ID' and row['issuer'] == 'Nampa' and row['record_kind'] == 'building_permit'
                            and row.get('progress_evidence_version') == RESIDENTIAL_VERSION
                            and row['source_name'] == PROGRESS_SOURCE and row['stage'] == 'issued'
                            and row['issued_flag'] is True and row['issue_date']
                        ):
                            work_fields = residential_work_fields(row.get('project_name'))
                            self.assertEqual({field: current[field] for field in work_fields}, work_fields)
                            permitted_additions.update(work_fields)
                        if key == 'ID:VALLEY COUNTY:PUD 26-001' and row['record_kind'] == 'planning':
                            permitted_additions.add('matched_case_evidence')
                        self.assertLessEqual(current.keys() - row.keys(), permitted_additions)
                    with (output / "permit-progress.csv").open(encoding="utf-8", newline="") as file:
                        issued_csv = {row["key"]: row for row in csv.DictReader(file) if row["issuer"] == "Fruitland"}
                    scout = permit_rows(output / "scout-fruitland.json")
                    self.assertEqual(issued_csv.keys(), ISSUES.keys())
                    self.assertEqual(scout.keys(), ISSUES.keys())
                    for key, (issue, classification, address) in ISSUES.items():
                        self.assertEqual((actual_permits[key]["issued_date"], actual_permits[key]["classification"],
                                          actual_permits[key]["address"]), (issue, classification, address))
                        for row in (after_progress[key], issued_csv[key], scout[key]):
                            self.assertEqual((row["record_kind"], row["stage"], row["issue_date"]),
                                             ("building_permit", "issued", issue))
                            self.assertTrue(row["source_url"].endswith("October_2026_Building_Report.pdf#page=1"))
                    with (output / "source-health.csv").open(encoding="utf-8", newline="") as file:
                        health, = [row for row in csv.DictReader(file) if row["source_name"] == SOURCE]
                    self.assertEqual((health["status"], health["last_attempt_at"], health["last_successful_refresh"]),
                                     ("manual", REVIEW, REVIEW))
                    self.assertEqual((health["coverage_start"], health["coverage_end"], health["latest_official_record_date"]),
                                     ("2026-10-01", "2026-11-30", "2026-10-26"))
                    after_feeds = feeds(feed_dir)
                    self.assertEqual(after_feeds.keys(), before_feeds.keys())
                    for feed, before in before_feeds.items():
                        after = after_feeds[feed]
                        added = after.keys() - before.keys()
                        lost = before.keys() - after.keys()
                        self.assertLessEqual(added, ISSUES.keys())
                        self.assertLessEqual(len(lost), len(added))
                        for guid in before.keys() & after.keys():
                            self.assertEqual(before[guid], after[guid])
                    if first_feeds is None:
                        first_feeds = after_feeds
                    else:
                        self.assertEqual(first_feeds, after_feeds)
                request.assert_not_called()
