"""Official planning case appearances in Elmore County's current agenda."""

from datetime import date, datetime, timedelta
from hashlib import sha256
from html.parser import HTMLParser
from io import BytesIO
import re
from urllib.parse import urljoin

import pdfplumber

from ..progress import ELMORE_AGENDA_PDF, ELMORE_UPCOMING_DAYS
from .base import CollectorResult
from .monthly_reports import _get


ISSUER = 'Elmore County'
SOURCE = 'Elmore County Planning and Zoning Commission current agenda'
LANDING = 'https://elmorecounty.org/land-use-and-building-department/'
BULLETIN_DAY = re.compile(r'^Planning and Zoning Hearing\s+([A-Za-z]+)\s+(\d{1,2}),\s*(20\d{2})$')
MEETING_DAY = re.compile(r'^Public Meeting,\s+[A-Za-z]+\*?,\s+([A-Za-z]+ \d{1,2}, 20\d{2}),', re.M)
SECTIONS = {'PUBLIC WORKSHOP': 'public workshop', 'PUBLIC HEARING': 'public hearing', 'CONSENT': 'consent'}
HEADING = re.compile(r'^(PUBLIC WORKSHOP|PUBLIC HEARING|CONSENT)\b')
END_SECTION = re.compile(r'^(ITEMS FROM THE PUBLIC|INFORMATIONAL|MEETING ADJOURN)')
NUMBERED_ITEM = re.compile(r'^\d{1,2}[.)]\s+(.+)')
CASE = re.compile(r'\b(CUP|PP|VAR|ZOA)-(20\d{2})-\s*(\d{2,3})\b')


class _AgendaLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paragraph = None
        self.href = None
        self.anchor = []
        self.links = []
        self.bulletins = []

    def handle_starttag(self, tag, attrs):
        if tag == 'p':
            self.paragraph, self.links = [], []
        elif tag == 'a' and self.paragraph is not None:
            self.href, self.anchor = dict(attrs).get('href'), []

    def handle_data(self, data):
        if self.paragraph is not None:
            if self.href is None:
                self.paragraph.append(data)
            else:
                self.anchor.append(data)

    def handle_endtag(self, tag):
        if tag == 'a' and self.href is not None:
            if ''.join(self.anchor).strip().casefold() == 'agenda':
                self.links.append(self.href)
            self.href = None
        elif tag == 'p' and self.paragraph is not None:
            if match := BULLETIN_DAY.fullmatch(' '.join(''.join(self.paragraph).split()).strip('() ')):
                self.bulletins.append((match.groups(), tuple(self.links)))
            self.paragraph = None


def _bulletin(contents):
    parser = _AgendaLinks()
    parser.feed(contents.decode('utf-8'))
    if len(parser.bulletins) != 1 or len(parser.bulletins[0][1]) != 1:
        raise ValueError('The County bulletin does not identify one dated current agenda')
    (month, day, year), (href,) = parser.bulletins[0]
    url = urljoin(LANDING, href)
    if not re.fullmatch(ELMORE_AGENDA_PDF, url):
        raise ValueError('The County bulletin links to an unexpected agenda source')
    fmt = '%b' if len(month) == 3 else '%B'
    return datetime.strptime(f'{month} {day}, {year}', f'{fmt} %d, %Y').date(), url


def _docket_items(pages):
    section, item_page, item = None, None, []
    for page_number, page in enumerate(pages, 1):
        for line in page.splitlines():
            line = line.strip()
            if not line:
                continue
            heading = HEADING.match(line)
            start = NUMBERED_ITEM.match(line) if section else None
            ending = END_SECTION.match(line)
            if heading or start or ending:
                if item:
                    yield section, item_page, ' '.join(item)
                item = []
                if heading or ending:
                    section = SECTIONS[heading[1]] if heading else None
                    continue
                item_page, item = page_number, [start[1]]
            elif item:
                item.append(line)
    if item:
        yield section, item_page, ' '.join(item)


def _case_rows(pages, meeting_date, url, digest):
    if not pages or any(not page.strip() for page in pages):
        raise ValueError('County agenda has a page with no extractable text')
    header = pages[0]
    match = MEETING_DAY.search(header)
    if (not match or 'PLANNING AND ZONING COMMISSION' not in header
            or 'Elmore County Public Services Building' not in header or 'Meeting Agenda' not in header
            or datetime.strptime(match[1], '%B %d, %Y').date() != meeting_date):
        raise ValueError('County agenda authority, document type or date differs from the bulletin')
    if not any(END_SECTION.match(line.strip()) and 'ADJOURN' in line
               for page in pages for line in page.splitlines()):
        raise ValueError('County agenda is missing its ending')
    docket = list(_docket_items(pages))
    if not docket:
        raise ValueError('County agenda has no recognized docket sections with numbered items')
    cases = {}
    for section, page_number, item in docket:
        # Applicant names and continuation dates remain available in the official agenda.
        description = re.split(
            r'\s+for (?!Conditional Use Permit|Preliminary Plat|Zoning Ordinance)(?=[A-Z])|\s+\(To be continued to',
            item, maxsplit=1,
        )[0]
        evidence = {'meeting_date': meeting_date.isoformat(), 'source_url': f'{url}#page={page_number}',
                    'pdf_sha256': digest}
        for parts in dict.fromkeys(CASE.findall(item)):
            number = '-'.join(parts)
            records = cases.setdefault(number, [])
            records.append((section, description[:240].rstrip(' ,.;'), evidence))
    return [
        dict(state='ID', issuer=ISSUER, permit_id=number, record_kind='planning', stage='planning',
             project_name=records[0][1], source_url=records[0][2]['source_url'],
             source_status=f'Listed on County {records[0][0]} agenda for {meeting_date}',
             source_evidence={'planning_agendas': [entry[2] for entry in records]})
        for number, records in sorted(cases.items())
    ]


class ElmoreCountyPlanningCollector:
    name = ISSUER
    progress_only = True
    progress_kind = 'planning'
    landing_url = LANDING

    def collect(self, today=None):
        today = today or date.today()
        meeting_date, url = _bulletin(_get(LANDING, limit=1_000_000))
        if meeting_date > today + timedelta(days=ELMORE_UPCOMING_DAYS):
            raise ValueError('County agenda date is outside the supported upcoming meeting window')
        content = _get(url, limit=2_000_000)
        if not content.startswith(b'%PDF-'):
            raise ValueError('The County bulletin did not return a PDF agenda')
        with pdfplumber.open(BytesIO(content)) as agenda:
            if not 0 < len(agenda.pages) <= 12:
                raise ValueError('The County agenda page count changed')
            pages = [page.extract_text() or '' for page in agenda.pages]
        cases = _case_rows(pages, meeting_date, url, sha256(content).hexdigest())
        note = (f'County bulletin documents one agenda for {meeting_date} with {len(cases)} recognized case IDs. '
                'Coverage is partial. The bulletin replaces prior agendas and does not provide a continuous case '
                'register. Previously observed cases are retained. Agenda dates are meeting schedules.')
        return CollectorResult(
            ISSUER, LANDING, [], note, status='stale' if today - meeting_date > timedelta(days=45) else 'degraded',
            progress=cases, progress_complete=True, progress_source_name=SOURCE,
            progress_latest_record_date=meeting_date.isoformat() if meeting_date <= today else None,
        )
