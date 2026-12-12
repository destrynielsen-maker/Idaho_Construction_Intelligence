"""Site-specific preliminary plat and rezoning listings from Bonneville County."""

from datetime import date, datetime, timedelta
from hashlib import sha256
from html import unescape
import json
import re
from urllib.parse import quote

from .base import CollectorResult
from .monthly_reports import _get


ISSUER = 'Bonneville County'
SOURCE = 'Bonneville County Planning and Zoning hearing listings'
LANDING = 'https://www.bonnevillecountyidaho.gov/public-hearings'
EXPERIENCE = '9934db3a91a440769439fd1053046d4a'
API = f'https://www.arcgis.com/sharing/rest/content/items/{EXPERIENCE}/data?f=json'
VIEW_ROOT = f'https://experience.arcgis.com/experience/{EXPERIENCE}/?views='
AGENDA_URL = re.escape(VIEW_ROOT) + r'(?:[A-Za-z0-9_.~-]|%[0-9A-F]{2})+'
AGENDA = re.compile(r'([A-Za-z]+ \d{1,2} 20\d{2}) Agenda')
CASE = re.compile(r'(PLT\d{2}-\d+|RZN\d{2}-\d+)(?=[: ])')


def _views(document):
    if not isinstance(document, dict) or not all(isinstance(document.get(key), dict)
            for key in ('views', 'sections', 'layouts', 'widgets')):
        raise ValueError('Bonneville County public hearing configuration is unavailable')
    views = document['views']
    sections = [
        nodes['views'] for nodes in document['sections'].values()
        if any(AGENDA.fullmatch(views[key]['label']) for key in nodes['views'])
    ]
    if len(sections) != 1 or not 1 <= len(sections[0]) <= 80:
        raise ValueError('No single recognizable Bonneville County agenda section')
    return [views[key] for key in sections[0]]


def _case_text(document, view, number):
    layout = document['layouts'][view['layout']['LARGE']]
    for widget in layout['content'].values():
        item = document['widgets'].get(widget.get('widgetId'), {})
        if widget.get('isPending') or item.get('uri') != 'widgets/common/text/':
            continue
        html = unescape(item.get('config', {}).get('text', ''))
        text = ' '.join(re.sub(r'<[^>]+>', ' ', html).split()).lstrip('\ufeff')
        if text.startswith(number + ':'):
            return text.removeprefix(number + ':').strip()
    raise ValueError('Bonneville case tab lacks matching official case details')


def _case_title(text, number):
    heading = text.split('General Location:', 1)[0].strip()
    if number.startswith('RZN'):
        rezone = re.search(r'\bRezone from .+ to .+', heading, re.I)
        if rezone is None:
            raise ValueError('Bonneville rezoning description lacks the requested from and to zones')
        return rezone.group(), True
    heading = re.sub(r'^NOTICE\s*[-–—]\s*', '', heading, flags=re.I)
    plat = re.fullmatch(r'(.+?)\s*[-–—]?\s+Preliminary Plat(?: Page (\d+) of \d+)?', heading, re.I)
    if plat is None:
        raise ValueError('Bonneville plat description lacks an explicit preliminary plat scope')
    return f'{plat[1]} preliminary plat', plat[2] in (None, '1') and not text.upper().startswith('NOTICE')


def parse_hearing_tabs(document, today):
    days, cases = set(), {}
    meeting = None
    for view in _views(document):
        label = view['label']
        if agenda := AGENDA.fullmatch(label):
            meeting = datetime.strptime(agenda[1], '%B %d %Y').date()
            if meeting <= today:
                days.add(meeting)
            continue
        match = CASE.match(label)
        if match is None or meeting is None or meeting > today:
            continue
        number = match[1]
        text = _case_text(document, view, number)
        title, primary = _case_title(text, number)
        url = VIEW_ROOT + quote(label.replace(' ', '-'), safe='')
        if re.fullmatch(AGENDA_URL, url) is None:
            raise ValueError('Bonneville agenda link cannot be represented as public evidence')
        digest = sha256(text.encode()).hexdigest()
        observation = {'meeting_date': meeting.isoformat(), 'source_url': url, 'content_sha256': digest}
        daily = cases.setdefault(number, {})
        if meeting in daily:
            old_title, old_primary, _ = daily[meeting]
            if title.casefold() != old_title.casefold():
                raise ValueError('Bonneville case has competing titles for one agenda date')
            if old_primary or not primary:
                continue
        daily[meeting] = title, primary, observation
    if not days:
        raise ValueError('Bonneville County lists no verified dated agenda tabs through today')
    return sorted(days), cases


class BonnevillePlanningCollector:
    name = ISSUER
    landing_url = LANDING
    progress_only = True
    progress_kind = 'planning'

    def collect(self, today=None):
        today = today or date.today()
        days, cases = parse_hearing_tabs(json.loads(_get(API, limit=1_200_000)), today)
        rows = []
        for number, dates in sorted(cases.items()):
            latest = max(dates)
            title, _, evidence = dates[latest]
            rows.append({
                'state': 'ID', 'issuer': ISSUER, 'permit_id': number, 'record_kind': 'planning',
                'stage': 'planning', 'project_name': title[:240], 'source_url': evidence['source_url'],
                'source_status': f'Listed on a Bonneville County Planning and Zoning agenda for {latest}',
                'source_evidence': {'planning_agendas': [dates[day][2] for day in sorted(dates)]},
            })
        latest_case = max((day for dates in cases.values() for day in dates), default=None)
        note = (f'Reviewed {len(days)} current public agenda tabs from {days[0]} through {days[-1]}. '
                f'The tabs list {len(rows)} explicit preliminary plat and rezone case IDs. The public app rotates its visible notices. '
                'Dates identify scheduled agendas. Decisions, building issuance and future meetings are outside this scope.')
        return CollectorResult(
            ISSUER, LANDING, [], note, 'stale' if today - days[-1] > timedelta(days=45) else 'ok',
            progress=rows, progress_complete=True, progress_source_name=SOURCE,
            progress_coverage_start=days[0].isoformat(), progress_coverage_end=days[-1].isoformat(),
            progress_latest_record_date=latest_case.isoformat() if latest_case else None,
        )
