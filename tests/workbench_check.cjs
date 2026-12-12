const fs = require('fs'),
  path = require('path'),
  assert = require('assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_CORE);
const out = process.env.OUT_DIR,
  home = process.env.EDITOR_URL;
const fixture = JSON.parse(fs.readFileSync(path.join(out, 'fixture.json'), 'utf8'));
const report = { checks: {}, errors: [], evidence: {} };
let browser, page;
(async () => {
  browser = await chromium.launch({
    executablePath: process.env.CHROME,
    args: ['--enable-unsafe-swiftshader', '--force-device-scale-factor=1'],
  });
  report.environment = { node: process.version, chrome: await browser.version() };
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  page = await context.newPage();
  page.on('pageerror', error => report.errors.push(error.message));
  const requests = [];
  page.on('request', request => requests.push(request.url()));
  const check = async (name, fn) => {
    await fn();
    report.checks[name] = true;
    console.log('ok', name);
  };
  const state = () => page.evaluate(async () => await (await fetch('info')).json());
  const api = (route, body, headers = {}) =>
    page.evaluate(
      async ({ route, body, headers }) => {
        const response = await fetch(route, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', ...headers },
          body: JSON.stringify(body),
        });
        return { status: response.status, value: await response.json() };
      },
      { route, body, headers },
    );
  const welcome = async () => {
    await page.goto(home);
    await page.locator('#outputPath').filter({ hasText: 'editor' }).waitFor({ state: 'attached' });
  };
  const loaded = async () => {
    await page.waitForURL(url => url.href !== home && url.hash === '#parts', { timeout: 120000 });
    await page.locator('#tabs button').first().waitFor({ timeout: 60000 });
    await page.waitForFunction(
      () => !document.querySelector('#project').textContent.includes('读取'),
    );
    return state();
  };
  await welcome();
  await check('empty-startup-without-samples-or-model-requests', async () => {
    assert.deepEqual(await state(), { workbench: true, loaded: false, toolboxLibrary: true });
    assert.equal(await page.locator('#gl').count(), 0);
    for (const name of ['保存草稿','导出候选包'])
      assert.equal(await page.getByRole('button', { name, exact: true }).count(), 0);
    await page.click('#launchAgent');
    assert.equal(await page.locator('#launchAgent').getAttribute('aria-current'), 'page');
    await page.click('#launchEdit');
    assert.equal(await page.locator('#launchEdit').getAttribute('aria-current'), 'page');
    assert.ok(!requests.some(url => /\/(draft|mesh|clip|pose|image)(\?|$)/.test(url)));
    await page.screenshot({ path: path.join(out, 'empty-desktop.png') });
  });
  await check('empty-routes-reject-editing-and-invalid-sessions', async () => {
    assert.equal((await context.request.get(home + 'draft')).status(), 409);
    assert.equal((await api('save', {})).status, 409);
    assert.equal((await api('build', {})).status, 409);
    assert.equal(
      (
        await context.request.post(home + 'project-open', { data: { model: fixture.model } })
      ).status(),
      400,
    );
    assert.equal(
      (await context.request.get(home.replace(/\/[A-Za-z0-9_-]{24}\//, '/invalid/'))).status(),
      400,
    );
    assert.equal(
      (await context.request.get(home, { headers: { Host: 'localhost:1' } })).status(),
      400,
    );
  });
  await check('responsive-empty-workbench-no-horizontal-overflow', async () => {
    await page.setViewportSize({ width: 390, height: 844 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await page.locator('#openProject').scrollIntoViewIfNeeded();
    const b = await page.locator('#openProject').boundingBox();
    assert.ok(b.width > 250 && b.height >= 35);
    await page.screenshot({ path: path.join(out, 'empty-mobile.png'), fullPage: true });
    await page.setViewportSize({ width: 1440, height: 900 });
  });
  await check('local-mode-tabs-keyboard-and-empty-validation', async () => {
    await page.click('#openProject');
    assert.match(await page.locator('#openStatus').innerText(), /请先选择/);
    await page.locator('#projectMode').focus();
    await page.keyboard.press('ArrowRight');
    assert.equal(await page.locator('#bundleMode').getAttribute('aria-selected'), 'true');
    assert.equal(await page.locator('#npGroup').isHidden(), true);
    await page.keyboard.press('Home');
    assert.equal(await page.locator('#projectMode').getAttribute('aria-selected'), 'true');
  });
  let picker = { path: '', cancelled: true },
    pickerStatus = 200;
  await page.route('**/project-choose', route =>
    route.fulfill({
      status: pickerStatus,
      contentType: 'application/json',
      body: JSON.stringify(picker),
    }),
  );
  await check('native-picker-cancel-retains-path-and-unlocks-controls', async () => {
    await page.fill('#modelPath', 'keep me');
    await page.click('#chooseModel');
    await page.getByRole('status').filter({ hasText: '已取消' }).waitFor();
    assert.equal(await page.inputValue('#modelPath'), 'keep me');
    assert.equal(await page.locator('#openProject').isEnabled(), true);
  });
  await check('native-picker-unicode-selection-and-failure-retry', async () => {
    picker = { path: fixture.model, cancelled: false };
    await page.click('#chooseModel');
    await page.getByRole('status').filter({ hasText: '已选择' }).waitFor();
    assert.equal(await page.inputValue('#modelPath'), fixture.model);
    pickerStatus = 400;
    picker = { error: '无法打开选择窗口；可直接粘贴路径。' };
    await page.click('#chooseModel');
    await page.getByRole('status').filter({ hasText: '无法打开选择窗口' }).waitFor();
    assert.equal(await page.locator('#openProject').isEnabled(), true);
  });
  await page.unroute('**/project-choose');
  await check('incomplete-project-shows-error-and-retains-empty-page', async () => {
    await page.fill('#modelPath', fixture.invalid);
    await page.click('#openProject');
    await page.getByRole('status').filter({ hasText: '缺少 mapping.json' }).waitFor();
    assert.equal(page.url(), home);
    assert.equal((await state()).loaded, false);
    assert.equal(await page.locator('#openProject').isEnabled(), true);
    await page.screenshot({ path: path.join(out, 'invalid-project.png') });
  });
  await check('optional-np-required-and-invalid-path-recoverable', async () => {
    await page.fill('#modelPath', fixture.model);
    await page.check('#withNp');
    await page.click('#openProject');
    await page.getByRole('status').filter({ hasText: '请选择宝具工程' }).waitFor();
    await page.fill('#npPath', fixture.invalid + '/missing');
    await page.click('#openProject');
    await page.getByRole('status').filter({ hasText: '宝具工程文件夹不存在' }).waitFor();
    assert.equal((await state()).loaded, false);
    await page.uncheck('#withNp');
  });
  let firstUrl;
  await check('real-unicode-project-opens-editor-in-current-tab', async () => {
    await page.click('#openProject');
    const info = await loaded();
    assert.equal(info.id, '205420');
    assert.ok(info.partAuthoring);
    assert.ok(info.output.includes(path.join('editor', info.project.slice(0, 16))));
    firstUrl = page.url().split('#')[0];
    report.evidence.local = { url: firstUrl, id: info.id, project: info.project };
    assert.equal(context.pages().length, 1);
    await page.screenshot({ path: path.join(out, 'loaded-project.png') });
  });
  await check('loaded-editor-real-draft-save-and-bone-workspace', async () => {
    const draft = await page.evaluate(async () => {
      const response = await fetch('draft');
      return { data: await response.json(), etag: response.headers.get('ETag') };
    });
    const saved = await api('save', draft.data, { 'If-Match': draft.etag });
    assert.equal(saved.status, 200);
    assert.ok(fs.existsSync(saved.value.path));
    await page.locator('[data-mode=bone]').click();
    await page.locator('#boneTree button[data-channel]:visible').first().waitFor();
    assert.ok(await page.locator('#sheetMode').isVisible());
  });
  await check('browser-back-restores-interactive-empty-workbench', async () => {
    await page.goBack();
    await page.locator('#openProject').waitFor();
    assert.equal(await page.locator('#openProject').isEnabled(), true);
    assert.equal((await state()).loaded, false);
  });
  await welcome();
  await check('reopening-same-project-directly-into-agent-workspace', async () => {
    await page.click('#launchAgent');
    await page.fill('#modelPath', fixture.model);
    await page.click('#openProject');
    await page.locator('#agentWorkspace').waitFor({timeout:90000});
    await page.waitForFunction(() => !document.querySelector('#downloadObservation').disabled);
    assert.equal(page.url().split('#')[0], firstUrl);
    assert.equal(new URL(page.url()).hash,'#agent');
    assert(await page.locator('#editorMain').isHidden());
  });
  await welcome();
  await check('real-project-with-np-opens-matching-editor', async () => {
    await page.fill('#modelPath', fixture.model);
    await page.check('#withNp');
    await page.fill('#npPath', fixture.np);
    await page.click('#openProject');
    const info = await loaded();
    assert.equal(info.id, '205420');
    assert.notEqual(page.url().split('#')[0], firstUrl);
    assert.ok(info.cameraUsage && Object.keys(info.cameraUsage).length);
    report.evidence.withNp = { project: info.project };
  });
  await welcome();
  await check('invalid-raw-bundle-rejected-without-leaving-welcome', async () => {
    await page.click('#bundleMode');
    await page.fill('#modelPath', fixture.badBundle);
    await page.click('#openProject');
    await page.waitForFunction(
      () => document.querySelector('#openStatus').dataset.error === 'true',
    );
    assert.equal(page.url(), home);
    assert.equal(await page.locator('#openProject').isEnabled(), true);
  });
  let importedUrl;
  await check('real-raw-unity-bundle-import-converts-and-opens', async () => {
    await page.fill('#modelPath', fixture.bundle);
    await page.click('#openProject');
    const info = await loaded();
    assert.equal(info.id, '205420');
    assert.equal(context.pages().length, 1);
    importedUrl = page.url().split('#')[0];
    const imports = path.join(out, 'editor', '本地导入');
    const folders = fs.readdirSync(imports).filter(name => /^[0-9a-f]{64}$/.test(name));
    assert.equal(folders.length, 1);
    assert.ok(fs.existsSync(path.join(imports, folders[0], 'project', 'mapping.json')));
    report.evidence.imported = { project: info.project, cache: folders[0] };
  });
  await welcome();
  await check('repeat-raw-import-reuses-cached-project-and-session', async () => {
    await page.click('#bundleMode');
    await page.fill('#modelPath', fixture.bundle);
    await page.click('#openProject');
    await loaded();
    assert.equal(page.url().split('#')[0], importedUrl);
  });
  await welcome();
  await check('blank-workbench-model-library-settings-and-cancel', async () => {
    await page.click('#library');
    await page.locator('#libraryDialog[open]').waitFor();
    await page.click('#libraryClose');
    assert.equal((await state()).loaded, false);
    await page.click('#library');
    await page.fill('#libraryHome', fixture.toolbox);
    await page.click('#librarySave');
    await page.locator('#libraryList option').filter({ hasText: '205420' }).waitFor();
    assert.equal(await page.locator('#libraryOpen').isEnabled(), true);
    await page.screenshot({ path: path.join(out, 'empty-library.png') });
  });
  await check('blank-model-library-real-local-load-in-current-tab', async () => {
    await page.click('#libraryOpen');
    const info = await loaded();
    assert.equal(info.id, '205420');
    assert.equal(info.toolboxRegion, 'Bilibili');
    assert.equal(context.pages().length, 1);
    assert.ok((await context.request.get(home + 'info')).ok());
    assert.equal((await (await context.request.get(home + 'info')).json()).loaded, false);
    report.evidence.library = { project: info.project, region: info.toolboxRegion };
  });
  await check('existing-editor-library-keeps-new-tab-behavior', async () => {
    await page.click('#workMenu');
    await page.click('#library');
    await page.locator('#libraryList option').filter({ hasText: '205420' }).waitFor();
    const popupPromise = page.waitForEvent('popup');
    await page.click('#libraryOpen');
    const popup = await popupPromise;
    await popup.waitForURL(url => url.hash === '#parts', { timeout: 120000 });
    await popup.locator('#tabs button').first().waitFor();
    assert.equal(context.pages().length, 2);
    await popup.close();
  });
  assert.deepEqual(report.errors, []);
  report.ok = true;
})()
  .catch(async error => {
    report.ok = false;
    report.failure = error.stack;
    if (page && !page.isClosed()) report.status=await page.locator('#libraryStatus').allTextContents();
    console.error(error.stack);
  })
  .finally(async () => {
    if (browser) await browser.close();
    fs.writeFileSync(path.join(out, 'browser.json'), JSON.stringify(report, null, 2));
    process.exitCode = report.ok ? 0 : 1;
  });
