"""City of Ketchum's year-to-date application completion observations."""

from calendar import monthrange
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import re
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit

from .base import CollectorResult
from .monthly_reports import MONTHS, _ReportLinks, _get, month_from_label


ISSUER = 'Ketchum'
SOURCE = 'City of Ketchum Construction Activity Report'
LANDING = 'https://ketchumidaho.gov/225/Construction-Activity-Report'
INDEX_TITLE = re.compile(r'([A-Za-z]+ 20\d{2}) Construction Activity Report \(PDF\)')
DOCUMENT = re.compile(r'/DocumentCenter/View/(\d+)(?:/[-A-Za-z0-9]+)?')
PERMIT = re.compile(r'\d{2}-KET-\d{5}')
HEADERS = ('Permit Number', 'Date Application Complete', 'Name of Project', 'Project Address',
           'Contractor', 'Type of Permit', 'Cost', 'Permit (Inspection)', 'BLDG Plan Chk',
           'P&Z Plan Chk', 'FIRE Plan Chk', 'Permit Total')
PRIMARY = {'new construction residential', 'residential new construction', 'residental new construction',
           'new construction multi-family', 'new construction commercial', 'commercial new construction'}


def _document_id(url):
    parts = urlsplit(url)
    if (parts.scheme == 'https' and parts.netloc == 'ketchumidaho.gov' and not parts.fragment
            and parts.query in ('', 'bidId=') and (match := DOCUMENT.fullmatch(parts.path))):
        return match[1]
    return None


def _pause(started):
    sleep(max(0, 10 - (monotonic() - started)))  # The publisher's default crawl delay.


def _official_pdf(url):
    started = monotonic()
    try:
        return _get(url), url
    except HTTPError as error:
        if error.code != 301:
            raise
        canonical = urljoin(url, error.headers.get('Location', ''))
        if canonical == url or not _document_id(url) or _document_id(canonical) != _document_id(url):
            raise
        error.close()
    _pause(started)
    return _get(canonical), canonical


def _charge(value):
    if not re.fullmatch(r'\$\s*\d[\d,]*\.\d{2}', value):
        raise ValueError('Ketchum report construction cost is missing or has an unexpected format')
    return Decimal(value.replace('$', '').replace(',', '').strip())


def _completion_date(value, today):
    layout = '%m/%d/%Y' if len(value.rsplit('/', 1)[-1]) == 4 else '%m/%d/%y'
    result = datetime.strptime(value, layout).date()
    if result > today:
        raise ValueError('Ketchum report contains a future application completion date')
    return result


def _progress(record, completed, evidence, page, digest):
    permit_id, _, project, address, contractor, permit_type, *_ = record
    if not project or not address:
        raise ValueError('Ketchum primary building application lacks a project or jobsite')
    source_url = f'{evidence}#page={page}'
    parties = []
    if contractor.casefold() not in {'', '-', 'n/a', 'none', 'tbd', 'owner'}:
        parties.append(dict(name=contractor, role='contractor', source_role='City report Contractor', source_url=source_url))
    return dict(state='ID', issuer=ISSUER, permit_id=permit_id, record_kind='building_permit',
                stage='unknown', source_status='Application complete', project_name=project,
                inspection_status='unknown', source_url=source_url, named_parties=parties,
                progress_evidence_version='ketchum-city-application-complete-v1',
                source_evidence=dict(application_complete_date=completed.isoformat(), site_address=address,
                                     permit_type=permit_type, pdf_page=str(page), pdf_sha256=digest))


def _parse_tables(pages, period, today, evidence, digest):
    rows, ids, latest = [], set(), None
    withheld = 0
    month, subtotal, count = 0, Decimal(0), 0
    in_month = False
    for page_number, tables in enumerate(pages, 1):
        header = False
        for table in tables:
            for raw in table:
                record = tuple(' '.join((cell or '').split()) for cell in raw)
                if len(record) != len(HEADERS):
                    raise ValueError('Ketchum report table column count changed')
                label = record[0]
                if record == HEADERS:
                    header = True
                elif not label:
                    continue  # Unlabeled cumulative cost and fee line.
                elif not header:
                    raise ValueError('Ketchum report application completion column is missing')
                elif label.casefold() in MONTHS:
                    next_month = MONTHS[label.casefold()]
                    if in_month or next_month != month + 1 or next_month > period.month:
                        raise ValueError('Ketchum report monthly sections do not match its edition')
                    month, subtotal, count = next_month, Decimal(0), 0
                    in_month = True
                elif label.casefold().endswith(' total'):
                    if (not in_month or MONTHS.get(label.casefold()[:-6]) != month
                            or _charge(record[6]) != subtotal or (record[1] and record[1] != str(count))):
                        raise ValueError('Ketchum report rows do not reconcile to the published monthly subtotal')
                    in_month = False
                elif in_month and PERMIT.fullmatch(label) and label not in ids:
                    ids.add(label)
                    count += 1
                    subtotal += _charge(record[6])
                    completed = _completion_date(record[1], today)
                    if (completed.year, completed.month) != (period.year, month):
                        withheld += 1
                        continue
                    latest = max(completed, latest or completed)
                    if record[5].casefold() in PRIMARY:
                        rows.append(_progress(record, completed, evidence, page_number, digest))
                else:
                    raise ValueError('Ketchum report has an unexpected or duplicate permit row')
        if not header:
            raise ValueError('Ketchum report application completion column is missing')
    if in_month or month != period.month or not ids or latest is None:
        raise ValueError('Ketchum report appears incomplete for its published edition')
    return rows, len(ids), withheld, latest


class KetchumApplicationCollector:
    name = ISSUER
    landing_url = LANDING
    progress_only = True

    def collect(self, today=None):
        import pdfplumber

        today = today or date.today()
        started = monotonic()
        parser = _ReportLinks()
        parser.feed(_get(LANDING, limit=1_200_000).decode('utf-8-sig'))
        reports = set()
        for label, href in parser.links:
            match = INDEX_TITLE.fullmatch(label)
            if match and (period := month_from_label(match[1])):
                url = urljoin(LANDING, href)
                if not _document_id(url) or period > today:
                    raise ValueError('Ketchum City report points outside the supported publisher or period')
                reports.add((period, url))
        if len(reports) != 1:
            raise ValueError('Ketchum City page did not supply exactly one current report edition')
        (period, url), = reports
        _pause(started)
        data, evidence = _official_pdf(url)
        if not data.startswith(b'%PDF-'):
            raise ValueError('Ketchum publication did not return a PDF')
        with pdfplumber.open(BytesIO(data)) as pdf:
            if not 1 <= len(pdf.pages) <= 25:
                raise ValueError('Ketchum report page count is outside the supported range')
            rows, total, withheld, latest = _parse_tables((page.extract_tables() for page in pdf.pages),
                                                            period, today, evidence, sha256(data).hexdigest())
        period_end = period.replace(day=monthrange(period.year, period.month)[1])
        coverage_end = min(period_end, today)
        stale = (today - period_end).days > 60
        status = 'stale' if stale else 'degraded' if withheld else 'ok'
        discrepancy = ('One date disagrees with its report section and is withheld. ' if withheld == 1 else
                       f'{withheld} dates disagree with their report sections and are withheld. ' if withheld else '')
        latest_primary = max((row['source_evidence']['application_complete_date'] for row in rows), default=None)
        primary_date = f' Latest accepted application completion {latest_primary}.' if latest_primary else ''
        note = (f'{total} City report rows reconciled. {len(rows)} primary building application-complete records. '
                f'{discrepancy}'
                'Issue dates and current permit stages are unavailable from this report.' + primary_date)
        return CollectorResult(ISSUER, LANDING, [], note, status=status,
                               progress=rows, progress_complete=True, progress_source_name=SOURCE,
                               progress_coverage_start=date(period.year, 1, 1).isoformat(),
                               progress_coverage_end=coverage_end.isoformat(), progress_latest_record_date=latest.isoformat())
