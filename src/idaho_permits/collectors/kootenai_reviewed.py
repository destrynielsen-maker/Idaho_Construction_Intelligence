"""Replay exact reviewed issue-date reports from Kootenai County's public iMS portal."""

from datetime import date, datetime
import json
import re

from .issued_progress import issued_progress
from ..models import Permit


ISSUER = 'Kootenai County'
SOURCE = 'Kootenai County iMS reviewed issued dwellings'
COLLECTOR = SOURCE
PORTAL = 'https://ims.kcgov.us/ims/Reports?cat=Permits'
CASE_LINK = re.compile(r'https://ims\.kcgov\.us/ims/Base/Details\?EncrID=[0-9]+')
VERSION = 'kootenai-ims-reviewed-v1'
ARCHIVE = 'data/kootenai-reviewed-2026-12.json'
SEARCH_TYPES = ['RESIDENTIAL BUILDING', 'COMMERCIAL BUILDING']
NEW_DWELLING = 'NEW ONE FAMILY DWELLING'
EXCLUDED_TYPES = {'ADDITION/ALTERATION', 'BUILDING EXTERIOR'}


def _verified_reports(archive, reviewed):
    if (archive['schema_version'], archive['authority'], archive['report_url'],
            archive['report_name'], archive['date_field'], archive['permit_types']) != (
            1, ISSUER, PORTAL, 'Permit Activity', 'Date Issued', SEARCH_TYPES):
        raise ValueError('Reviewed Kootenai report scope or issuing authority is invalid')
    reviewed_day = reviewed.date()
    days, ids, links, records = [], set(), set(), []
    for report in archive['days']:
        issued = date.fromisoformat(report['issue_date'])
        digest, total, rows = report['workbook_sha256'], report['printed_total'], report['rows']
        if (issued.isoformat() != report['issue_date'] or issued > reviewed_day
                or (days and issued <= days[-1])
                or not re.fullmatch(r'[0-9a-f]{64}', digest)
                or type(total) is not int or total < 1 or total != len(rows)):
            raise ValueError('Reviewed Kootenai dates, workbook fingerprint or printed total are invalid')
        days.append(issued)
        worksheet_rows = set()
        for item in rows:
            permit_id, row_number = item['permit_id'], item['row']
            if (not re.fullmatch(r'RES\d{2}-\d{4}', permit_id) or permit_id in ids
                    or type(row_number) is not int or row_number < 1 or row_number in worksheet_rows
                    or item['issue_date'] != issued.isoformat() or item['status'] != 'Issued'
                    or item['permit_type'] != 'RESIDENTIAL BUILDING'):
                raise ValueError('Reviewed Kootenai permit identity, issue evidence or worksheet row is invalid')
            ids.add(permit_id)
            worksheet_rows.add(row_number)
            if item['permit_subtype'] in EXCLUDED_TYPES:
                continue
            address, scope, link = item['address'], item['scope'], item['case_url']
            if (item['permit_subtype'] != NEW_DWELLING
                    or not CASE_LINK.fullmatch(link) or link in links
                    or not isinstance(address, str) or not 1 <= len(address.strip()) <= 220
                    or not isinstance(scope, str) or not 1 <= len(scope.strip()) <= 240
                    or not re.match(r'NEW SFR\b', scope, re.IGNORECASE)
                    or re.search(r'\b(?:convert|conversion|remodel|repair|replace|re-roof)\b', scope, re.IGNORECASE)):
                raise ValueError('Reviewed Kootenai work does not establish a new single-family dwelling')
            links.add(link)
            permit = Permit('ID', ISSUER, permit_id, issued.isoformat(), NEW_DWELLING, address,
                            SOURCE, PORTAL, project_name=scope, status='Issued')
            row = issued_progress(permit, evidence_version=VERSION)
            row['source_status_url'] = link
            row['source_evidence'] = dict(
                report_date_field='Date Issued', reviewed_report_date=issued.isoformat(),
                report_workbook_sha256=digest, report_worksheet_row=str(row_number),
                permit_type=item['permit_type'], permit_subtype=item['permit_subtype'],
            )
            records.append(row)
    if not records:
        raise ValueError('Reviewed Kootenai reports contain no verified new single-family dwelling')
    return days, ids, records


def apply_reviewed_kootenai(root, progress, generated_at):
    """Preserve existing identities, automated freshness, and the lead and RSS policy."""
    path = root / ARCHIVE
    if not path.is_file():
        return None
    archive = json.loads(path.read_text(encoding='utf-8'))
    reviewed = datetime.fromisoformat(archive['reviewed_at'])
    if datetime.fromisoformat(generated_at) < reviewed:
        return None
    days, ids, records = _verified_reports(archive, reviewed)
    latest = max(row['issue_date'] for row in records)
    keys = {f"ID:{ISSUER.upper()}:{row['permit_id']}": row for row in records}
    new_rows = [row for key, row in keys.items() if key not in progress.permits]
    if new_rows:
        progress.observe(SOURCE, PORTAL, new_rows, reviewed.isoformat(), latest_official_record_date=latest)
    retained = sum(progress.permits[key]['source_name'] == SOURCE for key in keys)
    date_list = ', '.join(day.isoformat() for day in days)
    return dict(
        source=COLLECTOR, source_url=PORTAL, status='manual',
        manual_review_at=reviewed.isoformat(), last_attempt_at=reviewed.isoformat(), latest_issued_date=latest,
        records_seen=len(ids), qualifying_records=0, progress_retained_records=retained,
        progress_issuer=ISSUER, progress_source_name=SOURCE, progress_only=True, progress_complete=False,
        note=f'Reviewed iMS issue dates {date_list} only. {len(records)} issued new detached homes '
             f'from {len(ids)} report rows. Weekly PDF acquisition has separate source health.',
    )
