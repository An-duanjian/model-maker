// Dense real-model mesh regression: full wire geometry, bounded frames and native edits.
const fs = require('fs'),
  path = require('path'),
  assert = require('assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_CORE);
const home = process.env.EDITOR_URL,
  out = process.env.OUT_DIR;
const report = { checks: {}, errors: [], timings: {} };
let browser, page;
(async () => {
  browser = await chromium.launch({
    executablePath: process.env.CHROME,
    args: ['--enable-unsafe-swiftshader'],
  });
  report.chrome = await browser.version();
  for (const software of [false, true]) {
    const label = software ? 'canvas' : 'webgl';
    const context = await browser.newContext({
      viewport: { width: 1440, height: 1000 },
      deviceScaleFactor: 2,
    });
    page = await context.newPage();
    page.on('pageerror', e => report.errors.push(e.message));
    await page.addInitScript(
      ({ software }) => {
        const get = HTMLCanvasElement.prototype.getContext;
        HTMLCanvasElement.prototype.getContext = function (type, ...args) {
          return software && this.id === 'gl' && type.startsWith('webgl')
            ? null
            : get.call(this, type, ...args);
        };
        window.meshPerf = { frames: [], wires: [] };
        const raf = requestAnimationFrame;
        window.requestAnimationFrame = fn =>
          raf.call(window, time => {
            const start = performance.now();
            try {
              return fn(time);
            } finally {
              window.meshPerf.frames.push(performance.now() - start);
            }
          });
        // Count the submitted edges and verify every triangle returns to its first point.
        const proto = CanvasRenderingContext2D.prototype,
          paths = new WeakMap();
        const finish = p => {
          if (p.first && p.last && p.first[0] === p.last[0] && p.first[1] === p.last[1]) p.closed++;
        };
        for (const method of ['beginPath', 'moveTo', 'lineTo', 'closePath', 'stroke']) {
          const native = proto[method];
          proto[method] = function (...args) {
            if (this.canvas.id === 'view') {
              if (method === 'beginPath')
                paths.set(this, { moves: 0, lines: 0, closes: 0, closed: 0 });
              const p = paths.get(this);
              if (p && method === 'moveTo') {
                finish(p);
                p.moves++;
                p.first = args;
                p.last = null;
              }
              if (p && method === 'lineTo') {
                p.lines++;
                p.last = args;
              }
              if (p && method === 'closePath') {
                p.closes++;
                p.last = p.first;
              }
              if (p && method === 'stroke' && p.moves > 10) {
                finish(p);
                window.meshPerf.wires.push({
                  moves: p.moves,
                  lines: p.lines,
                  closes: p.closes,
                  closed: p.closed,
                });
              }
            }
            return native.apply(this, args);
          };
        }
      },
      { software },
    );
    const settle = () =>
      page.evaluate(
        () => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))),
      );
    const state = () => page.$eval('#view', e => JSON.parse(e.dataset.viewport));
    const field = name => page.locator('#tools [data-field="' + name + '"]');
    const chooseVertex = async i => {
      await field('顶点编号').fill(String(i));
      await field('顶点编号').press('Tab');
      await settle();
    };
    const check = async (name, fn) => {
      await fn();
      report.checks[label + '-' + name] = true;
      console.log('OK', label, name);
    };
    const snapshot = async name => {
      const stats = await page.evaluate(() => structuredClone(window.meshPerf));
      const max = Math.max(0, ...stats.frames);
      report.timings[label + '-' + name] = {
        maxFrameMs: max,
        frames: stats.frames.filter(v => v > 1),
      };
      return stats;
    };
    const reset = () =>
      page.evaluate(() => {
        window.meshPerf.frames = [];
        window.meshPerf.wires = [];
      });
    await page.goto(home + '#mesh');
    await page.waitForFunction(
      () => {
        const v = document.querySelector('#view').dataset.viewport;
        return v && JSON.parse(v).mode === 'mesh' && JSON.parse(v).camera;
      },
      null,
      { timeout: 120000 },
    );
    await settle();
    const info = await page.evaluate(async () => (await fetch('info')).json());
    const mid = await page.inputValue('#assets');
    const mesh = await page.evaluate(
      async mid => (await fetch('mesh?id=' + encodeURIComponent(mid))).json(),
      mid,
    );
    const original = await page.evaluate(async () => (await fetch('draft')).json());
    report.model = {
      id: info.id,
      mesh: mid,
      vertices: mesh.positions.length,
      triangles: mesh.triangles.length,
      locked: mesh.locked.length,
    };
    await check('dense-entry-budget-and-complete-wire', async () => {
      assert.ok(mesh.triangles.length > 30000, 'Use a dense model fixture');
      const s = await snapshot('entry'),
        wire = s.wires.at(-1);
      assert.equal(wire.moves, mesh.triangles.length);
      assert.equal(wire.lines + wire.closes, mesh.triangles.length * 3);
      assert.equal(wire.closed, mesh.triangles.length);
      assert.ok(
        report.timings[label + '-entry'].maxFrameMs < 500,
        'Dense mesh entry blocks the UI',
      );
      assert.equal(
        await page.$eval('#gl', e => e.style.visibility),
        software ? 'hidden' : 'visible',
      );
      await page.screenshot({ path: path.join(out, label + '-mesh.png') });
    });
    await check('three-projections-retain-all-triangle-edges', async () => {
      for (const plane of ['XY', 'ZX', 'ZY']) {
        await reset();
        await field('投影视图').selectOption(plane);
        await settle();
        const s = await snapshot(plane);
        assert.equal(s.wires.at(-1).closed, mesh.triangles.length);
        assert.equal(s.wires.at(-1).lines + s.wires.at(-1).closes, mesh.triangles.length * 3);
        assert.ok(report.timings[label + '-' + plane].maxFrameMs < 250);
      }
    });
    await check('pan-and-zoom-budget-without-draft-changes', async () => {
      const before = await state(),
        b = await page.locator('#view').boundingBox();
      await reset();
      await page.mouse.move(b.x + b.width * 0.6, b.y + b.height * 0.5);
      await page.mouse.down({ button: 'right' });
      for (let i = 1; i <= 12; i++) {
        await page.mouse.move(b.x + b.width * 0.6 + 3 * i, b.y + b.height * 0.5 + i);
        await settle();
      }
      await page.mouse.up({ button: 'right' });
      await settle();
      const after = await state();
      assert.ok(Math.abs(after.camera.x - before.camera.x - 36) < 1e-7);
      assert.ok(Math.abs(after.camera.y - before.camera.y - 12) < 1e-7);
      await snapshot('pan');
      assert.ok(report.timings[label + '-pan'].maxFrameMs < 250);
      await reset();
      await page.mouse.wheel(0, -160);
      await settle();
      assert.ok((await state()).camera.s > after.camera.s);
      await snapshot('zoom');
      assert.ok(report.timings[label + '-zoom'].maxFrameMs < 250);
      assert.equal(await page.locator('#save').isDisabled(), true);
      assert.equal(await page.locator('#undo').isDisabled(), true);
    });
    await page.click('#fit');
    await settle();
    const camera = (await state()).camera,
      b = await page.locator('#view').boundingBox();
    const locked = new Set(mesh.locked);
    const xy = mesh.positions.map((p, i) => {
      const v = original.vertices[mid]?.[i] || p;
      return [camera.x + camera.s * Math.fround(v[2]), camera.y - camera.s * Math.fround(v[1])];
    });
    let picked = null;
    for (let j = 0; j < xy.length; j += 37) {
      const [x, y] = xy[j];
      if (x < 25 || y < 25 || x > b.width - 25 || y > b.height - 25) continue;
      let closest = 0,
        distance = Infinity;
      xy.forEach(([X, Y], k) => {
        const d = (X - x) ** 2 + (Y - y) ** 2;
        if (d < distance) {
          closest = k;
          distance = d;
        }
      });
      if (!locked.has(closest)) {
        picked = { i: closest, x: b.x + x, y: b.y + y };
        break;
      }
    }
    assert.ok(picked, 'Fixture has no visible editable vertex');
    const readXYZ = () =>
      page
        .locator('#tools [data-field="X"],#tools [data-field="Y"],#tools [data-field="Z"]')
        .evaluateAll(es => es.map(e => Number(e.value)));
    const near = (a, b) => {
      assert.equal(a.length, b.length);
      a.forEach((v, i) =>
        assert.ok(Math.abs(v - b[i]) < 0.00002, JSON.stringify({ actual: a, expected: b })),
      );
    };
    const raw = original.vertices[mid]?.[picked.i] || mesh.positions[picked.i];
    const wanted = [...raw];
    wanted[2] += 9 / camera.s;
    wanted[1] += 5 / camera.s;
    await check('vertex-drag-undo-redo-and-save-roundtrip', async () => {
      await page.mouse.move(picked.x, picked.y);
      await page.mouse.down();
      assert.equal(Number(await field('顶点编号').inputValue()), picked.i);
      await page.mouse.move(picked.x + 9, picked.y - 5, { steps: 3 });
      await page.mouse.up();
      await settle();
      near(await readXYZ(), wanted);
      assert.equal(await page.locator('#save').isEnabled(), true);
      await page.click('#undo');
      await settle();
      near(await readXYZ(), raw);
      await page.click('#redo');
      await settle();
      near(await readXYZ(), wanted);
      const response = page.waitForResponse(
        r => r.url() === home + 'save' && r.request().method() === 'POST',
      );
      await page.click('#save');
      assert.ok((await response).ok());
      const saved = await page.evaluate(async () => (await fetch('draft')).json());
      near(saved.vertices[mid][picked.i], wanted);
      assert.deepEqual({ ...saved, vertices: original.vertices }, original);
      assert.equal(
        Object.keys(saved.vertices[mid]).length,
        Object.keys(original.vertices[mid] || {}).length +
          (original.vertices[mid]?.[picked.i] ? 0 : 1),
      );
      await page.reload();
      await page.waitForFunction(
        () =>
          document.querySelector('#view').dataset.viewport &&
          JSON.parse(document.querySelector('#view').dataset.viewport).camera,
        null,
        { timeout: 60000 },
      );
      await settle();
      await chooseVertex(picked.i);
      near(await readXYZ(), wanted);
    });
    await check('numeric-edit-undo-and-readonly-vertices', async () => {
      await field('X').fill(String(wanted[0] + 0.01));
      await field('X').press('Tab');
      await settle();
      near(await readXYZ(), [wanted[0] + 0.01, wanted[1], wanted[2]]);
      await page.click('#undo');
      await settle();
      near(await readXYZ(), wanted);
      assert.equal(await page.locator('#save').isDisabled(), true);
      await chooseVertex(mesh.locked[0]);
      assert.equal(await field('X').count(), 0);
      assert.match(await page.locator('#tools').innerText(), /只读/);
      assert.equal(await page.locator('#save').isDisabled(), true);
    });
    await context.close();
    page = null;
  }
  assert.deepEqual(report.errors, []);
  report.ok = true;
})()
  .catch(e => {
    report.failure = e.stack;
    console.error(e.stack);
    process.exitCode = 1;
  })
  .finally(async () => {
    if (page && !report.ok)
      await page.screenshot({ path: path.join(out, 'failure.png') }).catch(() => {});
    if (browser) await browser.close();
    fs.writeFileSync(path.join(out, 'browser.json'), JSON.stringify(report, null, 2));
  });
