"""Primary building permits from the City of Post Falls public report export."""

from __future__ import annotations

import calendar
import csv
from collections import Counter
from datetime import date
import hashlib
import io
import os
import re
import shutil

from .base import CollectorResult
from .issued_progress import issued_progress
from ..models import Permit


ISSUER = 'Post Falls'
COLLECTOR = 'Post Falls monthly reports'
SOURCE = 'City of Post Falls Monthly Issued Building Reports'
LANDING = 'https://postfalls.gov/175/Building'
STORY = re.compile(r'https://stories\.opengov\.com/postfalls/published/[\w-]+')
DETAIL = re.compile(r'https://controlpanel\.opengov\.com/transparency-reporting/postfalls/[\w-]+/[\w-]+\?savedViewId=[\w-]+')
MONTH_LINK = re.compile(r'^(' + '|'.join(calendar.month_name[1:]) + r') Building Report$')
REPORTS = ('Residential', 'Commercial')
TYPE_MAP = {
    ('Residential', 'Single-Family'): ('New Single Family Residential', 'New construction single-family dwelling', 'Single Family Units'),
    ('Residential', 'Duplex'): ('New Duplex Residential', 'New construction duplex', 'Duplex Units'),
    ('Residential', 'Townhouse'): ('New Townhouse Residential', 'New construction townhouse', 'Townhouse Units'),
    ('Commercial', 'Multi-Family'): ('New Multifamily Building', 'New construction multi-family building', 'Multifamily Units'),
    ('Commercial', 'Commercial'): ('New Commercial Building', 'New construction commercial building', None),
}
REQUIRED_FIELDS = {'Record #', 'Record Type', 'Address', 'Permit/License Issued Date', 'Type of Work',
                   'Building Type', 'Valuation', 'Contractor Name', 'Proposed Description',
                   *(fields[2] for fields in TYPE_MAP.values() if fields[2])}


def _open(page, url, allowed):
    if not allowed.fullmatch(url):
        raise ValueError('Post Falls report points outside its official public route')
    response = page.goto(url, wait_until='domcontentloaded', timeout=25_000)
    if response is None or not response.ok:
        raise ValueError(f'Post Falls public report returned HTTP {response.status if response else "unknown"}')
    if not allowed.fullmatch(page.url):
        raise ValueError('Post Falls public report redirected outside its expected route')


def _view_title(group):
    return f'{group} New Construction Permits Issued by Month'


def _report_grid(page, group):
    title = _view_title(group)
    grid = page.locator('table').filter(has=page.get_by_text('Building Type', exact=True))
    for candidate in grid.all():
        result = candidate.evaluate('''(table, title) => {
            for (let ancestor = table.parentElement; ancestor; ancestor = ancestor.parentElement) {
                const links = Array.from(ancestor.querySelectorAll('a')).filter(a => a.textContent.trim() === 'View Report');
                if (links.length === 1 && ancestor.innerText.trim().startsWith(title)) {
                    return [links[0].href, Array.from(table.rows, row => Array.from(row.cells, cell => cell.innerText.trim()))];
                }
                if (links.length > 1) break;
            }
            return null;
        }''', title)
        if result:
            return result
    raise ValueError(f'Post Falls City report lacks the {group.lower()} issue count and detail link')


def _download(browser, url, group):
    page = browser.new_page(accept_downloads=True)
    try:
        _open(page, url, DETAIL)
        page.get_by_text(_view_title(group), exact=True).first.wait_for(timeout=20_000)
        page.get_by_text('Details', exact=True).first.click(timeout=20_000)
        page.get_by_role('columnheader', name='Record #', exact=True).wait_for(timeout=20_000)
        page.get_by_role('button', name='Export CSV', exact=True).click(timeout=12_000)
        records = page.get_by_role('dialog').get_by_role('button', name=re.compile(r'^Records'))
        with page.expect_download(timeout=20_000) as waiting:
            records.click(timeout=12_000)
        path = waiting.value.path()
        if not 0 < path.stat().st_size <= 4_000_000:
            raise ValueError('Post Falls report exported an empty or oversized CSV')
        return path.read_bytes()
    finally:
        page.close()


def _source_data():
    from playwright.sync_api import sync_playwright

    executable = os.getenv('POST_FALLS_CHROME') or shutil.which('google-chrome')
    if not executable:
        raise RuntimeError('Post Falls public report requires system Chrome')
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=executable)
        try:
            page = browser.new_page()
            _open(page, LANDING, re.compile(re.escape(LANDING)))
            links = page.locator('a[href^="https://stories.opengov.com/postfalls/published/"]').filter(has_text=MONTH_LINK)
            first = links.first
            title = ' '.join((first.text_content(timeout=15_000) or '').split())
            story = first.get_attribute('href') or ''
            _open(page, story, STORY)
            source_title = page.title()
            edition = re.fullmatch(r'CDV Monthly Report (' + '|'.join(calendar.month_name[1:]) + r') (20\d{2})', source_title)
            if not edition or not MONTH_LINK.fullmatch(title) or MONTH_LINK.fullmatch(title).group(1) != edition.group(1):
                raise ValueError('Post Falls City report month disagrees with its archive label')
            page.get_by_text(_view_title('Commercial'), exact=True).first.wait_for(timeout=25_000)
            tables = [_report_grid(page, group) for group in REPORTS]
            return story, edition.group(1), int(edition.group(2)), {
                group: (url, counts, _download(browser, url, group))
                for group, (url, counts) in zip(REPORTS, tables)
            }
        finally:
            browser.close()


def _published_counts(table, months):
    headers = table[0]
    if headers[0] != 'Building Type' or len(set(headers)) != len(headers):
        raise ValueError('Post Falls report monthly count headings changed')
    result = Counter()
    for month in months:
        idx = headers.index(f'{calendar.month_name[month.month]} {month.year}')
        total = None
        for label, *cells in table[1:]:
            value = cells[idx - 1].replace(',', '')
            if label == 'Count' and not value:
                continue  # repeating table header
            if label == 'COUNT':
                total = int(value or 0)
            elif value:
                result[(month, label)] = int(value)
        if total is None or sum(count for (observed, _), count in result.items() if observed == month) != total:
            raise ValueError('Post Falls report does not reconcile to its printed monthly subtotal')
    return result


def _parse_export(group, url, content, months, expected):
    reader = csv.DictReader(io.StringIO(content.decode('utf-8-sig'), newline=''))
    fields = reader.fieldnames or []
    if len(fields) != len(set(fields)) or not REQUIRED_FIELDS <= set(fields):
        raise ValueError('Post Falls issued report CSV headings changed')
    seen = set()
    observed = Counter()
    permits = []
    for row in reader:
        if None in row or any(row[field] is None for field in REQUIRED_FIELDS):
            raise ValueError('Post Falls report exported a malformed row')
        issued = date.fromisoformat(row['Permit/License Issued Date'])
        if issued.replace(day=1) not in months:
            continue
        permit_id = row['Record #'].strip()
        prefix = 'BLDR' if group == 'Residential' else 'BLDC'
        if (not re.fullmatch(prefix + r'-\d{2}-\d+', permit_id) or permit_id in seen
                or row['Record Type'] != f'{group} Building Permit' or row['Type of Work'] != 'New Construction'):
            raise ValueError('Post Falls report returned invalid, duplicate or out-of-scope permit rows')
        seen.add(permit_id)
        building = row['Building Type']
        observed[(issued.replace(day=1), building)] += 1
        support = TYPE_MAP.get((group, building))
        if not support:
            continue
        address = row['Address'].strip()
        if not address:
            raise ValueError('Post Falls primary building lacks City jobsite evidence')
        permit_type, building_use, unit_field = support
        contractor = row['Contractor Name'].strip()
        if contractor.lower() in {'owner', 'owner builder', 'owner-builder', 'self', 'tbd', 'n/a'}:
            contractor = ''
        units = int(row[unit_field]) if unit_field and row[unit_field] else None
        permits.append(Permit(
            state='ID', jurisdiction=ISSUER, permit_number=permit_id, issued_date=issued.isoformat(),
            permit_type=permit_type, building_use=building_use, address=address,
            city=ISSUER, county='Kootenai', source_name=SOURCE, source_url=url, status='Issued',
            project_name=row['Proposed Description'].strip() or None, contractor=contractor or None,
            units=units, valuation=float(row['Valuation']) if row['Valuation'] else None,
            raw={'source_issue_date_authoritative': True, 'report_record_type': row['Record Type'],
                 'report_work_type': row['Type of Work'], 'report_building_type': building},
        ))
    if observed != expected:
        raise ValueError('Post Falls permit IDs do not reconcile to the City monthly counts by building type')
    return permits


def parse_reports(story, month_name, year, reports, today):
    month = list(calendar.month_name).index(month_name)
    months = [date(year, m, 1) for m in range(max(1, month - 1), month + 1)]
    end = date(year, month, calendar.monthrange(year, month)[1])
    if end >= today:
        raise ValueError('Post Falls report month is not complete')
    permits = []
    observed = 0
    progress = []
    for group in REPORTS:
        url, table, content = reports[group]
        expected = _published_counts(table, months)
        observed += sum(expected.values())
        rows = _parse_export(group, url, content, months, expected)
        digest = hashlib.sha256(content).hexdigest()
        for permit in rows:
            row = issued_progress(permit, evidence_version='post_falls_monthly_issued_v1',
                                  party_role='contractor', source_role='Contractor Name')
            row['source_evidence'] = {'permit_type': permit.permit_type, 'site_address': permit.address}
            permit.raw['report_csv_sha256'] = digest
            progress.append(row)
        permits.extend(rows)
    latest = max((row.issued_date for row in permits), default=None)
    note = (f'Official City monthly building register, {months[0]} through {end}; '
            f'{observed} exported records reconcile to City subtotals; {len(permits)} primary buildings. '
            'No current-month coverage from this report.')
    return CollectorResult(
        COLLECTOR, story, permits, note, status='stale' if (today - end).days > 45 else 'ok',
        latest_issued_date=latest, report_period_end=end.isoformat(),
        progress=progress, progress_complete=True, progress_source_name=SOURCE,
        progress_coverage_start=months[0].isoformat(), progress_coverage_end=end.isoformat(),
    )


class PostFallsMonthlyReportCollector:
    name = COLLECTOR
    landing_url = LANDING

    def collect(self):
        if os.getenv('POST_FALLS_REPORTS_ENABLED') != '1':
            raise RuntimeError('Post Falls public City report browser dependencies unavailable')
        return parse_reports(*_source_data(), date.today())
