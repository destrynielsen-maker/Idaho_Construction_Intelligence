"""Narrow, append-only fallback for the official Nampa guest Civic Access form."""
import json
import os
import re
import subprocess
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .base import CollectorResult
from .issued_progress import issued_progress
from ..models import Permit

SITE = 'https://nampaid-energovpub.tylerhost.net/Apps/SelfService'
NAME = 'City of Nampa Civic Access'
RESIDENTIAL_RESULT_LIMIT = 50
SEARCH_TYPE = 'Residential (New Single Family Dwelling, Townhouse, and/or Duplex)'
PROBE = Path(__file__).resolve().parents[3] / 'scripts/nampa_guest_preview/probe.cjs'
REVIEWED_ARCHIVE = 'data/nampa-reviewed-residential-2026-11.json'
REVIEWED_COLLECTOR = 'Nampa reviewed November new detached homes'
REVIEWED_SOURCE = 'Nampa Civic Access reviewed November new detached homes'
REVIEWED_PORTAL_INDEX = 'https://www.cityofnampa.us/1508/Online-Permits'
REVIEWED_VERSION = 'nampa-civic-access-reviewed-detached-v1'

def enabled():
    return os.getenv('NAMPA_CSS_FALLBACK') == '1'

def parse_batch(payload, lo, hi):
    if payload.get('scope') != SEARCH_TYPE or payload.get('period') != {'lo':lo.isoformat(),'hi':hi.isoformat()}:
        raise ValueError('unverified Civic Access window')
    rows = payload.get('rows')
    if not isinstance(rows, list) or not 1 <= len(rows) <= RESIDENTIAL_RESULT_LIMIT or type(payload.get('count')) is not int or payload['count'] != len(rows):
        raise ValueError('incomplete Civic Access result set')
    observed = payload.get('observedCount', len(rows))
    unavailable = payload.get('detailUnavailable', 0)
    if (type(observed) is not int or type(unavailable) is not int or not 0 <= unavailable < RESIDENTIAL_RESULT_LIMIT
            or observed > RESIDENTIAL_RESULT_LIMIT or observed != len(rows) + unavailable):
        raise ValueError('unreconciled Civic Access case detail coverage')
    permits, seen, urls = [], set(), set()
    for r in rows:
        if not isinstance(r, dict):
            raise ValueError('invalid Civic Access record')
        n = r.get('id','')
        status = r.get('status','')
        stamp = r.get('issued','')
        address = r.get('address','')
        scope = r.get('description','')
        u = urlsplit(r.get('url',''))
        if (not isinstance(n,str) or not re.fullmatch(r'RES-\d+-20\d{2}',n) or n in seen
            or u.scheme != 'https' or u.netloc != 'nampaid-energovpub.tylerhost.net' or u.query
            or not re.fullmatch(r'/apps/selfservice(?:/NampaIDProd)?/?',u.path,re.I)
            or not re.fullmatch(r'/permit/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',u.fragment,re.I)
            or u.fragment.lower() in urls or status not in ('Issued','Finaled','Finalized') or r.get('type') != SEARCH_TYPE
            or not isinstance(address,str) or not address.strip() or len(address)>250
            or not isinstance(scope,str) or not 1 <= len(scope) <= 500
            or not isinstance(stamp,str) or not re.fullmatch(r'20\d{2}-\d{2}-\d{2}',stamp)
            or not lo <= date.fromisoformat(stamp) <= hi):
            raise ValueError('Civic Access record failed source or issuance validation')
        match=re.match(r'^\s*NEW\s+(SFD|SINGLE[- ]FAMILY|TOWN(?:HOUSE|HOME)|DUPLEX)\b',scope,re.I)
        if not match or re.search(r'\b(?:restor(?:e|ation)|fire damage|remodel|repair)\b',scope,re.I):
            raise ValueError('case scope does not establish ground-up housing')
        form=match[1].upper()
        kind=('New single-family dwelling' if form in ('SFD','SINGLE-FAMILY','SINGLE FAMILY')
              else 'New duplex' if form=='DUPLEX' else 'New townhome')
        c=r.get('contractor')
        if c is not None and (not isinstance(c,str) or not c.strip() or len(c)>200):
            raise ValueError('invalid contractor-company field')
        seen.add(n); urls.add(u.fragment.lower())
        permits.append(Permit('ID','Nampa',n,stamp,kind,address,NAME,u.geturl(),
            project_name=scope,contractor=c,city='Nampa',county='Canyon',status=status,
            stage='PERMITTED',raw={'scope':scope,'issue_date_verified':True,
                'contractor_role':'Registered Building Contractor' if c else None,
                'coverage':'Residential new dwelling search only','period_start':lo.isoformat(),'period_end':hi.isoformat()}))
    note = ('Civic Access fallback: issued residential new dwellings only; not a complete city permit report. '
            'Only explicitly registered contractor companies are reported. Valuation not available.')
    if unavailable:
        note += f' Verified {len(permits)} of {observed} search results; {unavailable} case detail page(s) unavailable.'
    return CollectorResult('Nampa', SITE+'#/search', permits, note, status='degraded',
        latest_issued_date=max(p.issued_date for p in permits), report_period_end=hi.isoformat(),
        progress=[issued_progress(permit, evidence_version='nampa-civic-access-v1', party_role='contractor',
                                  source_role=permit.raw.get('contractor_role')) for permit in permits],
        progress_complete=unavailable == 0, progress_coverage_start=lo.isoformat(),
        progress_source_name='Nampa Civic Access (issued new dwellings only)')

def apply_reviewed_nampa_residential(root, progress, generated_at):
    """Replay the reviewed November cases in the building ledger only."""
    path = root / REVIEWED_ARCHIVE
    if not path.is_file():
        return None
    archive = json.loads(path.read_text(encoding='utf-8'))
    reviewed = archive['reviewed_at']
    if datetime.fromisoformat(generated_at) < datetime.fromisoformat(reviewed):
        return None

    batches = []
    prior_end = None
    for window in archive['windows']:
        lo = date.fromisoformat(window['period']['lo'])
        hi = date.fromisoformat(window['period']['hi'])
        if hi != lo + timedelta(days=6) or (prior_end is not None and lo <= prior_end):
            raise ValueError('Reviewed Nampa windows must be ordered, separate seven-day issue searches')
        batches.append(parse_batch(window, lo, hi))
        prior_end = hi

    records = {}
    links = set()
    for batch in batches:
        for permit in batch.permits:
            if (permit.permit_type != 'New single-family dwelling' or permit.status != 'Issued'
                    or permit.key in records or permit.source_url in links):
                raise ValueError('Reviewed Nampa case is duplicated or lacks detached-home issuance evidence')
            row = issued_progress(permit, evidence_version=REVIEWED_VERSION, party_role='contractor',
                                  source_role=permit.raw.get('contractor_role'))
            row['source_evidence']['permit_type'] = permit.permit_type
            records[permit.key] = row
            links.add(permit.source_url)

    latest = max(row['issue_date'] for row in records.values())
    new_rows = [row for key, row in records.items() if key not in progress.permits]
    if new_rows:
        progress.observe(REVIEWED_SOURCE, REVIEWED_PORTAL_INDEX, new_rows, reviewed,
                         latest_official_record_date=latest)
    retained = sum(progress.permits[key]['source_name'] == REVIEWED_SOURCE for key in records)
    return dict(source=REVIEWED_COLLECTOR, source_url=REVIEWED_PORTAL_INDEX, status='manual',
                manual_review_at=reviewed, last_attempt_at=reviewed, latest_issued_date=latest,
                records_seen=len(records), qualifying_records=0, progress_retained_records=retained,
                progress_issuer='Nampa', progress_source_name=REVIEWED_SOURCE, progress_only=True,
                progress_complete=False,
                note='Reviewed November 9–22 Civic Access issue windows. Verified 31 of 32 search results '
                     'as new detached homes. One case detail was unavailable. The rolling residential '
                     'collector reports its own coverage and freshness.')


def collect_css(today=None):
    hi = today or datetime.now(ZoneInfo('America/Boise')).date()
    lo = hi - timedelta(days=6)
    try:
        result = subprocess.run(['node',str(PROBE),lo.strftime('%m/%d/%Y'),hi.strftime('%m/%d/%Y'),'--full'],
                                timeout=150,capture_output=True,check=True)
        if not 1 <= len(result.stdout) <= 150000:
            raise ValueError('Civic Access output exceeded preview bounds')
        return parse_batch(json.loads(result.stdout),lo,hi)
    except (subprocess.SubprocessError, OSError, ValueError, TypeError, AttributeError) as e:
        raise RuntimeError('Civic Access fallback did not return a verified batch') from e
