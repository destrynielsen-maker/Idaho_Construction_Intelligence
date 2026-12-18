(() => {
  const registry = new Map();
  const subscribers = new Set();
  let refresh = null;
  let labels = {};
  const text = value => String(value ?? '').trim();
  const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const safe = value => window.PermitUI.safeExternalUrl(value);
  const idOf = record => text(record.permit_number || record.permit_id);
  const keyOf = record => record.key || [record.state, record.jurisdiction || record.issuer, idOf(record)].join(':').toUpperCase();

  function evidenceLink(record) {
    const id = idOf(record), raw = record.raw || {};
    const issuer = text(record.jurisdiction || record.issuer);
    const canonicalKey = [text(record.state), issuer, id].join(':').toUpperCase();
    const identityAgrees = !record.key || text(record.key).toUpperCase() === canonicalKey;
    const href = safe(record.source_status_url) || safe(record.source_url);
    if (!href) return {url: null, label: 'Official link unavailable', rank: 0};
    const url = new URL(href), route = url.pathname.toLowerCase();
    const stableOrigin = url.protocol === 'https:' && !url.port && record.state === 'ID';
    const once = name => [...url.searchParams.keys()].filter(key => key.toLowerCase() === name.toLowerCase()).length === 1;
    // These exact fields and endpoints are already used by the accepted collectors.
    // A matching literal within a broader OR query does not identify one record.
    const querySources = [
      {issuer:'Canyon County',host:'maps.canyonco.org',layer:'/arcgisserver/rest/services/dsd/building_permits_new_2023/featureserver/1',field:'BP_PermitNumber',rawField:'BP_PermitNumber'},
      {issuer:'Post Falls',host:'gis.postfalls.gov',layer:'/server/rest/services/building_permits/featureserver/17',field:'USER_Record__',rawField:'USER_Record__'},
      {issuer:'Idaho Falls',host:'app04.cityworksonline.com',layer:'/client_idahofallsid/gis/1/1/rest/services/qe/featureserver/52',field:'CaseNumber'},
      {issuer:'Twin Falls',host:'cityworks.tfid.org',layer:'/cityworks/gis/2/1/rest/services/qe/featureserver/112',field:'CaseNumber'},
      {issuer:'Twin Falls',host:'cityworks.tfid.org',layer:'/cityworks/gis/2/1/rest/services/qe/featureserver/57',field:'CaseNumber'},
      {issuer:'Ada County',host:'gisprodapi.adacounty.id.gov',layer:'/arcgis/rest/services/developmentservices/planning_and_building/mapserver/0',field:'APPFILE',suffix:" AND AppDivision = 'BL'"},
      {issuer:'Meridian',host:'gis.meridiancity.org',layer:'/server/rest/services/cd/compass_tracking/featureserver/0',field:'B1_ALT_ID'},
    ];
    const querySource = stableOrigin && identityAgrees && id && querySources.find(source =>
      source.issuer === issuer && source.host === url.hostname &&
      [source.layer,source.layer+'/',source.layer+'/query'].includes(route));
    if (querySource && !url.hash) {
      const expected = `${querySource.field} = '${id.replaceAll("'", "''")}'${querySource.suffix || ''}`;
      if (route.endsWith('/query') && once('where') && url.searchParams.get('where') === expected) {
        return {url: href, label: 'Open official record data', rank: 4};
      }
      if (!route.endsWith('/query') && !url.search && querySource.rawField && text(raw[querySource.rawField]) === id) {
        url.pathname = url.pathname.replace(/\/$/, '') + '/query';
        url.search = new URLSearchParams({where:expected,outFields:'*',returnGeometry:'false',f:'pjson'}).toString();
        return {url:url.href,label:'Open official record data',rank:4};
      }
    }
    const nativeCase = /^#\/permit\/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})$/i.exec(url.hash);
    const suppliedCase = text(raw.source_case_id || raw.case_id || record.source_evidence?.case_id);
    const suppliedDetail = safe(raw.detail_url || record.source_evidence?.detail_url);
    const nativeBinding = !suppliedDetail || suppliedDetail === href;
    if (stableOrigin && identityAgrees && nativeBinding && (
        (issuer === 'Boise' && url.hostname === 'permits.cityofboise.org' &&
          route === '/citizenaccess/cap/capdetail.aspx' && !url.hash &&
          once('agencyCode') && url.searchParams.get('agencyCode') === 'BOISE' &&
          once('Module') && url.searchParams.get('Module') === 'Building' &&
          ['capID1','capID2','capID3'].every(key => once(key) && /^[a-z0-9]+$/i.test(url.searchParams.get(key) || '') &&
            (!raw[key] || text(raw[key]) === url.searchParams.get(key))))
        || (issuer === "Coeur d'Alene" && url.hostname === 'building.cdaid.org' && !url.hash &&
          route === '/permits' && /^\d{5,6}-B$/.test(id) && url.search === '?permitNum=' + id)
        || (issuer === 'Nampa' && url.hostname === 'nampaid-energovpub.tylerhost.net' && !url.search &&
          /^\/apps\/selfservice(?:\/nampaidprod)?\/?$/.test(route) && nativeCase &&
          (!suppliedCase || suppliedCase.toLowerCase() === nativeCase[1].toLowerCase()))
        || (issuer === 'Eagle' && url.hostname === 'portal.iworq.net' && !url.search && !url.hash &&
          /^\/eagle\/permit\/600\/\d+\/?$/.test(route) && text(raw.listing?.permit_number) === id &&
          safe(raw.listing?.detail_url) === href))) {
      return {url: href, label: 'Open official permit record', rank: 5};
    }
    if (/\.(?:csv|xlsx?)(?:$|\/)/i.test(url.pathname)) return {url: href, label: 'Open official source data', rank: 2};
    if (/\.pdf$/i.test(url.pathname) || /\/(?:Archive(?:Center)?\/ViewFile|DocumentCenter\/View|WebLink\/DocView)/i.test(url.pathname)) {
      const page = raw.source_pdf_page || raw.source_page || record.source_evidence?.source_page;
      if (!url.hash && Number.isInteger(page) && page > 0 && /\.pdf$|\/ViewFile\//i.test(url.pathname)) url.hash = 'page=' + page;
      return {url: url.href, label: 'Open official report', rank: 3};
    }
    if (/\/GlobalSearchResults\.aspx$/i.test(url.pathname)) return {url: href, label: 'Search official portal', rank: 1};
    if (/\/(?:MapServer|FeatureServer)\/\d+\/?$/i.test(url.pathname)) return {url: href, label: 'Open official source layer', rank: 1};
    if (/\/Reports\/IssuedPermits/i.test(url.pathname) || url.hostname === 'controlpanel.opengov.com') return {url: href, label: 'Open official report portal', rank: 1};
    return {url: href, label: 'Open official source', rank: 1};
  }

  function bestLink(record) {
    const entry = registry.get(keyOf(record)) || {};
    if (entry.progress?.progress_evidence_version === 'kootenai-reviewed-weeklies-v1') {
      return evidenceLink(entry.progress);
    }
    return [record, entry.progress, entry.opportunity].filter(Boolean).map(evidenceLink)
      .sort((a, b) => b.rank - a.rank)[0];
  }

  function actions(record) {
    const link = eagleReportLink(record) || bestLink(record);
    const id = escape(idOf(record));
    const number = link.url ? `<a href="${escape(link.url)}" target="_blank" rel="noopener noreferrer" title="${escape(link.label)}">${id}</a>` : id;
    return `${number}<br><a href="${escape(window.PermitUI.detailHref(keyOf(record)))}">View details</a><br><span class="muted">${escape(link.label)}</span>`;
  }

  function eagleReportLink(record) {
    const url = window.IdahoDashboardRecords?.eagleWeeklyReportUrl?.(record);
    return url ? {url, label:'Open official weekly issuance report', rank:3} : null;
  }

  function details(key) {
    const entry = registry.get(key);
    if (!entry) return null;
    const opportunity = entry.opportunity, progress = entry.progress;
    const record = opportunity || progress, raw = opportunity?.raw || {};
    const facts = progress ? window.IdahoDashboardRecords?.projectLedgerRecord(progress, opportunity, labels) : opportunity;
    const eagleReport = eagleReportLink(progress);
    const link = eagleReport || bestLink(record);
    const verified = progress?.issued_flag === true ? progress.issue_date : labels.evidenceDate?.(opportunity || {}, 'issued');
    const caseFacts = progress?.source_evidence?.case_details_reviewed_at ? progress.source_evidence : null;
    const parties = (progress?.named_parties || [])
      .filter(party => !eagleReport || safe(party.source_url) === eagleReport.url).map(party => ({
        name: party.name || party.company || party.party_name,
        role: ((caseFacts || eagleReport) && party.source_role) || party.role || party.party_role
      }));
    const caseEvidence = progress?.record_kind === 'planning' ? progress.matched_case_evidence : null;
    const designReview = progress?.source_evidence?.caldwell_design_review_case;
    const designReviewUrl = safe(progress?.source_evidence?.caldwell_design_review_url);
    const documents = [...(caseEvidence?.documents || [])];
    const countyWeekly = progress?.progress_evidence_version === 'kootenai-reviewed-weeklies-v1';
    if (countyWeekly && safe(progress.source_url) && progress.source_url !== link.url) {
      documents.push({label: 'County report · Start of permit entry', source_url: safe(progress.source_url)});
    }
    const relatedReviewUrl = safe(caseFacts?.related_design_review_url);
    if (relatedReviewUrl && caseFacts.related_design_review_case) {
      documents.push({label: `City design review ${caseFacts.related_design_review_case} · Attachments`, source_url: relatedReviewUrl});
    }
    const foundationUrl = safe(caseFacts?.related_foundation_url);
    if (foundationUrl && caseFacts.related_foundation_permit) {
      documents.push({label: `Foundation-only permit ${caseFacts.related_foundation_permit}`, source_url: foundationUrl});
    }
    const issuePanel = safe(progress?.source_evidence?.caldwell_report_issue_url);
    if (issuePanel) {
      const contractorPanel = safe(progress.source_evidence.caldwell_report_contractor_units_url);
      const panels = [
        ['City report · permit type', progress.source_evidence.caldwell_report_type_url],
        ['City report · jobsite address', progress.source_evidence.caldwell_report_address_url],
        ['City report · scope', progress.source_evidence.caldwell_report_description_url],
        [contractorPanel ? 'City report · status and structure' : 'City report · status and contractor', progress.source_status_url],
        ['City report · contractor and units', contractorPanel],
        [contractorPanel ? 'City report · issue date and valuation' : 'City report · issue date, units and valuation', issuePanel],
      ];
      for (const [label, url] of panels) {
        const sourceUrl = safe(url);
        if (sourceUrl) documents.push({label, source_url: sourceUrl});
      }
    }
    if (designReview && designReviewUrl) {
      documents.push({label: `City design review ${designReview}`, source_url: designReviewUrl});
    }
    for (const party of caseEvidence?.named_parties || []) {
      parties.push({name: party.name, role: party.source_role});
    }
    const reviewedCityCase = ['coeur-reviewed-cases-v1', 'city-issued-contractor-v1'].includes(progress?.progress_evidence_version);
    for (const role of eagleReport || reviewedCityCase || countyWeekly ? [] : ['contractor', 'owner', 'developer', 'architect']) {
      if (opportunity?.[role] && !parties.some(p => p.name === opportunity[role])) parties.push({name: opportunity[role], role: role === 'contractor' ? labels.contractorEvidence?.(opportunity) || 'Reported contractor' : 'Source-reported ' + role});
    }
    return {
      title: countyWeekly ? progress.project_name : record.project_name || opportunity?.address || idOf(record), id: idOf(record),
      issuer: record.jurisdiction || record.issuer,
      milestone: progress ? labels.stages?.[progress.stage] || progress.stage : labels.evidence?.(record),
      officialDate: verified || null,
      address: facts ? facts.address : progress?.address || progress?.source_evidence?.site_address || opportunity?.address,
      classification: facts?.permit_type || opportunity?.permit_type || progress?.source_evidence?.permit_type,
      units: facts ? facts.units : progress?.units ?? opportunity?.units,
      valuation: facts ? facts.valuation : progress?.valuation ?? opportunity?.valuation, score: opportunity?.score,
      description: countyWeekly ? progress.source_evidence.reported_scope_of_work
        : eagleReport ? progress.source_evidence?.description : caseFacts?.reported_scope_of_work
        || raw.description || raw.project_description || opportunity?.building_use || progress?.source_evidence?.description
        || progress?.source_evidence?.caldwell_planning_description,
      evidenceUrl: link.url, evidenceLabel: link.label, sourceUrl: safe(record.source_url),
      sourceLabel: eagleReport ? 'Open earlier listing evidence' : 'Open original source',
      linkNote: link.rank < 4 ? 'The agency link is a report, dataset or portal. Use the displayed permit number to locate its entry; a permanent individual permit page was not supplied.' : 'The official agency may change access or availability. Collected details remain available here.',
      parties, documents,
      facts: [['Jobsite city', facts?.city], ['Jobsite county', facts?.county],
        ['Jobsite area', facts?.jobsite_area === 'unincorporated' ? 'Unincorporated'
          : facts?.jobsite_area === 'municipal' ? 'Municipal' : null],
        ...(typeof facts?.building_subtype === 'string' && Object.hasOwn(window.IdahoDashboardRecords.buildingUseLabels, facts.building_subtype)
          ? [['Building use', window.IdahoDashboardRecords.buildingUseLabels[facts.building_subtype]]] : []),
        ...(typeof facts?.work_scope === 'string' && Object.hasOwn(window.IdahoDashboardRecords.workScopeLabels, facts.work_scope)
          ? [['Work scope', window.IdahoDashboardRecords.workScopeLabels[facts.work_scope]]] : []),
        ['Unit-count source', facts?.units == null ? null : facts?.units_origin],
        ['Reported square footage', issuePanel && progress?.source_evidence?.caldwell_reported_square_feet],
        ['Reported valuation source', facts?.valuation_origin],
        ['Verified issue date', verified], ['Application received', progress?.received_date || raw.received_date],
        ['Review result', progress?.review_result], ['Review date', progress?.review_date], ['Closed date', progress?.closed_date],
        ['Planning case date reported by City', progress?.source_evidence?.caldwell_planning_case_date],
        ['Source status', progress?.source_status || opportunity?.status],
        ...(caseFacts ? [['City case applied date', caseFacts.reported_applied_date],
          ['City case expiration date', caseFacts.reported_expiration_date],
          ['Status in reviewed City case', caseFacts.reported_case_status],
          ['Parcel number', caseFacts.parcel_number],
          ['New building area (sq ft)', caseFacts.new_building_square_feet],
          ['Total building area (sq ft)', caseFacts.total_building_square_feet],
          ['Foundation permit issue date', caseFacts.related_foundation_issue_date],
          ['Design review status', caseFacts.related_design_review_status],
          ['Design review decision date', caseFacts.related_design_review_decision_date],
          ['Opened design review attachments', caseFacts.related_design_review_attachments],
          ['Design review drawing title-block address', caseFacts.related_design_review_drawing_address]] : []),
        ...(eagleReport && !parties.length ? [['Contractor in weekly report', null]] : []),
        ['Listing source date', opportunity?.issued_date],
        ['Listing date evidence', opportunity ? labels.evidence?.(opportunity) : null],
        ['Source', eagleReport ? progress.source_name : record.source_name],
        ['Last observed', progress?.last_observed_at || opportunity?.last_seen_at]],
      collectedRecord: {...(opportunity ? {construction_opportunity: opportunity} : {}), ...(progress ? {permit_progress: progress} : {})}
    };
  }

  function register(kind, records, options = {}) {
    labels = {...labels, ...options};
    for (const record of records) {
      const key = keyOf(record);
      registry.set(key, {...registry.get(key), [kind]: record});
    }
    if (!refresh) refresh = window.PermitUI.installDetails(details);
    else refresh();
    for (const listener of [...subscribers]) listener();
  }
  function subscribe(listener) {
    subscribers.add(listener);
    return () => subscribers.delete(listener);
  }
  window.IdahoPermitDetails = {register, subscribe, actions, evidenceLink, details};
})();
