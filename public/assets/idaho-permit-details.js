(() => {
  const registry = new Map();
  let refresh = null;
  let labels = {};
  const text = value => String(value ?? '').trim();
  const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const safe = value => window.PermitUI.safeExternalUrl(value);
  const idOf = record => text(record.permit_number || record.permit_id);
  const keyOf = record => record.key || [record.state, record.jurisdiction || record.issuer, idOf(record)].join(':').toUpperCase();

  function evidenceLink(record) {
    const id = idOf(record), raw = record.raw || {};
    let href = safe(record.source_status_url) || safe(record.source_url);
    if (!href) return {url: null, label: 'Official link unavailable', rank: 0};
    const url = new URL(href);
    // These field names and endpoints are already used by the accepted collectors.
    // Scope a stored layer to its exact recorded permit number; never guess a portal ID.
    let field = null;
    if (url.hostname === 'maps.canyonco.org' && /\/DSD\/Building_Permits_NEW_2023\/FeatureServer\/1\/?$/i.test(url.pathname)
        && text(raw.BP_PermitNumber) === id) field = 'BP_PermitNumber';
    if (url.hostname === 'gis.postfalls.gov' && /\/Building_Permits\/FeatureServer\/17\/?$/i.test(url.pathname)
        && text(raw.USER_Record__) === id) field = 'USER_Record__';
    if (field && id) {
      url.pathname = url.pathname.replace(/\/$/, '') + '/query';
      url.search = new URLSearchParams({where: `${field} = '${id.replaceAll("'", "''")}'`, outFields: '*', returnGeometry: 'false', f: 'pjson'}).toString();
      return {url: url.href, label: 'Open official record data', rank: 4};
    }
    const where = url.searchParams.get('where') || '';
    const predicates = [...where.matchAll(/\b[A-Za-z_][A-Za-z_0-9]*\s*=\s*'((?:''|[^'])*)'/g)];
    if (/\/(?:MapServer|FeatureServer)\/\d+\/query$/i.test(url.pathname)
        && id && predicates.some(match => match[1].replaceAll("''", "'") === id)) {
      return {url: href, label: 'Open official record data', rank: 4};
    }
    const uuid = /#\/permit\/[0-9a-f]{8}-[0-9a-f-]{27}(?:\/|$|\?)/i;
    if ((url.hostname === 'permits.cityofboise.org' && /\/CapDetail\.aspx$/i.test(url.pathname)
          && ['capID1','capID2','capID3'].every(key => url.searchParams.get(key)))
        || (url.hostname === 'nampaid-energovpub.tylerhost.net' && uuid.test(url.hash))
        || (url.hostname === 'portal.iworq.net' && /^\/EAGLE\/permit\/600\/\d+\/?$/i.test(url.pathname)
          && text(raw.listing?.permit_number) === id && safe(raw.listing?.detail_url) === href)) {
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
    return [record, entry.progress, entry.opportunity].filter(Boolean).map(evidenceLink)
      .sort((a, b) => b.rank - a.rank)[0];
  }

  function actions(record) {
    const link = bestLink(record);
    const id = escape(idOf(record));
    const number = link.url ? `<a href="${escape(link.url)}" target="_blank" rel="noopener noreferrer" title="${escape(link.label)}">${id}</a>` : id;
    return `${number}<br><a href="${escape(window.PermitUI.detailHref(keyOf(record)))}">View details</a><br><span class="muted">${escape(link.label)}</span>`;
  }

  function details(key) {
    const entry = registry.get(key);
    if (!entry) return null;
    const opportunity = entry.opportunity, progress = entry.progress;
    const record = opportunity || progress, raw = opportunity?.raw || {};
    const link = bestLink(record);
    const verified = progress?.issued_flag === true ? progress.issue_date : labels.evidenceDate?.(opportunity || {}, 'issued');
    const parties = [...(progress?.named_parties || [])].map(party => ({name: party.name || party.company || party.party_name, role: party.role || party.party_role}));
    for (const role of ['contractor', 'owner', 'developer', 'architect']) {
      if (opportunity?.[role] && !parties.some(p => p.name === opportunity[role])) parties.push({name: opportunity[role], role: role === 'contractor' ? labels.contractorEvidence?.(opportunity) || 'Reported contractor' : 'Source-reported ' + role});
    }
    return {
      title: record.project_name || opportunity?.address || idOf(record), id: idOf(record),
      issuer: record.jurisdiction || record.issuer,
      milestone: progress ? labels.stages?.[progress.stage] || progress.stage : labels.evidence?.(record),
      officialDate: verified || null, address: opportunity?.address || progress?.source_evidence?.site_address,
      classification: opportunity?.permit_type || progress?.source_evidence?.permit_type,
      units: opportunity?.units, valuation: opportunity?.valuation, score: opportunity?.score,
      description: raw.description || raw.project_description || opportunity?.building_use || progress?.source_evidence?.description,
      evidenceUrl: link.url, evidenceLabel: link.label, sourceUrl: safe(record.source_url), sourceLabel: 'Open original source',
      linkNote: link.rank < 4 ? 'The agency link is a report, dataset or portal. Use the displayed permit number to locate its entry; a permanent individual permit page was not supplied.' : 'The official agency may change access or availability. Collected details remain available here.',
      parties,
      facts: [['Verified issue date', verified], ['Application received', progress?.received_date || raw.received_date],
        ['Review result', progress?.review_result], ['Review date', progress?.review_date], ['Closed date', progress?.closed_date],
        ['Source status', progress?.source_status || opportunity?.status], ['Listing source date', opportunity?.issued_date],
        ['Listing date evidence', opportunity ? labels.evidence?.(opportunity) : null], ['Source', record.source_name],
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
  }
  window.IdahoPermitDetails = {register, actions, evidenceLink, details};
})();
