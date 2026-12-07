const { chromium } = require(process.env.PLAYWRIGHT_CORE);
const { join } = require('node:path');
const assert = require('node:assert/strict');

async function main() {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME,
    headless: true,
    args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
  });
  try {
    const page = await browser.newPage({ acceptDownloads: true });
    const errors = [];
    page.on('pageerror', e => errors.push(String(e)));
    await page.goto(process.env.EDITOR_URL + '#parts');
    await page.locator('#tools button').first().waitFor();
    const part = JSON.parse(process.env.OBSERVE_FIXTURE).part;
    await page.locator('#assets').selectOption(part);
    const hide = page
      .getByRole('button', { name: /从模型移除|隐藏原始部件|移除此片|^移除/ })
      .first();
    if (await hide.count()) await hide.click();
    else await page.locator('#tools button').filter({ hasText: /移除/ }).first().click();
    assert.match(await page.locator('#dirty').textContent(), /未保存/);
    const download = page.waitForEvent('download', { timeout: 45000 });
    await page.locator('#observe').click();
    await page.locator('#downloadObservation').click();
    await (await download).saveAs(join(process.env.OUT_DIR, 'browser-observation.zip'));
    assert.match(await page.locator('#dirty').textContent(), /未保存/);
    assert.match(await page.locator('#status').textContent(), /观察快照已下载/);
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
}
main().catch(e => {
  console.error(e);
  process.exitCode = 1;
});
