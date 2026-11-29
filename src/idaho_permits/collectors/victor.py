"""Read the City of Victor's public land-use and subdivision case statuses."""

from datetime import date
from html.parser import HTMLParser
import re

from .base import CollectorResult
from .monthly_reports import _get


INDEX = 'https://victoridaho.gov/departments/planning-building/pending-applications-projects'
SOURCE_NAME = 'City of Victor land-use and subdivision application tracker'
HEADING = re.compile(r'(20\d{2}) (Land Use|Subdivision) Applications')
PREFIXES = {'Land Use': 'LU', 'Subdivision': 'SD'}
IDENTITY = re.compile(r'^((?:LU|SD)20\d{2}-\d{1,3})((?:\s*&\s*(?:(?:LU|SD)20\d{2}-)?\d{1,3}\b)*)\b')
STATUS = re.compile(r'(?:[-–—]\s*)?(Withdraw/Denied|Approved|Pending|Withdrawn|Denied)')


def _clean(parts):
    return ' '.join(' '.join(parts).split())


class _Sections(HTMLParser):
    """Associate the semantic headings with their accordion panels."""

    def __init__(self):
        super().__init__()
        self.controls = {}
        self.panels = {}
        self.button = None
        self.heading = None
        self.panel = None
        self.paragraph = None
        self.links = 0
        self.inside_link = False
        self.div_depth = 0

    def handle_starttag(self, tag, attrs):
        if self.panel is not None:
            if tag == 'div':
                self.div_depth += 1
            elif tag == 'p':
                self.paragraph = ([], [], [])
                self.links = 0
                self.inside_link = False
            elif tag == 'a' and self.paragraph is not None:
                self.links += 1
                self.inside_link = True
            return
        if tag == 'h4' and self.button:
            self.heading = []
        if tag == 'button':
            self.button = dict(attrs).get('aria-controls')
        if tag == 'div' and (panel := dict(attrs).get('id')) in self.controls.values():
            if panel in self.panels:
                raise ValueError('Victor tracker repeats a case panel')
            self.panel, self.div_depth = panel, 1
            self.panels[panel] = []

    def handle_data(self, data):
        if self.heading is not None:
            self.heading.append(data)
        if self.paragraph is not None:
            row, title, status = self.paragraph
            row.append(data)
            if self.links == 1:
                (title if self.inside_link else status).append(data)

    def handle_endtag(self, tag):
        if self.panel is not None:
            if tag == 'a':
                self.inside_link = False
            if tag == 'p' and self.paragraph is not None:
                self.panels[self.panel].append((*map(_clean, self.paragraph), self.links))
                self.paragraph = None
            if tag == 'div':
                self.div_depth -= 1
                if not self.div_depth:
                    self.panel = None
            return
        if tag == 'h4' and self.heading is not None:
            title = _clean(self.heading)
            self.heading = None
            if match := HEADING.fullmatch(title):
                group = int(match[1]), match[2]
                if group in self.controls or self.button in self.controls.values():
                    raise ValueError('Victor tracker repeats or shares a case heading')
                self.controls[group] = self.button
        if tag == 'button':
            self.button = None


def _case_statuses(text, today):
    page = _Sections()
    page.feed(text)
    years = sorted({year for year, _ in page.controls if year <= today.year}, reverse=True)[:2]
    if len(years) != 2:
        raise ValueError('Victor tracker lacks two published case cohorts')

    statuses, ambiguous = {}, set()
    for year in years:
        for category, prefix in PREFIXES.items():
            panel = page.controls.get((year, category))
            if not page.panels.get(panel):
                raise ValueError('Victor tracker lacks one of the selected case groups')
            before = len(statuses) + len(ambiguous)
            stem = f'{prefix}{year}-'
            for row, title, label, links in page.panels[panel]:
                if not IDENTITY.match(row):
                    continue
                ids, status = IDENTITY.match(title), STATUS.fullmatch(label)
                if links != 1 or not ids or not status:
                    raise ValueError('Victor tracker has an unrecognized case link or separate status')
                additional = [case.strip() for case in ids[2].split('&') if case.strip()]
                cases = [ids[1], *(stem + case if case.isdecimal() else case for case in additional)]
                for case in cases:
                    if not case.startswith(stem) or case in statuses or case in ambiguous:
                        raise ValueError('Victor tracker has a duplicate or misgrouped case identity')
                    if status[1] == 'Withdraw/Denied':
                        ambiguous.add(case)
                    else:
                        statuses[case] = status[1]
            if len(statuses) + len(ambiguous) == before:
                raise ValueError('Victor tracker selected case group has no reported case identities')
    if not statuses:
        raise ValueError('Victor tracker has no unambiguous case statuses')
    return statuses, ambiguous, years


class VictorPlanningCollector:
    name = 'Victor'
    source_name = SOURCE_NAME
    landing_url = INDEX
    progress_only = True
    progress_kind = 'planning'

    def collect(self, today=None):
        today = today or date.today()
        text = _get(self.landing_url, limit=1_500_000).decode('utf-8-sig')
        statuses, ambiguous, years = _case_statuses(text, today)
        progress = [dict(state='ID', issuer=self.name, permit_id=case, record_kind='planning', stage='planning',
                         source_status=status, source_url=self.landing_url) for case, status in statuses.items()]
        note = (f'{len(progress)} unambiguous city planning cases in the {years[1]} and {years[0]} cohorts. '
                f'Case-tracker status as listed, event/coverage dates unavailable. '
                f'{len(ambiguous)} case IDs with combined statuses omitted.')
        return CollectorResult(self.name, self.landing_url, [], note, progress=progress,
                               progress_complete=True, progress_source_name=self.source_name)
