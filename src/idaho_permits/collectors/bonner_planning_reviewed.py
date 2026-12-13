"""Replay one manually reviewed Bonner County planning case."""
from datetime import datetime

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
REVIEWED_AT = "2026-12-13T05:46:02+00:00"
DECISION_DAY = "2026-12-03"
DECISION_MINUTES = (
    "https://www.bonnercountyid.gov/meetingfiles/102115/minutes/6ac6951bbfe5432ea90d58a79d14a635.pdf"
)
DECISION_SHA256 = "50a72e6b8e3a26e1020de65f14a2588aa16f4c984003d994fcf314dc642acbe8"
CASE_AGENDAS = (
    ("2026-08-27",
     "https://www.bonnercountyid.gov/media/Planning/Planning%20Projects/2026/s0002-26/Notice%20of%20Public%20Hearing%20HE%2082726.pdf#page=1",
     "6e5470b26ae10079bd9e7e10ab4617515aeb1eaa9ff20d87da225ae8cfdb85b6"),
    ("2026-11-17",
     "https://www.bonnercountyid.gov/meetingfiles/101854/agendas/49e31fd069e44255bb4f683a5781c1ab.pdf#page=1",
     "2d505583ed2767fa449f287e4c685e6de2ae00a0e39e46b87129184f1aaf724d"),
    ("2026-12-03",
     "https://www.bonnercountyid.gov/meetingfiles/102115/agendas/7707c2229a464189a47ea146f52e5765.pdf#page=1",
     "c300f7752c61e2763eae5f5b35b67461b6a7872ec7fd317d34336cdc0a3f494c"),
)


def apply_reviewed_bonner_planning(progress, generated_at):
    """Replay reviewed public planning evidence without making source requests."""
    if datetime.fromisoformat(REVIEWED_AT) > datetime.fromisoformat(generated_at):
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
            "planning_agendas": [dict(meeting_date=day, source_url=url, pdf_sha256=digest)
                                 for day, url, digest in CASE_AGENDAS],
        },
    }
    progress.observe(SOURCE, LANDING, [record], REVIEWED_AT, latest_official_record_date=DECISION_DAY)
    return {
        "source": ISSUER, "source_url": LANDING, "status": "manual", "manual_review_at": REVIEWED_AT,
        "last_attempt_at": REVIEWED_AT, "latest_planning_date": DECISION_DAY,
        "records_seen": 1, "qualifying_records": 0, "progress_issuer": ISSUER,
        "progress_source_name": SOURCE, "progress_only": True, "progress_complete": False,
        "note": "Reviewed planning case S0002-26 only. Official source records an August 27 approval with "
                "the September 1 signed letter, a November 17 appeal continuance, and a December 3 Board "
                "vote upholding the preliminary plat with conditions. Scheduled runs replay this evidence.",
    }
