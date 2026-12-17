"""Issued residential permits from the City of Twin Falls' monthly archive."""

from calendar import monthrange
from datetime import datetime, timedelta
from hashlib import sha256
import re
from urllib.parse import urlsplit

from .city_issued_roles import (
    TWIN_FALLS_DETACHED as DETACHED, TWIN_FALLS_DUPLEX as DUPLEX, TWIN_FALLS_MONTHLY,
    TWIN_FALLS_TOWNHOUSE as TOWNHOUSE, city_issued_record, reported_company,
)
from .monthly_reports import MonthlyReportCollector, month_from_label, pdf_layout, report_date, valuation


DATE = r'\d{1,2}/\d{1,2}/20\d{2}'
ENTRY = re.compile(r'^[ \t]*(?:Permit\s*#:|Total # of Permits:)[^\r\n]*', re.M)
# The real PDF layout can concatenate a value with the next field label.
HEADER = re.compile(rf'Permit\s*#:\s*(\d{{2}}-\d{{4,6}})\s+(.+?)\s*Application Date:\s*({DATE})\s*Issued Date:\s*({DATE})')
PERIOD = re.compile(rf'^[ \t]*({DATE}) to ({DATE})[ \t]*$', re.M)
SUBTOTAL = re.compile(r'Total # of Permits:\s*(\d+)')
SITE_VALUE = re.compile(r'^[ \t]*Permit Address:[ \t]*(.+?)[ \t]*Valuation:[ \t]*\$([\d,]+\.\d{2})[ \t]*Fees Paid:', re.M)
DESCRIPTION = re.compile(r'Description of Work:[ \t]*([^\r\n]+)')
CONTRACTOR = re.compile(r'Contractor:[ \t]*([^\r\n]*)')
DWELLING = re.compile(r'^(?:new\s+)?single[ -]+(?:family[ -]+(?:dwelling|house|residence)|house)\b', re.I)
EXCLUDED = re.compile(r'\b(?:remodel|addition|repair|replace|alteration|mobile home|manufactured home|ADU|accessory|foundation only)\b', re.I)
NO_CONTRACTOR = {'owner/builder', 'owner-builder', 'tbd', 'unknown', 'none', 'n/a'}
FOURPLEX = re.compile(r'new (?:4[ -]?plex|fourplex)', re.I)
DUPLEX_WORK = re.compile(r'(?:[A-Za-z][A-Za-z0-9 &.-]*[ -])?duplex(?:[ -]phase \d+)?', re.I)
TOWNHOME_WORK = re.compile(r'([A-Za-z][A-Za-z0-9 &.-]*) \((?:[3-9]|\d{2,}) townhomes\)', re.I)
NON_BUILDING = re.compile(r'\b(?:parent|master|child|revision|addition|repair|conversion|demolition|'
                          r'demo|foundation|shell|alteration|permit update|garage|site work|renovation|'
                          r'trade|electrical|mechanical|plumbing|roof|existing|remodel|reissue|grading)\b', re.I)


def _residential_scope(kind, work, block, description):
    if EXCLUDED.search(work):
        return None
    if kind == DETACHED:
        return ('New single-family building', None, None) if DWELLING.search(work) else None
    # The right column can continue below the work text, including a standalone Parent marker.
    column = description.start() - block.rfind('\n', 0, description.start()) - 1
    if (NON_BUILDING.search(work) or re.search(r'\bParent\b', block, re.I) or
            any(line[column:].strip() for line in block[description.end():].splitlines()[1:]
                if not re.fullmatch(r'\s*Page \d+ of \d+\s*', line))):
        return None
    if kind == 'Multi-Family' and FOURPLEX.fullmatch(work):
        return 'New fourplex', 4, work
    if kind == DUPLEX and DUPLEX_WORK.fullmatch(work):
        return 'New duplex', 2, work
    if kind == TOWNHOUSE and (project := TOWNHOME_WORK.fullmatch(work)):
        # The same project-wide total is printed on every separately addressed permit.
        return 'New townhome', None, project[1]
    return None


def _source_date(value):
    return datetime.strptime(value, '%m/%d/%Y').date()


def _contractor(block, description_offset):
    match = CONTRACTOR.search(block, 0, description_offset)
    if not match:
        return None
    text = match[1]
    # The right column can continue below the printed Contractor label.
    column = match.start() - block.rfind('\n', 0, match.start()) - 1
    for line in block[match.end():description_offset].splitlines()[1:]:
        text += ' ' + line[column:]
    normalized = ' '.join(text.split())
    return normalized if normalized and normalized.casefold() not in NO_CONTRACTOR else None


class TwinFallsCityPermitCollector(MonthlyReportCollector):
    name = 'Twin Falls'
    county = 'Twin Falls'
    source_name = 'City of Twin Falls monthly issued building permit report'
    landing_url = 'https://www.tfid.org/Archive/48'
    scope = 'detached dwellings, explicit fourplexes, duplexes and individually addressed townhomes'
    crawl_delay = 10

    def report_month(self, label, url):
        document = urlsplit(url)
        if (document.scheme != 'https' or document.netloc != 'www.tfid.org' or document.query
                or document.fragment or not re.fullmatch(r'/Archive/ViewFile/Item/\d+', document.path)):
            return None
        label = label.removeprefix('Most Recent Item ')
        if match := re.fullmatch(r'(20\d{2}) ([A-Za-z]+)', label):
            label = f'{match[2]} {match[1]}'
        return month_from_label(label)

    def collect(self, today=None):
        result = super().collect(today)
        result.progress = [city_issued_record(permit) for permit in result.permits]
        result.progress_complete = True
        result.progress_source_name = TWIN_FALLS_MONTHLY
        return result

    def parse_report(self, data, period, today, url):
        end = period + timedelta(days=monthrange(period.year, period.month)[1])
        pages = list(pdf_layout(data))
        permits, observed = [], {}
        category, remaining_count = None, 0
        for page_number, page in enumerate(pages, 1):
            bounds = PERIOD.findall(page)
            if (not re.search(r'^[ \t]*Permit List[ \t]*$', page, re.M)
                    or len(bounds) != 1 or tuple(map(_source_date, bounds[0])) != (period, end)
                    or not re.search(rf'^[ \t]*Page {page_number} of {len(pages)}[ \t]*$', page, re.M)):
                raise ValueError('Unexpected Twin Falls city report identity, period or page sequence')
            entries = list(ENTRY.finditer(page))
            for index, entry in enumerate(entries):
                label = entry[0].strip()
                if subtotal := SUBTOTAL.fullmatch(label):
                    if remaining_count == 0 or int(subtotal[1]) != remaining_count:
                        raise ValueError('Twin Falls city report section count does not reconcile')
                    category, remaining_count = None, 0
                    continue
                record = HEADER.fullmatch(label)
                if not record:
                    raise ValueError('Unrecognized Twin Falls city permit header')
                number, kind, applied_date, issued_date = record.groups()
                issued = report_date(issued_date, period, today)
                applied = _source_date(applied_date)
                if number in observed or applied > issued:
                    raise ValueError('Duplicate Twin Falls city permit or inconsistent application date')
                if category is not None and kind != category:
                    raise ValueError('Twin Falls city report section is missing its subtotal')
                category = kind
                remaining_count += 1
                observed[number] = issued
                if kind not in (DETACHED, 'Multi-Family', DUPLEX, TOWNHOUSE):
                    continue
                following = entries[index + 1].start() if index + 1 < len(entries) else len(page)
                block = page[entry.end():following]
                description_field = DESCRIPTION.search(block)
                if not description_field:
                    raise ValueError('Residential permit is missing its work description')
                description = ' '.join(description_field[1].split())
                scope = _residential_scope(kind, description, block, description_field)
                if not scope:
                    continue
                permit_type, units, project = scope
                site_value = SITE_VALUE.search(block)
                if not site_value:
                    raise ValueError('Residential permit is missing its site address or reported valuation')
                address = ' '.join(site_value[1].split())
                if kind != DETACHED and not re.fullmatch(r'\d+[A-Za-z]? .*[A-Za-z].*', address):
                    raise ValueError('Residential permit lacks a numbered jobsite')
                if kind == DUPLEX and not re.match(r'\d+ & \d+ ', address):
                    continue
                if kind == TOWNHOUSE and not re.search(r' #[1-9]\d*$', address):
                    continue
                contractor = _contractor(block, description_field.start())
                if kind != DETACHED and not reported_company(contractor):
                    contractor = None
                raw = {'application_date': applied.isoformat(), 'work_description': description}
                if contractor:
                    raw['contractor_role'] = 'City-reported contractor'
                permits.append(self.make_permit(number, issued, permit_type, address,
                    f'{url}#page={page_number}', kind, city=self.name, contractor=contractor,
                    project_name=project, units=units, valuation=valuation(site_value[2]), raw=raw))

        if remaining_count or not observed:
            raise ValueError('Twin Falls city report is incomplete or has no observed permits')
        digest = sha256(data).hexdigest()
        for permit in permits:
            permit.raw['source_pdf_sha256'] = digest
        return permits, observed
