"""City of McCall case listings from official CivicPlus planning agendas."""

from datetime import date, datetime, timedelta
from hashlib import sha256
from html.parser import HTMLParser
from io import BytesIO
import re
from urllib.parse import urljoin

import pdfplumber

from .base import CollectorResult
from .monthly_reports import _get


ISSUER = 'McCall'
SOURCE = 'City of McCall Planning and Zoning Commission agendas'
ORIGIN = 'https://www.mccall.id.us'
LANDING = f'{ORIGIN}/AgendaCenter/Planning-Zoning-Commission-3/'
AGENDA_LINK = re.compile(r'/AgendaCenter/ViewFile/Agenda/_(\d{8})-(\d+)\?html=true')
ITEM_LINK = re.compile(r'/AgendaCenter/ViewFile/Item/\d+\?fileID=\d+')
AGENDA_FILE = re.compile(r'\bagenda\b.*\.pdf$', re.I)
AGENDA_DAY = re.compile(r'^([A-Z][a-z]+ \d{1,2})(?:st|nd|rd|th)?,\s*(20\d{2}) Agenda$', re.M)
END = re.compile(r'^\d{1,2}\.\s+ADJOURNMENT\b', re.M)
SECTION = re.compile(r'^\d{1,2}\.\s+([A-Z][A-Z &]+)$')
DOCKET_SECTIONS = {
    'CONSENT AGENDA': 'consent',
    'PRELIMINARY DEVELOPMENT PLAN REVIEW MEETINGS': 'pre-application review',
    'NEW BUSINESS': 'new business',
    'OLD BUSINESS': 'old business',
    'SPECIAL BUSINESS': 'special business',
}
CASE = r'(?:[A-Z]{2,7}|PRE-APPLICATION)-\d{2}-\d{2,4}\b'
DOCKET = re.compile(rf'^({CASE}(?:\s*(?:,|&)\s*{CASE})*)\s+(.+)', re.I)
CITY_SITE = re.compile(r'\bCity of McCall,\s*Valley County,\s*Idaho\b', re.I)
DAYS = 120
MAX_MEETINGS = 16
FRESHNESS_DAYS = 45


class _Links(HTMLParser):
    def __init__(self, content):
        super().__init__()
        self.anchors = []
        self.href = None
        self.label = []
        self.feed(content.decode('utf-8-sig'))

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.href = dict(attrs).get('href')
            self.label = []

    def handle_data(self, text):
        if self.href is not None:
            self.label.append(text)

    def handle_endtag(self, tag):
        if tag == 'a' and self.href is not None:
            self.anchors.append((self.href, ' '.join(''.join(self.label).split())))
            self.href = None


def _meeting_pages(content, today):
    agendas = {}
    for href, _ in _Links(content).anchors:
        match = AGENDA_LINK.fullmatch(href)
        if not match:
            continue
        meeting = datetime.strptime(match[1], '%m%d%Y').date()
        if today - timedelta(days=DAYS - 1) <= meeting <= today:
            agendas[href] = meeting
    if not 0 < len(agendas) <= MAX_MEETINGS:
        raise ValueError('McCall agenda index is empty, unavailable or outside supported meeting counts')
    return sorted((day, urljoin(ORIGIN, href)) for href, day in agendas.items())


def _pdf_url(detail):
    files = {href for href, label in _Links(detail).anchors
             if ITEM_LINK.fullmatch(href) and AGENDA_FILE.search(label) and 'packet' not in label.casefold()}
    if len(files) != 1:
        raise ValueError('McCall meeting detail did not identify one agenda PDF')
    return urljoin(ORIGIN, files.pop())


def _docket(pages):
    section = None
    item = None
    for page_number, page in enumerate(pages, 1):
        for line in page.splitlines():
            line = line.strip()
            if not line or line.startswith('City of McCall Planning and Zoning Commission ') or AGENDA_DAY.fullmatch(line):
                continue
            boundary = SECTION.fullmatch(line)
            case = DOCKET.match(line) if section else None
            if boundary or case:
                if item is not None:
                    yield item
                if boundary:
                    section = DOCKET_SECTIONS.get(boundary[1])
                    item = None
                else:
                    codes = re.findall(CASE, case[1], re.I)
                    title = re.sub(r'\s*\(ACTION ITEM\).*$', '', case[2], flags=re.I).strip(' –—-')
                    item = (section, page_number, codes, title, [])
            elif item is not None:
                item[4].append(line)
    if item is not None:
        yield item


def _case_rows(pages, day, url, digest):
    if not pages or any(not page.strip() for page in pages):
        raise ValueError('McCall agenda has an unreadable PDF page')
    header = pages[0]
    match = AGENDA_DAY.search(header)
    if ('City of McCall Planning and Zoning Commission' not in header or not match
            or datetime.strptime(f'{match[1]}, {match[2]}', '%B %d, %Y').date() != day):
        raise ValueError('McCall agenda date or publishing authority differs from its official index')
    if not any(END.search(page) for page in pages):
        raise ValueError('McCall agenda is missing its ending')
    verified, withheld = [], set()
    for section, page_number, codes, title, body in _docket(pages):
        if not CITY_SITE.search(' '.join(body)):
            withheld.update(code.upper() for code in codes)
            continue
        observation = {'meeting_date': day.isoformat(), 'source_url': f'{url}#page={page_number}',
                       'pdf_sha256': digest}
        verified.extend((code.upper(), title, section, observation) for code in codes)
    return verified, withheld


def _agenda(meeting, detail_url):
    url = _pdf_url(_get(detail_url, limit=1_000_000))
    body = _get(url, limit=2_000_000)
    if not body.startswith(b'%PDF-'):
        raise ValueError('McCall agenda is not an official PDF')
    with pdfplumber.open(BytesIO(body)) as document:
        if not 0 < len(document.pages) <= 12:
            raise ValueError('McCall agenda exceeds the supported page count')
        pages = [page.extract_text() or '' for page in document.pages]
    return _case_rows(pages, meeting, url, sha256(body).hexdigest())


class McCallPlanningCollector:
    name = ISSUER
    progress_only = True
    progress_kind = 'planning'
    landing_url = LANDING

    def collect(self, today=None):
        today = today or date.today()
        meetings = _meeting_pages(_get(LANDING, limit=1_000_000), today)
        rows, unresolved = {}, set()
        for day, detail_url in meetings:
            records, withheld = _agenda(day, detail_url)
            unresolved.update(withheld)
            for number, title, section, observation in records:
                evidence = rows.get(number, {}).get('source_evidence', {}).get('planning_agendas', [])
                if observation not in evidence:
                    evidence.append(observation)
                rows[number] = dict(
                    state='ID', issuer=ISSUER, permit_id=number, record_kind='planning', stage='planning',
                    project_name=title[:240], source_status=f'Listed on City {section} agenda for {day}',
                    source_url=observation['source_url'], source_evidence={'planning_agendas': evidence},
                )
        latest = max((item['meeting_date'] for row in rows.values()
                      for item in row['source_evidence']['planning_agendas']), default=None)
        start, end = meetings[0][0], meetings[-1][0]
        note = (f'City planning agenda documents from {start} through {end}; {len(meetings)} agendas, '
                f'{len(rows)} official case IDs with a City of McCall legal description. Area of Impact is '
                'separate. Agenda listings report scheduled items; hearing decisions and issuance are unverified.')
        if unresolved:
            note += f' {len(unresolved)} IDs had agenda items without a conclusive City of McCall legal description.'
        status = 'stale' if today - end > timedelta(days=FRESHNESS_DAYS) else ('degraded' if unresolved else 'ok')
        return CollectorResult(
            ISSUER, LANDING, [], note, status=status,
            progress=list(rows.values()), progress_complete=True, progress_source_name=SOURCE,
            progress_coverage_start=start.isoformat(), progress_coverage_end=end.isoformat(),
            progress_latest_record_date=latest,
        )
