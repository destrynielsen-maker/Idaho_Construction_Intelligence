"""Publicly reviewed evidence attached to exact planning case identities."""

from copy import deepcopy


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


def attach_reviewed_planning_case_evidence(record):
    """Attach firm roles and official documents only for the reviewed case."""
    if (record["key"] == "ID:VALLEY COUNTY:PUD 26-001"
            and record["record_kind"] == "planning"
            and record["project_name"] == "Red Ridge Village"
            and record["source_evidence"].get("planning_agendas")):
        record["matched_case_evidence"] = deepcopy(_RED_RIDGE_VILLAGE)
    else:
        record.pop("matched_case_evidence", None)
