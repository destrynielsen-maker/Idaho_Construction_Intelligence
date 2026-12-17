// A one-edition check of the County's published, signed-out Permit Activity report.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const {chromium} = require('playwright');

const origin = 'https://ims.kcgov.us';
const edition = '2026-12-15';
const timeout = 30000;
let stage = 'browser';
let denied;
let responseStatus;
class AccessRestricted extends Error {}

function fromCounty(response) {
  return new URL(response.url()).origin === origin;
}

async function acquire(output) {
  assert.equal(path.dirname(path.dirname(output)), path.resolve(process.env.RUNNER_TEMP));
  assert.equal(path.basename(output), 'report.xls');
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  try {
    const context = await browser.newContext({acceptDownloads: true});
    context.on('response', response => {
      if (!fromCounty(response)) return;
      if (response.request().isNavigationRequest()) responseStatus = response.status();
      if ([401, 403, 429].includes(response.status())) denied ||= response.status();
    });
    function allowed() {
      if (denied) throw new AccessRestricted(String(denied));
    }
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
    await form.locator('#SelectedRcTypes').selectOption([
      {label: 'RESIDENTIAL BUILDING'}, {label: 'COMMERCIAL BUILDING'},
    ], {timeout});
    allowed();
    stage = 'Date Issued control';
    await form.locator('#promptsToCollect_0__selected').selectOption({label: 'Date Issued'}, {timeout});
    stage = 'report date window';
    await form.locator('#SelectedStandardDateOption').selectOption({label: 'Last 14 days'}, {timeout});
    for (const selector of ['#dBeginDate', '#dEndDate']) {
      const field = form.locator(selector);
      await field.fill(edition, {timeout});
      await field.press('Tab', {timeout});
      assert.equal(await field.inputValue({timeout}), edition, 'County did not accept the control date');
    }
    allowed();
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
  } finally {
    await browser.close();
  }
}

acquire(process.argv[2]).catch(error => {
  // Browser details can contain source data or guest cookies.
  if (denied || error instanceof AccessRestricted) {
    console.error('County restricted normal guest report access at ' + stage + ' (HTTP ' + denied + ').');
  } else {
    const networkCode = error.message.match(/net::ERR_[A-Z_]+/)?.[0];
    const reason = networkCode || (error.name === 'TimeoutError' ? 'timeout' : 'not accepted');
    console.error('County guest report stopped at ' + stage + ' (' + reason +
      ', last navigation HTTP ' + (responseStatus || 'unknown') + ').');
  }
  process.exitCode = 1;
});
