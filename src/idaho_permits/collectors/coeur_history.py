"""Project a fixed review of City-issued primary permits into the building ledger."""

from collections import Counter
from datetime import date, datetime
import json
import re

from .coeur_cases import CASE, ISSUER, PROJECT
from .coeur_dalene import REPORT_URL
from .issued_progress import issued_progress
from ..models import Permit


SOURCE = "Coeur d'Alene reviewed historical building cases"
ARCHIVE = 'data/coeur-reviewed-2026-07-30-to-09-25.json'
VERSION = 'coeur-reviewed-cases-v1'
WITHHELD = {'152606-B', '152695-B'}
SCOPES = {
    'Single-Family': (PROJECT, 'single_family', 13),
    'Duplex': (re.compile(r'DUPLEX W/GARAGE'), 'multifamily', 5),
    'Town House': (re.compile(r'Townhouse Building [ABC]'), 'townhome', 3),
    'Multi-Family': (re.compile(r'RIVERS EDGE 4 STORY APT BLDG #20'), 'multifamily', 1),
    'Commercial': (re.compile(r'COMMERCIAL SHELL BUILDING - DELORES DEPOT'), 'commercial', 1),
}


def reviewed_use(subtype, project):
    rule = SCOPES.get(subtype)
    if rule and rule[0].fullmatch(project or ''):
        return rule[1]
    return None


def verified_cases(archive, reports):
    if archive['issuer'] != ISSUER or archive['source_url'] != REPORT_URL:
        raise ValueError('Unexpected City issuer or report')
    rows, classes = {}, Counter()
    for case in archive['cases']:
        number, subtype, project = case['permit_id'], case['permit_subtype'], case['project']
        issued, value, contractor = case['issue_date'], case['valuation'], case['contractor']
        key = f'ID:{ISSUER.upper()}:{number}'
        if (not re.fullmatch(r'\d{6}-B', number) or key in rows or case['status'] != 'Issued'
                or not reviewed_use(subtype, project) or not re.fullmatch(r'\$[0-9]+\.[0-9]{2}', value)
                or not date(2026, 7, 30) <= date.fromisoformat(issued) <= date(2026, 9, 25)
                or not case['address'].strip() or (contractor is None) != (number in WITHHELD)):
            raise ValueError('Unconfirmed or duplicate historical City issue')
        prior = reports.get(key)
        if (not prior or prior.source_name != "Coeur d'Alene Issued Permits" or prior.source_url != REPORT_URL
                or prior.issued_date != issued or prior.address != case['address'] or prior.valuation != float(value[1:])
                or prior.raw.get('city_type') != subtype or prior.project_name != project
                or contractor is not None and (not contractor.strip() or contractor != prior.contractor)):
            raise ValueError('Reviewed City case conflicts with the archived issued report')
        permit = Permit('ID', ISSUER, number, issued, subtype, case['address'], SOURCE, CASE + number,
                        project_name=project, valuation=prior.valuation, contractor=contractor, status='Issued')
        row = issued_progress(permit, evidence_version=VERSION, party_role='contractor', source_role='Contractor')
        row['source_evidence'] = dict(permit_type='Building', permit_subtype=subtype, reported_valuation=value,
                                      reported_case_status='Issued', case_details_reviewed_at=archive['reviewed_at'])
        rows[key] = row
        classes[subtype] += 1
    if classes != {name: count for name, (_, _, count) in SCOPES.items()}:
        raise ValueError('Reviewed City building classes do not reconcile')
    return rows


def apply_reviewed_coeur(root, reports, progress, generated_at):
    path = root / ARCHIVE
    if not path.is_file():
        return None
    archive = json.loads(path.read_bytes())
    reviewed = datetime.fromisoformat(archive['reviewed_at'])
    if datetime.fromisoformat(generated_at) < reviewed:
        return None
    cases = verified_cases(archive, reports)
    latest = max(row['issue_date'] for row in cases.values())
    pending = []
    for key, row in cases.items():
        current = progress.permits.get(key)
        if not current:
            pending.append(row)
        elif current['issue_date'] != row['issue_date'] or current['issued_flag'] is not True:
            raise ValueError('Conflicting retained Coeur dâ€™Alene issue')
    if pending:
        progress.observe(SOURCE, REPORT_URL, pending, reviewed.isoformat(), latest_official_record_date=latest)
    retained = sum(progress.permits[key]['source_name'] == SOURCE for key in cases)
    return dict(
        source=SOURCE, source_url=REPORT_URL, status='manual', manual_review_at=reviewed.isoformat(),
        last_attempt_at=reviewed.isoformat(), latest_issued_date=latest, records_seen=len(cases),
        qualifying_records=0, progress_retained_records=retained, progress_issuer=ISSUER,
        progress_source_name=SOURCE, progress_only=True, progress_complete=False,
        note='Partial historical review, July 30â€“September 25, 2026. City issued 13 detached homes, five duplex, '
             'three townhouse, one apartment building and one commercial shell permit in this selection. '
             'Current automated reports have separate source health.',
    )
