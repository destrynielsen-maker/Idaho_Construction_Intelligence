"""Track issuance in two public Nampa commercial permit classifications."""
from datetime import datetime, timedelta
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
            if not isinstance(row, dict):
                raise ValueError('Invalid Nampa commercial permit evidence')
            number, issued = row.get('id', ''), row.get('issued', '')
            status = row.get('status')
            url = row.get('url')
            link = urlsplit(url if isinstance(url, str) else '')
            if (not isinstance(number, str) or not re.fullmatch(r'COM-\d+-20\d{2}', number)
                    or number in permit_ids or row.get('type') != scope
                    or status not in {'Issued', 'Finaled', 'Finalized'}
                    or not isinstance(issued, str) or not re.fullmatch(r'20\d{2}-\d{2}-\d{2}', issued)
                    or not lo <= datetime.strptime(issued, '%Y-%m-%d').date() <= hi
                    or link.scheme != ENDPOINT.scheme or link.netloc != ENDPOINT.netloc or link.query
                    or not re.fullmatch(r'/apps/selfservice(?:/NampaIDProd)?/?', link.path, re.I)
                    or not re.fullmatch(r'/permit/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', link.fragment, re.I)
                    or link.fragment.lower() in case_ids):
                raise ValueError('Nampa permit identity, category or official issue date is invalid')
            permit_ids.add(number)
            case_ids.add(link.fragment.lower())
            description = row.get('description')
            project = ' '.join(description.split())[:240] if isinstance(description, str) else ''
            progress.append(dict(state='ID', issuer=ISSUER, permit_id=number, record_kind='building_permit',
                stage='issued', issued_flag=True, issue_date=issued, source_status=status,
                source_url=url, inspection_status='unknown', project_name=project or None,
                source_evidence={'permit_type': scope}))
    return CollectorResult(COLLECTOR, SEARCH_URL, [], progress=progress, progress_complete=True,
        progress_source_name=SOURCE, progress_coverage_start=lo.isoformat(), progress_coverage_end=hi.isoformat(),
        report_period_end=hi.isoformat(), latest_issued_date=max((row['issue_date'] for row in progress), default=None),
        status='degraded',
        note=f'{len(progress)} official issue records verified across two commercial permit types. '
             'Permit Progress covers shell and new complete building with tenant. '
             'Other commercial types and construction scope require separate evidence.')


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
