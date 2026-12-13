"""Load the six visually verified issuances from Caldwell's public November report."""

from datetime import date, datetime, timedelta
import json
import re

from ..classify import classify_permit
from ..models import Permit
from .issued_progress import issued_progress


ISSUER = "Caldwell"
COLLECTOR = "Caldwell City reviewed building reports"
SOURCE = "City of Caldwell manually reviewed issued building reports"
ARCHIVE_URL = "https://www.cityofcaldwell.org/Departments/Community-Development/Building-Safety-Division/Building-Bulletins-Reports"
REPORT_URL = "https://www.cityofcaldwell.org/files/assets/city/v/1/building/documents/permit-apps/november-2026-building-report.pdf"
ARCHIVE_FILE = "data/caldwell-reviewed-archive.json"
REVIEWED_PAGE = 16
SCOPE = "New single-family dwelling"


def _read_edition(path):
    edition = json.loads(path.read_text(encoding="utf-8"))
    reviewed = datetime.fromisoformat(edition["reviewed_at"])
    start, end = date.fromisoformat(edition["period_start"]), date.fromisoformat(edition["period_end"])
    rows = edition["issued_new_buildings"]
    if (edition["schema_version"] != 1 or edition["scope"] != "partial_selected_rows"
            or reviewed.utcoffset() != timedelta(0)
            or (start, end) != (date(2026, 11, 1), date(2026, 11, 30)) or end > reviewed.date()
            or edition["url"] != REPORT_URL
            or not re.fullmatch(r"[a-f0-9]{64}", edition["sha256"])
            or edition["pdf_pages"] != 18 or edition["pdf_bytes"] != 12987016
            or edition["reviewed_page"] != REVIEWED_PAGE or len(rows) != 6):
        raise ValueError("Caldwell report identity, review date, or partial scope failed verification.")

    permits = {}
    for row in rows:
        issue = date.fromisoformat(row["issue_date"])
        valuation = row["valuation_as_printed"]
        contractor = row["contractor_company"]
        if (not start <= issue <= end or row["status"] != "Issued"
                or not re.fullmatch(r"BR26-[0-9]{6}", row["permit_id"])
                or not isinstance(row["address"], str) or not row["address"].strip()
                or not row["description"].startswith("NEW SFD")
                or not isinstance(contractor, str) or not 0 < len(contractor.strip()) <= 240
                or type(row["units"]) is not int or row["units"] != 1
                or type(row["square_feet"]) is not int or row["square_feet"] < 1
                or not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", valuation)):
            raise ValueError("Caldwell archive includes a row outside the verified issued detached-home scope.")
        source_url = f"{edition['url']}#page={REVIEWED_PAGE}"
        permit = classify_permit(Permit(
            state="ID", jurisdiction=ISSUER, permit_number=row["permit_id"], issued_date=issue.isoformat(),
            permit_type=SCOPE, address=row["address"], source_name=SOURCE, source_url=source_url,
            project_name=row["description"], city=ISSUER, county="Canyon", units=row["units"],
            valuation=float(valuation), contractor=contractor, status="Issued",
            first_seen_at=edition["reviewed_at"], last_seen_at=edition["reviewed_at"],
            raw={"issue_date_verified": True, "manual_review_at": edition["reviewed_at"],
                 "source_pdf_sha256": edition["sha256"], "source_pdf_page": REVIEWED_PAGE,
                 "source_work_type": "Residential Permit / New Construction",
                 "source_valuation": valuation, "source_square_feet": row["square_feet"]},
        ))
        if not permit.qualifies or permit.key in permits:
            raise ValueError("Caldwell archive includes an unqualified or duplicate building permit.")
        permits[permit.key] = permit
    return edition, permits


def apply_reviewed_caldwell(root, existing, progress, generated_at):
    path = root / ARCHIVE_FILE
    if not path.is_file():
        return None
    edition, permits = _read_edition(path)
    reviewed_at = edition["reviewed_at"]
    if datetime.fromisoformat(reviewed_at) > datetime.fromisoformat(generated_at):
        return None
    progress_rows = []
    for key, permit in permits.items():
        prior = existing.get(key)
        prior_progress = progress.permits.get(key) or {}
        if ((prior and prior.issued_date != permit.issued_date)
                or prior_progress.get("issue_date") not in (None, permit.issued_date)):
            raise ValueError("Caldwell archived issuance conflicts with previously published evidence.")
        if prior_progress.get("issue_date") is None:
            row = issued_progress(permit, evidence_version="caldwell-reviewed-v1")
            evidence = {"source_name": SOURCE, "source_url": permit.source_url, "basis": "source_reported"}
            row.update(city=permit.city, county=permit.county, jobsite_area="municipal",
                       geography_source_url=ARCHIVE_URL,
                       field_evidence=dict.fromkeys(("address", "units", "valuation"), evidence))
            row["named_parties"] = [{"name": permit.contractor, "role": "contractor",
                                     "source_role": "Contractor", "source_url": permit.source_url}]
            progress_rows.append(row)

    latest = max(permit.issued_date for permit in permits.values())
    progress.observe(SOURCE, ARCHIVE_URL, progress_rows, reviewed_at,
                     latest_official_record_date=latest, default_issuer=("ID", ISSUER))
    for key, permit in permits.items():
        existing.setdefault(key, permit)
    return {
        "source": COLLECTOR, "source_url": ARCHIVE_URL, "status": "manual",
        "manual_review_at": reviewed_at, "last_attempt_at": reviewed_at, "latest_issued_date": latest,
        "report_period_end": edition["period_end"], "records_seen": len(permits),
        "qualifying_records": len(permits), "progress_issuer": ISSUER,
        "progress_source_name": SOURCE, "progress_complete": False,
        "note": "Partial reviewed November 2026 edition: six detached-home issuances visually verified "
                "on page 16, latest November 4. The report's 75 residential new-construction entries include "
                "townhouse and firewall work. Review the remaining November rows and the next December edition. "
                "Scheduled runs republish these reviewed rows without connecting to the City source.",
    }
