const assert = require('node:assert/strict');
const test = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const helperPath = process.env.PERMIT_UI_PATH || [
  path.join(__dirname, '../dashboard-assets/permit-ui-v1.js'),
  path.join(__dirname, '../public/assets/permit-ui-v1.js'),
  path.join(__dirname, 'permit-ui-v1.js'),
].find(fs.existsSync);

function browser(hash = '') {
  let document;
  class Node {
    constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this.style = {}; this.events = {}; this.isConnected = true; }
    set textContent(value) { this.text = String(value); this.children = []; }
    get textContent() { return (this.text || '') + this.children.map(node => typeof node === 'string' ? node : node.textContent).join(''); }
    append(...nodes) { this.children.push(...nodes); }
    replaceChildren(...nodes) { this.text = ''; this.children = nodes; }
    setAttribute(name, value) { this[name] = value; }
    addEventListener(type, callback) { this.events[type] = callback; }
    showModal() { this.open = true; }
    close() { this.open = false; }
    focus() { document.activeElement = this; this.focused = true; }
    get childElementCount() { return this.children.length; }
  }
  const opener = new Node('a');
  document = {body: new Node('body'), activeElement: opener, createElement: tag => new Node(tag)};
  const location = {href: 'https://example.test/dashboard.html' + hash, hash};
  const window = {events: {}, addEventListener(type, callback) { this.events[type] = callback; }};
  const history = {replaceState(_state, _title, value) { const u = new URL(value); location.href = u.href; location.hash = u.hash; }};
  vm.runInNewContext(fs.readFileSync(helperPath, 'utf8'), {window, document, location, history, URL, Intl, Blob});
  return {ui: window.PermitUI, window, document, location, opener};
}

function descendants(node, tag) {
  return [node, ...node.children.flatMap(child => typeof child === 'object' ? descendants(child, tag) : [])]
    .filter(child => !tag || child.tagName === tag.toUpperCase());
}

test('details preserve the exact evidence ID and every published field, including unknowns and nested data', () => {
  const key = 'MT:KALISPELL:R26-160 /?&';
  const b = browser('#permit/' + encodeURIComponent(key));
  const record = {key, zero: 0, flag: false, empty: null, description: '<img src=x onerror=alert(1)>', revisions: [{before: null, after: 'updated'}]};
  const before = JSON.stringify(record);
  let requested;
  b.ui.installDetails(id => {
    requested = id;
    return {title: 'Permit', id, issuer: 'Kalispell', milestone: 'Issued', description: record.description,
      evidenceUrl: 'https://official.example/report.pdf#page=7', evidenceLabel: 'Open official report',
      sourceUrl: 'https://official.example/reports', sourceLabel: 'Browse source reports',
      linkNote: 'Find this permit on page 7.', collectedRecord: record};
  });
  const dialog = descendants(b.document.body, 'dialog')[0];
  assert.equal(requested, key);
  assert.equal(dialog.open, true);
  assert.equal(dialog['aria-labelledby'], 'western-permit-detail-title');
  assert.match(dialog.textContent, /All collected permit fields \(6\)/);
  assert.match(dialog.textContent, /Not reported/);
  assert.match(dialog.textContent, /zero0/);
  assert.match(dialog.textContent, /flagfalse/);
  assert.match(dialog.textContent, /"before": null/);
  assert.match(dialog.textContent, /<img src=x onerror=alert\(1\)>/);
  assert.equal(descendants(dialog, 'img').length, 0);
  const links = descendants(dialog, 'a');
  assert.equal(links[0].textContent, 'Open official report');
  assert.equal(links[0].href, 'https://official.example/report.pdf#page=7');
  assert.equal(links[0].rel, 'noopener noreferrer');
  assert.equal(links[1].textContent, 'Browse source reports');
  assert.match(dialog.textContent, /Find this permit on page 7/);
  assert.equal(JSON.stringify(record), before);
});

test('official navigation rejects unsafe, credentialed, and temporary links', () => {
  const {ui} = browser();
  for (const bad of ['javascript:alert(1)', 'data:text/html,hello', 'https://user:secret@agency.example/permit',
    'https://agency.example/report?token=secret', 'https://agency.example/report?X-Amz-Signature=secret',
    'https://agency.example/report?AuthToken=secret', 'https://agency.example/report?auth_token=secret',
    'https://agency.example/report?auth-token=secret',
    'https://agency.example/report?sig=secret', 'https://agency.example/#/permit?id=1&access_token=secret']) {
    assert.equal(ui.safeExternalUrl(bad), null, bad);
  }
  assert.equal(ui.safeExternalUrl('https://agency.example/report.pdf#page=3'), 'https://agency.example/report.pdf#page=3');
  assert.equal(ui.safeExternalUrl('https://agency.example/query?where=ID%3D7'), 'https://agency.example/query?where=ID%3D7');
});

test('Idaho planning details show matched roles and safe official documents', () => {
  const key = 'ID:VALLEY COUNTY:PUD 26-001';
  const b = browser('#permit/' + encodeURIComponent(key));
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../public/assets/idaho-permit-details.js'), 'utf8'),
    {window: b.window, URL, URLSearchParams});
  const dossier = 'https://www.valleycountyid.gov/departments/PlanningZoning/RedRidgeVillage';
  const progress = {
    key, state: 'ID', issuer: 'Valley County', permit_id: 'PUD 26-001', record_kind: 'planning', stage: 'planning',
    project_name: 'Red Ridge Village', source_url: 'https://www.valleycountyid.gov/meetingfiles/123/agendas/ae.pdf#page=1',
    matched_case_evidence: {
      named_parties: [{name: 'DF Development, LLC', role: 'applicant', source_role: 'Applicant'}],
      documents: [{label: 'County case dossier', source_url: dossier},
        {label: 'Expired token', source_url: 'https://agency.example/plan?token=secret'}],
    },
  };
  const original = JSON.stringify(progress);
  b.window.IdahoPermitDetails.register('progress', [progress]);
  const dialog = descendants(b.document.body, 'dialog')[0];
  assert.match(dialog.textContent, /DF Development, LLC · Applicant/);
  assert.match(dialog.textContent, /Official documents/);
  const links = descendants(dialog, 'a');
  assert.deepEqual(links.map(link => link.href), [progress.source_url, dossier]);
  assert.equal(links[1].textContent, 'County case dossier');
  assert.equal(JSON.stringify(progress), original);
});

test('Caldwell building details retain the issued report and label the separate design approval', () => {
  const key = 'ID:CALDWELL:BC25-000210';
  const b = browser('#permit/' + encodeURIComponent(key));
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../public/assets/idaho-permit-details.js'), 'utf8'),
    {window: b.window, URL, URLSearchParams});
  const issue = 'https://www.cityofcaldwell.org/files/assets/city/v/1/building/documents/permit-apps/october-2026-building-report.pdf#page=1';
  const design = 'https://www.cityofcaldwell.org/files/assets/city/v/1/building/documents/permit-apps/february-2026-city-website.pdf#page=2';
  b.window.IdahoPermitDetails.register('progress', [{
    key, issuer: 'Caldwell', permit_id: 'BC25-000210', record_kind: 'building_permit', stage: 'issued', issued_flag: true,
    issue_date: '2026-10-07', source_url: issue,
    source_evidence: {caldwell_design_review_case: 'DR25-000023', caldwell_design_review_url: design},
  }]);
  const dialog = descendants(b.document.body, 'dialog')[0];
  assert.match(dialog.textContent, /2026-10-07/);
  const links = descendants(dialog, 'a');
  assert.deepEqual(links.map(link => link.href), [issue, design]);
  assert.equal(links[1].textContent, 'City design review DR25-000023');
});

test('Eagle weekly issue evidence keeps the report and earlier listing distinct', () => {
  const key = 'ID:EAGLE:269144', permitNumber = '269144';
  const b = browser('#permit/' + encodeURIComponent(key));
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../public/assets/idaho-permit-details.js'), 'utf8'),
    {window: b.window, URL, URLSearchParams});
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../public/assets/idaho-dashboard-records.js'), 'utf8'),
    {window: b.window, URL, URLSearchParams});
  const issue = 'https://lf.cityofeagle.org/WebLink/DocView.aspx?id=820819&dbid=0&repo=CityofEagle';
  const earlier = 'https://portal.iworq.net/EAGLE/permit/600/29911980';
  const progress = {
    key, state:'ID', issuer:'Eagle', permit_id:permitNumber, record_kind:'building_permit', stage:'issued',
    issued_flag:true, issue_date:'2026-12-09', source_url:issue, source_name:'City of Eagle weekly building permit report',
    progress_evidence_version:'eagle-weekly-report-v1',
    source_evidence:{pdf_sha256:'1'.repeat(64), permit_subtype:'New Home- Single Family'}, named_parties:[],
  };
  const opportunity = {key, state:'ID', jurisdiction:'Eagle', permit_number:permitNumber, source_url:earlier,
    raw:{listing:{permit_number:permitNumber, detail_url:earlier}}, contractor:'Earlier portal firm'};
  const details = b.window.IdahoPermitDetails;
  details.register('opportunity', [opportunity]);
  details.register('progress', [progress]);
  const dialog = descendants(b.document.body, 'dialog')[0];
  const links = descendants(dialog, 'a');
  assert.deepEqual(links.map(link => [link.textContent, link.href]),
    [['Open official weekly issuance report', issue], ['Open earlier listing evidence', earlier]]);
  const clipped = details.details(key);
  assert.deepEqual(Array.from(clipped.parties), []);
  assert.ok(clipped.facts.some(([label, value]) => label === 'Contractor in weekly report' && value === null));
  assert.equal(clipped.collectedRecord.construction_opportunity, opportunity);
  const data = b.window.IdahoDashboardRecords.datasets({permits:[progress]}, {permits:[opportunity]});
  assert.equal(data.building[0].contractor, '');
  assert.equal(data.opportunities[0].contractor, 'Earlier portal firm');

  const contractor = {name:'Report firm', role:'contractor', source_role:'City report Contractor field', source_url:issue};
  details.register('progress', [{...progress, named_parties:[contractor]}]);
  const known = details.details(key);
  assert.deepEqual(Array.from(known.parties, party => [party.name, party.role]), [['Report firm','City report Contractor field']]);
  details.register('progress', [{...progress, progress_evidence_version:'other-source-v1'}]);
  assert.equal(details.details(key).evidenceUrl, earlier);
  const ordinary = b.window.IdahoDashboardRecords.projectLedgerRecord(
    {...progress, progress_evidence_version:'other-source-v1'}, opportunity);
  assert.equal(ordinary.contractor, 'Earlier portal firm');
  const historical = {...progress, source_evidence:{pdf_sha256:'1'.repeat(64)}};
  details.register('progress', [historical]);
  assert.equal(details.details(key).evidenceUrl, earlier);
  assert.equal(b.window.IdahoDashboardRecords.projectLedgerRecord(historical, opportunity).contractor, 'Earlier portal firm');
});

test('Escape closes details, clears only the permit hash, and restores focus', () => {
  const b = browser('#permit/exact-id');
  b.ui.installDetails(() => ({id: 'exact-id', title: 'Permit', collectedRecord: {id: 'exact-id'}}));
  const dialog = descendants(b.document.body, 'dialog')[0];
  let prevented = false;
  dialog.events.cancel({preventDefault() { prevented = true; }});
  assert.equal(prevented, true);
  assert.equal(dialog.open, false);
  assert.equal(b.location.hash, '');
  assert.equal(b.location.href, 'https://example.test/dashboard.html');
  assert.equal(b.opener.focused, true);
});

test('unknown deep links show a clear missing-record message', () => {
  const b = browser('#permit/not-published');
  b.ui.installDetails(() => null);
  assert.match(b.document.body.textContent, /unavailable in the current snapshot/);
});

test('nested published URLs and token fields redact temporary credentials without changing source data', () => {
  const b = browser('#permit/secured');
  const original = {id: 'secured', nested: {AuthToken: 'private-token', source_url: 'https://agency.example/report?AuthToken=secret-value&record=17'},
    links: ['https://user:password@agency.example/report.pdf?sig=signed-value'], description: 'https://agency.example/#/permit?auth_token=hash-secret'};
  const before = JSON.stringify(original);
  b.ui.installDetails(() => ({id: original.id, title: 'Permit', collectedRecord: original}));
  const visible = b.document.body.textContent;
  for (const secret of ['private-token', 'secret-value', 'password', 'signed-value', 'hash-secret']) assert.equal(visible.includes(secret), false, secret);
  assert.match(visible, /record=17/);
  assert.match(visible, /redacted/);
  assert.equal(JSON.stringify(original), before);
});

test('returned refresh callback resolves a deep link after asynchronous datasets arrive', () => {
  const b = browser('#permit/later');
  let record = null;
  const refresh = b.ui.installDetails(() => record);
  assert.match(b.document.body.textContent, /unavailable in the current snapshot/);
  record = {id: 'later', title: 'Newly loaded record', collectedRecord: {id: 'later'}};
  refresh();
  assert.match(b.document.body.textContent, /Newly loaded record/);
  assert.equal(b.document.body.textContent.includes('unavailable in the current snapshot'), false);
});
