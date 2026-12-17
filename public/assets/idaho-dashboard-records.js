(function (root) {
  'use strict';

  const classifications = ['SINGLE_FAMILY', 'MULTIFAMILY', 'COMMERCIAL', 'OTHER', 'UNKNOWN'];
  const buildingUseLabels = Object.freeze({
    single_family: 'Single-family', townhome: 'Townhome', multifamily: 'Multifamily',
    commercial: 'Commercial', accessory_other: 'Accessory or other',
    residential_unspecified: 'Residential, subtype unspecified', unknown: 'Unknown',
  });
  const workScopeLabels = Object.freeze({
    new_construction: 'New construction', addition: 'Addition', remodel_alteration: 'Remodel or alteration',
    tenant_improvement: 'Tenant improvement', trade_work: 'Trade work', accessory_structure: 'Accessory structure',
    utility_structure: 'Utility structure', repair: 'Repair',
    demolition: 'Demolition', unspecified: 'Unspecified',
  });
  const useClassifications = {
    single_family: 'SINGLE_FAMILY', multifamily: 'MULTIFAMILY', commercial: 'COMMERCIAL',
    townhome: 'OTHER', accessory_other: 'OTHER', residential_unspecified: 'OTHER', unknown: 'UNKNOWN',
  };
  const opportunityDateKinds = ['issued', 'application received', 'planning'];
  const contractorRoles = ['registered_contractor', 'general_contractor', 'builder', 'contractor', 'licensed_professional'];

  function officialDay(value) {
    if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return '';
    const day = new Date(value + 'T00:00:00Z');
    return Number.isFinite(day.getTime()) && day.toISOString().slice(0, 10) === value ? value : '';
  }

  function sourceDay(value) {
    if (typeof value !== 'string') return '';
    const legacy = value.trim().match(/^(\d{2})\/(\d{2})\/(\d{4})$/);
    return officialDay(legacy ? `${legacy[3]}-${legacy[1]}-${legacy[2]}` : value.trim());
  }

  function reportedValue(value) {
    return Number.isFinite(value) && value >= 0 ? value : null;
  }

  function officialLink(value) {
    if (root.PermitUI?.safeExternalUrl) return root.PermitUI.safeExternalUrl(value) || '';
    if (typeof value !== 'string') return '';
    try {
      const url = new URL(value);
      return ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password ? url.href : '';
    } catch {
      return '';
    }
  }

  function eagleWeeklyReportUrl(progress) {
    if (progress?.state !== 'ID' || progress.issuer !== 'Eagle' || progress.record_kind !== 'building_permit'
      || progress.progress_evidence_version !== 'eagle-weekly-report-v1' || progress.issued_flag !== true
      || !officialDay(progress.issue_date) || !/^[0-9a-f]{64}$/.test(progress.source_evidence?.pdf_sha256 || '')
      || !['New Home- Single Family','New Hom e- Single Family'].includes(progress.source_evidence?.permit_subtype)) return null;
    const href = officialLink(progress.source_url);
    if (!href) return null;
    const url = new URL(href);
    if (url.origin !== 'https://lf.cityofeagle.org' || url.pathname.toLowerCase() !== '/weblink/docview.aspx'
      || !/^[0-9]+$/.test(url.searchParams.getAll('id').join())
      || url.searchParams.getAll('dbid').join() !== '0'
      || url.searchParams.getAll('repo').join() !== 'CityofEagle') return null;
    return href;
  }

  function knownClassification(value) {
    return classifications.includes(value) && value !== 'UNKNOWN' ? value : '';
  }

  function classificationFromType(type) {
    if (/\b(?:multi[- ]family|duplex|triplex|fourplex)\b/i.test(type)) return 'MULTIFAMILY';
    if (/\bsingle[- ]family\b/i.test(type)) return 'SINGLE_FAMILY';
    if (/\bcommercial\b/i.test(type)) return 'COMMERCIAL';
    return '';
  }

  function firstOfficialDate(facts) {
    const match = facts.find(([, day]) => day);
    return match ? {date_kind: match[0], source_date: match[1]} : {date_kind: 'unknown', source_date: ''};
  }

  function ledgerDates(record) {
    const received = officialDay(record.received_date);
    const review = officialDay(record.review_date);
    const closed = officialDay(record.closed_date);
    const issued = record.issued_flag === true ? officialDay(record.issue_date) : '';
    const completed = officialDay(record.source_evidence?.application_complete_date);
    const agenda = record.source_evidence?.planning_agendas;
    const meeting = Array.isArray(agenda)
      ? agenda.map(item => officialDay(item?.meeting_date)).filter(Boolean).sort().at(-1) || ''
      : '';
    const date = firstOfficialDate([
      ['closed', record.stage === 'closed' && closed],
      ['issued', issued],
      ['review approved', record.stage === 'review_approved_no_issue' && review],
      ['planning meeting', record.record_kind === 'planning' && meeting],
      ['planning notice', record.record_kind === 'planning' && officialDay(record.matched_case_evidence?.notice_date)],
      ['planning case report', record.record_kind === 'planning' && officialDay(record.source_evidence?.caldwell_planning_case_date)],
      ['application completed', completed],
      ['application received', received],
    ]);
    return {
      received_date: received, review_date: review, closed_date: closed, issue_date: issued,
      verified_issued: Boolean(issued), ...date,
    };
  }

  function contractorFromLedger(parties) {
    if (!Array.isArray(parties)) return null;
    for (const role of contractorRoles) {
      const party = parties.find(item => item?.role === role && item.name);
      if (party) return party;
    }
    return null;
  }

  function reportedUnits(value) {
    return Number.isSafeInteger(value) && value >= 0 ? value : null;
  }

  function projectLedgerRecord(record, candidate, options = {}) {
    const isBuilding = record.record_kind === 'building_permit';
    const matchingKind = candidate && candidate.key === record.key
      && (candidate.stage === 'PLANNING') === !isBuilding;
    const match = matchingKind ? candidate : null;
    const sourceEvidence = record.source_evidence || {};
    const ledgerType = record.permit_type || sourceEvidence.permit_type || '';
    const useClassification = Object.hasOwn(useClassifications, record.building_subtype)
      ? useClassifications[record.building_subtype] : '';
    const permitType = ledgerType || match?.permit_type || '';
    const eagleReport = eagleWeeklyReportUrl(record);
    // Use only the reviewed roles when a listing has ambiguous names or placeholders.
    const reviewedCityRole = ['coeur-reviewed-cases-v1', 'city-issued-contractor-v1', 'kootenai-reviewed-weeklies-v1'].includes(record.progress_evidence_version);
    const contractorListing = eagleReport || reviewedCityRole ? null : match;
    const parties = eagleReport ? (record.named_parties || []).filter(party => officialLink(party.source_url) === eagleReport)
      : record.named_parties;
    const namedParty = contractorFromLedger(parties);
    const ledgerValue = isBuilding ? reportedValue(record.valuation) : null;
    const opportunityValue = isBuilding ? reportedValue(match?.valuation) : null;
    const valuation = ledgerValue ?? opportunityValue;
    const valuationOrigin = ledgerValue !== null ? record.field_evidence?.valuation?.source_name || record.source_name
      : opportunityValue !== null ? match.source_name : '';
    return {
      ...record,
      original: record,
      jurisdiction: record.issuer,
      permit_number: record.permit_id,
      project_name: record.project_name || match?.project_name || '',
      address: record.address || sourceEvidence.site_address || match?.address || '',
      county: record.county || match?.county || '',
      city: record.city || match?.city || '',
      permit_type: permitType,
      classification: isBuilding
        ? useClassification || knownClassification(record.classification) || classificationFromType(ledgerType)
          || knownClassification(match?.classification) || 'UNKNOWN'
        : 'UNKNOWN',
      contractor: namedParty?.name || contractorListing?.contractor || '',
      contractor_evidence: namedParty
        ? namedParty.source_role || namedParty.role.replaceAll('_', ' ')
        : contractorListing?.contractor ? options.contractorEvidence?.(contractorListing) || '' : '',
      contractor_source_url: officialLink(namedParty?.source_url || contractorListing?.source_url),
      units: isBuilding ? reportedUnits(record.units) ?? reportedUnits(match?.units) : null,
      units_origin: isBuilding ? record.field_evidence?.units?.source_name
        || (reportedUnits(record.units) !== null ? record.source_name
          : reportedUnits(match?.units) !== null ? match.source_name : '') || '' : '',
      valuation,
      valuation_origin: valuation === null ? '' : valuationOrigin || 'Published source',
      source_url: officialLink(record.source_url),
      ...ledgerDates(record),
    };
  }

  function projectOpportunity(record, options) {
    const date = sourceDay(record.issued_date);
    const kind = options.evidence?.(record);
    const dateKind = date && opportunityDateKinds.includes(kind) ? kind : 'unverified';
    const valuation = reportedValue(record.valuation);
    return {
      ...record,
      original: record,
      record_kind: record.stage === 'PLANNING' ? 'planning' : 'building_permit',
      source_date: date,
      date_kind: dateKind,
      issue_date: dateKind === 'issued' ? date : '',
      received_date: dateKind === 'application received' ? date : '',
      review_date: '',
      closed_date: '',
      verified_issued: dateKind === 'issued',
      classification: knownClassification(record.classification) || 'UNKNOWN',
      units: reportedUnits(record.units), units_origin: reportedUnits(record.units) !== null ? record.source_name : '',
      valuation,
      valuation_origin: valuation === null ? '' : record.source_name || 'Published source',
      contractor_evidence: record.contractor ? options.contractorEvidence?.(record) || '' : '',
      source_url: officialLink(record.source_url),
    };
  }

  function datasets(progressPayload, opportunityPayload, options = {}) {
    const opportunities = Array.isArray(opportunityPayload?.permits) ? opportunityPayload.permits : [];
    const byKey = new Map(opportunities.filter(row => typeof row.key === 'string' && row.key)
      .map(row => [row.key, row]));
    const building = [], planning = [];
    const ledger = Array.isArray(progressPayload?.permits) ? progressPayload.permits : [];
    for (const row of ledger) {
      const records = row.record_kind === 'building_permit' ? building
        : row.record_kind === 'planning' ? planning : null;
      if (records) records.push(projectLedgerRecord(row, byKey.get(row.key), options));
    }
    const buildingsByKey = new Map(building.map(row => [row.key, row]));
    return {building, planning, opportunities: opportunities.map(record => {
      const projected = projectOpportunity(record, options);
      const facts = projected.record_kind === 'building_permit' ? buildingsByKey.get(record.key) : null;
      if (!facts) return projected;
      const {address, county, city, jobsite_area, geography_source_url, units, units_origin, valuation, valuation_origin,
        building_subtype, work_scope} = facts;
      return {...projected, address, county, city, jobsite_area, geography_source_url, units, units_origin, valuation, valuation_origin,
        building_subtype, work_scope};
    })};
  }

  function accumulate(target, value) {
    const adjusted = value - target.error;
    const next = target.sum + adjusted;
    target.error = next - target.sum - adjusted;
    target.sum = next;
    target.count += 1;
  }

  function summarize(rows) {
    const counts = Object.fromEntries(classifications.map(type => [type, 0]));
    const issued = {sum: 0, error: 0, count: 0};
    const other = {sum: 0, error: 0, count: 0};
    const all = {sum: 0, error: 0, count: 0};
    for (const row of rows) {
      counts[knownClassification(row.classification) || 'UNKNOWN'] += 1;
      const value = reportedValue(row.valuation);
      if (value === null) continue;
      accumulate(all, value);
      accumulate(row.verified_issued === true ? issued : other, value);
    }
    return {
      matching: rows.length,
      counts,
      valueReported: all.count,
      valuation: all.sum,
      issuedValueReported: issued.count,
      issuedValuation: issued.sum,
      otherValueReported: other.count,
      otherValuation: other.sum,
    };
  }

  const model = {datasets, projectLedgerRecord, summarize, buildingUseLabels, workScopeLabels, eagleWeeklyReportUrl};
  if (typeof module === 'object' && module.exports) module.exports = model;
  else root.IdahoDashboardRecords = model;
})(typeof window === 'object' ? window : globalThis);
