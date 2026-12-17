'use strict';

const assert = require('node:assert/strict');
const test = require('node:test');
const {datasets, summarize} = require('../public/assets/idaho-dashboard-records.js');

const ledger = (id, fields = {}) => ({
  state: 'ID', issuer: 'Boise', permit_id: id, key: 'ID:BOISE:' + id,
  record_kind: 'building_permit', stage: 'unknown', source_name: 'Official Boise permit ledger',
  source_url: 'https://boise.example/records', ...fields,
});

const opportunity = (id, fields = {}) => ({
  state: 'ID', jurisdiction: 'Boise', permit_number: id, key: 'ID:BOISE:' + id,
  stage: 'PERMITTED', source_name: 'Official opportunity report', classification: 'SINGLE_FAMILY',
  source_url: 'https://boise.example/permits', ...fields,
});

test('the published ledger controls the inventory and only exact same-kind keys enrich rows', () => {
  const buildings = [
    ledger('A', {source_evidence: {permit_type: 'New Single Family Residential', site_address: '100 Example Road'}}),
    ledger('B'), ledger('C', {source_url: 'https://viewer:secret@boise.example/'}),
    ledger('D', {source_evidence: {permit_type: 'New residential building'}}),
  ];
  const plan = ledger('P', {record_kind: 'planning', stage: 'planning'});
  const opportunities = [
    opportunity('A', {classification: 'COMMERCIAL', valuation: 100.25, county: 'Ada', city: 'Boise'}),
    opportunity('B', {key: 'ID:EAGLE:B', jurisdiction: 'Eagle', valuation: 200}),
    opportunity('C', {stage: 'PLANNING', valuation: 300}),
    opportunity('O', {valuation: 400}),
  ];
  const data = datasets({permits: [...buildings, plan]}, {permits: opportunities});
  assert.deepEqual(data.building.map(record => record.permit_number), ['A', 'B', 'C', 'D']);
  assert.deepEqual(data.planning.map(record => record.permit_number), ['P']);
  assert.deepEqual(data.opportunities.map(record => record.permit_number), ['A', 'B', 'C', 'O']);
  const [a, b, c, d] = data.building;
  assert.equal(a.original, buildings[0]);
  assert.equal(a.classification, 'SINGLE_FAMILY');
  assert.equal(a.address, '100 Example Road');
  assert.equal(a.county, 'Ada');
  assert.equal(a.city, 'Boise');
  assert.equal(a.source_url, buildings[0].source_url);
  assert.equal(a.valuation, 100.25);
  assert.equal(a.valuation_origin, opportunities[0].source_name);
  assert.equal(data.opportunities[0].original, opportunities[0]);
  assert.equal(data.opportunities[0].address, a.address);
  assert.equal(b.valuation, null);
  assert.equal(c.valuation, null);
  assert.equal(c.source_url, '');
  assert.equal(d.classification, 'UNKNOWN');
});

test('official stage dates keep received, closed, planning, and verified issuance distinct', () => {
  const records = [
    ledger('A', {stage: 'issued', issued_flag: true, issue_date: '2026-12-07'}),
    ledger('B', {stage: 'closed', issued_flag: true, issue_date: '2026-11-02', closed_date: '2026-12-03'}),
    ledger('C', {stage: 'unknown', issued_flag: true, issue_date: '2026-02-31', received_date: '2026-10-22'}),
    ledger('D', {stage: 'review_approved_no_issue', review_date: '2026-12-09', issue_date: '2026-12-10'}),
    ledger('P', {record_kind: 'planning', stage: 'planning', source_evidence: {planning_agendas: [
      {meeting_date: '2026-12-08'}, {meeting_date: '2026-12-10'}, {meeting_date: '2026-12-04'},
    ]}}),
  ];
  const data = datasets({permits: records}, {});
  assert.deepEqual(data.building.map(row => [row.date_kind, row.source_date, row.issue_date, row.verified_issued]), [
    ['issued', '2026-12-07', '2026-12-07', true],
    ['closed', '2026-12-03', '2026-11-02', true],
    ['application received', '2026-10-22', '', false],
    ['review approved', '2026-12-09', '', false],
  ]);
  assert.equal(data.planning[0].date_kind, 'planning meeting');
  assert.equal(data.planning[0].source_date, '2026-12-10');
});

test('opportunities carry the existing date evidence policy and the original row', () => {
  const records = [
    opportunity('A', {issued_date: '2026-12-10', contractor: 'Example Contractor', valuation: 0}),
    opportunity('B', {issued_date: '12/03/2026', stage: 'APPLICATION', valuation: 20}),
    opportunity('C', {issued_date: '02/31/2026', valuation: ''}),
  ];
  const evidence = row => row.stage === 'APPLICATION' ? 'application received' : 'issued';
  const contractorEvidence = () => 'City-reported contractor';
  const {opportunities} = datasets({}, {permits: records}, {evidence, contractorEvidence});
  assert.deepEqual(opportunities.map(row => [row.source_date, row.issue_date, row.received_date, row.date_kind]), [
    ['2026-12-10', '2026-12-10', '', 'issued'],
    ['2026-12-03', '', '2026-12-03', 'application received'],
    ['', '', '', 'unverified'],
  ]);
  assert.equal(opportunities[0].contractor_evidence, 'City-reported contractor');
  assert.equal(opportunities[0].valuation, 0);
  assert.equal(opportunities[2].valuation, null);
  assert.equal(opportunities[2].original, records[2]);
});

test('summary partitions the complete matching selection and treats explicit zero as reported', () => {
  const rows = [
    {classification: 'SINGLE_FAMILY', verified_issued: true, valuation: 100.1},
    {classification: 'MULTIFAMILY', verified_issued: true, valuation: null},
    {classification: 'COMMERCIAL', verified_issued: true, valuation: 0},
    {classification: 'OTHER', valuation: 2.31},
    {classification: '', valuation: ''},
    {classification: 'UNKNOWN', valuation: '12'},
  ];
  assert.deepEqual(summarize(rows), {
    matching: 6,
    counts: {SINGLE_FAMILY: 1, MULTIFAMILY: 1, COMMERCIAL: 1, OTHER: 1, UNKNOWN: 2},
    valueReported: 3, valuation: 102.41,
    issuedValueReported: 2, issuedValuation: 100.1, otherValueReported: 1, otherValuation: 2.31,
  });
});

test('canonical building facts and precision agree in both results views', () => {
  const record = ledger('A', {address: 'Official address', units: 0, valuation: 1.004,
    field_evidence: {units: {source_name: 'Official unit column'}}});
  const match = opportunity('A', {address: 'Old address', units: 7, valuation: 22});
  const data = datasets({permits: [record]}, {permits: [match]});
  for (const row of [data.building[0], data.opportunities[0]]) {
    assert.equal(row.address, 'Official address');
    assert.equal(row.units, 0);
    assert.equal(row.units_origin, 'Official unit column');
    assert.equal(row.valuation, 1.004);
  }
  assert.equal(summarize([data.building[0], data.opportunities[0]]).valuation, 2.008);
});

test('reviewed City issues do not promote an opportunity placeholder to a contractor', () => {
  const shared = {key: "ID:COEUR D'ALENE:152695-B"};
  const building = ledger('152695-B', {...shared, issuer: "Coeur d'Alene", named_parties: [],
    progress_evidence_version: 'coeur-reviewed-cases-v1'});
  const lead = opportunity('152695-B', {...shared, jurisdiction: "Coeur d'Alene", contractor: 'HOMEOWNER'});
  const data = datasets({permits: [building]}, {permits: [lead]});
  assert.equal(data.building[0].contractor, '');
  assert.equal(data.opportunities[0].contractor, 'HOMEOWNER');
});
