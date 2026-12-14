"""Replay the reviewed City of Post Falls Maplewood hearing notice."""
from datetime import datetime
import json

COLLECTOR = "Post Falls Maplewood Planning"
ISSUER = "Post Falls"
SOURCE = "City of Post Falls reviewed Maplewood planning notice"
LANDING = "https://www.postfalls.gov/447/Maplewood-Annexation-Subdivision"
CASE_ID = "SUBD-26-7"
ANNEXATION_ID = "ANNX-26-14"
CASE_KEY = f"ID:{ISSUER.upper()}:{CASE_ID}"
CASE_NAME = "Maplewood Annexation and Subdivision"
ARCHIVE = "data/post-falls-maplewood-reviewed.json"
NOTICE_DAY = "2026-11-28"
SCHEDULED_HEARING_DAY = "2026-12-16"
REVIEWED_AT = "2026-12-14T00:32:00+00:00"
NOTICE = "https://www.postfalls.gov/DocumentCenter/View/6547/Exhibit-PH-2-NTJ_Maplewood-ANNX-26-14-SUBD-26-7"
NOTICE_SHA256 = "87e82c2c17ec97e5413c4ba52a7ac1dfc550effe96088eb3a6d0449c5dd5831c"
STAFF_REPORT = "https://www.postfalls.gov/DocumentCenter/View/6548/Maplewood-Staff-Report-ANNX-26-14-SUBD-26-7"
STAFF_SHA256 = "907ce1de88ad4ffd77f946b1eecc4056f5ecef9b0c8b4a2e7057196b665ab509"


def apply_reviewed_maplewood_planning(root, progress, generated_at):
    """Apply one checkout-local reviewed notice without making network requests."""
    archive = root / ARCHIVE
    if not archive.is_file() or datetime.fromisoformat(generated_at) < datetime.fromisoformat(REVIEWED_AT):
        return None
    reviewed = json.loads(archive.read_text(encoding="utf-8"))
    if reviewed != {
            "schema_version": 1, "case_ids": [CASE_ID, ANNEXATION_ID], "reviewed_at": REVIEWED_AT,
            "notice_sha256": NOTICE_SHA256, "staff_report_sha256": STAFF_SHA256,
    }:
        raise ValueError("Maplewood reviewed archive lacks the exact case and document evidence.")
    record = {
        "state": "ID", "issuer": ISSUER, "permit_id": CASE_ID,
        "record_kind": "planning", "stage": "planning", "project_name": CASE_NAME,
        "source_url": LANDING, "source_status_url": NOTICE + "#page=1",
        "source_status": "The Nov. 28 notice rescheduled the hearing from Dec. 8 to Dec. 16, 2026. "
                         "The proposal includes 28 lots and linked annexation case ANNX-26-14. "
                         "Decision evidence has yet to be reviewed.",
        "progress_evidence_version": "post-falls-maplewood-planning-v1",
        "county": "Kootenai",
        "source_evidence": {
            "permit_type": "Preliminary subdivision plat and annexation request",
            "site_address": "North of Maplewood Avenue and immediately west of 5925 E Maplewood Avenue",
            "pdf_page": "1",
            "pdf_sha256": NOTICE_SHA256,
        },
    }
    progress.observe(SOURCE, LANDING, [record], REVIEWED_AT, latest_official_record_date=NOTICE_DAY)
    return {
        "source": COLLECTOR, "source_url": LANDING, "status": "manual", "manual_review_at": REVIEWED_AT,
        "last_attempt_at": REVIEWED_AT, "latest_planning_date": NOTICE_DAY,
        "records_seen": 1, "qualifying_records": 0, "progress_issuer": ISSUER,
        "progress_source_name": SOURCE, "progress_only": True, "progress_complete": False,
        "note": "One reviewed planning proposal under SUBD-26-7 and ANNX-26-14. Latest notice published "
                "Nov. 28, 2026. Next evidence to review is the disposition of the Dec. 16 scheduled hearing. "
                "Scheduled refreshes replay the reviewed notice.",
    }
