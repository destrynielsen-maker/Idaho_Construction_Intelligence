"""Replay one manually reviewed Bonner County planning case."""
from datetime import datetime, timedelta
import json

ISSUER = "Bonner County"
SOURCE = "Bonner County reviewed subdivision case"
LANDING = "https://www.bonnercountyid.gov/departments/Planning/s0002-26"
AGENDA_URL = (
    r"https://www\.bonnercountyid\.gov/(?:meetingfiles/\d+/agendas/[0-9a-f]{32}\.pdf"
    r"|media/Planning/Planning%20Projects/2026/s0002-26/Notice%20of%20Public%20Hearing%20HE%2082726\.pdf)"
    r"#page=1"
)
CASE_ID = "S0002-26"
CASE_KEY = f"ID:{ISSUER.upper()}:{CASE_ID}"
CASE_NAME = "Golden Tee Estates 11th Addition - Lot 2"
ARCHIVE_FILE = "data/bonner-reviewed-planning.json"
DECISION_DAY = "2026-12-03"
DECISION_MINUTES = (
    "https://www.bonnercountyid.gov/meetingfiles/102115/minutes/6ac6951bbfe5432ea90d58a79d14a635.pdf"
)
DECISION_SHA256 = "50a72e6b8e3a26e1020de65f14a2588aa16f4c984003d994fcf314dc642acbe8"


def apply_reviewed_bonner_planning(root, progress, generated_at):
    """Replay one checkout-local reviewed planning case without source requests."""
    archive = root / ARCHIVE_FILE
    if not archive.is_file():
        return None
    snapshot = json.loads(archive.read_text(encoding="utf-8"))
    reviewed_at = snapshot["reviewed_at"]
    reviewed = datetime.fromisoformat(reviewed_at)
    agendas = snapshot["planning_agendas"]
    if (snapshot["schema_version"] != 1 or snapshot["case_id"] != CASE_ID
            or reviewed.utcoffset() != timedelta(0)
            or not isinstance(agendas, list)
            or [doc.get("meeting_date") for doc in agendas] != ["2026-08-27", "2026-11-17", DECISION_DAY]):
        raise ValueError("Bonner reviewed planning archive lacks the verified scope or chronology.")
    if reviewed > datetime.fromisoformat(generated_at):
        return None
    record = {
        "state": "ID", "issuer": ISSUER, "permit_id": CASE_ID,
        "record_kind": "planning", "stage": "planning", "project_name": CASE_NAME,
        "source_url": LANDING, "source_status_url": DECISION_MINUTES + "#page=8",
        "review_date": DECISION_DAY, "review_result": "Preliminary plat approval upheld",
        "source_status": "County Board upheld conditional preliminary plat approval for 22 residential lots, "
                         "3–0, and added a water and sewer capacity calculation condition.",
        "progress_evidence_version": "bonner-reviewed-planning-v1",
        "county": "Bonner",
        "source_evidence": {
            "permit_type": "Preliminary subdivision plat",
            "site_address": "Off North Idaho Club Drive",
            "pdf_page": "8",
            "pdf_sha256": DECISION_SHA256,
            "planning_agendas": agendas,
        },
    }
    progress.observe(SOURCE, LANDING, [record], reviewed_at, latest_official_record_date=DECISION_DAY)
    return {
        "source": ISSUER, "source_url": LANDING, "status": "manual", "manual_review_at": reviewed_at,
        "last_attempt_at": reviewed_at, "latest_planning_date": DECISION_DAY,
        "records_seen": 1, "qualifying_records": 0, "progress_issuer": ISSUER,
        "progress_source_name": SOURCE, "progress_only": True, "progress_complete": False,
        "note": "Reviewed planning case S0002-26 only. Official source records an August 27 approval with "
                "the September 1 signed letter, a November 17 appeal continuance, and a December 3 Board "
                "vote upholding the preliminary plat with conditions. Scheduled runs replay this evidence.",
    }
