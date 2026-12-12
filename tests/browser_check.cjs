// Headless walk through the editor: every tab, the part author and the model library.
// Writes summary.json and one PNG per view into OUT_DIR. Started by browser_check.py.
const fs = require('fs');
const path = require('path');
const { chromium } = require(process.env.PLAYWRIGHT_CORE);

const url = process.env.EDITOR_URL;
const out = process.env.OUT_DIR;
const MODES = ['parts', 'tex', 'mesh', 'bone', 'np', 'shot', 'cam'];

async function settle(page) {
  await page.waitForLoadState('networkidle');
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(1500);
}

async function state(page) {
  return page.evaluate(() => {
    const text = id => document.getElementById(id)?.innerText ?? null;
    const options = [...document.querySelectorAll('#assets option')].map(o => o.textContent);
    return {
      tabs: [...document.querySelectorAll('#tabs button')].map(b => [b.textContent, b.disabled, b.className]),
      title: text('title'),
      kind: text('kind'),
      status: text('status'),
      dirty: text('dirty'),
      count: text('count'),
      options: [options.length, ...options.slice(0, 8)],
      tools: text('tools'),
      hint: text('hint'),
    };
  });
}

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME,
    args: ['--enable-unsafe-swiftshader', '--force-device-scale-factor=1'],
  });
  const summary = {};
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    const errors = [];
    page.on('pageerror', e => errors.push('pageerror: ' + e.message));
    page.on('console', m => m.type() === 'error' && errors.push('console: ' + m.text()));
    const shot = async name => page.screenshot({ path: path.join(out, name + '.png') });
    // A change of #hash alone does not reload the page, so always start from a blank page.
    const open = async mode => {
      await page.goto('about:blank');
      await page.goto(url + '#' + mode);
      await page.waitForFunction(() => document.querySelector('#tabs button'));
      await settle(page);
    };

    for (const mode of MODES) {
      await open(mode);
      summary[mode] = await state(page);
      await shot(mode);
      if (mode === 'parts' || mode === 'bone') {
        // Pick another list entry and move the clock, then look again. Selecting resets the
        // view, which is fitted to the pose on the next frame, so let that frame happen first.
        if (mode === 'bone' && await page.locator('#boneTree').count()) {
          const token = await page.$eval('#assets', e => e.options[3].value);
          await page.locator('#filter').fill(token.split('/')[0]);
          await page.locator('#boneTree button[data-channel="' + token + '"]').click();
          await page.locator('#filter').fill('');
        } else {
          await page.selectOption('#assets', { index: 3 });
          await page.dispatchEvent('#assets', 'change');
        }
        await settle(page);
        await page.$eval('#time', el => {
          el.value = String(Number(el.max || 1) / 3);
          el.dispatchEvent(new Event('input', { bubbles: true }));
        });
        await settle(page);
        summary[mode + '-selected'] = await state(page);
        await shot(mode + '-selected');
      }
    }

    await open('parts');
    await page.click('#newPart');
    await page.locator('#auTry').waitFor();
    await settle(page);
    summary.author = await page.evaluate(() => document.querySelector('#authorDialog')?.innerText);
    await shot('author');

    await open('parts');
    await page.click('#workMenu');
    await page.click('#library');
    await page.waitForFunction(() => document.querySelector('#libraryList').options.length > 0);
    await settle(page);
    summary.library = await page.evaluate(() => ({
      status: document.querySelector('#libraryStatus').innerText,
      first: [...document.querySelector('#libraryList').options].slice(0, 5).map(o => o.textContent),
    }));
    await shot('library');
    summary.errors = errors;
  } finally {
    await browser.close();
  }
  fs.writeFileSync(path.join(out, 'summary.json'), JSON.stringify(summary, null, 1));
})().catch(e => {
  console.error(e);
  process.exit(1);
});
