"""Public iMS issued-register intake for County building records in Permit Progress."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
import struct
import subprocess
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from .base import CollectorResult
from .issued_progress import issued_progress
from .kootenai_reviewed import CASE_LINK, ISSUER, NEW_DWELLING, PORTAL
from .kootenai_workbook import read_workbook
from ..models import Permit


SOURCE = 'Kootenai County iMS daily issued buildings'
VERSION = 'kootenai-ims-daily-v1'
BROWSER = Path(__file__).resolve().parents[3] / 'scripts/kootenai_daily.cjs'


def new_building_use(category, subtype, scope):
    if re.search(r'\b(?:addition|alteration|conversion|convert|remodel|repair|re[- ]?roof|replace|existing|accessory)\b',
                 scope, re.I):
        return None
    if category == 'RESIDENTIAL BUILDING' and subtype == NEW_DWELLING and re.match(r'NEW SFR\b', scope, re.I):
        return 'single_family'
    if category == 'COMMERCIAL BUILDING' and subtype == 'STRUCTURE':
        if re.match(r'NEW STORAGE BLDG\b', scope, re.I):
            return 'commercial'
        if (re.match(r'NEW STRUCTURE\b', scope, re.I)
                and re.search(r'\b(?:OFFICE|RETAIL|WAREHOUSE)\b', scope, re.I)):
            return 'commercial'
    return None


def project_report(rows, digest, links, start, end):
    records, seen_links = [], set()
    for row in rows:
        category, subtype = row['permit_type'], row['permit_subtype']
        scope = ' '.join(row['scope'].split())
        if not new_building_use(category, subtype, scope):
            continue
        if row['milestone'] != 'Issued':
            raise ValueError('Missing County issuance milestone')
        number, issued = row['permit_id'], row['issue_date']
        url = links.get(issued, {}).get(number, '')
        if not CASE_LINK.fullmatch(url) or url in seen_links:
            raise ValueError('County report has a missing or ambiguous issued-date case link')
        seen_links.add(url)
        if len(scope) > 240:
            raise ValueError('County building description needs review')
        permit = Permit('ID', ISSUER, number, issued, subtype, row['address'], SOURCE, PORTAL,
                        project_name=scope, status='Issued')
        record = issued_progress(permit, evidence_version=VERSION)
        record['source_status_url'] = url
        record['source_evidence'] = dict(
            report_date_field='Date Issued', report_workbook_sha256=digest,
            report_worksheet_row=str(row['row']), permit_type=category, permit_subtype=subtype,
        )
        records.append(record)
    note = (f'County iMS Date Issued {start} through {end}. {len(rows)} building report rows reconciled. '
            f'{len(records)} new detached homes or explicitly new commercial structures in Permit Progress. '
            'Weekly PDFs and reviewed dates have separate coverage.')
    return CollectorResult(
        SOURCE, PORTAL, [], note, progress=records, progress_complete=True, progress_source_name=SOURCE,
        progress_coverage_start=start.isoformat(), progress_coverage_end=end.isoformat(),
        progress_latest_record_date=max((row['issue_date'] for row in rows), default=None),
        latest_issued_date=max((row['issue_date'] for row in records), default=None),
    )


def _guest_links(folder, start, end, cases=None):
    command = ['node', str(BROWSER), start.isoformat(), end.isoformat()]
    if cases:
        command.append(json.dumps(cases))
    browser = subprocess.run(command, cwd=folder, capture_output=True, check=True, timeout=200)
    if not 2 <= len(browser.stdout) <= 256_000:
        raise ValueError('Invalid County case link response')
    return json.loads(browser.stdout)


class KootenaiDailyCollector:
    name = SOURCE
    landing_url = PORTAL
    progress_only = True
    progress_kind = 'issued'

    def collect(self, *, today=None):
        end = today or datetime.now(ZoneInfo('America/Los_Angeles')).date()
        start = end - timedelta(days=2)
        try:
            with TemporaryDirectory() as folder:
                links = _guest_links(folder, start, end)
                rows, digest = read_workbook(Path(folder) / 'report.xls', start, end)
                # The visible issue-date list can end before the last building case.
                # Look up only missing workbook IDs through the guest Permit Number form.
                missing = [(row['issue_date'], row['permit_id']) for row in rows
                           if new_building_use(row['permit_type'], row['permit_subtype'], row['scope'])
                           and row['permit_id'] not in links.get(row['issue_date'], {})]
                if len(missing) > 5:
                    raise ValueError('County case-link gap exceeds the bounded lookup')
                if missing:
                    exact = _guest_links(folder, start, end, missing)
                    for day, permit in missing:
                        links[day][permit] = exact[permit]
            return project_report(rows, digest, links, start, end)
        except subprocess.CalledProcessError as error:
            # Expose only the script's fixed stage/status messages. Never retain guest response bodies.
            reason = error.stderr.decode('utf-8', errors='replace').strip()
            if not re.fullmatch(r'County (?:guest report stopped|restricted normal guest report access) '
                                r'at [A-Za-z -]+ \([a-zA-Z0-9_:, ]+\)\.', reason):
                reason = 'County browser or native workbook extraction failed.'
            raise RuntimeError(f'iMS {start} through {end}. {reason}') from error
        except (OSError, subprocess.SubprocessError, ValueError, TypeError, AttributeError,
                IndexError, KeyError, struct.error) as error:
            raise RuntimeError(f'County iMS {start} through {end} did not reconcile the issued report '
                               'and exact case links. Prior verified permits retained.') from error
