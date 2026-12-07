const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const raster = (w, h, at) => ({
  w,
  h,
  alpha: Uint8Array.from({ length: w * h }, (_, i) => at(i % w, Math.floor(i / w))),
});
const fixtures = {
  'curved-strand': raster(
    110,
    72,
    (x, y) =>
      +(y >= 2 && y < 70 && Math.abs(x - 40 - Math.round(16 * Math.sin(y / 19))) <= 1) * 255,
  ),
  'ring-and-strap': raster(96, 72, (x, y) =>
    (x >= 3 && x < 6 && y >= 3 && y <= 68) ||
    (x > 20 && x < 55 && y > 8 && y < 62 && !(x > 30 && x < 45 && y > 20 && y < 50))
      ? 255
      : 0,
  ),
  'thin-threshold': raster(12, 8, (x, y) =>
    x === 2 ? 8 : x === 3 && y < 4 ? 7 : x === y + 4 ? 10 : 0,
  ),
  'diagonal-corners': raster(6, 4, (x, y) => +(x === y) * 255),
  'one-pixel-hole': raster(8, 8, (x, y) => (x === 4 && y === 4 ? 0 : 255)),
  'edge-pixel': raster(7, 5, (x, y) => (x === 6 && y === 4 ? 8 : 0)),
  solid: raster(23, 18, () => 8),
};

function checkGeometry(mesh, raster, threshold = 8) {
  const { w, h, alpha } = raster,
    { uv, xy, tr, edges } = mesh;
  const point = i => [uv[2 * i] * w, uv[2 * i + 1] * h];
  const edge = ([x, y], [X, Y], a, b) => (X - x) * (b - y) - (Y - y) * (a - x);
  const seen = new Map(),
    tris = [];
  assert.equal(uv.length, xy.length);
  assert.ok(uv.every(v => v >= 0 && v <= 1));
  for (let i = 0; i < uv.length; i += 2) {
    assert.equal(xy[i], (uv[i] - 0.5) * 40);
    assert.equal(xy[i + 1], ((0.5 - uv[i + 1]) * 40 * h) / w);
  }
  for (let j = 0; j < tr.length; j += 3) {
    const ids = tr.slice(j, j + 3),
      pts = ids.map(point);
    assert.ok(ids.every(i => Number.isInteger(i) && i >= 0 && i < uv.length / 2));
    const [a, b, c] = pts;
    assert.ok(edge(a, b, ...c) < -1e-8, 'degenerate or backwards face');
    tris.push(pts);
    for (let k = 0; k < 3; k++) {
      const a = ids[k],
        b = ids[(k + 1) % 3],
        key = [Math.min(a, b), Math.max(a, b)].join(':');
      const group = seen.get(key) || [];
      group.push([a, b]);
      assert.ok(group.length < 3);
      if (group.length === 2) assert.deepEqual(group[0], [b, a]);
      seen.set(key, group);
    }
  }
  assert.deepEqual(
    edges.map(e => e.join(':')).sort(),
    [...seen.values()]
      .filter(g => g.length === 1)
      .map(([e]) => e.join(':'))
      .sort(),
  );
  let missed = 0,
    extra = 0;
  for (let y = 0; y < h; y++)
    for (let x = 0; x < w; x++) {
      let inside = 0,
        strict = 0;
      for (const [a, b, c] of tris) {
        const d = Math.max(
          edge(a, b, x + 0.5, y + 0.5),
          edge(b, c, x + 0.5, y + 0.5),
          edge(c, a, x + 0.5, y + 0.5),
        );
        if (d <= 1e-8) inside++;
        if (d < -1e-8) strict++;
      }
      assert.ok(strict <= 1, 'overlapping faces');
      if (alpha[y * w + x] >= threshold && !inside) missed++;
      if (alpha[y * w + x] < threshold && inside) extra++;
    }
  return { verts: uv.length / 2, tris: tr.length / 3, missed, extra };
}

async function main() {
  const js = fs.readFileSync(path.join(__dirname, '../battle_assets/studio-v4/part_author.js'));
  const { alphaContourMesh: mesh } = await import(
    'data:text/javascript;base64,' + js.toString('base64')
  );
  const results = {};
  for (const [name, input] of Object.entries(fixtures)) {
    const { alpha, w, h } = input;
    const first = mesh(alpha, w, h, 8, 'adaptive');
    assert.deepEqual(mesh(alpha, w, h, 8, 'adaptive'), first);
    const adaptive = checkGeometry(first, input);
    assert.equal(adaptive.missed + adaptive.extra, 0, name);
    if (['ring-and-strap', 'one-pixel-hole', 'diagonal-corners'].includes(name))
      assert.equal(first.manual, null);
    if (name === 'solid') assert.ok(first.full && first.manual && adaptive.tris === 2);
    results[name] = adaptive;
  }
  const compare = (name, detail) => {
    const input = fixtures[name];
    return checkGeometry(mesh(input.alpha, input.w, input.h, 8, detail), input);
  };
  results['curved-strand-normal'] = compare('curved-strand', 'normal');
  results['curved-strand-exact'] = compare('curved-strand', 'exact');
  results['ring-and-strap-normal'] = compare('ring-and-strap', 'normal');
  assert.ok(results['curved-strand-normal'].missed > 0);
  assert.ok(results['curved-strand'].tris < results['curved-strand-exact'].tris);
  assert.ok(results['ring-and-strap'].tris < results['ring-and-strap-normal'].tris);
  const transposed = raster(
    fixtures['ring-and-strap'].h,
    fixtures['ring-and-strap'].w,
    (y, x) => fixtures['ring-and-strap'].alpha[y * 96 + x],
  );
  assert.equal(
    checkGeometry(mesh(transposed.alpha, transposed.w, transposed.h, 8, 'adaptive'), transposed)
      .tris,
    results['ring-and-strap'].tris,
  );
  assert.throws(() => mesh(new Uint8Array(16), 4, 4, 8, 'adaptive'), /没有可见像素/);
  assert.throws(() => mesh(new Uint8Array(16), 4, 4, 0, 'adaptive'), /无效的描边参数/);
  const busy = raster(320, 320, (x, y) => +((x + y) % 2 !== 0) * 255);
  assert.throws(() => mesh(busy.alpha, busy.w, busy.h, 8, 'adaptive'), /轮廓过于复杂/);
  assert.ok(mesh(busy.alpha, busy.w, busy.h, 8, 'coarse').tr.length > 0);

  let seed = 131;
  const rand = () => (seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0);
  for (let i = 0; i < 320; i++) {
    const w = 5 + (rand() % 13),
      h = 4 + (rand() % 11),
      density = (i % 87) + 10;
    const input = raster(w, h, (x, y) =>
      (rand() >>> 12) % 100 < density || (x === 0 && y === 0) ? 8 + (rand() % 248) : rand() % 8,
    );
    const stats = checkGeometry(mesh(input.alpha, w, h, 8, 'adaptive'), input);
    assert.equal(stats.missed + stats.extra, 0, 'generated raster ' + i);
  }
  console.log(JSON.stringify({ ok: true, randomized: 320, results }, null, 2));
}
main().catch(e => {
  console.error(e);
  process.exitCode = 1;
});
