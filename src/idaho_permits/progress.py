"""Persist source-observed permit progress independently of the lead ledger."""

from hashlib import sha256
import json
from math import isfinite
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .collectors.bonneville import AGENDA_URL as BONNEVILLE_AGENDA_URL
from .collectors.bonner_planning_reviewed import AGENDA_URL as BONNER_AGENDA_URL
from .collectors.caldwell_reviewed import (
    SIX_PANEL_EDITIONS, REPORT_URL as CALDWELL_REPORT_URL,
    reviewed_commercial_design_scope, reviewed_edition_pdf, reviewed_new_residential_use,
    reviewed_secondary_use_and_work,
)
from .collectors.canyon_work import classify_canyon_work
from .collectors.city_issued_roles import (
    TWIN_FALLS_MONTHLY, VERSION as CITY_ROLE_VERSION, reported_use as city_reported_use,
)
from .collectors.coeur_history import VERSION as CDA_REVIEWED, reviewed_use as coeur_reviewed_use
from .collectors.coeur_cases import CASE as CDA_CASE, ISSUER as CDA, PROJECT as CDA_PROJECT, VERSION as CDA_VERSION
from .collectors.kootenai_daily import VERSION as KOOTENAI_DAILY_VERSION, new_building_use
from .collectors.kootenai_weekly_review import VERSION as WEEKLY_VERSION, reviewed_use as weekly_use
from .collectors.kootenai_reviewed import (
    ISSUER as KOOTENAI_ISSUER, NEW_DWELLING as KOOTENAI_NEW_DWELLING,
    PORTAL as KOOTENAI_PORTAL, VERSION as KOOTENAI_REVIEWED_VERSION,
)
from .collectors.moscow import REPORT as MOSCOW_REPORT, VERSION as MOSCOW_VERSION, WORK as MOSCOW_WORK
from .collectors.nampa_css import (
    RESIDENTIAL_VERSION as NAMPA_RESIDENTIAL_VERSION,
    REVIEWED_VERSION as NAMPA_RESIDENTIAL_REVIEWED_VERSION,
    residential_work_fields,
)
from .collectors.rexburg import AGENDA_URL as REXBURG_AGENDA_URL
from .collectors.eagle_reports import EXPLICIT_SINGLE_FAMILY_USES, source_link as eagle_report_link
from .planning_case_evidence import attach_reviewed_planning_case_evidence

DATE_FIELDS = ('received_date', 'review_date', 'issue_date', 'closed_date')
TEXT_FIELDS = ('review_result', 'source_status', 'inspection_status')
TRACKED_FIELDS = ('stage', 'received_date', 'review_result', 'review_date', 'issued_flag',
                  'issue_date', 'closed_date', 'source_status', 'inspection_status')
BUILDING_STAGES = {'application_under_review', 'review_approved_no_issue', 'issued', 'closed', 'unknown'}
TERMINAL_DISPOSITIONS = {'closed', 'expired', 'withdrawn', 'void'}
STAGE_DATE_FIELD = {'review_approved_no_issue': 'review_date', 'issued': 'issue_date', 'closed': 'closed_date'}
MOUNTAIN = ZoneInfo('America/Boise')
ELMORE_AGENDA_PDF = r'https://elmorecounty\.org/wp-content/uploads/(?:20\d{2}/\d{2}/)?[a-zA-Z0-9._%-]+\.pdf'
ELMORE_UPCOMING_DAYS = 45
AGENDA_EVIDENCE = {
    'Valley County': r'https://www\.valleycountyid\.gov/meetingfiles/\d+/agendas/[\da-f]+\.pdf#page=[1-9]\d*',
    'Elmore County': ELMORE_AGENDA_PDF + r'#page=[1-9]\d*',
    'McCall': r'https://www\.mccall\.id\.us/AgendaCenter/ViewFile/Item/\d+\?fileID=\d+#page=[1-9]\d*',
    'Rexburg': REXBURG_AGENDA_URL,
    'Bonneville County': BONNEVILLE_AGENDA_URL,
    'Bonner County': BONNER_AGENDA_URL,
}
PARTY_ROLES = {'owner', 'developer', 'builder', 'general_contractor', 'contractor',
               'licensed_professional', 'framing_contractor', 'manufacturer', 'agency_to_notify',
               'applicant', 'architect', 'civil_engineer', 'foreman', 'landscape_architect',
               'structural_engineer', 'tenant'}
SOURCE_EVIDENCE_FIELDS = {'BP_ReceivedDate', 'BP_Building_Review_Result', 'BP_Building_Review_ResultDate',
                          'PemitIssued', 'PermitIssuedDate', 'BP_DateClosed', 'pdf_page', 'pdf_sha256', 'permit_type',
                          'application_complete_date', 'site_address', 'BP_SubType', 'BP_Classficiation',
                          'report_date_field', 'reviewed_report_date', 'report_workbook_sha256', 'report_worksheet_row',
                          'permit_subtype',
                          'assessor_filing_date', 'assessor_index_url',
                          'caldwell_report_type', 'caldwell_report_subtype', 'caldwell_reported_units',
                          'caldwell_reported_square_feet', 'caldwell_original_description',
                          'caldwell_design_review_case', 'caldwell_design_review_url',
                          'caldwell_report_description_url', 'caldwell_report_issue_url',
                          'caldwell_report_address_url', 'caldwell_report_contractor_units_url',
                          'caldwell_report_structure_as_printed', 'caldwell_report_type_url',
                          'caldwell_planning_case_date', 'caldwell_planning_description',
                          'parcel_number', 'reported_applied_date', 'reported_expiration_date',
                          'reported_case_status', 'reported_valuation', 'case_details_reviewed_at',
                          'reported_scope_of_work', 'new_building_square_feet', 'total_building_square_feet',
                          'scope_reviewed_at', 'related_design_review_case', 'related_design_review_url',
                          'related_design_review_status', 'related_design_review_attachments',
                          'related_design_review_decision_date', 'related_design_review_drawing_address',
                          'related_foundation_permit', 'related_foundation_issue_date', 'related_foundation_url'}
DETAIL_FIELDS = ('address', 'units', 'valuation')
JOBSITE_FIELDS = ('city', 'county', 'jobsite_area', 'geography_source_url')
FIELD_BASES = {'exact_opportunity_match', 'source_reported'}
ADDRESS_LENGTH = 512


def _text(value, *, max_length=240):
    if (not isinstance(value, str) or not value.strip() or len(value) > max_length
            or any(ord(char) < 32 for char in value)):
        raise ValueError('Invalid text in permit progress evidence')
    return value.strip()


def _iso_date(value, latest=None):
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
        raise ValueError('Permit progress date must be an ISO civil date')
    civil = date.fromisoformat(value)
    if latest is not None and civil > latest:
        raise ValueError('Permit progress date is later than observation')
    return value


def _timestamp(value):
    if not isinstance(value, str):
        raise ValueError('Invalid permit progress observation timestamp')
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError('Permit progress observation must have a timezone')
    return stamp.astimezone(timezone.utc)


def _source_url(value):
    if not isinstance(value, str) or len(value) > 2048 or any(ord(char) < 32 for char in value):
        raise ValueError('Invalid public permit progress source URL')
    parts = urlsplit(value)
    if parts.scheme != 'https' or not parts.hostname or parts.username is not None or parts.password is not None:
        raise ValueError('Permit progress evidence requires a public HTTPS source URL')
    return value


def _identity(state, issuer):
    if not isinstance(state, str) or not re.fullmatch(r'[A-Z]{2}', state):
        raise ValueError('Invalid permit progress issuer state')
    issuer = _text(issuer)
    if ':' in issuer:
        raise ValueError('Invalid permit progress issuer identity')
    return state, issuer


def _parties(values):
    if not isinstance(values, list):
        raise ValueError('Expected a list of permit roles')
    roles = []
    for party in values:
        if not isinstance(party, dict) or party.get('role') not in PARTY_ROLES:
            raise ValueError('Unrecognized permit role')
        roles.append(dict(name=_text(party.get('name')), role=party['role'],
                          source_role=_text(party.get('source_role')), source_url=_source_url(party.get('source_url'))))
    return roles


def _evidence(values):
    if not isinstance(values, dict):
        raise ValueError('Expected a permit evidence object')
    length_limits = {'site_address': ADDRESS_LENGTH, 'caldwell_original_description': ADDRESS_LENGTH,
                     'caldwell_planning_description': 1024, 'reported_scope_of_work': 1024,
                     'related_design_review_attachments': 1024}
    evidence = {key: _text(value, max_length=length_limits.get(key, 240))
                if value is not None else None for key, value in values.items() if key in SOURCE_EVIDENCE_FIELDS}
    if 'unit_count' in values:
        count = values['unit_count']
        if count is not None and type(count) is not int:
            raise ValueError('Invalid source unit-count evidence')
        evidence['unit_count'] = count
    if 'planning_agendas' in values:
        evidence['planning_agendas'] = _agenda_history(values['planning_agendas'])
    return evidence


def _agenda_history(values):
    if not isinstance(values, list):
        raise ValueError('Expected a list of official planning agenda observations')
    unique = {}
    for observation in values:
        if not isinstance(observation, dict):
            raise ValueError('Unexpected official planning agenda observation')
        day = _iso_date(observation.get('meeting_date'))
        link = _source_url(observation.get('source_url'))
        html_agendas = re.fullmatch(REXBURG_AGENDA_URL, link) or re.fullmatch(BONNEVILLE_AGENDA_URL, link)
        field = 'content_sha256' if html_agendas else 'pdf_sha256'
        digest = observation.get(field)
        if set(observation) != {'meeting_date', 'source_url', field}:
            raise ValueError('Unexpected official planning agenda observation')
        if (day is None or not isinstance(digest, str) or not re.fullmatch(r'[\da-f]{64}', digest)
                or not any(re.fullmatch(pattern, link) for pattern in AGENDA_EVIDENCE.values())):
            raise ValueError('Invalid date, fingerprint or evidence URL for an official planning agenda observation')
        unique[(day, link, digest)] = {'meeting_date': day, 'source_url': link, field: digest}
    return [unique[key] for key in sorted(unique)]


def _optional_fields(row):
    details = {}
    for field in ('address', 'city', 'county', 'jobsite_area'):
        value = row.get(field)
        if isinstance(value, str) and not value.strip():
            continue
        if value is not None:
            limit = ADDRESS_LENGTH if field == 'address' else 240
            details[field] = _text(value, max_length=limit)
    if (url := row.get('geography_source_url')) is not None:
        details['geography_source_url'] = _source_url(url)
    if (units := row.get('units')) is not None:
        if type(units) is not int or units < 0:
            raise ValueError('Invalid normalized permit units')
        details['units'] = units
    if (valuation := row.get('valuation')) is not None:
        if type(valuation) is not int and (type(valuation) is not float or not isfinite(valuation)):
            raise ValueError('Invalid normalized permit valuation')
        details['valuation'] = valuation

    evidence = row.get('field_evidence', {})
    if not isinstance(evidence, dict):
        raise ValueError('Invalid permit field evidence')
    validated = {}
    for field, value in evidence.items():
        if field not in DETAIL_FIELDS or field not in details or not isinstance(value, dict):
            raise ValueError('Unexpected permit field evidence')
        basis = value.get('basis')
        if not isinstance(basis, str) or basis not in FIELD_BASES:
            raise ValueError('Unrecognized permit field evidence basis')
        validated[field] = {
            'source_name': _text(value.get('source_name')),
            'source_url': _source_url(value.get('source_url')),
            'basis': basis,
        }
    if validated:
        details['field_evidence'] = validated
    return details


def _observed_detail_evidence(row):
    evidence = dict(row.get('field_evidence', {}))
    for field in DETAIL_FIELDS:
        if field in row and field not in evidence:
            evidence[field] = {'source_name': row['source_name'], 'source_url': row['source_url'],
                               'basis': 'source_reported'}
    return evidence


def _work_fields(row):
    if row['state'] != 'ID' or row['record_kind'] != 'building_permit':
        return {}
    issuer, version = row['issuer'], row['progress_evidence_version']
    if ((issuer, version) == (KOOTENAI_ISSUER, WEEKLY_VERSION) and row['issued_flag'] is True and row['issue_date']
            and re.fullmatch(r'https://kcgov\.us/Archive/ViewFile/Item/\d+#page=[1-9]\d*', row['source_url'])):
        if use := weekly_use(row['source_evidence'], row['project_name']):
            return {'building_subtype': use, 'work_scope': 'new_construction'}
    if ((issuer, version) == (CDA, CDA_REVIEWED) and row['issued_flag'] is True and row['issue_date']
            and row['source_url'] == CDA_CASE + row['permit_id']):
        if use := coeur_reviewed_use(row['source_evidence'].get('permit_subtype'), row['project_name']):
            return {'building_subtype': use, 'work_scope': 'new_construction'}
    if ((issuer, version) == (CDA, CDA_VERSION) and row['issued_flag'] is True and row['issue_date']
            and row['source_url'] == CDA_CASE + row['permit_id']
            and CDA_PROJECT.fullmatch(row['project_name'] or '')
            and row['source_evidence'].get('permit_subtype') == 'Single-Family'):
        return {'building_subtype': 'single_family', 'work_scope': 'new_construction'}
    if version == CITY_ROLE_VERSION and row['issued_flag'] is True and row['issue_date']:
        if use := city_reported_use(issuer, row['source_url'], row['source_evidence'].get('permit_type')):
            return {'building_subtype': use, 'work_scope': 'new_construction'}
    if ((issuer, version) == ('Moscow', MOSCOW_VERSION) and row['issued_flag'] is True and row['issue_date']
            and MOSCOW_REPORT.fullmatch(row['source_url'])):
        if use := MOSCOW_WORK.get(row['source_evidence'].get('permit_type')):
            return {'building_subtype': use, 'work_scope': 'new_construction'}
    if (issuer, version) == ('Canyon County', 'canyon-tracker-v1'):
        evidence = row['source_evidence']
        return classify_canyon_work(row['project_name'], evidence.get('BP_SubType'), evidence.get('BP_Classficiation'))
    if (issuer, version) == ('Nampa', NAMPA_RESIDENTIAL_VERSION) and row['issue_date']:
        return residential_work_fields(row['project_name'])
    if ((issuer, version) == ('Nampa', NAMPA_RESIDENTIAL_REVIEWED_VERSION)
            and row['source_evidence'].get('permit_type') == 'New single-family dwelling'):
        return {'building_subtype': 'single_family', 'work_scope': 'new_construction'}
    if (issuer, version) == (KOOTENAI_ISSUER, KOOTENAI_DAILY_VERSION) and row['source_url'] == KOOTENAI_PORTAL:
        evidence = row['source_evidence']
        if use := new_building_use(evidence.get('permit_type'), evidence.get('permit_subtype'), row['project_name'] or ''):
            return {'building_subtype': use, 'work_scope': 'new_construction'}
    if ((issuer, version) == (KOOTENAI_ISSUER, KOOTENAI_REVIEWED_VERSION)
            and row['source_url'] == KOOTENAI_PORTAL
            and row['source_evidence'].get('permit_subtype') == KOOTENAI_NEW_DWELLING):
        return {'building_subtype': 'single_family', 'work_scope': 'new_construction'}
    if (issuer, version) == ('Eagle', 'eagle-weekly-report-v1') and eagle_report_link(row['source_url']):
        evidence = row['source_evidence']
        if (row['project_name'] == 'New Home'
                and evidence.get('permit_type') == 'New single-family dwelling'
                and evidence.get('permit_subtype') in EXPLICIT_SINGLE_FAMILY_USES):
            return {'building_subtype': 'single_family', 'work_scope': 'new_construction'}
    if issuer == 'Caldwell' and (
        (version == 'caldwell-reviewed-v1'
         and row['source_url'] in {f'{CALDWELL_REPORT_URL}#page={page}' for page in (1, 16, 17, 18)})
        or (version == 'caldwell-reviewed-edition-v1' and reviewed_edition_pdf(row['source_url'], with_page=True))
    ):
        evidence = row['source_evidence']
        if evidence.get('caldwell_report_type'):
            permit_type = (evidence['caldwell_report_type'], evidence['caldwell_report_subtype'])
            scope = None
            if version == 'caldwell-reviewed-edition-v1':
                scope = reviewed_commercial_design_scope(permit_type, evidence.get('caldwell_design_review_case'),
                                                         evidence.get('caldwell_design_review_url'))
            if scope is None:
                scope = reviewed_secondary_use_and_work(*permit_type, evidence.get('permit_type'),
                                                        evidence['caldwell_original_description'])
            if scope:
                return {'building_subtype': scope[0], 'work_scope': scope[1]}
        else:
            edition = next((name for name, source in SIX_PANEL_EDITIONS.items()
                            if row['source_url'].startswith(source['report_url'] + '#page=')
                            and evidence.get('pdf_sha256') == source['report_sha256']), None)
            if use := reviewed_new_residential_use(
                    row['project_name'], evidence.get('permit_type'), edition=edition):
                return {'building_subtype': use, 'work_scope': 'new_construction'}
    return {}


def _permit(row, today):
    if not isinstance(row, dict):
        raise ValueError('Expected a permit progress record')
    state, issuer = _identity(row.get('state'), row.get('issuer'))
    number = _text(row.get('permit_id'))
    kind, stage = _text(row.get('record_kind')), _text(row.get('stage'))
    if not (kind == 'planning' and stage == 'planning' or kind == 'building_permit' and stage in BUILDING_STAGES):
        raise ValueError('Unrecognized permit progress kind or stage')
    result = {'key': f'{state}:{issuer}:{number}'.upper(), 'state': state, 'issuer': issuer,
              'permit_id': number, 'record_kind': kind, 'stage': stage}
    for field in DATE_FIELDS:
        result[field] = _iso_date(row.get(field), today)
    for field in TEXT_FIELDS:
        value = row.get(field)
        result[field] = _text(value) if value is not None else None
    flag = row.get('issued_flag')
    if flag is not None and type(flag) is not bool:
        raise ValueError('Permit progress issue flag must be true, false, or null')
    result['issued_flag'] = flag
    result['source_url'] = _source_url(row.get('source_url'))
    status_url = row.get('source_status_url') or result['source_url']
    result['source_status_url'] = _source_url(status_url) if result['source_status'] is not None else None
    disposition = row.get('source_disposition')
    result['source_disposition'] = _text(disposition) if disposition is not None else None
    result['project_name'] = _text(row['project_name']) if row.get('project_name') is not None else None
    result['named_parties'] = _parties(row.get('named_parties', []))
    result['source_evidence'] = _evidence(row.get('source_evidence', {}))
    if 'caldwell_planning_case_date' in result['source_evidence']:
        if kind != 'planning' or issuer != 'Caldwell':
            raise ValueError('Caldwell case dates belong only to City planning records')
        _iso_date(result['source_evidence']['caldwell_planning_case_date'], today)
    if 'application_complete_date' in result['source_evidence']:
        _iso_date(result['source_evidence']['application_complete_date'], today)
    if 'planning_agendas' in result['source_evidence']:
        if kind != 'planning' or issuer not in AGENDA_EVIDENCE:
            raise ValueError('Planning agenda evidence belongs only to supported planning cases')
        latest_agenda_date = today + timedelta(days=ELMORE_UPCOMING_DAYS) if issuer == 'Elmore County' else today
        for document in result['source_evidence']['planning_agendas']:
            if not re.fullmatch(AGENDA_EVIDENCE[issuer], document['source_url']):
                raise ValueError('Planning agenda evidence URL does not belong to its issuer')
            _iso_date(document['meeting_date'], latest_agenda_date)
    conflicts = row.get('evidence_conflicts', [])
    if not isinstance(conflicts, list):
        raise ValueError('Expected a list of permit evidence conflicts')
    result['evidence_conflicts'] = sorted({_text(value) for value in conflicts})
    version = row.get('progress_evidence_version')
    result['progress_evidence_version'] = _text(version) if version is not None else None
    result.update(_optional_fields(row))
    result.update(_work_fields(result))
    attach_reviewed_planning_case_evidence(result)
    return result


def _event_date(field, row):
    if field in DATE_FIELDS:
        return row[field]
    if field == 'review_result':
        return row['review_date']
    if field == 'issued_flag' and row[field] is True:
        return row['issue_date']
    if field == 'stage':
        return row.get(STAGE_DATE_FIELD.get(row['stage']))
    return None


def _verified_event(old, row, stored, now):
    if (old.get('progress_evidence_version') != row['progress_evidence_version'] or
            old['source_name'] != row['source_name'] or old['evidence_conflicts'] or stored['evidence_conflicts']):
        return None
    previous, stage = old['stage'], stored['stage']
    if previous == stage or row['stage'] != stage:
        return None
    approved = (stage == 'review_approved_no_issue' and previous == 'application_under_review' and
                (row['review_result'] or '').casefold() == 'approved')
    issued = (stage == 'issued' and previous in {'application_under_review', 'review_approved_no_issue'} and
              not (old['issued_flag'] is True or old['issue_date']) and
              (row['issued_flag'] is True or row['issue_date'] is not None))
    closed = (stage == 'closed' and previous in {'issued', 'review_approved_no_issue', 'application_under_review'} and
              row['source_disposition'] in TERMINAL_DISPOSITIONS and
              row['source_disposition'] != old['source_disposition'])
    if not (approved or issued or closed):
        return None
    official_date = _event_date('stage', row)
    baseline_date = _timestamp(old['last_observed_at']).astimezone(MOUNTAIN).date()
    if official_date is not None and date.fromisoformat(official_date) < baseline_date:
        return None  # A newly supplied historical fact updates the record, not observed progress.
    evidence_url = row['source_status_url'] or row['source_url']
    identity = [row['key'], 'stage', previous, stage, now, official_date, row['source_name']]
    event_id = sha256(json.dumps(identity, ensure_ascii=False).encode('utf-8')).hexdigest()
    return dict(event_id=event_id, field='stage', previous_value=previous, new_value=stage,
                observed_at=now, event_date=official_date, source_url=evidence_url, source_name=row['source_name'],
                source_status=row['source_status'], source_evidence=row['source_evidence'], verified=True)


def _refresh_row(old, row, now, *, complete):
    if old is None:
        stored = {**row, 'first_observed_at': now, 'last_observed_at': now, 'changes': []}
        if evidence := _observed_detail_evidence(row):
            stored['field_evidence'] = evidence
        return stored
    if old['record_kind'] != row['record_kind']:
        raise ValueError('Permit progress identity changed between a planning record and a building permit')
    if _timestamp(now) < _timestamp(old['last_observed_at']):
        return old

    stored = {**old, 'last_observed_at': now, 'source_url': row['source_url'], 'source_name': row['source_name']}
    for field in ('project_name', 'named_parties'):
        if row[field]:
            stored[field] = row[field]
    if row['source_evidence'] or row['source_name'] != old['source_name']:
        stored['source_evidence'] = row['source_evidence']
    stored['evidence_conflicts'] = row['evidence_conflicts']
    stored['progress_evidence_version'] = row['progress_evidence_version']
    for field in TRACKED_FIELDS:
        if row[field] is not None and not (field == 'inspection_status' and row[field] == 'unknown'):
            stored[field] = row[field]
    if row['source_status'] is not None:
        stored['source_status_url'] = row['source_status_url']
    incoming_agendas = row['source_evidence'].get('planning_agendas')
    prior_agendas = old['source_evidence'].get('planning_agendas')
    if incoming_agendas and prior_agendas:
        stored['source_evidence'] = {**stored['source_evidence'],
                                     'planning_agendas': _agenda_history(prior_agendas + incoming_agendas)}
        if prior_agendas[-1]['meeting_date'] > incoming_agendas[-1]['meeting_date']:
            for field in ('source_status', 'source_status_url', 'source_url', 'project_name'):
                stored[field] = old[field]
    if row['progress_evidence_version'] and old['issue_date'] and row['issue_date'] not in (None, old['issue_date']):
        stored['issue_date'] = old['issue_date']
        stored['evidence_conflicts'] = sorted({*stored['evidence_conflicts'], 'Official issue date differs between observations'})
    if not old['issue_date'] or row['issue_date'] in (None, old['issue_date']):
        stored.update({field: row[field] for field in (*DETAIL_FIELDS, *JOBSITE_FIELDS) if field in row})
        if evidence := _observed_detail_evidence(row):
            stored['field_evidence'] = {**old.get('field_evidence', {}), **evidence}
    if stored['review_result'] != old['review_result']:
        stored['review_date'] = row['review_date']
    disposition = row['source_disposition']
    if disposition is not None:
        stored['source_disposition'] = disposition
    reopened = (disposition == 'active' and old['source_disposition'] in TERMINAL_DISPOSITIONS
                and row['source_name'] == old['source_name'])
    # Upstream rolling views can hide earlier verified evidence. Preserve the
    # attained stage unless the source reports a different current disposition.
    if reopened and (stored['issued_flag'] is True or stored['issue_date']):
        stored['stage'] = 'issued'
    elif reopened or disposition in TERMINAL_DISPOSITIONS:
        stored['stage'] = row['stage']
    elif (row['stage'] == 'unknown' or old['stage'] == 'closed'
          or (old['stage'] == 'issued' and row['stage'] not in {'issued', 'closed'})):
        stored['stage'] = old['stage']
    if row['progress_evidence_version'] is not None:
        change = _verified_event(old, row, stored, now) if complete else None
        changes = [change] if change is not None else []
    else:
        changes = [dict(field=field, previous_value=old[field], new_value=stored[field], observed_at=now,
                        event_date=None if reopened and field == 'stage' else _event_date(field, row))
                   for field in TRACKED_FIELDS if old[field] != stored[field]]
    stored['changes'] = old['changes'] + changes
    for field in ('building_subtype', 'work_scope'):
        stored.pop(field, None)
    stored.update(_work_fields(stored))
    attach_reviewed_planning_case_evidence(stored)
    return stored


class PermitProgress:
    def __init__(self):
        self.permits = {}
        self.sources = {}
        self.saved_new_construction = set()

    @classmethod
    def load(cls, path):
        ledger = cls()
        if not path.exists():
            return ledger
        data = json.loads(path.read_text(encoding='utf-8'))
        if (not isinstance(data, dict) or not isinstance(data.get('permits'), list)
                or not isinstance(data.get('sources'), list)):
            raise ValueError('Invalid permit progress ledger')
        for record in data['permits']:
            if not isinstance(record, dict):
                raise ValueError('Invalid permit progress ledger record')
            stamp = _timestamp(record.get('last_observed_at'))
            row = _permit(record, stamp.date())
            key = row['key']
            if key != record.get('key') or key in ledger.permits or not isinstance(record.get('changes'), list):
                raise ValueError('Invalid or duplicate permit progress ledger identity')
            # A prior publication is only a retention prerequisite. Recheck
            # the exact GIS evidence after all current observations.
            if (record.get('work_scope') == 'new_construction' and row.get('address')
                    and row['issuer'] in {'Meridian', 'Idaho Falls'}
                    and row.get('field_evidence', {}).get('address', {}).get('basis') == 'source_reported'):
                ledger.saved_new_construction.add(key)
            name = record.get('source_name')
            first = record.get('first_observed_at')
            if first and _timestamp(first) > stamp:
                raise ValueError('Permit was first observed after its last observation')
            ledger.permits[key] = {**row, 'first_observed_at': _timestamp(first).isoformat() if first else None,
                                   'last_observed_at': stamp.isoformat(), 'changes': record['changes'],
                                   'source_name': _text(name) if name is not None else None}
        for record in data['sources']:
            if not isinstance(record, dict):
                raise ValueError('Invalid permit progress ledger source')
            state, issuer = _identity(record.get('state'), record.get('issuer'))
            name = _text(record.get('source_name'))
            key = state, issuer.upper(), name
            success = record.get('last_successful_refresh')
            if key in ledger.sources:
                raise ValueError('Duplicate permit progress ledger source')
            ledger.sources[key] = dict(state=state, issuer=issuer, source_name=name,
                source_url=_source_url(record.get('source_url')),
                last_successful_refresh=_timestamp(success).isoformat() if success is not None else None,
                latest_date_covered=_iso_date(record.get('latest_date_covered')),
                latest_official_record_date=_iso_date(record.get('latest_official_record_date')),
                coverage_start=_iso_date(record.get('coverage_start')),
                coverage_end=_iso_date(record.get('coverage_end')))
        sources_by_issuer = {}
        for state, issuer, source_name in ledger.sources:
            sources_by_issuer.setdefault((state, issuer), []).append(source_name)
        for row in ledger.permits.values():
            names = sources_by_issuer.get((row['state'], row['issuer'].upper()), [])
            if row['source_name'] is None and len(names) == 1:
                row['source_name'] = names[0]
        return ledger

    def observe(self, source_name, source_url, rows, observed_at, *, complete=False, coverage_end=None,
                coverage_start=None, latest_official_record_date=None, default_issuer=None):
        if not isinstance(rows, list) or type(complete) is not bool:
            raise ValueError('Invalid permit progress batch')
        source_name, source_url = _text(source_name), _source_url(source_url)
        stamp = _timestamp(observed_at)
        now = stamp.isoformat()
        end = _iso_date(coverage_end, stamp.date()) if complete else None
        start = _iso_date(coverage_start, stamp.date()) if complete else None
        official = _iso_date(latest_official_record_date, stamp.date())
        if start is not None and (end is None or start > end):
            raise ValueError('Invalid explicit permit coverage interval')
        observed = {}
        groups = {}
        for record in rows:
            row = _permit(record, stamp.date())
            row['source_name'] = source_name
            key = row['key']
            if key in observed and observed[key] != row:
                raise ValueError('Conflicting permit progress rows in one source batch')
            observed[key] = row
            source_key = row['state'], row['issuer'].upper(), source_name
            groups.setdefault(source_key, []).append(row)
        if complete and not rows and default_issuer is not None:
            state, issuer = _identity(*default_issuer)
            groups[(state, issuer.upper(), source_name)] = []

        pending_permits = {key: _refresh_row(self.permits.get(key), row, now, complete=complete)
                           for key, row in observed.items()}
        pending_sources = {}
        # A successful City archive refresh expands the existing source. An offline
        # replay or failed collection must leave all prior labels and rows alone.
        monthly = ('ID', 'TWIN FALLS', TWIN_FALLS_MONTHLY)
        legacy = ('ID', 'TWIN FALLS', 'Twin Falls monthly issued detached-dwelling reports')
        rename = monthly in groups and legacy in self.sources
        if rename and (not complete or monthly in self.sources):
            raise ValueError('Cannot reconcile Twin Falls monthly report history')
        for key, group in groups.items():
            old = self.sources.get(legacy if rename and key == monthly else key, {})
            issuer = old.get('issuer') or (group[0]['issuer'] if group else default_issuer[1])
            observed_dates = [row[field] for row in group for field in DATE_FIELDS if row[field] is not None]
            latest_official = max(filter(None, [*observed_dates, official, old.get('latest_official_record_date')]),
                                  default=None)
            newest = max(filter(None, [*(observed_dates if complete else ()), end]), default=None)
            previous_end = old.get('latest_date_covered')
            coverage_url = source_url
            if previous_end is not None and (newest is None or newest < previous_end):
                newest, coverage_url = previous_end, old['source_url']
            last_success = old.get('last_successful_refresh')
            interval_start, interval_end = old.get('coverage_start'), old.get('coverage_end')
            if complete and (last_success is None or stamp >= _timestamp(last_success)):
                last_success = now
                if start is not None and (interval_end is None or end >= interval_end):
                    interval_start, interval_end = start, end
            pending_sources[key] = dict(state=key[0], issuer=issuer, source_name=source_name, source_url=coverage_url,
                last_successful_refresh=last_success, latest_date_covered=newest, latest_official_record_date=latest_official,
                coverage_start=interval_start, coverage_end=interval_end)

        if rename:
            del self.sources[legacy]
            for key, previous in self.permits.items():
                if ((previous['state'], previous['issuer'].upper(), previous['source_name']) == legacy
                        and key not in pending_permits):
                    pending_permits[key] = {**previous, 'source_name': TWIN_FALLS_MONTHLY}
        self.permits.update(pending_permits)
        self.sources.update(pending_sources)

    def save(self, canonical, public):
        payload = {'sources': [self.sources[key] for key in sorted(self.sources)],
                   'permits': [self.permits[key] for key in sorted(self.permits)]}
        data = (json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + '\n').encode('utf-8')
        if self.permits or self.sources or canonical.exists():
            _replace(canonical, data)
        _replace(public, data)


def _replace(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        destination = Path(temporary.name)
    try:
        destination.write_bytes(data)
        destination.replace(path)
    finally:
        destination.unlink(missing_ok=True)
