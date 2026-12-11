"""Planning case appearances in published Valley County Commission agendas."""

from __future__ import annotations

from datetime import date, timedelta
from hashlib import sha256
from html.parser import HTMLParser
from io import BytesIO
import json
import re
from urllib.parse import urlencode, urljoin

import pdfplumber

from .base import CollectorResult
from .monthly_reports import _get


ISSUER = 'Valley County'
SOURCE = 'Valley County Planning and Zoning Commission agendas'
ORIGIN = 'https://www.valleycountyid.gov'
LANDING = f'{ORIGIN}/departments/planningzoning/calendar/75/'
CALENDAR = f'{ORIGIN}/meetings/get_list'
DAYS = 90
MAX_MEETINGS = 16
CASE = re.compile(
    r'^\s*[A-Z0-9]{1,2}[.)]\s+(?P<kind>P\.?U\.?D\.?|CUP|SUB|VAR)\s+'
    r'(?P<year>\d{2})\s*[-–]\s*(?P<sequence>\d{1,3})\b\s+(?P<title>\S.*)', re.IGNORECASE,
)


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        if tag == 'a' and (href := dict(attrs).get('href')):
            self.urls.append(urljoin(ORIGIN, href))


def _agenda_url(event):
    links = _Links()
    for fragment in event['agenda_links']:
        links.feed(fragment)
    expected = re.compile(rf'{re.escape(ORIGIN)}/meetingfiles/{event["id"]}/agendas/[\da-f]+\.pdf')
    if len(links.urls) != 1 or not expected.fullmatch(links.urls[0]):
        raise ValueError('Valley County calendar supplied an unexpected agenda link')
    return links.urls[0]


def _meetings(start, end):
    params = urlencode({'selected_calendar_ids': '75', 'start_date': start.strftime('%m/%d/%Y'),
                        'end_date': end.strftime('%m/%d/%Y'), 'search': '', 'current_webpage': 'calendar'})
    data = json.loads(_get(f'{CALENDAR}?{params}', limit=2_000_000))
    if not isinstance(data, list) or len(data) > MAX_MEETINGS:
        raise ValueError('Valley County calendar returned a truncated or unexpected meeting list')
    ids = set()
    for event in data:
        event_id = event['id']
        meeting_date = date.fromisoformat(event['start_date_short'])
        if (type(event_id) is not int or event_id in ids or not start <= meeting_date <= end
                or not re.search(r'\bPZ Commission|Planning and Zoning', event['title'], re.I)
                or not isinstance(event['agenda_links'], list)):
            raise ValueError('Valley County calendar returned duplicate, out-of-window or unrelated meetings')
        ids.add(event_id)
    return data


def _case_rows(pages, meeting_date, url, digest):
    header = ' '.join(pages[0].split()) if pages else ''
    expected_day = f'{meeting_date:%B} {meeting_date.day}, {meeting_date.year}'
    if ('Valley County Planning and Zoning Commission' not in header or 'A G E N D A' not in header
            or expected_day not in header):
        raise ValueError('Valley County agenda authority, date or document type did not match the calendar')
    cases = []
    for page_index, page in enumerate(pages, 1):
        for line in page.splitlines():
            match = CASE.match(line)
            if not match:
                continue
            kind = match['kind'].replace('.', '').upper()
            sequence = int(match['sequence'])
            # The agenda uses two digits for legacy cases and three for current cases.
            # The County's attached notices sometimes shorten or pad the same number.
            width = 3 if 25 <= int(match['year']) <= meeting_date.year % 100 else 2
            number = f'{kind} {match["year"]}-{sequence:0{width}d}'
            name = re.split(r'\s+[–—-]\s+|:', match['title'], maxsplit=1)[0].strip()
            if name:
                observation = {'meeting_date': meeting_date.isoformat(), 'source_url': f'{url}#page={page_index}',
                               'pdf_sha256': digest}
                cases.append((number, name, observation))
    return cases


def _agenda(event):
    url = _agenda_url(event)
    content = _get(url, limit=2_000_000)
    if not content.startswith(b'%PDF-'):
        raise ValueError('Valley County published agenda is not a PDF')
    with pdfplumber.open(BytesIO(content)) as report:
        if not 0 < len(report.pages) <= 12:
            raise ValueError('Valley County agenda page count changed')
        pages = [page.extract_text() or '' for page in report.pages]
    return _case_rows(pages, date.fromisoformat(event['start_date_short']), url, sha256(content).hexdigest())


class ValleyCountyPlanningCollector:
    name = ISSUER
    progress_only = True
    progress_kind = 'planning'
    landing_url = LANDING

    def collect(self, today=None):
        today = today or date.today()
        start = today - timedelta(days=DAYS - 1)
        meetings = _meetings(start, today)
        missing = 0
        cases = {}
        for event in sorted(meetings, key=lambda item: (item['start_date_short'], item['id'])):
            if 'cancel' in event['title'].lower():
                continue
            if not event['agenda_links']:
                missing += 1
                continue
            for number, name, observation in _agenda(event):
                documents = cases.get(number, {}).get('source_evidence', {}).get('planning_agendas', [])
                if observation not in documents:
                    documents.append(observation)
                cases[number] = dict(
                    state='ID', issuer=ISSUER, permit_id=number, record_kind='planning', stage='planning',
                    project_name=name, source_url=observation['source_url'],
                    source_status=f'Listed on County agenda for {observation["meeting_date"]}',
                    source_evidence={'planning_agendas': documents},
                )
        latest = max((document['meeting_date'] for row in cases.values()
                      for document in row['source_evidence']['planning_agendas']), default=None)
        note = (f'County planning calendar searched {start} through {today}; {len(meetings)} meetings listed and '
                f'{len(cases)} planning case IDs verified in published agendas. Agenda listings are planning observations. '
                'Hearing outcomes, application dates and building issuance are outside this source.')
        if missing:
            note += f' {missing} listed meetings lack published agenda documents.'
        return CollectorResult(
            ISSUER, LANDING, [], note, status='degraded' if missing else 'ok', progress=list(cases.values()),
            progress_complete=not missing, progress_source_name=SOURCE,
            progress_coverage_start=start.isoformat(), progress_coverage_end=today.isoformat(),
            progress_latest_record_date=latest,
        )
