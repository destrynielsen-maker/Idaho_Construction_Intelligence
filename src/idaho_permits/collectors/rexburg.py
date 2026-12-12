"""Official Rexburg City Council agenda listings for site-specific planning cases."""

from calendar import month_name
from datetime import date, timedelta
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
import re

from .base import CollectorResult
from .monthly_reports import _get


ISSUER = 'Rexburg'
SOURCE = 'City of Rexburg Council planning agenda listings'
LANDING = 'https://www.rexburgid.gov/o/cor/page/city-council-agendas'
MONTHS = {name.lower(): index for index, name in enumerate(month_name) if name}
MONTH_NAMES = '|'.join(MONTHS)
AGENDA_URL = (
    r'https://rexburg\.edurooms\.com/(?:newsletters|engage)/city-of-rexburg/newsletters/'
    rf'city-council-meeting-({MONTH_NAMES})-([1-9]|[12]\d|3[01])'
    r'(?:st|nd|rd|th)?-(20\d{2})(?:-cancell?ed)?'
)
AGENDA_LINK = re.compile(AGENDA_URL + r'(?=["\x27\s<>\\]|$)')
AGENDA_TITLE = re.compile(
    rf'City Council Meeting\s+({MONTH_NAMES})\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+'
    r'(20\d{2})(?:\s*[-–—]\s*(cancell?ed))?',
    re.I,
)
CASE_ID = re.compile(r'(?<![\d-])\d{2}-\d{5}(?![\d-])')
PLANNING_ITEM = re.compile(
    r'\b(?:annexation|annex|plat|rezone|rezoning|conditional use permit|subdivision|PUD)\b', re.I,
)
WINDOW_DAYS = 150
MAX_AGENDAS = 24
FRESHNESS_DAYS = 45


def _clean(text):
    return ' '.join(text.split())


class _Agenda(HTMLParser):
    def __init__(self, content):
        super().__init__()
        self.title = ''
        self.headings = []
        self.items = []
        self._heading = None
        self._heading_text = []
        self._items = []
        self.feed(content.decode('utf-8-sig'))
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag in {'title', 'h1'}:
            self._heading = tag
            self._heading_text = []
        if tag == 'li':
            self._items.append([])

    def handle_data(self, value):
        if self._heading:
            self._heading_text.append(value)
        if self._items:
            self._items[-1].append(value)

    def handle_endtag(self, tag):
        if tag == self._heading:
            text = _clean(' '.join(self._heading_text))
            if tag == 'title' and not self.title:
                self.title = text
            elif tag == 'h1':
                self.headings.append(text)
            self._heading = None
        if tag == 'li' and self._items:
            self.items.append(_clean(' '.join(self._items.pop())))


def _civil(month, day, year):
    return date(int(year), MONTHS[month.lower()], int(day))


def _meetings(content, today):
    days = {}
    for match in AGENDA_LINK.finditer(unescape(content.decode('utf-8-sig'))):
        day = _civil(*match.groups())
        if today - timedelta(days=WINDOW_DAYS - 1) <= day <= today:
            url = match.group()
            if day in days and days[day] != url:
                raise ValueError('Rexburg agenda index gives competing Council editions for the same day')
            days[day] = url
    if not 0 < len(days) <= MAX_AGENDAS:
        raise ValueError('Rexburg Council list is empty or outside its supported agenda count')
    return sorted(days.items())


def _cases(content, meeting, url):
    page = _Agenda(content)
    title = AGENDA_TITLE.fullmatch(page.title)
    if not title or _civil(*title.groups()[:3]) != meeting or 'City of Rexburg' not in page.headings:
        raise ValueError('Rexburg Council agenda date or publisher does not match the official index')
    if title[4]:
        return {}
    end = next((index for index, item in enumerate(page.items)
                if re.fullmatch(r'Adjournment\s*[:.]?', item, re.I)), None)
    if page._items or end is None:
        raise ValueError('Rexburg Council agenda is incomplete or no longer uses supported numbered items')
    docket = page.items[:end + 1]
    digest = sha256('\n'.join((page.title, *docket)).encode()).hexdigest()
    cases = {}
    for item in docket:
        if not PLANNING_ITEM.search(item):
            continue
        ids = set(CASE_ID.findall(item))
        if not ids:
            continue
        project = re.sub(r'^(?:Items for Consideration|Tabled Items|Calendared Bills):\s*', '', item, flags=re.I)
        for case in sorted(ids):
            if case in cases and cases[case][0] != project:
                raise ValueError('Rexburg Council agenda contains competing project text for the same case')
            cases[case] = (project, {
                'meeting_date': meeting.isoformat(), 'source_url': url, 'content_sha256': digest,
            })
    return cases


class RexburgCouncilPlanningCollector:
    name = ISSUER
    landing_url = LANDING
    progress_only = True
    progress_kind = 'planning'

    def collect(self, today=None):
        today = today or date.today()
        meetings = _meetings(_get(LANDING), today)
        records = {}
        for day, url in meetings:
            for case, (project, observation) in _cases(_get(url, limit=1_000_000), day, url).items():
                history = records.get(case, {}).get('source_evidence', {}).get('planning_agendas', [])
                records[case] = {
                    'state': 'ID', 'issuer': ISSUER, 'permit_id': case, 'record_kind': 'planning',
                    'stage': 'planning', 'project_name': project[:240],
                    'source_status': f'Listed on a City of Rexburg Council agenda for {day}',
                    'source_url': url, 'source_evidence': {'planning_agendas': history + [observation]},
                }
        first, last = meetings[0][0], meetings[-1][0]
        latest = max((entry['meeting_date'] for row in records.values()
                      for entry in row['source_evidence']['planning_agendas']), default=None)
        note = (f'{len(meetings)} City Council newsletter agendas from {first} through {last}; '
                f'{len(records)} explicit agenda planning case IDs. Partial planning scope is limited to linked Council agendas. '
                'Listing dates are meeting dates. Madison County cases, decisions and building issuance are outside this source.')
        return CollectorResult(
            ISSUER, LANDING, [], note, 'stale' if today - last > timedelta(days=FRESHNESS_DAYS) else 'ok',
            progress=list(records.values()), progress_complete=True, progress_source_name=SOURCE,
            progress_coverage_start=first.isoformat(), progress_coverage_end=last.isoformat(),
            progress_latest_record_date=latest,
        )
