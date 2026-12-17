// Kootenai County's signed-out Permit Activity report and official case links.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const {chromium} = require('playwright');

const origin = 'https://ims.kcgov.us';
const [begin, end] = process.argv.slice(2);
const timeout = 30000;
let stage = 'browser';
let denied;
let responseStatus;

function fromCounty(response) {
  return new URL(response.url()).origin === origin;
}

function allowed() {
  if (denied) throw new Error('Restricted');
}

async function setDates(page, startSelector, endSelector, start, finish) {
  for (const [selector, value] of [[startSelector, start], [endSelector, finish]]) {
    const field = page.locator(selector);
    await field.fill(value, {timeout});
    await field.press('Tab', {timeout});
  }
  assert.equal(await page.locator(startSelector).inputValue({timeout}), start);
  assert.equal(await page.locator(endSelector).inputValue({timeout}), finish);
  allowed();
}

async function findLinks(page, day, permit = null) {
  // The workbook alone supplies the complete inventory. Find3 supplies evidence URLs.
  stage = 'issued-date case links';
  const response = await page.goto(origin + '/ims/Find3?cat=Permits', {waitUntil: 'domcontentloaded', timeout});
  allowed();
  assert.ok(response.ok());
  const criteria = page.locator('#find3SearchCriteria_0__find3Definition_StoredProcedureName');
  if (permit) {
    await criteria.selectOption({label: 'Permit Number'}, {timeout});
    await page.locator('input.iMSSearchInput:visible').fill(permit, {timeout});
  } else {
    await criteria.selectOption({label: 'Issued Date'}, {timeout});
    await setDates(page, 'input.DateSearchStart:visible', 'input.DateSearchEnd:visible', day, day);
  }
  const submit = page.locator('button[type="submit"].btn-success:visible');
  assert.match(await submit.innerText(), /Search/i);
  const [navigation] = await Promise.all([
    page.waitForResponse(reply => fromCounty(reply) && reply.request().isNavigationRequest() &&
      (reply.status() < 300 || reply.status() >= 400), {timeout}),
    submit.click({timeout}),
  ]);
  allowed();
  assert.ok(navigation.ok());
  await page.waitForLoadState('domcontentloaded', {timeout});
  const url = new URL(page.url());
  assert.equal(url.origin, origin);
  const path = url.pathname;
  if (permit) assert.equal(path, '/ims/Base/Details');
  if (path === '/ims/Base/Details') {
    // A one-result date search opens the case instead of showing a list.
    assert.match(url.search, /^\?EncrID=\d+$/);
    const labels = await page.locator('h1,h2,h3,h4,h5').allInnerTexts();
    const ids = labels.map(label => label.trim()).filter(label => /^(?:RES|COM)\d{2}-\d{3,5}$/.test(label));
    if (!ids.length && !permit) return {}; // A single trade case has no building link to match.
    assert.equal(ids.length, 1);
    if (permit) assert.equal(ids[0], permit);
    stage = 'single case issue date';
    const issued = (await page.locator('body').innerText()).split('\n')
      .map(line => line.trim().match(/^Issued\s+(\d{1,2})\/(\d{1,2})\/(20\d\d)$/))
      .filter(Boolean);
    const [year, month, date] = day.split('-').map(Number);
    assert.ok(issued.length && issued.every(match => Number(match[1]) === month && Number(match[2]) === date &&
      Number(match[3]) === year));
    return {[ids[0]]: url.href};
  }
  if (path === '/ims/Find3') {
    // Blank dates can occur inside a window that includes other days with issued cases.
    await page.getByText('No Results Found. Please Try Again.', {exact: true}).waitFor({timeout});
    assert.equal(await page.locator('a[href*="/Base/Details"]').count(), 0);
    return {};
  }
  assert.equal(path, '/ims/Find3/Results');
  return page.evaluate(() => {
    const links = {};
    for (const label of document.querySelectorAll('body *')) {
      const id = label.textContent.trim();
      if (!/^(?:RES|COM)\d{2}-\d{3,5}$/.test(id) || !label.getClientRects().length) continue;
      for (let node = label, depth = 0; node && depth < 6; node = node.parentElement, depth++) {
        const anchors = node.matches('a[href]') ? [node] : Array.from(node.querySelectorAll('a[href]'));
        const detail = anchors.filter(a => new URL(a.href).pathname === '/ims/Base/Details');
        if (detail.length > 1) break;
        if (detail.length === 1) {
          const url = detail[0].href;
          if (links[id] && links[id] !== url) throw new Error('Ambiguous County case link');
          links[id] = url;
          break;
        }
      }
    }
    return links;
  });
}

async function acquire() {
  assert.match(begin, /^20\d\d-\d\d-\d\d$/);
  assert.match(end, /^20\d\d-\d\d-\d\d$/);
  assert.equal(Date.parse(end) - Date.parse(begin), 2 * 86400000);
  const output = 'report.xls';
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  try {
    const context = await browser.newContext({acceptDownloads: true});
    context.on('response', response => {
      if (!fromCounty(response)) return;
      if (response.request().isNavigationRequest()) responseStatus = response.status();
      if ([401, 403, 429].includes(response.status())) denied ||= response.status();
    });
    const page = await context.newPage();
    stage = 'public landing page';
    const home = await page.goto(origin + '/ims/', {waitUntil: 'domcontentloaded', timeout});
    allowed();
    assert.ok(home.ok(), 'County landing page unavailable');
    stage = 'Continue as Guest control';
    await page.getByRole('link', {name: /Continue as Guest/i}).click({timeout});
    stage = 'guest confirmation';
    await page.waitForURL(origin + '/ims', {timeout});
    allowed();
    if (process.argv[4]) {
      const cases = JSON.parse(process.argv[4]);
      assert.ok(Array.isArray(cases) && cases.length >= 1 && cases.length <= 5);
      const verified = {};
      for (const [day, permit] of cases) {
        assert.match(permit, /^(?:RES|COM)\d{2}-\d{3,5}$/);
        assert.ok(day >= begin && day <= end);
        const match = await findLinks(page, day, permit);
        allowed();
        verified[permit] = match[permit];
      }
      console.log(JSON.stringify(verified));
      return;
    }
    stage = 'permit catalog';
    const reports = await page.goto(origin + '/ims/Reports?cat=Permits', {
      waitUntil: 'domcontentloaded', timeout,
    });
    allowed();
    assert.ok(reports.ok(), 'County permit reports unavailable');
    stage = 'Permit Activity control';
    const [form] = await Promise.all([
      context.waitForEvent('page', {timeout}),
      page.getByRole('link', {name: 'Permit Activity', exact: true}).click({timeout}),
    ]);
    allowed();
    stage = 'building classes';
    await form.waitForLoadState('load', {timeout});
    await form.waitForFunction(() => window.jQuery?.active === 0, undefined, {timeout});
    await form.locator('#SelectedRcTypes').selectOption([
      {label: 'RESIDENTIAL BUILDING'}, {label: 'COMMERCIAL BUILDING'},
    ], {timeout});
    await form.waitForFunction(() => window.jQuery?.active === 0, undefined, {timeout});
    const selected = selector => form.locator(selector + ' option:checked').allTextContents();
    assert.deepEqual(await selected('#SelectedRcTypes'), ['RESIDENTIAL BUILDING', 'COMMERCIAL BUILDING']);
    assert.deepEqual(await selected('#SelectedRcSubTypes'), ['--- ANY ---']);
    assert.deepEqual(await selected('#SelectedVariants'), ['--- ANY ---']);
    const subtypes = await form.locator('#SelectedRcSubTypes option').allTextContents();
    for (const label of ['NEW ONE FAMILY DWELLING', 'STRUCTURE', 'ACCESSORY STRUCTURE']) {
      assert.ok(subtypes.includes(label));
    }
    allowed();
    stage = 'Date Issued control';
    await form.locator('#promptsToCollect_0__selected').selectOption({label: 'Date Issued'}, {timeout});
    stage = 'report date window';
    await form.locator('#SelectedStandardDateOption').selectOption({label: 'Last 14 days'}, {timeout});
    await setDates(form, '#dBeginDate', '#dEndDate', begin, end);
    stage = 'Excel export button';
    const button = form.locator('#exportbutton');
    assert.ok(await button.isEnabled({timeout}), 'County export unavailable');
    const rendered = context.waitForEvent('response', {
      predicate: response => fromCounty(response) &&
        new URL(response.url()).pathname === '/iMSoutput/RenderSSRSPDF',
      timeout: 26000,
    }).catch(() => null);
    const download = form.waitForEvent('download', {timeout: 26000}).catch(() => null);
    await button.click({timeout});
    stage = 'native export response';
    const response = await rendered;
    allowed();
    assert.ok(response?.ok(), 'County did not serve the selected official export');
    stage = 'Excel content type';
    assert.match(response.headers()['content-type'] || '', /^application\/vnd\.ms-excel(?:;|$)/i);
    stage = 'native download';
    const native = await download;
    if (native) {
      assert.equal(await native.failure(), null, 'County export download failed');
      await native.saveAs(output);
    } else {
      // Read the already received response without a second request.
      await fs.writeFile(output, await response.body(), {flag: 'wx', mode: 0o600});
    }
    allowed();
    const links = {};
    for (let date = Date.parse(begin); date <= Date.parse(end); date += 86400000) {
      const day = new Date(date).toISOString().slice(0, 10);
      links[day] = await findLinks(page, day);
      allowed();
    }
    console.log(JSON.stringify(links));
  } finally {
    await browser.close();
  }
}

acquire().catch(error => {
  // Browser details can contain source data or guest cookies.
  if (denied) {
    console.error('County restricted normal guest report access at ' + stage + ' (HTTP ' + denied + ').');
  } else {
    const networkCode = error.message.match(/net::ERR_[A-Z_]+/)?.[0];
    const reason = networkCode || (error.name === 'TimeoutError' ? 'timeout' : 'not accepted');
    console.error('County guest report stopped at ' + stage + ' (' + reason +
      ', last navigation HTTP ' + (responseStatus || 'unknown') + ').');
  }
  process.exitCode = 1;
});
