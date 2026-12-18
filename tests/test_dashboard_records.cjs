const assert = require('node:assert/strict');
const test = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.resolve(__dirname, '..');
const html = fs.readFileSync(path.join(root, 'public/index.html'), 'utf8');
const script = html.match(/<script>([\s\S]+)<\/script>/)[1].replace(/\nboot\(\)[\s\S]*$/, '');
const model = require('../public/assets/idaho-dashboard-records.js');
const payload = JSON.parse(fs.readFileSync(path.join(root, 'public/data/permits.json')));
const progress = JSON.parse(fs.readFileSync(path.join(root, 'public/data/permit-progress.json')));
const today = payload.generated_at.slice(0, 10);

function selectedValue(id) {
  const menu = html.match(new RegExp('<select id="' + id + '"[^>]*>([\\s\\S]*?)</select>'))?.[1];
  return menu?.match(/<option value="([^"]*)"[^>]*\bselected\b/)?.[1] || '';
}

function fixture(url) {
  if (url.startsWith('data/permits.json')) return payload;
  if (url.startsWith('data/permit-progress.json')) return progress;
  return {collector_status: [], directory: []};
}

function runner({withDetails = false, fetcher} = {}) {
  const elements = new Map();
  let geoRestricted = false;
  const element = id => {
    if (!elements.has(id)) elements.set(id, {value: selectedValue(id),
      innerHTML: '', textContent: '', events: {}, addEventListener(name, cb) {this.events[name] = cb;}, insertAdjacentHTML() {}});
    return elements.get(id);
  };
  const document = {querySelector: s => element(s.slice(1)), querySelectorAll: () => []};
  const D = Date; class FixedDate extends D {constructor(...args) {super(...(args.length ? args : [today+'T16:00:00Z']));}}
  const window = {IdahoDashboardRecords: model,
    PermitGeography: {mount: () => ({setRecords() {}, clear() {geoRestricted = false;}, matches: p => !geoRestricted || p.jurisdiction === 'Boise'})}};
  if (withDetails) window.IdahoPermitDetails = detailsRuntime().api;
  const context = vm.createContext({window, document, Date: FixedDate, URL, Intl,
    fetch: fetcher || (async url => ({ok: true, json: async () => fixture(url)}))});
  vm.runInContext(script, context);
  return {context, element, restrict: () => {geoRestricted = true;}};
}

function matching(context) {
  return JSON.parse(vm.runInContext('JSON.stringify(matchingRows.map(p=>p.key))', context));
}

function exported(context) {
  const rows = [];
  let cells = [];
  const csv = vm.runInContext('csvText(matchingRows)', context);
  for (const [, field, separator] of csv.matchAll(/"((?:[^"]|"")*)"([,\r])/g)) {
    cells.push(field.replaceAll('""', '"'));
    if (separator === '\r') {
      rows.push(cells);
      cells = [];
    }
  }
  const headers = rows.shift();
  assert.ok(headers);
  assert.equal(cells.length, 0);
  return rows.map(row => {
    assert.equal(row.length, headers.length);
    return Object.fromEntries(headers.map((header, index) => [header, row[index]]));
  });
}

function choose(element, id, value) {
  element(id).value = value;
  element(id).events.change();
}

const numberText = element => Number(element.textContent.replaceAll(',', ''));

test('the complete building ledger opens by default while source and progress sections start collapsed', async () => {
  for (const id of ['source-coverage', 'collector-health', 'permit-progress', 'data-notes']) {
    const summary = html.match(new RegExp('<details id="' + id + '"[^>]*>'))?.[0];
    assert.ok(summary && !/\bopen\b/.test(summary), id);
    assert.ok(html.indexOf(summary) > html.indexOf('id="permit-results"'), id);
  }
  const {context, element} = runner();
  await context.boot();
  const building = progress.permits.filter(row => row.record_kind === 'building_permit');
  assert.equal(element('record-view').value, 'building');
  assert.equal(element('days').value, '0');
  assert.equal(element('minScore').value, '0');
  assert.deepEqual(matching(context).sort(), building.map(row => row.key).sort());
  assert.equal(numberText(element('total')), building.length);
  assert.match(element('summaryScope').textContent, /^Published building permits: .*Matching filters: .*Showing 1–100$/);
  const types = ['single','multi','commercial','other'];
  assert.equal(types.reduce((sum, id) => sum + numberText(element(id)), 0), building.length);
  const csv = exported(context);
  assert.deepEqual(csv.map(row => row.key).sort(), building.map(row => row.key).sort());
  assert.ok(csv.every(row => row.record_kind === 'building_permit'));
  const value = csv.filter(row => row.valuation !== '');
  const cents = value.reduce((sum, row) => sum + Math.round(Number(row.valuation) * 100), 0);
  assert.equal(element('valuationCoverage').textContent,
    `Value reported for ${value.length.toLocaleString('en-US')} of ${building.length.toLocaleString('en-US')} records`);
  assert.equal(Math.round(Number(element('valuation').textContent.replace(/[^0-9.]/g, '')) * 100), cents);
  assert.ok(value.every(row => row.valuation_currency === 'USD' && row.valuation_origin));
  const before = ['total',...types,'valuation','valuationCoverage'].map(id => element(id).textContent);
  element('nextPage').events.click();
  assert.match(element('summaryScope').textContent, /Showing 101–200$/);
  assert.deepEqual(['total',...types,'valuation','valuationCoverage'].map(id => element(id).textContent), before);
  assert.deepEqual(exported(context), csv);
  choose(element, 'evidence', 'issued');
  const verified = building.filter(row => row.issued_flag === true && context.strictSourceDay(row.issue_date));
  assert.deepEqual(matching(context).sort(), verified.map(row => row.key).sort());
  assert.ok(exported(context).every(row => Boolean(row.verified_issue_date)));
});

test('all published opportunities and planning records remain reachable and reset returns to building', async () => {
  const {context, element, restrict} = runner();
  await context.boot();
  choose(element, 'record-view', 'opportunities');
  const keys = matching(context);
  assert.deepEqual([...keys].sort(), payload.permits.map(row => row.key).sort());
  assert.equal(element('days').value, '0');
  assert.equal(element('minScore').value, '0');
  assert.match(element('summaryScope').textContent, /^Published sales opportunities: /);
  const pages = Math.ceil(keys.length / 100);
  for (let page = 0; page < pages; page++) {
    const visible = (element('rows').innerHTML.match(/<tr data-record-key=/g) || []).length;
    assert.equal(visible, Math.min(100, keys.length - page * 100));
    assert.equal(element('nextPage').disabled, page === pages - 1);
    if (page < pages - 1) element('nextPage').events.click();
  }
  assert.deepEqual(exported(context).map(row => row.key), keys);
  choose(element, 'days', '30');
  choose(element, 'minScore', '30');
  const end = context.mountainToday(), start = context.dateCutoff(30, end);
  const expected = payload.permits.filter(row => {
    const day = context.strictSourceDay(row.issued_date);
    return day && day >= start && day <= end && row.score >= 30;
  });
  assert.deepEqual(matching(context).sort(), expected.map(row => row.key).sort());
  const value = expected.filter(row => Number.isFinite(row.valuation));
  assert.equal(element('valuationCoverage').textContent,
    `Value reported for ${value.length.toLocaleString('en-US')} of ${expected.length.toLocaleString('en-US')} records`);
  const total = value.reduce((sum, row) => sum + Math.round(row.valuation * 100), 0);
  assert.equal(Math.round(Number(element('valuation').textContent.replace(/[^0-9.]/g, '')) * 100), total);
  choose(element, 'record-view', 'planning');
  const plans = progress.permits.filter(row => row.record_kind === 'planning');
  assert.deepEqual(matching(context).sort(), plans.map(row => row.key).sort());
  assert.ok(exported(context).every(row => row.record_kind === 'planning' && !row.verified_issue_date));
  element('search').value = 'this-record-cannot-exist-938723';
  element('search').events.input();
  assert.match(element('count').textContent, /No records match these filters/);
  assert.equal(element('total').textContent, '0');
  assert.equal(element('export').disabled, true);
  restrict();
  element('showAll').events.click();
  assert.equal(element('record-view').value, 'building');
  assert.equal(element('search').value, '');
  assert.equal(numberText(element('total')), progress.permits.length - plans.length);
});

test('recent date windows use inclusive Mountain calendar days and reject invalid/future dates', () => {
  const {context} = runner();
  assert.equal(context.mountainToday(new Date('2026-12-13T01:00:00Z')), '2026-12-12');
  assert.equal(context.dateCutoff(30, '2026-12-12'), '2026-11-13');
  assert.equal(context.strictSourceDay('2026-02-30'), null);
  assert.equal(context.strictSourceDay('2026-11-13'), '2026-11-13');
});

test('strict legacy listing dates remain filterable without becoming verified issuance', async () => {
  const {context, element} = runner();
  await context.boot();
  choose(element, 'record-view', 'opportunities');
  assert.equal(context.strictSourceDay('08/17/2026'), '2026-08-17');
  assert.equal(context.strictSourceDay('02/30/2026'), null);
  assert.equal(context.strictSourceDay('13/01/2026'), null);
  assert.equal(context.strictSourceDay('02/29/2025'), null);
  element('days').value = '365';
  element('days').events.change();
  const keys = JSON.parse(vm.runInContext('JSON.stringify(matchingRows.map(p=>p.key))', context));
  const retained = payload.permits.filter(p => p.issued_date === '08/17/2026');
  assert.equal(retained.length, 4);
  for (const record of retained) {
    assert.ok(keys.includes(record.key), record.key + ' remains in Last year');
    assert.equal(context.evidence(record), 'unverified');
  }
});

test('later opportunity data refreshes already visible progress links without changing filters', async () => {
  let releaseOpportunities;
  const delayed = new Promise(resolve => {releaseOpportunities = resolve;});
  const fetcher = async url => {
    if (url.startsWith('data/permits.json')) await delayed;
    const data = url.startsWith('data/permits.json') ? payload :
      url.startsWith('data/permit-progress.json') ? progress : {collector_status: [], directory: []};
    return {ok: true, json: async () => data};
  };
  const {context, element} = runner({withDetails: true, fetcher});
  const pending = context.boot();
  await context.bootPermitProgress();
  element('progress-search').value = '267765';
  element('progress-search').events.input();
  const count = element('progress-count').textContent;
  assert.match(element('progress-building-rows').innerHTML, /DocView\.aspx\?id=816425/);
  assert.doesNotMatch(element('progress-building-rows').innerHTML, /portal\.iworq\.net/);
  releaseOpportunities();
  await pending;
  assert.equal(element('progress-search').value, '267765');
  assert.equal(element('progress-count').textContent, count);
  assert.match(element('progress-building-rows').innerHTML, /portal\.iworq\.net\/EAGLE\/permit\/600\/29732469/);
});

function detailsRuntime(onDisplay = () => {}) {
  let lookup;
  const window = {IdahoDashboardRecords: model, PermitUI: {
    safeExternalUrl(value) {try {const u = new URL(value); return /^https?:$/.test(u.protocol) && !u.username && !u.password && ![...u.searchParams.keys()].some(k => /token|signature/i.test(k)) ? u.href : null;} catch {return null;}},
    detailHref: key => '#permit/' + encodeURIComponent(key),
    installDetails(callback) {lookup = callback; onDisplay(lookup); return () => onDisplay(lookup);}
  }};
  vm.runInNewContext(fs.readFileSync(path.join(root, 'public/assets/idaho-permit-details.js'), 'utf8'), {window, URL, URLSearchParams});
  return {api: window.IdahoPermitDetails, lookup: key => lookup(key)};
}

test('opportunity and progress details preserve every published field and exact stable identity', () => {
  const {api, lookup} = detailsRuntime();
  const before = JSON.stringify([payload, progress]);
  api.register('opportunity', payload.permits);
  api.register('progress', progress.permits);
  for (const record of payload.permits) assert.deepEqual(lookup(record.key).collectedRecord.construction_opportunity, record);
  for (const record of progress.permits) assert.deepEqual(lookup(record.key).collectedRecord.permit_progress, record);
  const control = payload.permits.find(p => p.permit_number === 'C-MULTI-2025-0020');
  assert.match(lookup(control.key).description, /42/);
  assert.match(api.actions(control), /View details/);
  assert.match(api.actions(control), /target="_blank"/);
  assert.equal(JSON.stringify([payload, progress]), before);
});

test('exact record queries require the recorded identifier and report/portal links stay labeled', () => {
  const {api} = detailsRuntime();
  for (const source of ['Canyon County DSD Building Permit Tracker', 'City of Post Falls Building Permits GIS']) {
    const p = payload.permits.find(p => p.source_name === source);
    const result = api.evidenceLink(p), url = new URL(result.url);
    assert.match(result.label, /record data/);
    assert.ok(url.searchParams.get('where').includes("'" + p.permit_number + "'"));
    const mismatch = api.evidenceLink({...p, permit_number: 'WRONG-ID'});
    assert.match(mismatch.label, /source layer/);
  }
  const report = payload.permits.find(p => p.permit_number === 'C-MULTI-2025-0020');
  assert.equal(api.evidenceLink(report).label, 'Open official report');
  assert.equal(api.evidenceLink({permit_number:'1',source_url:'javascript:alert(1)'}).url, null);
  assert.equal(api.evidenceLink({permit_number:'1',source_url:'https://agency.test/file?AuthToken=secret'}).url, null);
  const search = payload.permits.find(p => p.source_name === 'Boise Development Tracker');
  assert.equal(api.evidenceLink(search).label, 'Search official portal');
});

test('query scope rejects broad predicates, duplicate where parameters, foreign hosts and wrong issuers', () => {
  const {api} = detailsRuntime();
  const families = new Map();
  for (const record of [...payload.permits, ...progress.permits]) {
    const url = new URL(record.source_url);
    if (url.searchParams.has('where')) families.set(url.origin + url.pathname.toLowerCase(), record);
  }
  assert.equal(families.size, 6);
  for (const record of families.values()) {
    assert.equal(api.evidenceLink(record).rank, 4);
    const alter = fn => {
      const url = new URL(record.source_url); fn(url);
      return {...record, source_url: url.href, source_status_url: record.source_status_url ? url.href : undefined};
    };
    assert.ok(api.evidenceLink(alter(url => url.searchParams.set('where', url.searchParams.get('where') + ' OR 1=1'))).rank < 4);
    assert.ok(api.evidenceLink(alter(url => url.searchParams.append('where', '1=1'))).rank < 4);
    assert.ok(api.evidenceLink(alter(url => url.searchParams.append('WHERE', '1=1'))).rank < 4);
    assert.ok(api.evidenceLink(alter(url => {url.hostname = 'unrelated.invalid';})).rank < 4);
    assert.ok(api.evidenceLink({...record, key: undefined, jurisdiction: 'Other issuer', issuer: 'Other issuer'}).rank < 4);
    const id = record.permit_number || record.permit_id;
    assert.ok(api.evidenceLink(alter(url => url.searchParams.set('where', "OtherField = '" + id + "'"))).rank < 4);
  }
  const ada = [...families.values()].find(record => record.issuer === 'Ada County');
  const url = new URL(ada.source_url);
  url.searchParams.set('where', url.searchParams.get('where').replace(" AND AppDivision = 'BL'", ''));
  assert.ok(api.evidenceLink({...ada, source_url: url.href, source_status_url: ada.source_status_url ? url.href : undefined}).rank < 4);
});

test('native portal links remain bound to their issuer and supplied case identity', () => {
  const {api} = detailsRuntime();
  const boise = payload.permits.find(p => p.source_name === 'City of Boise Accela Citizen Access');
  const nampa = payload.permits.find(p => p.source_name === 'City of Nampa Civic Access');
  const eagle = payload.permits.find(p => p.source_name === 'Eagle iWorQ Permit Portal');
  for (const record of [boise, nampa, eagle]) {
    assert.equal(api.evidenceLink(record).rank, 5);
    assert.ok(api.evidenceLink({...record, key: undefined, jurisdiction: 'Canyon County'}).rank < 5);
    assert.ok(api.evidenceLink({...record, permit_number: 'WRONG-ID'}).rank < 5);
  }
  const boiseUrl = new URL(boise.source_url);
  boiseUrl.searchParams.append('capID3', 'OTHER');
  assert.ok(api.evidenceLink({...boise, source_url: boiseUrl.href}).rank < 5);
  assert.ok(api.evidenceLink({...boise, raw: {...boise.raw, capID3: 'OTHER'}}).rank < 5);
  const caseId = new URL(nampa.source_url).hash.slice('#/permit/'.length);
  assert.equal(api.evidenceLink({...nampa, raw: {...nampa.raw, case_id: caseId}}).rank, 5);
  assert.ok(api.evidenceLink({...nampa, raw: {...nampa.raw, case_id: '00000000-0000-0000-0000-000000000000'}}).rank < 5);
  assert.ok(api.evidenceLink({...eagle, raw: {...eagle.raw, listing: {...eagle.raw.listing, permit_number: 'WRONG-ID'}}}).rank < 5);
});

test('details show a supported scope independently of building use and preserve issuance', () => {
  const {api, lookup} = detailsRuntime();
  const row = {key: 'ID:MERIDIAN:FIXTURE', issuer: 'Meridian', permit_id: 'FIXTURE',
    record_kind: 'building_permit', stage: 'issued', issued_flag: true, issue_date: '2026-12-01',
    source_url: 'https://example.invalid/', work_scope: 'new_construction'};
  api.register('progress', [row]);
  const check = () => {
    const detail = lookup(row.key);
    assert.equal(detail.officialDate, row.issue_date);
    const facts = new Map(detail.facts);
    assert.equal(facts.get('Work scope'), 'New construction');
    assert.equal(facts.has('Building use'), false);
  };
  check();
  api.register('opportunity', [{key: row.key, permit_number: row.permit_id, jurisdiction: row.issuer,
    stage: 'PERMITTED', source_url: row.source_url}]);
  check();
  for (const work_scope of [null, 'unreviewed', 'constructor', ['new_construction'], {toString: 'bad'}]) {
    api.register('progress', [{...row, building_subtype: 'single_family', work_scope}]);
    const facts = new Map(lookup(row.key).facts);
    assert.equal(facts.get('Building use'), 'Single-family');
    assert.equal(facts.has('Work scope'), false);
  }
});

test('Canyon work scope filters the matching export and preserves official stage in details', async () => {
  const examples = new Map([
    ['BP2023-0982', ['single_family', 'new_construction']],
    ['BP2023-0980', ['single_family', 'addition']],
    ['BP2023-0981', ['unknown', 'unspecified']],
  ]);
  const records = progress.permits.filter(row => row.issuer === 'Canyon County' && examples.has(row.permit_id))
    .map(row => {
      const [building_subtype, work_scope] = examples.get(row.permit_id);
      return {...row, building_subtype, work_scope};
    });
  assert.equal(records.length, 3);
  const fetcher = async url => ({ok: true, json: async () => url.startsWith('data/permit-progress.json')
    ? {...progress, permits: records} : fixture(url)});
  const {context, element} = runner({withDetails: true, fetcher});
  await context.boot();
  choose(element, 'work-scope', 'addition');
  const [addition] = exported(context);
  assert.equal(addition.permit_number, 'BP2023-0980');
  assert.equal(addition.building_subtype, 'single_family');
  assert.equal(addition.work_scope, 'addition');
  assert.equal(addition.verified_issue_date, '2023-12-27');
  assert.equal(addition.observed_stage, 'closed');
  assert.match(element('rows').innerHTML, /Work scope: Addition/);
  assert.doesNotMatch(element('rows').innerHTML, /BP2023-098[12]/);
  const detail = context.window.IdahoPermitDetails.details(addition.key);
  assert.equal(detail.officialDate, '2023-12-27');
  assert.equal(new Map(detail.facts).get('Work scope'), 'Addition');
  assert.equal(new Map(detail.facts).get('Building use'), 'Single-family');
  choose(element, 'work-scope', 'new_construction');
  assert.deepEqual(exported(context).map(row => row.permit_number), ['BP2023-0982']);
});

test('finds the same Maplewood planning record and notice date by both official IDs', async () => {
  const row = {
    key: 'ID:POST FALLS:SUBD-26-7', state: 'ID', issuer: 'Post Falls', permit_id: 'SUBD-26-7',
    project_name: 'Maplewood Annexation and Subdivision', record_kind: 'planning', stage: 'planning',
    source_url: 'https://www.postfalls.gov/447/Maplewood-Annexation-Subdivision',
    matched_case_evidence: {
      official_case_ids: ['SUBD-26-7', 'ANNX-26-14'],
      notice_date: '2026-11-28', scheduled_hearing_date: '2026-12-16', proposed_lots: 28
    }
  };
  const fetcher = async url => ({ok: true, json: async () => url.startsWith('data/permit-progress.json')
    ? {...progress, permits: [row]} : fixture(url)});
  const {context, element} = runner({fetcher});
  await context.boot();
  assert.equal(matching(context).length, 0);
  choose(element, 'record-view', 'planning');
  for (const caseId of row.matched_case_evidence.official_case_ids) {
    element('search').value = caseId;
    element('search').events.input();
    assert.deepEqual(matching(context), [row.key]);
    const [exportedRow] = exported(context);
    assert.equal(exportedRow.source_date, '2026-11-28');
    assert.equal(exportedRow.date_evidence, 'planning notice');
    assert.equal(exportedRow.verified_issue_date, '');
    assert.equal(exportedRow.units, '');
    assert.match(element('rows').innerHTML, /Planning notice date/);
  }
});

test('monthly City reports do not backfill a withheld contractor with a mixed contact cell', () => {
  const p = {record_kind:'building_permit', key:'ID:HAYDEN:PB99-0001', issuer:'Hayden', stage:'issued',
    progress_evidence_version:'city-issued-contractor-v1', named_parties:[]};
  const candidate = {key:p.key, stage:'PERMITTED', contractor:'Unverified contact'};
  assert.equal(model.projectLedgerRecord(p,candidate).contractor, '');
  p.named_parties = [{name:'Example LLC',role:'contractor',source_role:'Contractor'}];
  assert.equal(model.projectLedgerRecord(p,candidate).contractor, 'Example LLC');
  assert.equal(model.projectLedgerRecord({...p,progress_evidence_version:null,named_parties:[]},candidate).contractor,
    'Unverified contact');
});

if (process.env.REVIEWED_COUNTY_DATA) {
  test('reviewed opportunities match detail, mobile rows and filtered CSV', async () => {
    const data = JSON.parse(fs.readFileSync(process.env.REVIEWED_COUNTY_DATA));
    const fetcher = async url => ({ok: true, json: async () =>
      url.startsWith('data/permits.json') ? data : fixture(url)});
    const {context, element} = runner({withDetails: true, fetcher});
    await context.boot();
    choose(element, 'record-view', 'opportunities');
    const corrected = data.permits.filter(p => p.raw?.weekly_field_review);
    assert.equal(corrected.length, 5);
    for (const p of corrected) {
      element('search').value = p.permit_number;
      element('search').events.input();
      const row = exported(context).find(r => r.key === p.key);
      assert.ok(row && row.verified_issue_date === p.issued_date && row.source_url === p.source_url);
      assert.ok(row.site_address === p.address && row.project_name === p.project_name);
      assert.ok(row.reported_contractor === (p.contractor || '') && Number(row.valuation) === p.valuation);
      const html = element('rows').innerHTML;
      assert.ok(html.includes(p.permit_number) && html.includes('data-label="Reported builder"'));
      if (p.address) assert.ok(html.includes(p.address));
      const detail = context.window.IdahoPermitDetails.details(p.key).collectedRecord.construction_opportunity;
      assert.ok(detail.address === p.address && detail.contractor === p.contractor && detail.valuation === p.valuation);
      if (p.permit_number === 'RES26-1463') {
        assert.ok(!row.site_address && !detail.owner && !detail.raw.context && !row.project_name.includes('|'));
      }
    }
  });
}

test('Cityworks opportunities agree with issued building IDs, Mountain dates, details and filtered CSV', async () => {
  const {context,element}=runner({withDetails:true});
  await context.boot();
  const expected=payload.permits.filter(p=>p.jurisdiction==='Idaho Falls' && p.source_name==='City of Idaho Falls Cityworks GIS');
  const verified=new Map(progress.permits.filter(p=>p.issuer==='Idaho Falls' && p.record_kind==='building_permit' &&
    p.issued_flag===true && p.stage==='issued').map(p=>[p.key,p.issue_date]));
  assert.ok(expected.length>=51 && verified.size>=52);
  choose(element,'record-view','opportunities');
  choose(element,'jurisdiction','Idaho Falls');
  choose(element,'evidence','issued');
  for(const period of ['0','30','90','365']){
    choose(element,'days',period);
    const end=context.mountainToday(), start=context.dateCutoff(Number(period),end);
    const targets=expected.filter(p=>!start || (p.issued_date>=start && p.issued_date<=end));
    const rows=exported(context);
    assert.deepEqual(rows.map(r=>r.key).sort(),targets.map(p=>p.key).sort());
    for(const row of rows){
      assert.equal(row.date_evidence,'issued');
      assert.equal(row.verified_issue_date,verified.get(row.key));
      assert.equal(row.source_date,row.verified_issue_date);
      assert.equal(row.observed_stage,'PERMITTED');
    }
  }
  choose(element,'days','0');
  const p=expected.find(p=>p.permit_number==='COM26-00002');
  assert.equal(context.evidenceDate(p,'issued'),'2026-12-08');
  assert.equal(context.evidenceDate(p,'application received'),'');
  assert.ok(!matching(context).includes('ID:IDAHO FALLS:RES26-00380'));
  const detail=context.window.IdahoPermitDetails.details(p.key).collectedRecord;
  assert.equal(detail.construction_opportunity.issued_date,verified.get(p.key));
  assert.match(element('rows').innerHTML,/Verified issued/);
  choose(element,'evidence','unverified');
  assert.deepEqual(matching(context),[]);
});

test('Cityworks verification requires exact source, case, type, original issuance and independent ledger', async () => {
  const {context}=runner();
  await context.boot();
  const p=payload.permits.find(p=>p.key==='ID:IDAHO FALLS:COM26-00002');
  const row=progress.permits.find(r=>r.key===p.key);
  const check=(o,l)=>context.verifiedFallsIssue(o,l);
  assert.ok(check(p,row));
  assert.equal(context.evidence({...p,source_name:'Meridian permit report'}),'unverified');
  for(const changes of [
    {key:'ID:OTHER:'+p.permit_number},{state:'WA'},{jurisdiction:'Twin Falls'},{source_name:'Other'},
    {permit_number:'COM26-99999'},{permit_type:'Res New Construction Permit'},{qualifies:false},
    {issued_date:'2026-12-03'},{stage:'PLANNING'},{status:'VOID'},
    {source_url:p.source_url.replace('FeatureServer/52','FeatureServer/53')},
    {source_url:p.source_url.replace('app04.','other.')},{source_url:p.source_url+'&where=1%3D1'},
    {source_url:p.source_url.replace(p.permit_number,'COM26-99999')},
  ])assert.equal(check({...p,...changes},row),false);
  for(const change of [
    {issue_date_verified:1},{issue_date_verified:false},{official_case_object_id:null},
    {official_case_object_id:0},{official_permit_type:'Alteration'},{official_status:'VOID'},
    {official_issue_timestamp_ms:'1796765502000'},{official_issue_timestamp_ms:8.7e15},
    {official_issue_timestamp_ms:Date.parse('2026-12-08T06:59:59Z')},
  ])assert.equal(check({...p,raw:{...p.raw,...change}},row),false);
  for(const change of [
    {issuer:'Other'},{state:'OR'},{record_kind:'planning'},{permit_id:'OTHER'},{key:'other'},
    {issued_flag:1},{issue_date:'2026-12-03'},{source_status:'CANCELLED'},{stage:'closed'},
    {source_disposition:'void'},{closed_date:'2026-12-09'},{evidence_conflicts:['date']},
    {source_name:'Other'},{source_url:''},{source_status_url:''},
  ])assert.equal(check(p,{...row,...change}),false);
  const start=Date.parse('2026-12-08T07:00:00Z');
  assert.ok(check({...p,raw:{...p.raw,official_issue_timestamp_ms:start}},row));
  for(const [ledger,offers] of [
    [[],[p]],[[row,row],[p]],[[row],[p,p]],[[row],[p,{...p,key:'other'}]],
    [[row],[p,{...p,source_name:'Other',jurisdiction:'Other'}]],
  ])assert.ok(!context.indexFallsIssues(ledger,offers).has(p.key));
  const fetcher=async url=>({ok:!url.startsWith('data/permit-progress.json'),json:async()=>fixture(url)});
  const missing=runner({fetcher});
  await missing.context.boot();
  assert.equal(missing.context.evidence(p),'unverified');
  const malformed=runner({fetcher:async url=>({ok:true,json:async()=>url.startsWith('data/permits.json')
    ? {...payload,generated_at:123} : fixture(url)})});
  await malformed.context.boot();
  assert.equal(malformed.context.evidence(p),'unverified');
});

test('deep-linked Cityworks details refresh during registration in either snapshot order',async()=>{
  const key='ID:IDAHO FALLS:COM26-00002';
  for(const second of ['data/permit-progress.json','data/permits.json']){
    const seen=[];
    let release;
    const gate=new Promise(resolve=>{release=resolve;});
    const {context}=runner({fetcher:async url=>{
      if(url.startsWith(second))await gate;
      return {ok:true,json:async()=>fixture(url)};
    }});
    context.window.IdahoPermitDetails=detailsRuntime(read=>{
      seen.push(Object.fromEntries(read(key).facts)['Listing date evidence']);
    }).api;
    const pending=context.boot();
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(seen.length,1);
    assert.notEqual(seen[0],'issued');
    release();
    await pending;
    assert.equal(seen.length,2);
    assert.equal(seen[1],'issued');
  }
});
