/* All writes use visible controls; datasets are read-only preview evidence. */
const fs = require('fs'),
  path = require('path'),
  assert = require('assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_CORE);
const out = process.env.OUT_DIR,
  url = process.env.EDITOR_URL,
  fixture = JSON.parse(fs.readFileSync(path.join(out, 'fixture-report.json'), 'utf8'));
const report = { checks: {}, drafts: {}, errors: [], evidence: {} };
const same = (a, b) => assert.deepEqual(a, b),
  near = (a, b, e = 4e-5) => assert.ok(Math.abs(a - b) < e, a + ' != ' + b);
let browser, page;
(async () => {
  browser = await chromium.launch({
    executablePath: process.env.CHROME,
    args: ['--enable-unsafe-swiftshader', '--force-device-scale-factor=1'],
  });
  page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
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
  const button = async name => {
    await page.getByRole('button', { name, exact: true }).click();
    await settle();
  };
  const input = async (name, value) => {
    const q = page.locator('[data-field="' + name + '"]');
    await q.fill(String(value));
    await q.press('Tab');
    await settle();
  };
  const choose = async tok => {
    await page.locator('#filter').fill(tok.split('/')[0]);
    await page.locator('#boneTree button[data-channel="' + tok + '"]').click();
    await page.locator('#filter').fill('');
    await settle();
  };
  const state = () => page.$eval('#curve', el => JSON.parse(el.dataset.keyState));
  const undo = async () => {
    await page.click('#undo');
    await settle();
  };
  const redo = async () => {
    await page.click('#redo');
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
  const open = async () => {
    await button('复制／镜像到其他骨骼或动作');
    await page.waitForFunction(() => !document.querySelector('#transferPreview').disabled);
  };
  const targets = async (name, mode = 'copy', bone) => {
    if ((await page.inputValue('#transferMode')) !== mode)
      await page.selectOption('#transferMode', mode);
    if ((await page.inputValue('#transferClip')) !== name)
      await page.selectOption('#transferClip', name);
    await page.waitForFunction(() => !document.querySelector('#transferPreview').disabled);
    if (bone) await page.selectOption('#transferBone', bone);
  };
  const preview = async () => {
    await button('生成预览');
    const json = await page.getAttribute('#transferDialog', 'data-preview');
    return json ? JSON.parse(json) : null;
  };
  const close = () => button('取消');
  const check = async (name, fn) => {
    await fn();
    report.checks[name] = true;
    console.log('ok', name);
  };
  const left = fixture.token.split('/')[0],
    right = fixture.mirror.split('/')[0];
  await check('source-seed-through-visible-key-field', async () => {
    const old = (await state()).keys;
    await input('关键帧值', old[0][1] + 20);
    report.evidence.seed = await save();
    assert.equal(Object.keys(report.evidence.seed.keys.wait).length, 1);
  });
  const seeded = report.evidence.seed;
  await check('same-source-and-target-rejected', async () => {
    await open();
    same(await preview(), null);
    assert.match(await page.textContent('#transferStatus'), /同一通道/);
    assert.ok(await page.isDisabled('#transferApply'));
    await close();
    same(await save(), seeded);
  });
  await check('cancel-preview-does-not-change-draft', async () => {
    await open();
    await targets('wait', 'copy', right);
    const p = await preview();
    assert.equal(p.lists.length, 1);
    await close();
    same(await save(), seeded);
  });
  await check('local-copy-preview-and-apply', async () => {
    await open();
    await targets('wait', 'copy', right);
    const p = await preview();
    assert.equal(p.lists[0][0], fixture.mirror);
    const source = (await state()).keys;
    for (const [t, v] of p.lists[0][1]) {
      let i = 0;
      while (i + 1 < source.length && source[i + 1][0] <= t) i++;
      const a = source[i],
        b = source[i + 1];
      near(v, b ? a[1] + ((b[1] - a[1]) * (t - a[0])) / (b[0] - a[0]) : a[1]);
    }
    report.evidence.copy = p;
    await page.screenshot({ path: path.join(out, 'copy-preview.png') });
    await button('应用复制');
    report.drafts.copy = await save();
    same(report.drafts.copy.keys.wait[fixture.token], seeded.keys.wait[fixture.token]);
    assert.ok(report.drafts.copy.keys.wait[fixture.mirror]);
  });
  await check('copy-is-one-undo-step-and-redo', async () => {
    await undo();
    same(await save(), seeded);
    await redo();
    same(await save(), report.drafts.copy);
  });
  await check('identical-copy-is-no-op', async () => {
    await open();
    await targets('wait', 'copy', right);
    const p = await preview();
    same(p.lists, []);
    assert.ok(await page.isDisabled('#transferApply'));
    await close();
    await undo();
    same(await save(), seeded);
  });
  await check('mirror-rotation-preview-and-original-target-baseline', async () => {
    await open();
    await targets('wait', 'mirror');
    same(await page.inputValue('#transferBone'), right);
    const p = await preview();
    assert.ok(p && p.lists.length === 1, await page.textContent('#transferStatus'));
    const s0 = fixture.clip.channels[fixture.token].values[0],
      t0 = fixture.clip.channels[fixture.mirror].values[0];
    // These sibling setup axes share a non-singular parent; direct direction differences
    // are checked for each frame by the independent matrix oracle below.
    report.evidence.mirror = p;
    assert.ok(Math.abs(p.lists[0][1][0][1] - t0) > 1);
    near(p.lists[0][1].at(-1)[1], fixture.clip.channels[fixture.mirror].values.at(-1));
    await page.screenshot({ path: path.join(out, 'mirror-preview.png') });
    await button('应用复制');
    report.drafts.mirror = await save();
  });
  await check('rotation-world-direction-oracle', async () => {
    const pose = fixture.pose,
      idx = Object.fromEntries(pose.bones.map((b, i) => [b.name, i]));
    const sample = (keys, t, f, d) => {
      if (!keys?.length || t < (keys[0].time || 0)) return d;
      let i = 0;
      while (i + 1 < keys.length && (keys[i + 1].time || 0) <= t) i++;
      const a = keys[i],
        b = keys[i + 1],
        v = a[f] ?? d;
      return !b || a.curve === 'stepped'
        ? v
        : v + (((b[f] ?? d) - v) * (t - (a.time || 0))) / ((b.time || 0) - (a.time || 0));
    };
    const worlds = t => {
      const m = [];
      for (const b of pose.bones) {
        const tr = fixture.clip.tracks[b.name] ?? {},
          read = (k, f, d) => sample(tr[k + f] ?? tr[k], t, tr[k + f] ? 'value' : f, d),
          r = (b.rotation || 0) + read('rotate', 'value', 0),
          x = ((r + (b.shearX || 0) + read('shear', 'x', 0)) * Math.PI) / 180,
          y = ((r + 90 + (b.shearY || 0) + read('shear', 'y', 0)) * Math.PI) / 180,
          sx = (b.scaleX ?? 1) * read('scale', 'x', 1),
          sy = (b.scaleY ?? 1) * read('scale', 'y', 1),
          l = [Math.cos(x) * sx, Math.cos(y) * sy, Math.sin(x) * sx, Math.sin(y) * sy],
          p = m[idx[b.parent]];
        m.push(
          p
            ? [
                p[0] * l[0] + p[1] * l[2],
                p[0] * l[1] + p[1] * l[3],
                p[2] * l[0] + p[3] * l[2],
                p[2] * l[1] + p[3] * l[3],
              ]
            : l,
        );
      }
      return m;
    };
    const source = fixture.clip.channels[fixture.token],
      target = fixture.clip.channels[fixture.mirror],
      a = pose.bones[idx[left]],
      b = pose.bones[idx[right]],
      wrap = x => ((((x + 180) % 360) + 360) % 360) - 180;
    const angle = (p, degrees) => {
      const r = (degrees * Math.PI) / 180;
      return (
        (Math.atan2(
          p[2] * Math.cos(r) + p[3] * Math.sin(r),
          p[0] * Math.cos(r) + p[1] * Math.sin(r),
        ) *
          180) /
        Math.PI
      );
    };
    const second = source.times[1];
    for (const [t, v] of report.evidence.mirror.lists[0][1]) {
      const m = worlds(t),
        pa = m[idx[a.parent]] ?? [1, 0, 0, 1],
        pb = m[idx[b.parent]] ?? [1, 0, 0, 1],
        delta = t >= second ? 0 : 20 * (1 - t / second),
        s0 = sample(fixture.clip.tracks[left].rotate, t, 'value', 0),
        t0 = sample(fixture.clip.tracks[right].rotate, t, 'value', 0);
      near(
        wrap(
          angle(pa, (a.rotation || 0) + s0 + delta) -
            angle(pa, (a.rotation || 0) + s0) +
            angle(pb, (b.rotation || 0) + v) -
            angle(pb, (b.rotation || 0) + t0),
        ),
        0,
        1e-5,
      );
    }
  });
  await check('mirror-repeat-is-idempotent', async () => {
    await open();
    await targets('wait', 'mirror');
    const p = await preview();
    same(p.lists, []);
    await close();
    await undo();
    same(await save(), seeded);
  });
  await check('cross-action-proportional-copy', async () => {
    await open();
    await targets('attack_q', 'copy', left);
    const p = await preview();
    assert.ok(p && p.lists.length, await page.textContent('#transferStatus'));
    same(p.targetName, 'attack_q');
    near(p.lists[0][1][0][1], (await state()).keys[0][1]);
    report.evidence.cross = p;
    await button('应用复制');
    report.drafts.cross = await save();
    assert.ok(report.drafts.cross.keys.attack_q);
    same(report.drafts.cross.keys.wait, seeded.keys.wait);
  });
  await check('cross-action-one-step-undo', async () => {
    await undo();
    same(await save(), seeded);
  });
  await check('cross-action-mirror-keeps-source-and-is-atomic', async () => {
    await open();
    await targets('attack_q', 'mirror');
    const p = await preview();
    assert.ok(p && p.lists.length, await page.textContent('#transferStatus'));
    assert.equal(p.targetBone, right);
    report.evidence.crossMirror = p;
    await button('应用复制');
    report.drafts.crossMirror = await save();
    same(report.drafts.crossMirror.keys.wait, seeded.keys.wait);
    await undo();
    same(await save(), seeded);
  });
  await check('seconds-mismatch-is-atomic-rejection', async () => {
    await open();
    await targets('attack_q', 'copy', left);
    await page.selectOption('#transferTiming', 'seconds');
    same(await preview(), null);
    assert.match(await page.textContent('#transferStatus'), /首尾时间一致/);
    await close();
    same(await save(), seeded);
  });
  await check('whole-target-rejects-variable-copy', async () => {
    await open();
    await targets('attack_a', 'copy', fixture.scaleLeft);
    same(await preview(), null);
    assert.match(await page.textContent('#transferStatus'), /不是常数/);
    await close();
    same(await save(), seeded);
  });
  await check('control-change-invalidates-preview', async () => {
    await open();
    await targets('wait', 'copy', right);
    assert.ok(await preview());
    assert.ok(await page.isEnabled('#transferApply'));
    await page.selectOption('#transferTiming', 'seconds');
    assert.ok(await page.isDisabled('#transferApply'));
    same(await page.getAttribute('#transferDialog', 'data-preview'), null);
    await close();
  });
  await check('late-action-load-cannot-replace-newer-target', async () => {
    await page.route('**/clip?id=attack_a02', async route => {
      await new Promise(r => setTimeout(r, 350));
      await route.continue();
    });
    await open();
    await page.selectOption('#transferClip', 'attack_a02');
    await page.selectOption('#transferClip', 'wait');
    await page.waitForFunction(() => !document.querySelector('#transferPreview').disabled);
    await page.waitForTimeout(600);
    same(await page.inputValue('#transferClip'), 'wait');
    await page.selectOption('#transferBone', right);
    const p = await preview();
    same(p.targetName, 'wait');
    await close();
    await page.unroute('**/clip?id=attack_a02');
  });
  await check('missing-side-pair-does-not-guess', async () => {
    await choose(fixture.missing);
    await open();
    await page.selectOption('#transferMode', 'mirror');
    await page.waitForFunction(() =>
      document.querySelector('#transferStatus').textContent.includes('没有唯一'),
    );
    assert.ok(await page.isDisabled('#transferPreview'));
    same(await page.locator('#transferBone option').count(), 0);
    await close();
    same(await save(), seeded);
  });
  await check('singular-real-pair-is-atomic-rejection', async () => {
    await choose(fixture.singular);
    await input('关键帧值', fixture.clip.channels[fixture.singular].values[0] + 3);
    const before = await save();
    await open();
    await targets('wait', 'mirror');
    same(await preview(), null);
    assert.match(await page.textContent('#transferStatus'), /奇异/);
    await close();
    same(await save(), before);
    await undo();
    same(await save(), seeded);
  });
  await check('mirror-translation-links-both-axes', async () => {
    const tx = fixture.translateLeft + '/translate/x',
      ty = fixture.translateLeft + '/translate/y';
    await choose(tx);
    await input('关键帧值', fixture.clip.channels[tx].values[0] + 2);
    await choose(ty);
    await input('关键帧值', fixture.clip.channels[ty].values[0] + 1);
    report.evidence.translateSource = await save();
    await open();
    await targets('wait', 'mirror');
    const p = await preview();
    assert.ok(p, await page.textContent('#transferStatus'));
    same(
      p.lists.map(k => k[0]),
      [fixture.translateRight + '/translate/x', fixture.translateRight + '/translate/y'],
    );
    report.evidence.translation = p;
    await button('应用复制');
    report.drafts.translation = await save();
  });
  await check('xy-mirror-one-step-undo', async () => {
    await undo();
    same(await save(), report.evidence.translateSource);
  });
  await check('target-existing-edits-restored-by-undo', async () => {
    await choose(fixture.translateRight + '/translate/x');
    await input('关键帧值', 50);
    const before = await save();
    await choose(fixture.translateLeft + '/translate/x');
    await open();
    await targets('wait', 'mirror');
    const p = await preview();
    assert.ok(p);
    assert.ok(Math.abs(p.lists[0][1][0][1] - 50) > 1);
    await button('应用复制');
    await undo();
    same(await save(), before);
    await undo();
    same(await save(), report.evidence.translateSource);
  });
  await check('uniform-scale-mirrors-to-constant-target', async () => {
    const sl = fixture.scaleLeft;
    for (const axis of ['x', 'y']) {
      await choose(sl + '/scale/' + axis);
      await input('关键帧值', 1.1);
    }
    report.evidence.scaleSource = await save();
    await open();
    await targets('wait', 'mirror');
    const p = await preview();
    assert.ok(p, await page.textContent('#transferStatus'));
    same(p.lists.length, 2);
    p.lists.forEach(([, k]) => k.forEach(([, v]) => near(v, 1.1)));
    await button('应用复制');
    report.drafts.scale = await save();
    await undo();
    same(await save(), report.evidence.scaleSource);
  });
  await check('constant-channel-cross-action-copy', async () => {
    await open();
    await targets('attack_a', 'copy', fixture.scaleLeft);
    const p = await preview();
    assert.ok(p, await page.textContent('#transferStatus'));
    same(p.lists[0][1].length, 2);
    await button('应用复制');
    report.drafts.constant = await save();
    await undo();
    same(await save(), report.evidence.scaleSource);
  });
  await check('modal-shortcuts-cannot-undo-background', async () => {
    await open();
    await page.focus('#transferPreview');
    await page.keyboard.press('Control+z');
    await page.keyboard.press('Escape');
    await settle();
    same(await save(), report.evidence.scaleSource);
  });
  await check('narrow-screen-preview-remains-usable', async () => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.click('#foldTools');
    await open();
    await targets('wait', 'mirror');
    assert.ok(await preview());
    await page.locator('#transferApply').scrollIntoViewIfNeeded();
    const box = await page.locator('#transferDialog').boundingBox();
    assert.ok(box.x >= 0 && box.x + box.width <= 391);
    await page.screenshot({ path: path.join(out, 'mirror-mobile.png') });
    await close();
    await page.setViewportSize({ width: 1440, height: 1000 });
  });
  await check('save-and-reload-keeps-cross-action-draft', async () => {
    await choose(fixture.token);
    await open();
    await targets('attack_q', 'copy', left);
    assert.ok(await preview());
    await button('应用复制');
    const expected = await save();
    await page.reload();
    await page.waitForSelector('[data-field="关键帧"]');
    same(await save(), expected);
    report.drafts.reload = expected;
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
