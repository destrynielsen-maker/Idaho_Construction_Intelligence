from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
import json
import xml.etree.ElementTree as ET

from feedgen.feed import FeedGenerator

from .progress import _replace


STAGE_LABELS = {
    'planning': 'Planning case',
    'application_under_review': 'Application under review',
    'review_approved_no_issue': 'Building review approved, issuance not recorded',
    'issued': 'Issued',
    'closed': 'Closed',
    'unknown': 'Stage unknown',
}
MILESTONE_DATES = {
    'application_under_review': ('received_date', 'Official received date'),
    'review_approved_no_issue': ('review_date', 'Official building review date'),
    'issued': ('issue_date', 'Official issue date'),
    'closed': ('closed_date', 'Official closure date'),
}
MIXED_SCOPE = ('Mixed-stage construction opportunities. Items may include issued permits, '
               'applications, planning cases, and records with an unknown stage.')
ISSUED_FEED = 'verified-issued.xml'


def _stage_label(permit, progress):
    record = progress.get(permit.key, {})
    if record.get('stage') in STAGE_LABELS:
        return STAGE_LABELS[record['stage']]
    if permit.stage == 'PLANNING':
        return 'Planning case'
    if permit.stage == 'APPLICATION':
        return 'Building application'
    if (permit.status or '').strip().casefold() == 'issued':
        return 'Issued'
    return 'Stage unknown'


def _ordered(rows, score_first=False, prior=(), *, official_dates=None):
    # A stored snapshot has a different insertion order from a just-collected
    # ledger. Preserve prior GUID order for exact rank ties, including at the cap.
    positions = {key: i for i, key in enumerate(prior)}
    stable = sorted(rows, key=lambda p: (positions.get(p.key, len(positions)), p.key))
    if score_first:
        return sorted(stable, key=lambda p: (p.score, p.issued_date), reverse=True)
    if official_dates is not None:
        return sorted(stable, key=lambda p: (official_dates[p.key], p.score), reverse=True)
    return sorted(stable, key=lambda p: (p.issued_date, p.score), reverse=True)


def _publication_time(value):
    try:
        stamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return stamp.astimezone(timezone.utc) if stamp.tzinfo is not None else None


def _prior_entries(path):
    if not path.exists():
        return {}
    prior = {}
    for item in ET.parse(path).findall('./channel/item'):
        key = item.findtext('guid')
        if not key or key in prior:
            raise ValueError('Previous RSS feed contains missing or duplicate GUIDs')
        raw = item.findtext('pubDate')
        stamp = parsedate_to_datetime(raw) if raw else None
        if stamp is not None and stamp.tzinfo is None:
            raise ValueError('Previous RSS publication date has no timezone')
        prior[key] = stamp
    return prior


def _official_issue_date(row):
    if (row.get('record_kind') != 'building_permit' or row.get('stage') != 'issued'
            or row.get('issued_flag') is False or row.get('evidence_conflicts')):
        return None
    value = row.get('issue_date')
    try:
        return value if date.fromisoformat(value).isoformat() == value else None
    except (TypeError, ValueError):
        return None


def _published_time(permit, prior, publications, generated):
    if permit.key in publications:
        stamp = _publication_time(publications[permit.key])
        if stamp is None or (prior.get(permit.key) is not None and prior[permit.key] != stamp):
            raise ValueError('Stored RSS publication date conflicts with prior feed')
        return stamp
    if prior.get(permit.key) is not None:
        stamp = prior[permit.key]
    elif permit.key in prior:
        # Legacy undated items were live before this render. Use the immutable recorded
        # ledger observation when available, separately from the official milestone.
        observed = _publication_time(permit.first_seen_at)
        stamp = observed if observed is not None and observed <= generated else generated
    else:
        stamp = generated
    publications[permit.key] = stamp.astimezone(timezone.utc).isoformat()
    return stamp


def _write(path, title, rows, base_url, score_first=False, *, progress=None, description=None,
           generated=None, publications=None, official_dates=None):
    fg = FeedGenerator()
    fg.title(title)
    fg.link(href=base_url)
    fg.link(href=f'{base_url}feeds/{path.name}', rel='self')
    fg.description(description or title)
    progress = progress or {}
    generated = generated or datetime.now(timezone.utc).replace(microsecond=0)
    if publications is None:
        publications = {}
    prior = _prior_entries(path)
    ordered = _ordered(rows, score_first=score_first, prior=prior, official_dates=official_dates)[:200]
    # feedgen prepends entries, so insert in reverse to preserve the logical order.
    for p in reversed(ordered):
        value = ('Valuation not reported' if p.source_name == 'City of Nampa Civic Access' and p.valuation is None
                 else f'{p.valuation or 0:,.0f}')
        record = progress.get(p.key, {})
        milestone, date_label = MILESTONE_DATES.get(record.get('stage'), (None, None))
        milestone_date = record.get(milestone)
        item_description = f'{_stage_label(p, progress)} | {p.classification} | {p.contractor or "Contractor unknown"} | {value}'
        if milestone_date:
            item_description += f' | {date_label}: {milestone_date}'
        e = fg.add_entry()
        e.id(p.key)
        e.title(f'[{p.score}] {p.jurisdiction}: {p.project_name or p.permit_type} — {p.address}')
        e.link(href=(record.get('source_url') or p.source_url) if official_dates is not None else p.source_url)
        e.description(item_description)
        e.pubDate(_published_time(p, prior, publications, generated))
    _replace(path, fg.rss_str(pretty=True))


def write_all_feeds(directory, permits, base_url, *, progress, publication_path, generated_at):
    qualified = [p for p in permits if p.qualifies]
    generated = _publication_time(generated_at)
    if generated is None:
        raise ValueError('RSS generation requires a timezone-aware timestamp')
    history = (json.loads(publication_path.read_text(encoding='utf-8'))
               if publication_path.exists() else {})
    mixed_feeds = (
        ('new-construction.xml', 'New Construction', qualified),
        ('multifamily.xml', 'Multifamily', [p for p in qualified if p.classification == 'MULTIFAMILY']),
        ('single-family.xml', 'Single Family', [p for p in qualified if p.classification == 'SINGLE_FAMILY']),
        ('commercial.xml', 'Commercial', [p for p in qualified if p.classification == 'COMMERCIAL']),
        ('top-opportunities.xml', 'Top Opportunities', [p for p in qualified if p.score >= 35]),
    )
    for name, title, rows in mixed_feeds:
        _write(directory/name, f'Idaho {title} - Mixed Stages', rows, base_url,
               score_first=name == 'top-opportunities.xml', progress=progress, description=MIXED_SCOPE,
               generated=generated, publications=history.setdefault(name, {}))
    official_dates = {}
    for p in qualified:
        issue_date = _official_issue_date(progress.get(p.key, {}))
        if issue_date:
            official_dates[p.key] = issue_date
    issued = [p for p in qualified if p.key in official_dates]
    _write(directory/ISSUED_FEED, 'Idaho New Construction - Verified Issued Permits', issued, base_url,
           progress=progress, generated=generated, publications=history.setdefault(ISSUED_FEED, {}),
           description='Building permits with a verified issued stage and an official issue date.',
           official_dates=official_dates)
    _replace(publication_path, (json.dumps(history, indent=2, sort_keys=True) + '\n').encode('utf-8'))
