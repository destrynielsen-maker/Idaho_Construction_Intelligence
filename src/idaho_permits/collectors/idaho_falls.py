"""Issued primary-building permits from the City of Idaho Falls Cityworks GIS."""

from datetime import date, datetime, time, timedelta, timezone
import re
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import requests

from .base import CollectorResult
from .issued_progress import issued_progress
from ..models import Permit

LAYER_URL = (
    'https://app04.cityworksonline.com/CLIENT_IdahoFallsID/gis/1/1/rest/services/qe/FeatureServer/52'
)
QUERY_URL = LAYER_URL + '/query'
SOURCE = 'City of Idaho Falls Cityworks GIS'
PRIMARY_TYPES = {
    'Res New Construction Permit': 'RES',
    'Com New Construction Permit': 'COM',
}
FIELDS = (
    'CaObjectId', 'CaseNumber', 'CaseGroup', 'CaseTypeDesc', 'CaseStatus', 'IsIssued',
    'DateIssued', 'DateAccepted', 'BusCaseDesc', 'CaseName', 'ProjectDesc', 'Location',
)
HOUSING_TYPES = (
    (re.compile(r'\b(?:apartments?|condos?|condominiums?|multi[ -]?family)\b', re.I), 'New multifamily building'),
    (re.compile(r'\b(?:town[ -]?(?:homes?|houses?))\b', re.I), 'New townhome'),
    (re.compile(r'\b(?:duplex(?:es)?|twin[ -]?homes?|two[ -]family)\b', re.I), 'New duplex'),
    (re.compile(r'\b(?:sfr|sfd|single[ -]family)\b', re.I), 'New single-family building'),
)
PARTIAL_SCOPE = re.compile(
    r'\b(?:foundation only|footing only|shell only|garage only|detached garage|storage shed|'
    r'accessory dwelling|adu|accessory building|tenant (?:finish|improvement)|remodel|'
    r'alteration|repair|demolition|addition only|(?:slab|site[- ]?work|grading|earthwork|'
    r'excavation|utilities|rough[- ]in) (?:phase )?only)\b'
    r'|\b(?:phase|stage)[ -]+[a-z0-9]+\s*[-:/]\s*(?:foundation|footings?|slab|shell|'
    r'site[- ]?work|grading|earthwork|excavation|utilities)(?:\s+only)?\s*$',
    re.I,
)
ISSUER = 'Idaho Falls'


def _get(session, url, params):
    response = session.get(url, params=params, timeout=(10, 30))
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or data.get('error'):
        raise RuntimeError('Idaho Falls Cityworks GIS returned an invalid query response')
    return data


def _utc_bound(day, local_zone):
    return datetime.combine(day, time.min, tzinfo=local_zone).astimezone(timezone.utc)


def _issue_instant(value):
    if type(value) is not int:
        raise RuntimeError('Idaho Falls source case lacks an official issue timestamp')
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc)


def _verified_permit(row, local_date):
    if row.get('CaseGroup') != 'Building' or type(row.get('IsIssued')) is not int or row['IsIssued'] != 1:
        return None
    permit_type = row.get('CaseTypeDesc')
    prefix = PRIMARY_TYPES.get(permit_type)
    if prefix is None or row.get('BusCaseDesc') != permit_type:
        return None
    number = row['CaseNumber']
    if re.fullmatch(prefix + r'\d{2}-\d{5}', number, re.ASCII) is None:
        raise RuntimeError('Idaho Falls source returned an unexpected new-building permit number')
    scope = ' '.join(filter(None, (row.get('CaseName'), row.get('ProjectDesc'))))
    if PARTIAL_SCOPE.search(scope):
        return None
    use = next((label for pattern, label in HOUSING_TYPES if pattern.search(scope)), None)
    if use is None and prefix == 'COM':
        use = 'New commercial building'
    return Permit(
        state='ID', jurisdiction=ISSUER, permit_number=number, issued_date=local_date.isoformat(),
        permit_type=permit_type, address=(row.get('Location') or '').strip(),
        source_name=SOURCE, source_url=QUERY_URL + '?' + urlencode({
            'where': f"CaseNumber = '{number}'", 'outFields': ','.join(FIELDS),
            'returnGeometry': 'false', 'f': 'pjson',
        }),
        building_use=use, status=row.get('CaseStatus'),
        raw={
            'issue_date_verified': True,
            'official_issue_timestamp_ms': row['DateIssued'],
            'official_acceptance_timestamp_ms': row.get('DateAccepted'),
            'official_permit_type': permit_type,
            'official_status': row.get('CaseStatus'),
            'official_case_object_id': row['CaObjectId'],
        },
    )


class IdahoFallsPermitCollector:
    name = ISSUER
    landing_url = LAYER_URL
    window_days = 30
    page_size = 200
    max_pages = 12

    def collect(self, session=None, today: date | None = None):
        if session is None:
            with requests.Session() as session:
                return self.collect(session, today)
        local_zone = ZoneInfo('America/Boise')
        today = today or datetime.now(local_zone).date()
        first_day = today - timedelta(days=self.window_days - 1)
        lower = _utc_bound(first_day, local_zone)
        upper = _utc_bound(today + timedelta(days=1), local_zone)
        layer = _get(session, LAYER_URL, {'f': 'json'})
        fields = {field['name']: field['type'] for field in layer.get('fields', [])}
        if (layer.get('name') != 'All PLL Cases' or layer.get('objectIdField') != 'CaObjectId'
                or layer.get('dateFieldsTimeReference') is not None or layer.get('datesInUnknownTimezone')
                or not set(FIELDS) <= fields.keys() or fields['DateIssued'] != 'esriFieldTypeDate'
                or layer.get('advancedQueryCapabilities', {}).get('supportsPagination') is not True):
            raise RuntimeError('Idaho Falls Cityworks GIS layer identity, dates or pagination changed')

        # This Cityworks layer supports the date range reliably. Combined case-type
        # predicates can return zero despite valid rows, so enforce scope after paging.
        params = {
            'where': f"DateIssued >= TIMESTAMP '{lower:%Y-%m-%d %H:%M:%S}' AND "
                     f"DateIssued < TIMESTAMP '{upper:%Y-%m-%d %H:%M:%S}'",
            'f': 'json',
        }
        count_params = dict(params, returnCountOnly='true')
        expected = _get(session, QUERY_URL, count_params).get('count')
        if type(expected) is not int or not 0 <= expected <= self.page_size * self.max_pages:
            raise RuntimeError('Idaho Falls issue-date query returned an invalid or unbounded count')

        numbers, object_ids = set(), set()
        permits = []
        for offset in range(0, expected, self.page_size):
            payload = _get(session, QUERY_URL, dict(
                params, outFields=','.join(FIELDS), returnGeometry='false', orderByFields='CaObjectId ASC',
                resultOffset=offset, resultRecordCount=self.page_size,
            ))
            features = payload.get('features')
            if (not isinstance(features, list) or len(features) != min(self.page_size, expected - offset)
                    or bool(payload.get('exceededTransferLimit')) != (offset + self.page_size < expected)):
                raise RuntimeError('Idaho Falls issue-date query returned an incomplete page')
            for feature in features:
                row = feature.get('attributes')
                if not isinstance(row, dict) or not {'CaObjectId', 'CaseNumber', 'DateIssued'} <= row.keys():
                    raise RuntimeError('Idaho Falls issue-date query returned an incomplete case')
                number, object_id = row['CaseNumber'], row['CaObjectId']
                if type(object_id) is not int or not isinstance(number, str) or not number.strip():
                    raise RuntimeError('Idaho Falls issue-date query returned a missing case identity')
                if number.upper() in numbers or object_id in object_ids:
                    raise RuntimeError('Idaho Falls issue-date query returned a duplicate case identity')
                numbers.add(number.upper())
                object_ids.add(object_id)
                issued = _issue_instant(row['DateIssued'])
                if not lower <= issued < upper:
                    raise RuntimeError('Idaho Falls returned a case outside the official issue-date window')
                permit = _verified_permit(row, issued.astimezone(local_zone).date())
                if permit is not None:
                    permits.append(permit)

        final_count = _get(session, QUERY_URL, count_params).get('count')
        if type(final_count) is not int or final_count != expected or len(numbers) != expected:
            raise RuntimeError('Idaho Falls issue-date count changed or did not reconcile during collection')
        permits.sort(key=lambda permit: (permit.issued_date, permit.permit_number), reverse=True)
        latest = permits[0].issued_date if permits else None
        return CollectorResult(
            self.name, LAYER_URL, permits,
            f'City-issued new buildings in the {first_day} through {today} issue-date window. '
            f'Reconciled {expected} city cases and verified {len(permits)} primary-building permits. '
            'The issued feeds use official housing subtype evidence when the permit is residential.',
            latest_issued_date=latest, report_period_end=today.isoformat(),
            progress=[dict(issued_progress(permit), issued_flag=True) for permit in permits],
            progress_complete=True, progress_source_name=SOURCE,
            progress_coverage_start=first_day.isoformat(), progress_coverage_end=today.isoformat(),
        )
