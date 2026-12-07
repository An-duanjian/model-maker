/* Real browser batch editing. Only read-only geometry is observed; all edits use UI. */
const fs = require('fs'),
  path = require('path'),
  assert = require('assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_CORE);
const out = process.env.OUT_DIR,
  url = process.env.EDITOR_URL;
const fixture = JSON.parse(fs.readFileSync(path.join(out, 'fixture-report.json'), 'utf8'));
const report = { checks: {}, drafts: {}, errors: [], evidence: {} };
const clone = x => JSON.parse(JSON.stringify(x));
const same = (a, b) => assert.deepEqual(a, b),
  near = (a, b) => assert.ok(Math.abs(a - b) < 3e-5, a + ' != ' + b);
const rounded = v => Number(v.toFixed(5));
let browser, page;
(async () => {
  browser = await chromium.launch({
    executablePath: process.env.CHROME,
    args: ['--enable-unsafe-swiftshader', '--force-device-scale-factor=1'],
  });
  page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  page.on('pageerror', e => report.errors.push(e.message));
  page.on('console', m => {
    if (m.type() === 'error') report.errors.push(m.text());
  });
  report.environment = { node: process.version, chrome: await browser.version() };
  const u = new URL(url);
  u.hash = 'bone';
  u.searchParams.set('channel', fixture.token);
  await page.goto(u.href);
  await page.waitForSelector('[data-field="关键帧"]');
  const settle = () =>
    page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
  const state = async () => {
    await settle();
    return page.$eval('#curve', el => JSON.parse(el.dataset.keyState));
  };
  const clock = async time => {
    await page.$eval(
      '#time',
      (el, t) => {
        el.value = t;
        el.dispatchEvent(new Event('input', { bubbles: true }));
      },
      time,
    );
    await settle();
  };
  const input = async (name, value) => {
    const q = page.locator('[data-field="' + name + '"]');
    await q.fill(String(value));
    await q.press('Tab');
    await settle();
  };
  const button = async name => {
    await page.getByRole('button', { name, exact: true }).click();
    await settle();
  };
  const details = async () => {
    const q = page.locator('.batch-tools');
    if (!(await q.getAttribute('open').then(x => x !== null))) await q.locator('summary').click();
  };
  const point = async n => {
    const s = await state(),
      b = await page.locator('#curve').boundingBox(),
      p = s.points.find(p => p.k === n);
    assert.ok(p, 'point missing ' + n);
    return { x: b.x + p.x, y: b.y + p.y };
  };
  const click = async (n, shift = false) => {
    const p = await point(n);
    if (shift) await page.keyboard.down('Shift');
    await page.mouse.click(p.x, p.y);
    if (shift) await page.keyboard.up('Shift');
    await settle();
  };
  const pick = async indices => {
    await details();
    await button('清空选点');
    for (const n of indices) await click(n, true);
    same((await state()).selected, indices);
  };
  const drag = async (n, dx, dy, release = true) => {
    const p = await point(n);
    await page.mouse.move(p.x, p.y);
    await page.mouse.down();
    await page.mouse.move(p.x + dx, p.y + dy, { steps: 8 });
    if (release) await page.mouse.up();
    await settle();
  };
  const undo = async () => {
    await page.locator('#curve').focus();
    await page.keyboard.press('Control+z');
    await settle();
  };
  const redo = async () => {
    await page.locator('#curve').focus();
    await page.keyboard.press('Control+y');
    await settle();
  };
  const save = async () => {
    if (await page.locator('#save').isEnabled()) {
      const p = page.waitForResponse(
        r => r.url() === url + 'save' && r.request().method() === 'POST',
      );
      await page.click('#save');
      const r = await p;
      assert.ok(r.ok(), await r.text());
      await page.waitForFunction(() =>
        ['草稿已保存', '原始状态'].includes(document.querySelector('#dirty').textContent),
      );
    }
    return page.evaluate(async () => await (await fetch('draft')).json());
  };
  const check = async (name, fn) => {
    await fn();
    report.checks[name] = true;
    console.log('ok', name);
  };
  const choose = async token => {
    await page.locator('#filter').fill(token.split('/')[0]);
    await page.locator('#boneTree button[data-channel="' + token + '"]').click();
    await page.locator('#filter').fill('');
    await settle();
  };
  const currentToken = fixture.token,
    baseValue = fixture.clip.channels[currentToken].values[0],
    rate = fixture.clip.sampleRate;
  await check('seed-via-ui', async () => {
    for (const [f, delta] of [
      [30, 10],
      [60, -4],
      [90, 12],
      [120, 3],
    ]) {
      await clock(f / rate);
      await button('在播放位置加关键帧');
      await input('关键帧值', baseValue + delta);
    }
    assert.equal((await state()).keys.length, 6);
  });
  await check('marquee-two-points', async () => {
    const s = await state(),
      b = await page.locator('#curve').boundingBox();
    const x = (s.points[0].x + s.points[1].x) / 2,
      X = (s.points[2].x + s.points[3].x) / 2;
    const oldTime = await page.locator('#timecode').textContent();
    await page.mouse.move(b.x + x, b.y + s.top);
    await page.mouse.down();
    await page.mouse.move(b.x + X, b.y + s.bottom, { steps: 8 });
    await page.screenshot({ path: path.join(out, 'marquee.png') });
    await page.mouse.up();
    await settle();
    same((await state()).selected, [1, 2]);
    same(await page.locator('#timecode').textContent(), oldTime);
  });
  await check('shift-toggle-noncontiguous', async () => {
    await click(3, true);
    await click(2, true);
    same((await state()).selected, [1, 3]);
  });
  await check('group-value-drag', async () => {
    const s = await state();
    await drag(1, 0, -8);
    const next = await state();
    const delta = next.keys[1][1] - s.keys[1][1];
    assert.ok(delta > 0);
    next.keys.forEach(([t, v], i) => {
      same(t, s.keys[i][0]);
      near(v, s.keys[i][1] + ([1, 3].includes(i) ? delta : 0));
    });
    report.evidence.valueDrag = { before: s.keys, after: next.keys };
  });
  await check('group-time-drag', async () => {
    const s = await state();
    await drag(1, (3 * s.pw) / (rate * s.span), 0);
    const next = await state();
    next.keys.forEach(([t, v], i) => {
      near(t, s.keys[i][0] + ([1, 3].includes(i) ? 3 / rate : 0));
      same(v, s.keys[i][1]);
    });
    same(next.selected, [1, 3]);
    report.drafts.drag = await save();
  });
  await check('group-time-clamp-and-one-step-undo', async () => {
    const s = await state();
    await drag(1, 10000, 0);
    const next = await state();
    near(next.keys[1][0], 59 / rate);
    near(next.keys[3][0], 119 / rate);
    await undo();
    same((await state()).keys, s.keys);
    await redo();
    same((await state()).keys, next.keys);
    await undo();
  });
  await pick([1, 3]);
  await check('numeric-offset-and-atomic-history', async () => {
    await details();
    const old = (await state()).keys;
    await input('选中点数值偏移', 2.5);
    await button('应用选点偏移');
    const next = (await state()).keys;
    next.forEach((k, i) => near(k[1], old[i][1] + ([1, 3].includes(i) ? 2.5 : 0)));
    await undo();
    same((await state()).keys, old);
    await redo();
    same((await state()).keys, next);
  });
  await pick([1, 3]);
  await check('scale-around-pivot', async () => {
    await details();
    const old = (await state()).keys;
    await input('数值缩放中心', baseValue);
    await input('选中点数值倍率', -0.5);
    await button('应用数值缩放');
    (await state()).keys.forEach((k, i) =>
      near(k[1], [1, 3].includes(i) ? baseValue + (old[i][1] - baseValue) * -0.5 : old[i][1]),
    );
  });
  await pick([1, 2, 3]);
  await check('simultaneous-weighted-smoothing', async () => {
    const old = (await state()).keys;
    await button('平滑选中点');
    (await state()).keys.forEach((k, i) => {
      let val = old[i][1];
      if ([1, 2, 3].includes(i)) {
        const [a, av] = old[i - 1],
          [b, bv] = old[i + 1];
        val = (val + av + ((bv - av) * (old[i][0] - a)) / (b - a)) / 2;
      }
      near(k[1], val);
    });
    report.drafts.values = await save();
  });
  await check('original-comparison-toggle', async () => {
    assert.equal((await state()).original, true);
    await button('隐藏原曲线对照');
    assert.equal((await state()).original, false);
    await button('显示原曲线对照');
    assert.equal((await state()).original, true);
  });
  await pick([1, 3]);
  await check('copy-paste-inserts-at-playhead', async () => {
    const old = (await state()).keys;
    await page.locator('#curve').focus();
    await page.keyboard.press('Control+c');
    await clock(15 / rate);
    await page.locator('#curve').focus();
    await page.keyboard.press('Control+v');
    const next = await state();
    assert.equal(next.keys.length, 8);
    same(next.selected, [1, 4]);
    near(next.keys[1][0], 15 / rate);
    near(next.keys[4][0], 75 / rate);
    same(next.keys[1][1], old[1][1]);
    same(next.keys[4][1], old[3][1]);
    old.forEach(k =>
      same(
        next.keys.find(n => n[0] === k[0]),
        k,
      ),
    );
    report.drafts.paste = await save();
    await page.screenshot({ path: path.join(out, 'batch-edited.png') });
  });
  await check('paste-overwrites-coincident-values', async () => {
    const old = (await state()).keys;
    await clock(30 / rate);
    await page.locator('#curve').focus();
    await page.keyboard.press('Control+v');
    const next = (await state()).keys;
    assert.equal(next.length, 10); // existing moved keys are on frames 33/93, pasted ones on 30/90
    await undo();
    same((await state()).keys, old);
    await page.selectOption('[data-field="关键帧"]', '2');
    await input('关键帧值', old[2][1] + 7);
    const modified = (await state()).keys;
    await clock(33 / rate);
    await page.locator('#curve').focus();
    await page.keyboard.press('Control+v');
    same((await state()).keys, old);
    await undo();
    same((await state()).keys, modified);
    await undo();
    same((await state()).keys, old);
  });
  await check('reject-paste-outside-end-without-history', async () => {
    const old = (await state()).keys;
    await clock(fixture.clip.duration);
    await page.locator('#curve').focus();
    await page.keyboard.press('Control+v');
    same((await state()).keys, old);
    assert.match(await page.locator('#status').textContent(), /超出/);
  });
  await pick([1, 3]);
  await check('escape-cancels-preview', async () => {
    const old = (await state()).keys;
    await drag(1, 0, -12, false);
    assert.notDeepEqual((await state()).keys, old);
    await page.keyboard.press('Escape');
    await page.mouse.up();
    await settle();
    same((await state()).keys, old);
  });
  await check('pointercancel-discards-preview', async () => {
    const old = (await state()).keys;
    await page.$eval('#curve', el => {
      el.addEventListener('pointerdown', e => (el.dataset.testPointer = e.pointerId), {
        once: true,
      });
    });
    await drag(1, 0, -12, false);
    await page.$eval('#curve', el =>
      el.dispatchEvent(
        new PointerEvent('pointercancel', {
          pointerId: Number(el.dataset.testPointer),
          bubbles: true,
        }),
      ),
    );
    await page.mouse.up();
    await settle();
    same((await state()).keys, old);
  });
  await check('switch-channel-cancels-preview-and-clears-selection', async () => {
    const old = (await state()).keys;
    await drag(1, 0, -12, false);
    await choose(fixture.dense);
    await page.mouse.up();
    same((await state()).selected.length, 1);
    await choose(currentToken);
    same((await state()).keys, old);
    same((await state()).selected.length, 1);
  });
  await pick([1, 3]);
  await check('restore-selected-values-preserves-times-and-neighbours', async () => {
    const old = (await state()).keys;
    await button('恢复选中点数值');
    const next = (await state()).keys;
    next.forEach((k, i) => {
      same(k[0], old[i][0]);
      near(k[1], [1, 3].includes(i) ? baseValue : old[i][1]);
    });
    await undo();
    same((await state()).keys, old);
  });
  await check('selected-endpoints-block-time-and-batch-delete-preserves-them', async () => {
    await page.locator('#curve').focus();
    await page.keyboard.press('Control+a');
    const old = (await state()).keys;
    await details();
    await input('选中点时间偏移 / 帧', 2);
    await button('应用时间偏移');
    same((await state()).keys, old);
    assert.match(await page.locator('#status').textContent(), /首尾/);
    await page.locator('#curve').focus();
    await page.keyboard.press('Delete');
    same((await state()).keys, [old[0], old.at(-1)]);
    await undo();
    same((await state()).keys, old);
  });
  await check('numeric-time-offset-moves-selected-group', async () => {
    await pick([1, 4]);
    await details();
    const old = (await state()).keys;
    await input('选中点时间偏移 / 帧', -2);
    await button('应用时间偏移');
    (await state()).keys.forEach((k, i) =>
      near(k[0], old[i][0] + ([1, 4].includes(i) ? -2 / rate : 0)),
    );
    await undo();
    same((await state()).keys, old);
  });
  await check('restore-channel-removes-added-and-moved-points', async () => {
    await details();
    await button('恢复本通道原始曲线');
    same((await save()).keys, {});
    same(
      (await state()).keys,
      fixture.clip.channels[currentToken].times.map((t, i) => [
        t,
        fixture.clip.channels[currentToken].values[i],
      ]),
    );
  });
  await check('no-op-is-not-an-undo-step', async () => {
    await details();
    await input('选中点数值偏移', 0);
    await button('应用选点偏移');
    await input('选中点数值倍率', 1);
    await button('应用数值缩放');
    await undo();
    assert.ok((await state()).keys.length > 2);
    await redo();
    same((await state()).keys.length, 2);
  });
  await check('clipboard-limited-to-current-channel', async () => {
    await choose(fixture.dense);
    await details();
    assert.equal(
      await page.getByRole('button', { name: '粘贴到播放位置', exact: true }).isEnabled(),
      false,
    );
  });
  await check('dense-multiselect-values-use-existing-key-format', async () => {
    const old = (await state()).keys;
    assert.ok(old.length > 5);
    await pick([1, 3]);
    await details();
    await input('选中点数值偏移', 1.25);
    await button('应用选点偏移');
    (await state()).keys.forEach((k, i) => near(k[1], old[i][1] + ([1, 3].includes(i) ? 1.25 : 0)));
    report.drafts.dense = await save();
    assert.equal(Array.isArray(report.drafts.dense.keys.wait[fixture.dense]), false);
    await button('恢复本通道原始曲线');
    await save();
  });
  await check('whole-channel-offset-and-restrictions', async () => {
    await choose(fixture.whole);
    await details();
    const old = (await state()).keys;
    await input('选中点数值偏移', 1.25);
    await button('应用整条偏移');
    (await state()).keys.forEach((k, i) => near(k[1], old[i][1] + 1.25));
    same(await page.locator('[data-field="选中点数值倍率"]').count(), 0);
    same(await page.getByRole('button', { name: '粘贴到播放位置', exact: true }).count(), 0);
    report.drafts.whole = await save();
    await button('恢复本通道原始曲线');
    same((await save()).keys, {});
  });
  await check('translate-x-batch-keeps-other-axis', async () => {
    await choose(fixture.translate);
    for (const [f, delta] of [
      [30, 1],
      [60, -2],
    ]) {
      await clock(f / rate);
      await button('在播放位置加关键帧');
      await input('关键帧值', fixture.clip.channels[fixture.translate].values[0] + delta);
    }
    await pick([1, 2]);
    await details();
    const old = (await state()).keys;
    await input('选中点数值偏移', 1.25);
    await button('应用选点偏移');
    (await state()).keys.forEach((k, i) => near(k[1], old[i][1] + ([1, 2].includes(i) ? 1.25 : 0)));
    report.drafts.translate = await save();
    await button('恢复本通道原始曲线');
    await save();
  });
  await check('scale-channel-factor-and-restore', async () => {
    await choose(fixture.scale);
    await page.locator('#curve').focus();
    await page.keyboard.press('Control+a');
    await details();
    const old = (await state()).keys;
    await input('选中点数值倍率', 1.05);
    await input('数值缩放中心', 0);
    await button('应用数值缩放');
    (await state()).keys.forEach((k, i) => near(k[1], old[i][1] * 1.05));
    report.drafts.scale = await save();
    await button('恢复本通道原始曲线');
    same((await save()).keys, {});
  });
  await check('input-shortcuts-do-not-select-curve', async () => {
    const old = (await state()).selected;
    const inp = page.locator('[data-field="关键帧值"]');
    await inp.focus();
    await page.keyboard.press('Control+a');
    same((await state()).selected, old);
  });
  await check('cancelled-marquee-restores-selection', async () => {
    const old = await state(),
      b = await page.locator('#curve').boundingBox();
    await page.mouse.move(b.x + old.left + 20, b.y + old.top);
    await page.mouse.down();
    await page.mouse.move(b.x + old.right - 20, b.y + old.bottom, { steps: 4 });
    await page.keyboard.press('Escape');
    await page.mouse.up();
    same((await state()).selected, old.selected);
    same((await state()).keys, old.keys);
  });
  await check('no-browser-errors', async () => same(report.errors, []));
  report.ok = true;
})()
  .catch(async e => {
    report.failure = e.stack;
    report.ok = false;
    console.error(e);
    if (page) await page.screenshot({ path: path.join(out, 'failure.png') }).catch(() => {});
    process.exitCode = 1;
  })
  .finally(async () => {
    fs.writeFileSync(path.join(out, 'browser.json'), JSON.stringify(report, null, 2));
    if (browser) await browser.close();
  });
