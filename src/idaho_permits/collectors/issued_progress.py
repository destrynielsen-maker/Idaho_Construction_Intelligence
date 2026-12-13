"""Progress projection for records whose collector has verified issuance."""

from ..models import Permit


def issued_progress(permit: Permit, *, received_date: str | None = None,
                    evidence_version: str | None = None, party_role=None, source_role=None) -> dict:
    row = {
        'state': permit.state,
        'issuer': permit.jurisdiction,
        'permit_id': permit.permit_number,
        'record_kind': 'building_permit',
        'stage': 'issued',
        'received_date': received_date,
        'issued_flag': True if permit.status == 'Issued' else None,
        'issue_date': permit.issued_date,
        'source_status': permit.status,
        'source_url': permit.source_url,
        'inspection_status': 'unknown',
    }
    if address := ' '.join((permit.address or '').split()):
        row['address'] = address
    for field in ('units', 'valuation'):
        if (value := getattr(permit, field)) is not None:
            row[field] = value
    if evidence_version is not None:
        project = ' '.join((permit.project_name or '').split())[:240]
        party = ' '.join((permit.contractor or '').split())
        roles = []
        page = permit.raw.get('source_pdf_page')
        digest = permit.raw.get('source_pdf_sha256')
        evidence = {'pdf_sha256': digest} if digest else {}
        role_url = permit.source_url
        if page is not None:
            evidence['pdf_page'] = str(page)
            role_url = f'{permit.source_url}#page={page}'
        if party_role and source_role and 0 < len(party) <= 240:
            roles.append(dict(name=party, role=party_role, source_role=source_role, source_url=role_url))
        row.update(project_name=project or None, named_parties=roles, source_evidence=evidence,
                   progress_evidence_version=evidence_version)
    return row
