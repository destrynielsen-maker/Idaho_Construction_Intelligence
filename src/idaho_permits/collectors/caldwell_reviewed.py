"""Replay reviewed issues from the City of Caldwell building reports."""

from calendar import monthrange
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
import re
from urllib.parse import urlsplit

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
EDITIONS_DIR = "data/caldwell-reviewed-editions"
JUNE_REPORT_URL = "https://www.cityofcaldwell.org/files/assets/city/v/4/building/documents/permit-apps/june-2026.pdf"
JUNE_REPORT_SHA256 = "42737cd6dfc4f2ae37e25f02d712a71dd042d14450dd6cac358eb2e12cb69dde"
JULY_REPORT_URL = (
    "https://www.cityofcaldwell.org/files/assets/city/v/1/building/documents/permit-apps/"
    "july-2026-building-report.pdf"
)
JULY_REPORT_SHA256 = "0267505967f5a1c8dfb0319633eb38067fe4fc905e14a7be403ef3c332d37a19"
SIX_PANEL_EDITIONS = {
    "2026-06": {
        "panel_layout": "june-2026-six-panel", "report_url": JUNE_REPORT_URL, "report_sha256": JUNE_REPORT_SHA256,
        "pdf_pages": 246, "identity_pages": range(75, 82), "detached_label": "Single Family Dwelling",
    },
    "2026-07": {
        "panel_layout": "july-2026-six-panel", "report_url": JULY_REPORT_URL, "report_sha256": JULY_REPORT_SHA256,
        "pdf_pages": 144, "identity_pages": range(20, 25), "detached_label": "Single Family Dwellin",
    },
    "2026-08": {
        "panel_layout": "august-2026-six-panel",
        "report_url": "https://www.cityofcaldwell.org/files/assets/city/v/1/building/documents/permit-apps/august-2026.pdf",
        "report_sha256": "3bad1ba1d05ce966ef1a1aa0f2d99d71eb7ac42fa1df34a233e5381d8cb1bb2c",
        "pdf_pages": 138, "identity_pages": range(20, 24), "detached_label": "Single Family Dwe",
    },
}
REVIEWED_PAGE = 16
SCOPE = "New single-family dwelling"


def reviewed_new_residential_use(description, structure_type=None, *, edition=None):
    """Classify a primary building only when the reviewed work text supports it."""
    text = ' '.join(str(description or '').upper().split())
    if re.search(r'FIRE\s*WALL|\bREVISION\b|\bPLAN\s+MOD|OCCUPANCY GROUP|\bMANUAL J\b|\bFEE\b', text):
        return None
    if structure_type == "Two Family Dwelling" and re.match(r"^NEW (?:2|TWO) FAMILY DUPLEX\b", text):
        return "multifamily"
    explicit_detached = (structure_type == "Single Family Dwelling"
                         and text.startswith("RESIDENTIAL NEW CONSTRUCTION "))
    if edition == "2026-06" and structure_type == "Single Family Dwelling" and text == "CONSTRUCTION OF NEW SINGLE FAMILY DWELLING":
        return "single_family"
    lot_first_detached = (edition in {"2026-06", "2026-07"} and structure_type == "Single Family Dwelling"
                          and re.fullmatch(r"[0-9]+-[0-9]+ .+ - NEW SINGLE FAMILY DWELLING", text))
    if not explicit_detached and not lot_first_detached and not re.match(r'^NEW (?:SFD|SINGLE FAMILY DWELLING|TOWN\s*(?:HOME|HOUSE))\b', text):
        return None
    # Some City rows say NEW SFD in the description and identify Townhome
    # explicitly in the separate Structure Type column.
    if structure_type == "Townhome":
        return "townhome"
    if structure_type in (None, "Single Family Dwelling") and not re.search(r'\bTOWN\s*(?:HOME|HOUSE)\b', text):
        return "single_family"
    return None


NOVEMBER_SECONDARY_SCOPES = {
    ("City Commercial Permit", "Accessory"): "accessory_structure",
    ("City Commercial Permit", "Additions"): "addition",
    ("City Commercial Permit", "New"): "utility_structure",
    ("City Commercial Permit", "Tenant Improvement"): "tenant_improvement",
    ("Residential Permit", "Accessory"): "accessory_structure",
    ("Residential Permit", "Addition"): "addition",
    ("Residential Permit", "Alteration"): "remodel_alteration",
    ("Residential Permit", "Repair"): "repair",
}


SECONDARY_SCOPES = {**NOVEMBER_SECONDARY_SCOPES, ("City Commercial Permit", "Repair"): "repair"}


def reviewed_secondary_use_and_work(source_type, subtype, structure_type, description):
    scope = SECONDARY_SCOPES.get((source_type, subtype))
    if not scope:
        return None
    if scope == "utility_structure" and not re.search(
            r"^PUMP\s*HOUSE\b|\bSUB PUMP\s*HOUSE$", description.upper()):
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
    if printed.keys() != NOVEMBER_SECONDARY_SCOPES.keys() or sum(row[0] for row in printed.values()) != 24:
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


def reviewed_edition_pdf(url, *, with_page=False):
    parts = urlsplit(url)
    valid_page = bool(re.fullmatch(r"page=[1-9][0-9]*", parts.fragment)) if with_page else not parts.fragment
    return (parts.scheme == "https" and parts.netloc in {"cityofcaldwell.org", "www.cityofcaldwell.org"}
            and parts.path.lower().endswith(".pdf") and not parts.query and valid_page)


def reviewed_commercial_design_scope(permit_type, design_case, design_url):
    if (permit_type == ("City Commercial Permit", "New")
            and isinstance(design_case, str) and re.fullmatch(r"DR[0-9]{2}-[0-9]{6}", design_case)
            and isinstance(design_url, str) and reviewed_edition_pdf(design_url, with_page=True)):
        return "commercial", "new_construction"
    return None


def _reviewed_edition(path, generated):
    review = json.loads(path.read_text(encoding="utf-8"))
    observed = datetime.fromisoformat(review["reviewed_at"])
    start = date.fromisoformat(f'{review["edition"]}-01')
    end = start.replace(day=monthrange(start.year, start.month)[1])
    if (review["schema_version"] != 1 or path.stem != review["edition"]
            or observed.utcoffset() != timedelta(0) or observed.date() < end
            or not reviewed_edition_pdf(review["report_url"])
            or not re.fullmatch(r"[a-f0-9]{64}", review["report_sha256"])
            or type(review["pdf_pages"]) is not int or review["pdf_pages"] < 1):
        raise ValueError("Caldwell reviewed edition identity failed verification.")
    if observed > generated:
        return None

    july = review["edition"] == "2026-07"
    six_panel = SIX_PANEL_EDITIONS.get(review["edition"])
    layout_fields = ("panel_layout", "report_url", "report_sha256", "pdf_pages")
    if ((six_panel and any(review.get(field) != six_panel[field] for field in layout_fields))
            or (six_panel is None and review.get("panel_layout") is not None)):
        raise ValueError("Caldwell reviewed edition panel layout does not match its official source.")

    accepted = {}
    permit_ids = set()
    sections = set()
    count = 0
    for section in review["sections"]:
        publisher_scope = section["source_type"], section["source_subtype"]
        primary = publisher_scope == ("Residential Permit", "New Construction")
        if (publisher_scope in sections or (not primary and publisher_scope not in SECONDARY_SCOPES)
                or (six_panel and not primary)):
            raise ValueError("Caldwell reviewed edition section is duplicate or unsupported.")
        sections.add(publisher_scope)
        totals = [0, 0, 0, Decimal(0), Decimal(0)]
        for row in section["rows"]:
            permit_id, page = row["permit_id"], row["page"]
            status, issued_date = row["status"], row["issue_date"]
            if status == "Issued" and isinstance(issued_date, str):
                reported_date = date.fromisoformat(issued_date)
            elif ((status == "Under Review" or (july and status == "Approved"))
                  and issued_date is None and row.get("withheld_reason")
                  and row.get("withheld_kind") == "non_issued_status"):
                reported_date = date.fromisoformat(row["reported_issue_column_date"])
            else:
                raise ValueError("Caldwell reviewed edition row failed source status validation.")
            description, address = row["description"], row["address"]
            units, area = row["reported_units"], row["square_feet"]
            valuation, fee = row["valuation_as_printed"], row["fees_as_printed"]
            contractor = row.get("contractor_company")
            if (not re.fullmatch(r"B[CR][0-9]{2}-[0-9]{6}", permit_id) or permit_id in permit_ids
                    or not start <= reported_date <= end
                    or type(page) is not int or not 1 <= page <= review["pdf_pages"]
                    or not description.strip() or not address.strip()
                    or type(units) is not int or units < 0 or type(area) is not int or area < 0
                    or not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", valuation)
                    or not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", fee)
                    or (contractor is not None and not 0 < len(contractor.strip()) <= 240)):
                raise ValueError("Caldwell reviewed edition row failed source validation.")
            panels = row.get("evidence_panels")
            if six_panel:
                span = review["pdf_pages"] // 6
                if review["edition"] == "2026-06":
                    # June puts type before identity, contractor with status, and units with issuance.
                    expected = {"type": page - span, "address": page + span, "description": page + 2 * span,
                                "status": page + 3 * span, "issue": page + 4 * span}
                else:
                    expected = {"address": page + span, "description": page + 2 * span, "status": page + 3 * span,
                                "contractor_units": page + 4 * span, "issue": page + 5 * span}
                if page not in six_panel["identity_pages"] or panels != expected:
                    raise ValueError("Caldwell reviewed six-panel evidence is out of sequence.")
            elif panels is not None:
                panel_span, remainder = divmod(review["pdf_pages"], 5)
                expected = {"description": page + panel_span, "status": page + 2 * panel_span,
                            "issue": page + 3 * panel_span}
                if remainder or not panel_span < page <= 2 * panel_span or panels != expected:
                    raise ValueError("Caldwell reviewed edition evidence panels are out of sequence.")
            permit_ids.add(permit_id)
            for index, value in enumerate((1, units, area, Decimal(valuation), Decimal(fee))):
                totals[index] += value
            if row.get("withheld_reason"):
                continue
            structure_type = row["source_structure_type"]
            printed_structure = None
            if six_panel:
                printed_structure = structure_type
                if structure_type == six_panel["detached_label"]:
                    structure_type = "Single Family Dwelling"
                elif structure_type != "Townhome":
                    raise ValueError("Caldwell issued building use lacks a readable structure label.")
            design = row.get("matched_design_review")
            if primary:
                use = reviewed_new_residential_use(description, structure_type, edition=review["edition"])
                required_units = 2 if use == "multifamily" else 1
                scope = (use, "new_construction") if use and units == required_units and area > 0 and not design else None
            elif design:
                match_name = " ".join(design["matching_project_name"].casefold().split())
                same_address = " ".join(address.upper().split()) == " ".join(design["jobsite_address"].upper().split())
                if (not same_address or len(match_name.split()) < 2 or match_name not in description.casefold()
                        or match_name not in design["city_project_name"].casefold()
                        or (design["source_type"], design["work_scope"], design["status"]) != ("Design Review", "New Construction", "Approved")
                        or area <= 0):
                    raise ValueError("Caldwell design review does not support the issued building work scope.")
                scope = reviewed_commercial_design_scope(publisher_scope, design["case_id"], design["source_url"])
            else:
                scope = reviewed_secondary_use_and_work(*publisher_scope, structure_type, description)
            if not scope or tuple(row["reviewed_classification"]) != scope:
                raise ValueError("Caldwell reviewed building use and work scope are unsupported.")
            use, _ = scope
            permit_type = ({"single_family": SCOPE, "townhome": "New townhome dwelling",
                            "multifamily": "New two-family dwelling"}[use]
                           if primary else publisher_scope[1])
            permit = Permit(
                state="ID", jurisdiction=ISSUER, permit_number=permit_id, issued_date=reported_date.isoformat(),
                permit_type=permit_type, address=address, source_name=SOURCE, city=ISSUER, county="Canyon",
                source_url=f'{review["report_url"]}#page={page}', project_name=description,
                valuation=float(valuation), units=units if primary else None, contractor=contractor, status="Issued",
                first_seen_at=review["reviewed_at"], last_seen_at=review["reviewed_at"],
                raw={"source_pdf_sha256": review["report_sha256"], "source_pdf_page": page,
                     "reviewed_edition": True,
                     "source_structure_type": structure_type, "source_structure_as_printed": printed_structure,
                     "secondary": not primary,
                     "source_type": publisher_scope[0], "source_subtype": publisher_scope[1],
                     "source_units": units, "source_square_feet": area, "source_valuation": valuation,
                     "source_conflict": row.get("scope_note"), "matched_design_review": design,
                     "evidence_panels": {name: f'{review["report_url"]}#page={panel}'
                                         for name, panel in (panels or {}).items()}},
            )
            accepted[permit.key] = (permit, None)
        printed = section["printed_totals"]
        if totals != [printed["records"], printed["units"], printed["square_feet"],
                      Decimal(printed["valuation"]), Decimal(printed["fees"])]:
            raise ValueError("Caldwell reviewed edition section differs from its printed totals.")
        count += totals[0]
    if not sections:
        raise ValueError("Caldwell reviewed edition must reconcile at least one printed section.")
    return review["edition"], end.isoformat(), review["reviewed_at"], count, accepted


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

    editions = [edition_review for path in sorted((root / EDITIONS_DIR).glob("*.json"))
                if (edition_review := _reviewed_edition(path, generated)) is not None]
    for name, _, observed_at, _, permits in editions:
        if name == "2026-11":
            raise ValueError("Caldwell November edition is already reviewed through the existing manifest.")
        if permits:
            batches.append((observed_at, permits))

    # Reconcile all identities before observing any row or adding any opportunity.
    seen = set()
    for _, permits in batches:
        for key, (permit, _) in permits.items():
            if key in seen:
                raise ValueError("Caldwell archived issuance is duplicated across reviewed editions.")
            seen.add(key)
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
                version = "caldwell-reviewed-edition-v1" if permit.raw.get("reviewed_edition") else "caldwell-reviewed-v1"
                row = issued_progress(permit, evidence_version=version)
                evidence = {"source_name": SOURCE, "source_url": permit.source_url, "basis": "source_reported"}
                row.update(city=permit.city, county=permit.county, jobsite_area="municipal",
                           geography_source_url=ARCHIVE_URL,
                           field_evidence={field: evidence for field in ("address", "units", "valuation") if field in row})
                if panels := permit.raw.get("evidence_panels"):
                    row["source_status_url"] = panels["status"]
                    row["source_evidence"].update(
                        caldwell_report_description_url=panels["description"],
                        caldwell_report_issue_url=panels["issue"],
                        caldwell_reported_square_feet=str(permit.raw["source_square_feet"]),
                        reported_valuation=permit.raw["source_valuation"],
                    )
                    fact_panels = {"units": panels.get("contractor_units", panels["issue"]),
                                   "valuation": panels["issue"]}
                    if "address" in panels:
                        fact_panels["address"] = panels["address"]
                        row["source_evidence"].update(
                            caldwell_report_address_url=panels["address"],
                            caldwell_report_structure_as_printed=permit.raw["source_structure_as_printed"],
                        )
                    if "contractor_units" in panels:
                        row["source_evidence"]["caldwell_report_contractor_units_url"] = panels["contractor_units"]
                    if "type" in panels:
                        row["source_evidence"]["caldwell_report_type_url"] = panels["type"]
                    for field, link in fact_panels.items():
                        if field in row["field_evidence"]:
                            row["field_evidence"][field] = {**evidence, "source_url": link}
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
                    if design := permit.raw.get("matched_design_review"):
                        row["source_evidence"].update(caldwell_design_review_case=design["case_id"],
                                                      caldwell_design_review_url=design["source_url"])
                    if conflict := permit.raw["source_conflict"]:
                        row["evidence_conflicts"] = [conflict]
                if permit.contractor:
                    row["named_parties"] = [{"name": permit.contractor, "role": "contractor",
                                             "source_role": "Contractor",
                                             "source_url": permit.raw.get("evidence_panels", {}).get(
                                                 "contractor_units", row.get("source_status_url", permit.source_url))}]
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
    if editions:
        note += " Other partially reviewed City editions: " + "; ".join(
            f"{name} ({len(permits)} building issues from {count} reviewed section rows)"
            for name, _, _, count, permits in editions
        ) + "."
    last_review = max([supplemental_at or reviewed_at, *(observed for _, _, observed, _, _ in editions)])
    return {
        "source": COLLECTOR, "source_url": ARCHIVE_URL, "status": "manual",
        "manual_review_at": last_review, "last_attempt_at": last_review,
        "latest_issued_date": latest, "report_period_end": max([edition["period_end"], *(end for _, end, _, _, _ in editions)]),
        "records_seen": (99 if supplemental else 6) + sum(count for _, _, _, count, _ in editions),
        "qualifying_records": sum(use == "single_family" for _, permits in batches for _, use in permits.values()),
        "progress_retained_records": sum(key in progress.permits for _, permits in batches for key in permits),
        "progress_issuer": ISSUER, "progress_source_name": SOURCE, "progress_complete": False,
        "note": note + " Scheduled runs republish these reviewed rows without connecting to the City source.",
    }
