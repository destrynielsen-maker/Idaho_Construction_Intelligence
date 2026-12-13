"""Reconcile published permit facts using the existing exact issuer and permit key."""

from math import isfinite

from .jobsite_geography import resolve_jobsite_geography
from .progress import _source_url, _text


def _valid_fact(field, value):
    if field == 'units':
        return type(value) is int and 0 <= value <= 2**53 - 1
    if field == 'valuation':
        return type(value) in (int, float) and isfinite(value)
    return (isinstance(value, str) and bool(value.strip()) and len(value) <= 240
            and all(ord(character) >= 32 for character in value))


def _field_source(name, url, basis):
    try:
        return {'source_name': _text(name), 'source_url': _source_url(url), 'basis': basis}
    except ValueError:
        return None


def enrich_building_fields(progress, permits):
    """Fill or refresh exact-match fallback facts without changing lifecycle evidence."""
    published = {permit.key: permit for permit in permits if permit.qualifies and permit.stage != 'PLANNING'}
    for row in progress.permits.values():
        if row['record_kind'] != 'building_permit':
            continue
        evidence = dict(row.get('field_evidence') or {})
        source_address = row.get('source_evidence', {}).get('site_address')
        if _valid_fact('address', source_address) and not row.get('address'):
            direct = _field_source(row.get('source_name'), row.get('source_url'), 'source_reported')
            if direct is not None:
                row['address'] = source_address.strip()
                evidence['address'] = direct
        match = published.get(row['key'])
        if match is not None:
            source = _field_source(match.source_name, match.source_url, 'exact_opportunity_match')
            if source is not None:
                for field in ('address', 'units', 'valuation'):
                    value = getattr(match, field)
                    prior = evidence.get(field, {})
                    fallback = prior.get('basis') == 'exact_opportunity_match'
                    if _valid_fact(field, value) and (fallback or not _valid_fact(field, row.get(field))):
                        row[field] = value.strip() if isinstance(value, str) else value
                        evidence[field] = source
                for field in ('county', 'city'):
                    location = getattr(match, field)
                    if _valid_fact(field, location) and not row.get(field):
                        row[field] = location
                        if not row.get('geography_source_url'):
                            row['geography_source_url'] = source['source_url']
        if evidence:
            row['field_evidence'] = evidence
        for field, value in resolve_jobsite_geography(row).items():
            if value:
                row[field] = value
