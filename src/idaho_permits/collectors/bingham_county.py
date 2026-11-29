"""Issued building-permit observations from the Bingham County report archive."""

from calendar import monthrange
from collections import Counter
from datetime import date
from io import BytesIO
import re
from urllib.parse import quote, unquote, urljoin, urlsplit

from ..models import Permit
from .base import CollectorResult
from .issued_progress import issued_progress
from .monthly_reports import _ReportLinks, _get, month_from_label, report_date


HOST = 'www.binghamid.gov'
REPORT_PATH = re.compile(
    r'/media/Departments/PlanningandDevelopment/Building Permit Activity Reports/'
    r'(?P<folder_year>20\d{2}) Reports/(?P<month>[A-Za-z]+)(?P<separator>[- ])BP(?P=separator)'
    r'Y(?P<file_year>20\d{2})\.pdf', re.I,
)
PERMIT_ID = re.compile(r'\b[A-Z]{2,6}-\d{2}-\d+\b')
FIELDS = ('Record #', 'Title', 'Type', 'Date Issued', 'Owner Name', 'Full Address', 'Value')
STRUCTURAL_TITLES = {'BPR': 'Building & Mechanical Permit', 'BPC': 'Building Permit-Commercial Bldg Permit'}


def _report_link(label, href, landing_url):
    asset = urlsplit(urljoin(landing_url, href))
    path = unquote(asset.path)
    match = REPORT_PATH.fullmatch(path)
    if (asset.scheme != 'https' or asset.netloc != HOST or asset.query or asset.fragment or not match
            or match['folder_year'] != match['file_year'] or match['month'].casefold() != label.casefold()):
        return None
    period = month_from_label(f'{label} {match["file_year"]}')
    return (period, f'https://{HOST}{quote(path, safe="/")}') if period else None


class BinghamCountyPermitCollector:
    name = 'Bingham County'
    source_name = 'Bingham County monthly issued building permit report'
    landing_url = f'https://{HOST}/BuildingPermitActivityReports'
    progress_only = True
    progress_kind = 'issued'

    def collect(self, today=None):
        today = today or date.today()
        index = _ReportLinks()
        index.feed(_get(self.landing_url, limit=1_200_000).decode('utf-8-sig'))
        reports = {}
        for label, href in index.links:
            link = _report_link(label, href, self.landing_url)
            if link and link[0] <= today:
                period, url = link
                reports.setdefault(period, set()).add(url)
        if not reports:
            raise ValueError('No recognized Bingham County issued-permit reports on the publisher index')

        selected = sorted(reports, reverse=True)[:2]
        if any(len(reports[period]) != 1 for period in selected):
            raise ValueError('Conflicting Bingham County issued-permit links for one month')
        progress, components = {}, {}
        for period in selected:
            (url,) = reports[period]
            issued, identities = self.parse_report(_get(url), period, today, url)
            if progress.keys() & issued.keys() or components.keys() & identities.keys():
                raise ValueError('Duplicate Bingham County issuance evidence across report periods')
            progress.update(issued)
            components.update(identities)

        recent = selected[0]
        end = recent.replace(day=monthrange(recent.year, recent.month)[1])
        covered = end if end <= today else max(components.values())
        latest = max((row['issue_date'] for row in progress.values()), default=None)
        distinct = len({number for number, _ in components})
        return CollectorResult(
            self.name, self.landing_url, [],
            f'{len(components)} issued components across {distinct} distinct record IDs in '
            f'{len(selected)} monthly reports; {len(progress)} structural permits verified for Permit Progress.',
            status='stale' if (today - end).days > 60 else 'ok', latest_issued_date=latest,
            report_period_end=end.isoformat(), progress=list(progress.values()), progress_complete=True,
            progress_source_name=self.source_name, progress_coverage_end=covered.isoformat(),
        )

    def parse_report(self, data, period, today, url):
        import pdfplumber

        if not data.startswith(b'%PDF-'):
            raise ValueError('Bingham County issued-permit report did not return a PDF')
        progress, components = {}, {}
        with pdfplumber.open(BytesIO(data)) as pdf:
            if not 1 <= len(pdf.pages) <= 25:
                raise ValueError('Bingham County issued-permit report page count is outside the supported range')
            for page_number, page in enumerate(pdf.pages, 1):
                tables = page.extract_tables()
                if len(tables) != 1 or not tables[0]:
                    raise ValueError('Bingham County report did not contain an identifiable permit table')
                header, *rows = tables[0]
                if tuple(' '.join((cell or '').split()) for cell in header) != FIELDS:
                    raise ValueError('Unrecognized Bingham County issued-permit columns')
                if not rows or any(len(row) != len(FIELDS) for row in rows):
                    raise ValueError('Bingham County permit rows do not match the recognized columns')
                if Counter(PERMIT_ID.findall(page.extract_text() or '')) != Counter((row[0] or '').strip() for row in rows):
                    raise ValueError('Bingham County component identities do not reconcile with report text')
                for row in rows:
                    number, title, kind, issued_date, _, address, _ = (' '.join((cell or '').split()) for cell in row)
                    component = number, title
                    if not PERMIT_ID.fullmatch(number) or not title or kind != 'Permit/License' or component in components:
                        raise ValueError('Invalid or duplicate Bingham County issued component')
                    issued = report_date(issued_date, period, today)
                    components[component] = issued
                    if STRUCTURAL_TITLES.get(number.split('-', 1)[0]) != title:
                        continue
                    if number in progress or not address:
                        raise ValueError('Incomplete or conflicting Bingham County structural permit')
                    permit = Permit('ID', self.name, number, issued.isoformat(), title, address,
                                    self.source_name, f'{url}#page={page_number}', status='Issued')
                    progress[number] = issued_progress(permit)
        return progress, components
