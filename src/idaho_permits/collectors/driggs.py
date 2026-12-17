"""Read the City's published active land-use case index and selected status updates."""

from datetime import date, datetime
from html.parser import HTMLParser
import re
from urllib.parse import urljoin, urlsplit

from .base import CollectorResult
from .monthly_reports import _get


ISSUER = 'Driggs'
INDEX = 'https://driggsidaho.org/projects/'
SOURCE = 'City of Driggs planning and zoning projects'
GROUPS = {
    'Annexations', 'Appeals', 'Conditional Use Permits', 'Design Review',
    'Site Development Permits', 'Subdivisions', 'Zone Changes',
}
CASE = re.compile(r'^([A-Z]{2,3}\d{2}-\d+(?:-[A-Z])?)\s+(.+)$')
STATUS_CASES = {'AX25-1'}
CASE_SLUGS = {'SUB22-1': 'sub221'}
EXTERNAL_JOBSITE = re.compile(r'\b(?:AOI|Teton County)\b', re.I)
EVENT_DATE = re.compile(r'(?:held a public hearing|approved the written Statement of Decision) on '
                        r'([A-Za-z]+ \d{1,2}, 20\d{2})', re.I)


class _Blocks(HTMLParser):
    """Extract visible headings and paragraph lines with their published links."""

    def __init__(self):
        super().__init__()
        self.blocks = []
        self.tag = None
        self.parts = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        if self.tag is None and tag in {'h2', 'h4', 'h5', 'p'}:
            self.tag = tag
        if self.tag == 'p' and tag == 'a':
            self.links.append(dict(attrs).get('href', ''))
        if self.tag == 'p' and tag == 'br':
            self._line()

    def handle_data(self, data):
        if self.tag is not None:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == self.tag:
            self._line()
            self.tag = None

    def _line(self):
        if text := ' '.join(' '.join(self.parts).split()):
            self.blocks.append((self.tag, text, self.links))
        self.parts, self.links = [], []


def _blocks(html):
    page = _Blocks()
    page.feed(html)
    return page.blocks


def read_cases(html):
    active = False
    group = None
    groups_seen = set()
    cases = {}
    for tag, text, links in _blocks(html):
        if tag == 'h4' and active:
            break
        if tag == 'h5' and text == 'Quasi-Judicial Projects':
            active = True
        elif tag == 'h5' and active:
            group = text if text in GROUPS else None
            if group:
                groups_seen.add(group)
        elif group and tag == 'p' and (match := CASE.fullmatch(text)):
            number, title = match.groups()
            if group != 'Annexations' and EXTERNAL_JOBSITE.search(title):
                continue
            if len(links) != 1:
                raise ValueError(f'Driggs case {number} lacks one official case link')
            url = urlsplit(urljoin(INDEX, links[0]))
            slug = CASE_SLUGS.get(number, number.lower())
            if (url.scheme != 'https' or url.netloc != 'driggsidaho.org' or url.query or url.fragment
                    or number in cases):
                raise ValueError(f'Driggs case {number} has a conflicting official identity')
            path = url.path.rstrip('/')
            if path == f'/projects/{slug}':
                evidence = INDEX + slug + '/'
            elif (number == 'AX26-2' and group == 'Annexations' and title == 'Tributary Master Plan - Phase XV'
                  and path == '/projects/sub26-2'):
                # The City lists the annexation separately but links both cases to the subdivision.
                # Only the index identifies the annexation by its own case number.
                evidence = INDEX
            else:
                raise ValueError(f'Driggs case {number} has a conflicting official identity')
            cases[number] = (title, group, evidence)
    if 'AX26-2' in cases and cases['AX26-2'][2] == INDEX:
        if cases.get('SUB26-2') != ('Tributary - North Highland Ph XV', 'Subdivisions', INDEX + 'sub26-2/'):
            raise ValueError('Driggs case AX26-2 lacks the matching Tributary subdivision listing')
    if groups_seen != GROUPS or not cases:
        raise ValueError('Driggs official project index is missing planning case groups')
    return cases


def read_status(html, number, today):
    blocks = _blocks(html)
    if not any(tag == 'h2' and text.startswith(number + ' ') for tag, text, _ in blocks):
        raise ValueError(f'Driggs case detail has unexpected identity for {number}')
    statuses = [text.split('Current Status', 1)[1].lstrip(' :')
                for tag, text, _ in blocks if tag == 'p' and 'Current Status' in text]
    if len(statuses) != 1 or not statuses[0]:
        raise ValueError(f'Driggs case {number} has no single published current status')
    status = statuses[0]
    day = None
    if match := EVENT_DATE.search(status):
        day = datetime.strptime(match[1], '%B %d, %Y').date()
        if day > today:
            raise ValueError(f'Driggs case {number} reported an action dated in the future')
    if len(status) > 240:
        status = re.split(r'(?<=[.!?])\s+', status, maxsplit=1)[0]
    if len(status) > 240:
        raise ValueError(f'Driggs case {number} has no short status sentence for Permit Progress')
    return status, day


class DriggsPlanningCollector:
    name = ISSUER
    landing_url = INDEX
    progress_only = True
    progress_kind = 'planning'

    def collect(self, today=None):
        today = today or date.today()
        cases = read_cases(_get(INDEX, limit=800_000).decode('utf-8-sig'))
        rows, recorded_dates = [], []
        for number, (title, group, url) in sorted(cases.items()):
            status = f'Listed in the City planning projects index under {group}.'
            if number in STATUS_CASES:
                status, day = read_status(_get(url, limit=800_000).decode('utf-8-sig'), number, today)
                if day:
                    recorded_dates.append(day)
            rows.append(dict(state='ID', issuer=ISSUER, permit_id=number, record_kind='planning',
                             stage='planning', project_name=title, source_status=status, source_url=url))
        latest = max(recorded_dates).isoformat() if recorded_dates else None
        note = (f'{len(rows)} listed City planning case IDs across the supported land-use groups. '
                'Select cases also show the published current status. The index provides no complete '
                'event-date window. City annexation applications may cover land outside city limits.')
        return CollectorResult(ISSUER, INDEX, [], note, progress=rows, progress_complete=True,
                               progress_source_name=SOURCE, progress_latest_record_date=latest)
