"""Replay two City of Caldwell subdivision proposals from a reviewed public hearing docket."""
from datetime import datetime
import json


COLLECTOR = "Caldwell City reviewed public hearing docket"
ISSUER = "Caldwell"
SOURCE = "City of Caldwell reviewed public hearing docket"
ARCHIVE_FILE = "data/caldwell-reviewed-planning/2026-12-09-docket.json"
DOCKET_URL = (
    "https://www.cityofcaldwell.org/files/assets/city/v/1/commissions-amp-boards/"
    "planning-amp-zoning-commission/pz-comm_docket_12.09.26.pdf"
)
DOCKET_SHA256 = "661d7d510e908dd2b3c54313a5facb9f479db433d1a09ec0180dd3189679f26c"
HEARING_DAY = "2026-12-09"
REVIEWED_AT = "2026-12-16T16:53:00+00:00"
CASE_CONTROLS = (
    ("Cope Ridge Subdivision", ("ANN26-000019", "SPP26-000017"), 11),
    ("Montana Ridge Subdivision", ("ANN26-000017", "SPP26-000014"), 304),
)
CASE_TYPES = ("Annexation with initial zoning", "Preliminary subdivision plat")


def apply_reviewed_caldwell_docket(root, progress, generated_at):
    """Add reviewed planning-only case observations, with no network requests."""
    path = root / ARCHIVE_FILE
    if not path.is_file() or datetime.fromisoformat(generated_at) < datetime.fromisoformat(REVIEWED_AT):
        return None
    archive = json.loads(path.read_text(encoding="utf-8"))
    if (archive["schema_version"] != 1 or archive["reviewed_at"] != REVIEWED_AT
            or archive["scheduled_hearing_date"] != HEARING_DAY or archive["docket_url"] != DOCKET_URL
            or archive["docket_sha256"] != DOCKET_SHA256
            or tuple((project["name"], tuple(project["case_ids"]), project["staff_page"])
                     for project in archive["projects"]) != CASE_CONTROLS):
        raise ValueError("Caldwell public hearing docket does not match the reviewed cases and official evidence.")

    rows = []
    for project in archive["projects"]:
        staff_url = f"{DOCKET_URL}#page={project['staff_page']}"
        for case_id, case_type in zip(project["case_ids"], CASE_TYPES, strict=True):
            existing = progress.permits.get(f"ID:CALDWELL:{case_id}")
            if existing and existing["record_kind"] != "planning":
                raise ValueError("Caldwell public hearing case conflicts with a building identity.")
            if existing and existing["source_name"] != SOURCE:
                continue
            rows.append({
                "state": "ID", "issuer": ISSUER, "permit_id": case_id, "record_kind": "planning",
                "stage": "planning", "project_name": project["name"], "source_url": staff_url,
                "source_status": "Dec. 9 public hearing docketed. Disposition unverified.",
                "source_status_url": f"{DOCKET_URL}#page=2",
                "progress_evidence_version": "caldwell-reviewed-hearing-docket-v1",
                "source_evidence": {
                    "permit_type": case_type,
                    "site_address": project["address"],
                    "caldwell_planning_description": project["description"],
                    "pdf_page": str(project["staff_page"]),
                    "pdf_sha256": DOCKET_SHA256,
                },
                "named_parties": [{**party, "source_url": staff_url} for party in project["parties"]],
            })
    progress.observe(SOURCE, DOCKET_URL, rows, REVIEWED_AT, latest_official_record_date=HEARING_DAY)
    return {
        "source": COLLECTOR, "source_url": DOCKET_URL, "status": "manual", "manual_review_at": REVIEWED_AT,
        "last_attempt_at": REVIEWED_AT, "latest_planning_date": HEARING_DAY, "records_seen": len(rows),
        "qualifying_records": 0, "progress_issuer": ISSUER, "progress_source_name": SOURCE,
        "progress_only": True, "progress_complete": False,
        "note": "Dec. 9 City docket reviewed for two subdivision proposals and four related cases. "
                "Hearing scheduled date only. Planning disposition needs official minutes or an executed order. "
                "Scheduled refreshes replay the reviewed packet.",
    }
