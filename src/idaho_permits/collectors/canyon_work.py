"""Conservative building-use and work-scope classification for Canyon County."""

import re


_SINGLE_FAMILY = r'(?:sfr|sfd|single family(?: residence| dwelling| home)?)'
_RESIDENTIAL_USE = rf'(?:{_SINGLE_FAMILY}|townhomes?|townhouses?|multi family|multifamily|duplex)'
_DESCRIBED_USE = (
    (re.compile(rf'^{_SINGLE_FAMILY}\b'), 'single_family'),
    (re.compile(r'^town(?:home|house)s?\b'), 'townhome'),
    (re.compile(r'^(?:multi family|multifamily|duplex)\b'), 'multifamily'),
    (re.compile(r'^residential\b'), 'residential_unspecified'),
    (re.compile(r'^commercial\b'), 'commercial'),
    (re.compile(r'^(?:(?:detached )?accessory structure|accessory dwelling|adu|guest house|'
                r'secondary (?:residence|res|home))\b'), 'accessory_other'),
)
_DESCRIBED_SCOPE = (
    (re.compile(r'^(?:demolish|demolition)\b'), 'demolition'),
    (re.compile(r'^tenant improvements?\b'), 'tenant_improvement'),
    (re.compile(r'^(?:addition|additions)\b'), 'addition'),
    (re.compile(r'^(?:remodel|remodeling|renovation|alteration|alterations|conversion)\b'), 'remodel_alteration'),
    (re.compile(r'^(?:electrical|plumbing|mechanical|solar panels?)\b'), 'trade_work'),
    (re.compile(r'^(?:detached )?accessory structure\b'), 'accessory_structure'),
)
_SUBTYPE_USE = {
    'residential': 'residential_unspecified',
    'manufactured home': 'residential_unspecified',
    'commercial': 'commercial',
}
_CLASSIFICATION_USE = {
    '101 single family residence': 'single_family',
    '105 manufactured home used': 'residential_unspecified',
    '106 manufactured home new': 'residential_unspecified',
    '214 guest house': 'accessory_other',
    '316 commercial shop': 'commercial',
    '332 commercial office': 'commercial',
    '433 accessory to residence': 'accessory_other',
    '438 garage storage carport residential': 'accessory_other',
    '434 additions alterations conversions residential': 'residential_unspecified',
}
_NONRESIDENTIAL_WORK = '437 additions alterations conversions nonresidential'
_EXISTING_BUILDING_CLASSES = {'434 additions alterations conversions residential', _NONRESIDENTIAL_WORK}
_MANUFACTURED_CLASSES = {'105 manufactured home used', '106 manufactured home new'}
_SPECIFIC_RESIDENTIAL_USES = {'single_family', 'townhome', 'multifamily'}
_ACCESSORY_CLASSES = {'433 accessory to residence', '438 garage storage carport residential'}
_USE_BEFORE_SCOPE = re.compile(rf'^(?:{_RESIDENTIAL_USE}|residential|commercial) ')
_USE_AFTER_SCOPE = re.compile(
    r'^(?:new|existing|(?:addition|remodel|renovation|alteration|demolition) (?:of|to)'
    r'(?: (?:the|a|an))?(?: existing)?) '
)
_EXPLICIT_NEW_BUILDING = re.compile(
    rf'^new (?:{_RESIDENTIAL_USE}|residential building|commercial building)\b|'
    r'^new (?:residential|commercial|construction)$'
)


def _normalized(value):
    if not isinstance(value, str):
        return ''
    return ' '.join(re.findall(r'[a-z0-9]+', value.casefold()))


def _matched_label(text, patterns):
    return next((label for pattern, label in patterns if pattern.match(text)), None)


def classify_canyon_work(description, source_subtype=None, source_classification=None):
    """Return display classifications without deriving permit stage or eligibility."""
    project = _normalized(description)
    subtype = _normalized(source_subtype)
    classification = _normalized(source_classification)
    project_subject = _USE_AFTER_SCOPE.sub('', project, count=1)
    described_use = _matched_label(project_subject, _DESCRIBED_USE)
    broad_use = _SUBTYPE_USE.get(subtype)
    classified_use = _CLASSIFICATION_USE.get(classification)
    manufactured = subtype == 'manufactured home' or classification in _MANUFACTURED_CLASSES
    if manufactured and described_use in _SPECIFIC_RESIDENTIAL_USES:
        described_use = 'residential_unspecified'

    uses = {use for use in (broad_use, classified_use, described_use) if use is not None}
    if uses & (_SPECIFIC_RESIDENTIAL_USES | {'accessory_other'}):
        uses.discard('residential_unspecified')
    if classification == _NONRESIDENTIAL_WORK and uses - {'commercial'}:
        uses.clear()
    building_subtype = next(iter(uses)) if len(uses) == 1 else 'unknown'

    work_phrase = project.removeprefix('new ')
    work_after_use = _USE_BEFORE_SCOPE.sub('', work_phrase, count=1)
    work_scope = (_matched_label(work_phrase, _DESCRIBED_SCOPE) or
                  _matched_label(work_after_use, _DESCRIBED_SCOPE))
    if (work_scope is None and _EXPLICIT_NEW_BUILDING.match(project) and not manufactured
            and classification not in _EXISTING_BUILDING_CLASSES | _ACCESSORY_CLASSES
            and classification not in {'102 move on residence', '214 guest house'}):
        work_scope = 'new_construction'
    if work_scope is None and classification in _ACCESSORY_CLASSES and building_subtype == 'accessory_other':
        work_scope = 'accessory_structure'

    return {'building_subtype': building_subtype, 'work_scope': work_scope or 'unspecified'}
