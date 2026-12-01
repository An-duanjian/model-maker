// Headless walk through bone key editing on one channel: double-click the curve to add a
// key, drag it up and then later in time, add and delete another key, undo and redo, save.
// Writes report.json and bone-keys.png into OUT_DIR. Started by bone_keys_check.py.
const fs = require('fs');
const path = require('path');
const { chromium } = require(process.env.PLAYWRIGHT_CORE);

const out = process.env.OUT_DIR;
const SELECTED = [255, 209, 123]; // the selected key's dot on the curve (#ffd17b)

async function settle(page) {
  await page.waitForLoadState('networkidle');
  await page.waitForTimeout(800);
}

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME,
    args: ['--enable-unsafe-swiftshader', '--force-device-scale-factor=1'],
  });
  const report = { steps: {} };
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    const errors = [];
    page.on('pageerror', e => errors.push('pageerror: ' + e.message));
    page.on('console', m => m.type() === 'error' && errors.push('console: ' + m.text()));
    const url = new URL(process.env.EDITOR_URL);
    url.searchParams.set('channel', process.env.CHANNEL);
    url.hash = 'bone';
    await page.goto(url.href);
    await page.waitForFunction(() => document.querySelector('[data-field="关键帧"]'));
    await settle(page);

    const state = () =>
      page.evaluate(() => {
        const q = n => document.querySelector(`[data-field="${n}"]`);
        return {
          keys: [...q('关键帧').options].map(o => o.textContent),
          selected: q('关键帧').value,
          value: q('关键帧值')?.value,
          frame: q('关键帧时间 / 帧')?.value,
          readout: document.getElementById('curveReadout').textContent,
          status: document.getElementById('status').textContent,
          dirty: document.getElementById('dirty').textContent,
        };
      });
    // Page coordinates of the selected key's dot, found by its colour.
    const selectedDot = () =>
      page.evaluate(([r, g, b]) => {
        const c = document.getElementById('curve'),
          box = c.getBoundingClientRect(),
          d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
        let sx = 0,
          sy = 0,
          n = 0;
        for (let y = 25; y < c.height; y++)
          for (let x = 0; x < c.width; x++) {
            const i = (y * c.width + x) * 4;
            if (Math.abs(d[i] - r) < 8 && Math.abs(d[i + 1] - g) < 8 && Math.abs(d[i + 2] - b) < 8) {
              sx += x;
              sy += y;
              n++;
            }
          }
        return n ? { x: box.left + sx / n, y: box.top + sy / n, n } : null;
      }, SELECTED);
    const box = await page.locator('#curve').boundingBox();
    const duration = Number(process.env.DURATION);
    const rate = Number(process.env.RATE);
    // graph(): the plot spans left..w-12 and shows the whole clip until zoomed.
    const left = Math.min(58, box.width * 0.15);
    const pw = box.width - 12 - left;
    const xAt = time => box.x + left + (time / duration) * pw;
    const drag = async (from, dx, dy) => {
      await page.mouse.move(from.x, from.y);
      await page.mouse.down();
      await page.mouse.move(from.x + dx / 4, from.y + dy / 4, { steps: 3 });
      await page.mouse.move(from.x + dx, from.y + dy, { steps: 6 });
      await page.mouse.up();
      await settle(page);
    };

    report.steps.opened = await state(page);
    await page.mouse.dblclick(xAt(duration / 2), box.y + box.height / 2);
    await settle(page);
    report.steps.inserted = await state(page);
    await drag(await selectedDot(), 0, -40);
    report.steps.raised = await state(page);
    await drag(await selectedDot(), (3.3 * pw) / (duration * rate), 0);
    report.steps.moved = await state(page);

    await page.$eval(
      '#time',
      (el, at) => {
        el.value = String(at);
        el.dispatchEvent(new Event('input', { bubbles: true }));
      },
      duration / 5,
    );
    await page.getByRole('button', { name: '在播放位置加关键帧' }).click();
    await settle(page);
    report.steps.second = await state(page);
    await page.locator('#curve').focus();
    await page.keyboard.press('Delete');
    await settle(page);
    report.steps.deleted = await state(page);
    await page.keyboard.press('Control+z');
    await settle(page);
    report.steps.undone = await state(page);
    await page.keyboard.press('Control+y');
    await settle(page);
    report.steps.redone = await state(page);

    await page.click('#save');
    await page.waitForFunction(() => document.getElementById('dirty').textContent === '草稿已保存');
    report.steps.saved = await state(page);
    await page.screenshot({ path: path.join(out, 'bone-keys.png') });
    report.errors = errors;
  } finally {
    await browser.close();
  }
  fs.writeFileSync(path.join(out, 'report.json'), JSON.stringify(report, null, 1));
})().catch(e => {
  console.error(e);
  process.exit(1);
});
