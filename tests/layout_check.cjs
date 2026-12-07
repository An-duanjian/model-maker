/* New UI actions use visible controls. Read-only datasets locate the rendered keys. */
const fs = require('fs'),
  path = require('path'),
  assert = require('assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_CORE);
const out = process.env.OUT_DIR,
  url = process.env.EDITOR_URL;
const fixture = JSON.parse(fs.readFileSync(path.join(out, 'fixture-report.json'), 'utf8'));
const report = { checks: {}, drafts: {}, errors: [], evidence: {} };
const same = (a, b) => assert.deepEqual(a, b);
let browser, page;
(async () => {
  browser = await chromium.launch({
    executablePath: process.env.CHROME,
    args: ['--enable-unsafe-swiftshader', '--force-device-scale-factor=1'],
  });
  report.environment = { node: process.version, chrome: await browser.version() };
  const attach = p => {
    p.on('pageerror', e => report.errors.push(e.message));
    p.on('console', m => {
      if (m.type() === 'error') report.errors.push(m.text());
    });
  };
  page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  attach(page);
  const u = new URL(url);
  u.hash = 'bone';
  u.searchParams.set('channel', fixture.token);
  await page.goto(u.href);
  await page.waitForSelector('[data-field="关键帧"]');
  const settle = () =>
    page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
  const check = async (name, fn) => {
    await fn();
    report.checks[name] = true;
    console.log('ok', name);
  };
  const button = async name => {
    await page.getByRole('button', { name, exact: true }).click();
    await settle();
  };
  const choose = async token => {
    await page.locator('#filter').fill(token.split('/')[0]);
    await page.locator('#boneTree button[data-channel="' + token + '"]').click();
    await page.locator('#filter').fill('');
    await settle();
  };
  const save = async () => {
    if (await page.locator('#save').isEnabled()) {
      const done = page.waitForResponse(
        r => r.url() === url + 'save' && r.request().method() === 'POST',
      );
      await page.click('#save');
      const r = await done;
      assert.ok(r.ok(), await r.text());
      await settle();
    }
    return page.evaluate(async () => await (await fetch('draft')).json());
  };
  const curveState = () => page.$eval('#curve', e => JSON.parse(e.dataset.keyState));
  const state = () => page.$eval('#sheet', e => JSON.parse(e.dataset.keyState));
  const screenshot = name => page.screenshot({ path: path.join(out, name + '.png') });
  const sheetPoint = async (n, token) => {
    const s = await state(),
      b = await page.locator('#sheet').boundingBox(),
      p = s.points.find(p => p.k === n && p.token === (token || s.channel));
    assert.ok(p, 'missing key ' + n);
    return { x: b.x + p.x, y: b.y + p.y };
  };
  const clickKey = async (n, shift = false) => {
    const p = await sheetPoint(n);
    if (shift) await page.keyboard.down('Shift');
    await page.mouse.click(p.x, p.y);
    if (shift) await page.keyboard.up('Shift');
    await settle();
  };
  const drag = async (n, frames, release = true) => {
    const s = await state(),
      p = await sheetPoint(n),
      dx = (frames / fixture.clip.sampleRate / s.span) * s.pw;
    await page.mouse.move(p.x, p.y);
    await page.mouse.down();
    await page.mouse.move(p.x + dx, p.y, { steps: 8 });
    if (release) await page.mouse.up();
    await settle();
  };
  const empty = await save();
  await check('tree-hierarchy-and-visible-selection', async () => {
    assert.ok((await page.locator('#boneTree .bone-group').count()) > 5);
    assert.equal(await page.locator('#boneTree .bone-node').count(), fixture.pose.bones.length);
    const selected = page.locator('#boneTree [aria-current="true"]');
    same(await selected.getAttribute('data-channel'), fixture.token);
    const b = await selected.boundingBox(),
      t = await page.locator('#boneTree').boundingBox();
    assert.ok(b.y >= t.y && b.y + b.height <= t.y + t.height + 1);
    assert.match(await selected.textContent(), /◆156/);
  });
  await check('core-inspector-fits-1440x900', async () => {
    const bounds = await page.locator('.inspector').boundingBox();
    for (const locator of [
      page.locator('[data-field="关键帧时间 / 帧"]'),
      page.locator('[data-field="关键帧值"]'),
      page.getByRole('button', { name: '复制／镜像到其他骨骼或动作', exact: true }),
      page.getByRole('button', { name: '恢复本通道原始曲线', exact: true }),
    ]) {
      const b = await locator.boundingBox();
      assert.ok(b.y >= bounds.y && b.y + b.height <= bounds.y + bounds.height);
    }
    await screenshot('workspace-1440');
  });
  await check('tree-keyboard-fold-and-reopen', async () => {
    const summary = page.locator(
      '.bone-node[data-node="' + fixture.token.split('/')[0] + '"] > summary',
    );
    await summary.focus();
    await page.keyboard.press('ArrowLeft');
    same(await summary.locator('..').getAttribute('open'), null);
    await page.keyboard.press('ArrowRight');
    await settle();
    assert.notEqual(await summary.locator('..').getAttribute('open'), null);
    await page.keyboard.press('ArrowDown');
    same(await page.evaluate(() => document.activeElement.tagName), 'BUTTON');
  });
  await check('localized-channel-search', async () => {
    await page.locator('#filter').fill('旋转');
    await settle();
    const tokens = await page
      .locator('#boneTree button[data-channel]')
      .evaluateAll(es => es.map(e => e.dataset.channel));
    assert.ok(tokens.length > 20);
    assert.ok(tokens.every(k => k.endsWith('/rotate/value')));
    assert.ok(await page.locator('[data-field="关键帧"]').count());
    await choose(fixture.token);
  });
  await check('readonly-tracks-remain-disabled', async () => {
    const pair = Object.entries(fixture.clip.tracks).find(
      ([bn, tr]) =>
        Object.values(tr).some(v => Array.isArray(v) && v.length) &&
        !Object.keys(fixture.clip.channels).some(k => k.startsWith(bn + '/')),
    );
    assert.ok(pair, 'no readonly fixture');
    await page.locator('#filter').fill(pair[0]);
    await settle();
    const locked = page.locator('#boneTree button:disabled');
    assert.ok((await locked.count()) > 0);
    assert.match(await locked.first().textContent(), /🔒/);
    same(await save(), empty);
    await choose(fixture.token);
  });
  await check('group-filter-and-channel-sync', async () => {
    const group = fixture.pose.groups[fixture.token.split('/')[0]];
    await page.selectOption('#group', group);
    await settle();
    const bones = await page
      .locator('#boneTree .bone-node')
      .evaluateAll(es => es.map(e => e.dataset.node));
    assert.ok(bones.length > 0 && bones.every(b => fixture.pose.groups[b] === group));
    await page.selectOption('#group', '');
    await choose(fixture.token);
  });
  await check('sheet-one-row-per-current-bone-channel', async () => {
    await button('摄影表');
    const s = await state();
    same(s.bone, fixture.token.split('/')[0]);
    same(s.rows.length, 5);
    same(await page.locator('#sheetLabels button').count(), 5);
    same(await page.locator('#curve').isVisible(), false);
    await screenshot('sheet-1440');
  });
  await check('sheet-key-click-and-channel-selection', async () => {
    const token = fixture.token.replace('/rotate/value', '/translate/x'),
      p = await sheetPoint(1, token);
    await page.mouse.click(p.x, p.y);
    await settle();
    const s = await state();
    same(s.channel, token);
    same(s.selected, [1]);
    same(await page.locator('#boneTree [aria-current="true"]').getAttribute('data-channel'), token);
    assert.ok(
      Math.abs(Number(await page.inputValue('[data-field="关键帧时间 / 帧"]')) - 155) < 1e-4,
    );
  });
  await check('sheet-keyboard-channel-navigation', async () => {
    await page.locator('#sheet').focus();
    await page.keyboard.press('ArrowDown');
    await settle();
    assert.ok((await state()).channel.endsWith('/translate/y'));
    await page.keyboard.press('ArrowUp');
    await settle();
    assert.ok((await state()).channel.endsWith('/translate/x'));
  });
  await check('shared-zoom-and-time-window', async () => {
    await button('放大时间轴');
    const s = await state();
    assert.ok(s.span < fixture.clip.duration);
    await button('曲线');
    const c = await curveState();
    same(c.start, s.start);
    same(c.span, s.span);
    await button('摄影表');
    const back = await state();
    same(back.start, s.start);
    same(back.span, s.span);
    await button('全段');
    same(await save(), empty);
  });
  const sparse = fixture.token.replace('/rotate/value', '/translate/x');
  await choose(sparse);
  const base = (await state()).keys;
  const addAt = async seconds => {
    const s = await state(),
      b = await page.locator('#sheet').boundingBox(),
      row = s.rows.findIndex(r => r.token === s.channel);
    await page.mouse.dblclick(
      b.x + s.left + ((seconds - s.start) / s.span) * s.pw,
      b.y + 24 + row * 27 + 13.5,
    );
    await settle();
  };
  await check('sheet-double-click-inserts-frame-aligned-key', async () => {
    await addAt(1);
    const s = await state();
    same(s.keys.length, base.length + 1);
    same(s.keys[1][0], 1);
    assert.match(await page.locator('#boneTree [aria-current="true"]').textContent(), /◆3/);
    report.drafts.insert = await save();
  });
  await check('sheet-drag-changes-time-only', async () => {
    const before = (await state()).keys;
    await drag(1, 15);
    const keys = (await state()).keys;
    same(keys[1][0], 1.5);
    same(
      keys.map(k => k[1]),
      before.map(k => k[1]),
    );
    same(keys[0], before[0]);
    same(keys.at(-1), before.at(-1));
    report.drafts.move = await save();
  });
  await check('sheet-edit-undo-redo-is-one-step', async () => {
    await button('撤销');
    same((await state()).keys[1][0], 1);
    await button('重做');
    same((await state()).keys[1][0], 1.5);
  });
  await check('sheet-multi-select-group-time-drag', async () => {
    await addAt(2.5);
    await clickKey(1);
    await clickKey(2, true);
    same((await state()).selected, [1, 2]);
    const before = (await state()).keys;
    await drag(1, 6);
    const s = await state();
    assert.ok(Math.abs(s.keys[1][0] - 1.7) < 1e-8);
    assert.ok(Math.abs(s.keys[2][0] - 2.7) < 1e-8);
    same(
      s.keys.map(k => k[1]),
      before.map(k => k[1]),
    );
    report.drafts.group = await save();
  });
  await check('escape-cancels-sheet-drag', async () => {
    const before = (await state()).keys;
    await drag(1, 3, false);
    await page.keyboard.press('Escape');
    await page.mouse.up();
    await settle();
    same((await state()).keys, before);
    same(await save(), report.drafts.group);
  });
  await check('switching-view-cancels-sheet-drag', async () => {
    const before = (await state()).keys;
    await drag(1, 3, false);
    await page.locator('#curveMode').focus();
    await page.keyboard.press('Enter');
    await page.mouse.up();
    await settle();
    same((await curveState()).keys, before);
    await button('摄影表');
    same(await save(), report.drafts.group);
  });
  await check('switching-channel-cancels-sheet-drag', async () => {
    await drag(1, 3, false);
    const other = page.locator('#sheetLabels button').filter({ hasText: '位移 Y' });
    await other.focus();
    await page.keyboard.press('Enter');
    await page.mouse.up();
    await settle();
    await choose(sparse);
    same(await save(), report.drafts.group);
  });
  await check('sheet-endpoints-cannot-move', async () => {
    const before = (await state()).keys;
    await clickKey(0);
    await drag(0, 12);
    same((await state()).keys, before);
    same(await save(), report.drafts.group);
  });
  await check('whole-channel-sheet-rejects-structural-edits', async () => {
    const whole = Object.keys(fixture.clip.channels).find(k => fixture.clip.channels[k].whole);
    assert.ok(whole);
    await choose(whole);
    const before = (await state()).keys;
    await page.locator('#sheet').focus();
    await page.keyboard.press('Insert');
    await settle();
    await page.keyboard.press('Delete');
    await settle();
    same((await state()).keys, before);
    same(await save(), report.drafts.group);
    await choose(sparse);
  });
  await check('switching-clip-cancels-sheet-drag', async () => {
    await drag(1, 3, false);
    const other = await page.$eval(
      '#clips',
      e => [...e.options].find(o => o.value !== 'wait').value,
    );
    await page.selectOption('#clips', other);
    await page.mouse.up();
    await page.waitForFunction(name => {
      const value = document.querySelector('#sheet').dataset.keyState;
      return value && JSON.parse(value).clip === name;
    }, other);
    await page.selectOption('#clips', 'wait');
    await page.waitForFunction(() => {
      const value = document.querySelector('#sheet').dataset.keyState;
      return value && JSON.parse(value).clip === 'wait';
    });
    await choose(sparse);
    same(await save(), report.drafts.group);
  });
  await check('sheet-delete-and-undo-preserve-other-keys', async () => {
    const before = (await state()).keys;
    await clickKey(1);
    await page.keyboard.press('Delete');
    await settle();
    same((await state()).keys, [before[0], ...before.slice(2)]);
    await button('撤销');
    same((await state()).keys, before);
    same(await save(), report.drafts.group);
  });
  await check('sheet-selected-keys-survive-view-switch', async () => {
    await clickKey(1);
    await clickKey(2, true);
    await button('曲线');
    same((await curveState()).selected, [1, 2]);
    await button('摄影表');
    same((await state()).selected, [1, 2]);
  });
  await check('onion-skin-keeps-current-render-and-draft', async () => {
    await clickKey(1);
    // Drawing-buffer readback can be blank after WebGL presentation. Compare
    // compositor pixels with only the transparent ghost overlay hidden.
    const currentImage = async () => {
      await page
        .locator('#view,#onionLegend')
        .evaluateAll(es => es.forEach(e => (e.style.visibility = 'hidden')));
      const png = await page.locator('#gl').screenshot();
      await page
        .locator('#view,#onionLegend')
        .evaluateAll(es => es.forEach(e => (e.style.visibility = '')));
      return png;
    };
    const before = await currentImage();
    await button('洋葱皮');
    const s = await page.$eval('#view', e => JSON.parse(e.dataset.onionState));
    same(s.frames.length, 2);
    assert.ok(s.frames.every(f => f.parts.length > 0));
    assert.ok(Math.abs(s.frames[0].time - (s.time - 0.1)) < 1e-8);
    assert.ok(Math.abs(s.frames[1].time - (s.time + 0.1)) < 1e-8);
    assert.ok((await currentImage()).equals(before), 'onion skin changed current mesh pixels');
    report.evidence.onion = s;
    await screenshot('onion-sheet');
    await button('洋葱皮');
    assert.ok((await currentImage()).equals(before), 'onion skin changed restored mesh pixels');
    same(await save(), report.drafts.group);
  });
  await check('onion-boundaries-clamp-without-duplicate-current-frame', async () => {
    await page.selectOption('[data-field="关键帧"]', '0');
    await settle();
    await button('洋葱皮');
    let s = await page.$eval('#view', e => JSON.parse(e.dataset.onionState));
    same(s.frames.length, 1);
    same(s.frames[0].time, 0.1);
    const last = String((await state()).keys.length - 1);
    await page.selectOption('[data-field="关键帧"]', last);
    await settle();
    s = await page.$eval('#view', e => JSON.parse(e.dataset.onionState));
    same(s.frames.length, 1);
    assert.ok(s.frames[0].time < s.time);
    await button('洋葱皮');
  });
  await check('skeleton-toggle-is-preview-only', async () => {
    await button('显示骨架');
    same(await page.locator('#boneLines').getAttribute('aria-pressed'), 'true');
    await button('隐藏骨架');
    same(await save(), report.drafts.group);
  });
  await check('expanded-inspector-can-scroll-to-entire-help', async () => {
    const details = page.locator('.bone-details');
    await details.locator('summary').click();
    const last = page.locator('#tools > .memo').last();
    await last.scrollIntoViewIfNeeded();
    const b = await last.boundingBox(),
      panel = await page.locator('.inspector').boundingBox();
    assert.ok(b.y + b.height <= panel.y + panel.height + 1);
    await details.locator('summary').click();
    await page.locator('.inspector').evaluate(e => (e.scrollTop = 0));
  });
  for (const [width, height] of [
    [1024, 768],
    [768, 900],
    [390, 844],
  ])
    await check('responsive-' + width + 'x' + height, async () => {
      await page.setViewportSize({ width, height });
      await settle();
      const size = await page.evaluate(() => ({
        doc: document.documentElement.scrollWidth,
        win: innerWidth,
      }));
      assert.ok(size.doc <= size.win, 'horizontal overflow');
      const stage = await page.locator('#stage').boundingBox();
      assert.ok(stage.width > 100 && stage.height >= 90);
      if (width < 650) {
        const tree = await page.locator('#boneTree').boundingBox();
        assert.ok(tree.height >= 80, 'mobile bone tree has no usable height');
        for (const id of ['poseMode', 'onionSkin', 'boneLines']) {
          const button = await page.locator('#' + id).boundingBox();
          const center = await page.locator('.center').boundingBox();
          assert.ok(
            button.y >= center.y && button.y + button.height <= stage.y,
            'mobile stage action clipped: ' + id,
          );
        }
        await page.click('#foldTools');
        await settle();
        const input = page.locator('[data-field="关键帧值"]');
        await input.scrollIntoViewIfNeeded();
        assert.ok(await input.isVisible());
      }
      await page.screenshot({
        path: path.join(out, 'responsive-' + width + '.png'),
        fullPage: width < 650,
      });
    });
  await page.setViewportSize({ width: 1440, height: 900 });
  await settle();
  await check('view-navigation-does-not-alter-saved-draft', async () =>
    same(await save(), report.drafts.group),
  );
  await check('software-renderer-onion-off-restores-current-image', async () => {
    const soft = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    attach(soft);
    await soft.addInitScript(() => {
      const original = HTMLCanvasElement.prototype.getContext;
      HTMLCanvasElement.prototype.getContext = function (type, ...args) {
        return /^webgl/.test(type) ? null : original.call(this, type, ...args);
      };
    });
    await soft.goto(u.href);
    await soft.waitForFunction(token => {
      const state = document.querySelector('#curve')?.dataset.keyState;
      return state && JSON.parse(state).channel === token;
    }, fixture.token);
    await soft.waitForLoadState('networkidle');
    await soft.evaluate(() => document.fonts.ready);
    // A fresh software canvas may change rasterization on its first redraw.
    // First prove that two ordinary redraws agree, then demand exact restoration.
    await soft.click('#fit');
    await soft.evaluate(
      () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))),
    );
    const before = await soft.$eval('#view', e => e.toDataURL());
    await soft.click('#fit');
    await soft.evaluate(
      () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))),
    );
    assert.equal(
      await soft.$eval('#view', e => e.toDataURL()),
      before,
      'software baseline is unstable',
    );
    await soft.click('#onionSkin');
    await soft.waitForFunction(() => document.querySelector('#view').dataset.onionState);
    await soft.click('#onionSkin');
    await soft.evaluate(
      () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))),
    );
    assert.ok(
      await soft.$eval('#view', (e, before) => e.toDataURL() === before, before),
      'onion skin changed restored software pixels',
    );
    await soft.close();
  });
  assert.equal(report.errors.length, 0);
  report.ok = true;
})()
  .catch(e => {
    report.failure = e.stack;
    report.ok = false;
    console.error(e);
  })
  .finally(async () => {
    if (page && !report.ok)
      await page.screenshot({ path: path.join(out, 'failure.png') }).catch(() => {});
    fs.writeFileSync(path.join(out, 'browser.json'), JSON.stringify(report, null, 2));
    if (browser) await browser.close();
    if (!report.ok) process.exitCode = 1;
  });
