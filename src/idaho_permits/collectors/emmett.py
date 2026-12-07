"""Track explicit new-home building approvals from City of Emmett reports."""

from calendar import monthrange
from datetime import date, datetime
from html.parser import HTMLParser
import re
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

from .base import CollectorResult
from .monthly_reports import _get, month_from_label, pdf_layout


CITY_HOST = 'www.cityofemmett.org'
CDN_HOST = '683a34cd-5861-466b-aa4a-30998ca6aa6d.filesusr.com'
INDEX = f'https://{CITY_HOST}/building-permits-issued'
SOURCE_NAME = 'City of Emmett monthly building permit approval report'
AGENT = 'IdahoConstructionIntelligence/1.0'
REPORT_PATH = re.compile(r'/_files/ugd/([a-f0-9]{6}_[a-f0-9]{32}\.pdf)')
LEGACY_COLUMNS = ('Permit', 'Date', 'Property Address', 'Type', 'Applicant', 'Valuation', 'Exp. Date')
GROUPED_COLUMNS = ('Date', 'Permit', 'Property #', 'Type', 'Applicant', 'Valuation', 'Exp. Date')


def _month_end(period):
    return period.replace(day=monthrange(period.year, period.month)[1])


class _ArchiveLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inside = False
        self.year = None
        self.heading = None
        self.link = None
        self.links = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'main' and attrs.get('id') == 'PAGES_CONTAINER':
            self.inside = True
        if self.inside and tag == 'h5':
            self.heading = []
        if self.inside and tag == 'a' and attrs.get('href'):
            self.link = attrs['href'], []

    def handle_data(self, data):
        if self.heading is not None:
            self.heading.append(data)
        if self.link is not None:
            self.link[1].append(data)

    def handle_endtag(self, tag):
        if tag == 'a' and self.link is not None:
            href, parts = self.link
            label = ''.join(parts).strip(' \t\r\n\u00a0\u200b')
            period = month_from_label(f'{label} {self.year}')
            if period:
                self.links.append((period, urljoin(INDEX, href)))
            self.link = None
        if tag == 'h5' and self.heading is not None:
            heading = ''.join(self.heading).strip()
            if re.fullmatch(r'20\d{2}', heading):
                self.year = heading
            self.heading = None
        if tag == 'main':
            self.inside = False


def _robots(host):
    url = f'https://{host}/robots.txt'
    try:
        body = _get(url, limit=64_000)
    except HTTPError as error:
        if host != CDN_HOST or error.code not in {403, 404}:
            raise
        # RFC 9309 permits following the public asset link when its robots file
        # is unavailable. A denial on the asset itself is never retried.
        error.close()
        return None
    rules = RobotFileParser(url)
    rules.parse(body.decode('utf-8-sig').splitlines())
    return rules


def _check_policy(rules, url):
    if rules is not None and not rules.can_fetch(AGENT, url):
        raise ValueError('Emmett publisher policy disallows this URL')


def _asset_name(url):
    parts = urlsplit(url)
    match = REPORT_PATH.fullmatch(parts.path)
    if parts.scheme != 'https' or parts.netloc != CITY_HOST or parts.query or parts.fragment or not match:
        raise ValueError('Unexpected Emmett publisher report URL')
    return match[1]


def _report(url, city_policy, cdn_policy):
    name = _asset_name(url)
    _check_policy(city_policy, url)
    try:
        return _get(url)
    except HTTPError as error:
        location = error.headers.get('Location')
        destination = f'https://{CDN_HOST}/ugd/{name}'
        if (error.code not in {301, 302, 307, 308} or not location
                or urljoin(url, location) != destination or error.headers.get('CF-Mitigated')):
            raise
        error.close()
    _check_policy(cdn_policy, destination)
    return _get(destination)


def _grouped_rows(lines, starts):
    category_has_subtotal = None
    permit_type = None
    count = 0
    for line in lines:
        subtotal = re.fullmatch(r'   Total Permits:\s+(\d+)', line)
        if subtotal and permit_type is not None and count == int(subtotal[1]):
            category_has_subtotal = True
            permit_type = None
            count = 0
        elif (re.fullmatch(r' [A-Z0-9]{2,8} [A-Z][A-Z /&-]*', line)
              and permit_type is None and category_has_subtotal is not False):
            category_has_subtotal = False
        elif (re.fullmatch(r'   [A-Z0-9][A-Z0-9 /&-]*', line)
              and permit_type is None and category_has_subtotal is not None):
            permit_type = line.strip()
        elif permit_type is not None and line[starts[3]:starts[4]].strip() == permit_type:
            count += 1
            yield line
        else:
            raise ValueError('Unrecognized Emmett approval report group or incorrect subtotal')
    if permit_type is not None or not category_has_subtotal:
        raise ValueError('Emmett approval report group is missing its subtotal')


def _approval_rows(data, url, period, today):
    rows = {}
    expected_period = f'{period:%m/%d/%y} to {_month_end(period):%m/%d/%y}'
    for page, layout in enumerate(pdf_layout(data), 1):
        lines = [line for line in layout.splitlines() if line.strip()]
        if len(lines) < 6 or not re.search(r'\bCITY OF EMMETT\s+Page:', lines[0]):
            raise ValueError('Unrecognized City of Emmett approval report schema')
        columns = tuple(re.split(r'\s{2,}', lines[3].strip()))
        legacy = (f'Permit Detail by Type For Permits Approved from {expected_period}' in lines[1]
                  and re.search(r'Report ID:\s*P100A2\s*$', lines[1])
                  and lines[2].strip() == 'Approval'
                  and columns == LEGACY_COLUMNS)
        grouped = (f'Permit Detail by Permit Type For Permits Approved from {expected_period}' in lines[1]
                   and re.search(r'Report ID:\s*P100F\s*$', lines[1])
                   and re.split(r'\s{2,}', lines[2].strip()) == ['Approval', 'Property Address']
                   and columns == GROUPED_COLUMNS)
        if not (legacy or grouped):
            raise ValueError('Unrecognized City of Emmett approval report schema')
        if not re.fullmatch(r'\s*(?:-+\s+){6}-+\s*', lines[4]):
            raise ValueError('Unrecognized City of Emmett approval report columns')
        starts = [item.start() for item in re.finditer(r'-+', lines[4])]
        report_rows = _grouped_rows(lines[5:], starts) if grouped else lines[5:]
        for line in report_rows:
            first = line[starts[0]:starts[1]].strip()
            second = line[starts[1]:starts[2]].strip()
            approval, number = (first, second) if grouped else (second, first)
            kind = line[starts[3]:starts[4]].strip()
            if not re.fullmatch(r'\d{5,8}', number) or not kind or number in rows:
                raise ValueError('Invalid or duplicate Emmett permit approval row')
            approved = datetime.strptime(approval, '%m/%d/%y').date()
            if approved.replace(day=1) != period or approved > today:
                raise ValueError('Approval date falls outside the official Emmett report period')
            rows[number] = ({
                'state': 'ID', 'issuer': 'Emmett', 'permit_id': number, 'record_kind': 'building_permit',
                'stage': 'review_approved_no_issue', 'review_result': 'Approved', 'review_date': approved.isoformat(),
                'source_status': 'Permits Approved', 'source_url': f'{url}#page={page}',
                'inspection_status': 'unknown',
            } if kind == 'NEW HOME' else None)
    return rows


class EmmettApprovalCollector:
    name = 'Emmett'
    landing_url = INDEX
    progress_only = True
    progress_kind = 'approval'

    def collect(self, *, today=None):
        today = today or date.today()
        city_policy = _robots(CITY_HOST)
        _check_policy(city_policy, INDEX)
        archive = _ArchiveLinks()
        archive.feed(_get(INDEX, limit=1_200_000).decode('utf-8-sig'))
        reports = {}
        for period, url in archive.links:
            if _month_end(period) <= today:
                reports.setdefault(period, set()).add(url)
        selected = sorted(reports, reverse=True)[:2]
        if not selected or any(len(reports[period]) != 1 for period in selected):
            raise ValueError('No unambiguous monthly approval reports on the Emmett archive')
        cdn_policy = _robots(CDN_HOST)
        rows = {}
        for period in selected:
            (url,) = reports[period]
            batch = _approval_rows(_report(url, city_policy, cdn_policy), url, period, today)
            if rows.keys() & batch.keys():
                raise ValueError('Duplicate Emmett permit identity across approval reports')
            rows.update(batch)
        approvals = [row for row in rows.values() if row is not None]
        end = _month_end(selected[0])
        return CollectorResult(self.name, INDEX, [], progress=approvals, progress_complete=True,
            progress_source_name=SOURCE_NAME, progress_coverage_end=end.isoformat(),
            report_period_end=end.isoformat(), status='stale' if (today - end).days > 60 else 'ok',
            note=f'Official monthly approval dates for {len(approvals)} explicit NEW HOME records '
                 f'from {len(rows)} reviewed rows. Issuance and inspections are not reported.')
