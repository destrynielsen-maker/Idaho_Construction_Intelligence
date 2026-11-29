"""Build a private field brief from public snapshots and a caller-supplied register.

The register contains branches ({id, label}) and relationships with branch_id,
company_id, company_name, evidence, verified_on and source_identities. Each
source identity has issuer, role, name, evidence and verified_on. Use the exact
public spelling and role for each identity, with a separate verified identity
for any alias. Dates are ISO civil dates. The evidence is a reference that the
branch operator can verify. Set is_test_fixture to true for invented branch
relationships. Write the returned private brief only to an authorized location.
"""

import argparse
import json
import re
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo


MOUNTAIN = ZoneInfo('America/Boise')
ISSUERS = ('Canyon County', 'Boise', 'Nampa')
STAGES = {
    'application_under_review': 'Application under review',
    'review_approved_no_issue': 'Building review approved, issuance not recorded',
    'issued': 'Issued',
    'closed': 'Closed',
}
SECTIONS = {
    'recent_official': 'Recent official activity',
    'newly_discovered_older': 'Newly discovered older activity',
    'observed_change_unknown_date': 'Newly observed changes with unknown official dates',
}
QUESTIONS = {
    'application_under_review': 'Who controls the specification, and is it still open?',
    'review_approved_no_issue': 'When is the buying window, and who makes the purchasing decision?',
    'issued': 'Is the package already committed? If so, which lot or phase is next?',
    'closed': 'Which upcoming lot or phase should we discuss?',
}


def _civil(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        number = datetime.fromisoformat(value)
        return number.astimezone(timezone.utc) if number.tzinfo is not None else None
    except ValueError:
        return None


def _label(value):
    return ' '.join(value.split()) if isinstance(value, str) else ''


def _url(value):
    if not isinstance(value, str) or any(char.isspace() or char in '<>' for char in value):
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if parts.scheme == 'https' and parts.hostname and not parts.username and not parts.password:
        return value
    return None


def _rows(document, key):
    rows = document.get(key) if isinstance(document, dict) else None
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError(f'Expected a {key} array of records')
    return rows


def _verified(record, cutoff):
    verified_on = _civil(record.get('verified_on'))
    return bool(_label(record.get('evidence')) and verified_on and verified_on <= cutoff.date())


def _branch_matches(register, branch_id, cutoff):
    branches = [branch for branch in _rows(register, 'branches') if branch.get('id') == branch_id]
    if len(branches) != 1 or not _label(branches[0].get('label')):
        raise ValueError('Expected one exact branch ID in the private register')

    by_identity = {}
    verified_relationships = 0
    relationships = _rows(register, 'relationships')
    for relationship in relationships:
        if relationship.get('branch_id') != branch_id or not _verified(relationship, cutoff):
            continue
        company_id = _label(relationship.get('company_id'))
        if not company_id or not _label(relationship.get('company_name')):
            raise ValueError('A verified relationship requires a company ID and name')
        verified_relationships += 1
        for identity in _rows(relationship, 'source_identities'):
            issuer, role, name = (identity.get(field) for field in ('issuer', 'role', 'name'))
            if issuer not in ISSUERS or not _label(role) or not _label(name) or not _verified(identity, cutoff):
                continue
            # Keep legal suffixes and punctuation. Any source spelling variant
            # requires its own evidence-backed identity in the register.
            key = (issuer, role, name.strip())
            by_identity.setdefault(key, {})[company_id] = (relationship, identity)
    return branches[0]['label'], verified_relationships, by_identity


def _activity(permit, changes, start, cutoff):
    events = []
    for change in changes:
        before, after = change.get('previous_value'), change.get('new_value')
        observed = _timestamp(change.get('observed_at'))
        official = _civil(change.get('event_date'))
        source = _url(change.get('source_url'))
        if (change.get('verified') is not True or change.get('field') != 'stage'
                or not isinstance(before, str) or not isinstance(after, str)
                or before not in STAGES or after not in STAGES
                or before == after or not source or observed is None or observed > cutoff):
            continue
        observed_day = observed.astimezone(MOUNTAIN).date()
        if change.get('event_date') is None and observed >= start:
            section = 'observed_change_unknown_date'
        elif official is not None and start.date() <= official <= observed_day:
            section = 'recent_official'
        elif official is not None and official < start.date() and observed >= start:
            section = 'newly_discovered_older'
        else:
            continue
        events.append((section, f'{STAGES[before]} → {STAGES[after]}', official, observed, source, after))

    first = _timestamp(permit.get('first_observed_at'))
    last = _timestamp(permit.get('last_observed_at'))
    source = _url(permit.get('source_url'))
    if events:
        return sorted(set(events), key=lambda event: (event[3], event[1], event[4])), True
    if not source or (last is not None and last > cutoff):
        return [], False

    stage = permit.get('stage')
    facts = []
    if permit.get('issued_flag') is True and stage in {'issued', 'closed'}:
        facts.append(('issue_date', 'Permit issued', 'issued'))
    if stage == 'review_approved_no_issue' and _label(permit.get('review_result')).casefold() == 'approved':
        facts.append(('review_date', 'Building review approved', stage))
    if stage in {'application_under_review', 'review_approved_no_issue', 'issued', 'closed'}:
        facts.append(('received_date', 'Application received', stage))
    older = []
    for field, description, milestone_stage in facts:
        official = _civil(permit.get(field))
        if official is None:
            continue
        observed = next((value for value in (first, last) if value and value <= cutoff
                         and official <= value.astimezone(MOUNTAIN).date()), None)
        if observed and official >= start.date():
            return [('recent_official', f'{description} (source-reported milestone)', official, observed,
                     source, milestone_stage)], False
        if observed is not None and observed == first and start <= first <= cutoff and not older:
            older = [('newly_discovered_older', f'{description} (source-reported milestone)', official, observed,
                      source, milestone_stage)]
    return older, False


def _coverage(sources, start, cutoff):
    health = []
    for issuer in ISSUERS:
        rows = [source for source in sources if source.get('state') == 'ID' and source.get('issuer') == issuer
                and source.get('record_kind') != 'planning'
                and source.get('source_name') != 'Boise Development Tracker']
        if not rows:
            health.append((issuer, False, 'No building-permit source health available.', None))
        for row in rows:
            lower, upper = (_civil(row.get(key)) for key in ('coverage_start', 'coverage_end'))
            refreshed = _timestamp(row.get('last_successful_refresh'))
            status = _label(row.get('status')) or 'Unknown'
            complete = bool(status in {'ok', 'success', 'successful'} and lower and upper
                            and lower <= start.date() <= cutoff.date() <= upper
                            and refreshed and start <= refreshed <= cutoff)
            coverage = f'{lower or "Unknown"} through {upper or "Unknown"}'
            last_success = refreshed.astimezone(MOUNTAIN).isoformat() if refreshed else 'Unknown'
            attempted = _timestamp(row.get('last_attempt_at'))
            last_attempt = attempted.astimezone(MOUNTAIN).isoformat() if attempted else 'Unknown'
            latest = _civil(row.get('latest_official_record_date')) or 'Unknown'
            limitation = _label(row.get('limitation')) or 'Unknown'
            name = _label(row.get('source_name')) or issuer
            health.append((name, complete, f'{status.title()}. Coverage {coverage}. Latest official record '
                           f'{latest}. Last attempt {last_attempt}. Last successful refresh {last_success}. '
                           f'Limitation · {limitation}.', _url(row.get('source_url'))))
    return health


def _escape(value):
    return re.sub(r'([\\`*_{}\[\]<>|])', r'\\\1', _label(str(value)))


def render_brief(permits, events, sources, register, branch_id, as_of):
    """Return Markdown. No private files are written and no network calls are made."""
    cutoff_instant = _timestamp(as_of)
    if cutoff_instant is None:
        raise ValueError('Supply a cutoff with an explicit UTC offset')
    cutoff = cutoff_instant.astimezone(MOUNTAIN)
    start = datetime.combine(cutoff.date() - timedelta(days=6), time.min, MOUNTAIN)
    branch, verified_relationships, matches = _branch_matches(register, branch_id, cutoff)
    health = _coverage(_rows(sources, 'source_health'), start, cutoff)
    changes = {}
    for event in _rows(events, 'events'):
        if isinstance(event.get('permit_key'), str):
            changes.setdefault(event['permit_key'], []).append(event)

    sections = {section: [] for section in SECTIONS}
    unavailable_roles = 0
    ambiguous_roles = 0
    permits_seen = set()
    withheld_conflicts = set()
    for permit in _rows(permits, 'permits'):
        issuer, key = permit.get('issuer'), permit.get('key')
        if permit.get('state') != 'ID' or issuer not in ISSUERS or permit.get('record_kind') != 'building_permit':
            continue
        if not isinstance(key, str) or not key or key in permits_seen or not _label(permit.get('permit_id')):
            raise ValueError('Expected one stable identity per building permit')
        permits_seen.add(key)
        activity, verified_events = _activity(permit, changes.get(key, []), start, cutoff)
        if not activity:
            continue
        withhold = bool(permit.get('evidence_conflicts')) and not verified_events
        parties = [party for party in _rows(permit, 'named_parties') if _label(party.get('role'))
                   and _label(party.get('source_role')) and _label(party.get('name')) and _url(party.get('source_url'))]
        latest_observation = _timestamp(permit.get('last_observed_at'))
        if latest_observation is not None and latest_observation > cutoff:
            parties = []
        if not parties:
            unavailable_roles += 1
        matched = set()
        for party in parties:
            party_key = (issuer, party['role'], party['name'].strip())
            candidates = matches.get(party_key, {})
            if len(candidates) > 1:
                ambiguous_roles += 1
            if len(candidates) != 1:
                continue
            if withhold:
                withheld_conflicts.add(key)
                continue
            company, (relationship, identity) = next(iter(candidates.items()))
            if (company, party['role']) in matched:
                continue
            matched.add((company, party['role']))
            for section in dict.fromkeys(event[0] for event in activity):
                sections[section].append((permit, party, relationship, identity,
                                          [event for event in activity if event[0] == section]))

    synthetic = register.get('is_test_fixture') is True
    lines = ['# Scout branch brief', '', f'**Branch** {_escape(branch)}',
             f'**Mountain Time cutoff** {cutoff.isoformat()}', f'**Window start** {start.isoformat()}',
             'The window includes seven Mountain calendar dates through the cutoff.']
    if synthetic:
        lines[2:2] = ['**SYNTHETIC TEST FIXTURE · no real branch or customer relationship**', '']
    if not verified_relationships:
        lines.append('No verified relationships are available for matching to this specific branch.')
    elif not matches:
        lines.append('Verified branch relationships are available, but the company identity evidence needed for '
                     'permit matching is missing.')
    elif not any(sections.values()):
        if all(row[1] for row in health) and not unavailable_roles and not ambiguous_roles and not withheld_conflicts:
            lines.append('No qualifying activity found in the successfully refreshed sources.')
        else:
            lines.append('No verified branch matches were found in the data available for this window.')
    if not all(row[1] for row in health):
        lines.append('Coverage is incomplete for one or more building-permit sources.')
    if unavailable_roles:
        lines.append(f'Company and role evidence is unavailable for {unavailable_roles} activity record(s).')
    if ambiguous_roles:
        lines.append(f'Company identity is ambiguous for {ambiguous_roles} named role(s).')
    if withheld_conflicts:
        lines.append(f'Withheld source-reported activity for {len(withheld_conflicts)} branch-matched permit(s) '
                     'with conflicting official evidence.')

    asked = set()
    for section, title in SECTIONS.items():
        if not sections[section]:
            continue
        lines.extend(['', f'## {title}'])
        sections[section].sort(key=lambda item: max(event[3] for event in item[4]), reverse=True)
        for permit, party, relationship, identity, activity in sections[section]:
            project = _label(permit.get('project_name')) or 'Unknown project'
            role = party['role'].replace('_', ' ')
            lines.extend([
                '', f'- **{_escape(relationship["company_name"])}** · {_escape(role)} · {_escape(project)} · '
                    f'{_escape(permit["issuer"])} `{_escape(permit["permit_id"])}`',
                f'  - Permit names {_escape(party["name"])} as {_escape(party["source_role"])}. '
                f'[Company-role source](<{party["source_url"]}>)',
                f'  - Company match verified {identity["verified_on"]}. {_escape(identity["evidence"])}',
                f'  - Branch relationship verified {relationship["verified_on"]}. {_escape(relationship["evidence"])}',
            ])
            for _, description, official, observed, source, _ in activity:
                lines.append(f'  - {description}. Official date {official or "Unknown"}. '
                             f'Observed {observed.astimezone(MOUNTAIN).isoformat()}. [Permit evidence](<{source}>)')
            opportunity = (permit['key'], relationship['company_id'])
            if opportunity not in asked:
                asked.add(opportunity)
                lines.append('  - Purchasing decision-maker, specification decision-maker, product specification, '
                             'and buying window are Unknown.')
                lines.append(f'  - **Ask** {QUESTIONS[activity[-1][-1]]}')

    lines.extend(['', '## Source coverage', ''])
    for source, _, detail, url in health:
        label = f'[{_escape(source)}](<{url}>)' if url else _escape(source)
        lines.append(f'- **{label}**. {_escape(detail)}')
    return '\n'.join(lines) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--public-data', required=True, type=Path, help='Directory of captured public JSON exports')
    parser.add_argument('--register', required=True, type=Path, help='Private relationship JSON outside this checkout')
    parser.add_argument('--branch-id', required=True, help='Exact private branch ID')
    parser.add_argument('--as-of', required=True, help='ISO timestamp with a UTC offset')
    args = parser.parse_args(argv)
    if args.register.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
        parser.error('Store the private register outside this checkout')
    try:
        with args.register.open(encoding='utf-8-sig') as stream:
            register = json.load(stream)
        public = []
        for name in ('permit-progress.json', 'permit-events.json', 'sources.json'):
            with (args.public_data / name).open(encoding='utf-8-sig') as stream:
                public.append(json.load(stream))
        brief = render_brief(*public, register, args.branch_id, args.as_of)
    except (OSError, UnicodeError, json.JSONDecodeError):
        parser.error('Could not read one or more input files as JSON')
    except ValueError as exc:
        parser.error(str(exc))
    print(brief, end='')


if __name__ == '__main__':
    main()
