"""Typed evidence from the City of Hayden and City of Twin Falls monthly reports."""
import re

from .issued_progress import issued_progress

VERSION = 'city-issued-contractor-v1'
REPORTS = {
    'Hayden': re.compile(r'https://cms2\.revize\.com/revize/haydenid/Docs/Government/Departments/Building/'
                         r'Reports/PermitsIssued(?:0[1-9]|1[0-2])-20\d\d\.pdf(?:\?t=\d+)?#page=[1-9]\d*', re.I),
    'Twin Falls': re.compile(r'https://www\.tfid\.org/Archive/ViewFile/Item/\d+#page=[1-9]\d*'),
}
TWIN_FALLS_MONTHLY = 'Twin Falls monthly issued residential reports'
TWIN_FALLS_DETACHED = 'Single-family Residential (detached)'
TWIN_FALLS_DUPLEX = 'Duplex (2-family dwelling on one lot)'
TWIN_FALLS_TOWNHOUSE = 'Townhouse (3+ single family attached)'
USES = {
    'Hayden': {'Com New Construction': 'commercial', 'Res Single Family': 'single_family', 'Res Townhome': 'townhome'},
    'Twin Falls': {TWIN_FALLS_DETACHED: 'single_family', 'Multi-Family': 'multifamily',
                   TWIN_FALLS_DUPLEX: 'multifamily', TWIN_FALLS_TOWNHOUSE: 'townhome'},
}
COMPANY = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9 &',.\-]{0,160} (?:LLC|INC\.?|CONSTRUCTION|HOMES|DRAFTING)(?: - ID)?", re.I
)


def reported_use(issuer, url, kind):
    if issuer in REPORTS and REPORTS[issuer].fullmatch(url):
        return USES[issuer].get(kind)
    return None


def reported_company(company):
    # Do not infer a firm by truncating a mixed cell.
    return (COMPANY.fullmatch(company or '')
            and not re.search(r'\b(?:owner|applicant|contact|phone|email|LLC|INC)\b.*\b(?:LLC|INC|construction|homes|drafting)\b', company, re.I)
            and not re.search(r'\d{3}[-. ]?\d{3}[-. ]?\d{4}', company))


def city_issued_record(permit):
    raw = permit.raw
    source_type = raw['source_type']
    if not reported_use(permit.jurisdiction, permit.source_url, source_type):
        raise ValueError('Unexpected report or building class for City contractor evidence')
    named = raw.get('contractor_role') == 'City-reported contractor' and reported_company(permit.contractor)
    row = issued_progress(permit, evidence_version=VERSION, party_role='contractor' if named else None,
                          source_role='Contractor')
    row['source_evidence'].update(permit_type=source_type, pdf_page=permit.source_url.rsplit('=', 1)[1])
    return row
