'use strict';
// Read-only preview. No private endpoints, credentials, export uploads, or tracker writes.
const HOST = 'https://nampaid-energovpub.tylerhost.net';
const SEARCH = HOST + '/Apps/SelfService#/search';
const TYPE = 'Residential (New Single Family Dwelling, Townhouse, and/or Duplex)';
const ID = /^RES-\d+-20\d{2}$/;
const COMMERCIAL_TYPE = {
  shell: 'Commercial New Building Shell',
  completeWithTenant: 'Commercial New Complete Building With Tenant',
};
const DEFAULT_TIMEOUT_MS = 10000;
const RESIDENTIAL_SEARCH_TIMEOUT_MS = 20000;
const RESIDENTIAL_RESULT_LIMIT = 50;
const COMMERCIAL_RESULT_LIMIT = 25;
const COMMERCIAL_ID = /^COM-\d+-20\d{2}$/;
const APPROVED_BEFORE_ISSUANCE = 'Approved - Ready to Issue';
function iso(s) {
  const m=/^(\d{2})\/(\d{2})\/(20\d{2})$/.exec(s);
  if (!m) throw Error('not an explicit issue date');
  const x=m[3]+'-'+m[1]+'-'+m[2], d=new Date(x+'T00:00:00Z');
  if (isNaN(d.valueOf())||d.toISOString().slice(0,10)!==x) throw Error('invalid date');
  return x;
}
function windowOf(a,b) {
  const lo=iso(a),hi=iso(b), span=(Date.parse(hi)-Date.parse(lo))/86400000;
  const today=new Intl.DateTimeFormat('en-CA',{timeZone:'America/Boise',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
  if(span<0||span>6||hi>today) throw Error('only a bounded past or current municipal week is allowed');
  return {lo,hi};
}
function validate(rows, count, {lo,hi}, type = TYPE, allowApprovalConflicts = false) {
  const permitId = type === TYPE ? ID : COMMERCIAL_ID;
  const limit = type === TYPE ? RESIDENTIAL_RESULT_LIMIT : COMMERCIAL_RESULT_LIMIT;
  if(!Number.isInteger(count)||count<1||count>limit||rows.length!==count) throw Error('partial, empty or oversized search result: review manually');
  const seen=new Set();
  for(const r of rows) {
    const u=new URL(r.url);
    const approvalConflict = allowApprovalConflicts && type === TYPE && r.status === APPROVED_BEFORE_ISSUANCE;
    if(!permitId.test(r.id)||seen.has(r.id)||u.origin!==HOST||!/^\/apps\/selfservice(?:\/NampaIDProd)?\/?$/i.test(u.pathname)||
       !/^#\/permit\/[0-9a-f-]{36}$/i.test(u.hash)||u.search||
       r.type!==type||(!approvalConflict && !['Issued','Finaled','Finalized'].includes(r.status))||
       iso(r.issued)<lo||iso(r.issued)>hi||!r.address) throw Error('identity, status, or issue-date evidence failed');
    seen.add(r.id);
  }
  return rows;
}
function mergeDetail(row, detail) {
  if(detail.id!==row.id||iso(detail.issued)!==iso(row.issued)||!/^\s*NEW\s+(?:SFD|SINGLE[- ]FAMILY|TOWN(?:HOUSE|HOME)|DUPLEX)\b/i.test(detail.scope)||
      /\b(?:restor(?:e|ation)|fire damage|remodel|repair)\b/i.test(detail.scope)) throw Error('detail identity, date or new-build scope not proved');
  const distinct=[...new Set(detail.contractors.map(c=>c.trim()).filter(Boolean))];
  return {...row, issued:iso(row.issued),description:detail.scope,contractor:distinct.length===1?distinct[0]:null};
}
function mergeCommercialDetail(row, detail) {
  if (detail.id !== row.id || iso(detail.issued) !== iso(row.issued))
    throw Error('commercial case detail identity or issue date did not match the official search');
  const companies = [...new Set(detail.contractors.map(company => company.trim()).filter(Boolean))];
  return {...row, issued: iso(row.issued), description: detail.scope,
          contractor: companies.length === 1 ? companies[0] : null};
}
class DetailUnavailableError extends Error {}

async function collectVerified(rows, readDetail, isRestricted, merge = mergeDetail) {
  const verified=[];
  let detailUnavailable=0;
  for (const row of rows) {
    if (isRestricted()) throw Error('portal access restricted');
    let detail;
    try {
      detail=await readDetail(row);
    } catch (error) {
      if (isRestricted()) throw Error('portal access restricted');
      if (!(error instanceof DetailUnavailableError)) throw error;
      detailUnavailable++;
      continue;
    }
    if (isRestricted()) throw Error('portal access restricted');
    verified.push(merge(row,detail));
  }
  if (!verified.length) throw Error('no case details verified');
  return {rows:verified,detailUnavailable};
}
async function guard(page) {
  const url=new URL(page.url());
  if(url.origin!==HOST)throw Error('unexpected navigation');
  const title=await page.title();
  if(/access denied|human verification|just a moment|captcha/i.test(title))throw Error('portal access and verification gate');
}
async function run(from,to,type=TYPE) {
  if (type !== TYPE && !Object.values(COMMERCIAL_TYPE).includes(type))
    throw Error('unsupported Nampa permit type');
  const permitId = type === TYPE ? ID : COMMERCIAL_ID;
  const { chromium } = require('playwright');
  const period=windowOf(from,to);
  const browser=await chromium.launch({headless:true,...(process.env.NAMPA_USE_SYSTEM_CHROME==='1'?{channel:'chrome'}:{})});
  let restricted=false;
  let providerError=false;
  try {
    const page=await browser.newPage();
    // One residential form submission. Allow the public search and pager to finish rendering.
    page.setDefaultTimeout(type === TYPE ? RESIDENTIAL_SEARCH_TIMEOUT_MS : DEFAULT_TIMEOUT_MS);
    page.on('response', response => {
      if (new URL(response.url()).origin !== HOST ||
          !['document', 'xhr', 'fetch'].includes(response.request().resourceType())) return;
      const status = response.status();
      if ([401, 403, 429].includes(status)) restricted = true;
      if (status >= 500 && status < 600) providerError = true;
    });
    // The user-facing search path; only the public form is submitted.
    await page.goto(SEARCH,{waitUntil:'domcontentloaded'});
    await guard(page);
    const mode=page.getByRole('combobox',{name:'Search',exact:true});
    await mode.locator('option:checked').filter({hasText:/^All$/}).waitFor({state:'attached'});
    const dateFrom=page.locator('#IssueDateFrom');
    const advanced=page.getByRole('button',{name:/Advanced/});
    for(let attempt=0;attempt<2;attempt++) {
      if(restricted)throw Error('portal access restricted');
      await guard(page);
      await mode.selectOption({label:'Permit'});
      const selectedPermit = await mode.locator('option:checked').filter({hasText:/^Permit$/})
        .waitFor({state:'attached',timeout:3500}).then(() => true, () => false);
      if (!selectedPermit) continue;
      if(!await dateFrom.isVisible())await advanced.click();
      // The tenant can reset the initial option while the first view is loading.
      if(await dateFrom.waitFor({state:'visible',timeout:3500}).then(()=>true,()=>false))break;
    }
    await dateFrom.waitFor({state:'visible'});
    await page.getByRole('combobox',{name:'Permit Type',exact:true}).selectOption({label:type});
    for(const [k,v] of [['IssueDateFrom',from],['IssueDateTo',to]]) {
      const field=page.locator('#'+k);
      await field.fill(v); await field.press('Tab');
      if(await field.inputValue()!==v || await field.getAttribute('aria-invalid')==='true')throw Error('date entry was not accepted');
    }
    await page.getByRole('button',{name:/Search$/}).click();
    const counter=page.getByText(/^Found \d+ results?$/).filter({visible:true}).first();
    const empty=page.getByText('No results were found',{exact:true}).filter({visible:true}).first();
    await counter.or(empty).first().waitFor({state:'visible'});
    if (restricted) throw Error('portal access restricted');
    await guard(page);
    if (await empty.isVisible()) {
      const hasCounter = await counter.isVisible();
      if (type === TYPE) {
        if (restricted) throw Error('portal access restricted');
        if (providerError) throw Object.assign(Error('provider HTTP error'), {publicProviderError:true});
        if (hasCounter || await page.getByRole('link', {name:permitId}).first().isVisible())
          throw Error('contradictory public residential results');
        return {scope:type,period,count:0,observedCount:0,detailUnavailable:0,rows:[],emptyResult:true};
      }
      if (!hasCounter) return {scope:type,period,count:0,observedCount:0,detailUnavailable:0,rows:[]};
    }
    const count=Number((await counter.innerText()).match(/\d+/)[0]);
    const limit = type === TYPE ? RESIDENTIAL_RESULT_LIMIT : COMMERCIAL_RESULT_LIMIT;
    if(restricted||count>limit||count<1)throw Error('restricted, empty or unbounded search');
    if (count > 10) {
      const size = count > 25 ? '50' : '25';
      await page.getByRole('combobox',{name:'Page size selection'}).selectOption({label:size});
    }
    const expected=new RegExp('^1\\s*-\\s*'+count+' of '+count+'$');
    if (type === TYPE || count > 1) await page.getByText(expected).waitFor({state:'visible'});
    // The pager can update before the permit links repaint for the new page size.
    const links = page.getByRole('link', {name: permitId});
    await links.nth(count - 1).waitFor({state: 'visible'});
    const rows=await links.evaluateAll((anchors, pattern)=>anchors.map(a=>{
      let p=a.parentElement;
      for(let depth=0; p&&depth<8; depth++,p=p.parentElement) {
        const text=p.innerText;
        if(!text.includes('Issued Date')||!text.includes('Permit Number')||!text.includes('Address'))continue;
        if([...p.querySelectorAll('a[href*="#/permit/"]')].filter(x=>new RegExp(pattern).test(x.textContent.trim())).length!==1)break;
        const value=(label)=>{const s=text.split(/\n/).map(s=>s.trim()).find(s=>s.startsWith(label+' ')); return s?s.slice(label.length).trim():''; };
        return {id:a.textContent.trim(),url:a.href,issued:value('Issued Date'),status:value('Status'),type:value('Type'),address:value('Address')};
      }
      return {id:a.textContent.trim(),url:a.href};
    }), permitId.source);
    validate(rows,count,period,type,type===TYPE);
    if (type === TYPE) page.setDefaultTimeout(DEFAULT_TIMEOUT_MS); // Keep every case detail bounded as before.
    const approvalConflicts = type===TYPE
      ? rows.filter(row=>row.status===APPROVED_BEFORE_ISSUANCE).map(row=>row.id) : [];
    const nonIssued = new Set(approvalConflicts);
    const reviewed=await collectVerified(rows.filter(row=>!nonIssued.has(row.id)),async r=>{
      const issue=page.locator('#label-PermitDetail-IssuedDate').getByText(/^\d{2}\/\d{2}\/20\d{2}$/);
      const scope=page.locator('#label-PermitDetail-Description').filter({hasText:/\S/});
      try {
        await page.goto(r.url,{waitUntil:'domcontentloaded'});
        await guard(page);
        await page.getByRole('heading',{name:'Permit Number: '+r.id,exact:true}).waitFor();
        await issue.waitFor();
        await scope.waitFor();
        if (type === TYPE)
          await page.locator('#label-PermitDetail-Status').getByText(r.status,{exact:true}).waitFor();
      } catch (error) {
        if (error.name!=='TimeoutError') throw error;
        await guard(page);
        const heading=await page.getByRole('heading',{name:/^Permit Number:/}).allTextContents();
        if (heading.some(text=>/\b(?:RES|COM)-\d+-20\d{2}\b/.test(text)&&!text.includes(r.id)))
          throw Error('detail identity, date or new-build scope not proved');
        throw new DetailUnavailableError('case details unavailable');
      }
      const summary={scope:(await scope.innerText()).trim(),issued:(await issue.innerText()).trim(),id:r.id};
      let contractors=[];
      try {
        await page.getByRole('tab',{name:'Contacts',exact:true}).click({timeout:3000});
        await page.getByRole('columnheader',{name:'Company',exact:true}).waitFor({timeout:3000});
        contractors=await page.getByRole('row',{name:/Type Registered Building Contractor Company/i}).evaluateAll(rs=>rs.map(r=>r.querySelectorAll('td')[1]?.innerText||''));
      } catch (error) {
        if (error.name!=='TimeoutError') throw error;
        await guard(page);
      }
      return {...summary,contractors};
    },()=>restricted,type===TYPE ? mergeDetail : mergeCommercialDetail);
    return {scope:type,period,count:reviewed.rows.length,observedCount:count,...reviewed,
            ...(approvalConflicts.length ? {approvalConflicts} : {})};
  } catch (error) {
    if (restricted) throw Error('portal access restricted');
    if (providerError && error.name === 'TimeoutError') error.publicProviderError = true;
    throw error;
  } finally {await browser.close();}
}
function residentialFailureCode(error) {
  if (error.message === 'portal access restricted' ||
      error.message === 'portal access and verification gate') return 'access-restricted';
  if (error.publicProviderError) return 'provider-error';
  if (error.name === 'TimeoutError') return 'browser-timeout';
  if (error.message === 'no case details verified') return 'details-unavailable';
  return 'unverified-results';
}

module.exports={iso,windowOf,validate,mergeDetail,collectVerified,DetailUnavailableError,TYPE,COMMERCIAL_TYPE,run,residentialFailureCode};
if (require.main === module) {
  run(process.argv[2], process.argv[3]).then(batch => {
    const rows = process.argv.includes('--full') ? batch.rows : batch.rows.map(
      row => ({id:row.id, issued:row.issued, contractor:row.contractor}));
    console.log(JSON.stringify({...batch, rows}, null, 2));
  }).catch(error => {
    console.error(residentialFailureCode(error));
    process.exitCode = 1;
  });
}
