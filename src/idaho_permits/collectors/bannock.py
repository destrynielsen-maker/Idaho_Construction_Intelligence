"""County-issued building permits from Bannock County's monthly reports."""

from datetime import date, timedelta
import re
from urllib.parse import urlsplit

from .monthly_reports import MonthlyReportCollector, month_from_label, pdf_layout, report_date, valuation


HOST = 'www.bannockcounty.gov'
REPORT_LINK = re.compile(r'/wp-content/uploads/20\d{2}/\d{2}/([A-Za-z]+)-(20\d{2})-MONTHLY-BUILDING-PERMIT-REPORT\.pdf', re.I)
ISSUED_ROW = re.compile(r'\b([A-Z]{1,6}-\d{2}-\d+)\s{2,}(\d{1,2}/\d{1,2}/20\d{2})\b')


ARIMO_AGREEMENT_START = date(2024, 12, 17)
ARIMO_RECORD_TYPE = re.compile(r'City of Arimo(?: Building Permit)?', re.I)


class BannockCountyPermitCollector(MonthlyReportCollector):
    track_issued_progress = True
    name = 'Bannock County'
    county = 'Bannock'
    source_name = 'Bannock County monthly issued building permits'
    landing_url = f'https://{HOST}/planning/'
    scope = 'Bannock County-issued new detached dwellings, including verified jobsites in Arimo'

    def collect(self, today=None):
        result = super().collect(today)
        latest_period_end = date.fromisoformat(result.report_period_end)
        if result.progress_coverage_end == result.report_period_end:
            result.progress_coverage_start = latest_period_end.replace(day=1).isoformat()
            next_edition = (latest_period_end + timedelta(days=1)).strftime('%B %Y')
            result.note += (f' Latest reviewed report ends {result.report_period_end}. '
                            f'Next monthly edition to check is {next_edition}.')
        return result

    def report_month(self, label, url):
        period = month_from_label(label)
        target = urlsplit(url)
        match = REPORT_LINK.fullmatch(target.path)
        if target.scheme != 'https' or target.netloc != HOST or target.query or target.fragment or not match:
            return None
        return period if period == month_from_label(f'{match[1]} {match[2]}') else None

    def parse_report(self, data, period, today, url):
        return self.parse_pages(pdf_layout(data, normalize_rotation=True), period, today, url)

    def parse_pages(self, pages, period, today, url):
        permits, observed = [], {}
        header_verified = False
        for page_number, page in enumerate(pages, 1):
            for line in page.splitlines():
                if 'Record #' in line and 'Issued Date' in line and 'Project Description' in line:
                    header_verified = True
                match = ISSUED_ROW.search(line)
                if not match:
                    continue
                if not header_verified:
                    raise ValueError('Bannock issued-date table header is missing')
                number, when = match.groups()
                arimo = number.startswith('A-') and bool(ARIMO_RECORD_TYPE.fullmatch(line[:match.start()].strip()))
                if len(number.split('-', 1)[0]) == 1 and not arimo:
                    continue  # Other municipal permit series lack verified County issuing authority.
                issued = report_date(when, period, today)
                if arimo and issued < ARIMO_AGREEMENT_START:
                    continue
                if number in observed:
                    raise ValueError('Duplicate Bannock permit identity')
                observed[number] = issued
                if not number.startswith('RDP-') and not arimo:
                    continue
                fields = re.split(r'\s{2,}', line[match.end():].strip())
                if len(fields) < 5 or fields[-3:-1] != ['New Dwelling', 'Single-Family']:
                    continue
                # The report supplies parcel and applicant information rather than a street address or contractor.
                evidence_url = f'{url}#page={page_number}' if arimo else url
                permit_title = 'City of Arimo Building Permit' if arimo else 'Residential Dwelling Permit'
                permits.append(self.make_permit(number, issued, 'New Single Family Residential', '', evidence_url,
                    f'{permit_title}: New Dwelling / Single-Family', city='Arimo' if arimo else None,
                    units=1, valuation=valuation(fields[-1])))
        if not header_verified:
            raise ValueError('Bannock issued-date table header is missing')
        return permits, observed
