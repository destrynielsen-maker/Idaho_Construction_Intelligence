"""Load the authorized, visually reviewed Fruitland report facts from disk."""

from datetime import date, datetime, timedelta
import json
import re
from urllib.parse import urlsplit

from ..classify import classify_permit
from ..models import Permit
from .issued_progress import issued_progress


ISSUER = "Fruitland"
SOURCE = "City of Fruitland manually reviewed issued building reports"
ARCHIVE_URL = "https://www.fruitland.org/building-reports"
ARCHIVE_FILE = "data/fruitland-reviewed-archive.json"
ACCEPTED_SCOPE = {"new single-family dwelling", "new commercial building"}


def apply_reviewed_archive(root, existing, progress, generated_at):
    path = root / ARCHIVE_FILE
    if not path.is_file():
        return None
    snapshot = json.loads(path.read_text(encoding="utf-8"))
    review_stamp = snapshot["reviewed_at"]
    reviewed = datetime.fromisoformat(review_stamp)
    if (snapshot["schema_version"] != 1 or reviewed.utcoffset() != timedelta(0)
            or reviewed > datetime.fromisoformat(generated_at)):
        raise ValueError("Fruitland archive lacks a valid fixed manual review timestamp.")

    reports = snapshot["reports"]
    permits = {}
    rows_reviewed = 0
    covered_through = None
    for report in reports:
        start = date.fromisoformat(report["period_start"])
        end = date.fromisoformat(report["period_end"])
        parts = urlsplit(report["url"])
        if (start > end or end > reviewed.date()
                or (covered_through and start != covered_through + timedelta(days=1))
                or parts.scheme != "https" or parts.netloc != "www.fruitland.org" or not parts.path.endswith(".pdf")
                or parts.query or parts.fragment or not re.fullmatch(r"[a-f0-9]{64}", report["sha256"])
                or sum(report["report_categories"].values()) != report["rows_reviewed"]
                or len(report["issued_new_buildings"]) > report["rows_reviewed"]):
            raise ValueError("Fruitland archive report scope, identity or reviewed counts failed verification.")
        covered_through = end
        rows_reviewed += report["rows_reviewed"]
        for row in report["issued_new_buildings"]:
            issue = date.fromisoformat(row["issue_date"])
            if (not start <= issue <= end or row["scope"] not in ACCEPTED_SCOPE
                    or not re.fullmatch(r"(BLD|COM)20[0-9]{2}-[0-9]{5}", row["permit_id"])
                    or type(row["page"]) is not int or row["page"] < 1 or not row["address"].strip()):
                raise ValueError("Fruitland archive contains a record outside the reviewed issuance scope.")
            permit = classify_permit(Permit(
                state="ID", jurisdiction=ISSUER, permit_number=row["permit_id"], issued_date=issue.isoformat(),
                permit_type=row["scope"].capitalize(), address=row["address"], source_name=SOURCE,
                source_url=f"{report['url']}#page={row['page']}", project_name=row["scope"].capitalize(),
                status="Issued", first_seen_at=review_stamp, last_seen_at=review_stamp,
                raw={"issue_date_verified": True, "manual_review_at": review_stamp,
                     "source_pdf_sha256": report["sha256"], "source_pdf_page": row["page"]},
            ))
            if not permit.qualifies or permit.key in permits:
                raise ValueError("Fruitland archive contains an unqualified or duplicate permit.")
            permits[permit.key] = permit
    if not reports or not permits:
        raise ValueError("Fruitland archive does not include any verified primary-building issuance.")

    for key, permit in permits.items():
        prior = existing.get(key)
        prior_progress = progress.permits.get(key) or {}
        if ((prior and prior.issued_date != permit.issued_date)
                or prior_progress.get("issue_date") not in (None, permit.issued_date)):
            raise ValueError("Fruitland archived issue date conflicts with previously published evidence.")
    progress_rows = [
        issued_progress(permit, evidence_version="fruitland-reviewed-v1") for key, permit in permits.items()
        if (progress.permits.get(key) or {}).get("issue_date") is None
    ]
    latest = max(permit.issued_date for permit in permits.values())
    coverage_start, coverage_end = reports[0]["period_start"], reports[-1]["period_end"]
    progress.observe(SOURCE, ARCHIVE_URL, progress_rows, review_stamp, complete=True,
                     coverage_start=coverage_start, coverage_end=coverage_end,
                     latest_official_record_date=latest, default_issuer=("ID", ISSUER))
    for key, permit in permits.items():
        existing.setdefault(key, permit)
    return {
        "source": ISSUER, "source_url": ARCHIVE_URL, "status": "manual", "manual_review_at": review_stamp,
        "last_attempt_at": review_stamp, "latest_issued_date": latest, "report_period_end": coverage_end,
        "records_seen": rows_reviewed, "qualifying_records": len(permits), "progress_issuer": ISSUER,
        "progress_source_name": SOURCE, "progress_complete": True,
        "note": "Manual review of the October and November 2026 City reports. The 13 October rows yielded "
                "two new primary buildings. The 19 November rows contained no qualifying new primary building. "
                "No source request is made by scheduled collection. The report's Name column does not establish a contractor role.",
    }
