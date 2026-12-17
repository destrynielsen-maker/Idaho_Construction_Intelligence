'use strict';
const {test}=require('node:test');
const a=require('node:assert/strict');
const {iso,windowOf,validate,mergeDetail,collectVerified,DetailUnavailableError,TYPE,residentialFailureCode}=require('./probe.cjs');
const period={lo:'2026-11-23',hi:'2026-11-27'};
const r={id:'RES-19147-2026',url:'https://nampaid-energovpub.tylerhost.net/Apps/SelfService#/permit/67c45e8c-0403-4a93-b806-7c66d943b526',issued:'11/24/2026',status:'Issued',type:TYPE,address:'1 TEST WAY'};
const d={id:r.id,issued:r.issued,scope:'NEW SFD LT14 BLK01 STODDARD CROSSING',contractors:['Example Home LLC']};
test('accept an explicitly dated official record',()=>{a.deepEqual(validate([r],1,period),[r]); a.equal(mergeDetail(r,d).contractor,'Example Home LLC');});
test('guard against empty, partial, duplicate and unbounded queries',()=>{for(const x of [[[],0],[[r],2],[[r,r],2],[[r],51]])a.throws(()=>validate(x[0],x[1],period));});
test('reconciles a larger official residential page by count and unique permit ID',()=>{
  const rows=Array.from({length:27},(_,i)=>({...r,id:'RES-'+(10000+i)+'-2026',
    url:r.url.slice(0,-12)+String(i).padStart(12,'0')}));
  a.equal(validate(rows,27,period).length,27);
  a.throws(()=>validate(rows.slice(0,25),27,period));
  a.throws(()=>validate([...rows.slice(0,26),rows[0]],27,period));
});
test('reject foreign links, dates outside scope and misleading status',()=>{for(const y of [{url:'https://other.invalid/#/permit/fake'},{issued:'11/28/2026'},{status:'Approved - Ready to Issue'},{type:'Trade'}])a.throws(()=>validate([{...r,...y}],1,period));});
test('reconciles the dated approval exclusion only in the residential search',()=>{
  const approved={...r,id:'RES-99999-2026',status:'Approved - Ready to Issue'};
  a.deepEqual(validate([r,approved],2,period,TYPE,true),[r,approved]);
  a.throws(()=>validate([r,approved],2,period,TYPE));
  a.throws(()=>validate([r,{...approved,issued:'11/28/2026'}],2,period,TYPE,true));
  a.throws(()=>validate([r,{...approved,status:'Pending'}],2,period,TYPE,true));
  const commercialType='Commercial New Building Shell';
  a.throws(()=>validate([{...approved,id:'COM-99999-2026',type:commercialType}],1,period,commercialType,true));
});
test('does not infer contractor from other roles or from ambiguity',()=>{for(const contractors of [[],['Builder A','Builder B']])a.equal(mergeDetail(r,{...d,contractors}).contractor,null);});
test('reject restoration, denied identity, invalid calendar dates and overly broad scans',()=>{a.throws(()=>mergeDetail(r,{...d,scope:'NEW SFD - FIRE DAMAGE RESTORATION'}));a.throws(()=>mergeDetail(r,{...d,id:'RES-00000-2026'}));a.throws(()=>iso('02/30/2026'));a.throws(()=>windowOf('01/01/2025','01/08/2025'));});
test('keeps verified case evidence when another detail is unavailable',async()=>{
  const unavailable={...r,id:'RES-00001-2026'};
  const reviewed=await collectVerified([unavailable,r],async row=>{
    if (row===unavailable) throw new DetailUnavailableError();
    return d;
  },()=>false);
  a.equal(reviewed.detailUnavailable,1);
  a.deepEqual(reviewed.rows,[mergeDetail(r,d)]);
});
test('an access restriction or identity mismatch still invalidates the batch',async()=>{
  const fail=async()=>{throw new DetailUnavailableError();};
  await a.rejects(collectVerified([r],fail,()=>false),/no case details verified/);
  let restricted=false;
  await a.rejects(collectVerified([r],async()=>{restricted=true;return d;},()=>restricted),/portal access restricted/);
  await a.rejects(collectVerified([r],async()=>({...d,id:'RES-00001-2026'}),()=>false),/identity/);
});
test('reports bounded residential reasons without exposing browser error text', () => {
  const cases = [
    [Error('portal access restricted'), 'access-restricted'],
    [Error('portal access and verification gate'), 'access-restricted'],
    [Object.assign(Error('wait failed'), {name:'TimeoutError', publicProviderError:true}), 'provider-error'],
    [Object.assign(Error('wait failed with browser context'), {name:'TimeoutError'}), 'browser-timeout'],
    [Error('no case details verified'), 'details-unavailable'],
    [Error('contradictory public residential results'), 'unverified-results'],
    [Error('detail identity, date or new-build scope not proved'), 'unverified-results'],
    [Error('unexpected provider response body'), 'unverified-results'],
  ];
  for (const [error, expected] of cases) a.equal(residentialFailureCode(error), expected);
});

test('only the residential search waits longer, never a second submission or slower detail', async t => {
  const {run, COMMERCIAL_TYPE}=require('./probe.cjs');
  const {chromium}=require('playwright');
  let timeout, url, response, delay, status, searches, details;
  const fail=()=>{throw Object.assign(Error('mock wait'),{name:'TimeoutError'});};
  const page={
    setDefaultTimeout(ms){timeout=ms;},
    on(event,handler){if(event==='response')response=handler;},
    async goto(location){
      url=location;
      if (location===r.url) { details++; a.equal(timeout,10000); }
    },
    url:()=>url, title:async()=>'Permit search',
    locator(selector){return {...field,innerText:async()=>selector.endsWith('IssuedDate')?d.issued:d.scope};},
    getByRole(role,options){
      if(role==='button' && String(options.name).includes('Search'))return {click:async()=>{searches++;}};
      if(role==='row')return {evaluateAll:async()=>d.contractors};
      return field;
    },
    getByText(label){return typeof label==='string'?{...field,isVisible:async()=>false}:field;},
  };
  const field={
    locator(){return this;},filter(){return this;},first(){return this;},nth(){return this;},getByText(){return this;},
    async click(){},async waitFor(){},async selectOption(){},async press(){},async getAttribute(){return null;},
    async fill(value){this.value=value;},async inputValue(){return this.value;},async isVisible(){return true;},
    async innerText(){return 'Found 1 result';},async evaluateAll(){return [r];},
    or(){return {first:()=>({waitFor:async()=>{
      if(status)response({url:()=>url,request:()=>({resourceType:()=>'xhr'}),status:()=>status});
      if(delay>timeout)fail();
    }})};},
  };
  t.mock.method(chromium,'launch',async()=>({newPage:async()=>page,close:async()=>{}}));
  async function check(type,ms,http,reason){
    delay=ms; status=http; searches=details=0;
    const result=run('11/23/2026','11/27/2026',type);
    if(reason)await a.rejects(result,e=>residentialFailureCode(e)===reason);
    else a.deepEqual((await result).rows,[mergeDetail(r,d)]);
    a.equal(searches,1);
    a.equal(details,reason?0:1);
  }
  await check(TYPE,15000,null,null);
  await check(TYPE,20001,null,'browser-timeout');
  await check(COMMERCIAL_TYPE.shell,10001,null,'browser-timeout');
  await check(TYPE,21000,503,'provider-error');
  for(const code of [401,403,429])await check(TYPE,21000,code,'access-restricted');
});
