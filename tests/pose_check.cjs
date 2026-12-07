/* Headless pose regression. Synthetic UI cases are explicitly labelled and never
 * counted as Unity writeback evidence. Expectations use original data and pointer events. */
const fs = require('fs'),
  path = require('path'),
  assert = require('assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_CORE);
const out = process.env.OUT_DIR,
  url = process.env.EDITOR_URL;
const fixture = JSON.parse(fs.readFileSync(path.join(out, 'fixture-report.json'), 'utf8'));
const clone = v => JSON.parse(JSON.stringify(v));
const report = { checks: {}, cases: [], errors: [], drafts: {} };
const bn = fixture.bone,
  rt = bn + '/rotate/value',
  tx = bn + '/translate/x',
  ty = bn + '/translate/y';
const rad = Math.PI / 180,
  near = (a, b, eps = 1e-4) => assert.ok(Math.abs(a - b) < eps, String(a) + ' != ' + b);
const same = (a, b) => assert.deepEqual(a, b),
  empty = d => same(d.keys, {});
const wrap = a => Math.atan2(Math.sin(a * rad), Math.cos(a * rad)) / rad;
function sample(keys, t, f, def = 0) {
  if (!keys?.length || t < (keys[0].time || 0)) return def;
  let i = keys.findLastIndex(k => (k.time || 0) <= t),
    a = keys[i],
    b = keys[i + 1];
  if (!b || a.curve === 'stepped') return a[f] ?? def;
  return (
    (a[f] ?? def) +
    (((b[f] ?? def) - (a[f] ?? def)) * (t - (a.time || 0))) / ((b.time || 0) - (a.time || 0))
  );
}
function keysOf(clip, tok, draft = fixture.empty) {
  let ch = clip.channels[tok],
    ed = draft.keys?.wait?.[tok];
  return Array.isArray(ed) ? clone(ed) : ch.times.map((t, i) => [t, ed?.[i] ?? ch.values[i]]);
}
function at(clip, tok, t, draft = fixture.empty) {
  let ks = keysOf(clip, tok, draft);
  return sample(
    ks.map(([time, value]) => ({ time, value })),
    t,
    'value',
  );
}
function matrices(pose, clip, t, draft = fixture.empty) {
  const ms = {};
  for (const b of pose.bones) {
    const tr = clip.tracks[b.name] || {},
      val = (k, f, d = 0) => {
        const tok = b.name + '/' + k + '/' + f;
        if (draft.keys?.wait?.[tok]) return at(clip, tok, t, draft);
        return sample(tr[k + f] || tr[k], t, tr[k + f] ? 'value' : f, d);
      };
    const x = (b.x || 0) + val('translate', 'x'),
      y = (b.y || 0) + val('translate', 'y');
    const r = (b.rotation || 0) + val('rotate', 'value'),
      sx = (b.scaleX ?? 1) * val('scale', 'x', 1),
      sy = (b.scaleY ?? 1) * val('scale', 'y', 1);
    const rx = (r + (b.shearX || 0) + val('shear', 'x')) * rad,
      ry = (r + 90 + (b.shearY || 0) + val('shear', 'y')) * rad;
    const l = [Math.cos(rx) * sx, Math.cos(ry) * sy, Math.sin(rx) * sx, Math.sin(ry) * sy, x, y],
      q = ms[b.parent];
    ms[b.name] = q
      ? [
          q[0] * l[0] + q[1] * l[2],
          q[0] * l[1] + q[1] * l[3],
          q[2] * l[0] + q[3] * l[2],
          q[2] * l[1] + q[3] * l[3],
          q[0] * x + q[1] * y + q[4],
          q[2] * x + q[3] * y + q[5],
        ]
      : l;
  }
  return ms;
}
function setup({ angle = 0, sx = 1, sy = 1, missing = [], mixed = false, offgrid = false } = {}) {
  const p = clone(fixture.pose),
    c = clone(fixture.clip),
    lookup = Object.fromEntries(p.bones.map(b => [b.name, b]));
  let bone = lookup[bn],
    parent = lookup[bone.parent],
    chain = bone;
  while (chain) {
    Object.assign(chain, { x: 0, y: 0, rotation: 0, scaleX: 1, scaleY: 1, shearX: 0, shearY: 0 });
    c.tracks[chain.name] = {};
    chain = lookup[chain.parent];
  }
  assert.ok(parent, 'fixture needs a parent');
  Object.assign(parent, { rotation: angle, scaleX: sx, scaleY: sy });
  for (const [tok, kind, f] of [
    [rt, 'rotate', 'value'],
    [tx, 'translate', 'x'],
    [ty, 'translate', 'y'],
  ]) {
    const times = offgrid
      ? [0, 0.51, c.duration]
      : mixed && tok === tx
        ? [0, 0.51, c.duration]
        : [0, c.duration];
    c.channels[tok] = {
      ...c.channels[tok],
      times,
      values: times.map(() => 0),
      whole: false,
      storage: 'streamed',
    };
    c.tracks[bn][kind + f] = times.map(time => ({ time, value: 0 }));
    if (kind === 'rotate') {
      c.tracks[bn].rotate = c.tracks[bn][kind + f];
      delete c.tracks[bn][kind + f];
    }
  }
  for (const tok of missing) delete c.channels[tok];
  // Keep a selectable non-pose channel when all pose channels are absent.
  if (missing.length === 3) {
    const k = bn + '/scale/x';
    c.channels[k] = {
      ...fixture.clip.channels[rt],
      times: [0, c.duration],
      values: [1, 1],
      whole: false,
    };
  }
  return { pose: p, clip: c };
}
let browser,
  activeCase = '';
async function scene({ data = null, token = rt, time = 0 } = {}, fn) {
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 1,
  });
  const page = await context.newPage();
  let saved = clone(fixture.empty),
    last = null;
  page.on('pageerror', e => report.errors.push(e.message));
  try {
    if (data) {
      await page.route('**/*', async route => {
        const req = route.request(),
          u = new URL(req.url()),
          leaf = u.pathname.split('/').pop();
        let body;
        if (leaf === 'pose') body = data.pose;
        else if (leaf === 'clip') body = data.clip;
        else if (leaf === 'draft') body = saved;
        else if (leaf === 'save' && req.method() === 'POST') {
          saved = JSON.parse(req.postData());
          body = { ok: true };
        } else return route.continue();
        return route.fulfill({
          status: 200,
          headers: { 'Content-Type': 'application/json', ETag: '"synthetic"' },
          body: JSON.stringify(body),
        });
      });
    } else {
      const r = await context.request.get(url + 'draft'),
        tag = r.headers().etag;
      const s = await context.request.post(url + 'save', {
        headers: { Origin: new URL(url).origin, 'If-Match': tag },
        data: fixture.empty,
      });
      assert.equal(s.status(), 200, await s.text());
    }
    page.on('request', r => {
      if (new URL(r.url()).pathname.endsWith('/save') && r.method() === 'POST')
        last = JSON.parse(r.postData());
    });
    let u = new URL(url);
    u.hash = 'bone';
    u.searchParams.set('channel', token);
    await page.goto(u.href);
    await page.waitForSelector('[data-field="关键帧"]');
    await page.click('#poseMode');
    const settle = () =>
      page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
    const clock = async t => {
      await page.$eval(
        '#time',
        (el, t) => {
          el.value = t;
          el.dispatchEvent(new Event('input', { bubbles: true }));
        },
        t,
      );
      await settle();
    };
    await clock(time);
    // Freeze auto-fit through the normal pan gesture so a test drag has one camera.
    {
      const b = await page.locator('#view').boundingBox();
      await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2);
      await page.mouse.down({ button: 'right' });
      await page.mouse.up({ button: 'right' });
      await settle();
    }
    await page.evaluate(() => {
      window.__poseEvents = [];
      for (const type of ['pointerdown', 'pointermove'])
        document.querySelector('#view').addEventListener(type, e => {
          if (e.buttons === 1) window.__poseEvents.push({ type, x: e.clientX, y: e.clientY });
        });
    });
    const save = async () => {
      if (await page.locator('#save').isEnabled()) {
        const r = page.waitForResponse(
          r => new URL(r.url()).pathname.endsWith('/save') && r.request().method() === 'POST',
        );
        await page.click('#save');
        const response = await r;
        assert.ok(response.ok(), await response.text());
        await page.waitForFunction(() =>
          ['草稿已保存', '原始状态'].includes(document.querySelector('#dirty').textContent),
        );
      }
      return data ? clone(saved) : page.evaluate(async () => await (await fetch('draft')).json());
    };
    const handle = async () => {
      await settle();
      let h = await page.$eval('#view', el =>
        el.dataset.poseHandle ? JSON.parse(el.dataset.poseHandle) : null,
      );
      assert.ok(h, 'pose handle absent');
      const box = await page.locator('#view').boundingBox();
      if (h.x < 45 || h.y < 45 || h.x > box.width - 45 || h.y > box.height - 45) {
        const x = box.x + box.width / 2,
          y = box.y + box.height / 2;
        await page.mouse.move(x, y);
        await page.mouse.down({ button: 'right' });
        await page.mouse.move(x + box.width / 2 - h.x, y + box.height / 2 - h.y, { steps: 4 });
        await page.mouse.up({ button: 'right' });
        await settle();
        h = await page.$eval('#view', el => JSON.parse(el.dataset.poseHandle));
      }
      return { ...h, left: box.x, top: box.y, cx: box.x + h.x, cy: box.y + h.y };
    };
    const start = async (x, y) => {
      await page.evaluate(() => (window.__poseEvents = []));
      await page.mouse.move(x, y);
      await page.mouse.down();
    };
    const planned = (h, toks) => {
      const editTime = toks.every(k => {
        const ch = (data?.clip || fixture.clip).channels[k];
        return ch.whole || ch.times.some(t => Math.abs(t - h.time) <= 1e-6);
      })
        ? h.time
        : Math.round(h.time * (data?.clip || fixture.clip).sampleRate) /
          (data?.clip || fixture.clip).sampleRate;
      const p = data?.pose || fixture.pose,
        c = data?.clip || fixture.clip,
        old = matrices(p, c, h.time)[h.bone],
        next = matrices(p, c, editTime)[h.bone];
      return {
        ...h,
        time: editTime,
        cx: h.cx + (next[4] - old[4]) * h.scale,
        cy: h.cy - (next[5] - old[5]) * h.scale,
      };
    };
    const move = async (dx, dy, { release = true } = {}) => {
      const h0 = await handle(),
        h = planned(
          h0,
          [tx, ty].filter(k => (data?.clip || fixture.clip).channels[k]),
        );
      await start(h0.cx, h0.cy);
      await page.mouse.move(h0.cx + dx, h0.cy + dy, { steps: 8 });
      if (release) await page.mouse.up();
      await settle();
      return { h, events: await page.evaluate(() => window.__poseEvents) };
    };
    const turn = async (total, startAngle = 0, { release = true } = {}) => {
      const h0 = await handle(),
        h = planned(h0, [rt]),
        pos = a => [h.cx + h.radius * Math.cos(a * rad), h.cy - h.radius * Math.sin(a * rad)];
      await start(
        h0.cx + h0.radius * Math.cos(startAngle * rad),
        h0.cy - h0.radius * Math.sin(startAngle * rad),
      );
      const steps = Math.max(2, Math.ceil(Math.abs(total) / 10));
      for (let i = 1; i <= steps; i++)
        await page.mouse.move(...pos(startAngle + (total * i) / steps));
      if (release) await page.mouse.up();
      await settle();
      return { h, events: await page.evaluate(() => window.__poseEvents) };
    };
    const history = async back => {
      await page.locator('#poseMode').focus();
      await page.keyboard.press(back ? 'Control+z' : 'Control+y');
      await settle();
    };
    const field = async (name, v) => {
      let l = page.locator('[data-field="' + name + '"]');
      await l.fill(String(v));
      await l.press('Tab');
      await settle();
    };
    const s = {
      page,
      clock,
      settle,
      save,
      handle,
      start,
      move,
      turn,
      history,
      field,
      clip: data?.clip || fixture.clip,
      pose: data?.pose || fixture.pose,
    };
    await fn(s);
    (report.actions ??= []).push({
      name: activeCase,
      synthetic: !!data,
      lastSave: last,
      events: await page.evaluate(() => window.__poseEvents),
      status: await page.locator('#status').textContent(),
    });
  } catch (e) {
    const name = activeCase.replace(/[^a-zA-Z0-9]+/g, '-');
    await page.screenshot({ path: path.join(out, 'failure-' + name + '.png') }).catch(() => {});
    const state = await page
      .evaluate(() => ({
        url: location.href,
        status: document.querySelector('#status')?.textContent,
        dirty: document.querySelector('#dirty')?.textContent,
        events: window.__poseEvents,
      }))
      .catch(() => null);
    fs.writeFileSync(
      path.join(out, 'failure-' + name + '.json'),
      JSON.stringify({ state, lastSave: last, error: e.stack }, null, 2),
    );
    throw e;
  } finally {
    await context.close();
  }
}
function checkMove(s, gesture, draft, previous = fixture.empty) {
  const { h, events } = gesture,
    ms = matrices(s.pose, s.clip, h.time, previous),
    bone = s.pose.bones.find(b => b.name === h.bone);
  const q = ms[bone.parent] || [1, 0, 0, 1],
    first = events[0],
    last = events.at(-1);
  assert.equal(first.type, 'pointerdown');
  const wx = (last.x - first.x) / h.scale,
    wy = (first.y - last.y) / h.scale,
    det = q[0] * q[3] - q[1] * q[2];
  const deltas = [(q[3] * wx - q[1] * wy) / det, (q[0] * wy - q[2] * wx) / det];
  for (const [i, tok] of [tx, ty].entries())
    if (s.clip.channels[tok])
      near(at(s.clip, tok, h.time, draft), at(s.clip, tok, h.time, previous) + deltas[i]);
  const residual =
    Math.max(
      Math.abs(q[0] * deltas[0] + q[1] * deltas[1] - wx),
      Math.abs(q[2] * deltas[0] + q[3] * deltas[1] - wy),
    ) /
    (1 + Math.hypot(wx, wy));
  assert.ok(residual < 1e-8);
  (report.expectations ??= []).push({
    name: activeCase,
    kind: 'move',
    time: h.time,
    deltas,
    residual,
  });
  return deltas;
}
function checkTurn(s, gesture, draft, previous = fixture.empty) {
  const { h, events } = gesture,
    ms = matrices(s.pose, s.clip, h.time, previous),
    bone = s.pose.bones.find(b => b.name === h.bone),
    q = ms[bone.parent] || [1, 0, 0, 1],
    m = ms[h.bone];
  const det = q[0] * q[3] - q[1] * q[2],
    inv = v => [(q[3] * v[0] - q[1] * v[1]) / det, (q[0] * v[1] - q[2] * v[0]) / det];
  const a0 = Math.atan2(h.cy - events[0].y, events[0].x - h.cx);
  let lastLocal = null,
    delta = 0,
    theta = 0,
    prev = a0;
  const localAngle = a => {
    const c = Math.cos(a),
      s = Math.sin(a),
      v = inv([m[0] * c - m[2] * s, m[0] * s + m[2] * c]);
    return Math.atan2(v[1], v[0]) / rad;
  };
  lastLocal = localAngle(0);
  for (const e of events.slice(1)) {
    const a = Math.atan2(h.cy - e.y, e.x - h.cx);
    theta += wrap((a - prev) / rad) * rad;
    prev = a;
    const local = localAngle(theta);
    delta += wrap(local - lastLocal);
    lastLocal = local;
  }
  near(at(s.clip, rt, h.time, draft), at(s.clip, rt, h.time, previous) + delta);
  (report.expectations ??= []).push({ name: activeCase, kind: 'rotate', time: h.time, delta });
  return delta;
}
async function test(group, name, fn, synthetic = false) {
  activeCase = group + '-' + name;
  const result = { group, name, synthetic, ok: false };
  try {
    await fn();
    result.ok = true;
    console.log('ok', group, name);
  } catch (e) {
    result.error = e.stack;
    console.error('FAIL', group, name, e.message);
  }
  report.cases.push(result);
}
(async () => {
  browser = await chromium.launch({
    executablePath: process.env.CHROME,
    args: ['--enable-unsafe-swiftshader', '--force-device-scale-factor=1'],
  });
  report.environment = {
    node: process.version,
    chrome: browser.version(),
    playwright: require(path.join(process.env.PLAYWRIGHT_CORE, 'package.json')).version,
  };
  try {
    await test('A01', 'existing rotation and source expectation', () =>
      scene({}, async s => {
        const z = await s.turn(70),
          d = await s.save();
        checkTurn(s, z, d);
        report.drafts['rotate-existing'] = d;
        assert.equal(Object.keys(d.keys.wait).length, 1);
        assert.ok(!Array.isArray(d.keys.wait[rt]));
        await s.page.screenshot({ path: path.join(out, 'real-rotation.png') });
      }),
    );
    for (const [name, angle, start] of [
      ['wrap boundary', 40, 170],
      ['multiple turns', 450, 0],
    ])
      await test(
        'A01',
        name,
        () =>
          scene({ data: setup() }, async s => {
            const z = await s.turn(angle, start),
              d = await s.save();
            near(checkTurn(s, z, d), angle, 0.02);
          }),
        true,
      );
    await test('A02', 'move both channels atomically', () =>
      scene({}, async s => {
        const z = await s.move(25, -15),
          d = await s.save();
        checkMove(s, z, d);
        same(Object.keys(d.keys.wait).sort(), [tx, ty].sort());
        report.drafts['move-xy'] = d;
        await s.history(true);
        empty(await s.save());
        await s.history(false);
        same((await s.save()).keys, d.keys);
        await s.page.screenshot({ path: path.join(out, 'real-move.png') });
      }),
    );
    await test('A02', 'inspector edits one translation axis', () =>
      scene({}, async s => {
        const h = await s.handle(),
          v = at(s.clip, tx, h.time) + 7;
        await s.field('位移 X', v);
        const d = await s.save();
        near(at(s.clip, tx, h.time, d), v);
        same(Object.keys(d.keys.wait), [tx]);
        report.drafts['move-x'] = d;
      }),
    );
    for (const [axis, missing] of [
      ['x', ty],
      ['y', tx],
    ])
      await test(
        'A02',
        'only ' + axis + ' available',
        () =>
          scene({ data: setup({ missing: [missing] }) }, async s => {
            const z = await s.move(18, -14),
              d = await s.save();
            checkMove(s, z, d);
            same(Object.keys(d.keys.wait), [axis === 'x' ? tx : ty]);
          }),
        true,
      );
    await test(
      'A02',
      'zero local Y writes only X',
      () =>
        scene({ data: setup() }, async s => {
          const z = await s.move(20, 0),
            d = await s.save();
          checkMove(s, z, d);
          same(Object.keys(d.keys.wait), [tx]);
        }),
      true,
    );
    await test('A03', 'sparse rotation inserts on frame', () =>
      scene({ time: fixture.clip.duration / 2 }, async s => {
        const before = keysOf(s.clip, rt),
          z = await s.turn(35),
          d = await s.save(),
          ks = d.keys.wait[rt];
        assert.ok(Array.isArray(ks));
        assert.equal(ks.length, 3);
        same(ks[0], before[0]);
        same(ks.at(-1), before.at(-1));
        near(
          ks[1][0] * s.clip.sampleRate,
          Math.round((fixture.clip.duration / 2) * s.clip.sampleRate),
          1e-6,
        );
        checkTurn(s, z, d);
        report.drafts['rotate-insert'] = d;
        await s.history(true);
        empty(await s.save());
        await s.history(false);
        same((await s.save()).keys, d.keys);
      }),
    );
    await test('A03', 'sparse XY insertion is one undo', () =>
      scene({ time: fixture.clip.duration / 2 }, async s => {
        const z = await s.move(18, -12),
          d = await s.save();
        checkMove(s, z, d);
        for (const k of [tx, ty]) assert.equal(d.keys.wait[k].length, 3);
        await s.history(true);
        empty(await s.save());
        await s.history(false);
        same((await s.save()).keys, d.keys);
      }),
    );
    await test(
      'A04',
      'mixed keys snap but retain off-grid original',
      () =>
        scene({ data: setup({ mixed: true }), time: 0.51 }, async s => {
          const z = await s.move(20, -10),
            d = await s.save();
          checkMove(s, z, d);
          assert.ok(d.keys.wait[tx].some(([t]) => t === 0.51));
          for (const k of [tx, ty])
            assert.ok(d.keys.wait[k].some(([t]) => Math.abs(t - 15 / 30) < 1e-7));
        }),
      true,
    );
    await test(
      'A04',
      'common original off-grid time is retained',
      () =>
        scene({ data: setup({ offgrid: true }), time: 0.51 }, async s => {
          const z = await s.move(20, -10),
            d = await s.save();
          near(z.h.time, 0.51, 1e-7);
          checkMove(s, z, d);
          for (const k of [tx, ty]) assert.equal(keysOf(s.clip, k, d)[1][0], 0.51);
        }),
      true,
    );
    await test('A05', 'repeated rotation and inspector use current draft', () =>
      scene({}, async s => {
        let z = await s.turn(20),
          d = await s.save();
        checkTurn(s, z, d);
        z = await s.turn(-13);
        const d2 = await s.save();
        checkTurn(s, z, d2, d);
        const v = at(s.clip, rt, z.h.time, d2) + 9;
        await s.field('旋转 / °', v);
        const d3 = await s.save();
        near(at(s.clip, rt, z.h.time, d3), v);
        await s.history(true);
        same((await s.save()).keys, d2.keys);
      }),
    );
    await test('A05', 'new key samples the already edited curve', () =>
      scene({ time: fixture.clip.duration / 2 }, async s => {
        let z = await s.turn(24),
          d1 = await s.save();
        checkTurn(s, z, d1);
        await s.clock(fixture.clip.duration / 4);
        z = await s.turn(17);
        const d2 = await s.save();
        checkTurn(s, z, d2, d1);
        assert.equal(d2.keys.wait[rt].length, 4);
        await s.history(true);
        same((await s.save()).keys, d1.keys);
      }),
    );
    await test('A06', 'save reload undo redo and new edit clears redo', () =>
      scene({}, async s => {
        await s.move(20, -12);
        const d = await s.save();
        await s.history(true);
        empty(await s.save());
        await s.history(false);
        same((await s.save()).keys, d.keys);
        await s.history(true);
        await s.turn(22);
        const fresh = await s.save();
        await s.history(false);
        same((await s.save()).keys, fresh.keys);
        await s.page.reload();
        await s.page.waitForSelector('[data-field="关键帧"]');
        same((await s.save()).keys, fresh.keys);
        await s.history(true);
        same((await s.save()).keys, fresh.keys);
      }),
    );
    await test('A07', 'zero movement does not insert or change history', () =>
      scene({ time: fixture.clip.duration / 2 }, async s => {
        const h = await s.handle();
        await s.start(h.cx, h.cy);
        await s.page.mouse.up();
        await s.settle();
        empty(await s.save());
        await s.history(true);
        empty(await s.save());
      }),
    );
    await test('A07', 'pointer cancellation leaves draft empty', () =>
      scene({}, async s => {
        await s.move(20, -12, { release: false });
        await s.page.dispatchEvent('#view', 'pointercancel', { pointerId: 1 });
        await s.page.mouse.up();
        await s.settle();
        empty(await s.save());
      }),
    );
    await test('A07', 'pointer capture commits outside canvas once', () =>
      scene({}, async s => {
        const h = await s.handle(),
          box = await s.page.locator('#view').boundingBox();
        await s.start(h.cx, h.cy);
        await s.page.mouse.move(box.x - 15, h.cy, { steps: 12 });
        await s.page.mouse.up();
        await s.settle();
        const d = await s.save();
        assert.ok(Object.keys(d.keys).length);
        await s.history(true);
        empty(await s.save());
      }),
    );
    for (const [name, opts] of [
      ['rotated', { angle: 63 }],
      ['mirror X', { sx: -1 }],
      ['mirror Y', { sy: -1 }],
      ['nonuniform', { sx: 2, sy: 0.4 }],
      ['combined', { angle: 51, sx: -1.7, sy: 0.35 }],
    ]) {
      await test(
        'A08',
        name + ' move and rotate',
        () =>
          scene({ data: setup(opts) }, async s => {
            let z = await s.move(17, -11),
              d = await s.save();
            checkMove(s, z, d);
            await s.history(true);
            empty(await s.save());
            z = await s.turn(83);
            d = await s.save();
            checkTurn(s, z, d);
          }),
        true,
      );
    }
    for (const sx of [0, 1e-14])
      for (const op of ['move', 'turn'])
        await test(
          'A09',
          'singular ' + sx + ' rejects ' + op,
          () =>
            scene({ data: setup({ sx }) }, async s => {
              if (op === 'move') await s.move(18, -11);
              else await s.turn(55);
              empty(await s.save());
              assert.ok(
                (await s.page.locator('#status').textContent()).includes('未完成'),
                'singular handle must report rejection',
              );
            }),
          true,
        );
    await test(
      'A09',
      'missing pose channels have no handle',
      () =>
        scene({ data: setup({ missing: [rt, tx, ty] }), token: bn + '/scale/x' }, async s => {
          same(await s.page.$eval('#view', e => e.dataset.poseHandle || null), null);
          assert.ok(await s.page.locator('#tools').textContent());
          empty(await s.save());
        }),
      true,
    );
    for (const kind of ['bone', 'clip', 'mode', 'pose', 'time', 'escape'])
      await test('A10', 'switch ' + kind + ' cancels active drag', () =>
        scene({}, async s => {
          await s.move(20, -12, { release: false });
          if (kind === 'bone')
            await s.page.$eval('#assets', e => {
              e.value = [...e.options].find(o => o.value !== e.value && !o.disabled).value;
              e.dispatchEvent(new Event('change'));
            });
          if (kind === 'clip')
            await s.page.$eval('#clips', e => {
              e.value = [...e.options].find(o => o.value !== e.value).value;
              e.dispatchEvent(new Event('change'));
            });
          if (kind === 'mode') await s.page.$eval('[data-mode="parts"]', e => e.click());
          if (kind === 'pose') await s.page.$eval('#poseMode', e => e.click());
          if (kind === 'time')
            await s.page.$eval('#time', e => {
              e.value = String(+e.max - +e.value > +e.max / 2 ? +e.max : 0);
              e.dispatchEvent(new Event('input'));
            });
          if (kind === 'escape') await s.page.keyboard.press('Escape');
          await s.settle();
          await s.page.mouse.up();
          await s.settle();
          empty(await s.save());
        }),
      );
    await test(
      'B01',
      'restricted curved channel offsets every key',
      async () => {
        const data = setup();
        data.clip.channels[rt].whole = true;
        data.clip.tracks[bn].rotate[0].curve = 'stepped';
        await scene({ data, time: 1 }, async s => {
          const f = s.page.locator('[data-field="旋转 / °"]');
          await s.field('旋转 / °', Number(await f.inputValue()) + 3);
          const d = await s.save();
          assert.ok(!Array.isArray(d.keys.wait[rt]));
          for (const [i, v] of Object.entries(d.keys.wait[rt]))
            near(v, data.clip.channels[rt].values[Number(i)] + 3);
        });
      },
      true,
    );
    await test('B01', 'dense inspector existing sample', () =>
      scene({ token: fixture.dense }, async s => {
        const tok = fixture.dense,
          h = await s.handle(),
          v = at(s.clip, tok, h.time) + 5;
        await s.field('旋转 / °', v);
        const d = await s.save();
        near(at(s.clip, tok, h.time, d), v);
        report.drafts.dense = d;
      }),
    );
    await test('B01', 'whole inspector shifts every key equally', () =>
      scene({ token: fixture.whole, time: fixture.clip.duration / 2 }, async s => {
        const tok = fixture.whole,
          ch = s.clip.channels[tok],
          name = tok.endsWith('/value')
            ? '旋转 / °'
            : '位移 ' + tok.split('/').at(-1).toUpperCase();
        const field = s.page.locator('[data-field="' + name + '"]'),
          v = Number(await field.inputValue()) + 4;
        await s.field(name, v);
        const d = await s.save(),
          ks = keysOf(s.clip, tok, d);
        assert.ok(!Array.isArray(d.keys.wait[tok]));
        ks.forEach(([t, v], i) => {
          near(t, ch.times[i], 1e-7);
          near(v, ch.values[i] + 4);
        });
        report.drafts.whole = d;
      }),
    );
  } finally {
    await browser.close();
  }
  for (const g of [...new Set(report.cases.map(c => c.group))]) {
    const cases = report.cases.filter(c => c.group === g);
    report.checks[g] = {
      ok: cases.every(c => c.ok),
      passed: cases.filter(c => c.ok).length,
      total: cases.length,
    };
  }
  fs.writeFileSync(path.join(out, 'browser.json'), JSON.stringify(report, null, 2));
  if (report.errors.length || report.cases.some(c => !c.ok)) process.exitCode = 1;
})().catch(e => {
  report.errors.push(e.stack);
  fs.writeFileSync(path.join(out, 'browser.json'), JSON.stringify(report, null, 2));
  console.error(e);
  process.exitCode = 1;
});
