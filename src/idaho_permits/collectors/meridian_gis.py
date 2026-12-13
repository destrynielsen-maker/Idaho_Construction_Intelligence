"""Collect Meridian's explicit new-building issuance evidence from City GIS."""

from datetime import date, datetime, timedelta
import re
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import requests

from .base import CollectorResult


ISSUER = 'Meridian'
COLLECTOR = 'Meridian New Construction GIS'
SOURCE = 'City of Meridian New Construction Permit GIS'
LAYER = 'https://gis.meridiancity.org/server/rest/services/CD/COMPASS_Tracking/FeatureServer/0'
QUERY = LAYER + '/query'
LOCAL_ZONE = ZoneInfo('America/Denver')
FIELDS = (
    'OBJECTID', 'B1_ALT_ID', 'B1_PER_TYPE', 'B1_PER_SUB_TYPE', 'issue_date',
    'Permit_Issued_Task', 'Permit_Issued_Status', 'Permit_Issued_Date',
    'job_address', 'unit_count',
)
PERMIT_TYPES = {
    ('DS Commercial', 'C-MULTI'): 'New multifamily building',
    ('DS Commercial', 'C-NEW'): 'New commercial building',
    ('DS Residential', 'R-NEW'): 'New residential building',
}
IDENTITY = re.compile(r'(C-MULTI|C-NEW|R-NEW)-20\d{2}-\d+')
ISSUED = 'Issue Permit'


def _json(session, params):
    response = session.get(QUERY, params={'f': 'json', **params}, timeout=20)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or 'error' in payload:
        raise RuntimeError('Meridian GIS did not return an official query result')
    return payload


def _progress(attributes, start, end):
    number = attributes['B1_ALT_ID']
    match = IDENTITY.fullmatch(number)
    if not match or attributes['B1_PER_SUB_TYPE'] != 'New':
        return None
    work = PERMIT_TYPES.get((attributes['B1_PER_TYPE'], match[1]))
    if not work:
        return None
    if (attributes['Permit_Issued_Task'], attributes['Permit_Issued_Status']) != (ISSUED, ISSUED):
        return None

    if attributes['Permit_Issued_Date'] is None:
        return None
    issued = date.fromisoformat(attributes['Permit_Issued_Date'])
    timestamp = datetime.fromtimestamp(attributes['issue_date'] / 1000, LOCAL_ZONE).date()
    if issued != timestamp or not start <= issued <= end:
        return None
    address = ' '.join((attributes['job_address'] or '').split())
    count = attributes['unit_count']
    evidence = {'permit_type': work, 'unit_count': count}
    row = {
        'state': 'ID', 'issuer': ISSUER, 'permit_id': number, 'record_kind': 'building_permit',
        'stage': 'issued', 'issued_flag': True, 'issue_date': issued.isoformat(),
        'source_status': ISSUED, 'inspection_status': 'unknown',
        'source_url': QUERY + '?' + urlencode({
            'f': 'pjson', 'where': f"B1_ALT_ID = '{number}'",
            'outFields': ','.join(FIELDS), 'returnGeometry': 'false',
        }),
        'project_name': f'{work} at {address}'[:240] if address else work,
        'source_evidence': evidence,
        'progress_evidence_version': 'meridian-gis-issued-v1',
    }
    if address:
        row['address'] = evidence['site_address'] = address
    # Zero is published on new residential rows with no verified unit total.
    if type(count) is int and count > 0:
        row['units'] = count
    return row


class MeridianGISCollector:
    name = COLLECTOR
    landing_url = LAYER
    progress_only = True
    progress_kind = 'issued'
    window_days = 45
    page_size = 100
    max_pages = 15

    def collect(self, today=None, session=None):
        if session is None:
            with requests.Session() as session:
                return self.collect(today=today, session=session)
        end = today or datetime.now(LOCAL_ZONE).date()
        start = end - timedelta(days=self.window_days - 1)
        stop = end + timedelta(days=1)
        where = (f"issue_date >= TIMESTAMP '{start} 00:00:00' AND "
                 f"issue_date < TIMESTAMP '{stop} 00:00:00'")
        identity_query = {'where': where, 'returnIdsOnly': 'true'}
        expected = _json(session, identity_query)
        ids = expected['objectIds']
        if (expected.get('objectIdFieldName') != 'OBJECTID' or not isinstance(ids, list)
                or len(ids) > self.page_size * self.max_pages or not all(type(oid) is int for oid in ids)
                or len(ids) != len(set(ids))):
            raise RuntimeError('Meridian GIS issue-date object IDs are incomplete or unbounded')
        ids = sorted(ids)

        seen_numbers = set()
        progress = []
        for offset in range(0, len(ids), self.page_size):
            page = ids[offset:offset + self.page_size]
            response = _json(session, {
                'where': where, 'objectIds': ','.join(map(str, page)), 'outFields': ','.join(FIELDS),
                'returnGeometry': 'false',
            })
            features = [feature['attributes'] for feature in response['features']]
            if response.get('exceededTransferLimit') or sorted(row['OBJECTID'] for row in features) != page:
                raise RuntimeError('Meridian GIS issue-date page did not reconcile')
            for row in features:
                number = row['B1_ALT_ID']
                if not isinstance(number, str) or not number or number in seen_numbers:
                    raise RuntimeError('Meridian GIS returned a missing or duplicate building permit ID')
                seen_numbers.add(number)
                if record := _progress(row, start, end):
                    progress.append(record)
        current = _json(session, identity_query)['objectIds']
        if sorted(current) != ids:
            raise RuntimeError('Meridian GIS issue-date membership changed during collection')

        latest = max((row['issue_date'] for row in progress), default=None)
        if ids and latest is None:
            raise RuntimeError('Meridian GIS did not verify any issued new-building records in its result')
        return CollectorResult(
            self.name, LAYER, [],
            f'City GIS new construction coverage from {start} through {end}. '
            f'{len(ids)} City GIS permit IDs reconciled, {len(progress)} verified issued. '
            'Records outside the selected building types or with unreconciled issue dates are excluded. '
            'Residential structure subtype and inspection activity are unavailable from this source. '
            'The official detailed permit reports provide separate coverage.',
            latest_issued_date=latest, progress=progress, progress_complete=True,
            progress_source_name=SOURCE, progress_coverage_start=start.isoformat(),
            progress_coverage_end=end.isoformat(),
        )
