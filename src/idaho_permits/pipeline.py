from __future__ import annotations
import os
from datetime import datetime,timezone
from pathlib import Path
from .classify import classify_permit
from .collectors.ada_county import AdaCountyApplicationCollector
from .collectors.bannock import BannockCountyPermitCollector
from .collectors.bingham_county import BinghamCountyPermitCollector
from .collectors.blackfoot import BlackfootPermitCollector
from .collectors.bonner_planning_reviewed import apply_reviewed_bonner_planning
from .collectors.boise import BoiseDevelopmentCollector,BoiseIssuedPermitCollector
from .collectors.caldwell import CaldwellCompassCollector
from .collectors.caldwell_planning_reviewed import apply_reviewed_caldwell_planning
from .collectors.caldwell_reviewed import apply_reviewed_caldwell
from .collectors.canyon_county import CanyonCountyPermitCollector
from .collectors.driggs import ISSUER as DRIGGS, SOURCE as DRIGGS_SOURCE, DriggsPlanningCollector
from .collectors.coeur_dalene import CoeurDAleneCollector
from .collectors.coeur_history import apply_reviewed_coeur
from .collectors.coeur_cases import CoeurCaseCollector, ISSUER as CDA, SOURCE as CDA_CASES
from .collectors.eagle import EaglePermitCollector
from .collectors.eagle_reports import DIRECTORY as EAGLE_REPORT_DIRECTORY, SOURCE as EAGLE_REPORT_SOURCE
from .collectors.elmore_county import ISSUER as ELMORE_COUNTY, SOURCE as ELMORE_COUNTY_SOURCE, ElmoreCountyPlanningCollector
from .collectors.bonneville import ISSUER as BONNEVILLE, SOURCE as BONNEVILLE_SOURCE, BonnevillePlanningCollector
from .collectors.rexburg import ISSUER as REXBURG, SOURCE as REXBURG_SOURCE, RexburgCouncilPlanningCollector
from .collectors.emmett import EmmettApprovalCollector
from .collectors.fruitland_reviewed import apply_reviewed_archive
from .collectors.garden_city import GardenCityPermitCollector
from .collectors.hailey import HaileyPermitCollector
from .collectors.hayden import HaydenPermitCollector
from .collectors.idaho_falls import IdahoFallsPermitCollector, SOURCE as IDAHO_FALLS_SOURCE
from .collectors.ketchum import ISSUER as KETCHUM, SOURCE as KETCHUM_SOURCE, KetchumApplicationCollector
from .collectors.jefferson_county import JeffersonCountyApplicationCollector
from .collectors.jerome import JeromePermitCollector
from .collectors.kootenai_county import KootenaiCountyCollector
from .collectors.kootenai_daily import SOURCE as KOOTENAI_DAILY, KootenaiDailyCollector
from .collectors.kootenai_history import SOURCE as KOOTENAI_HISTORY, apply_reviewed_history
from .collectors.kootenai_weekly_review import apply_weekly_review, public_opportunity
from .collectors.kootenai_reviewed import ISSUER as KOOTENAI, SOURCE as KOOTENAI_REVIEWED, apply_reviewed_kootenai
from .collectors.mccall import ISSUER as MCCALL, SOURCE as MCCALL_SOURCE, McCallPlanningCollector
from .collectors.meridian_gis import COLLECTOR as MERIDIAN_GIS_COLLECTOR, SOURCE as MERIDIAN_GIS_SOURCE, MeridianGISCollector
from .collectors.moscow import MoscowPermitCollector
from .collectors.nampa import NampaPermitCollector
from .collectors.nampa_commercial import (
    COLLECTOR as NAMPA_COMMERCIAL_COLLECTOR, ISSUER as NAMPA_ISSUER,
    SOURCE as NAMPA_COMMERCIAL_SOURCE, NampaCommercialCollector, apply_reviewed_nampa_commercial,
)
from .collectors.nampa_css import (
    PROGRESS_SOURCE as NAMPA_RESIDENTIAL_SOURCE, SITE as NAMPA_CIVIC_ACCESS,
    CivicAccessError, apply_reviewed_nampa_residential,
    verify_empty_residential_window,
)
from .collectors.post_falls import PostFallsPermitCollector
from .collectors.post_falls_maplewood_reviewed import apply_reviewed_maplewood_planning
from .collectors.post_falls_reports import (
    COLLECTOR as POST_FALLS_MONTHLY, ISSUER as POST_FALLS, SOURCE as POST_FALLS_MONTHLY_SOURCE,
    PostFallsMonthlyReportCollector,
)
from .collectors.report_pages import MeridianCollector
from .collectors.tetonia_pinnacle_reviewed import apply_reviewed_tetonia_planning
from .collectors.twin_falls_city import TwinFallsCityPermitCollector
from .collectors.twin_falls_city_gis import (
    COLLECTOR as TWIN_FALLS_GIS, ISSUER as TWIN_FALLS_ISSUER,
    SOURCE as TWIN_FALLS_GIS_SOURCE, TwinFallsCityGISCollector,
)
from .collectors.valley_county import ISSUER as VALLEY_COUNTY, SOURCE as VALLEY_COUNTY_SOURCE, ValleyCountyPlanningCollector
from .collectors.victor import VictorPlanningCollector
from .dashboard import write_public_data
from .feeds import write_all_feeds
from .nampa_case_details import enrich_reviewed_nampa_cases
from .permit_facts import enrich_building_fields
from .gis_scope import SOURCES as GIS_SCOPES, apply_reviewed_scopes
from .progress import DATE_FIELDS, PermitProgress
from .progress_exports import write_progress_exports
from .reporting import SOURCES, prior_status, reporting_report
from .storage import load_permits,save_permits


def _verify_history(before, after):
    missing = set(before) - set(after)
    altered = [key for key, first_seen in before.items() if key in after and after[key].first_seen_at != first_seen]
    if missing or altered:
        raise RuntimeError(f"Permit history preservation gate failed: {len(missing)} missing IDs, {len(altered)} altered first-seen timestamps")


def _verify_progress_history(before, after):
    for key, row in before.items():
        current = after.get(key)
        previous_changes = row['changes']
        if (current is None or current.get('first_observed_at') != row.get('first_observed_at') or
                current['changes'][:len(previous_changes)] != previous_changes):
            raise RuntimeError('Permit progress history preservation gate failed')


PROGRESS_EVENTS = {
    'received': ('unknown', 'received_date', 'latest_application_date'),
    'approval': ('review_approved_no_issue', 'review_date', 'latest_review_date'),
    'issued': ('issued', 'issue_date', 'latest_issued_date'),
}
SCOPED_PROGRESS_SOURCES = {
    CDA_CASES: (CDA, CDA_CASES),
    'Canyon County': ('Canyon County', 'Canyon County DSD Building Permit Tracker'),
    'Boise': ('Boise', 'Boise Development Tracker (planning cases)'),
    DRIGGS: (DRIGGS, DRIGGS_SOURCE),
    'Boise Issued Building Permits': ('Boise', 'Boise Accela (issued new buildings, 45-day window)'),
    'Meridian': ('Meridian', 'Meridian permit report'),
    MERIDIAN_GIS_COLLECTOR: ('Meridian', MERIDIAN_GIS_SOURCE),
    NAMPA_COMMERCIAL_COLLECTOR: (NAMPA_ISSUER, NAMPA_COMMERCIAL_SOURCE),
    'Idaho Falls': ('Idaho Falls', IDAHO_FALLS_SOURCE),
    TWIN_FALLS_GIS: (TWIN_FALLS_ISSUER, TWIN_FALLS_GIS_SOURCE),
    POST_FALLS_MONTHLY: (POST_FALLS, POST_FALLS_MONTHLY_SOURCE),
    KETCHUM: (KETCHUM, KETCHUM_SOURCE),
    KOOTENAI_DAILY: (KOOTENAI, KOOTENAI_DAILY),
    VALLEY_COUNTY: (VALLEY_COUNTY, VALLEY_COUNTY_SOURCE),
    ELMORE_COUNTY: (ELMORE_COUNTY, ELMORE_COUNTY_SOURCE),
    MCCALL: (MCCALL, MCCALL_SOURCE),
    REXBURG: (REXBURG, REXBURG_SOURCE),
    BONNEVILLE: (BONNEVILLE, BONNEVILLE_SOURCE),
}


def _verify_progress_only(issuer, result, kind):
    if ((kind not in {'application', 'planning'} and kind not in PROGRESS_EVENTS) or result.source != issuer
            or result.permits or not isinstance(result.progress, list)):
        raise ValueError('Progress-only source returned unexpected lead data or no progress batch')
    event = PROGRESS_EVENTS.get(kind)
    other_dates = tuple(field for field in DATE_FIELDS if event and field != event[1])
    expected_kind = 'planning' if kind == 'planning' else 'building_permit'
    expected_issuer = SCOPED_PROGRESS_SOURCES.get(issuer, (issuer, None))[0]
    dates = []
    for row in result.progress:
        if (not isinstance(row, dict) or row.get('state') != 'ID' or row.get('issuer') != expected_issuer
                or row.get('record_kind') != expected_kind):
            raise ValueError('Progress-only source returned evidence outside its issuer or record scope')
        if kind == 'planning':
            if (row.get('stage') != 'planning' or not row.get('source_status')
                    or any(row.get(field) is not None for field in (
                        'review_result', 'review_date', 'issued_flag', 'issue_date', 'closed_date', 'source_disposition'))
                    or row.get('inspection_status') not in (None, 'unknown')):
                raise ValueError('Planning progress source returned evidence outside its planning observations')
            continue
        if kind == 'issued':
            if row.get('issued_flag') is not True:
                raise ValueError('Issued progress source returned a permit without verified issuance')
        elif row.get('stage') == 'issued' or row.get('issued_flag') is not None or row.get('issue_date') is not None:
            raise ValueError('Application progress source returned evidence outside its building application scope')
        if event:
            stage, field, _ = event
            event_date = row.get(field)
            if row.get('stage') != stage or not isinstance(event_date, str):
                raise ValueError('Progress-only permit is missing the expected stage or source event date')
            if (any(row.get(other) is not None for other in other_dates)
                    or row.get('review_result') != ('Approved' if kind == 'approval' else None)
                    or row.get('source_disposition') is not None
                    or row.get('inspection_status') not in (None, 'unknown')):
                raise ValueError('Progress-only permit contains evidence beyond its declared event')
            dates.append(event_date)
    latest_date = max(dates, default=None)
    if result.latest_issued_date != (latest_date if kind == 'issued' else None):
        raise ValueError('Progress-only issue date does not match the verified permit records')
    return latest_date


COLLECTORS=[BoiseDevelopmentCollector(),BoiseIssuedPermitCollector(),EaglePermitCollector(),CanyonCountyPermitCollector(),CaldwellCompassCollector(),CoeurDAleneCollector(),KootenaiCountyCollector(),PostFallsPermitCollector(),PostFallsMonthlyReportCollector(),MeridianCollector(),MeridianGISCollector(),NampaPermitCollector(),NampaCommercialCollector(),GardenCityPermitCollector(),HaileyPermitCollector(),BlackfootPermitCollector(),MoscowPermitCollector(),BannockCountyPermitCollector(),HaydenPermitCollector(),AdaCountyApplicationCollector(),TwinFallsCityPermitCollector(),TwinFallsCityGISCollector(),JeromePermitCollector(),BinghamCountyPermitCollector(),EmmettApprovalCollector(),JeffersonCountyApplicationCollector(),VictorPlanningCollector(),IdahoFallsPermitCollector(),KetchumApplicationCollector(),ValleyCountyPlanningCollector(),ElmoreCountyPlanningCollector(),McCallPlanningCollector(),RexburgCouncilPlanningCollector(),BonnevillePlanningCollector()]
COLLECTORS.append(DriggsPlanningCollector())
COLLECTORS.append(KootenaiDailyCollector())
COLLECTORS.append(CoeurCaseCollector())

def _site_base_url():
    x=os.getenv('SITE_BASE_URL','').strip()
    if x:return x.rstrip('/')+'/'
    repo=os.getenv('GITHUB_REPOSITORY','')
    if '/' in repo:
        owner,name=repo.split('/',1); return f'https://{owner}.github.io/{name}/'
    return 'https://example.invalid/idaho-construction-intelligence/'

def run(root: Path):
    now=datetime.now(timezone.utc).replace(microsecond=0).isoformat(); store=root/'data'/'permits.json'; existing=load_permits(store); statuses=[]; total=0; observations={}; original_ids=set(existing) if store.is_file() else None; historic_first_seen={key:p.first_seen_at for key,p in existing.items()}; previous=prior_status(root/'public'/'data'/'sources.json')
    progress_store = root/'data'/'permit-progress.json'
    progress = PermitProgress.load(progress_store)
    previous_progress = dict(progress.permits)
    gis_batches = []
    for c in COLLECTORS:
        progress_only = getattr(c, 'progress_only', False) is True
        progress_kind = getattr(c, 'progress_kind', 'application')
        try:
            if c.name == CDA_CASES:
                r = c.collect(retained=progress.permits, reports=existing)
            else:
                r = c.collect()
            nampa_empty = (
                c.name == NAMPA_ISSUER and r.progress_source_name == NAMPA_RESIDENTIAL_SOURCE
                and r.progress_complete and r.progress == []
            )
            if nampa_empty:
                verify_empty_residential_window(r, progress.permits.values(), existing.values(), root, now)
            event_date = _verify_progress_only(c.name, r, progress_kind) if progress_only else None
            # A current-only source observation is not a deletion instruction.
            # Omitted keys keep their historical row and last_seen timestamp;
            # the observation applied to reporting includes only returned rows.
            omitted_count = 0
            if getattr(c, 'replace_jurisdiction', False):
                current_keys = {p.key for p in r.permits}
                source_names = SOURCES[POST_FALLS][3] if c.name == POST_FALLS else None
                omitted_count = sum(p.jurisdiction == c.name and p.key not in current_keys
                                    and (source_names is None or p.source_name in source_names)
                                    for p in existing.values())
            if c.name in {TWIN_FALLS_GIS, POST_FALLS, POST_FALLS_MONTHLY, CDA, MoscowPermitCollector.name,
                          HaydenPermitCollector.name, TwinFallsCityPermitCollector.name}:
                for permit in r.permits:
                    prior = existing.get(permit.key)
                    stored = progress.permits.get(permit.key, {})
                    if ((prior and prior.issued_date != permit.issued_date)
                            or (stored.get('issue_date') and stored['issue_date'] != permit.issued_date)):
                        raise ValueError(f'{c.name} conflicts with retained issuance evidence')
            total+=len(r.permits); qual=0
            for p in r.permits:
                classify_permit(p); qual+=int(p.qualifies); old=existing.get(p.key)
                # Eagle is append-only until historical reconciliation is separately approved.
                # A changed detail record must not remove or rewrite an already-published lead.
                if old and c.name==p.jurisdiction=='Eagle':
                    continue
                if old and c.name == TWIN_FALLS_GIS and old.source_name != TWIN_FALLS_GIS_SOURCE:
                    continue  # retain richer, date-matched monthly report evidence
                if old and c.name == POST_FALLS_MONTHLY:
                    continue  # append verified IDs while retaining existing evidence and publication identity
                if old and c.name == POST_FALLS and old.source_name == POST_FALLS_MONTHLY_SOURCE:
                    continue  # retain the verified monthly report and its published scope and named contractor
                if old and c.name==p.jurisdiction=='Nampa':
                    # Narrow CSS evidence can add an ID, never replace prior full source evidence.
                    if p.source_name == 'City of Nampa Civic Access':
                        continue
                    # The current report does not establish ownership/design roles.
                    for field in ('owner','developer','architect'):
                        if getattr(p,field) is None:
                            setattr(p,field,getattr(old,field))
                p.first_seen_at=old.first_seen_at if old else now; p.last_seen_at=now; existing[p.key]=p
            status={'source':r.source,'status':r.status,'records_seen':len(r.permits),'qualifying_records':qual,'source_url':r.source_url,'note':r.note}
            if omitted_count:status['retained_not_observed_in_latest_pull']=omitted_count
            if r.latest_issued_date and not progress_only:status['latest_issued_date']=r.latest_issued_date
            if r.report_period_end:status['report_period_end']=r.report_period_end
            if progress_only:
                status['progress_only'] = True
            if r.progress is not None and r.status in {'ok', 'degraded', 'stale'}:
                issuer = SCOPED_PROGRESS_SOURCES.get(r.source, (r.source, None))[0]
                observed_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
                progress_source = r.progress_source_name or r.source
                status.update(progress_issuer=issuer, progress_source_name=progress_source,
                              progress_complete=r.progress_complete)
                coverage_end = r.progress_coverage_end or r.report_period_end
                if r.progress_coverage_start is None:
                    coverage_end = coverage_end or r.latest_issued_date  # legacy latest-date display only
                try:
                    progress_rows = r.progress
                    if c.name == KOOTENAI_DAILY:
                        observed_ids = {row['permit_id'] for row in r.progress}
                        for previous_row in progress.permits.values():
                            if (previous_row['source_name'] in {KOOTENAI_DAILY, KOOTENAI_REVIEWED, KOOTENAI_HISTORY}
                                    and r.progress_coverage_start <= previous_row['issue_date'] <= r.progress_coverage_end
                                    and previous_row['permit_id'] not in observed_ids):
                                raise ValueError('County report omitted a previously verified issue within its date window')
                        status['latest_official_record_date'] = r.progress_latest_record_date
                    if c.name == KETCHUM:
                        for row in progress_rows:
                            key = f"ID:{issuer.upper()}:{row['permit_id']}"
                            old = progress.permits.get(key, {})
                            prior = old.get('source_evidence', {}).get('application_complete_date')
                            if (old and old.get('source_name') != progress_source
                                    or prior and prior != row['source_evidence']['application_complete_date']):
                                raise ValueError('Conflicting Ketchum milestone evidence requires review')
                    if c.name in {NAMPA_COMMERCIAL_COLLECTOR, MERIDIAN_GIS_COLLECTOR, TWIN_FALLS_GIS, KOOTENAI_DAILY, KOOTENAI,
                                  POST_FALLS, POST_FALLS_MONTHLY, CDA}:
                        # A narrower issue-date check cannot replace an existing verified source.
                        progress_rows = []
                        for row in r.progress:
                            current = progress.permits.get(f"ID:{issuer.upper()}:{row['permit_id']}", {})
                            if c.name == KOOTENAI_DAILY and current.get('issue_date') and current['issue_date'] != row['issue_date']:
                                raise ValueError('County report conflicts with retained issuance evidence')
                            if current.get('source_name') != progress_source and current.get('issue_date'):
                                if current['issue_date'] != row['issue_date']:
                                    raise ValueError(f'{c.name} case conflicts with retained issue evidence')
                                continue
                            progress_rows.append(row)
                    progress.observe(progress_source, r.source_url, progress_rows, observed_at,
                        complete=r.progress_complete,
                        coverage_end=coverage_end,
                        coverage_start=r.progress_coverage_start,
                        latest_official_record_date=r.progress_latest_record_date or r.latest_issued_date,
                        default_issuer=('ID', issuer))
                except ValueError:
                    status['progress_error'] = 'The source returned invalid or conflicting progress evidence.'
                    if progress_only:
                        status['status'] = 'error'
                        status['note'] = status['progress_error']
                else:
                    if c.name in GIS_SCOPES and r.source == c.name and r.status == 'ok' and r.progress_complete:
                        gis_batches.append((r, progress_rows, observed_at))
                    if nampa_empty:
                        status['progress_success_at'] = observed_at
                    if progress_only:
                        status['records_seen'] = len(r.progress)
                        status['progress_retained_records'] = sum(row['issuer'] == issuer and row['source_name'] == progress_source
                                                                for row in progress.permits.values())
                        if event_date:
                            status[PROGRESS_EVENTS[progress_kind][2]] = event_date
                        if progress_kind == 'planning' and r.progress_latest_record_date:
                            status['latest_planning_date'] = r.progress_latest_record_date
                        if r.progress_complete:
                            status['progress_success_at'] = observed_at
                            if progress_kind == 'application':
                                status['latest_application_date'] = r.progress_latest_record_date or r.progress_coverage_end
            statuses.append(status); observations[r.source]=r.permits
        except Exception as e:
            failure = {'source':c.name,'status':'error','records_seen':0,'qualifying_records':0,'source_url':getattr(c,'pdf_url',getattr(c,'landing_url','')),'note':f'{type(e).__name__}: {e}'}
            if c.name in SCOPED_PROGRESS_SOURCES:
                failure['progress_issuer'], failure['progress_source_name'] = SCOPED_PROGRESS_SOURCES[c.name]
            elif c.name == 'Eagle' and failure['source_url'] == EAGLE_REPORT_DIRECTORY:
                failure['progress_issuer'], failure['progress_source_name'] = 'Eagle', EAGLE_REPORT_SOURCE
            elif c.name == NAMPA_ISSUER:
                failure['progress_issuer'] = NAMPA_ISSUER
                if isinstance(e, CivicAccessError):
                    failure.update(progress_source_name=NAMPA_RESIDENTIAL_SOURCE, source_url=NAMPA_CIVIC_ACCESS+'#/search')
            if progress_only:
                failure['progress_only'] = True
            statuses.append(failure)
    if archive_status := apply_reviewed_archive(root, existing, progress, now):
        statuses.append(archive_status)
    if coeur_status := apply_reviewed_coeur(root, existing, progress, now):
        statuses.append(coeur_status)
    if caldwell_status := apply_reviewed_caldwell(root, existing, progress, now):
        statuses.append(caldwell_status)
    if kootenai_status := apply_reviewed_kootenai(root, progress, now):
        statuses.append(kootenai_status)
    if kootenai_history := apply_reviewed_history(root, progress, now):
        statuses.append(kootenai_history)
    if weekly_review := apply_weekly_review(root, existing, progress, now):
        statuses.append(weekly_review)
    if caldwell_planning_status := apply_reviewed_caldwell_planning(root, progress, now):
        statuses.append(caldwell_planning_status)
    if bonner_status := apply_reviewed_bonner_planning(root, progress, now):
        statuses.append(bonner_status)
    if maplewood_status := apply_reviewed_maplewood_planning(root, progress, now):
        statuses.append(maplewood_status)
    if nampa_review_status := apply_reviewed_nampa_commercial(root, progress, now):
        statuses.append(nampa_review_status)
    if nampa_residential_status := apply_reviewed_nampa_residential(root, progress, now):
        statuses.append(nampa_residential_status)
    enrich_reviewed_nampa_cases(root, progress, now)
    if tetonia_status := apply_reviewed_tetonia_planning(root, progress, now):
        statuses.append(tetonia_status)
    permits=list(existing.values())
    for p in permits: classify_permit(p)
    _verify_history(historic_first_seen,existing)
    _verify_progress_history(previous_progress, progress.permits)
    reporting = reporting_report(statuses,observations,permits,original_ids,previous,now)
    save_permits(store,permits,now)
    published = [public_opportunity(item) for item in permits]
    write_public_data(root/'public',published,statuses,now,reporting)
    enrich_building_fields(progress, permits)
    apply_reviewed_scopes(progress, permits, gis_batches, now)
    progress.save(progress_store, root/'public'/'data'/'permit-progress.json')
    write_progress_exports(root/'public', progress, statuses, reporting, now)
    write_all_feeds(root/'public'/'feeds', published, _site_base_url(), progress=progress.permits,
                    publication_path=root/'data'/'rss-publications.json', generated_at=now)
    return {'generated_at':now,'total_collected_this_run':total,'total_stored':len(permits),'qualifying_stored':sum(p.qualifies for p in permits),'sources':statuses}
