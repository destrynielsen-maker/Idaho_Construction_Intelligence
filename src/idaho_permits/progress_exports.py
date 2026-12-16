"""Machine-readable public views of the existing Permit Progress ledger."""

import csv
import io
import json
import re
from datetime import datetime, timedelta
from html import escape
from zoneinfo import ZoneInfo

from .progress import _evidence, _iso_date, _replace, _source_url, _timestamp
from .reporting import SOURCES


RECORD_FIELDS = (
    'key', 'state', 'issuer', 'permit_id', 'record_kind', 'stage', 'project_name',
    'received_date', 'review_result', 'review_date', 'issued_flag', 'issue_date', 'closed_date',
    'inspection_status', 'source_status', 'source_disposition', 'source_name', 'source_url',
    'source_status_url', 'first_observed_at', 'last_observed_at', 'named_parties', 'source_evidence', 'evidence_conflicts',
)
BUILDING_FACT_FIELDS = ('address', 'units', 'valuation', 'county', 'city', 'jobsite_area',
                        'geography_source_url', 'field_evidence', 'building_subtype', 'work_scope')
BUILDING_RECORD_FIELDS = RECORD_FIELDS + BUILDING_FACT_FIELDS
PLANNING_RECORD_FIELDS = RECORD_FIELDS + ('matched_case_evidence',)
EVENT_FIELDS = (
    'event_id', 'permit_key', 'state', 'issuer', 'permit_id', 'field', 'previous_value', 'new_value',
    'observed_at', 'event_date', 'source_name', 'source_url', 'source_status', 'source_evidence', 'verified',
)
HEALTH_FIELDS = (
    'state', 'issuer', 'source_name', 'source_url', 'record_kind', 'status', 'last_attempt_at', 'last_successful_refresh',
    'latest_official_record_date', 'coverage_start', 'coverage_end', 'limitation',
    'latest_qualifying_issued_permit_date',
)
PARTY_FIELDS = ('name', 'role', 'source_url', 'source_role')
FORMULA_PREFIXES = ('=', '+', '-', '@', '＝', '＋', '－', '＠')

# Boise already had two ledger streams before collector aliases were recorded.
LEGACY_BOISE_ISSUED = 'Boise Accela (issued new buildings, 45-day window)'


def _json_bytes(payload):
    return (json.dumps(payload, indent=2, ensure_ascii=False) + '\n').encode('utf-8')


def _csv_cell(field, value):
    if value is None:
        return ''
    if isinstance(value, (bool, list, dict)) or field in {'previous_value', 'new_value'}:
        value = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
    if isinstance(value, str) and (value.startswith(('\t', '\r', '\n'))
                                  or value.lstrip().startswith(FORMULA_PREFIXES)):
        return "'" + value
    return value


def _csv_bytes(fields, rows):
    text = io.StringIO(newline='')
    writer = csv.writer(text)
    writer.writerow(fields)
    for row in rows:
        writer.writerow([_csv_cell(field, row.get(field)) for field in fields])
    return text.getvalue().encode('utf-8')


def _record(row):
    record = {field: row.get(field) for field in RECORD_FIELDS}
    record['named_parties'] = [{field: party.get(field) for field in PARTY_FIELDS}
                               for party in row.get('named_parties') or []]
    record['source_evidence'] = _evidence(row.get('source_evidence') or {})
    record['evidence_conflicts'] = row.get('evidence_conflicts') or []
    if row['record_kind'] == 'building_permit':
        record.update((field, row.get(field)) for field in BUILDING_FACT_FIELDS)
    elif 'matched_case_evidence' in row:
        record['matched_case_evidence'] = row['matched_case_evidence']
    return record


def _public_events(building_rows):
    events = {}
    for row in building_rows:
        for change in row['changes']:
            if change.get('verified') is not True:
                continue
            if (not all(change.get(field) for field in ('event_id', 'field', 'observed_at', 'source_name', 'source_url'))
                    or change.get('previous_value') == change.get('new_value')):
                raise ValueError('Verified permit event is missing required change evidence')
            projected = {field: change.get(field) for field in EVENT_FIELDS}
            projected['source_url'] = _source_url(change['source_url'])
            projected['event_date'] = _iso_date(change.get('event_date'))
            projected['source_evidence'] = _evidence(change.get('source_evidence') or {})
            projected.update(permit_key=row['key'], state=row['state'], issuer=row['issuer'], permit_id=row['permit_id'])
            event_id = projected['event_id']
            if event_id in events and events[event_id] != projected:
                raise ValueError('One permit event ID refers to different verified events')
            events[event_id] = projected
    return sorted(events.values(), key=lambda event: (_timestamp(event['observed_at']), event['event_id']))


def _health_status(status, report):
    raw = status.get('status')
    mode = report.get('mode')
    if raw == 'error' or status.get('progress_error') or report.get('collection_outcome') == 'error':
        return 'failed'
    if mode in {'manual', 'manual_only', 'lookup', 'lookup_only', 'uncovered'}:
        return {'manual_only': 'manual', 'lookup': 'lookup_only', 'uncovered': 'unavailable'}.get(mode, mode)
    if raw == 'stale' or report.get('freshness_status') == 'stale':
        return 'stale'
    if raw in {'degraded', 'partial'} or report.get('availability') == 'partial' or status.get('progress_complete') is False:
        return 'partial'
    if raw == 'ok' or report.get('collection_outcome') == 'success':
        return 'successful'
    return 'unknown'


def _health_row(issuer, source_name, status, report, progress_source, generated_at, collector_name=None):
    metadata = SOURCES.get(collector_name)
    kind = ('planning' if metadata[2] == 'planning' else 'building_permit') if metadata else None
    last_success = (progress_source.get('last_successful_refresh') if progress_source
                    else report.get('last_success_at') or status.get('progress_success_at'))
    if collector_name == 'Meridian' and last_success is None:
        # The reporting layer verifies and timestamps successful PDF retrieval even during partial discovery.
        last_success = report.get('last_success_at')
    return dict(
        state=progress_source.get('state', 'ID'), issuer=issuer, source_name=source_name,
        source_url=progress_source.get('source_url') or status.get('source_url') or report.get('source_url') or None,
        record_kind=kind,
        status=_health_status(status, report),
        last_attempt_at=(status.get('last_attempt_at') or report.get('last_attempt_at')
                         or (generated_at if status else progress_source.get('last_attempt_at'))),
        last_successful_refresh=last_success,
        latest_official_record_date=(progress_source.get('latest_official_record_date')
                                     or status.get('latest_official_record_date')
                                     or report.get('latest_authoritative_date')
                                     or (report.get('retained_latest_authoritative_date')
                                         if collector_name == 'Eagle' else None)),
        coverage_start=progress_source.get('coverage_start'), coverage_end=progress_source.get('coverage_end'),
        limitation=status.get('progress_error') or status.get('note') or report.get('coverage') or None,
    )


def _source_health(progress_sources, statuses, reporting, generated_at):
    collector_status = {status['source']: status for status in statuses}
    report_rows = {report['id']: report for report in (reporting or {}).get('sources', [])}
    reports = {name: report_rows[metadata[0]] for name, metadata in SOURCES.items() if metadata[0] in report_rows}
    aliases = {LEGACY_BOISE_ISSUED: 'Boise Issued Building Permits'}
    aliases.update({status['progress_source_name']: name for name, status in collector_status.items()
                    if status.get('progress_source_name')})
    rows = []
    represented = set()
    for source in progress_sources:
        source_name = source['source_name']
        name = source.get('collector_name') or aliases.get(source_name, source['issuer'])
        status, report = collector_status.get(name, {}), reports.get(name, {})
        declared_source = status.get('progress_source_name')
        if declared_source and declared_source != source_name:
            retained = _health_row(source['issuer'], source_name, {}, {}, source, generated_at, name)
            retained['limitation'] = 'This collection used a different source for the issuer. Prior verified coverage is retained.'
            rows.append(retained)
            continue
        rows.append(_health_row(source['issuer'], source_name, status, report, source, generated_at, name))
        represented.add(name)
    for name in sorted(collector_status.keys() | reports.keys()):
        if name in represented:
            continue
        status, report = collector_status.get(name, {}), reports.get(name, {})
        issuer = status.get('progress_issuer') or ('Boise' if name == 'Boise Issued Building Permits' else name)
        source_name = status.get('progress_source_name') or report.get('label') or name
        rows.append(_health_row(issuer, source_name, status, report, {}, generated_at, name))
    known_reports = {report['id'] for report in reports.values()}
    for ident in sorted(report_rows.keys() - known_reports):
        report = report_rows[ident]
        rows.append(_health_row(report.get('issuer'), report['label'], {}, report, {}, generated_at))
    return sorted(rows, key=lambda row: (row['state'], row['issuer'] or '', row['source_name']))



SCOUT_ISSUE_FIELDS = (
    'key', 'state', 'issuer', 'permit_id', 'record_kind', 'stage', 'issued_flag',
    'issue_date', 'project_name', 'source_url', 'named_parties',
) + BUILDING_FACT_FIELDS


def _scout_csv_page(title, filename, content, generated_at):
    return (
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        f'<title>{escape(title)}</title><h1>{escape(title)}</h1>'
        f'<p>Generated {escape(generated_at)}. <a href="{escape(filename)}">Download CSV</a></p>'
        f'<pre>{escape(content.decode("utf-8"), quote=False)}</pre></html>\n'
    ).encode('utf-8')


def _scout_exports(building_rows, health_csv, metadata):
    """Provide small, static issued-building exports for readers with fetch limits."""
    generated_at = metadata['generated_at']
    end = datetime.fromisoformat(generated_at).astimezone(ZoneInfo('America/Boise')).date()
    start = (end - timedelta(days=89)).isoformat()
    end = end.isoformat()
    by_issuer = {}
    for row in building_rows:
        rows = by_issuer.setdefault(row['issuer'], [])
        issue_date = _iso_date(row.get('issue_date'))
        if row.get('issued_flag') is True and issue_date and start <= issue_date <= end:
            record = _record(row)
            rows.append({field: record[field] for field in SCOUT_ISSUE_FIELDS})

    exports = {
        'source-health.csv.html': _scout_csv_page(
            'Idaho source health', 'source-health.csv', health_csv, generated_at,
        ),
    }
    links = []
    for issuer, rows in sorted(by_issuer.items()):
        slug = 'scout-' + re.sub(r'[^a-z0-9]+', '-', issuer.lower()).strip('-')
        name = slug + '.json'
        if name in exports:
            raise ValueError(f'Scout exports have conflicting issuer names: {issuer}')
        exports[name] = _json_bytes({
            **metadata, 'issuer': issuer, 'issue_date_start': start, 'issue_date_end': end,
            'permits': rows,
        })
        csv_name = slug + '.csv'
        csv_content = _csv_bytes(SCOUT_ISSUE_FIELDS, rows)
        exports[csv_name] = csv_content
        exports[csv_name + '.html'] = _scout_csv_page(
            f'{issuer} verified issued building permits', csv_name, csv_content, generated_at,
        )
        identity_fields = ('permit_id', 'record_kind', 'issue_date')
        identity_json = slug + '-issue-ids.json'
        identity_csv = slug + '-issue-ids.csv'
        identity = {
            **metadata, 'issuer': issuer, 'issue_date_start': start, 'issue_date_end': end,
            'fields': identity_fields, 'rows': [[row[field] for field in identity_fields] for row in rows],
        }
        exports[identity_json] = (json.dumps(identity, separators=(',', ':'), ensure_ascii=False) + '\n').encode('utf-8')
        identity_content = _csv_bytes(identity_fields, rows)
        exports[identity_csv] = identity_content
        exports[identity_csv + '.html'] = _scout_csv_page(
            f'{issuer} issued building permit IDs', identity_csv, identity_content, generated_at,
        )
        links.append(
            f'<li>{escape(issuer)} ({len(rows)}) <a href="{name}">JSON</a> '
            f'<a href="{csv_name}">CSV</a> <a href="{csv_name}.html">CSV reader</a> '
            f'<a href="{identity_json}">Issue IDs JSON</a> <a href="{identity_csv}.html">Issue IDs CSV reader</a></li>'
        )
    exports['scout-index.html'] = (
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<title>Idaho issued building permits for Scout</title>'
        '<h1>Idaho issued building permits for Scout</h1>'
        f'<p>Generated {escape(generated_at)}. Official issue dates {start} through {end}.</p>'
        '<p>Each issuer file contains building permits with an explicit issuance flag and date. '
        'Read source health to verify issuer scope and refresh status.</p>'
        '<p><a href="sources.json">Source health JSON</a> '
        '<a href="source-health.csv">Source health CSV</a> '
        '<a href="source-health.csv.html">Source health CSV reader</a> '
        '<a href="permit-progress.json">Full progress JSON</a> '
        '<a href="permit-progress.csv">Full building CSV</a></p><ul>'
        + ''.join(links) + '</ul></html>\n'
    ).encode('utf-8')
    return exports

def write_progress_exports(public_dir, progress, statuses, reporting, generated_at):
    """Publish additive views after the legacy dashboard and progress JSON have been written."""
    data_dir = public_dir / 'data'
    source_path = data_dir / 'sources.json'
    sources = json.loads(source_path.read_text(encoding='utf-8'))
    building_rows, planning = [], []
    latest_issue_by_source = {}
    for key in sorted(progress.permits):
        row = progress.permits[key]
        if row['record_kind'] == 'building_permit':
            building_rows.append(row)
            issued = _iso_date(row.get('issue_date'))
            if row.get('issued_flag') is True and issued:
                source = row['state'], row['issuer'], row['source_name']
                latest_issue_by_source[source] = max(latest_issue_by_source.get(source, issued), issued)
        elif row['record_kind'] == 'planning':
            planning.append(_record(row))
    events = _public_events(building_rows)
    health = _source_health(progress.sources.values(), statuses, reporting, generated_at)
    for row in health:
        source = row['state'], row['issuer'], row['source_name']
        row['latest_qualifying_issued_permit_date'] = latest_issue_by_source.get(source)
    sources['source_health'] = health
    metadata = dict(schema_version=1, generated_at=generated_at)
    exports = {
        'permit-progress.csv': _csv_bytes(BUILDING_RECORD_FIELDS, map(_record, building_rows)),
        'planning.json': _json_bytes({**metadata, 'planning': planning}),
        'planning.csv': _csv_bytes(PLANNING_RECORD_FIELDS, planning),
        'permit-events.json': _json_bytes({**metadata, 'events': events}),
        'permit-events.csv': _csv_bytes(EVENT_FIELDS, events),
        'source-health.csv': _csv_bytes(HEALTH_FIELDS, health),
        'sources.json': _json_bytes(sources),
    }
    exports.update(_scout_exports(building_rows, exports['source-health.csv'], metadata))
    for name, content in exports.items():
        _replace(data_dir / name, content)
