"""Load the six visually verified issuances from Caldwell's public November report."""

from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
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
SUPPLEMENT_FILE = "data/caldwell-reviewed-november-supplement.json"
REVIEWED_PAGE = 16
SCOPE = "New single-family dwelling"


def reviewed_new_residential_use(description, structure_type=None):
    """Classify a primary building only when the reviewed work text supports it."""
    text = ' '.join(str(description or '').upper().split())
    if re.search(r'FIRE\s*WALL|\bREVISION\b|\bPLAN\s+MOD|OCCUPANCY GROUP|\bFEE\b', text):
        return None
    if not re.match(r'^NEW (?:SFD|SINGLE FAMILY DWELLING|TOWN\s*(?:HOME|HOUSE))\b', text):
        return None
    # Some City rows say NEW SFD in the description and identify Townhome
    # explicitly in the separate Structure Type column.
    if structure_type == "Townhome":
        return "townhome"
    if structure_type in (None, "Single Family Dwelling") and not re.search(r'\bTOWN\s*(?:HOME|HOUSE)\b', text):
        return "single_family"
    return None


SECONDARY_SCOPES = {
    ("City Commercial Permit", "Accessory"): "accessory_structure",
    ("City Commercial Permit", "Additions"): "addition",
    ("City Commercial Permit", "New"): "utility_structure",
    ("City Commercial Permit", "Tenant Improvement"): "tenant_improvement",
    ("Residential Permit", "Accessory"): "accessory_structure",
    ("Residential Permit", "Addition"): "addition",
    ("Residential Permit", "Alteration"): "remodel_alteration",
    ("Residential Permit", "Repair"): "repair",
}


def reviewed_secondary_use_and_work(source_type, subtype, structure_type, description):
    scope = SECONDARY_SCOPES.get((source_type, subtype))
    if not scope:
        return None
    if scope == "utility_structure" and not re.match(r'^PUMP\s*HOUSE\b', description.upper()):
        return None
    if scope in {"accessory_structure", "utility_structure"}:
        use = "accessory_other"
    elif source_type == "City Commercial Permit":
        use = "commercial"
    elif scope == "addition" and re.search(r'\bsingle[- ]family residence\b', description, re.IGNORECASE):
        use = "single_family"
    else:
        use = "residential_unspecified"
    if structure_type == "Solar Panels" and scope == "remodel_alteration":
        scope = "trade_work"
    return use, scope


def _secondary_rows(review, edition, observed):
    printed = {
        (row["source_type"], row["source_subtype"]): (
            row["printed_row_count"], row["printed_units"],
            row["printed_square_footage"], Decimal(row["printed_valuation"]))
        for row in review["secondary_printed_sections"]
    }
    if printed.keys() != SECONDARY_SCOPES.keys() or sum(row[0] for row in printed.values()) != 24:
        raise ValueError("Caldwell secondary work sections do not match the reviewed source.")
    totals = {section: [0, 0, 0, Decimal(0)] for section in printed}
    accepted = {}
    for row in review["secondary_issues"]:
        section = row["source_type"], row["source_subtype"]
        scope = reviewed_secondary_use_and_work(*section, row["source_structure_type"], row["description"])
        permit_id = row["permit_id"]
        key = f"ID:CALDWELL:{permit_id}"
        issue = date.fromisoformat(row["issue_date"])
        page = row["page"]
        if (key in observed or not re.fullmatch(r"B[CR]26-[0-9]{6}", permit_id)
                or row["status"] != "Issued" or not date(2026, 11, 1) <= issue <= date(2026, 11, 30)
                or not isinstance(row["address"], str) or not row["address"].strip()
                or type(page) is not int or page != (1 if section[0] == "City Commercial Permit"
                    else 18 if section[1] == "Repair" else 16)
                or scope is None or tuple(row["reviewed_classification"]) != scope
                or type(row["reported_units"]) is not int or row["reported_units"] < 0
                or type(row["square_feet"]) is not int or row["square_feet"] < 0
                or not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", row["valuation_as_printed"])):
            raise ValueError("Caldwell secondary building record failed identity or printed-scope validation.")
        observed.add(key)
        for index, value in enumerate((1, row["reported_units"], row["square_feet"], Decimal(row["valuation_as_printed"]))):
            totals[section][index] += value
        contractor = row.get("contractor_company")
        if contractor is not None and (not isinstance(contractor, str) or not 0 < len(contractor.strip()) <= 240):
            raise ValueError("Caldwell secondary contractor organization is invalid.")
        permit = Permit(
            state="ID", jurisdiction=ISSUER, permit_number=permit_id, issued_date=row["issue_date"],
            permit_type=section[1], address=row["address"], source_name=SOURCE,
            source_url=f'{edition["url"]}#page={page}', project_name=row["description"], city=ISSUER,
            county="Canyon", valuation=float(row["valuation_as_printed"]), contractor=contractor, status="Issued",
            first_seen_at=review["reviewed_at"], last_seen_at=review["reviewed_at"],
            raw={"source_pdf_sha256": edition["sha256"], "source_pdf_page": page, "secondary": True,
                 "source_type": section[0], "source_subtype": section[1],
                 "source_structure_type": row["source_structure_type"],
                 "source_units": row["reported_units"], "source_square_feet": row["square_feet"],
                 "source_conflict": row.get("scope_note")},
        )
        accepted[key] = (permit, None)
    if {section: tuple(row) for section, row in totals.items()} != printed:
        raise ValueError("Caldwell secondary building figures do not reconcile to the printed report.")
    return accepted


def _supplement_rows(path, edition, original, generated):
    if not path.is_file():
        return None, {}
    review = json.loads(path.read_text(encoding="utf-8"))
    reviewed_at = datetime.fromisoformat(review["reviewed_at"])
    if (review["schema_version"] != 1 or review["section"] != "New Residential"
            or review["report_url"] != edition["url"] or review["report_sha256"] != edition["sha256"]
            or reviewed_at.utcoffset() != timedelta(0)
            or reviewed_at < datetime.fromisoformat(edition["reviewed_at"])):
        raise ValueError("Caldwell supplemental review does not match the accepted report edition.")
    if reviewed_at > generated:
        return None, {}

    observed = set(original)
    pages = Counter({REVIEWED_PAGE: len(original)})
    units_total = sum(permit.units for permit in original.values())
    area_total = sum(permit.raw["source_square_feet"] for permit in original.values())
    valuation_total = sum(Decimal(permit.raw["source_valuation"]) for permit in original.values())
    accepted = {}
    for row in [*review["additional_issues"], *review["withheld"]]:
        permit_id = row["permit_id"]
        day = date.fromisoformat(row["issue_date"])
        key = f"ID:CALDWELL:{permit_id}"
        page = row["page"]
        if (key in observed or not re.fullmatch(r"BR26-[0-9]{6}", permit_id)
                or not date(2026, 11, 1) <= day <= date(2026, 11, 30)
                or row["status"] != "Issued" or type(page) is not int or page not in (16, 17, 18)
                or not isinstance(row["address"], str) or not row["address"].strip()
                or not isinstance(row["description"], str) or not row["description"].strip()
                or row["source_structure_type"] not in {"Townhome", "Single Family Dwelling"}
                or type(row["units"]) is not int or row["units"] < 0
                or type(row["square_feet"]) is not int or row["square_feet"] < 1
                or not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", row["valuation_as_printed"])):
            raise ValueError("Caldwell supplemental record failed source page, identity or date reconciliation.")
        observed.add(key)
        pages[page] += 1
        units_total += row["units"]
        area_total += row["square_feet"]
        valuation_total += Decimal(row["valuation_as_printed"])

    if (pages != Counter({16: 22, 17: 41, 18: 12}) or len(review["withheld"]) != 9
            or (units_total, area_total, valuation_total) != (75, 189759, Decimal("18196532.68"))):
        raise ValueError("Caldwell New Residential rows or measures disagree with printed section totals.")
    breakdown = Counter()
    for row in review["additional_issues"]:
        use = reviewed_new_residential_use(row["description"], row["source_structure_type"])
        value = row["valuation_as_printed"]
        contractor = row["contractor_company"]
        if (use is None or row["building_subtype"] != use
                or not isinstance(contractor, str) or not 0 < len(contractor.strip()) <= 240):
            raise ValueError("Caldwell did not verify building use and work scope for a supplemental issue.")
        breakdown[use] += 1
        permit = classify_permit(Permit(
            state="ID", jurisdiction=ISSUER, permit_number=row["permit_id"], issued_date=row["issue_date"],
            permit_type=SCOPE if use == "single_family" else "New townhome dwelling",
            address=row["address"], source_name=SOURCE, source_url=f'{edition["url"]}#page={row["page"]}',
            project_name=row["description"], city=ISSUER, county="Canyon",
            units=row["units"], valuation=float(value), contractor=contractor, status="Issued",
            first_seen_at=review["reviewed_at"], last_seen_at=review["reviewed_at"],
            raw={"issue_date_verified": True, "manual_review_at": review["reviewed_at"],
                 "source_pdf_sha256": edition["sha256"], "source_pdf_page": row["page"],
                 "source_work_type": "Residential Permit / New Construction",
                 "source_valuation": value, "source_square_feet": row["square_feet"],
                 "source_structure_type": row["source_structure_type"]},
        ))
        if use == "single_family" and not permit.qualifies:
            raise ValueError("A reviewed detached dwelling failed the existing opportunity classifier.")
        accepted[permit.key] = (permit, use)
    if breakdown != Counter(single_family=54, townhome=6):
        raise ValueError("Caldwell supplemental use totals changed after review.")
    for row in review["withheld"]:
        if (reviewed_new_residential_use(row["description"], row["source_structure_type"]) is not None
                or not row.get("reason") or row["work_scope"] not in {"plan_revision", "administrative_revision"}):
            raise ValueError("Caldwell supplemental exclusion lacks a documented scope limitation.")
    accepted.update(_secondary_rows(review, edition, observed))
    return review["reviewed_at"], accepted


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
    edition, original = _read_edition(path)
    reviewed_at = edition["reviewed_at"]
    generated = datetime.fromisoformat(generated_at)
    if datetime.fromisoformat(reviewed_at) > generated:
        return None
    supplemental_at, supplemental = _supplement_rows(root / SUPPLEMENT_FILE, edition, original, generated)
    batches = [(reviewed_at, {key: (permit, "single_family") for key, permit in original.items()})]
    if supplemental_at is not None:
        batches.append((supplemental_at, supplemental))

    # Reconcile all identities before observing any row or adding any opportunity.
    for observed_at, permits in batches:
        for key, (permit, use) in permits.items():
            prior = existing.get(key)
            prior_progress = progress.permits.get(key) or {}
            if ((prior and prior.issued_date != permit.issued_date)
                    or prior_progress.get("issue_date") not in (None, permit.issued_date)):
                raise ValueError("Caldwell archived issuance conflicts with previously published evidence.")

    latest = max(permit.issued_date for _, permits in batches for permit, _ in permits.values())
    for observed_at, permits in batches:
        progress_rows = []
        for key, (permit, use) in permits.items():
            if (progress.permits.get(key) or {}).get("issue_date") is None:
                row = issued_progress(permit, evidence_version="caldwell-reviewed-v1")
                evidence = {"source_name": SOURCE, "source_url": permit.source_url, "basis": "source_reported"}
                row.update(city=permit.city, county=permit.county, jobsite_area="municipal",
                           geography_source_url=ARCHIVE_URL,
                           field_evidence={field: evidence for field in ("address", "units", "valuation") if field in row})
                if structure_type := permit.raw.get("source_structure_type"):
                    row["source_evidence"]["permit_type"] = structure_type
                if permit.raw.get("secondary"):
                    row["source_evidence"].update({
                        "caldwell_report_type": permit.raw["source_type"],
                        "caldwell_report_subtype": permit.raw["source_subtype"],
                        "caldwell_reported_units": str(permit.raw["source_units"]),
                        "caldwell_reported_square_feet": str(permit.raw["source_square_feet"]),
                        "caldwell_original_description": permit.project_name,
                    })
                    if conflict := permit.raw["source_conflict"]:
                        row["evidence_conflicts"] = [conflict]
                if permit.contractor:
                    row["named_parties"] = [{"name": permit.contractor, "role": "contractor",
                                             "source_role": "Contractor", "source_url": permit.source_url}]
                progress_rows.append(row)
        batch_latest = max(permit.issued_date for permit, _ in permits.values())
        progress.observe(SOURCE, ARCHIVE_URL, progress_rows, observed_at,
                         latest_official_record_date=batch_latest, default_issuer=("ID", ISSUER))
        for key, (permit, use) in permits.items():
            # The legacy opportunities and category feeds have no separate townhome category.
            if use == "single_family":
                existing.setdefault(key, permit)

    note = ("Partial reviewed November 2026 edition: six detached-home issuances visually verified "
            "on page 16, latest November 4. The report's 75 residential new-construction entries include "
            "townhouse and firewall work. Review the remaining November rows and the next December edition.")
    if supplemental:
        note = ("Partial reviewed November 2026 edition. All 691 report rows reconciled to printed section counts. "
                "The building ledger includes 60 detached homes, six townhomes and 24 separate work permits. "
                "The nine townhome revision rows remain outside the issued-building import. "
                "Trade, fire, planning and administrative sections remain outside this reviewed building scope. "
                "Townhomes and secondary work are available in the building ledger and Scout issued exports.")
    return {
        "source": COLLECTOR, "source_url": ARCHIVE_URL, "status": "manual",
        "manual_review_at": supplemental_at or reviewed_at, "last_attempt_at": supplemental_at or reviewed_at,
        "latest_issued_date": latest, "report_period_end": edition["period_end"],
        "records_seen": 99 if supplemental else 6, "qualifying_records": 60 if supplemental else 6,
        "progress_retained_records": sum(key in progress.permits for _, permits in batches for key in permits),
        "progress_issuer": ISSUER, "progress_source_name": SOURCE, "progress_complete": False,
        "note": note + " Scheduled runs republish these reviewed rows without connecting to the City source.",
    }
