"""Reviewed Kootenai County weekly issues already present in opportunity history."""
from dataclasses import replace
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
import re

from .issued_progress import issued_progress
from ..models import Permit


ISSUER = 'Kootenai County'
SOURCE = 'Kootenai County reviewed weekly issues'
ARCHIVE = 'data/kootenai-weekly-reviewed-2026-07-26-to-10-10.json'
VERSION = 'kootenai-reviewed-weeklies-v1'
INDEX = 'https://kcgov.us/Archive/44'
DOCUMENT = 'https://kcgov.us/Archive/ViewFile/Item/'
REPORTS = (3531, 3542, 3550, 3554, 3559, 3563, 3569, 3575, 3580, 3586, 3596)
COUNTS = (9, 11, 6, 13, 6, 6, 4, 14, 3, 6, 10)
HELD = {'RES26-0714', 'RES26-1176', 'RES26-0870', 'RES26-1319', 'RES26-0220',
        'RES26-0911', 'RES26-1185', 'RES26-1463'}
# Bind the reviewed company, address and page selections to their verified evidence.
REVIEW = '2f0e7c01afaba714e2fdf0d629084ee4d5aefe9568f5abf63e8eb5c68a1da4fa'


def reviewed_use(evidence, scope):
    kind = evidence.get('permit_type'), evidence.get('permit_subtype')
    if kind == ('RESIDENTIAL BUILDING', 'NEW ONE FAMILY DWELLING') and re.fullmatch(
            r"NEW SFR(?: w/ ?(?:ATTACHED (?:GARAGE|SHOP)|GARAGE|\(2\) LEAN-TO's))?", scope or '', re.I):
        return 'single_family'
    if kind[0] == 'COMMERCIAL BUILDING' and (kind[1], scope) in (
            ('STRUCTURE', 'NEW OFFICE BUILDING'), ('NEW MIXED USE', 'NEW OFFICE BLDG W/SHOP')):
        return 'commercial'


def verified_issues(archive, saved):
    if archive['issuer'] != ISSUER or len(archive['reports']) != len(REPORTS):
        raise ValueError('Unexpected weekly report set')
    issues, held = {}, []
    for i, doc in enumerate(archive['reports']):
        start = date(2026, 7, 26) + timedelta(weeks=i)
        url = DOCUMENT + str(REPORTS[i])
        if (doc['week_start'] != start.isoformat() or doc['url'] != url or len(doc['cases']) != COUNTS[i]
                or not re.fullmatch('[0-9a-f]{64}', doc['sha256'])):
            raise ValueError('Unexpected reviewed week, file or record count')
        held.extend(x['id'] for x in doc['excluded'])
        for case in doc['cases']:
            number = case['permit_number']
            key = f'ID:KOOTENAI COUNTY:{number}'
            first, issued, status = case['page'], case['issue_page'], case['status_page']
            day = date.fromisoformat(case['issue_date'])
            site, firm = case['address'], case['contractor']
            amount = float(case['valuation'])
            scope = case['scope']
            evidence = dict(permit_type=case['record_type'], permit_subtype=case['building_use'],
                            reported_scope_of_work=case['description'],
                            pdf_sha256=doc['sha256'], pdf_page=str(first))
            if (key in issues or number in HELD or not re.fullmatch(r'(?:RES2[56]|COM26)-\d{4}', number)
                    or not start <= day < start + timedelta(days=7) or not site.strip()
                    or not 1 <= first <= issued <= status <= min(first+1, doc['pages'])
                    or case['source_status'] != 'Issued' or not reviewed_use(evidence, scope)
                    or not case['description'].startswith(scope)
                    or not reviewed_use(evidence, case['description'])):
                raise ValueError('Duplicate or unsupported historical County issue')
            prior = saved.get(key)
            if (not prior or prior.source_name != 'Kootenai County weekly building permit report'
                    or prior.source_url != url or prior.issued_date != day.isoformat() or prior.status != 'Issued'
                    or not prior.address or not site.startswith(prior.address)
                    or prior.valuation not in (None, amount) or not (prior.project_name or '').startswith(scope)):
                raise ValueError(f'County archive conflicts with retained evidence for {number}')
            permit = Permit('ID', ISSUER, number, day.isoformat(), case['building_use'], site, SOURCE,
                            f'{url}#page={first}', project_name=scope, valuation=amount, status='Issued')
            row = issued_progress(permit, evidence_version=VERSION)
            row.update(source_evidence=evidence, source_status_url=f'{url}#page={status}')
            if firm:
                row['named_parties'] = [dict(name=firm, role='contractor', source_role='Contractor',
                                             source_url=f'{url}#page={issued}')]
            issues[key] = row
    if len(held) != len(HELD) or set(held) != HELD or sum(bool(x['named_parties']) for x in issues.values()) != 58:
        raise ValueError('County dispositions or documented roles changed')
    return issues


# The bounded review identified wrapped fields and a missing jobsite. Match
# exact retained evidence and accept only the original or fully corrected case.
# These fingerprints avoid copying private owner text into source or test data.
_REVIEWED_FIELDS = {
    'RES26-0220': (
        'c61d65096d0c7707bc32461a12773c43bf4c94b58ef0a1e6373d2e2ea5c61f0e',
        '56cb3da4ab363c5dbdee4a46165f81887f8d32892bfa5880e801d61be7ad86a4',
    ),
    'RES26-0714': (
        '081ebef1e343ba787d68c2b99c2753c55f8555bc787defcfd4bb78ab7c5e9e86',
        'dd8c4b44b7fa60d8afd9d79c5df61a572776f74bafda8dff67282e3bb95aae4c',
    ),
    'RES26-0870': (
        'd8df41dedaf9fac25df4dcf85481012d17ff36a19f10bc8b6092c6ad54d2ceab',
        'ee189974e1dd4fdf3d81e17bab7f8635728e46d266a9ca9bce8fc96d234ec806',
    ),
    'RES26-1176': (
        '58421720b3dae85b468fd6dc88218526827b13bb43523ec95af9eed176e42da3',
        'cf4e3e2ac7d7e4605286a901520f6c9932eeee7e545ab202b2ba17e2d015b18d',
    ),
    'RES26-1463': (
        '4a9fc42c0d30b824a91b351dd4b267d2db6d63fbbf0c9174954c950ebe137b3c',
        '6a1a65db1fbd457df2475683fde28e449bed1e6ac6358f377950a4839c53d11a',
    ),
}
_JOB_SITES = {
    'RES26-0714': '12823 N STRAHORN RD [TEMP]',
    'RES26-1176': '10806 ( temp) PINT HAYDEN DRIVE',
    'RES26-0220': '5150( TEMP) S STATELINE ROAD',
}


def _fingerprint(permit):
    data = [permit.key, permit.source_name, permit.source_url, permit.issued_date, permit.status,
            permit.project_name, permit.address, permit.owner, permit.contractor, permit.valuation,
            permit.raw.get('context')]
    return sha256(json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def _reviewed_fields(archive, saved, ledger):
    if any(f'ID:KOOTENAI COUNTY:{n}' in ledger.permits for n in HELD):
        raise ValueError('Excluded County scope entered Permit Progress. Reconcile before publication.')
    excluded = {x['id']: (doc, x) for doc in archive['reports'] for x in doc['excluded']}
    updates = {}
    reviewed = set()
    for number, (original, corrected) in _REVIEWED_FIELDS.items():
        doc, case = excluded[number]
        key = f'ID:KOOTENAI COUNTY:{number}'
        permit = saved.get(key)
        if (not permit or permit.key != key or permit.state != 'ID' or permit.jurisdiction != ISSUER
                or permit.permit_number != number or permit.source_url != doc['url']
                or permit.stage != 'PERMITTED' or permit.permit_type != 'New Single Family'
                or not isinstance(permit.raw, dict)):
            raise ValueError(f'County opportunity identity changed since review: {number}')
        observed = _fingerprint(permit)
        reviewed.add(observed == corrected)
        raw = dict(record_type='RESIDENTIAL BUILDING', subtype='NEW ONE FAMILY',
                   status='Issued', context=permit.raw.get('context'))
        provenance = dict(pdf_sha256=doc['sha256'], page=case['page'],
                          issue_page=2 if number == 'RES26-0714' else case['page'],
                          review_scope='Existing opportunity fields only', exclusion=case['reason'])
        if observed == corrected:
            raw['weekly_field_review'] = provenance
        if observed not in {original, corrected} or raw != permit.raw:
            raise ValueError(f'County opportunity changed since its weekly review: {number}')
        if number in _JOB_SITES:
            item = replace(permit, address=_JOB_SITES[number])
        elif number == 'RES26-0870':
            # Lower contractor line wraps inside the role column, page 1.
            firm = permit.contractor if observed == corrected else permit.contractor + ' CONSTRUCTION'
            item = replace(permit, contractor=firm)
        elif number == 'RES26-1463':
            # Item 3580, p. 3. No jobsite printed. The fee was read as
            # valuation, the valuation as owner, and owner text as address.
            item = replace(permit, address='', owner=None, valuation=580771.78)
        else:
            raise ValueError('Unsupported County opportunity correction')
        if _fingerprint(item) != corrected:
            raise ValueError(f'Unexpected corrected County opportunity: {number}')
        updates[key] = replace(item, raw={**item.raw, 'weekly_field_review': provenance})
    if len(reviewed) != 1:
        raise ValueError('Partial County review requires reconciliation')
    return updates


def public_opportunity(permit):
    # Preserve the source context in the historic model. Do not reproduce
    # the displaced owner text as public detail or a project title.
    if (permit.key == 'ID:KOOTENAI COUNTY:RES26-1463'
            and 'weekly_field_review' in permit.raw):
        return replace(permit, raw={k: v for k, v in permit.raw.items() if k != 'context'},
                       project_name=permit.project_name.split('|', 1)[0].strip())
    return permit


def apply_weekly_review(root, saved, ledger, now):
    path = root / ARCHIVE
    if not path.exists():
        return None
    content = path.read_text(encoding='utf-8')
    if sha256(content.encode('utf-8')).hexdigest() != REVIEW:
        raise ValueError('Historical County review changed without reconciliation')
    archive = json.loads(content)
    stamp = datetime.fromisoformat(archive['reviewed_at'])
    if datetime.fromisoformat(now) < stamp:
        return None
    issues = verified_issues(archive, saved)
    updates = _reviewed_fields(archive, saved, ledger)
    latest = max(row['issue_date'] for row in issues.values())
    additions = []
    for key, row in issues.items():
        current = ledger.permits.get(key)
        if current is None:
            additions.append(row)
        elif current.get('issue_date') != row['issue_date'] or current.get('issued_flag') is not True:
            raise ValueError('Conflicting Kootenai County issue in Permit Progress')
    if additions:
        ledger.observe(SOURCE, INDEX, additions, stamp.isoformat(), latest_official_record_date=latest)
    saved.update(updates)
    return dict(source=SOURCE, source_url=INDEX, status='manual', manual_review_at=stamp.isoformat(),
                last_attempt_at=stamp.isoformat(), latest_issued_date=latest, records_seen=96, qualifying_records=0,
                progress_retained_records=sum(ledger.permits[k]['source_name'] == SOURCE for k in issues),
                progress_issuer=ISSUER, progress_source_name=SOURCE, progress_only=True, progress_complete=False,
                note='Partial review of 96 retained records in 11 County weekly reports, July 26 to Oct 10, 2026. '
                     '86 homes and two offices verified. Eight entries withheld. Current collection is separate.')
