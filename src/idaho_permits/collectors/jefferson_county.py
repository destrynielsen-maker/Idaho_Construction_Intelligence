"""Application receipt observations from Jefferson County's monthly statistics."""

from calendar import month_name, monthrange
from collections import Counter
from dataclasses import dataclass
from datetime import date
from io import BytesIO
import re
from time import monotonic, sleep
from urllib.parse import urljoin, urlsplit

from .base import CollectorResult
from .monthly_reports import _ReportLinks, _get, month_from_label, report_date


HOST = 'www.jcgov.us'
REPORT_LABEL = re.compile(r'([A-Za-z]+ 20\d{2}) Monthly Building Statistic Report', re.I)
REPORT_PATH = re.compile(
    r'/DocumentCenter/View/\d+/(?:(\d{1,2})-)?([A-Za-z]+)-(20\d{2})-Month?ly-Building-Statistic-Report', re.I,
)
CASE_ID = re.compile(r'(?<![\w-])\d{2}-\d{4}\b')
BUILDING_FIELDS = ('Case Number', 'Permit Type', 'Type Description', 'Location', 'Applicant Name',
                   'Contractor Name', 'Contractor Address', 'Accepted Date', 'Valuation')
STRUCTURAL_TYPES = {
    'BPR-NEW': 'Single Family Dwelling',
    'BPC-NEW': 'Commercial - New Construction',
    'MN-RESNEW': 'Menan- Residential New Construction',
    'LW-RESNEW': 'Lewisville- Residential New Construct.',
}
# September and October 2026 PDFs (6509 and 6550) give competing receipts for these cases.
CONFLICTING_RECEIPTS = {
    '26-0464': {date(2026, 9, 28), date(2026, 10, 15)},
    '26-0467': {date(2026, 9, 29), date(2026, 10, 15)},
}


@dataclass(frozen=True)
class _Application:
    number: str
    permit_type: str
    description: str
    accepted: date | None
    source_url: str


def _report_month(label, url):
    asset = urlsplit(url)
    path, title = REPORT_PATH.fullmatch(asset.path), REPORT_LABEL.fullmatch(label)
    if asset.scheme != 'https' or asset.netloc != HOST or asset.query or asset.fragment or not path or not title:
        return None
    period = month_from_label(title[1])
    if (period and f'{path[2]} {path[3]}'.casefold() == title[1].casefold()
            and (path[1] is None or int(path[1]) == period.month)):
        return period
    return None


class JeffersonCountyApplicationCollector:
    name = 'Jefferson County'
    source_name = 'Jefferson County monthly building application report'
    landing_url = f'https://{HOST}/571/Monthly-Building-Statistic-Reports'
    progress_only = True
    progress_kind = 'received'
    crawl_delay = 10

    def collect(self, today=None):
        today = today or date.today()
        started = monotonic()
        index = _ReportLinks()
        index.feed(_get(self.landing_url, limit=1_200_000).decode('utf-8-sig'))
        reports = {}
        for label, href in index.links:
            url = urljoin(self.landing_url, href)
            period = _report_month(label, url)
            if period and period <= today:
                reports.setdefault(period, set()).add(url)
        if not reports:
            raise ValueError('No recognized Jefferson County application reports on the publisher index')

        selected = sorted(reports, reverse=True)[:2]
        if any(len(reports[period]) != 1 for period in selected):
            raise ValueError('Conflicting Jefferson County report links for one month')
        applications = []
        for period in selected:
            wait = self.crawl_delay - (monotonic() - started)
            if wait > 0:
                sleep(wait)
            started = monotonic()
            (url,) = reports[period]
            applications.extend(self.parse_report(_get(url), period, today, url))

        counts = Counter(item.number for item in applications)
        duplicates = {number for number, count in counts.items() if count > 1}
        ambiguous, unsupported, progress = set(), set(), []
        for item in applications:
            expected = STRUCTURAL_TYPES.get(item.permit_type)
            if expected is None:
                continue
            if item.number in duplicates or item.accepted in CONFLICTING_RECEIPTS.get(item.number, ()):
                ambiguous.add(item.number)
                continue
            if item.description != expected or not item.accepted:
                unsupported.add(item.number)
                continue
            progress.append({'state': 'ID', 'issuer': self.name, 'permit_id': item.number,
                             'record_kind': 'building_permit', 'stage': 'unknown',
                             'received_date': item.accepted.isoformat(), 'inspection_status': 'unknown',
                             'source_url': item.source_url})

        recent = selected[0]
        end = recent.replace(day=monthrange(recent.year, recent.month)[1])
        latest = max((item.accepted for item in applications if item.accepted), default=None)
        coverage = max((item['received_date'] for item in progress), default=None)
        complete = not (ambiguous or unsupported)
        note = (f'{len(applications)} building application rows across {len(counts)} distinct case IDs in '
                f'{len(selected)} monthly reports. {len(duplicates)} case IDs repeat across reports. '
                f'{len(progress)} structural application receipts verified. {len(ambiguous)} scoped case IDs with '
                f'competing observations omitted; {len(unsupported)} lacked a matched type or accepted date.')
        if latest:
            note += f' Latest accepted date in the building reports: {latest.isoformat()}.'
        status = 'degraded' if not complete else 'stale' if (today - end).days > 60 else 'ok'
        return CollectorResult(self.name, self.landing_url, [], note, status=status, report_period_end=end.isoformat(),
                               progress=progress, progress_complete=complete, progress_source_name=self.source_name,
                               progress_coverage_end=coverage)

    def parse_report(self, data, period, today, url):
        import pdfplumber

        if not data.startswith(b'%PDF-'):
            raise ValueError('Jefferson County application report did not return a PDF')
        records = {}
        with pdfplumber.open(BytesIO(data)) as pdf:
            if not 1 <= len(pdf.pages) <= 25:
                raise ValueError('Jefferson County application report page count is outside the supported range')
            for page_number, page in enumerate(pdf.pages, 1):
                text = page.extract_text() or ''
                if page_number == 1 and text.splitlines()[:4] != [self.name, 'Planning, Zoning & Building Department',
                                                               f'{month_name[period.month]} {period.year}', 'Building Permits']:
                    raise ValueError('Jefferson County report title does not match the discovered period')
                ids = []
                for header, *rows in page.extract_tables():
                    table = [tuple(' '.join((cell or '').split()) for cell in row) for row in rows]
                    building_rows = [row for row in table if row and CASE_ID.fullmatch(row[0])]
                    if not building_rows:
                        continue
                    if (tuple(' '.join((cell or '').split()) for cell in header) != BUILDING_FIELDS
                            or any(len(row) != len(BUILDING_FIELDS) for row in building_rows)):
                        raise ValueError('Unrecognized Jefferson County building application columns')
                    for number, permit_type, description, _, _, _, _, accepted, _ in building_rows:
                        if number in records:
                            raise ValueError('Duplicate Jefferson County case ID within one report')
                        received = report_date(accepted, period, today) if accepted else None
                        records[number] = _Application(number, permit_type, description, received, f'{url}#page={page_number}')
                        ids.append(number)
                if Counter(CASE_ID.findall(text)) != Counter(ids):
                    raise ValueError('Jefferson County building case identities do not reconcile with the report text')
        if not records:
            raise ValueError('Jefferson County publication has no verifiable building application rows')
        return list(records.values())
