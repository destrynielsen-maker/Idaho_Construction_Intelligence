'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const html = fs.readFileSync(path.join(__dirname, '../public/index.html'), 'utf8');
const script = html.match(/<script>([\s\S]+)<\/script>/)[1].replace(/\nboot\(\)[\s\S]*$/, '');
const appearanceScript = html.match(/<script id="appearance-initializer">([\s\S]*?)<\/script>/);

function appearanceRuntime({ saved, dark = false, storageDenied = false } = {}) {
  const dataset = {};
  const listeners = {};
  const media = { matches: dark, addEventListener(name, handler) { listeners[name] = handler; } };
  const control = { value: '', addEventListener(name, handler) { listeners[`control-${name}`] = handler; } };
  const window = {
    matchMedia(query) {
      assert.equal(query, '(prefers-color-scheme: dark)');
      return media;
    },
    localStorage: {
      getItem() { if (storageDenied) throw new Error('Storage denied'); return saved; },
      setItem(_key, value) { if (storageDenied) throw new Error('Storage denied'); saved = value; },
    },
  };
  const document = {
    documentElement: { dataset },
    getElementById(id) { assert.equal(id, 'appearance'); return control; },
    addEventListener(name, handler) { listeners[name] = handler; },
  };
  vm.runInNewContext(appearanceScript[1], { window, document });
  return {
    dataset, control, saved: () => saved,
    ready: () => listeners.DOMContentLoaded(),
    choose(value) { control.value = value; listeners['control-change'](); },
    osColor(isDark) { media.matches = isDark; listeners.change(); },
  };
}

test('the saved appearance applies in the head before styles and ignores OS changes until Use System', () => {
  assert(appearanceScript.index < html.indexOf('<style>'));
  const appearance = appearanceRuntime({ saved: 'dark' });
  assert.equal(appearance.dataset.appearance, 'dark');
  appearance.ready();
  assert.equal(appearance.control.value, 'dark');
  appearance.osColor(false);
  assert.equal(appearance.dataset.appearance, 'dark');
  appearance.choose('light');
  assert.equal(appearance.saved(), 'light');
  appearance.osColor(true);
  assert.equal(appearance.dataset.appearance, 'light');
  appearance.choose('system');
  assert.equal(appearance.saved(), 'system');
  assert.equal(appearance.dataset.appearance, 'dark');
  appearance.osColor(false);
  assert.equal(appearance.dataset.appearance, 'light');
});

test('appearance defaults to the device theme when storage is missing or denied', () => {
  for (const options of [{ dark: true }, { dark: true, saved: 'invalid' }, { dark: true, storageDenied: true }]) {
    const appearance = appearanceRuntime(options);
    assert.equal(appearance.dataset.appearance, 'dark');
    appearance.ready();
    assert.equal(appearance.control.value, 'system');
    appearance.choose('light');
    assert.equal(appearance.dataset.appearance, 'light');
  }
});
const source = {
  state: 'ID', issuer: 'Canyon County', source_url: 'https://example.gov/permits',
  last_successful_refresh: '2026-11-28T06:00:00Z', latest_date_covered: '2026-11-26',
};
const approval = {
  ...source, key: 'ID|CANYON COUNTY|BP2026-0879', permit_id: 'BP2026-0879',
  record_kind: 'building_permit', stage: 'review_approved_no_issue', received_date: '2026-11-19',
  review_result: 'Approved', review_date: '2026-11-19', issued_flag: null, issue_date: null,
  closed_date: null, source_status: 'Active / In Progress', inspection_status: 'unknown',
  last_observed_at: '2026-11-28T06:00:00Z', changes: [],
};
const issuance = {
  ...approval, key: 'ID|CANYON COUNTY|BP2026-0839', permit_id: 'BP2026-0839',
  stage: 'issued', received_date: '2026-11-02', review_date: '2026-11-02',
  issued_flag: true, issue_date: '2026-11-12',
  changes: [{ field: 'stage', previous_value: 'review_approved_no_issue', new_value: 'issued',
    observed_at: '2026-11-28T06:00:00Z', event_date: '2026-11-12' }],
};
const planning = { ...approval, key: 'PLAN-1', permit_id: 'PLAN-1', record_kind: 'planning', stage: 'planning' };

function runtime(fetch) {
  const elements = new Map();
  let downloaded;
  class PreviewUrl extends URL {
    static createObjectURL(blob) { downloaded = blob; return 'blob:permit-progress-preview'; }
    static revokeObjectURL() {}
  }
  const document = {
    querySelector(selector) {
      if (!elements.has(selector)) elements.set(selector, {
        value: '', events: new Map(),
        insertAdjacentHTML(_where, markup) { this.options = markup; },
        addEventListener(event, listener) { this.events.set(event, listener); },
      });
      return elements.get(selector);
    },
    createElement() { return { click() {}, remove() {} }; },
    body: { append() {} },
  };
  const context = vm.createContext({ URL: PreviewUrl, Blob, document, fetch, setTimeout: () => {} });
  vm.runInContext(script, context);
  return { context, control: suffix => document.querySelector('#progress-' + suffix), download: () => downloaded.text() };
}

test('public conflict labels are written and escaped alongside the existing source status', () => {
  const { context } = runtime();
  assert.doesNotMatch(context.progressRow(approval), /Conflicting source evidence/);
  const permit = { ...approval, evidence_conflicts: ['Source reports different issue dates', '<img>', '', null] };
  const row = context.progressRow(permit);
  assert.match(row, /stage-review">Building review approved · issuance unverified/);
  assert.match(row, /Active \/ In Progress<details[^>]*><summary>Conflicting source evidence<\/summary>/);
  assert.match(row, /<li>Source reports different issue dates<\/li><li>&lt;img&gt;<\/li>/);
  assert.equal(context.progressStage(permit), 'review_approved_no_issue');
});

test('Hayden issue evidence requires the city report flag and appears in the lead CSV', () => {
  const { context } = runtime();
  const permit = {
    jurisdiction: 'Hayden', permit_number: 'PB26-0001', issued_date: '2026-10-22', stage: 'PERMITTED',
    source_name: 'City of Hayden issued building permit report', contractor: 'Example Builder',
    raw: { issue_date_verified: true, contractor_role: 'City-reported contractor' },
  };
  assert.equal(context.evidence(permit), 'issued');
  assert.equal(context.evidence({ ...permit, raw: { issue_date_verified: false } }), 'unverified');
  assert.equal(context.evidence({ ...permit, jurisdiction: 'Kootenai County' }), 'unverified');
  assert.equal(context.evidence({ ...permit, issued_date: '2026-10-32' }), 'unverified');
  assert.match(context.csvText([permit]), /"PB26-0001","2026-10-22","issued","2026-10-22"/);
  assert.equal(context.contractorEvidence(permit), 'Source-labeled: City-reported contractor');
  assert.equal(context.contractorEvidence({ ...permit, contractor: null }), 'Not reported');
});

test('verified Garden City, Bannock and Caldwell dates appear as issued in opportunities and CSV', () => {
  const { context } = runtime();
  for (const [jurisdiction, source_name, permit_number] of [
    ['Garden City', 'Garden City issued building permit CSV', 'BLDFY2027-0016'],
    ['Bannock County', 'Bannock County monthly issued building permits', 'A-26-2'],
    ['Caldwell', 'City of Caldwell manually reviewed issued building reports', 'BR26-001382'],
  ]) {
    const permit = { jurisdiction, source_name, permit_number, issued_date: '2026-11-24',
      stage: 'PERMITTED', raw: { issue_date_verified: true } };
    assert.equal(context.evidence(permit), 'issued');
    assert.equal(context.evidence({ ...permit, jurisdiction: 'Another issuer' }), 'unverified');
    assert.equal(context.evidence({ ...permit, raw: {} }), 'unverified');
    assert.match(context.csvText([permit]), /"2026-11-24","issued","2026-11-24"/);
  }
});

test('Twin Falls issue evidence and attribution stay with the city issuer', () => {
  const { context } = runtime();
  const permit = {
    jurisdiction: 'Twin Falls', permit_number: 'BP26-FIXTURE', issued_date: '2026-10-29',
    source_name: 'City of Twin Falls monthly issued building permit report', contractor: 'Example Builder',
    raw: { issue_date_verified: true, contractor_role: 'City-reported contractor' },
  };
  assert.equal(context.evidence(permit), 'issued');
  assert.match(context.csvText([permit]), /"BP26-FIXTURE","2026-10-29","issued","2026-10-29"/);
  assert.equal(context.contractorEvidence(permit), 'Source-labeled: City-reported contractor');
  assert.equal(context.evidence({ ...permit, raw: {} }), 'unverified');
  assert.equal(context.evidence({ ...permit, jurisdiction: 'Twin Falls County' }), 'unverified');
});

test('Twin Falls Cityworks appears as verified city issuance in the dashboard and CSV', () => {
  const { context } = runtime();
  const permit = {
    jurisdiction: 'Twin Falls', permit_number: '26-2967', issued_date: '2026-12-02',
    source_name: 'City of Twin Falls issued building permits GIS', raw: { issue_date_verified: true },
  };
  assert.equal(context.evidence(permit), 'issued');
  assert.match(context.csvText([permit]), /"26-2967","2026-12-02","issued","2026-12-02"/);
  assert.equal(context.contractorEvidence(permit), 'Not reported');
  assert.equal(context.evidence({ ...permit, raw: {} }), 'unverified');
  assert.equal(context.evidence({ ...permit, jurisdiction: 'Twin Falls County' }), 'unverified');
  const [card] = context.sourceCardData({ collector_status: [{ source: 'Twin Falls Cityworks' }] });
  assert.equal(card.id, 'twin-falls-city-gis');
  assert.match(card.coverage, /current-month open commercial and multifamily/);
});

test('Jerome issue evidence requires the city report flag and city issuer', () => {
  const { context } = runtime();
  const permit = {
    jurisdiction: 'Jerome', permit_number: 'BLD-26-00001', issued_date: '2026-10-14',
    source_name: 'City of Jerome monthly issued building permit report', raw: { issue_date_verified: true },
  };
  assert.equal(context.evidence(permit), 'issued');
  assert.match(context.csvText([permit]), /"BLD-26-00001","2026-10-14","issued","2026-10-14"/);
  assert.equal(context.contractorEvidence(permit), 'Not reported');
  assert.equal(context.evidence({ ...permit, raw: {} }), 'unverified');
  assert.equal(context.evidence({ ...permit, jurisdiction: 'Jerome County' }), 'unverified');
});

test('building stage filter and CSV distinguish approval and issuance', async () => {
  const { context, control, download } = runtime(async () => ({
    ok: true, json: async () => ({ sources: [source], permits: [approval, issuance, planning] }),
  }));
  await context.bootPermitProgress();
  assert.match(control('building-rows').innerHTML, /BP2026-0879[\s\S]+stage-review">Building review approved · issuance unverified[\s\S]+BP2026-0839[\s\S]+stage-issued">Issued[\s\S]+Issuance"><div>Yes[\s\S]+2026-11-12/);
  assert.doesNotMatch(control('building-rows').innerHTML, /PLAN-1/);
  assert.match(control('sources').innerHTML, /Last successful refresh[\s\S]+Latest official record date<\/dt><dd>Unknown[\s\S]+Verified report or query window<\/dt><dd>Unknown/);

  control('stage').value = 'review_approved_no_issue';
  control('stage').events.get('change')();
  assert.match(control('building-rows').innerHTML, /Inspection"><div>Unknown/);
  assert.doesNotMatch(control('building-rows').innerHTML, /BP2026-0839/);
  control('export').events.get('click')();
  let csv = await download();
  assert.match(csv, /"BP2026-0879","building_permit","review_approved_no_issue","2026-11-19","Approved","2026-11-19","",""/);
  assert.doesNotMatch(csv, /BP2026-0839|PLAN-1/);

  control('stage').value = 'issued';
  control('stage').events.get('change')();
  control('export').events.get('click')();
  csv = await download();
  assert.match(csv, /"BP2026-0839","building_permit","issued","2026-11-02","Approved","2026-11-02","true","2026-11-12"/);
  assert.match(csv, /https:\/\/example.gov\/permits/);
  assert.match(control('building-rows').innerHTML, /Official event date 2026-11-12 · Observed /);

  control('planning-kind').checked = true;
  control('planning-kind').events.get('change')();
  assert.equal(control('building').hidden, true);
  assert.match(control('planning-rows').innerHTML, /PLAN-1/);
  assert.doesNotMatch(control('planning-rows').innerHTML, /Issuance|Inspection|BP2026/);
  control('export').events.get('click')();
  assert.doesNotMatch(await download(), /BP2026/);
});

test('permit progress pages rows but exports all issuer and stage matches', async () => {
  const rows = Array.from({ length: 201 }, (_, index) => ({ ...issuance, permit_id: `P-${index}` }));
  rows.push({ ...approval, issuer: 'Nampa', permit_id: 'N-1' });
  const { context, control, download } = runtime(async () => ({ ok: true, json: async () => ({ sources: [source], permits: rows }) }));
  await context.bootPermitProgress();
  control('issuer').value = JSON.stringify(['ID', 'Canyon County']);
  control('issuer').events.get('change')();
  assert.match(control('page').textContent, /Page 1 of 3/);
  assert.equal(control('building-rows').innerHTML.match(/<tr>/g).length, 100);
  control('next').events.get('click')();
  assert.match(control('page').textContent, /Page 2 of 3/);
  control('export').events.get('click')();
  const csv = await download();
  assert.equal(csv.trim().split('\r\n').length, 202);
  assert.doesNotMatch(csv, /N-1/);
});

test('Ketchum application completion and jobsite are distinct from issuance', () => {
  const { context } = runtime();
  const permit = { ...approval, issuer: 'Ketchum', permit_id: '26-KET-90001', stage: 'unknown',
    received_date: null, review_result: null, review_date: null, issued_flag: null, issue_date: null,
    source_status: 'Application complete', source_evidence: { application_complete_date: '2026-10-20',
      site_address: 'Sample Site', permit_type: 'New Construction Residential' } };
  const row = context.progressRow(permit);
  assert.match(row, /Issuance"><div>Unknown/);
  assert.match(row, /Application complete[\s\S]+2026-10-20[\s\S]+Sample Site/);
  const csv = context.permitProgressCsv([permit], []);
  assert.match(csv, /"application_complete_date","site_address"/);
  assert.match(csv, /"New Construction Residential","2026-10-20","Sample Site"/);
});

test('case-insensitive ID search filters the view and CSV and clearing restores matches', async () => {
  const { context, control, download } = runtime(async () => ({
    ok: true, json: async () => ({ sources: [source], permits: [approval, issuance] }),
  }));
  await context.bootPermitProgress();
  control('search').value = ' bp2026-083 ';
  control('search').events.get('input')();
  assert.match(control('building-rows').innerHTML, /BP2026-0839/);
  assert.doesNotMatch(control('building-rows').innerHTML, /BP2026-0879/);
  control('export').events.get('click')();
  const csv = await download();
  assert.match(csv, /BP2026-0839/);
  assert.doesNotMatch(csv, /BP2026-0879/);

  control('search').value = '';
  control('search').events.get('input')();
  assert.match(control('building-rows').innerHTML, /BP2026-0879[\s\S]+BP2026-0839/);
});

test('escaped source content, safe URLs and CSV formula text', () => {
  const { context } = runtime();
  const suspect = { ...approval, permit_id: '<img src=x>', source_status: '=SUM(1,2)', source_url: 'javascript:alert(1)' };
  const row = context.progressRow(suspect);
  assert.match(row, /&lt;img src=x&gt;/);
  assert.doesNotMatch(row, /<img|javascript:/);
  const csv = context.permitProgressCsv([suspect], []);
  assert.match(csv, /"'=SUM\(1,2\)"/);
  assert.doesNotMatch(csv, /javascript:/);
});

test('freshness is from the exact issuer and source stream', () => {
  const { context } = runtime();
  const common = { ...source, issuer: 'Boise' };
  const reports = [
    { ...common, source_name: 'Boise planning', latest_date_covered: '2026-11-23' },
    { ...common, source_name: 'Boise issued', latest_date_covered: '2026-11-26' },
  ];
  const permit = { ...issuance, issuer: 'Boise', source_name: 'Boise issued', source_url: 'https://example.gov/boise/permit/1' };
  const csv = context.permitProgressCsv([permit], reports);
  assert.match(csv, /"Boise issued","https:\/\/example.gov\/boise\/permit\/1"/);
  assert.match(csv, /2026-11-26/);
  assert.doesNotMatch(csv, /2026-11-23/);
});

test('progress source cards separate latest evidence from a verified window', () => {
  const { context } = runtime();
  const card = context.progressSourceCard({ ...source, latest_official_record_date: '2026-11-24',
    coverage_start: '2026-11-21', coverage_end: '2026-11-27' });
  assert.match(card, /Latest official record date<\/dt><dd>2026-11-24/);
  assert.match(card, /Verified report or query window<\/dt><dd>2026-11-21 to 2026-11-27/);
  assert.doesNotMatch(card, /2026-11-26/);
});

test('permit progress coverage cards use the matching planning or issued report', () => {
  const { context } = runtime();
  const generated_at = '2026-11-28T06:00:00Z';
  const profiles = [
    ['Victor', 'victor-planning'], ['Garden City', 'garden-city'], ['Hailey', 'hailey'],
    ['Blackfoot', 'blackfoot'], ['Moscow', 'moscow'], ['Bannock County', 'bannock-county'],
  ];
  const snapshot = {
    generated_at,
    collector_status: profiles.map(([source]) => ({ source, status: 'ok', records_seen: 3 })),
    reporting_v1: { schema_version: 1, generated_at, sources: profiles.map(([name, id]) => ({
      id, label: name, coverage: name + ' verified scope', collection_outcome: 'success',
      observed_records: 3, last_success_at: generated_at,
      latest_authoritative_date: name === 'Victor' ? null : '2026-11-24',
      latest_date_kind: name === 'Victor' ? null : 'issued',
    })) },
  };
  for (const [name, id] of profiles) {
    const card = context.sourceCardData(snapshot).find(entry => entry.raw?.source === name);
    assert.equal(card.id, id);
    const html = context.sourceCard(card, snapshot);
    assert.ok(html.includes(name + ' verified scope'));
    assert.match(html, name === 'Victor' ? /Planning only[\s\S]+Latest planning date<\/dt><dd>Unknown/
                                       : /Issued building permits[\s\S]+Latest issued date<\/dt><dd>2026-11-24/);
  }
});

test('source health dates use exact issuer and source when two Nampa classes share a URL', () => {
  const { context } = runtime();
  const source_url = 'https://example.gov/nampa/search';
  const snapshot = {
    collector_status: [{source: 'Nampa Commercial', source_url, status: 'degraded',
      progress_issuer: 'Nampa', progress_source_name: 'Commercial scope'}],
    source_health: [
      {state: 'ID', issuer: 'Nampa', source_url, source_name: 'Residential scope', record_kind: 'building_permit',
        latest_official_record_date: '2026-12-15', latest_qualifying_issued_permit_date: '2026-12-14'},
      {state: 'ID', issuer: 'Nampa', source_url, source_name: 'Commercial scope', record_kind: 'building_permit',
        latest_official_record_date: '2026-12-11', latest_qualifying_issued_permit_date: '2026-12-07'},
    ],
  };
  const [card] = context.sourceCardData(snapshot);
  const html = context.sourceCard(card, snapshot);
  assert.match(html, /Latest official source date<\/dt><dd>2026-12-11/);
  assert.match(html, /Latest qualifying permit issue date<\/dt><dd>2026-12-07/);
  assert.doesNotMatch(html, /2026-12-1[45]/);
  delete snapshot.collector_status[0].progress_source_name;
  const [ambiguous] = context.sourceCardData(snapshot);
  assert.equal(ambiguous.dates, null);
});


test('Coeur d’Alene keeps the failed report, discovery filings and manual issues separate', () => {
  const { context } = runtime();
  vm.runInContext("Date.now=()=>Date.parse('2026-12-18T03:10:00Z')",context);
  const city = "Coeur d'Alene";
  const generated_at = '2026-12-18T02:40:11+00:00', reviewed = '2026-12-16T21:46:42-08:00';
  const report = 'https://building.cdaid.org/Reports/IssuedPermits';
  const index = 'https://map.kcgov.us/arcgis/rest/services/Assessor_Layers/MapServer/19';
  const cases = city + ' individual issued dwelling cases', archive = city + ' reviewed historical building cases';
  const snapshot = {
    generated_at,
    collector_status: [
      {source: city, source_url: report, status: 'error', records_seen: 0},
      {source: cases, source_url: index, status: 'degraded', progress_issuer: city, progress_source_name: cases,
        progress_only: true, progress_retained_records: 12, records_seen: 0,
        progress_complete: true, progress_success_at: '2026-12-18T02:59:53+00:00'},
      {source: archive, source_url: report, status: 'manual', progress_issuer: city, progress_source_name: archive,
        progress_only: true, progress_retained_records: 23, records_seen: 23, manual_review_at: reviewed, latest_issued_date: '2026-09-25'},
    ],
    reporting_v1: {schema_version: 1, generated_at, sources: [
      {id: 'coeur-dalene', label: 'Coeur d’Alene', mode: 'automatic', collection_outcome: 'error',
        last_attempt_at: generated_at, latest_date_kind: 'issued', latest_authoritative_date: '2026-12-17',
        date_provenance: 'prior_success', retained_records: 391, observed_records: null},
      {id: 'coeur-dalene-issued-cases', label: cases, mode: 'automatic', collection_outcome: 'unknown',
        last_attempt_at: generated_at, last_success_at: '2026-12-18T02:59:53+00:00',
        latest_date_kind: 'issued', latest_authoritative_date: '2026-10-09',
        retained_records: 12, observed_records: 0},
      {id: 'coeur-dalene-reviewed-cases', label: archive, mode: 'manual', collection_outcome: 'manual_only',
        last_attempt_at: reviewed, last_success_at: reviewed, latest_date_kind: 'issued',
        latest_authoritative_date: '2026-09-25', retained_records: 23, observed_records: 23},
    ]},
    source_health: [
      {source_name: city + ' Issued Permits', source_url: report, status: 'failed',
        last_attempt_at: generated_at, last_successful_refresh: '2026-12-17T18:37:10+00:00',
        latest_official_record_date: '2026-12-17', latest_qualifying_issued_permit_date: '2026-12-17'},
      {source_name: cases, source_url: index, status: 'partial',
        last_attempt_at: generated_at, last_successful_refresh: '2026-12-18T02:59:53+00:00',
        latest_official_record_date: '2026-11-30', latest_qualifying_issued_permit_date: '2026-10-09'},
      {source_name: archive, source_url: report, status: 'manual', last_attempt_at: reviewed,
        last_successful_refresh: null, latest_official_record_date: '2026-09-25', latest_qualifying_issued_permit_date: '2026-09-25'},
    ].map(row => ({...row, state: 'ID', issuer: city, record_kind: 'building_permit'})),
  };
  const cards = data => context.sourceCardData(data).slice(0,3).map(card => context.sourceCard(card,data));
  const [bulk, partial, manual] = cards(snapshot);
  assert.match(bulk,/Issue date age<\/dt><dd>0 days at snapshot \(MT\)/);
  const invalid=structuredClone(snapshot);
  invalid.collector_status[0].progress_error='Conflicting issue dates';
  invalid.collector_status[0].status='ok';
  assert.match(cards(invalid)[0],/Collection failed/);
  assert.doesNotMatch(cards(invalid)[0],/2026-/);
  const incomplete=structuredClone(snapshot);
  incomplete.collector_status[1].progress_complete=false;
  delete incomplete.collector_status[1].progress_success_at;
  incomplete.reporting_v1.sources[1].observed_records=null;
  incomplete.source_health[1].last_successful_refresh='2026-12-17T12:00:00+00:00';
  assert.match(cards(incomplete)[1],/Partial collection/);
  assert.match(cards(incomplete)[1],/New City issues verified this attempt<\/dt><dd>Unknown/);
  const recovered=structuredClone(snapshot);
  Object.assign(recovered.collector_status[0],{status:'ok',progress_complete:true,progress_issuer:city,progress_source_name:city+' Issued Permits'});
  Object.assign(recovered.reporting_v1.sources[0],{collection_outcome:'success',observed_records:51,date_provenance:'current_report'});
  Object.assign(recovered.source_health[0],{status:'successful',last_successful_refresh:'2026-12-18T02:56:00+00:00'});
  assert.match(cards(recovered)[0],/Collection succeeded/);
  recovered.source_health[0].last_successful_refresh='2099-01-01T00:00:00Z';
  assert.match(cards(recovered)[0],/Collection unverified/);
  assert.match(bulk, /Collection failed/);
  assert.match(bulk, /Latest qualifying permit issue date<\/dt><dd>2026-12-17/);
  assert.ok(bulk.includes('Last successful refresh</dt><dd>'+context.safeTimestamp(snapshot.source_health[0].last_successful_refresh)));
  assert.match(bulk, /Observed this attempt<\/dt><dd>Not collected/);
  assert.doesNotMatch(bulk, /2026-09-25|2026-10-09|2026-11-30/);
  assert.match(partial, /Partial collection/);
  assert.match(partial, /Latest source date \(includes discovery\)<\/dt><dd>2026-11-30/);
  assert.match(partial, /Latest qualifying permit issue date<\/dt><dd>2026-10-09/);
  assert.match(partial, /New City issues verified this attempt<\/dt><dd>0/);
  assert.match(partial, /Retained historical records<\/dt><dd>12/);
  assert.match(manual, /Manual review only/);
  assert.ok(manual.includes('Last manual review</dt><dd>'+context.safeTimestamp(reviewed)));
  assert.match(manual, /Reviewed archive rows<\/dt><dd>23/);
  assert.match(manual, /Latest qualifying permit issue date<\/dt><dd>2026-09-25/);
  assert.doesNotMatch(manual, /Last successful|2026-12-17/);

  for (const [i, change] of [
    [0, s => s.source_health.shift()], [0, s => s.source_health.push({...s.source_health[0]})],
    [0, s => s.collector_status[0].progress_source_name = archive],
    [0, s => s.source_health[0].issuer = 'Other'], [0, s => s.source_health[0].state = 'WA'],
    [0, s => s.source_health[0].record_kind = 'planning'], [1, s => s.collector_status[1].source_url = report],
    [1, s => s.source_health[1].latest_qualifying_issued_permit_date = '2026-11-31'],
    [1, s => s.source_health[1].last_successful_refresh = '2099-12-18T03:00:00Z'],
    [1, s => s.collector_status[1].progress_success_at = null],
    [1, s => s.reporting_v1.generated_at = reviewed], [2, s => s.reporting_v1.sources[2].mode = 'automatic'],
    [2, s => s.reporting_v1.sources.push({...s.reporting_v1.sources[2]})],
  ]) {
    const copy = structuredClone(snapshot);
    change(copy);
    const html = cards(copy)[i];
    assert.match(html, i===0 ? /Collection failed/ : /Collection unverified/);
    assert.doesNotMatch(html, /2026-|Collection succeeded|Manual review only/);
  }
});

test('manually reviewed issues stay out of configured automatic checks, even with a mismatched snapshot', () => {
  const {context}=runtime();
  const generated_at='2026-12-17T04:10:00Z', reviewed='2026-12-10T04:00:00Z';
  for(const [source,id] of [
    ['Caldwell City reviewed building reports','caldwell-reviewed-issues'],
    ['Kootenai County iMS reviewed issued dwellings','kootenai-reviewed-issued'],
    ['Kootenai County iMS reviewed historical issues','kootenai-history-issued'],
    ['Kootenai County reviewed weekly issues','kootenai-weekly-reviewed'],
    ['Nampa reviewed November commercial permits','nampa-reviewed-commercial-issues'],
    ['Nampa reviewed November new detached homes','nampa-reviewed-residential-issues'],
  ]){
    const row={id,mode:'manual',collection_outcome:'manual_only',observed_records:2,last_attempt_at:reviewed,last_success_at:reviewed};
    const data={generated_at,collector_status:[{source,status:'manual',records_seen:2,manual_review_at:reviewed}],
      reporting_v1:{schema_version:1,generated_at,sources:[row]}};
    const read=()=>context.sourceCardData(data)[0];
    assert.equal(read().mode,'manual');
    assert.match(context.sourceCard(read(),data),/Manual review only/);
    data.reporting_v1.generated_at=reviewed;
    assert.equal(read().mode,'manual');
    assert.match(context.sourceCard(read(),data),/Collection unverified/);
  }
});

test('jobsite geography uses explicit fields and verified single-county collection scope', () => {
  const location = runtime().context.getJobsiteGeography;
  const find = row => ({...location(row)});
  const meridian = {state:'ID', jurisdiction:'Meridian', source_name:'Meridian permit report'};
  assert.deepEqual(find(meridian), {county:'Ada County', city:'Meridian'});
  assert.deepEqual(find({...meridian, jurisdiction:'Kuna'}), {county:'', city:''});
  assert.deepEqual(find({...meridian, county:'Canyon County'}), {county:'Canyon County', city:''});
  assert.deepEqual(find({...meridian, city:'Other city'}), {county:'', city:'Other city'});
  assert.deepEqual(find({...meridian, state:'NV'}), {county:'', city:''});
  const countyReport = {state:'ID', jurisdiction:'Kootenai County', source_name:'Kootenai County weekly building permit report'};
  assert.deepEqual(find(countyReport), {county:'Kootenai County', city:''});
  assert.deepEqual(find({...countyReport, county:' Kootenai ', city:'Hayden'}), {county:'Kootenai County', city:'Hayden'});
  assert.deepEqual(find({state:'ID', jurisdiction:'Burley', city:'Burley'}), {county:'', city:'Burley'});
});
