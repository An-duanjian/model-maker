const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_CORE);
const out = process.env.OUT_DIR,
  url = process.env.EDITOR_URL;
const report = { ok: false, checks: {}, errors: [] };
let browser, page;

(async () => {
  browser = await chromium.launch({
    executablePath: process.env.CHROME,
    args: ['--enable-unsafe-swiftshader'],
  });
  page = await browser.newPage({ viewport: { width: 1440, height: 1030 } });
  page.on('pageerror', e => report.errors.push(e.message));
  const sel = id => page.locator('#' + id);
  const btn = name => page.getByRole('button', { name, exact: true });
  const draft = () => page.evaluate(async () => (await fetch('draft')).json());
  const sameGeometry = (actual, expected) => {
    for (const prop of ['xy', 'uv', 'tr']) assert.deepEqual(actual[prop], expected[prop], prop);
  };
  const ready = async () => {
    await sel('newPart').waitFor();
    await page.waitForFunction(
      () =>
        document.querySelector('#assets').length &&
        JSON.parse(document.querySelector('#view').dataset.viewport || '{}').camera,
    );
  };
  await page.goto(url + '#parts');
  await ready();
  const initial = await draft();
  assert.deepEqual(initial.props, {});
  const open = async () => {
    await sel('newPart').click();
    await sel('authorDialog').waitFor();
  };
  const pngFile = (name, b64) => ({
    name,
    mimeType: 'image/png',
    buffer: Buffer.from(b64, 'base64'),
  });
  const load = file => sel('auFile').setInputFiles(file);
  const trace = async () => {
    await page.waitForFunction(() =>
      document.querySelector('#auTraceInfo')?.textContent.includes('个三角面'),
    );
    assert.equal(await sel('auApply').isEnabled(), true);
    const [points, faces] = (await sel('auTraceInfo').innerText())
      .match(/\d+/g)
      .slice(0, 2)
      .map(Number);
    return { points, faces };
  };
  const apply = async () => {
    const pending = page.waitForRequest(r => r.url() === url + 'validate' && r.method() === 'POST');
    await sel('auApply').click();
    const request = await pending;
    await sel('authorDialog').waitFor({ state: 'detached' });
    const draft = request.postDataJSON(),
      key = await sel('assets').inputValue();
    assert.ok(draft.props[key], key);
    return { key, p: draft.props[key] };
  };
  const fixture = await page.evaluate(() => {
    const c = Object.assign(document.createElement('canvas'), { width: 120, height: 88 });
    const ctx = c.getContext('2d'),
      data = ctx.createImageData(c.width, c.height);
    for (let y = 0; y < c.height; y++)
      for (let x = 0; x < c.width; x++) {
        const i = 4 * (y * c.width + x),
          near = Math.hypot(x - 89, y - 46);
        const strand = y > 4 && y < 83 && Math.abs(x - 34 - Math.round(16 * Math.sin(y / 18))) <= 1;
        const ring = near < 20 && near > 11;
        if (!strand && !ring) continue;
        data.data.set(strand ? [234, 123, 70, y < 11 ? 8 : 255] : [145, 188, 232, 255], i);
      }
    ctx.putImageData(data, 0, 0);
    const b64 = () => c.toDataURL().split(',')[1];
    const mask = b64();
    ctx.clearRect(0, 0, c.width, c.height);
    return { mask, transparent: b64() };
  });
  await open();
  await load(pngFile('empty.png', fixture.transparent));
  await page.waitForFunction(() =>
    document.querySelector('#auTraceInfo')?.textContent.includes('没有可见像素'),
  );
  assert.equal(await sel('auApply').isDisabled(), true);
  await sel('auCancel').click();
  assert.equal(await sel('save').isDisabled(), true);
  assert.deepEqual(await draft(), initial);
  report.checks['empty-and-cancel-leave-draft-unchanged'] = true;

  await open();
  await load(pngFile('曲形细带和镂空圆环.png', fixture.mask));
  const adaptive = await trace();
  assert.equal(await sel('auMesh').inputValue(), 'auto');
  assert.equal(await sel('auDetail').inputValue(), 'adaptive');
  assert.equal(await sel('auToManual').isDisabled(), true);
  await sel('authorDialog').screenshot({ path: path.join(out, 'adaptive.png') });
  await sel('auDetail').selectOption('exact');
  const exact = await trace();
  assert.ok(exact.faces > adaptive.faces);
  await sel('auDetail').selectOption('normal');
  const normal = await trace();
  await sel('auDetail').selectOption('adaptive');
  assert.deepEqual(await trace(), adaptive);
  await sel('auThreshold').fill('255');
  const high = await trace();
  assert.notDeepEqual(high, adaptive);
  await sel('auThreshold').fill('8');
  assert.deepEqual(await trace(), adaptive);
  report.synthetic = { adaptive, exact, normal, high };
  const synthetic = await apply();
  assert.equal(synthetic.p.tr.length / 3, adaptive.faces);
  await sel('undo').click();
  assert.equal(await sel('save').isDisabled(), true);
  await sel('redo').click();
  await page.waitForFunction(
    id => [...document.querySelector('#assets').options].some(o => o.value === id),
    synthetic.key,
  );
  await sel('assets').selectOption(synthetic.key);
  await btn('调整附件网格与挂点…').click();
  await sel('authorDialog').waitFor();
  assert.equal(await sel('auMesh').inputValue(), 'keep');
  await sel('auName').fill('细带圆环 · 更名但不重建');
  sameGeometry((await apply()).p, synthetic.p);
  report.checks['png-default-threshold-precision-undo-and-keep'] = true;

  const sourcePart = await page.evaluate(async () => {
    const { parts } = await (await fetch('pose')).json(),
      options = [...document.querySelector('#assets').options];
    const selectable = new Set(options.map(o => o.value));
    const available = parts.filter(p => !p.lock && selectable.has(p.name));
    return (available.find(p => p.name.endsWith('p017')) || available[0])?.name;
  });
  assert.ok(sourcePart, 'fixture has no exportable source part');
  await sel('assets').selectOption(sourcePart);
  const downloadPromise = page.waitForEvent('download');
  await btn('导出选中部件 .fgopart').click();
  const download = await downloadPromise,
    partFile = path.join(out, 'source.fgopart');
  await download.saveAs(partFile);
  const source = JSON.parse(fs.readFileSync(partFile));
  await open();
  await load(partFile);
  await page.waitForFunction(
    () => document.querySelector('#auName')?.value && !document.querySelector('#auApply').disabled,
  );
  assert.equal(await sel('auMesh').inputValue(), 'keep');
  const imported = await apply();
  sameGeometry(imported.p, source);
  report.checks['fgopart-preserves-original-xy-uv-and-index-list'] = true;

  await open();
  await load(pngFile('角色真实部件裁图.png', source.png));
  report.real = { part: sourcePart, adaptive: await trace() };
  await sel('auDetail').selectOption('exact');
  report.real.exact = await trace();
  await sel('auDetail').selectOption('adaptive');
  assert.deepEqual(await trace(), report.real.adaptive);
  const real = await apply();
  assert.equal(real.p.tr.length / 3, report.real.adaptive.faces);
  report.checks['real-model-part-png-runs-through-authoring'] = true;

  const save = page.waitForResponse(
    r => r.url() === url + 'save' && r.request().method() === 'POST',
  );
  await sel('save').click();
  assert.ok((await save).ok());
  await page.reload();
  await ready();
  const persisted = await draft();
  sameGeometry(persisted.props[synthetic.key], synthetic.p);
  sameGeometry(persisted.props[imported.key], source);
  sameGeometry(persisted.props[real.key], real.p);
  assert.deepEqual({ ...persisted, props: {} }, initial);
  const build = page.waitForResponse(
    r => r.url() === url + 'build' && r.request().method() === 'POST',
    { timeout: 120000 },
  );
  await sel('build').click();
  const candidate = await build;
  assert.ok(candidate.ok(), await candidate.text());
  report.candidate = (await candidate.json()).files.actor;
  assert.ok(report.candidate);
  report.checks['save-reopen-and-build'] = true;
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
