// Open the extracted portable editor in headless Chrome and check that this build's part
// author loads without page errors. Started by portable_check.py with FGO_QA_URL, CHROME
// and PLAYWRIGHT_CORE set.
const { chromium } = require(process.env.PLAYWRIGHT_CORE);

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME,
    args: ['--enable-unsafe-swiftshader'],
  });
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await page.goto(process.env.FGO_QA_URL + '#parts');
    await page.waitForFunction(() => document.querySelector('#assets').options.length > 50);
    await page.locator('#newPart').click();
    await page.locator('#auTry').waitFor();
    if (!(await page.locator('#auMesh').innerText()).includes('自动沿 PNG 轮廓')) {
      throw Error('Old editor loaded');
    }
    await page.locator('#auCancel').click();
    if (errors.length) throw Error(errors.join(';'));
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
