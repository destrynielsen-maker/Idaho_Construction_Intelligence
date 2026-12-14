"""Track issuance in two public Nampa commercial permit classifications."""
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .base import CollectorResult
from .nampa_css import SITE, enabled


COLLECTOR = 'Nampa Commercial'
ISSUER = 'Nampa'
SOURCE = 'Nampa Civic Access (two commercial building permit types)'
SEARCH_URL = SITE + '#/search'
TYPES = {'Commercial New Building Shell', 'Commercial New Complete Building With Tenant'}
PROBE = Path(__file__).resolve().parents[3] / 'scripts/nampa_guest_preview/commercial.cjs'
ENDPOINT = urlsplit(SITE)
ISSUED_STATES = ('Issued', 'Finaled', 'Finalized')

REVIEWED_ARCHIVE = 'data/nampa-reviewed-november-commercial.json'
REVIEWED_COLLECTOR = 'Nampa reviewed November commercial permits'
REVIEWED_SOURCE = 'Nampa Civic Access reviewed November commercial cases'
REVIEWED_AT = '2026-12-07T21:42:37+00:00'
REVIEWED_WINDOW = (date(2026, 11, 12), date(2026, 11, 18))
REVIEWED_CONTROLS = {
    ('COM-05001-2025', '2026-11-12', 'Commercial New Building Shell',
     '/permit/1a7b62f0-ce01-4744-aa55-9c395aa83648', None),
    ('COM-05552-2026', '2026-11-18', 'Commercial New Complete Building With Tenant',
     '/permit/912ee993-1c03-4933-bcc8-5e9b15305fe1', 'Issued'),
}


def _issued_progress(row, scope, lo, hi):
    number, issued = row.get('id', ''), row.get('issued', '')
    status, url = row.get('status'), row.get('url')
    link = urlsplit(url if isinstance(url, str) else '')
    if (not isinstance(number, str) or not re.fullmatch(r'COM-\d+-20\d{2}', number)
            or not isinstance(scope, str) or scope not in TYPES or row.get('type') != scope
            or (status is not None and status not in ISSUED_STATES)
            or not isinstance(issued, str) or not re.fullmatch(r'20\d{2}-\d{2}-\d{2}', issued)
            or not lo <= date.fromisoformat(issued) <= hi
            or link.scheme != ENDPOINT.scheme or link.netloc != ENDPOINT.netloc or link.query
            or not re.fullmatch(r'/apps/selfservice(?:/NampaIDProd)?/?', link.path, re.I)
            or not re.fullmatch(r'/permit/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', link.fragment, re.I)):
        raise ValueError('Nampa permit identity, category or official issue date is invalid')
    description = row.get('description')
    project = ' '.join(description.split())[:240] if isinstance(description, str) else ''
    return dict(state='ID', issuer=ISSUER, permit_id=number, record_kind='building_permit',
                stage='issued', issued_flag=True, issue_date=issued, source_status=status,
                source_url=url, inspection_status='unknown', project_name=project or None,
                source_evidence={'permit_type': scope})


def parse_batches(batches, lo, hi):
    if not isinstance(batches, list) or len(batches) != len(TYPES):
        raise ValueError('Expected both Nampa commercial search batches')
    scope_seen, permit_ids, case_ids = set(), set(), set()
    progress = []
    for batch in batches:
        if not isinstance(batch, dict):
            raise ValueError('Invalid Nampa commercial search batch')
        scope = batch.get('scope')
        rows = batch.get('rows')
        if (scope not in TYPES or scope in scope_seen
                or batch.get('period') != {'lo': lo.isoformat(), 'hi': hi.isoformat()}
                or not isinstance(rows, list) or len(rows) > 25
                or type(batch.get('count')) is not int or batch['count'] != len(rows)
                or type(batch.get('observedCount')) is not int or batch['observedCount'] != len(rows)
                or batch.get('detailUnavailable') != 0):
            raise ValueError('Incomplete or unexpected Nampa commercial search batch')
        scope_seen.add(scope)
        for row in rows:
            if not isinstance(row, dict) or row.get('status') not in ISSUED_STATES:
                raise ValueError('Invalid Nampa commercial permit evidence')
            record = _issued_progress(row, scope, lo, hi)
            number = record['permit_id']
            case_id = urlsplit(record['source_url']).fragment.lower()
            if number in permit_ids or case_id in case_ids:
                raise ValueError('Duplicate Nampa permit identity or official case link')
            permit_ids.add(number)
            case_ids.add(case_id)
            progress.append(record)
    return CollectorResult(COLLECTOR, SEARCH_URL, [], progress=progress, progress_complete=True,
        progress_source_name=SOURCE, progress_coverage_start=lo.isoformat(), progress_coverage_end=hi.isoformat(),
        report_period_end=hi.isoformat(), latest_issued_date=max((row['issue_date'] for row in progress), default=None),
        status='degraded',
        note=f'{len(progress)} official issue records verified across two commercial permit types. '
             'Permit Progress covers shell and new complete building with tenant. '
             'Other commercial types and construction scope require separate evidence.')


def apply_reviewed_nampa_commercial(root, progress, generated_at):
    """Restore the two hosted November controls without refreshing the source."""
    path = root / REVIEWED_ARCHIVE
    if not path.is_file() or datetime.fromisoformat(generated_at) < datetime.fromisoformat(REVIEWED_AT):
        return None
    archive = json.loads(path.read_text(encoding='utf-8'))
    rows = archive.get('cases') if isinstance(archive, dict) else None
    if (not isinstance(rows, list) or archive.get('reviewed_at') != REVIEWED_AT
            or len(rows) != len(REVIEWED_CONTROLS)
            or any(not isinstance(row, dict) or row.keys() - {'id', 'issued', 'type', 'url', 'status'}
                   for row in rows)):
        raise ValueError('Nampa reviewed archive must contain its two verified cases')
    records = [_issued_progress(row, row.get('type'), *REVIEWED_WINDOW) for row in rows]
    identities = {(row['permit_id'], row['issue_date'], row['source_evidence']['permit_type'],
                   urlsplit(row['source_url']).fragment.lower(), row['source_status']) for row in records}
    if identities != REVIEWED_CONTROLS:
        raise ValueError('Nampa review case identities differ from the hosted controls')

    keys = {f'ID:{ISSUER.upper()}:{row["permit_id"]}': row for row in records}
    new_rows = [row for key, row in keys.items() if key not in progress.permits]
    latest = max(row['issue_date'] for row in records)
    if new_rows:
        progress.observe(REVIEWED_SOURCE, SEARCH_URL, new_rows, REVIEWED_AT,
                         latest_official_record_date=latest)
    retained = sum(progress.permits[key]['source_name'] == REVIEWED_SOURCE for key in keys)
    return dict(source=REVIEWED_COLLECTOR, source_url=SEARCH_URL, status='manual',
                manual_review_at=REVIEWED_AT, last_attempt_at=REVIEWED_AT, latest_issued_date=latest,
                records_seen=len(records), qualifying_records=0, progress_retained_records=retained,
                progress_issuer=ISSUER, progress_source_name=REVIEWED_SOURCE, progress_only=True,
                progress_complete=False,
                note='Two reviewed November Civic Access commercial cases in Permit Progress. '
                     'The historical snapshot verifies official permit types and issue dates for these cases. '
                     'The rolling commercial search has its own source status.')


class NampaCommercialCollector:
    name = COLLECTOR
    landing_url = SEARCH_URL
    progress_only = True
    progress_kind = 'issued'

    def collect(self, *, today=None):
        if not enabled():
            raise RuntimeError('Nampa public Civic Access reader was unavailable')
        hi = today or datetime.now(ZoneInfo('America/Boise')).date()
        lo = hi - timedelta(days=6)
        try:
            response = subprocess.run(
                ['node', str(PROBE), lo.strftime('%m/%d/%Y'), hi.strftime('%m/%d/%Y')],
                timeout=240, capture_output=True, check=True)
            if not 1 <= len(response.stdout) <= 240_000:
                raise ValueError('Nampa commercial output exceeded collection bounds')
            return parse_batches(json.loads(response.stdout), lo, hi)
        except subprocess.CalledProcessError as error:
            reasons = {'public access restricted', 'public browser timeout', 'public results did not reconcile'}
            detail = (error.stderr or b'').decode('utf-8', errors='replace').strip()
            scope, separator, reason = detail.partition(': ')
            if separator and scope in TYPES and reason in reasons:
                raise RuntimeError(f'{scope}: {reason}') from error
            raise RuntimeError('Civic Access did not return two verified Nampa commercial searches') from error
        except (subprocess.SubprocessError, OSError, ValueError, TypeError, AttributeError) as error:
            raise RuntimeError('Civic Access did not return two verified Nampa commercial searches') from error
