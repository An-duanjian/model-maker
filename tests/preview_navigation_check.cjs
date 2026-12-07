/* Mouse navigation regression against the real editor. No private draft writes. */
const fs = require('fs');
const path = require('path');
const assert = require('assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_CORE);
const out = process.env.OUT_DIR;
const url = process.env.EDITOR_URL;
const report = { checks: {}, pixels: {}, errors: [] };
let browser, page;
const same = (a, b) => assert.deepEqual(a, b);
const near = (a, b) => assert.ok(Math.abs(a - b) < 0.05, a + ' != ' + b);
(async () => {
  browser = await chromium.launch({
    executablePath: process.env.CHROME,
    args: ['--enable-unsafe-swiftshader'],
  });
  report.environment = { node: process.version, chrome: await browser.version() };
  page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
  page.on('pageerror', e => report.errors.push(e.message));
  const settle = () =>
    page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
  const state = (selector = '#view') => page.$eval(selector, e => JSON.parse(e.dataset.viewport));
  const check = async (name, fn) => {
    await fn();
    report.checks[name] = true;
    console.log('ok', name);
  };
  const change = async mode => {
    await page.click('[data-mode="' + mode + '"]');
    await page.waitForFunction(
      mode => JSON.parse(document.querySelector('#view').dataset.viewport || '{}').mode === mode,
      mode,
    );
    await page.waitForLoadState('networkidle');
    await page.waitForFunction(() => document.querySelector('#tools').childElementCount > 0);
    await settle();
  };
  const fit = async () => {
    await page.click('#fit');
    await settle();
  };
  const clean = async () => {
    assert.equal(await page.locator('#save').isEnabled(), false, 'navigation dirtied draft');
    assert.equal(await page.locator('#undo').isEnabled(), false, 'navigation added undo');
    assert.equal(await page.locator('#redo').isEnabled(), false, 'navigation added redo');
  };
  const center = async sel => {
    const b = await page.locator(sel).boundingBox();
    return { x: Math.floor(b.x + b.width * 0.5), y: Math.floor(b.y + b.height * 0.5) };
  };
  const drag = async (
    sel,
    button = 'right',
    modifier = null,
    dx = 37,
    dy = 23,
    release = true,
    start = null,
  ) => {
    const p = start || (await center(sel));
    await page.mouse.move(p.x, p.y);
    await page.locator(sel).focus();
    if (modifier) await page.keyboard.down(modifier);
    await page.mouse.down({ button });
    await page.mouse.move(p.x + dx, p.y + dy, { steps: 6 });
    if (release) await page.mouse.up({ button });
    if (modifier) await page.keyboard.up(modifier);
    await settle();
  };
  const shifted = (before, after, dx = 37, dy = 23) => {
    near(after.camera.x, before.camera.x + dx);
    near(after.camera.y, before.camera.y + dy);
    near(after.camera.s, before.camera.s);
    same(after.panning, false);
  };
  const imageData = async sel => {
    const png = await page.locator(sel).screenshot({ scale: 'css' });
    return page.evaluate(async base64 => {
      const bytes = Uint8Array.from(atob(base64), c => c.charCodeAt(0));
      const bitmap = await createImageBitmap(new Blob([bytes], { type: 'image/png' }));
      const cv = document.createElement('canvas');
      cv.width = bitmap.width;
      cv.height = bitmap.height;
      const ct = cv.getContext('2d');
      ct.drawImage(bitmap, 0, 0);
      return {
        w: cv.width,
        h: cv.height,
        data: [...ct.getImageData(0, 0, cv.width, cv.height).data],
      };
    }, png.toString('base64'));
  };
  const pixelShift = (before, after, name, dx = 37, dy = 23) => {
    same([before.w, before.h], [after.w, after.h]);
    let count = 0,
      match = 0,
      unmoved = 0;
    const { w, h } = before,
      a = before.data,
      b = after.data;
    for (let y = 10; y < h - dy - 35; y++)
      for (let x = 10; x < w - dx - 10; x++) {
        const k = (y * w + x) * 4;
        // Ignore the fixed dark grid, stamp and focus outline; test visible art/handles.
        if (Math.max(a[k], a[k + 1], a[k + 2]) < 105) continue;
        const q = ((y + dy) * w + x + dx) * 4;
        count++;
        if (Math.max(...[0, 1, 2].map(j => Math.abs(a[k + j] - b[q + j]))) < 25) match++;
        if (Math.max(...[0, 1, 2].map(j => Math.abs(a[k + j] - b[k + j]))) < 25) unmoved++;
      }
    report.pixels[name] = { count, movedMatch: match / count, unchangedMatch: unmoved / count };
    assert.ok(count > 100, 'no visible pixel sample: ' + name);
    assert.ok(
      match / count > 0.85,
      'render did not follow drag: ' + JSON.stringify(report.pixels[name]),
    );
    assert.ok(match > unmoved, 'render stayed in place: ' + name);
  };
  await page.goto(url + '?perf=1#parts');
  await page.waitForFunction(
    () => JSON.parse(document.querySelector('#view').dataset.viewport || '{}').camera,
  );
  await page.waitForLoadState('networkidle');
  const original = await page.evaluate(async () => (await fetch('draft')).json());
  report.sourceDraft = original;
  const info = await page.evaluate(async () => (await fetch('info')).json());
  const writableTexture = Object.keys(info.textures).find(k => !info.lockedTextures.includes(k));
  assert.ok(writableTexture);
  for (const mode of ['parts', 'tex', 'mesh', 'bone', 'cam']) {
    await change(mode);
    if (mode === 'tex') {
      await page.selectOption('#assets', writableTexture);
      await page.waitForLoadState('networkidle');
      await settle();
    }
    await fit();
    await check(mode + '-right-drag-render-and-draft', async () => {
      await page.mouse.move(1, 1);
      const before = await state(),
        pixels = await imageData('#view');
      await drag('#view');
      await page.mouse.move(1, 1);
      await settle();
      shifted(before, await state());
      pixelShift(pixels, await imageData('#view'), mode);
      await clean();
    });
    await check(
      mode + (mode === 'bone' ? '-rejects-inherited-hand-tool' : '-hand-tool-left-drag'),
      async () => {
        if (mode === 'bone') {
          await change('parts');
          await page.click('#panView');
          await settle();
          same((await state()).panTool, true);
          await change('bone');
          same(await page.locator('#panView').isVisible(), false);
          same(await page.locator('#panView').isDisabled(), true);
          await page.evaluate(() =>
            document.querySelector('#panView').dispatchEvent(new MouseEvent('click')),
          );
          same((await state()).panTool, false);
          await clean();
          return;
        }
        await page.click('#panView');
        same(await page.locator('#panView').getAttribute('aria-pressed'), 'true');
        const before = await state();
        await drag('#view', 'left');
        shifted(before, await state());
        await clean();
        await page.click('#panView');
        same(await page.locator('#panView').getAttribute('aria-pressed'), 'false');
      },
    );
    await check(
      mode + (mode === 'bone' ? '-middle-and-wheel' : '-space-alt-middle-and-wheel'),
      async () => {
        const gestures =
          mode === 'bone'
            ? [['middle', null]]
            : [
                ['left', 'Space'],
                ['left', 'Alt'],
                ['middle', null],
              ];
        for (const [button, mod] of gestures) {
          const before = await state();
          await drag('#view', button, mod, -20, -12);
          shifted(before, await state(), -20, -12);
        }
        const p = await center('#view'),
          b = await page.locator('#view').boundingBox(),
          before = await state();
        await page.mouse.move(p.x, p.y);
        await page.mouse.wheel(0, -120);
        await settle();
        const after = await state(),
          x = p.x - b.x,
          y = p.y - b.y;
        assert.ok(after.camera.s > before.camera.s);
        near((x - after.camera.x) / after.camera.s, (x - before.camera.x) / before.camera.s);
        near((y - after.camera.y) / after.camera.s, (y - before.camera.y) / before.camera.s);
        await clean();
        await fit();
      },
    );
  }
  const boneToken = 'b0059_joint_dressA_L_a/rotate/value';
  const chooseBone = async () => {
    await change('bone');
    await page.locator('#filter').fill(boneToken.split('/')[0]);
    await page.locator('#boneTree button[data-channel="' + boneToken + '"]').click();
    await page.locator('#filter').fill('');
    if ((await page.locator('#poseMode').getAttribute('aria-pressed')) !== 'true')
      await page.click('#poseMode');
    await fit();
    // Fix the viewing transform through a zero-distance right-button gesture.
    await drag('#view', 'right', null, 0, 0);
  };
  const bonePoint = async (ring = false) => {
    const h = await page.$eval('#view', e => JSON.parse(e.dataset.poseHandle));
    const b = await page.locator('#view').boundingBox();
    assert.ok(h.bone === boneToken.split('/')[0]);
    return { x: b.x + h.x + (ring ? h.radius : 0), y: b.y + h.y };
  };
  await check('bone-modified-left-never-pans-or-edits', async () => {
    await chooseBone();
    const before = await state(),
      selected = await page.locator('#assets').inputValue();
    for (const ring of [false, true])
      for (const modifier of ['Space', 'Alt']) {
        await drag('#view', 'left', modifier, 18, 12, true, await bonePoint(ring));
        same((await state()).camera, before.camera);
        same((await state()).panning, false);
        same(await page.locator('#assets').inputValue(), selected);
        await clean();
      }
  });
  await check('bone-right-middle-over-handle-never-edits-animation', async () => {
    for (const button of ['right', 'middle']) {
      const before = await state();
      await drag('#view', button, null, 18, 12, true, await bonePoint());
      shifted(before, await state(), 18, 12);
      await clean();
    }
  });
  await check('bone-space-held-across-mode-switch-is-blocked', async () => {
    await change('parts');
    await page.locator('#view').focus();
    await page.keyboard.down('Space');
    await chooseBone();
    const before = await state();
    await drag('#view', 'left', null, 18, 12, true, await bonePoint());
    same((await state()).camera, before.camera);
    await clean();
    await page.keyboard.up('Space');
  });
  await check('bone-pan-button-release-cannot-continue-as-left-drag', async () => {
    await chooseBone();
    for (const button of ['right', 'middle']) {
      const before = await state();
      await drag('#view', button, null, 18, 12, false, await bonePoint());
      await page.mouse.down({ button: 'left' });
      await page.mouse.up({ button });
      const p = await bonePoint();
      await page.mouse.move(p.x + 18, p.y + 12, { steps: 3 });
      await page.mouse.up({ button: 'left' });
      await settle();
      shifted(before, await state(), 18, 12);
      await clean();
    }
  });
  await check('bone-left-release-cannot-continue-editing-with-right-button', async () => {
    await chooseBone();
    const before = await state(),
      p = await bonePoint();
    await drag('#view', 'left', null, 9, 6, false, p);
    const moved = await page.$eval('#view', e => JSON.parse(e.dataset.poseHandle));
    await page.mouse.down({ button: 'right' });
    await page.mouse.up({ button: 'left' });
    await page.mouse.move(p.x + 27, p.y + 18, { steps: 3 });
    await page.mouse.up({ button: 'right' });
    await settle();
    const after = await page.$eval('#view', e => JSON.parse(e.dataset.poseHandle));
    near(moved.x, after.x);
    near(moved.y, after.y);
    same((await state()).camera, before.camera);
    same(await page.locator('#undo').isEnabled(), true);
    await page.click('#undo');
    same(await page.locator('#undo').isEnabled(), false);
    same(await page.locator('#save').isEnabled(), false);
    await page.reload();
    await page.waitForLoadState('networkidle');
    await page.waitForFunction(() => document.querySelector('#tools').childElementCount > 0);
    await clean();
  });
  await check('bone-left-move-keeps-coordinates-separate-from-pan', async () => {
    await chooseBone();
    const before = await state(),
      p = await bonePoint();
    await page.mouse.move(p.x, p.y);
    await page.mouse.down();
    await page.mouse.move(p.x + 9, p.y + 6, { steps: 3 });
    // Modifier changes during an existing left edit cannot turn it into navigation.
    await page.keyboard.down('Space');
    await page.mouse.move(p.x + 18, p.y + 12, { steps: 3 });
    await page.mouse.up();
    await page.keyboard.up('Space');
    await settle();
    same((await state()).camera, before.camera);
    same((await state()).panning, false);
    same(await page.locator('#save').isEnabled(), true);
    const saved = page.waitForResponse(
      r => r.url() === url + 'save' && r.request().method() === 'POST',
    );
    await page.click('#save');
    assert.ok((await saved).ok());
    await settle();
    const edited = await page.evaluate(async () => (await fetch('draft')).json());
    same(Object.keys(edited.keys), ['wait']);
    assert.ok(Object.keys(edited.keys.wait).length > 0);
    assert.ok(
      Object.keys(edited.keys.wait).every(k =>
        k.startsWith(boneToken.split('/')[0] + '/translate/'),
      ),
    );
    same({ ...edited, keys: {} }, original);
    await page.click('#undo');
    same(await page.locator('#undo').isEnabled(), false, 'one left drag must be one undo');
    const restored = page.waitForResponse(
      r => r.url() === url + 'save' && r.request().method() === 'POST',
    );
    await page.click('#save');
    assert.ok((await restored).ok());
    same(await page.evaluate(async () => (await fetch('draft')).json()), original);
    await page.screenshot({ path: path.join(out, 'bone-isolated-desktop.png') });
    await page.setViewportSize({ width: 390, height: 844 });
    await settle();
    same(await page.locator('#panView').isVisible(), false);
    same(await page.locator('#poseMode').isVisible(), true);
    await page.screenshot({ path: path.join(out, 'bone-isolated-mobile.png'), fullPage: true });
    await page.setViewportSize({ width: 1440, height: 900 });
    await settle();
    await page.reload();
    await page.waitForLoadState('networkidle');
    await page.waitForFunction(() => document.querySelector('#tools').childElementCount > 0);
    await clean();
  });
  for (const mode of ['cam', 'np', 'shot']) {
    await change(mode);
    if (mode !== 'cam') {
      await page.$eval('#time', e => {
        e.value = '3.3';
        e.dispatchEvent(new Event('input', { bubbles: true }));
      });
      await page.waitForLoadState('networkidle');
    }
    await fit();
    await check(mode + '-film-left-drag-render-and-draft', async () => {
      await page.mouse.move(1, 1);
      const before = await state('#film'),
        pixels = await imageData('#film');
      await drag('#film', 'left');
      await page.mouse.move(1, 1);
      await settle();
      shifted(before, await state('#film'));
      pixelShift(pixels, await imageData('#film'), mode + '-film');
      await clean();
    });
    await check(mode + '-film-right-middle-wheel-and-fit', async () => {
      for (const button of ['right', 'middle']) {
        const before = await state('#film');
        await drag('#film', button, null, -20, -12);
        shifted(before, await state('#film'), -20, -12);
      }
      const b = await page.locator('#film').boundingBox(),
        p = { x: Math.floor(b.x + b.width * 0.4), y: Math.floor(b.y + b.height * 0.4) };
      const before = await state('#film');
      await page.mouse.move(p.x, p.y);
      await page.mouse.wheel(0, -120);
      await settle();
      const after = await state('#film'),
        x = p.x - b.x - b.width / 2,
        y = p.y - b.y - b.height / 2;
      assert.ok(after.camera.s > before.camera.s);
      near((x - after.camera.x) / after.camera.s, (x - before.camera.x) / before.camera.s);
      near((y - after.camera.y) / after.camera.s, (y - before.camera.y) / before.camera.s);
      await fit();
      same((await state('#film')).camera, { s: 1, x: 0, y: 0 });
      await clean();
    });
  }
  await change('parts');
  for (const [sel, button] of [
    ['#view', 'right'],
    ['#film', 'left'],
  ]) {
    if (sel === '#film') await change('cam');
    for (const how of ['Escape', 'pointercancel', 'lostpointercapture', 'blur']) {
      await check(sel.slice(1) + '-cancel-' + how, async () => {
        const before = await state(sel);
        await drag(sel, button, null, 37, 23, false);
        same((await state(sel)).panning, true);
        if (how === 'Escape') await page.keyboard.press('Escape');
        else if (how === 'blur') await page.evaluate(() => window.dispatchEvent(new Event('blur')));
        else if (how === 'lostpointercapture')
          await page.$eval(sel, e => e.releasePointerCapture(1));
        else await page.dispatchEvent(sel, 'pointercancel', { pointerId: 1 });
        await page.mouse.up({ button });
        await settle();
        same((await state(sel)).camera, before.camera);
        same((await state(sel)).panning, false);
        await drag(sel, button);
        shifted(before, await state(sel));
        await clean();
      });
    }
    await check(sel.slice(1) + '-capture-release-outside', async () => {
      const b = await page.locator(sel).boundingBox(),
        p = { x: b.x + 5, y: b.y + b.height * 0.5 };
      const before = await state(sel);
      await drag(sel, button, null, -40, 0, true, p);
      shifted(before, await state(sel), -40, 0);
      await drag(sel, button);
      shifted(before, await state(sel), -3, 23);
      await clean();
    });
  }
  await check('switch-mode-releases-active-input', async () => {
    await change('parts');
    await drag('#view', 'right', null, 37, 23, false);
    await page.evaluate(() => document.querySelector('[data-mode="mesh"]').click());
    await page.mouse.up({ button: 'right' });
    await page.waitForLoadState('networkidle');
    await page.waitForFunction(() => {
      const s = JSON.parse(document.querySelector('#view').dataset.viewport || '{}');
      return s.mode === 'mesh' && s.camera;
    });
    await settle();
    const before = await state();
    await drag('#view');
    shifted(before, await state());
    await change('cam');
    await drag('#film', 'left', null, 37, 23, false);
    await page.evaluate(() => document.querySelector('[data-mode="np"]').click());
    await page.mouse.up();
    await page.waitForLoadState('networkidle');
    await page.waitForFunction(() => document.querySelector('#tools').childElementCount > 0);
    await settle();
    same((await state('#film')).camera, { s: 1, x: 0, y: 0 });
    await drag('#film', 'left');
    same((await state('#film')).camera, { s: 1, x: 37, y: 23 });
    await clean();
  });
  await check('space-preserves-filter-and-curve-playback', async () => {
    await change('parts');
    await page.locator('#filter').fill('tail');
    await page.keyboard.press('Space');
    same(await page.locator('#filter').inputValue(), 'tail ');
    await page.locator('#filter').fill('');
    await change('bone');
    await page.locator('#curve').focus();
    await page.keyboard.press('Space');
    same(await page.locator('#play').textContent(), '暂停');
    await page.keyboard.press('Space');
    same(await page.locator('#play').textContent(), '播放');
    await page.click('#sheetMode');
    await page.locator('#sheet').focus();
    await page.keyboard.press('Space');
    same(await page.locator('#play').textContent(), '暂停');
    await page.keyboard.press('Space');
    await clean();
  });
  await check('bone-camera-only-does-not-redraw-timeline', async () => {
    await chooseBone();
    const counters = () =>
      page.evaluate(() => {
        const { curveDraws, sheetDraws, overviewDraws } = window.studioPerf;
        return { curveDraws, sheetDraws, overviewDraws };
      });
    report.timeline = {};
    for (const panel of ['curve', 'sheet']) {
      await page.click('#' + panel + 'Mode');
      await settle();
      const before = await counters(),
        camera = (await state()).camera;
      await drag('#view');
      shifted({ camera }, await state());
      const p = await center('#view');
      await page.mouse.move(p.x, p.y);
      await page.mouse.wheel(0, -120);
      await settle();
      assert.ok((await state()).camera.s > camera.s);
      await fit();
      same(await counters(), before);
      // A real time change must still redraw, even when coalesced with a camera update.
      await page.evaluate(() => {
        const time = document.querySelector('#time'),
          view = document.querySelector('#view');
        time.value = +time.value < +time.max / 2 ? time.max : '0';
        time.dispatchEvent(new Event('input'));
        const b = view.getBoundingClientRect();
        view.dispatchEvent(
          new WheelEvent('wheel', {
            clientX: b.x + 30,
            clientY: b.y + 30,
            deltaY: -120,
            cancelable: true,
          }),
        );
      });
      await settle();
      const after = await counters(),
        key = panel + 'Draws';
      same(after[key] - before[key], 1);
      assert.ok(after.overviewDraws > before.overviewDraws);
      report.timeline[panel] = {
        navigationRedraws: 0,
        timeChangeRedraws: after[key] - before[key],
      };
    }
    await clean();
  });
  await check('unlocked-texture-left-paint-and-one-undo', async () => {
    await change('tex');
    await page.selectOption('#assets', writableTexture);
    await page.waitForLoadState('networkidle');
    await settle();
    await fit();
    await drag('#view', 'left', null, 12, 9);
    same(await page.locator('#save').isEnabled(), true);
    same(await page.locator('#undo').isEnabled(), true);
    await page.click('#undo');
    same(await page.locator('#save').isEnabled(), false);
    same(await page.locator('#undo').isEnabled(), false);
    await page.reload();
    await page.waitForLoadState('networkidle');
    await page.waitForFunction(() => document.querySelector('#tools').childElementCount > 0);
    await clean();
  });
  await check('camera-handle-left-edit-and-one-undo', async () => {
    await change('cam');
    await fit();
    const xyz = await page
      .locator('#tools [data-field="X"],#tools [data-field="Y"],#tools [data-field="Z"]')
      .evaluateAll(es => es.map(e => Number(e.value)));
    same(xyz.length, 3);
    const plane = await page.locator('[data-field="投影平面"]').inputValue(),
      axes = { X: 0, Y: 1, Z: 2 };
    const s = await state(),
      b = await page.locator('#view').boundingBox();
    const p = {
      x: b.x + s.camera.x + s.camera.s * xyz[axes[plane[0]]],
      y: b.y + s.camera.y - s.camera.s * xyz[axes[plane[1]]],
    };
    await drag('#view', 'left', null, 12, -9, true, p);
    assert.equal(await page.locator('#undo').isEnabled(), true);
    assert.equal(await page.locator('#save').isEnabled(), true);
    const response = page.waitForResponse(
      r => r.url() === url + 'save' && r.request().method() === 'POST',
    );
    await page.click('#save');
    assert.ok((await response).ok());
    const edited = await page.evaluate(async () => (await fetch('draft')).json());
    assert.equal(Object.keys(edited.cameras).length, 1);
    same({ ...edited, cameras: {} }, original);
    await page.click('#undo');
    same(await page.locator('#undo').isEnabled(), false);
    // Undo is a real draft change after save; persist the restoration and compare everything.
    const restored = page.waitForResponse(
      r => r.url() === url + 'save' && r.request().method() === 'POST',
    );
    await page.click('#save');
    assert.ok((await restored).ok());
    same(await page.evaluate(async () => (await fetch('draft')).json()), original);
  });
  await change('parts');
  await page.click('#panView');
  await page.screenshot({ path: path.join(out, 'navigation-desktop.png') });
  await page.setViewportSize({ width: 390, height: 844 });
  await settle();
  await page.screenshot({ path: path.join(out, 'navigation-mobile.png'), fullPage: true });
  await check('mobile-pan-button-and-drag', async () => {
    const btn = await page.locator('#panView').boundingBox();
    assert.ok(btn.x >= 0 && btn.x + btn.width <= 390);
    await page.locator('#view').scrollIntoViewIfNeeded();
    await settle();
    const before = await state();
    await drag('#view', 'left', null, 12, 9);
    shifted(before, await state(), 12, 9);
  });
  assert.equal(report.errors.length, 0, report.errors.join('\n'));
  report.ok = true;
})()
  .catch(e => {
    report.failure = e.stack;
    console.error(e);
    process.exitCode = 1;
  })
  .finally(async () => {
    if (page && !report.ok)
      await page
        .screenshot({ path: path.join(out, 'failure.png'), fullPage: true })
        .catch(() => {});
    if (browser) await browser.close();
    fs.writeFileSync(path.join(out, 'browser.json'), JSON.stringify(report, null, 2));
  });
