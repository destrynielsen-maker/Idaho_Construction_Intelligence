"""Issued primary-building records from two official Twin Falls Cityworks map views."""

from datetime import date, datetime, time, timedelta, timezone
import json
import re
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

from .base import CollectorResult
from .issued_progress import issued_progress
from .monthly_reports import _get
from ..models import Permit


ISSUER = 'Twin Falls'
COLLECTOR = 'Twin Falls Cityworks'
SOURCE = 'City of Twin Falls issued building permits GIS'
CITY_DASHBOARD = 'https://www.tfid.org/214/Building-Permit-Information'
MONTHLY_LAYER = 'https://cityworks.tfid.org/Cityworks/gis/2/1/rest/services/qe/FeatureServer/57'
COMMERCIAL_LAYER = 'https://cityworks.tfid.org/cityworks/gis/2/1/rest/services/qe/FeatureServer/112'
LAYERS = {MONTHLY_LAYER: 'PUB-DB-Permits Issued Last Month',
          COMMERCIAL_LAYER: 'DB-Commercial Issued Last 180 days'}
FIELDS = (
    'CaObjectId', 'CaseNumber', 'DateIssued', 'IsIssued', 'CaseStatus', 'Location',
    'CaseTypeDesc', 'SubTypeDesc', 'BusCaseDesc', 'CaseName', 'ProjectDesc',
)
PRIMARY = {
    ('Residential Building Permit', 'Single-family Residential (detached)',
     'Single Family Residential'): 'New single-family building',
    ('Residential Building Permit', 'Duplex (2-family dwelling on one lot)',
     'Duplex (2-family dwelling on one lot)'): 'New duplex',
    ('Commercial Building Permit', 'Multi-Family', 'Multi-family'): 'New multifamily building',
    ('Commercial Building Permit', 'Commercial New Construction',
     'New Commercial Building'): 'New commercial building',
}
NARROW_WORK = re.compile(
    r'\b(?:adu|accessory dwelling|detached garage|storage shed|foundation only|footings? only|'
    r'site work only|tenant improvement|remodel|alteration|repair|demolition|addition only)\b', re.I,
)
PAGE_SIZE = 20
MAX_PAGES = 20


def _url(endpoint, params):
    return endpoint + '?' + urlencode(params, quote_via=quote)


def _json(endpoint, params):
    payload = json.loads(_get(_url(endpoint, params), limit=1_000_000))
    if not isinstance(payload, dict) or payload.get('error'):
        raise ValueError('Twin Falls Cityworks returned an invalid API response')
    return payload


def _read_layer(layer, first_day, end, local_zone):
    metadata = _json(layer, {'f': 'json'})
    fields = {field['name']: field['type'] for field in metadata.get('fields', [])}
    name = LAYERS[layer]
    if (metadata.get('name') != name or metadata.get('objectIdField') != 'CaObjectId'
            or metadata.get('dateFieldsTimeReference') is not None or metadata.get('datesInUnknownTimezone')
            or not set(FIELDS) <= fields.keys() or fields['DateIssued'] != 'esriFieldTypeDate'
            or not metadata.get('advancedQueryCapabilities', {}).get('supportsPagination')):
        raise ValueError(f'Twin Falls Cityworks view {name} changed schema')

    lower = datetime.combine(first_day, time.min, tzinfo=local_zone).astimezone(timezone.utc)
    upper = datetime.combine(end, time.min, tzinfo=local_zone).astimezone(timezone.utc)
    # Read the entire publisher-bounded monthly view, so stale rows fail validation
    # instead of disappearing behind a collector-side date filter.
    where = ('1=1' if layer == MONTHLY_LAYER else
             f"DateIssued >= TIMESTAMP '{lower:%Y-%m-%d %H:%M:%S}' AND "
             f"DateIssued < TIMESTAMP '{upper:%Y-%m-%d %H:%M:%S}'")
    endpoint = layer + '/query'
    params = {'where': where, 'f': 'json'}
    count_params = dict(params, returnCountOnly='true')
    count = _json(endpoint, count_params).get('count')
    if type(count) is not int or not 0 <= count <= PAGE_SIZE * MAX_PAGES:
        raise ValueError(f'Twin Falls Cityworks view {name} returned an invalid record count')

    records, object_ids = {}, set()
    for offset in range(0, count, PAGE_SIZE):
        page = _json(endpoint, dict(params, outFields=','.join(FIELDS), returnGeometry='false',
            orderByFields='CaObjectId ASC', resultOffset=offset, resultRecordCount=PAGE_SIZE))
        features = page.get('features')
        if (not isinstance(features, list) or len(features) != min(PAGE_SIZE, count - offset)
                or page.get('exceededTransferLimit') != (offset + PAGE_SIZE < count)):
            raise ValueError(f'Twin Falls Cityworks view {name} returned an incomplete page')

        for feature in features:
            row = feature.get('attributes')
            if not isinstance(row, dict) or not set(FIELDS) <= row.keys():
                raise ValueError(f'Twin Falls Cityworks view {name} returned incomplete attributes')
            permit_id, object_id, stamp = row['CaseNumber'], row['CaObjectId'], row['DateIssued']
            if (not isinstance(permit_id, str) or not re.fullmatch(r'\d{2}-\d{4,6}', permit_id, re.ASCII)
                    or type(object_id) is not int or permit_id in records or object_id in object_ids
                    or type(row['IsIssued']) is not int or row['IsIssued'] != 1 or type(stamp) is not int):
                raise ValueError(f'Twin Falls Cityworks view {name} returned invalid issuance or identity')
            instant = datetime.fromtimestamp(stamp / 1000, tz=timezone.utc)
            if not lower <= instant < upper:
                raise ValueError(f'Twin Falls Cityworks view {name} returned a case outside its issue-date window')
            records[permit_id] = (row, instant.astimezone(local_zone).date(), endpoint)
            object_ids.add(object_id)

    if _json(endpoint, count_params).get('count') != count:
        raise ValueError(f'Twin Falls Cityworks view {name} changed during collection')
    return records


def _verified_permit(row, issue_date, endpoint):
    kind = PRIMARY.get((row['CaseTypeDesc'], row['SubTypeDesc'], row['BusCaseDesc']))
    work = ' '.join(filter(None, (row['CaseName'], row['ProjectDesc'])))
    if kind is None or NARROW_WORK.search(work):
        return None
    address = ' '.join((row['Location'] or '').split())
    if not address:
        raise ValueError('Twin Falls Cityworks primary building lacks its jobsite')
    number = row['CaseNumber']
    proof = _url(endpoint, {
        'where': f"CaseNumber = '{number}'", 'outFields': ','.join(FIELDS),
        'returnGeometry': 'false', 'f': 'pjson',
    })
    return Permit('ID', ISSUER, number, issue_date.isoformat(), kind, address, SOURCE, proof,
                  city=ISSUER, county=ISSUER, status='Issued', stage='PERMITTED',
                  raw={'issue_date_verified': True, 'source_type': row['SubTypeDesc'],
                       'official_issue_timestamp_ms': row['DateIssued'],
                       'official_status': row['CaseStatus'], 'official_case_object_id': row['CaObjectId']})


class TwinFallsCityGISCollector:
    name = COLLECTOR
    landing_url = CITY_DASHBOARD

    def collect(self, today: date | None = None):
        local_zone = ZoneInfo('America/Boise')
        today = today or datetime.now(local_zone).date()
        this_month = today.replace(day=1)
        previous_month_end = this_month - timedelta(days=1)
        first_day = previous_month_end.replace(day=1)
        monthly = _read_layer(MONTHLY_LAYER, first_day, this_month, local_zone)
        commercial = _read_layer(COMMERCIAL_LAYER, first_day, today + timedelta(days=1), local_zone)
        identity = ('CaObjectId', 'DateIssued', 'Location', 'CaseTypeDesc', 'SubTypeDesc', 'BusCaseDesc')
        for number in monthly.keys() & commercial.keys():
            monthly_row, monthly_date, _ = monthly[number]
            commercial_row, commercial_date, _ = commercial[number]
            if (monthly_date != commercial_date
                    or any(monthly_row[field] != commercial_row[field] for field in identity)):
                raise ValueError('Twin Falls Cityworks views returned conflicting issuance evidence')

        distinct = {**commercial, **monthly}
        permits = [permit for row in distinct.values() if (permit := _verified_permit(*row))]
        permits.sort(key=lambda permit: (permit.issued_date, permit.permit_number), reverse=True)
        return CollectorResult(
            self.name, self.landing_url, permits,
            f'Reconciled {len(distinct)} distinct city cases from {len(monthly)} prior-month building permits '
            f'({first_day} through {previous_month_end}) and {len(commercial)} open commercial permits '
            f'({first_day} through {today}). Verified {len(permits)} primary-building permits. '
            'Current-month coverage includes open commercial and multifamily permits only.',
            latest_issued_date=permits[0].issued_date if permits else None,
            report_period_end=previous_month_end.isoformat(),
            progress=[dict(issued_progress(permit), source_status=permit.raw['official_status'],
                           source_evidence={'permit_type': permit.raw['source_type']}) for permit in permits],
            progress_complete=True, progress_source_name=SOURCE,
            progress_coverage_start=first_day.isoformat(), progress_coverage_end=previous_month_end.isoformat(),
        )
