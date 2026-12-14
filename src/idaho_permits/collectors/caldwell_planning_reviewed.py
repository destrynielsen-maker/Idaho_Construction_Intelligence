"""Replay the City's reviewed October design review and plat records."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
import re


COLLECTOR = "Caldwell City reviewed planning reports"
ISSUER = "Caldwell"
SOURCE = "City of Caldwell reviewed design reviews and plats"
ARCHIVE_FILE = "data/caldwell-reviewed-planning/2026-10.json"
REPORT_URL = (
    "https://www.cityofcaldwell.org/files/assets/city/v/1/building/documents/permit-apps/"
    "october-2026-building-report.pdf"
)
REPORT_SHA256 = "a686dad68851c817f3d7ccbe718d1d3f5d672c968bc9355d3a7ab88df0dafa56"
# Each section includes its source page, identifier prefix, row count and fees.
SECTIONS = {
    ("Design Review", "New Construction"): (1, "DR", 4, Decimal("3167")),
    ("Subdivision Final Plat", "Final Plat (New)"): (20, "SFP", 5, Decimal("13572.62")),
    ("Subdivision Preliminary Plat", "Preliminary Plat (New)"): (20, "SPP", 1, Decimal("4055.19")),
    ("Subdivision Short Plat", "Short Plat (Regular)"): (20, "SSP", 1, Decimal("3341.33")),
}
CASE_STATUSES = {"Approved": 10, "Under Review": 1}


def _planning_rows(archive):
    rows = []
    ids = set()
    case_dates = []
    statuses = Counter()
    counts = Counter()
    fees = defaultdict(Decimal)
    for row in archive["rows"]:
        section = row["type"], row["subtype"]
        control = SECTIONS.get(section)
        if control is None:
            raise ValueError("Caldwell planning archive contains an unreviewed section.")
        page, prefix, _, _ = control
        case_id = row["case_id"]
        case_date = date.fromisoformat(row["case_date"])
        status = row["status"]
        if (not re.fullmatch(prefix + r"26-[0-9]{6}", case_id) or case_id in ids
                or row["page"] != page or case_date.isoformat() != row["case_date"]
                or not date(2026, 10, 1) <= case_date <= date(2026, 10, 31)
                or status not in CASE_STATUSES or row["valuation_as_printed"] != "0"
                or not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", row["fees_as_printed"])):
            raise ValueError("Caldwell planning record failed the reviewed identity, date, stage or scope.")
        ids.add(case_id)
        case_dates.append(case_date)
        statuses[status] += 1
        counts[section] += 1
        fees[section] += Decimal(row["fees_as_printed"])
        source_url = f"{REPORT_URL}#page={page}"
        source_evidence = {
            "permit_type": " / ".join(section), "site_address": row["location"],
            "caldwell_planning_case_date": row["case_date"],
            "caldwell_planning_description": row["description"],
            "pdf_page": str(page), "pdf_sha256": REPORT_SHA256,
        }
        record = {
            "state": "ID", "issuer": ISSUER, "permit_id": case_id,
            "record_kind": "planning", "stage": "planning", "project_name": row["name"],
            "source_url": source_url, "source_status": status, "source_evidence": source_evidence,
            "progress_evidence_version": "caldwell-reviewed-planning-v1",
        }
        if applicant := row.get("applicant_organization"):
            record["named_parties"] = [{
                "name": applicant, "role": "applicant", "source_role": "Applicant", "source_url": source_url,
            }]
        rows.append(record)
    if statuses != CASE_STATUSES or any(
        (counts[section], fees[section]) != (expected_count, expected_fees)
        for section, (_, _, expected_count, expected_fees) in SECTIONS.items()
    ):
        raise ValueError("Caldwell planning archive does not reconcile to the printed scope.")
    return rows, max(case_dates).isoformat()


def apply_reviewed_caldwell_planning(root, progress, generated_at):
    """Apply the local review without fetching the City host or mutating building permits."""
    path = root / ARCHIVE_FILE
    if not path.is_file():
        return None
    archive = json.loads(path.read_text(encoding="utf-8"))
    reviewed_at = archive["reviewed_at"]
    reviewed = datetime.fromisoformat(reviewed_at)
    if (archive["schema_version"] != 1 or archive["edition"] != "2026-10"
            or archive["report_url"] != REPORT_URL or archive["report_sha256"] != REPORT_SHA256
            or archive["case_date_column"] != "Issue Date" or reviewed.utcoffset() != timedelta(0)):
        raise ValueError("Caldwell planning archive lacks the official October report evidence.")
    if reviewed > datetime.fromisoformat(generated_at):
        return None
    rows, case_date = _planning_rows(archive)
    if any(existing["record_kind"] != "planning"
           for row in rows
           if (existing := progress.permits.get(f"ID:CALDWELL:{row['permit_id']}"))):
        raise ValueError("Caldwell planning case conflicts with a building permit identity.")
    progress.observe(SOURCE, REPORT_URL, rows, reviewed_at, latest_official_record_date=case_date)
    return {
        "source": COLLECTOR, "source_url": REPORT_URL, "status": "manual",
        "manual_review_at": reviewed_at, "last_attempt_at": reviewed_at, "latest_planning_date": case_date,
        "records_seen": len(rows), "qualifying_records": 0, "progress_issuer": ISSUER,
        "progress_source_name": SOURCE, "progress_only": True, "progress_complete": False,
        "note": "Partial October 2026 review of four design reviews and seven plat cases. "
                "Latest reported case date Oct. 27. Scheduled runs replay the reviewed file.",
    }
