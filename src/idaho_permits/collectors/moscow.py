"""Moscow city-issued permits from the official monthly archive."""

from calendar import month_name
from datetime import date
from decimal import Decimal
from hashlib import sha256
import re
from urllib.parse import urlsplit

from .issued_progress import issued_progress
from .monthly_reports import MonthlyReportCollector, month_from_label, pdf_layout, report_date, valuation


HOST = 'www.ci.moscow.id.us'
VERSION = 'moscow-monthly-issued-v1'
REPORT = re.compile(r'https://www\.ci\.moscow\.id\.us/ArchiveCenter/ViewFile/Item/\d+')
WORK = {'NEW SINGLE FAMILY': 'single_family', 'NEW COMMERCIAL': 'commercial'}
PERMIT_ID = re.compile(r'BLD20\d{2}-\d+')
HEADER = ['Permit Number', 'Issue Date', 'Owner', 'Units', 'Contractor', 'Address', 'Permit Type', 'Total Valuation']
BUILDING_TYPES = {
    'NEW SINGLE FAMILY': 'New Single Family Residential',
    'NEW COMMERCIAL': 'New Commercial Building',
}


def _money(text):
    if valuation(text) is None:
        raise ValueError('Missing Moscow valuation')
    return Decimal(text.replace('$', '').replace(',', '').strip())


def archive_id(url):
    page = urlsplit(url)
    if page.scheme == 'https' and page.netloc == HOST and page.path == '/Archive.aspx' and not page.fragment:
        return re.fullmatch(r'ADID=(\d+)', page.query)
    return None


class MoscowPermitCollector(MonthlyReportCollector):
    track_issued_progress = True
    name = 'Moscow'
    county = 'Latah'
    source_name = 'City of Moscow Monthly Building Permits Issued'
    landing_url = f'https://{HOST}/Archive.aspx?AMID=39'
    crawl_delay = 10
    retry_timeout = True
    report_limit = 3
    scope = 'city-issued new single-family and commercial building permits'

    def progress_row(self, permit):
        row = issued_progress(permit, evidence_version=VERSION, party_role='contractor', source_role='Contractor')
        row['source_evidence']['permit_type'] = permit.raw['source_type']
        return row

    def report_month(self, label, url):
        match = re.fullmatch(r'(20\d{2}) ([A-Za-z]+) Building Permits Issued \(PDF\)', label)
        return month_from_label(f'{match[2]} {match[1]}') if match and archive_id(url) else None

    def report_url(self, url):
        # Moscow's linked Archive.aspx record redirects to this same-host PDF route.
        return f'https://{HOST}/ArchiveCenter/ViewFile/Item/{archive_id(url)[1]}'

    def parse_report(self, data, period, today, url):
        pages = pdf_layout(data, normalize_rotation=True)
        permits, observed = self.parse_pages(pages, period, today, url)
        digest = sha256(data).hexdigest()
        for permit in permits:
            permit.raw['source_pdf_sha256'] = digest
        return permits, observed

    def parse_pages(self, pages, period, today, url):
        expected_period = f'{month_name[period.month]} {period.year}'.upper()
        permits, observed = [], {}
        unit_count, value, printed = 0, Decimal(0), None
        for page_number, page in enumerate(pages, 1):
            rows = [re.split(r'\s{2,}', line.strip()) for line in page.splitlines() if line.strip()]
            if rows[:2] != [[expected_period], HEADER]:
                raise ValueError('Unrecognized Moscow report month or issue-date table')
            for columns in rows[2:]:
                number = columns[0]
                if not PERMIT_ID.fullmatch(number):
                    if number == 'OTHER BLDG PERMITS':
                        continue  # Unidentified miscellaneous permits are outside the detailed rows.
                    if number.isdigit() and printed is None:
                        printed = (int(number), _money(''.join(columns[1:])))
                        continue
                    raise ValueError('Unrecognized Moscow issued-permit row')
                if len(columns) != len(HEADER) or number in observed:
                    raise ValueError('Incomplete or duplicate Moscow permit row')
                _, when, _, units, contractor, address, permit_type, amount = columns
                if not units.isdigit() or printed is not None:
                    raise ValueError('Unexpected Moscow detail row or missing amount')
                unit_count += int(units)
                amount_value = _money(amount)
                value += amount_value
                issued = report_date(when, period, today)
                observed[number] = issued
                kind = BUILDING_TYPES.get(permit_type)
                if kind is None:
                    continue
                if not address:
                    raise ValueError('Moscow ground-up permit is missing its address')
                company = contractor if re.search(r'\b(?:LLC|INC|CORP|CONSTRUCTION|BUILDERS|HOMES)\b', contractor, re.I) else None
                permits.append(self.make_permit(number, issued, kind, address, url, permit_type,
                    city=self.name, units=int(units), contractor=company, valuation=float(amount_value),
                    raw={'source_pdf_page': page_number}))
        if not observed:
            raise ValueError('Moscow monthly report has no individual issues')
        if printed != (unit_count, value):
            raise ValueError('Moscow printed units or valuation do not reconcile')
        return permits, observed
