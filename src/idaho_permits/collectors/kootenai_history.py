"""Reviewed County iMS windows before rolling acquisition. No automatic freshness claim."""
from datetime import date, datetime, timedelta
import json
import re

from .kootenai_daily import project_report
from .kootenai_reviewed import ISSUER, PORTAL


SOURCE = 'Kootenai County iMS reviewed historical issues'
ARCHIVE = 'data/kootenai-reviewed-2026-11-26-12-13.json'
START = date(2026, 11, 26)
TOTALS = (1, 18, 21, 2, 12, 6)
PREVIOUSLY_REVIEWED = {'RES26-1759', 'RES26-1707'}
STORAGE_CASES = {'COM26-0090': 4, 'COM26-0091': 5, 'COM26-0092': 7}


def verified_history(archive):
    windows = archive['windows']
    if (archive['authority'] != ISSUER or archive['report_url'] != PORTAL
            or archive['date_field'] != 'Date Issued' or len(windows) != len(TOTALS)):
        raise ValueError('Unexpected County historical report scope')
    records, links, seen = {}, set(), set()
    for index, window in enumerate(windows):
        start = START + timedelta(days=3 * index)
        end = start + timedelta(days=2)
        prior_ids = PREVIOUSLY_REVIEWED if index == 2 else set()
        cases = window['cases']
        excluded = window['excluded_by_subtype'].values()
        digest = window['workbook_sha256']
        if (window['start'] != start.isoformat() or window['end'] != end.isoformat()
                or window['printed_total'] != TOTALS[index] or not re.fullmatch(r'[0-9a-f]{64}', digest)
                or sorted(window['prior_ids']) != sorted(prior_ids)
                or any(type(count) is not int or count < 1 for count in excluded)
                or len(cases) + len(prior_ids) + sum(excluded) != TOTALS[index]):
            raise ValueError('Historical County report date, digest or counts do not reconcile')
        case_links, row_numbers = {}, set()
        for item in cases:
            number, issued, link = item['permit_id'], item['issue_date'], item['case_url']
            if (not re.fullmatch(r'(?:RES|COM)\d{2}-\d{4}', number) or number in PREVIOUSLY_REVIEWED
                    or not number.startswith(item['permit_type'][:3]) or not start.isoformat() <= issued <= end.isoformat()
                    or type(item['row']) is not int or item['row'] < 1 or item['row'] in row_numbers
                    or not item['address'].strip() or link in links or number in seen):
                raise ValueError('Invalid historical County issue or duplicated case')
            seen.add(number)
            links.add(link)
            row_numbers.add(item['row'])
            case_links.setdefault(issued, {})[number] = link
        result = project_report(cases, digest, case_links, start, end)
        if len(result.progress) != len(cases):
            raise ValueError('Historical County work does not establish new construction')
        for item, record in zip(cases, result.progress, strict=True):
            number = record['permit_id']
            if number.startswith('COM'):
                building = STORAGE_CASES.get(number)
                if (building is None or item['case_title'] != f'NEW STORAGE BLDG #{building} | Windmill Storage North LLC'
                        or not item['scope'].startswith('NEW STORAGE BLDG |') or item['issue_date'] != '2026-12-03'):
                    raise ValueError('Historical County commercial building evidence changed')
                record['source_evidence']['reported_scope_of_work'] = record['project_name']
                record['project_name'] = item['case_title']
                if number == 'COM26-0092':
                    record['evidence_conflicts'] = ['The reported 8,400 sq ft conflicts with the printed 24 by 35 dimensions.']
            records[number] = record
    if len(records) != 15 or not STORAGE_CASES.keys() <= records.keys():
        raise ValueError('Historical County permit identities did not reconcile')
    return records


def apply_reviewed_history(root, progress, generated_at):
    path = root / ARCHIVE
    if not path.is_file():
        return None
    archive = json.loads(path.read_text(encoding='utf-8'))
    reviewed = datetime.fromisoformat(archive['reviewed_at'])
    if datetime.fromisoformat(generated_at) < reviewed:
        return None
    records = verified_history(archive)
    for number in PREVIOUSLY_REVIEWED:
        prior = progress.permits.get(f'ID:{ISSUER.upper()}:{number}', {})
        if prior.get('issued_flag') is not True or prior.get('issue_date') != '2026-12-02':
            raise ValueError('December 2 Kootenai review overlap requires reconciliation')
    latest = max(row['issue_date'] for row in records.values())
    pending = []
    for number, row in records.items():
        current = progress.permits.get(f'ID:{ISSUER.upper()}:{number}')
        if current is None:
            pending.append(row)
        elif current['issue_date'] != row['issue_date']:
            raise ValueError('County history conflicts with a retained issue date')
    if pending:
        progress.observe(SOURCE, PORTAL, pending, reviewed.isoformat(), latest_official_record_date=latest)
    retained = sum(row['source_name'] == SOURCE for row in progress.permits.values())
    return dict(
        source=SOURCE, source_url=PORTAL, status='manual', manual_review_at=reviewed.isoformat(),
        last_attempt_at=reviewed.isoformat(), latest_issued_date=latest, records_seen=sum(TOTALS),
        qualifying_records=0, progress_retained_records=retained, progress_issuer=ISSUER,
        progress_source_name=SOURCE, progress_only=True, progress_complete=False,
        note='Reviewed Nov 26–Dec 13, 2026. Six County reports, 60 rows. Twelve detached homes and three '
             'commercial storage buildings, plus two homes in the earlier review. Daily collection is separate.',
    )
