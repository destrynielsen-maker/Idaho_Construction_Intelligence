"""Evidence-backed Idaho jobsite geography, independent of permit issuer."""

import re
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit


@dataclass(frozen=True)
class SourceScope:
    county: str
    hostname: str
    path: str
    evidence_url: str
    city: str | None = None
    unincorporated: bool = False
    fragment: str = ""


# City/county pairs were checked against Census place relationships and ITD city limits.
# https://www2.census.gov/geo/docs/reference/codes2020/place/st16_id_place2020.txt
# https://gisp.itd.idaho.gov/server/rest/services/GDWarehouse/PoliticalBoundaries/FeatureServer/1
# County-wide and mixed service areas establish the county alone.
MERIDIAN_BUILDING = "https://about.meridiancity.org/community-development/building/"
NAMPA_REPORTS = "https://www.cityofnampa.us/427/Permit-Reports"
NAMPA_PORTAL = SourceScope(
    "Canyon", "nampaid-energovpub.tylerhost.net", r"/Apps/SelfService", NAMPA_REPORTS,
    city="Nampa", fragment=r"/permit/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}",
)
NAMPA_REPORT = SourceScope(
    "Canyon", "www.cityofnampa.us", r"/DocumentCenter/View/\d+/Weekly-Permit-Activity-Report[^/]*",
    NAMPA_REPORTS, city="Nampa",
)
BOISE_ACCELA = SourceScope(
    "Ada", "permits.cityofboise.org", r"/CitizenAccess/Cap/CapDetail\.aspx",
    "https://permits.cityofboise.org/CitizenAccess/Default.aspx?TabName=Building&module=Building", city="Boise",
)

SOURCE_SCOPES = {
    ("Ada County", "Ada County building application tracker"): SourceScope(
        "Ada", "gisprodapi.adacounty.id.gov",
        r"/arcgis/rest/services/DevelopmentServices/Planning_and_Building/MapServer/0(?:/query)?",
        "https://adacounty.id.gov/developmentservices/wp-content/uploads/sites/37/Building-Permit-Submittal-requirements.pdf#page=1",
        unincorporated=True,
    ),
    ("Bannock County", "Bannock County monthly issued building permits"): SourceScope(
        "Bannock", "www.bannockcounty.gov", r"/wp-content/uploads/\d{4}/\d{2}/[^/]*BUILDING-PERMIT-REPORT\.pdf",
        "https://www.bannockcounty.gov/planning/",
    ),
    ("Bingham County", "Bingham County monthly issued building permit report"): SourceScope(
        "Bingham", "www.binghamid.gov",
        r"/media/Departments/PlanningandDevelopment/Building Permit Activity Reports/[^/]+/[^/]+\.pdf",
        "https://www.binghamid.gov/BuildingPermitActivityReports",
    ),
    ("Blackfoot", "City of Blackfoot issued building permit report"): SourceScope(
        "Bingham", "www.cityofblackfoot.org", r"/DocumentCenter/View/\d+/Building-Permit-Report[^/]*",
        "https://www.cityofblackfoot.org/461/Monthly-Building-Permit-Reports", city="Blackfoot",
    ),
    ("Boise", "Boise Accela (issued new buildings, 45-day window)"): BOISE_ACCELA,
    ("Boise", "City of Boise Accela Citizen Access"): BOISE_ACCELA,
    ("Canyon County", "Canyon County DSD Building Permit Tracker"): SourceScope(
        "Canyon", "maps.canyonco.org",
        r"/arcgisserver/rest/services/DSD/Building_Permits_NEW_2023/FeatureServer/1(?:/query)?",
        "https://www.canyoncounty.id.gov/development-services/dsd-gis/",
    ),
    ("Coeur d'Alene", "Coeur d'Alene Issued Permits"): SourceScope(
        "Kootenai", "building.cdaid.org", r"/Reports/IssuedPermits",
        "https://building.cdaid.org/Reports/IssuedPermits", city="Coeur d'Alene",
    ),
    ("Coeur d'Alene", "Coeur d'Alene reviewed historical building cases"): SourceScope(
        "Kootenai", "building.cdaid.org", r"/Permits",
        "https://www.cdaid.org/government/departments/building-services/reports/", city="Coeur d'Alene",
    ),
    ("Coeur d'Alene", "Coeur d'Alene individual issued dwelling cases"): SourceScope(
        "Kootenai", "building.cdaid.org", r"/Permits",
        "https://www.cdaid.org/government/departments/building-services/reports/", city="Coeur d'Alene",
    ),
    ("Eagle", "City of Eagle weekly building permit report"): SourceScope(
        "Ada", "lf.cityofeagle.org", r"/WebLink/DocView\.aspx",
        "https://www.cityofeagle.org/DocumentCenter/View/6164#page=1", city="Eagle",
    ),
    ("Emmett", "City of Emmett monthly building permit approval report"): SourceScope(
        "Gem", "www.cityofemmett.org", r"/_files/ugd/[^/]+\.pdf",
        "https://www.cityofemmett.org/building-permits-issued", city="Emmett",
    ),
    ("Fruitland", "City of Fruitland manually reviewed issued building reports"): SourceScope(
        "Payette", "www.fruitland.org",
        r"/vertical/sites/\{0D05ADA3-D512-48E7-8B13-DA20B51EAD7F\}/uploads/[^/]+\.pdf",
        "https://www.fruitland.org/building-reports", city="Fruitland",
    ),
    ("Garden City", "Garden City issued building permit CSV"): SourceScope(
        "Ada", "storage.googleapis.com", r"/juniper-media-library/464/\d{4}/\d{2}/[^/]+\.csv",
        "https://gardencityidaho.org/departments/development-services/activity-reports/", city="Garden City",
    ),
    ("Hailey", "City of Hailey detailed issued building permit report"): SourceScope(
        "Blaine", "haileycityhall.org", r"/wp-content/uploads/\d{4}/\d{2}/[^/]+\.pdf",
        "https://haileycityhall.org/community-development/building-services/building-inspections-permit-reports/",
        city="Hailey",
    ),
    ("Idaho Falls", "City of Idaho Falls Cityworks GIS"): SourceScope(
        "Bonneville", "app04.cityworksonline.com",
        r"/CLIENT_IdahoFallsID/gis/1/1/rest/services/qe/FeatureServer/52/query",
        "https://idahofallsidaho.gov/1980/Apply-for-a-Permit", city="Idaho Falls",
    ),
    ("Jefferson County", "Jefferson County monthly building application report"): SourceScope(
        "Jefferson", "www.jcgov.us", r"/DocumentCenter/View/\d+/[^/]*Monthly-Building-Statistic-Report[^/]*",
        "https://jcgov.us/231/Planning-Zoning-Building",
    ),
    ("Ketchum", "City of Ketchum Construction Activity Report"): SourceScope(
        "Blaine", "ketchumidaho.gov", r"/DocumentCenter/View/\d+/[^/]*Construction-Activity-Report[^/]*",
        "https://ketchumidaho.gov/225/Construction-Activity-Report", city="Ketchum",
    ),
    ("Kootenai County", "Kootenai County reviewed weekly issues"): SourceScope(
        "Kootenai", "kcgov.us", r"/Archive/ViewFile/Item/\d+",
        "https://www.kcgov.us/220/Building", unincorporated=True, fragment=r"page=[1-9]\d*",
    ),
    ("Kootenai County", "Kootenai County weekly building permit report"): SourceScope(
        "Kootenai", "kcgov.us", r"/Archive/ViewFile/Item/\d+",
        "https://www.kcgov.us/220/Building", unincorporated=True,
    ),
    ("Kootenai County", "Kootenai County iMS reviewed historical issues"): SourceScope(
        "Kootenai", "ims.kcgov.us", r"/ims/Reports",
        "https://www.kcgov.us/220/Building", unincorporated=True,
    ),
    ("Kootenai County", "Kootenai County iMS daily issued buildings"): SourceScope(
        "Kootenai", "ims.kcgov.us", r"/ims/Reports",
        "https://www.kcgov.us/220/Building", unincorporated=True,
    ),
    ("Kootenai County", "Kootenai County iMS reviewed issued dwellings"): SourceScope(
        "Kootenai", "ims.kcgov.us", r"/ims/Reports",
        "https://www.kcgov.us/220/Building", unincorporated=True,
    ),
    ("Meridian", "City of Meridian New Construction Permit GIS"): SourceScope(
        "Ada", "gis.meridiancity.org", r"/server/rest/services/CD/COMPASS_Tracking/FeatureServer/0(?:/query)?",
        MERIDIAN_BUILDING, city="Meridian",
    ),
    ("Meridian", "Meridian permit report"): SourceScope(
        "Ada", "about.meridiancity.org", r"/media/[^/]+/(?:building-|bldg)monthlypermits\.pdf",
        MERIDIAN_BUILDING, city="Meridian",
    ),
    ("Nampa", "City of Nampa Civic Access"): NAMPA_PORTAL,
    ("Nampa", "Nampa Civic Access (issued new dwellings only)"): NAMPA_PORTAL,
    ("Nampa", "Nampa Civic Access reviewed November new detached homes"): NAMPA_PORTAL,
    ("Nampa", "Nampa Civic Access (two commercial building permit types)"): NAMPA_PORTAL,
    ("Nampa", "Nampa permit report"): NAMPA_REPORT,
    ("Nampa", "Nampa weekly permit activity report"): NAMPA_REPORT,
}


def _https_url(value):
    if not isinstance(value, str):
        return None
    try:
        url = urlsplit(value)
        if url.scheme == "https" and url.hostname and url.username is None and url.port in (None, 443):
            return url
    except (TypeError, ValueError):
        pass
    return None


def _location(value):
    value = value.strip() if isinstance(value, str) else ""
    return value if value and value.casefold() != "unknown" else None


def _matches_scope(scope, source_url, county, city):
    url = _https_url(source_url)
    if not url or url.hostname != scope.hostname or not re.fullmatch(scope.path, unquote(url.path), re.IGNORECASE):
        return False
    if scope.fragment and not re.fullmatch(scope.fragment, url.fragment, re.IGNORECASE):
        return False
    if county and county.casefold() != scope.county.casefold():
        return False
    return not city or (not scope.unincorporated and (not scope.city or city.casefold() == scope.city.casefold()))


def resolve_jobsite_geography(row):
    """Return confirmed physical geography fields, leaving unsupported values unknown."""
    county = _location(re.sub(r"\s+County$", "", _location(row.get("county")) or "", flags=re.IGNORECASE))
    city = _location(row.get("city"))
    area = row.get("jobsite_area")
    evidence_url = row.get("geography_source_url")
    evidence_url = evidence_url if _https_url(evidence_url) else None
    if (area == "municipal" and not city) or (area == "unincorporated" and (city or not county)):
        area = None
    if area not in ("municipal", "unincorporated"):
        area = None

    issuer = row.get("issuer") or row.get("jurisdiction")
    scope = SOURCE_SCOPES.get((issuer, row.get("source_name")))
    if row.get("state") == "ID" and row.get("record_kind", "building_permit") == "building_permit" and scope:
        scope_area = "municipal" if scope.city else "unincorporated" if scope.unincorporated else None
        if (not area or not scope_area or area == scope_area) and _matches_scope(scope, row.get("source_url"), county, city):
            county = county or scope.county
            city = city or scope.city
            area = area or scope_area
            evidence_url = evidence_url or scope.evidence_url

    return {"county": county, "city": city, "jobsite_area": area, "geography_source_url": evidence_url}
