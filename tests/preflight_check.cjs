const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_CORE);
const out = process.env.OUT_DIR,
  url = process.env.EDITOR_URL;
const fixture = JSON.parse(fs.readFileSync(path.join(out, 'fixture.json')));
const report = { ok: false, checks: {}, errors: [] };
let browser, page;
(async () => {
  browser = await chromium.launch({
    executablePath: process.env.CHROME,
    args: ['--enable-unsafe-swiftshader'],
  });
  page = await browser.newPage({ viewport: { width: 1400, height: 900 } });
  page.on('pageerror', e => report.errors.push(e.message));
  let builds = 0;
  page.on('request', r => {
    if (r.url() === url + 'build') builds++;
  });
  const loc = id => page.locator('#' + id);
  const open = async (edit = null) => {
    await page.unroute('**/draft');
    if (edit)
      await page.route('**/draft', async route => {
        const response = await route.fetch();
        await route.fulfill({ response, json: edit });
      });
    await page.goto('about:blank');
    await page.goto(url + '#tex');
    await page.waitForFunction(
      () =>
        !document.querySelector('#preflight').disabled &&
        document.querySelector('#assets').options.length,
    );
  };
  const openCheck = async (id = 'preflight') => {
    const pending = page.waitForResponse(r => r.url() === url + 'preflight');
    await loc(id).click();
    assert.ok((await pending).ok());
    await loc('preflightDialog').waitFor();
  };
  await open();
  await openCheck();
  assert.match(await loc('preflightIssues').innerText(), /没有可导出的修改/);
  await loc('preflightClose').click();
  report.checks.empty = true;
  await open(fixture.valid);
  await openCheck();
  assert.match(await loc('preflightSummary').innerText(), /尚未生成或回读/);
  assert.equal(await loc('preflightIssues').locator('li').count(), 0);
  await loc('preflightClose').click();
  report.checks.validReadOnlyCheck = true;
  await open(fixture.invalid);
  await openCheck('build');
  const item = page.locator('[data-code="mesh.locked"]');
  assert.match(await item.innerText(), /顶点归属只读部件/);
  await loc('preflightDialog').screenshot({ path: path.join(out, 'preflight.png') });
  await item.getByRole('button', { name: '定位对象' }).click();
  await page.waitForFunction(() =>
    document.querySelector('#status').textContent.startsWith('预检定位'),
  );
  assert.equal(await loc('assets').inputValue(), fixture.target.asset);
  assert.equal(await page.locator('[data-field="顶点编号"]').inputValue(), fixture.target.vertex);
  assert.match(await loc('tools').innerText(), /只读/);
  assert.equal(await loc('save').isDisabled(), true);
  report.checks.blockedBuildAndLocate = true;
  await open(fixture.badBone);
  await openCheck();
  await page
    .locator('[data-code="bone.invalid"]')
    .getByRole('button', { name: '定位对象' })
    .click();
  await page.waitForFunction(() =>
    document.querySelector('#status').textContent.startsWith('预检定位'),
  );
  assert.equal(await loc('clips').inputValue(), fixture.bone.clip);
  assert.equal(await loc('assets').inputValue(), fixture.bone.asset);
  assert.equal(await page.locator('[data-field="关键帧"]').inputValue(), fixture.bone.key);
  assert.equal(await loc('save').isDisabled(), true);
  report.checks.boneClipChannelKeyLocate = true;
  assert.equal(builds, 0);
  assert.deepEqual(report.errors, []);
  report.ok = true;
})()
  .catch(e => {
    report.failure = e.stack;
    console.error(e);
    process.exitCode = 1;
  })
  .finally(async () => {
    if (page && !report.ok)
      await page.screenshot({ path: path.join(out, 'failure.png') }).catch(() => {});
    if (browser) await browser.close();
    fs.writeFileSync(path.join(out, 'browser.json'), JSON.stringify(report, null, 2));
  });
