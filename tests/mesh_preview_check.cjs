// Dense real-model mesh regression: full wire geometry, bounded frames and native edits.
const fs = require('fs'),
  path = require('path'),
  assert = require('assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_CORE);
const home = process.env.EDITOR_URL,
  out = process.env.OUT_DIR;
const report = { checks: {}, errors: [], timings: {}, work: {} };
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
        window.meshPerf = { frames: [], wires: [], uploads: [], draws: [], base: {}, marker: null };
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
        // Observe native path construction and submitted strokes independently of editor counters.
        const paths = new WeakMap();
        const finish = p => {
          if (p.moves && p.x === p.lastX && p.y === p.lastY) p.closed++;
        };
        for (const method of ['moveTo', 'lineTo']) {
          const native = Path2D.prototype[method];
          Path2D.prototype[method] = function (x, y) {
            let p = paths.get(this);
            if (!p) paths.set(this, (p = { moves: 0, lines: 0, closed: 0 }));
            if (method === 'moveTo') {
              finish(p);
              p.moves++;
              p.x = x;
              p.y = y;
              p.lastX = p.lastY = undefined;
            } else {
              p.lines++;
              p.lastX = x;
              p.lastY = y;
            }
            return native.call(this, x, y);
          };
        }
        const ctx = CanvasRenderingContext2D.prototype;
        const stroke = ctx.stroke,
          arc = ctx.arc;
        ctx.stroke = function (path) {
          const p = paths.get(path);
          if (this.canvas.id === 'view' && p) {
            const { a, d, e, f } = this.getTransform();
            window.meshPerf.wires.push({
              moves: p.moves,
              lines: p.lines,
              closed: p.closed + Number(p.x === p.lastX && p.y === p.lastY),
              matrix: [a, d, e, f],
              cssWidth: (a * this.lineWidth) / devicePixelRatio,
            });
          }
          return stroke.apply(this, arguments);
        };
        ctx.arc = function (x, y, r) {
          if (this.canvas.id === 'view' && r === 5 && this.fillStyle === '#ffc56f')
            window.meshPerf.marker = [x, y];
          return arc.apply(this, arguments);
        };
        const gl = WebGLRenderingContext.prototype;
        const upload = gl.bufferData,
          elements = gl.drawElements;
        gl.bufferData = function (target, data, usage) {
          if (this.canvas.id === 'gl')
            window.meshPerf.uploads.push([target, data.byteLength, usage]);
          return upload.apply(this, arguments);
        };
        gl.drawElements = function (mode, count, type) {
          if (this.canvas.id === 'gl') window.meshPerf.draws.push([count, type]);
          return elements.apply(this, arguments);
        };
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
      const stats = await page.evaluate(() => {
        const { base, ...rest } = window.meshPerf;
        const counters = Object.fromEntries(
          Object.entries(window.studioPerf).map(([k, v]) => [k, v - (base[k] ?? 0)]),
        );
        return { ...rest, counters };
      });
      report.work[label + '-' + name] = {
        counters: stats.counters,
        nativeUploads: stats.uploads.length,
        nativeIndexedDraws: stats.draws.length,
      };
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
        window.meshPerf.uploads = [];
        window.meshPerf.draws = [];
        window.meshPerf.marker = null;
        window.meshPerf.base = { ...window.studioPerf };
      });
    const noGeometry = stats => {
      for (const key of [
        'meshTopologyBuilds',
        'meshProjectionBuilds',
        'meshWireBuilds',
        'meshUVUploads',
        'meshIndexUploads',
        'meshPositionUploads',
      ]) {
        assert.equal(stats.counters[key], 0, key);
      }
      assert.equal(stats.uploads.length, 0);
      assert.ok(stats.counters.meshFrames > 0, 'camera frame did not render');
      assert.equal(stats.draws.length, software ? 0 : stats.counters.meshFrames);
    };
    const wireCheck = (wire, triangles) => {
      assert.equal(wire.moves, triangles);
      assert.equal(wire.lines, triangles * 3);
      assert.equal(wire.closed, triangles);
      assert.ok(Math.abs(wire.cssWidth - 0.65) < 1e-7);
    };
    await page.goto(home + '?perf=1#mesh');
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
      wireCheck(wire, mesh.triangles.length);
      assert.equal(s.counters.meshTopologyBuilds, 1);
      assert.equal(s.counters.meshProjectionBuilds, 1);
      assert.equal(s.counters.meshWireBuilds, 1);
      assert.equal(s.counters.meshPositionUploads, software ? 0 : 1);
      assert.equal(s.counters.meshUVUploads, software ? 0 : 1);
      assert.equal(s.counters.meshIndexUploads, software ? 0 : 1);
      // ARRAY_BUFFER / ELEMENT_ARRAY_BUFFER, STATIC_DRAW / DYNAMIC_DRAW, UNSIGNED_SHORT.
      assert.deepEqual(
        s.uploads,
        software
          ? []
          : [
              [34962, mesh.positions.length * 8, 35044],
              [34963, mesh.triangles.length * 6, 35044],
              [34962, mesh.positions.length * 8, 35048],
            ],
      );
      if (!software) assert.deepEqual(s.draws.at(-1), [mesh.triangles.length * 3, 5123]);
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
      for (const [plane, cold] of [
        ['XY', true],
        ['ZX', true],
        ['ZY', false],
        ['XY', false],
        ['ZY', false],
      ]) {
        await reset();
        await field('投影视图').selectOption(plane);
        await settle();
        const s = await snapshot(plane + (cold ? '-cold' : '-warm'));
        wireCheck(s.wires.at(-1), mesh.triangles.length);
        assert.equal(s.counters.meshProjectionBuilds, +cold);
        assert.equal(s.counters.meshWireBuilds, +cold);
        assert.equal(s.counters.meshTopologyBuilds, 0);
        assert.equal(s.uploads.length, software ? 0 : 1);
        assert.equal(s.counters.meshPositionUploads, software ? 0 : 1);
        assert.ok(
          report.timings[label + '-' + plane + (cold ? '-cold' : '-warm')].maxFrameMs < 250,
        );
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
      const pan = await snapshot('pan');
      noGeometry(pan);
      assert.ok(pan.counters.meshFrames >= 12);
      assert.deepEqual(
        pan.wires.at(-1).matrix,
        [after.camera.s * 2, -after.camera.s * 2, after.camera.x * 2, after.camera.y * 2].map(
          Math.fround,
        ),
      );
      assert.ok(report.timings[label + '-pan'].maxFrameMs < 250);
      await reset();
      await page.mouse.wheel(0, -160);
      await settle();
      assert.ok((await state()).camera.s > after.camera.s);
      const zoom = await snapshot('zoom');
      noGeometry(zoom);
      wireCheck(zoom.wires.at(-1), mesh.triangles.length);
      assert.ok(report.timings[label + '-zoom'].maxFrameMs < 250);
      assert.equal(await page.locator('#save').isDisabled(), true);
      assert.equal(await page.locator('#undo').isDisabled(), true);
    });
    await check('fit-reuses-projection-and-geometry', async () => {
      await reset();
      await page.click('#fit');
      await settle();
      noGeometry(await snapshot('fit'));
    });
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
    const markerFor = (stats, xyz) => {
      const expected = [
        camera.x + camera.s * Math.fround(xyz[2]),
        camera.y - camera.s * Math.fround(xyz[1]),
      ];
      assert.ok(stats.marker, 'Selected vertex marker was not submitted');
      // Pointer coordinates and Float32 mesh vertices can round differently; compare in CSS pixels.
      stats.marker.forEach((v, i) =>
        assert.ok(
          Math.abs(v - expected[i]) < 0.001,
          JSON.stringify({ actual: stats.marker, expected }),
        ),
      );
    };
    const updatedGeometry = (stats, projections, wires = projections) => {
      assert.equal(stats.counters.meshProjectionBuilds, projections);
      assert.equal(stats.counters.meshWireBuilds, wires);
      assert.equal(stats.counters.meshTopologyBuilds, 0);
      assert.equal(stats.counters.meshPositionUploads, software ? 0 : 1);
      assert.equal(stats.uploads.length, software ? 0 : 1);
      if (!software) assert.deepEqual(stats.uploads[0], [34962, mesh.positions.length * 8, 35048]);
    };
    const startVertex = async () => {
      await page.mouse.move(picked.x, picked.y);
      await page.mouse.down();
      await settle();
      assert.equal(Number(await field('顶点编号').inputValue()), picked.i);
    };
    await check('live-vertex-preview-and-cancel-restore-cached-baseline', async () => {
      await page.evaluate(() =>
        document.querySelector('#view').addEventListener(
          'pointerdown',
          e => {
            window.meshPerf.pointerId = e.pointerId;
          },
          { once: true },
        ),
      );
      await startVertex();
      await reset();
      await page.evaluate(() =>
        document.querySelector('#view').addEventListener(
          'pointermove',
          e => {
            window.meshPerf.lastPoint = [e.clientX, e.clientY];
          },
          { once: true },
        ),
      );
      await page.mouse.move(picked.x + 9, picked.y - 5);
      await settle();
      const live = await snapshot('live');
      updatedGeometry(live, 1);
      markerFor(live, wanted);
      assert.equal(await page.locator('#save').isDisabled(), true);
      await reset();
      // Identical pointer input must reuse the cached candidate even while dragging.
      await page.evaluate(() => {
        const [x, y] = window.meshPerf.lastPoint;
        document.querySelector('#view').dispatchEvent(
          new PointerEvent('pointermove', {
            pointerId: window.meshPerf.pointerId,
            clientX: x,
            clientY: y,
            buttons: 1,
          }),
        );
      });
      await settle();
      noGeometry(await snapshot('unchanged-live'));
      await reset();
      // Deliberately exceed the server coordinate bound; the last valid geometry must stay live.
      await page.evaluate(() => {
        document.querySelector('#view').dispatchEvent(
          new PointerEvent('pointermove', {
            pointerId: window.meshPerf.pointerId,
            clientX: 1e15,
            clientY: 1e15,
            buttons: 1,
          }),
        );
      });
      await settle();
      const invalid = await snapshot('invalid-live');
      assert.equal(invalid.counters.meshPositionUploads, 0);
      assert.equal(invalid.counters.meshProjectionBuilds, 0);
      assert.equal(await page.locator('#save').isDisabled(), true);
      await reset();
      await page.evaluate(() =>
        document.querySelector('#view').dispatchEvent(
          new PointerEvent('pointercancel', {
            pointerId: window.meshPerf.pointerId,
          }),
        ),
      );
      await page.mouse.up();
      await settle();
      const cancelled = await snapshot('cancel');
      updatedGeometry(cancelled, 0);
      markerFor(cancelled, raw);
      near(await readXYZ(), raw);
      assert.equal(await page.locator('#undo').isDisabled(), true);
    });
    await check('vertex-drag-undo-redo-and-save-roundtrip', async () => {
      await startVertex();
      await page.mouse.move(picked.x + 9, picked.y - 5, { steps: 3 });
      await settle();
      await reset();
      await page.mouse.up();
      await settle();
      const commit = await snapshot('commit');
      updatedGeometry(commit, 1);
      markerFor(commit, wanted);
      near(await readXYZ(), wanted);
      assert.equal(await page.locator('#save').isEnabled(), true);
      await reset();
      await page.click('#undo');
      await settle();
      const undo = await snapshot('undo');
      updatedGeometry(undo, 1);
      markerFor(undo, raw);
      near(await readXYZ(), raw);
      await reset();
      await page.click('#redo');
      await settle();
      const redo = await snapshot('redo');
      updatedGeometry(redo, 1);
      markerFor(redo, wanted);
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
      markerFor(await snapshot('reopened'), wanted);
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
    if (!software) {
      await check('renderer-large-index-and-webgl1-fallback', async () => {
        const rows = await page.evaluate(async () => {
          const { renderer } = await import(new URL('render.js', location.href));
          const texture = document.createElement('canvas');
          texture.width = texture.height = 1;
          const paint = texture.getContext('2d');
          paint.fillStyle = '#3fb45a';
          paint.fillRect(0, 0, 1, 1);
          const images = { atlas: texture },
            pixels = new Uint8Array(4);
          const vertexCount = 65537,
            indices = [0, 1, 65536],
            xy = new Float32Array(vertexCount * 2);
          xy.set([-1, -1, 1, -1]);
          xy[2 * 65536 + 1] = 1;
          const cached = {
            xy,
            tex: 'atlas',
            topology: { vertexCount, indices, uv: new Float32Array(xy.length) },
          };
          const dynamic = {
            tex: 'atlas',
            xy: [-1, -1, 1, -1, 0, 1],
            uv: [0, 0, 0, 0, 0, 0],
            tr: [0, 1, 2],
          };
          return [false, true].map(forceFallback => {
            const canvas = document.createElement('canvas');
            canvas.width = canvas.height = 32;
            const gl = canvas.getContext('webgl');
            const extension = gl.getExtension.bind(gl);
            const canUseUint = !!extension('OES_element_index_uint');
            if (forceFallback)
              gl.getExtension = name =>
                name === 'OES_element_index_uint' ? null : extension(name);
            const counters = {
              meshUVUploads: 0,
              meshIndexUploads: 0,
              meshPositionUploads: 0,
              meshGpuDraws: 0,
            };
            const draw = renderer(canvas, counters);
            const colors = [cached, cached, dynamic, cached].map((part, i) => {
              draw([part], images, { s: 12, x: 16 + i, y: 16 }, 32, 32);
              gl.readPixels(16, 16, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, pixels);
              return [...pixels];
            });
            return {
              counters,
              colors,
              error: gl.getError(),
              indexed: canUseUint && !forceFallback,
            };
          });
        });
        for (const { counters, colors, error, indexed } of rows) {
          assert.equal(error, 0);
          assert.deepEqual(
            colors,
            Array.from({ length: 4 }, () => [63, 180, 90, 255]),
          );
          assert.deepEqual(counters, {
            meshUVUploads: 1,
            meshIndexUploads: +indexed,
            meshPositionUploads: 1,
            meshGpuDraws: 3,
          });
        }
        report.largeMesh = rows;
      });
    }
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
