"""Preserve separately reviewed facts for matched Nampa permit cases."""
from datetime import date, datetime
from decimal import Decimal
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from .collectors.nampa_commercial import REVIEWED_CONTROLS, REVIEWED_SOURCE, REVIEWED_WINDOW, SOURCE, _issued_progress
from .collectors.nampa_css import PROGRESS_SOURCE, SEARCH_TYPE, SITE
from .progress import _evidence, _iso_date, _optional_fields, _parties, _text


ARCHIVE = Path('data/nampa-reviewed-commercial-case-details.json')
DECEMBER_ARCHIVE = Path('data/nampa-reviewed-december-commercial-case-details.json')
DECEMBER_ISSUANCE = date(2026, 12, 7)
DECEMBER_CONTROLS = {
    ('COM-05596-2026', DECEMBER_ISSUANCE.isoformat(), 'Commercial New Complete Building With Tenant',
     '/permit/87b8c3b1-f308-4d49-8ae0-59d7074516bb', 'Issued'),
    ('COM-05648-2026', DECEMBER_ISSUANCE.isoformat(), 'Commercial New Complete Building With Tenant',
     '/permit/38254853-86dc-4374-8181-05a8a6ca2fd0', 'Issued'),
}
INTERMOUNTAIN_FOUNDATION = ('COM-05642-2026', '2026-11-05', 'Commercial - BLD (C) Foundation Only',
                            f'{SITE}#/permit/ae77c56d-9668-4b38-ac88-9827265ab503', 'Issued')
RESIDENTIAL_ARCHIVE = Path('data/nampa-reviewed-residential-case-details.json')
RESIDENTIAL_CASE = ('RES-18865-2026', '2026-12-14', f'{SITE}#/permit/75ff133a-6355-4a63-ba7b-26e47ad7ce77')
CASE_SOURCE = 'City of Nampa Civic Access permit detail'
COMPANY_ROLES = {
    'Agency to Notify': 'agency_to_notify',
    'Applicant': 'applicant',
    'Architect': 'architect',
    'Civil Engineer': 'civil_engineer',
    'Foreman': 'foreman',
    'Landscape Architect': 'landscape_architect',
    'Owner 1': 'owner',
    'Registered Building Contractor': 'contractor',
    'Structural Engineer': 'structural_engineer',
    'Tenant': 'tenant',
}


def _scope_evidence(case, reviewed_at):
    evidence = {'reported_scope_of_work': case['scope_of_work'], 'scope_reviewed_at': reviewed_at}
    for field in ('new_building_square_feet', 'total_building_square_feet'):
        if field == 'total_building_square_feet' and field not in case:
            continue
        value = case[field]
        if not isinstance(value, str) or not re.fullmatch(r'[1-9][0-9]*', value):
            raise ValueError('Nampa case building area must be an exact positive whole square-foot value')
        evidence[field] = value
    return _evidence(evidence)


def _design_review_evidence(case, generated):
    plan = case.get('design_review')
    if plan is None:
        return {}
    stamp = datetime.fromisoformat(plan['reviewed_at'])
    if stamp.utcoffset() is None:
        raise ValueError('Nampa design review observation must have a timezone')
    if stamp > generated:
        return {}

    url = urlsplit(plan['source_url'])
    if (plan['address'] != case['address'] or plan['parcel_number'] != case['parcel_number']
            or not re.fullmatch(r'DR-[0-9]{5}-20[0-9]{2}', plan['permit_id'])
            or url.scheme != 'https' or url.netloc != 'nampaid-energovpub.tylerhost.net' or url.query
            or url.path != '/Apps/SelfService'
            or not re.fullmatch(r'/plan/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', url.fragment)):
        raise ValueError('Nampa design review must match the building record jobsite and official Plan case')
    return _evidence(dict(related_design_review_case=plan['permit_id'], related_design_review_url=url.geturl(),
                          related_design_review_status=plan['status'],
                          related_design_review_decision_date=_iso_date(plan['decision_date'], stamp.date()),
                          related_design_review_drawing_address=plan['drawing_address_as_printed'],
                          related_design_review_attachments=' · '.join(plan['attachment_labels'])))


def _foundation_evidence(case):
    foundation = case.get('related_foundation')
    if foundation is None:
        return {}
    identity = tuple(foundation[field] for field in
                     ('permit_id', 'issue_date', 'permit_type', 'source_url', 'reported_status'))
    if case['permit_id'] != 'COM-05648-2026' or identity != INTERMOUNTAIN_FOUNDATION:
        raise ValueError('Nampa foundation detail must match the official Intermountain Gas sub-record')
    return _evidence(dict(related_foundation_permit=foundation['permit_id'],
                          related_foundation_issue_date=foundation['issue_date'],
                          related_foundation_url=foundation['source_url']))


def _verified_facts(case, reviewed_at, scope_reviewed_at, generated, controls, window):
    number, url = case['permit_id'], case['source_url']
    issue, kind, status = case['issue_date'], case['permit_type'], case['reported_status']
    _issued_progress({'id': number, 'type': kind, 'issued': issue, 'url': url, 'status': status},
                     kind, *window)
    identity = (number, issue, kind, urlsplit(url).fragment.lower())
    if identity not in {control[:4] for control in controls} or status != 'Issued':
        raise ValueError('Nampa detail case differs from its previously verified issuance')
    applied = _iso_date(case['applied_date'])
    expires = _iso_date(case['expiration_date'])
    if not applied or not expires or not applied <= issue <= expires:
        raise ValueError('Nampa detail case dates are inconsistent')
    valuation = case['reported_valuation']
    if not isinstance(valuation, str) or not re.fullmatch(r'\$[0-9]{1,3}(?:,[0-9]{3})*\.[0-9]{2}', valuation):
        raise ValueError('Nampa detail case valuation must preserve the City display')
    address = _text(case['address'], max_length=512)
    description = _text(case['description'])
    source = dict(source_name=CASE_SOURCE, source_url=url, basis='source_reported')
    details = _optional_fields(dict(address=address, valuation=float(Decimal(valuation[1:].replace(',', ''))),
                                    field_evidence={'address': source, 'valuation': source}))
    parties = _parties([
        dict(name=party['name'], role=COMPANY_ROLES[party['source_role']],
             source_role=party['source_role'], source_url=url)
        for party in case['companies']
    ])
    evidence = _evidence(dict(site_address=address, parcel_number=case['parcel_number'],
                              reported_applied_date=applied, reported_expiration_date=expires,
                              reported_case_status=status, reported_valuation=valuation,
                              case_details_reviewed_at=reviewed_at))
    if scope_reviewed_at is not None:
        evidence.update(_scope_evidence(case, scope_reviewed_at))
    evidence.update(_design_review_evidence(case, generated))
    evidence.update(_foundation_evidence(case))
    return f'ID:NAMPA:{number}', issue, url, description, details, parties, evidence


def _enrich_reviewed_residential_case(root, progress, generated):
    path = root / RESIDENTIAL_ARCHIVE
    if not path.is_file():
        return
    archive = json.loads(path.read_text(encoding='utf-8'))
    reviewed_at = archive['reviewed_at']
    reviewed = datetime.fromisoformat(reviewed_at)
    if reviewed.utcoffset() is None:
        raise ValueError('Nampa residential detail review requires a timezone')
    if reviewed > generated:
        return

    case = archive['case']
    number, issue, url = case['permit_id'], case['issue_date'], case['source_url']
    if ((number, issue, url) != RESIDENTIAL_CASE or case['permit_type'] != SEARCH_TYPE
            or case['reported_status'] != 'Issued' or reviewed.date().isoformat() < issue):
        raise ValueError('Nampa residential detail must match the reviewed City issue')

    address = _text(case['address'], max_length=512)
    parcel, valuation = case['parcel_number'], case['reported_valuation']
    if (not address or not isinstance(parcel, str) or not re.fullmatch(r'R[A-Z0-9]{10}', parcel)
            or not isinstance(valuation, str)
            or not re.fullmatch(r'\$[0-9]{1,3}(?:,[0-9]{3})*\.[0-9]{2}', valuation)):
        raise ValueError('Nampa residential detail requires the official jobsite, parcel and displayed valuation')

    companies = case['companies']
    if len(companies) != 2 or {party['source_role'] for party in companies} != {'Applicant', 'Owner 1'}:
        raise ValueError('Nampa residential detail can identify the documented applicant and owner')
    parties = _parties([dict(name=party['name'], role=COMPANY_ROLES[party['source_role']],
                            source_role=party['source_role'], source_url=url) for party in companies])
    if len(parties) != len(companies):
        raise ValueError('Nampa residential detail requires a valid company name for each documented role')

    record = progress.permits.get(f'ID:NAMPA:{number}')
    if (not record or record['record_kind'] != 'building_permit' or record['source_name'] != PROGRESS_SOURCE
            or record['issue_date'] != issue or record['issued_flag'] is not True or record['source_url'] != url):
        return
    if re.sub(r'[^a-z0-9]', '', (record.get('address') or '').lower()) != re.sub(r'[^a-z0-9]', '', address.lower()):
        return

    if record.get('valuation') is None:
        source = dict(source_name=CASE_SOURCE, source_url=url, basis='source_reported')
        details = _optional_fields(dict(valuation=float(Decimal(valuation[1:].replace(',', ''))),
                                        field_evidence={'valuation': source}))
        record['valuation'] = details['valuation']
        record['field_evidence'] = {**record.get('field_evidence', {}), **details['field_evidence']}
    evidence = _evidence(dict(site_address=address, parcel_number=parcel,
                              reported_valuation=valuation, permit_type=SEARCH_TYPE,
                              case_details_reviewed_at=reviewed_at))
    record['source_evidence'] = {**evidence, **record['source_evidence']}
    record['named_parties'] = record['named_parties'] + [
        party for party in parties if party not in record['named_parties']
    ]


def _enrich_reviewed_commercial_cases(path, progress, generated, source_name, controls, window):
    if not path.is_file():
        return
    archive = json.loads(path.read_text(encoding='utf-8'))
    reviewed_at = archive['reviewed_at']
    reviewed = datetime.fromisoformat(reviewed_at)
    if reviewed.utcoffset() is None:
        raise ValueError('Nampa detail review requires a timezone')
    if reviewed > generated:
        return

    scope_stamp = archive.get('scope_reviewed_at')
    if scope_stamp is not None:
        scope_review = datetime.fromisoformat(scope_stamp)
        if scope_review.utcoffset() is None or scope_review < reviewed:
            raise ValueError('Nampa scope review requires a timezone and must follow the identity review')
        if scope_review > generated:
            scope_stamp = None

    facts = [_verified_facts(case, reviewed_at, scope_stamp, generated, controls, window) for case in archive['cases']]
    keys = {case[0] for case in facts}
    if len(facts) != len(controls) or keys != {f'ID:NAMPA:{case[0]}' for case in controls}:
        raise ValueError('Nampa detail review must cover exactly the verified cases')
    for key, issue, url, description, details, parties, evidence in facts:
        record = progress.permits.get(key)
        if (not record or record['record_kind'] != 'building_permit' or record['source_name'] != source_name
                or record['issued_flag'] is not True or record['issue_date'] != issue or record['source_url'] != url):
            continue
        if not record.get('project_name'):
            record['project_name'] = description
        field_evidence = dict(record.get('field_evidence', {}))
        for field in ('address', 'valuation'):
            if record.get(field) is None:
                record[field] = details[field]
                field_evidence[field] = details['field_evidence'][field]
        if field_evidence:
            record['field_evidence'] = field_evidence
        record['source_evidence'] = {**evidence, **record['source_evidence']}
        record['named_parties'] = record['named_parties'] + [
            party for party in parties if party not in record['named_parties']
        ]


def enrich_reviewed_nampa_cases(root, progress, generated_at):
    """Fill facts on retained case identities without adding observations or events."""
    generated = datetime.fromisoformat(generated_at)
    _enrich_reviewed_residential_case(root, progress, generated)
    _enrich_reviewed_commercial_cases(root / ARCHIVE, progress, generated,
                                     REVIEWED_SOURCE, REVIEWED_CONTROLS, REVIEWED_WINDOW)
    _enrich_reviewed_commercial_cases(root / DECEMBER_ARCHIVE, progress, generated,
                                     SOURCE, DECEMBER_CONTROLS, (DECEMBER_ISSUANCE, DECEMBER_ISSUANCE))
