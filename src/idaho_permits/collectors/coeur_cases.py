"""Find City cases in the County Assessor index and verify issuance on City detail pages."""

from collections import Counter
from datetime import datetime, timedelta, timezone
import re
from time import sleep
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import requests

from .base import CollectorResult
from .coeur_dalene import REPORT_URL
from .common import BROWSER_HEADERS
from .issued_progress import issued_progress
from ..models import Permit


ISSUER = "Coeur d'Alene"
SOURCE = "Coeur d'Alene individual issued dwelling cases"
INDEX = 'https://map.kcgov.us/arcgis/rest/services/Assessor_Layers/MapServer/19'
CASE = 'https://building.cdaid.org/Permits?permitNum='
VERSION = 'coeur-assessor-city-case-v1'
PROJECT = re.compile(r'SFD W/\s*GARAGE', re.I)
DESCRIPTION = re.compile(r'([^,]+), SFD W/\s*GARAGE, Building, Single-Family', re.I)
PAGE_SIZE = 50
MAX_CASES = 15


def _get(url, **kwargs):
    response = requests.get(url, headers=BROWSER_HEADERS, timeout=25, allow_redirects=False, **kwargs)
    if response.status_code != 200:
        raise RuntimeError(f"Coeur d'Alene public lookup returned HTTP {response.status_code}")
    return response


def _query(where, **params):
    payload = _get(INDEX + '/query', params={
        'f': 'json', 'where': where, 'returnGeometry': 'false', **params,
    }).json()
    if 'error' in payload:
        raise RuntimeError('County Assessor query returned an error')
    return payload


def _discover(start, end):
    stop = end + timedelta(days=1)
    where = (f"permit_source='CDA' AND permit_ref LIKE '%-B%' "
             f"AND filing_date >= DATE '{start}' AND filing_date < DATE '{stop}'")
    count = _query(where, returnCountOnly='true')['count']
    if type(count) is not int or not 0 <= count <= 2000:
        raise ValueError('Unverified City candidate count')
    seen = set()
    filings = {}
    candidates = {}
    for offset in range(0, count, PAGE_SIZE):
        data = _query(where, outFields='permit_ref,permit_source,filing_date,permit_desc,id',
                      orderByFields='filing_date DESC,id ASC', resultOffset=offset, resultRecordCount=PAGE_SIZE)
        features = data['features']
        if len(features) != min(PAGE_SIZE, count - offset):
            raise ValueError('Assessor page disagrees with the reported count')
        for feature in features:
            row = feature['attributes']
            number = row['permit_ref'].strip()
            filed = datetime.fromtimestamp(row['filing_date'] / 1000, timezone.utc).date()
            if (row['permit_source'].strip() != 'CDA' or not re.fullmatch(r'\d{5,6}-B', number)
                    or type(row['id']) is not int or row['id'] in seen or number in filings
                    or not start <= filed <= end):
                raise ValueError('Invalid or repeated City filing identity, issuer or date')
            seen.add(row['id'])
            filings[number] = filed
            match = DESCRIPTION.fullmatch(row['permit_desc'].strip())
            if match:
                candidates[number] = (match[1], filed)
    if len(seen) != _query(where, returnCountOnly='true')['count']:
        raise ValueError('Assessor count changed during collection')
    return candidates, count, max(filings.values(), default=None)


def _case(number, address, filed, end, prior):
    link = CASE + number
    soup = BeautifulSoup(_get(link).content, 'html.parser')
    header = soup.select_one('h2.art-postheader')
    details = soup.select_one('#TabStrip-1')
    if not header or not details:
        raise ValueError(f'Missing City building case {number}')
    # The first panel also contains an owner mailing address. Only use the jobsite block.
    fields = {}
    for label in details.find('div', recursive=False).select('.column_bold'):
        field = label.get_text(strip=True).rstrip(':')
        if field in fields:
            raise ValueError(f'Ambiguous City case field for {number}')
        fields[field] = label.find_next_sibling('div').get_text(strip=True)
    status = fields['Status']
    if (not status or header.get_text(strip=True) != f'Building Permit: {number} ({status})'
            or fields['Type'] != 'Building' or fields['Address'].casefold() != address.casefold()
            or not PROJECT.fullmatch(fields['Project'])):
        raise ValueError(f'Unconfirmed City building identity, status or scope for {number}')
    if prior and prior.address.casefold() != address.casefold():
        raise ValueError(f'City jobsite conflicts with prior report for {number}')
    if not fields['Issued Date']:
        return None, 'unverified issue date'
    issue = datetime.strptime(fields['Issued Date'], '%m/%d/%Y').date()
    if issue > end or prior and prior.issued_date != issue.isoformat():
        raise ValueError(f'Conflicting City issue date for {number}')
    if status != 'Issued':
        return None, status if status in {'Closed', 'Void', 'Processing', 'Approved'} else 'unverified status'
    if fields['Closed Date'] or not re.fullmatch(r'\$[0-9]+\.[0-9]{2}', fields['Valuation']):
        raise ValueError(f'Conflicting City status or valuation for {number}')
    permit = Permit('ID', ISSUER, number, issue.isoformat(), 'Single-Family', fields['Address'],
                    SOURCE, link, project_name=fields['Project'], status='Issued',
                    valuation=float(fields['Valuation'][1:]))
    row = issued_progress(permit, evidence_version=VERSION)
    row['source_evidence'] = dict(permit_type='Building', permit_subtype='Single-Family',
                                  assessor_filing_date=filed.isoformat(), assessor_index_url=INDEX,
                                  reported_valuation=fields['Valuation'])
    if prior:
        if prior.valuation is not None and prior.valuation != permit.valuation:
            raise ValueError(f'City details conflict with prior report for {number}')
        if (prior.source_url == REPORT_URL and prior.source_name == "Coeur d'Alene Issued Permits"
                and prior.contractor and PROJECT.fullmatch(prior.project_name or '')):
            row['named_parties'] = [dict(name=prior.contractor, role='contractor',
                                         source_role='Contractor', source_url=REPORT_URL)]
    return row, None


class CoeurCaseCollector:
    name = SOURCE
    landing_url = INDEX
    progress_only = True
    progress_kind = 'issued'

    def collect(self, *, retained, reports, today=None):
        end = today or datetime.now(ZoneInfo('America/Los_Angeles')).date()
        start = end - timedelta(days=119)
        candidates, total, newest = _discover(start, end)
        missing = [number for number in candidates if f'ID:{ISSUER.upper()}:{number}' not in retained]
        # When held cases outnumber the request budget, move to another page each day.
        pages = (len(missing) + MAX_CASES - 1) // MAX_CASES
        offset = (end.toordinal() % pages) * MAX_CASES if pages else 0
        selected = missing[offset:offset + MAX_CASES]
        rows, held = [], Counter()
        for position, number in enumerate(selected):
            address, filed = candidates[number]
            key = f'ID:{ISSUER.upper()}:{number}'
            if position:
                sleep(1)
            row, reason = _case(number, address, filed, end, reports.get(key))
            if reason:
                held[reason] += 1
            else:
                rows.append(row)
        remaining = len(missing) - len(selected)
        excluded = ', '.join(f'{n} {reason}' for reason, n in sorted(held.items())) or 'none'
        note = (f'Partial City coverage. Assessor filings {start} through {end}, {total} primary references, '
                f'latest filing {newest or "unavailable"}. {len(candidates)} explicit SFD with garage candidates, '
                f'{len(rows)} newly verified by City Issued Date, {remaining} awaiting lookup. '
                f'Held cases: {excluded}. '
                'Assessor filing dates are discovery only. The City bulk report has separate health.')
        return CollectorResult(self.name, INDEX, [], note, status='degraded', progress=rows,
                               progress_complete=remaining == 0, progress_source_name=SOURCE,
                               latest_issued_date=max((row['issue_date'] for row in rows), default=None),
                               progress_latest_record_date=newest.isoformat() if newest else None)
