const assert = require('node:assert/strict');
const test = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.resolve(__dirname, '..');
const html = fs.readFileSync(path.join(root, 'public/index.html'), 'utf8');
const script = html.match(/<script>([\s\S]+)<\/script>/)[1].replace(/\nboot\(\)[\s\S]*$/, '');
const payload = JSON.parse(fs.readFileSync(path.join(root, 'public/data/permits.json')));
const progress = JSON.parse(fs.readFileSync(path.join(root, 'public/data/permit-progress.json')));

function runner() {
  const elements = new Map();
  let geoRestricted = false;
  const element = id => {
    if (!elements.has(id)) elements.set(id, {value: id === 'days' ? '30' : id === 'minScore' ? '30' : '',
      innerHTML: '', textContent: '', events: {}, addEventListener(name, cb) {this.events[name] = cb;}, insertAdjacentHTML() {}});
    return elements.get(id);
  };
  const document = {querySelector: s => element(s.slice(1)), querySelectorAll: () => []};
  const D = Date; class FixedDate extends D {constructor(...args) {super(...(args.length ? args : ['2026-12-12T16:00:00Z']));}}
  const window = {PermitGeography: {mount: () => ({setRecords() {}, clear() {geoRestricted = false;}, matches: p => !geoRestricted || p.jurisdiction === 'Boise'})}};
  const context = vm.createContext({window, document, Date: FixedDate, URL, Intl,
    fetch: async url => ({ok: true, json: async () => url.startsWith('data/permits.json') ? payload : {collector_status: [], directory: []}})});
  vm.runInContext(script, context);
  return {context, element, restrict: () => {geoRestricted = true;}};
}

test('every published opportunity is reachable and the full filtered export equals matching rows', async () => {
  const {context, element, restrict} = runner();
  await context.boot();
  assert.match(element('summaryScope').textContent, /Last 30 calendar days.*Score 30\+/);
  restrict(); element('jurisdiction').value = 'Boise'; element('search').value = 'BLD';
  element('showAll').events.click();
  const keys = JSON.parse(vm.runInContext('JSON.stringify(matchingRows.map(p=>p.key))', context));
  assert.equal(keys.length, payload.permits.length);
  assert.deepEqual([...keys].sort(), payload.permits.map(p => p.key).sort());
  assert.equal(Number(element('total').textContent.replaceAll(',', '')), keys.length);
  assert.match(element('count').textContent, /published opportunities.*showing 1–100/);
  assert.match(element('summaryScope').textContent, /All dates.*Any score/);
  const pages = Math.ceil(keys.length / 100);
  let seen = 0;
  for (let page = 0; page < pages; page++) {
    const rows = (element('rows').innerHTML.match(/<tr>/g) || []).length;
    assert.equal(rows, Math.min(100, keys.length - page * 100));
    seen += rows;
    assert.equal(element('nextPage').disabled, page === pages - 1);
    if (page < pages - 1) element('nextPage').events.click();
  }
  assert.equal(seen, keys.length);
  assert.equal(vm.runInContext('csvText(matchingRows).split("\\r\\n").length-2', context), keys.length);
  element('search').value = 'this-record-cannot-exist-938723'; element('search').events.input();
  assert.match(element('count').textContent, /^0 matching.*showing 0–0/);
  assert.equal(element('total').textContent, '0');
  assert.equal(element('export').disabled, true);
});

test('recent date windows use inclusive Mountain calendar days and reject invalid/future dates', () => {
  const {context} = runner();
  assert.equal(context.mountainToday(new Date('2026-12-13T01:00:00Z')), '2026-12-12');
  assert.equal(context.dateCutoff(30, '2026-12-12'), '2026-11-13');
  assert.equal(context.strictSourceDay('2026-02-30'), null);
  assert.equal(context.strictSourceDay('2026-11-13'), '2026-11-13');
});

function detailsRuntime() {
  let lookup;
  const window = {PermitUI: {
    safeExternalUrl(value) {try {const u = new URL(value); return /^https?:$/.test(u.protocol) && !u.username && !u.password && ![...u.searchParams.keys()].some(k => /token|signature/i.test(k)) ? u.href : null;} catch {return null;}},
    detailHref: key => '#permit/' + encodeURIComponent(key),
    installDetails(callback) {lookup = callback; return () => {};}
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
