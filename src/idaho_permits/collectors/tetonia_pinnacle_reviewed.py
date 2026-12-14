"""Replay one reviewed City of Tetonia preliminary plat notice."""
from datetime import datetime
import json

COLLECTOR = "Tetonia Pinnacle Peak Planning"
ISSUER = "Tetonia"
SOURCE = "City of Tetonia reviewed Pinnacle Peak planning notice"
LANDING = "https://tetoniaidaho.com/public-hearing-notices"
CASE_ID = "SUB2025-3"
CASE_KEY = f"ID:{ISSUER.upper()}:{CASE_ID}"
CASE_NAME = "Pinnacle Peak"
PARCEL_ID = "RPC00000291201"
ARCHIVE = "data/tetonia-pinnacle-reviewed.json"
REVIEWED_AT = "2026-12-14T02:30:53+00:00"
NOTICE_DAY = "2026-11-18"
SCHEDULED_HEARING_DAY = "2026-12-07"
NOTICE = "https://tetoniaidaho.com/documents/117/PH_Notice-PZC_SUB_2026-11.pdf#page=1"
STAFF_REPORT = "https://valleysignal.com/documents/city-of-tetonia/staff-report-preliminary-plat.pdf#page=1"
PLANNER_MEMO = "https://valleysignal.com/documents/city-of-tetonia/memo-planner-review-prelim-plat-2026-11-16.pdf#page=1"
NOTICE_SHA256 = "4c75d9c5b8755f6556f0dd47b9b17cbd6de01f4fe7ad3a124b9fcc61a0fc1167"
STAFF_REPORT_SHA256 = "71dd14413174d420f46dee06a3aa83a16c6c64c7d246132ab83eeb161acbefa5"
PLANNER_MEMO_SHA256 = "4c53ea79cc6ae42519a764d03038ddb2711587a7cf098b238da0ba4b54689d92"

EVIDENCE = {
    "reviewed_on": "2026-12-13",
    "official_case_ids": [CASE_ID],
    "parcel_id": PARCEL_ID,
    "notice_date": NOTICE_DAY,
    "scheduled_hearing_date": SCHEDULED_HEARING_DAY,
    "proposed_lots": 150,
    "proposed_lots_by_type": {"single_family": 90, "townhouse": 60},
    "named_parties": [
        {"name": "David Ferrette", "role": "applicant", "source_role": "Applicant", "source_url": NOTICE},
        {"name": "PFG Idaho, LLC", "role": "owner", "source_role": "Property owner", "source_url": NOTICE},
    ],
    "documents": [
        {"label": "City public hearing notice", "source_url": NOTICE,
         "document_date": NOTICE_DAY, "pdf_sha256": NOTICE_SHA256},
        {"label": "City staff report · Valley Signal archive", "source_url": STAFF_REPORT,
         "document_date": "2026-10-28", "pdf_sha256": STAFF_REPORT_SHA256},
        {"label": "City planner memo · Valley Signal archive", "source_url": PLANNER_MEMO,
         "document_date": "2026-11-16", "pdf_sha256": PLANNER_MEMO_SHA256},
    ],
}


def apply_reviewed_tetonia_planning(root, progress, generated_at):
    """Apply the reviewed Tetonia file without requesting source updates."""
    archive = root / ARCHIVE
    if not archive.is_file() or datetime.fromisoformat(generated_at) < datetime.fromisoformat(REVIEWED_AT):
        return None
    reviewed = json.loads(archive.read_text(encoding="utf-8"))
    if reviewed != {
            "schema_version": 1, "case_id": CASE_ID, "parcel_id": PARCEL_ID, "reviewed_at": REVIEWED_AT,
            "city_notice_sha256": NOTICE_SHA256, "archived_city_staff_report_sha256": STAFF_REPORT_SHA256,
            "archived_city_planner_memo_sha256": PLANNER_MEMO_SHA256,
    }:
        raise ValueError("Tetonia reviewed archive lacks the exact case and document evidence.")
    record = {
        "state": "ID", "issuer": ISSUER, "permit_id": CASE_ID,
        "record_kind": "planning", "stage": "planning", "project_name": CASE_NAME,
        "source_url": LANDING, "source_status_url": NOTICE,
        "source_status": "The Nov. 18 notice listed a Dec. 7 preliminary plat hearing for 90 proposed single-family "
                         "lots and 60 proposed townhouse lots. The written hearing disposition is unverified.",
        "progress_evidence_version": "tetonia-pinnacle-planning-v1",
        "city": ISSUER, "county": "Teton", "jobsite_area": "municipal", "geography_source_url": NOTICE,
        "source_evidence": {
            "permit_type": "Preliminary subdivision plat",
            "site_address": "Northwest Tetonia, west of the Rail Trail",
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
        "note": "Reviewed City notice for preliminary plat SUB2025-3 only. Latest notice published Nov. 18, 2026. "
                "Next evidence is the written Dec. 7 hearing disposition. Scheduled runs replay the reviewed notice.",
    }
