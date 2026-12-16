// A one-edition check of the County's published, signed-out Permit Activity report.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const {chromium} = require('playwright');

const origin = 'https://ims.kcgov.us';
const edition = '2026-12-15';
const timeout = 15000;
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
    let denied;
    context.on('response', response => {
      if (fromCounty(response) && [401, 403, 429].includes(response.status())) {
        denied ||= response.status();
      }
    });
    function allowed() {
      if (denied) throw new AccessRestricted(String(denied));
    }
    const page = await context.newPage();
    const home = await page.goto(origin + '/ims/', {waitUntil: 'domcontentloaded', timeout});
    allowed();
    assert.ok(home.ok(), 'County landing page unavailable');
    await page.getByRole('link', {name: 'Continue as Guest', exact: true}).click({timeout});
    await page.waitForURL(origin + '/ims', {timeout});
    allowed();
    const reports = await page.goto(origin + '/ims/Reports?cat=Permits', {
      waitUntil: 'domcontentloaded', timeout,
    });
    allowed();
    assert.ok(reports.ok(), 'County permit reports unavailable');
    const [form] = await Promise.all([
      context.waitForEvent('page', {timeout}),
      page.getByRole('link', {name: 'Permit Activity', exact: true}).click({timeout}),
    ]);
    await form.locator('#SelectedRcTypes').selectOption([
      {label: 'RESIDENTIAL BUILDING'}, {label: 'COMMERCIAL BUILDING'},
    ], {timeout});
    await form.locator('#promptsToCollect_0__selected').selectOption({label: 'Date Issued'}, {timeout});
    await form.locator('#SelectedStandardDateOption').selectOption({label: 'Last 14 days'}, {timeout});
    for (const selector of ['#dBeginDate', '#dEndDate']) {
      const field = form.locator(selector);
      await field.fill(edition, {timeout});
      await field.press('Tab', {timeout});
      assert.equal(await field.inputValue({timeout}), edition, 'County did not accept the control date');
    }
    allowed();
    const button = form.locator('#exportbutton');
    assert.ok(await button.isEnabled({timeout}), 'County export unavailable');
    const rendered = context.waitForEvent('response', {
      predicate: response => fromCounty(response) &&
        new URL(response.url()).pathname === '/iMSoutput/RenderSSRSPDF',
      timeout: 26000,
    }).catch(() => null);
    const download = form.waitForEvent('download', {timeout: 26000}).catch(() => null);
    await button.click({timeout});
    const response = await rendered;
    allowed();
    assert.ok(response?.ok(), 'County did not serve the selected official export');
    assert.match(response.headers()['content-type'] || '', /^application\/vnd\.ms-excel(?:;|$)/i);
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
  if (error instanceof AccessRestricted) {
    console.error('County restricted normal guest report access (HTTP ' + error.message + ').');
  } else {
    console.error('County guest report unavailable or not accepted for the exact control date.');
  }
  process.exitCode = 1;
});
