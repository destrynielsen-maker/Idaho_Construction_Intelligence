"""Publicly reviewed evidence attached to exact planning case identities."""

from copy import deepcopy

from .collectors.bonner_planning_reviewed import (
    CASE_KEY as BONNER_CASE_KEY, CASE_NAME as BONNER_CASE_NAME, DECISION_DAY as BONNER_DECISION_DAY,
    DECISION_MINUTES as BONNER_DECISION_MINUTES, DECISION_SHA256 as BONNER_DECISION_SHA256,
    LANDING as BONNER_DOSSIER,
)
from .collectors.post_falls_maplewood_reviewed import (
    ANNEXATION_ID as MAPLEWOOD_ANNEXATION_ID, CASE_ID as MAPLEWOOD_CASE_ID,
    CASE_KEY as MAPLEWOOD_CASE_KEY, CASE_NAME as MAPLEWOOD_CASE_NAME, LANDING as MAPLEWOOD_DOSSIER,
    NOTICE as MAPLEWOOD_NOTICE, NOTICE_DAY as MAPLEWOOD_NOTICE_DAY, NOTICE_SHA256 as MAPLEWOOD_NOTICE_SHA256,
    SCHEDULED_HEARING_DAY as MAPLEWOOD_HEARING_DAY, STAFF_REPORT as MAPLEWOOD_STAFF,
    STAFF_SHA256 as MAPLEWOOD_STAFF_SHA256,
)


from .collectors.tetonia_pinnacle_reviewed import (
    CASE_KEY as PINNACLE_CASE_KEY, CASE_NAME as PINNACLE_CASE_NAME, EVIDENCE as PINNACLE_EVIDENCE,
    LANDING as PINNACLE_DOSSIER, NOTICE_SHA256 as PINNACLE_NOTICE_SHA256,
)


_CASE_URL = "https://www.valleycountyid.gov/departments/PlanningZoning/RedRidgeVillage"
_APPLICATION = (
    "https://www.valleycountyid.gov/media/Departments/PlanningZoning/"
    "PUD%2026-001%20Red%20Ridge%20Village%20Application/"
)
_TEAM = _APPLICATION + "Letter%20and%20General%20Info_reduced%20size%20for%20website.pdf#page=7"
_MINUTES = (
    "https://www.valleycountyid.gov/media/Departments/PlanningZoning/"
    "PUD%2026-001%20Red%20Ridge%20Village/November%2019%202026/PZ_M_2026-11-19approved.pdf#page=15"
)
_RED_RIDGE_VILLAGE = {
    "reviewed_on": "2026-12-12",
    "named_parties": [
        {"name": name, "role": role, "source_role": source_role, "source_url": _TEAM}
        for name, role, source_role in (
            ("DF Development, LLC", "applicant", "Applicant"),
            ("DF Development, LLC", "owner", "Owner"),
            ("GSBS Architects", "planner", "Planner"),
            ("GSBS Architects", "landscape_architect", "Landscape Architect"),
            ("Kimley Horn", "engineer", "Engineer"),
        )
    ],
    "documents": [
        {"label": "County case dossier", "source_url": _CASE_URL},
        {"label": "Applicant’s development and design team", "source_url": _TEAM},
        {"label": "Applicant’s concept plan and criteria review",
         "source_url": _APPLICATION + "Plan%20Overview_PUD%20Criteria%20Compliance_CUP%20Criteria%20Review.pdf#page=1"},
        {"label": "Appendix L · Proposed concept design standards",
         "source_url": _APPLICATION + "Appendix%20L%20Design%20Standards.pdf#page=1"},
        {"label": "November 19 minutes · Motion to table the case",
         "source_url": _MINUTES, "document_date": "2026-11-19"},
    ],
}


_BONNER_PAPERS = "https://www.bonnercountyid.gov/media/Planning/Planning%20Projects/2026/s0002-26/"
_BONNER_STAFF = _BONNER_PAPERS + "S0002-26%20Staff%20Report%20BOCC%20Appeal.pdf#page=1"
_GOLDEN_TEE = {
    "reviewed_on": "2026-12-12",
    "named_parties": [
        {"name": name, "role": role, "source_role": source_role, "source_url": _BONNER_STAFF}
        for name, role, source_role in (
            ("NICD Development, LLC", "applicant", "Applicant"),
            ("NICD Development, LLC", "owner", "Landowner"),
            ("Whiskey Rock Planning + Consulting", "project_representative", "Project Representative"),
        )
    ],
    "documents": [
        {"label": "County case dossier", "source_url": BONNER_DOSSIER},
        {"label": "Hearing examiner's conditional preliminary plat approval",
         "source_url": _BONNER_PAPERS + "Decision%20Bundle%20S2-26.pdf#page=1",
         "document_date": "2026-09-01",
         "pdf_sha256": "24de4eea606df3253b98c0130b99ba52a56a0ff6a80143316bd38006ce18cacc"},
        {"label": "Preliminary plat - 22 residential lots and open-space Lot 10",
         "source_url": _BONNER_PAPERS + "preliminary-plat.pdf#page=2",
         "pdf_sha256": "255076c8a6de0619e600520070007d5543c3bb08ecdeac45b631a4015a2bac6f"},
        {"label": "Staff report - applicant, landowner, representative and parcel",
         "source_url": _BONNER_STAFF, "document_date": "2026-11-17",
         "pdf_sha256": "692a115fb66faf0dd32e2878ed481a1e170ebbdbb05b55fd397d7a086ff08448"},
        {"label": "November 17 appeal minutes - continuance to December 3",
         "source_url": "https://www.bonnercountyid.gov/meetingfiles/101854/minutes/33e08dfb62bf4c13940272bf9cbd8b87.pdf#page=4",
         "document_date": "2026-11-17",
         "pdf_sha256": "3a337a5ad0997bdb7832eea07e71e9703011cca6509b0fc6c9f25127a148e6b8"},
        {"label": "December 3 Board minutes - conditional preliminary approval upheld",
         "source_url": BONNER_DECISION_MINUTES + "#page=8",
         "document_date": BONNER_DECISION_DAY, "pdf_sha256": BONNER_DECISION_SHA256},
    ],
}


_MAPLEWOOD = {
    "reviewed_on": "2026-12-13",
    "official_case_ids": [MAPLEWOOD_CASE_ID, MAPLEWOOD_ANNEXATION_ID],
    "notice_date": MAPLEWOOD_NOTICE_DAY,
    "scheduled_hearing_date": MAPLEWOOD_HEARING_DAY,
    "proposed_lots": 28,
    "named_parties": [
        {"name": "Chubbs LLC", "role": "owner", "source_role": "Owner", "source_url": MAPLEWOOD_STAFF + "#page=1"},
        {"name": "Whipple Consulting Engineers", "role": "applicant", "source_role": "Applicant",
         "source_url": MAPLEWOOD_STAFF + "#page=1"},
    ],
    "documents": [
        {"label": "City case page and hearing reschedule", "source_url": MAPLEWOOD_DOSSIER},
        {"label": "November 28 public notice · December 16 hearing scheduled",
         "source_url": MAPLEWOOD_NOTICE + "#page=1", "document_date": MAPLEWOOD_NOTICE_DAY,
         "pdf_sha256": MAPLEWOOD_NOTICE_SHA256},
        {"label": "Staff report · proposal and reported parties", "source_url": MAPLEWOOD_STAFF + "#page=1",
         "document_date": "2026-11-20", "pdf_sha256": MAPLEWOOD_STAFF_SHA256},
        {"label": "Exhibit A-4 · 28-lot preliminary plat", "source_url": MAPLEWOOD_STAFF + "#page=26",
         "pdf_sha256": MAPLEWOOD_STAFF_SHA256},
    ],
}


_REVIEWED_CASES = {
    "ID:VALLEY COUNTY:PUD 26-001": ("Red Ridge Village", _RED_RIDGE_VILLAGE),
    BONNER_CASE_KEY: (BONNER_CASE_NAME, _GOLDEN_TEE),
}


def attach_reviewed_planning_case_evidence(record):
    """Attach firm roles and official documents only for matching reviewed planning records."""
    case = _REVIEWED_CASES.get(record["key"])
    if (record["key"] == MAPLEWOOD_CASE_KEY and record["record_kind"] == "planning"
            and record["project_name"] == MAPLEWOOD_CASE_NAME and record["source_url"] == MAPLEWOOD_DOSSIER
            and record["source_evidence"].get("pdf_sha256") == MAPLEWOOD_NOTICE_SHA256):
        record["matched_case_evidence"] = deepcopy(_MAPLEWOOD)
    elif (record["key"] == PINNACLE_CASE_KEY and record["record_kind"] == "planning"
          and record["project_name"] == PINNACLE_CASE_NAME and record["source_url"] == PINNACLE_DOSSIER
          and record["source_evidence"].get("pdf_sha256") == PINNACLE_NOTICE_SHA256):
        record["matched_case_evidence"] = deepcopy(PINNACLE_EVIDENCE)
    elif (case and record["record_kind"] == "planning" and record["project_name"] == case[0]
            and record["source_evidence"].get("planning_agendas")):
        record["matched_case_evidence"] = deepcopy(case[1])
    else:
        record.pop("matched_case_evidence", None)
