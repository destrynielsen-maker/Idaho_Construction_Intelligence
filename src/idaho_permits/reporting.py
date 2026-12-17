"""Additive reporting-only view; never mutates permit history or ranking."""
import json
from datetime import date
from pathlib import Path
from .collectors.caldwell_planning_reviewed import COLLECTOR as CALDWELL_PLANNING, SOURCE as CALDWELL_PLANNING_SOURCE
from .collectors.caldwell_reviewed import COLLECTOR as CALDWELL_REVIEWED, SOURCE as CALDWELL_REVIEWED_SOURCE
from .collectors.canyon_progress import LAYER_URL as CANYON_TRACKER, canyon_utc_civil
from .collectors.driggs import ISSUER as DRIGGS
from .collectors.fruitland_reviewed import ISSUER as FRUITLAND, SOURCE as FRUITLAND_SOURCE
from .collectors.coeur_cases import SOURCE as CDA_CASES
from .collectors.coeur_history import SOURCE as CDA_HISTORY
from .collectors.elmore_county import ISSUER as ELMORE_COUNTY
from .collectors.bonneville import ISSUER as BONNEVILLE
from .collectors.bonner_planning_reviewed import ISSUER as BONNER
from .collectors.post_falls_maplewood_reviewed import COLLECTOR as POST_FALLS_MAPLEWOOD, SOURCE as MAPLEWOOD_SOURCE
from .collectors.tetonia_pinnacle_reviewed import COLLECTOR as TETONIA_PINNACLE, SOURCE as PINNACLE_SOURCE
from .collectors.rexburg import ISSUER as REXBURG
from .collectors.idaho_falls import SOURCE as IDAHO_FALLS_SOURCE
from .collectors.ketchum import ISSUER as KETCHUM
from .collectors.kootenai_daily import SOURCE as KOOTENAI_DAILY
from .collectors.kootenai_history import SOURCE as KOOTENAI_HISTORY
from .collectors.kootenai_weekly_review import SOURCE as WEEKLY_REVIEW
from .collectors.kootenai_reviewed import COLLECTOR as KOOTENAI_REVIEWED, SOURCE as KOOTENAI_REVIEWED_SOURCE
from .collectors.mccall import ISSUER as MCCALL
from .collectors.meridian_gis import COLLECTOR as MERIDIAN_GIS_COLLECTOR
from .collectors.nampa_commercial import (
    COLLECTOR as NAMPA_COMMERCIAL_COLLECTOR, REVIEWED_COLLECTOR as NAMPA_COMMERCIAL_REVIEWED,
)
from .collectors.nampa_css import (
    PROGRESS_SOURCE as NAMPA_RESIDENTIAL_SOURCE, REVIEWED_COLLECTOR as NAMPA_RESIDENTIAL_REVIEWED,
)
from .collectors.twin_falls_city_gis import COLLECTOR as TWIN_FALLS_GIS, SOURCE as TWIN_FALLS_GIS_SOURCE
from .collectors.valley_county import ISSUER as VALLEY_COUNTY

SOURCES = {
    'Boise': ('boise-planning', 'Boise Development Tracker', 'planning', {'Boise Development Tracker'}),
    'Boise Issued Building Permits': ('boise-issued', 'Boise Issued Building Permits', 'issued', {'City of Boise Accela Citizen Access'}),
    'Ada County': ('ada-county-applications', 'Ada County Building Applications', 'application', set()),
    'Eagle': ('eagle', 'Eagle', 'issued', {'Eagle iWorQ Permit Portal','City of Eagle weekly building permit report'}),
    'Canyon County': ('canyon-county', 'Canyon County', 'application', {'Canyon County DSD Building Permit Tracker'}),
    'Caldwell': ('caldwell', 'Caldwell', 'planning', {'COMPASS Development Review'}),
    CALDWELL_PLANNING: ('caldwell-reviewed-planning', CALDWELL_PLANNING_SOURCE, 'planning', set()),
    CALDWELL_REVIEWED: ('caldwell-reviewed-issues', 'City of Caldwell reviewed building reports', 'issued',
                        {CALDWELL_REVIEWED_SOURCE}),
    FRUITLAND: ('fruitland-reviewed-issues', 'City of Fruitland reviewed reports', 'issued', {FRUITLAND_SOURCE}),
    "Coeur d'Alene": ('coeur-dalene', "Coeur d’Alene", 'issued', {"Coeur d'Alene Issued Permits"}),
    CDA_CASES: ('coeur-dalene-issued-cases', CDA_CASES, 'issued', set()),
    CDA_HISTORY: ('coeur-dalene-reviewed-cases', CDA_HISTORY, 'issued', set()),
    'Kootenai County': ('kootenai-county', 'Kootenai County', 'issued', {'Kootenai County weekly building permit report'}),
    KOOTENAI_REVIEWED: ('kootenai-reviewed-issued', KOOTENAI_REVIEWED_SOURCE, 'issued', set()),
    KOOTENAI_DAILY: ('kootenai-daily-issued', KOOTENAI_DAILY, 'issued', set()),
    KOOTENAI_HISTORY: ('kootenai-history-issued', KOOTENAI_HISTORY, 'issued', set()),
    WEEKLY_REVIEW: ('kootenai-weekly-reviewed', WEEKLY_REVIEW, 'issued', set()),
    'Hayden': ('hayden', 'Hayden', 'issued', {'City of Hayden issued building permit report'}),
    'Twin Falls': ('twin-falls-city', 'City of Twin Falls', 'issued', {'City of Twin Falls monthly issued building permit report'}),
    TWIN_FALLS_GIS: ('twin-falls-city-gis', 'City of Twin Falls Cityworks', 'issued', {TWIN_FALLS_GIS_SOURCE}),
    'Jerome': ('jerome', 'City of Jerome', 'issued', {'City of Jerome monthly issued building permit report'}),
    'Post Falls': ('post-falls', 'Post Falls', 'issued', {'City of Post Falls Building Permits GIS'}),
    POST_FALLS_MAPLEWOOD: ('post-falls-maplewood-planning', MAPLEWOOD_SOURCE, 'planning', set()),
    TETONIA_PINNACLE: ('tetonia-pinnacle-planning', PINNACLE_SOURCE, 'planning', set()),
    'Post Falls monthly reports': ('post-falls-monthly-reports', 'City of Post Falls monthly reports', 'issued',
                                  {'City of Post Falls Monthly Issued Building Reports'}),
    'Meridian': ('meridian', 'Meridian', 'issued', {'Meridian permit report'}),
    MERIDIAN_GIS_COLLECTOR: ('meridian-new-construction-gis', 'City of Meridian new construction GIS', 'issued', set()),
    'Nampa': ('nampa', 'Nampa', 'issued', {'Nampa weekly permit activity report','Nampa permit report'}),
    NAMPA_COMMERCIAL_COLLECTOR: ('nampa-commercial-issued', 'City of Nampa commercial permits', 'issued', set()),
    NAMPA_COMMERCIAL_REVIEWED: ('nampa-reviewed-commercial-issues', 'City of Nampa reviewed commercial permits',
                                'issued', set()),
    NAMPA_RESIDENTIAL_REVIEWED: ('nampa-reviewed-residential-issues', 'City of Nampa reviewed detached homes',
                                'issued', set()),
    'Garden City': ('garden-city', 'Garden City', 'issued', {'Garden City issued building permit CSV'}),
    'Hailey': ('hailey', 'Hailey', 'issued', {'City of Hailey detailed issued building permit report'}),
    'Blackfoot': ('blackfoot', 'Blackfoot', 'issued', {'City of Blackfoot issued building permit report'}),
    'Moscow': ('moscow', 'Moscow', 'issued', {'City of Moscow Monthly Building Permits Issued'}),
    'Bannock County': ('bannock-county', 'Bannock County', 'issued', {'Bannock County monthly issued building permits'}),
    'Bingham County': ('bingham-county-issued', 'Bingham County', 'issued', set()),
    'Emmett': ('emmett-approvals', 'City of Emmett', 'approval', set()),
    'Jefferson County': ('jefferson-county-applications', 'Jefferson County', 'application', set()),
    'Victor': ('victor-planning', 'City of Victor', 'planning', set()),
    DRIGGS: ('driggs-planning-projects', 'City of Driggs planning and zoning projects', 'planning', set()),
    VALLEY_COUNTY: ('valley-county-agendas', 'Valley County Planning and Zoning Commission', 'planning', set()),
    ELMORE_COUNTY: ('elmore-county-agenda', 'Elmore County Planning and Zoning Commission', 'planning', set()),
    MCCALL: ('mccall-planning-agendas', 'City of McCall Planning and Zoning Commission', 'planning', set()),
    BONNEVILLE: ('bonneville-county-hearings', 'Bonneville County Planning and Zoning hearings', 'planning', set()),
    BONNER: ('bonner-reviewed-planning', 'Bonner County reviewed subdivision case', 'planning', set()),
    REXBURG: ('rexburg-council-agendas', 'City of Rexburg Council agenda listings', 'planning', set()),
    'Idaho Falls': ('idaho-falls-issued', 'City of Idaho Falls', 'issued', {IDAHO_FALLS_SOURCE}),
    KETCHUM: ('ketchum-application-complete', 'City of Ketchum', 'application', set()),
}

COVERAGE = {
    'Boise': 'City of Boise · development tracker',
    'Boise Issued Building Permits': 'City of Boise · building permits',
    'Ada County': 'Unincorporated Ada County · building application records',
    'Eagle': 'City of Eagle · building permits',
    'Canyon County': 'Unincorporated Canyon County · county permits',
    'Caldwell': 'Caldwell · regional development review',
    "Coeur d'Alene": 'City of Coeur d’Alene · building permits',
    CDA_CASES: 'City of Coeur d’Alene · partial detached-home coverage using Assessor filings and City issue dates',
    'Kootenai County': 'Unincorporated Kootenai County · weekly permit reports',
    KOOTENAI_DAILY: 'Kootenai County · rolling three-day iMS report for new detached and selected commercial buildings',
    'Hayden': 'City of Hayden · monthly issued new homes, townhomes and commercial buildings',
    'Twin Falls': 'City of Twin Falls · monthly issued detached homes, fourplexes, duplexes and individual townhomes',
    TWIN_FALLS_GIS: 'City of Twin Falls · previous-month primary building permits and current-month open commercial and multifamily permits',
    'Jerome': 'City of Jerome · monthly issued new single-family homes and commercial or industrial buildings',
    'Post Falls': 'City of Post Falls · rolling 90-day building permit window',
    'Post Falls monthly reports': 'City of Post Falls · completed monthly reports for issued residential, multifamily and commercial primary buildings',
    'Meridian': 'City of Meridian · building permit reports',
    MERIDIAN_GIS_COLLECTOR: 'City of Meridian · verified GIS new-building issuance in Permit Progress',
    'Nampa': 'City of Nampa · weekly building permit reports',
    NAMPA_COMMERCIAL_COLLECTOR: 'City of Nampa \u00b7 issued shell and new complete building with tenant permits in Permit Progress',
    'Garden City': 'City of Garden City · issued new commercial and single-family buildings',
    'Hailey': 'City of Hailey · issued new buildings',
    'Blackfoot': 'City of Blackfoot · issued detached new homes',
    'Moscow': 'City of Moscow · issued new single-family and commercial buildings',
    'Bannock County': 'Bannock County · county-issued new single-family dwellings',
    'Bingham County': 'Bingham County · issued residential and commercial building permits in Permit Progress',
    'Emmett': 'City of Emmett · monthly new-home building review approvals in Permit Progress',
    'Jefferson County': 'Jefferson County · county-administered structural building applications in Permit Progress',
    'Victor': 'City of Victor · published land-use and subdivision case status in Permit Progress',
    DRIGGS: 'City of Driggs · published planning cases and selected official status updates',
    VALLEY_COUNTY: 'Valley County · official county planning agenda listings during the preceding 90 days',
    ELMORE_COUNTY: 'Elmore County · official current County meeting agenda and individually retained prior cases',
    MCCALL: 'City of McCall · Planning and Zoning agenda case listings within city limits',
    BONNEVILLE: 'Bonneville County · current Planning and Zoning preliminary plat and rezone listings',
    REXBURG: 'City of Rexburg · explicit planning case IDs in linked City Council agendas',
    'Idaho Falls': 'City of Idaho Falls · 30-day Cityworks issued new buildings',
    KETCHUM: 'City of Ketchum · year-to-date application completion dates for primary buildings',
}
EASTERN_GAPS = (
    ('eastern-idaho-issued-gap', 'Eastern Idaho coverage gaps', 'uncovered',
     'Rexburg and Pocatello city-issued permits not collected here'),
)
EXPLICIT_REPORT_DATES = {'Meridian','Nampa','Post Falls','Post Falls monthly reports','Eagle','Garden City','Hailey','Blackfoot','Moscow','Bannock County','Hayden','Twin Falls','Jerome','Bingham County','Idaho Falls', NAMPA_COMMERCIAL_COLLECTOR, MERIDIAN_GIS_COLLECTOR, TWIN_FALLS_GIS}

def prior_status(path: Path):
    try:
        prev=json.loads(path.read_text(encoding='utf-8')).get('reporting_v1',{})
        return {r['id']:r for r in prev.get('sources',[]) if r.get('id')} if prev.get('schema_version')==1 else {}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}

def validated(raw, today):
    if not isinstance(raw,str):
        return None
    try:
        d=date.fromisoformat(raw)
        return d if d.isoformat()==raw and d<=today else None
    except ValueError:
        return None

def authoritative_date(name,p,today):
    if name not in SOURCES or p.source_name not in SOURCES[name][3]:
        return None
    raw=p.raw or {}
    # Eagle/Boise legacy dates were not uniformly verified; require exact row flags.
    if name=='Eagle' and raw.get('issue_date_verified') is not True:
        return None
    if name in {'Twin Falls','Jerome',TWIN_FALLS_GIS} and raw.get('issue_date_verified') is not True:
        return None
    if name=='Boise Issued Building Permits' and raw.get('source_issue_date_authoritative') is not True:
        return None
    if name in {'Boise','Caldwell','Nampa'}:
        # Historical planning placeholders and Nampa legacy PDFs must not set freshness.
        return None
    return validated(p.issued_date,today)

def canyon_issue_evidence(status, observations, today):
    # Aggregate current source evidence only. Never emit identities/raw data or
    # write back to an application's stage, published rows, or lead policy.
    if status.get('status') != 'ok' or status.get('source_url') != CANYON_TRACKER:
        return None
    distinct = {}
    for p in observations:
        raw = p.raw
        if (p.source_name != 'Canyon County DSD Building Permit Tracker'
                or p.source_url != CANYON_TRACKER or p.jurisdiction != 'Canyon County'
                or p.stage != 'APPLICATION' or not isinstance(raw, dict)
                or not p.permit_number or raw.get('BP_PermitNumber') != p.permit_number):
            return None  # scope or identity not verified
        if p.key in distinct and distinct[p.key] != raw:
            return None  # conflicting source identities aren't comparable evidence
        distinct[p.key] = raw
    if not distinct or status.get('records_seen') != len(observations):
        return None  # no proof of a complete county issued inventory
    issue_dates = []
    for raw in distinct.values():
        d = canyon_utc_civil(raw.get('PermitIssuedDate'), today)
        receipt = canyon_utc_civil(raw.get('BP_ReceivedDate'), today)
        if (raw.get('PemitIssued') == 'Permit Issued' and d is not None
                and (receipt is not None or raw.get('BP_ReceivedDate') is None)
                and (receipt is None or d >= receipt)):
            issue_dates.append(d)
    return {
        'schema_version': 1, 'source_url': CANYON_TRACKER,
        'scope': 'observed_active_application_tracker_rows',
        'applications_examined': len(distinct),
        'explicit_issue_observations': len(issue_dates),
        'latest_explicit_issue_date': max(issue_dates).isoformat() if issue_dates else None,
    }


def reporting_report(statuses, observations, permits, original_ids, previous, now):
    today=date.fromisoformat(now[:10]); rows=[]
    for status in statuses:
        name=status['source']
        if name not in SOURCES:
            continue
        ident,label,kind,source_names=SOURCES[name]
        if name in {CDA_HISTORY, CALDWELL_REVIEWED, FRUITLAND, BONNER, POST_FALLS_MAPLEWOOD, NAMPA_COMMERCIAL_REVIEWED,
                    NAMPA_RESIDENTIAL_REVIEWED, TETONIA_PINNACLE, CALDWELL_PLANNING, KOOTENAI_REVIEWED,
                    KOOTENAI_HISTORY, WEEKLY_REVIEW}:
            date_field = 'latest_planning_date' if kind == 'planning' else 'latest_issued_date'
            official_date = validated(status[date_field], today)
            reviewed = status['manual_review_at']
            if kind == 'planning':
                retained = status['records_seen']
            else:
                retained = status.get('progress_retained_records',
                                      sum(p.source_name in source_names for p in permits))
            rows.append(dict(id=ident,label=label,mode='manual',coverage=status['note'],
                last_attempt_at=reviewed,last_success_at=reviewed,latest_authoritative_date=official_date.isoformat(),
                latest_date_kind=kind,date_provenance='manual_review',source_age_days=(today-official_date).days,
                new_since_previous_success=None,retained_records=retained,
                observed_records=status['records_seen'],availability='not_attempted',collection_outcome='manual_only'))
            continue
        old=previous.get(ident,{})
        observed={p.key:p for p in observations.get(name,()) if p.source_name in source_names}
        state=str(status.get('status','error')).lower()
        report_date=validated(status.get('latest_issued_date'),today) if name in EXPLICIT_REPORT_DATES else None
        progress_only = status.get('progress_only') is True
        has_evidence=bool(observed or report_date or (name == 'Idaho Falls' and status.get('progress_success_at'))
                          or (name == TWIN_FALLS_GIS and status.get('report_period_end')))
        scoped_success = ((name == NAMPA_COMMERCIAL_COLLECTOR and state == 'degraded'
                           or name in {KETCHUM, ELMORE_COUNTY, MCCALL, BONNEVILLE, CDA_CASES} and state in {'degraded', 'stale'})
                          and bool(status.get('progress_success_at')))
        verified_nampa_empty = (
            name == 'Nampa' and state == 'degraded' and status.get('progress_success_at')
            and status.get('progress_source_name') == NAMPA_RESIDENTIAL_SOURCE
            and status.get('records_seen') == 0
        )
        partial=state in {'degraded','stale'} and (has_evidence or verified_nampa_empty)
        succeeded=state=='ok' and has_evidence
        if progress_only:
            if name == KOOTENAI_DAILY:
                report_date = validated(status.get('latest_official_record_date'), today)
            elif name == CDA_CASES:
                report_date = validated(status.get('latest_issued_date'), today)
            elif kind == 'application':
                report_date = validated(status.get('latest_application_date'), today)
            elif kind == 'approval':
                report_date = validated(status.get('latest_review_date'), today)
            elif kind == 'planning':
                report_date = validated(status.get('latest_planning_date'), today)
            succeeded = state == 'ok' and bool(status.get('progress_success_at'))
            partial = not succeeded and state != 'error' and bool(status.get('records_seen') or scoped_success)
        # Meridian index discovery may fail while its official direct PDFs give
        # a successful current data collection. Never call the index healthy or
        # move the comparable baseline for partial discovery.
        verified_fallback=name=='Meridian' and partial and bool(observed and report_date)
        data_success=succeeded or verified_fallback or scoped_success or verified_nampa_empty
        if succeeded:
            availability,outcome='reachable','success'
        elif partial:
            availability,outcome='partial','success' if verified_nampa_empty else 'unknown'
        elif state=='error':
            availability,outcome='unavailable','error'
        else:
            availability,outcome='unknown','unknown'
        retained_rows={p.key:p for p in permits if p.source_name in source_names}
        retained=len(retained_rows)
        if progress_only:
            retained = status.get('progress_retained_records', old.get('retained_records'))
        retained_date = None
        if name in {ELMORE_COUNTY, MCCALL}:
            retained_date = validated(old.get('last_successful_authoritative_date'), today)
        if name in {'Eagle', 'Post Falls', 'Post Falls monthly reports', 'Idaho Falls', TWIN_FALLS_GIS}:
            retained_dates = [d for p in retained_rows.values() if (d := authoritative_date(name, p, today))]
            if name == 'Eagle':
                # An incomplete official PDF may establish a date without
                # establishing a fully successful collection or a qualifying lead.
                for field in ('latest_authoritative_date', 'retained_latest_authoritative_date'):
                    if prior_date := validated(old.get(field), today):
                        retained_dates.append(prior_date)
            retained_date = max(retained_dates, default=None)
        dates=[d for p in observed.values() if (d:=authoritative_date(name,p,today))]
        if report_date:
            dates.append(report_date)
        current=max(dates,default=None) if succeeded or partial else None
        prior_success_date=validated(old.get('last_successful_authoritative_date'),today)
        last_success_date=max((d for d in (prior_success_date,current if data_success else None) if d),default=None)
        latest=max((d for d in (current,prior_success_date) if d),default=None)
        comparable=not progress_only and succeeded and bool(old.get('last_success_at')) and old.get('comparable_success_baseline') is True and original_ids is not None
        observed_count = len(observed) if observed or (name in {'Idaho Falls', TWIN_FALLS_GIS} and succeeded) else None
        if progress_only or verified_nampa_empty:
            observed_count = status.get('records_seen')
        rows.append(dict(id=ident,label=label,mode='automatic',coverage=COVERAGE[name],
            last_attempt_at=now,last_success_at=(status.get('progress_success_at') or now) if data_success else old.get('last_success_at'),
            verified_data_fallback=verified_fallback,
            retained_latest_authoritative_date=retained_date.isoformat() if retained_date else None,
            latest_authoritative_date=latest.isoformat() if latest else None,
            latest_date_kind=kind if latest else None,
            date_provenance=('current_report' if latest==current else 'prior_success') if latest else None,
            last_successful_authoritative_date=last_success_date.isoformat() if last_success_date else None,
            comparable_success_baseline=not progress_only and (succeeded or (not partial and original_ids is not None and old.get('comparable_success_baseline') is True)),
            source_age_days=(today-latest).days if latest else None,
            freshness_status=('stale' if state=='stale' or (name in {'Post Falls','Eagle','Idaho Falls'} and current and (today-current).days>14) else None),
            new_since_previous_success=len(observed.keys()-original_ids) if comparable else None,
            retained_records=retained,observed_records=observed_count if succeeded or partial else None,
            availability=availability,collection_outcome=outcome))
        if name=='Canyon County':
            rows[-1]['issued_evidence']=canyon_issue_evidence(status, observations.get(name, ()), today)
    for ident,label,mode,coverage in EASTERN_GAPS:
        rows.append(dict(id=ident,label=label,mode=mode,coverage=coverage,
            last_attempt_at=None,last_success_at=None,latest_authoritative_date=None,latest_date_kind=None,
            source_age_days=None,new_since_previous_success=None,retained_records=None,observed_records=None,
            availability='not_attempted',collection_outcome='manual_only' if mode=='manual' else 'unknown'))
    return dict(schema_version=1,generated_at=now,sources=rows)
