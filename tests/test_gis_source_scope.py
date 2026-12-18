"""Offline source, retained-history, outage and export controls for reviewed GIS scope."""
import csv
from copy import deepcopy
from datetime import date, datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from idaho_permits import pipeline, gis_scope
from idaho_permits.collectors import idaho_falls as falls, meridian_gis as meridian
from idaho_permits.collectors.base import CollectorResult
from idaho_permits.collectors.issued_progress import issued_progress
from idaho_permits.permit_facts import enrich_building_fields
from idaho_permits.progress import PermitProgress


STAMP = '2026-12-17T19:00:00+00:00'
DAY = date(2026, 12, 17)
MER = 'ID:MERIDIAN:R-NEW-2026-99991'
IF = 'ID:IDAHO FALLS:RES26-99991'
SCOPE = 'new_construction'


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.fromisoformat(STAMP).astimezone(tz)


def batches():
    ms = int(datetime.fromisoformat(STAMP).timestamp() * 1000)
    home = meridian._progress(dict(B1_ALT_ID=MER.split(':')[-1], B1_PER_TYPE='DS Residential',
        B1_PER_SUB_TYPE='New', issue_date=ms, Permit_Issued_Task='Issue Permit',
        Permit_Issued_Status='Issue Permit', Permit_Issued_Date=DAY.isoformat(),
        job_address='101 EXAMPLE', unit_count=0), DAY, DAY)
    permit = falls._verified_permit(dict(CaObjectId=9, CaseNumber=IF.split(':')[-1],
        CaseGroup='Building', CaseTypeDesc='Res New Construction Permit', IsIssued=1,
        CaseStatus='ISSUED', DateIssued=ms, DateAccepted=None, Location='102 EXAMPLE',
        BusCaseDesc='Res New Construction Permit', CaseName='SFD', ProjectDesc=''), DAY)
    common = dict(latest_issued_date=DAY.isoformat(), progress_complete=True,
                  progress_coverage_end=DAY.isoformat())
    return [
        CollectorResult(meridian.COLLECTOR, meridian.LAYER, [], progress=[home],
                        progress_source_name=meridian.SOURCE, progress_coverage_start='2026-11-03', **common),
        CollectorResult(falls.ISSUER, falls.LAYER_URL, [permit], report_period_end=DAY.isoformat(),
                        progress=[dict(issued_progress(permit), issued_flag=True)],
                        progress_source_name=falls.SOURCE, progress_coverage_start='2026-11-18', **common)
    ]


class TestReviewedScope(unittest.TestCase):
    def setUp(self):
        self.ledger = PermitProgress()
        self.batches = batches()
        self.cases = self.batches[1].permits
        self.accepted = []
        for b in self.batches:
            self.ledger.observe(b.progress_source_name, b.source_url, b.progress, STAMP,
                                complete=True, coverage_start=b.progress_coverage_start,
                                coverage_end=b.progress_coverage_end)
            self.accepted.append((b, b.progress, STAMP))
        self.before = deepcopy(self.ledger.permits)
        index = gis_scope._index(self.cases)
        fixture = {k: gis_scope._digest(v, index) for k,v in self.before.items()}
        self.assertEqual(set(fixture), {MER, IF})
        self.assertTrue(all(fixture.values()))
        self.enterContext(patch.dict(gis_scope.REVIEWED, fixture, clear=True))

    def project(self, ledger=None, accepted=None, cases=None, generated=STAMP):
        target = self.ledger if ledger is None else ledger
        gis_scope.apply_reviewed_scopes(target, self.cases if cases is None else cases,
            self.accepted if accepted is None else accepted, generated)
        return {k for k,v in target.permits.items() if v.get('work_scope') == SCOPE}

    def test_only_scope_and_no_addition_on_initial_failure(self):
        self.assertEqual(self.project(accepted=[]), set())
        self.assertEqual(self.project(), {MER, IF})
        self.assertEqual(self.ledger.permits, {k: dict(v, work_scope=SCOPE) for k,v in self.before.items()})

    def test_complete_omission_filter_and_repeat_outage(self):
        with TemporaryDirectory() as tmp:
            a,b = Path(tmp)/'ledger', Path(tmp)/'copy'
            self.project()
            self.ledger.save(a,b)
            self.assertEqual(a.read_bytes(), b.read_bytes())
            reloaded = PermitProgress.load(a)
            self.assertEqual(self.project(reloaded, []), {MER,IF})
            self.assertEqual(reloaded.permits, self.ledger.permits)
            omitted = PermitProgress.load(a)
            self.assertEqual(self.project(omitted, [(self.batches[0], [], STAMP)]), {IF})
            omitted.save(a,b)
            self.assertEqual(self.project(PermitProgress.load(a), []), {IF})

    def test_no_fallback_reconstruction_of_missing_site(self):
        self.project()
        self.ledger.permits[MER].pop('address')
        self.ledger.permits[MER].pop('field_evidence')
        with TemporaryDirectory() as tmp:
            a,b = Path(tmp)/'ledger', Path(tmp)/'copy'
            self.ledger.save(a,b)
            restored = PermitProgress.load(a)
            enrich_building_fields(restored,self.cases)
            self.assertTrue(restored.permits[MER]['address'])
            self.assertEqual(self.project(restored, []), {IF})

    def test_recheck_each_final_record(self):
        for key, other in ((MER, IF), (IF, MER)):
            for field, value in [('closed_date','2026-12-17'), ('source_status','VOID'),
                    ('issued_flag',False), ('evidence_conflicts',['date']), ('source_disposition','cancelled'),
                    ('issue_date','2026-12-11'), ('address','103 EXAMPLE'), ('source_name','Other'),
                    ('field_evidence',{}), ('units',0), ('work_scope','remodel')]:
                with self.subTest(key=key,field=field):
                    instance = deepcopy(self.ledger)
                    instance.permits[key][field] = value
                    self.assertEqual(self.project(instance), {other})
                    self.assertEqual(instance.permits[key][field],value)

    def test_current_and_retained_case_changes(self):
        for field, value in [('stage','PLANNING'), ('project_name','Remodel'),
                              ('building_use','Accessory'), ('raw',{})]:
            prior = deepcopy(self.cases)
            setattr(prior[0],field,value)
            self.assertEqual(self.project(deepcopy(self.ledger), cases=prior), {MER})
            inputs = deepcopy(self.accepted)
            setattr(inputs[1][0].permits[0],field,value)
            self.assertEqual(self.project(deepcopy(self.ledger), inputs), {MER})
        self.assertEqual(self.project(cases=self.cases*2), {MER})

    def test_reject_damaged_source_independently(self):
        for field, value in [('status','error'), ('source_url','https://example.org/'),
                             ('progress_source_name','Other'), ('progress_complete',False),
                             ('progress_coverage_end','2026-12-18')]:
            data = deepcopy(self.accepted)
            setattr(data[0][0],field,value)
            self.assertEqual(self.project(deepcopy(self.ledger),data),{IF})
        data = deepcopy(self.accepted)
        data[0][1].append(deepcopy(data[0][1][0]))
        self.assertEqual(self.project(deepcopy(self.ledger),data),{IF})
        self.assertEqual(self.project(deepcopy(self.ledger), self.accepted+self.accepted),set())
        self.assertEqual(self.project(generated='2026-12-17T19:01:00+00:00'),set())

    def test_rollover_keeps_previously_published_fact_only(self):
        self.assertEqual(self.project(generated='2026-12-17T06:55:00+00:00'), {MER,IF})
        b = self.batches[1]
        b.progress_coverage_start, b.progress_coverage_end = '2026-12-18','2027-01-16'
        b.progress, b.permits = [], []
        stamp = '2027-01-16T18:00:00+00:00'
        with TemporaryDirectory() as tmp:
            a = Path(tmp)/'ledger'
            self.ledger.save(a,Path(tmp)/'other')
            retained = PermitProgress.load(a)
            retained.observe(falls.SOURCE, falls.LAYER_URL, [], stamp, complete=True,
                             coverage_start=b.progress_coverage_start, coverage_end=b.progress_coverage_end,
                             default_issuer=('ID', falls.ISSUER))
            self.assertEqual(self.project(retained, [(b,[],stamp)], generated=stamp),{MER,IF})
            self.assertEqual(retained.permits[IF]['last_observed_at'],STAMP)

    def test_pipeline_current_replay_and_outage(self):
        collectors = [meridian.MeridianGISCollector(),falls.IdahoFallsPermitCollector()]
        with TemporaryDirectory() as temp, patch.object(pipeline,'COLLECTORS',collectors), \
                patch.object(pipeline,'datetime',Clock):
            root = Path(temp)
            canonical = root/'data'/'permit-progress.json'
            public = root/'public'/'data'
            for obj,batch in zip(collectors,self.batches):
                self.enterContext(patch.object(obj,'collect',
                    side_effect=[deepcopy(batch),deepcopy(batch),OSError('unavailable')]))
            for i in range(3):
                out = pipeline.run(root)
                self.assertEqual([s['status'] for s in out['sources'][:2]], ['error' if i==2 else 'ok']*2)
                self.assertEqual(canonical.read_bytes(),(public/'permit-progress.json').read_bytes())
                content = json.loads(canonical.read_bytes())
                self.assertEqual({r['key']:r.get('work_scope') for r in content['permits']}, {MER:SCOPE,IF:SCOPE})
                if i:
                    self.assertEqual(content,initial)
                initial=content
                for name,count in [('permit-progress',2),('scout-meridian',1),('scout-idaho-falls',1)]:
                    with (public/(name+'.csv')).open(encoding='utf-8-sig',newline='') as f:
                        self.assertEqual([r['work_scope'] for r in csv.DictReader(f)], [SCOPE]*count)
                    self.assertTrue((public/(name+'.csv.html')).is_file() or name=='permit-progress')
