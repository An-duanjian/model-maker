/* Pure math and conversion guards, independent world-vector and angle oracles. */
const fs = require('fs'),
  path = require('path'),
  assert = require('assert/strict');
(async () => {
  const src = fs.readFileSync(
    path.join(__dirname, '../battle_assets/studio-v4/key_transfer.js'),
    'utf8',
  );
  const m = await import('data:text/javascript;base64,' + Buffer.from(src).toString('base64'));
  const checks = {},
    check = (n, f) => {
      f();
      checks[n] = true;
    },
    near = (a, b, e = 1e-7) => assert.ok(Math.abs(a - b) < e, a + ' != ' + b);
  const I = [1, 0, 0, 1],
    rot = d => {
      let c = Math.cos((d * Math.PI) / 180),
        s = Math.sin((d * Math.PI) / 180);
      return [c, -s, s, c];
    };
  const vec = (q, v) => [q[0] * v[0] + q[1] * v[1], q[2] * v[0] + q[3] * v[1]];
  const norm = v => {
    let l = Math.hypot(...v);
    return v.map(x => x / l);
  };
  const direction = (q, d) =>
    norm(vec(q, [Math.cos((d * Math.PI) / 180), Math.sin((d * Math.PI) / 180)]));
  const angle = v => (Math.atan2(v[1], v[0]) * 180) / Math.PI;
  const wrap = d => ((((d + 180) % 360) + 360) % 360) - 180;
  const frame = (parent = I, angle = 0, basis = parent) => ({ parent, angle, basis });
  check('unique-side-name-with-different-prefix', () =>
    assert.deepEqual(m.mirrorCandidates([{ name: 'b0039_joint_R_A' }], 'b0025_joint_L_A'), [
      'b0039_joint_R_A',
    ]),
  );
  check('missing-not-guessed', () =>
    assert.deepEqual(m.mirrorCandidates([{ name: 'joint_R_B' }], 'joint_L_A'), []),
  );
  check('ambiguous-pair-reported', () =>
    assert.equal(
      m.mirrorCandidates([{ name: 'b1_arm_R' }, { name: 'b2_arm_R' }], 'b0_arm_L').length,
      2,
    ),
  );
  check('embedded-side-not-a-token', () =>
    assert.deepEqual(m.mirrorCandidates([{ name: 'ROOT' }], 'LOOT'), []),
  );
  check('translation-model-reflection', () => {
    const a = [2, -0.4, 0.8, 0.7],
      b = [-1, 0.3, 0.2, 2],
      d = [3, -4];
    const r = m.mirrorDelta('translate', d, frame(a), frame(b));
    const s = vec(a, d),
      t = vec(b, r);
    near(t[0], -s[0]);
    near(t[1], s[1]);
  });
  check('translation-involution', () => {
    const a = rot(63),
      b = [-1, 0, 0, 2],
      d = [6, 2];
    const r = m.mirrorDelta('translate', d, frame(a), frame(b));
    m.mirrorDelta('translate', r, frame(b), frame(a)).forEach((v, i) => near(v, d[i]));
  });
  check('rotation-simple-and-turns', () =>
    [-1080, -540, -181, -180, 0, 179, 180, 540, 1080].forEach(d =>
      near(m.mirrorDelta('rotate', [d], frame(), frame())[0], -d),
    ),
  );
  check('rotation-world-angle-with-nonuniform-parents', () => {
    for (const d of [-190, -37, 42, 179, 370]) {
      const a = [2, -0.7, 0.4, 0.8],
        b = [-0.8, 0.3, 0.2, 1.6],
        sa = 173,
        ta = -121;
      const r = m.mirrorDelta('rotate', [d], frame(a, sa), frame(b, ta))[0];
      near(
        wrap(
          angle(direction(a, sa + d)) -
            angle(direction(a, sa)) +
            angle(direction(b, ta + r)) -
            angle(direction(b, ta)),
        ),
        0,
      );
    }
  });
  check('rotation-roundtrip-preserves-winding', () => {
    for (const d of [-900, -180, 45, 180, 720]) {
      const a = frame([2, 0.2, -0.1, 0.8], 130),
        b = frame([-1, 0.3, 0.1, 2], -100);
      const r = m.mirrorDelta('rotate', [d], a, b);
      near(m.mirrorDelta('rotate', r, b, a)[0], d);
    }
  });
  check('singular-parent-rejected', () =>
    assert.throws(() => m.mirrorDelta('translate', [1, 2], frame([1, 1, 1, 1]), frame()), /奇异/),
  );
  check('near-zero-parent-rejected', () =>
    assert.throws(() => m.inverse([1e-10, 0, 0, 1e-10]), /奇异/),
  );
  check('zero-rotation-axis-rejected', () =>
    assert.throws(() => m.mirrorDelta('rotate', [1], frame(I, NaN), frame()), /方向/),
  );
  check('scale-uniform-through-rotated-bases', () =>
    m
      .mirrorDelta('scale', [0.2, 0.2], frame(I, 0, rot(35)), frame(I, 0, rot(-17)))
      .forEach(v => near(v, 0.2)),
  );
  check('scale-axis-swap', () => {
    let r = m.mirrorDelta('scale', [0.2, 0.7], frame(), frame(I, 0, rot(90)));
    near(r[0], 0.7);
    near(r[1], 0.2);
  });
  check('scale-requiring-shear-rejected', () =>
    assert.throws(() => m.mirrorDelta('scale', [0.2, 0], frame(), frame(I, 0, rot(35))), /剪切/),
  );
  check('bezier-absolute-controls', () => {
    let k = [
      { time: 0, value: 0, curve: [0.25, 0, 0.75, 1] },
      { time: 1, value: 1 },
    ];
    near(m.transferSample(k, 0.5, 'value', 0), 0.5);
    assert.ok(m.transferSample(k, 0.25, 'value', 0) < 0.25);
  });
  check('split-xy-bezier-controls', () => {
    let k = [
      { time: 0, x: 0, y: 1, curve: [0.25, 0, 0.75, 1, 0.25, 1, 0.75, 0] },
      { time: 1, x: 1, y: 0 },
    ];
    near(m.transferSample(k, 0.25, 'x', 0) + m.transferSample(k, 0.25, 'y', 1), 1);
  });
  check('stepped-and-before-first', () => {
    let k = [
      { time: 1, value: 4, curve: 'stepped' },
      { time: 2, value: 9 },
    ];
    near(m.transferSample(k, 0.5, 'value', 0), 0);
    near(m.transferSample(k, 1.9, 'value', 0), 4);
  });
  const make = (kind = 'rotate', whole = false, rate = 30, end = 1) => ({
    sampleRate: rate,
    channels: Object.fromEntries(
      (kind === 'rotate' ? ['value'] : ['x', 'y']).map(axis => [
        'B/' + kind + '/' + axis,
        { times: [0, end], values: [kind === 'scale' ? 1 : 0, kind === 'scale' ? 1 : 0], whole },
      ]),
    ),
  });
  const basic = {
    source: make(),
    target: make(),
    token: 'B/rotate/value',
    targetBone: 'B',
    mode: 'copy',
    timing: 'fit',
    value: (side, tok, t, original) => (side === 'source' && !original ? t * 10 : 0),
    frame: () => [frame(), frame()],
  };
  check('copy-resamples-target-fps-and-keeps-endpoints', () => {
    const p = m.planTransfer({ ...basic, target: make('rotate', false, 24, 2) });
    assert.equal(p.lists[0][1].length, 49);
    near(p.lists[0][1][24][1], 5);
    near(p.lists[0][1].at(-1)[0], 2);
  });
  check('seconds-range-mismatch-rejected', () =>
    assert.throws(
      () => m.planTransfer({ ...basic, target: make('rotate', false, 30, 2), timing: 'seconds' }),
      /首尾时间一致/,
    ),
  );
  check('missing-target-channel-rejected', () =>
    assert.throws(() => m.planTransfer({ ...basic, target: { ...make(), channels: {} } }), /锁定/),
  );
  check('whole-variable-rejected', () =>
    assert.throws(() => m.planTransfer({ ...basic, target: make('rotate', true) }), /不是常数/),
  );
  check('whole-constant-accepted', () => {
    const p = m.planTransfer({
      ...basic,
      target: make('rotate', true),
      value: (side, tok, t, o) => (side === 'source' && !o ? 3 : 0),
    });
    assert.deepEqual(p.lists[0][1], [
      [0, 3],
      [1, 3],
    ]);
  });
  check('whole-bezier-candidate-guard', () => {
    const target = make('rotate', true);
    target.tracks = {
      B: {
        rotate: [
          { time: 0, value: 0, curve: [0.2, 0, 0.8, 0] },
          { time: 1, value: 0 },
        ],
      },
    };
    assert.throws(
      () =>
        m.planTransfer({
          ...basic,
          target,
          value: (side, tok, t, o) => (side === 'source' && !o ? 3 : 0),
        }),
      /控制点/,
    );
  });
  check('same-curve-no-op', () =>
    assert.equal(m.planTransfer({ ...basic, value: () => 0 }).lists.length, 0),
  );
  check('mirror-zero-edit-rejected', () =>
    assert.throws(() => m.planTransfer({ ...basic, mode: 'mirror', value: () => 0 }), /没有可镜像/),
  );
  check('mirror-translation-missing-axis-atomic-rejection', () => {
    let target = make('translate');
    delete target.channels['B/translate/y'];
    assert.throws(
      () =>
        m.planTransfer({
          ...basic,
          source: make('translate'),
          target,
          token: 'B/translate/x',
          mode: 'mirror',
          value: (s, tok, t, o) => (s === 'source' && !o && tok.endsWith('/x') ? 1 : 0),
          frame: () => [frame(rot(45)), frame()],
        }),
      /Y 通道/,
    );
  });
  check('mirror-both-axes-one-plan', () => {
    let p = m.planTransfer({
      ...basic,
      source: make('translate'),
      target: make('translate'),
      token: 'B/translate/x',
      mode: 'mirror',
      value: (s, tok, t, o) => (s === 'source' && !o ? (tok.endsWith('/x') ? 2 : 3) : 0),
    });
    assert.equal(p.lists.length, 2);
    near(p.lists[0][1][0][1], -2);
    near(p.lists[1][1][0][1], 3);
  });
  check('target-existing-draft-replaced-from-original', () => {
    const p = m.planTransfer({
      ...basic,
      mode: 'mirror',
      value: (s, tok, t, o) => (s === 'source' ? (o ? 2 : 5) : o ? 10 : 100),
    });
    near(p.lists[0][1][0][1], 7);
  });
  check('input-objects-unchanged', () => {
    const before = JSON.stringify(basic);
    m.planTransfer(basic);
    assert.equal(JSON.stringify(basic), before);
  });
  check('nonfinite-result-rejected', () =>
    assert.throws(() => m.planTransfer({ ...basic, value: () => Infinity }), /无效/),
  );
  console.log(JSON.stringify({ ok: true, checks }, null, 2));
})().catch(e => {
  console.error(e);
  process.exitCode = 1;
});
