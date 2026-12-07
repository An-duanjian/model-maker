// Exported Bezier controls are absolute time/value coordinates, including split XY controls.
export function transferSample(keys, time, field, fallback) {
  if (!keys?.length || time < (keys[0].time || 0)) return fallback;
  let lo = 0,
    hi = keys.length - 1;
  while (lo < hi) {
    const m = (lo + hi + 1) >> 1;
    if ((keys[m].time || 0) <= time) lo = m;
    else hi = m - 1;
  }
  const a = keys[lo],
    b = keys[lo + 1],
    v = a[field] ?? fallback;
  if (!b || a.curve === 'stepped') return v;
  const av = a.time || 0,
    bv = b.time || 0,
    end = b[field] ?? fallback;
  if (!a.curve) return v + ((end - v) * (time - av)) / (bv - av);
  const offset = a.curve.length === 8 && field === 'y' ? 4 : 0;
  const [x1, y1, x2, y2] = a.curve.slice(offset, offset + 4);
  let l = 0,
    r = 1;
  const cubic = (p, q, s, t, u) =>
    (1 - u) ** 3 * p + 3 * (1 - u) ** 2 * u * q + 3 * (1 - u) * u * u * s + u ** 3 * t;
  for (let n = 0; n < 40; n++) {
    const u = (l + r) / 2;
    if (cubic(av, x1, x2, bv, u) < time) l = u;
    else r = u;
  }
  return cubic(v, y1, y2, end, (l + r) / 2);
}
// Curve transfer math. No DOM or writable editor state lives in this module.
const EPS = 1e-7;
const fail = message => {
  throw Error(message);
};
const finite = n => Number.isFinite(n) && Math.abs(n) < 1e10;
const rad = Math.PI / 180;
export function mirrorCandidates(bones, name) {
  const short = s => s.replace(/^b\d+_/, '');
  const parts = short(name).split('_'),
    sides = parts.filter(s => s === 'L' || s === 'R');
  if (sides.length !== 1) return [];
  const wanted = parts.map(s => (s === 'L' ? 'R' : s === 'R' ? 'L' : s)).join('_');
  return bones.filter(b => short(b.name) === wanted).map(b => b.name);
}
export function inverse(q) {
  const [a, b, c, d] = q,
    det = a * d - b * c,
    size = Math.max(...q.slice(0, 4).map(Math.abs));
  if (!q.slice(0, 4).every(finite) || size < 1e-8 || Math.abs(det) <= 1e-8 * size * size)
    fail('父级或骨骼坐标接近奇异，无法可靠镜像');
  return [d / det, -b / det, -c / det, a / det];
}
const mul = (a, b) => [
  a[0] * b[0] + a[1] * b[2],
  a[0] * b[1] + a[1] * b[3],
  a[2] * b[0] + a[3] * b[2],
  a[2] * b[1] + a[3] * b[3],
];
const vec = (q, v) => [q[0] * v[0] + q[1] * v[1], q[2] * v[0] + q[3] * v[1]];
// Continuous argument preserves turns under reflected and non-uniform parent transforms.
export function basisAngle(q, angle) {
  inverse(q);
  const turns = Math.floor((angle + 180) / 360),
    rem = angle - turns * 360;
  const [x, y] = vec(q, [Math.cos(rem * rad), Math.sin(rem * rad)]);
  const sign = Math.sign(q[0] * q[3] - q[1] * q[2]);
  const relative =
    Math.abs(rem + 180) < 1e-9
      ? -180 * sign
      : Math.atan2(q[0] * y - q[2] * x, q[0] * x + q[2] * y) / rad;
  return Math.atan2(q[2], q[0]) / rad + relative + sign * turns * 360;
}
export function mirrorDelta(kind, delta, source, target) {
  const a = source.parent,
    b = target.parent,
    bi = inverse(b);
  inverse(a);
  if (kind === 'translate') return vec(bi, vec([-1, 0, 0, 1], vec(a, delta)));
  if (kind === 'rotate') {
    if (!finite(source.angle) || !finite(target.angle)) fail('旋转方向不可用（X 缩放接近零）');
    const change = -(basisAngle(a, source.angle + delta[0]) - basisAngle(a, source.angle));
    const old = basisAngle(b, target.angle);
    return [basisAngle(bi, old + change) - basisAngle(bi, old)];
  }
  if (kind === 'scale') {
    const m = mul(inverse(target.basis), mul([-1, 0, 0, 1], source.basis));
    const tensor = mul(mul(m, [delta[0], 0, 0, delta[1]]), inverse(m));
    if (
      Math.max(Math.abs(tensor[1]), Math.abs(tensor[2])) >
      1e-6 * (1 + Math.max(...delta.map(Math.abs)))
    )
      fail('此非等比缩放的镜像需要剪切通道，请改用本地曲线复制');
    return [tensor[0], tensor[3]];
  }
  fail('此通道类型不支持镜像');
}
export function atKeys(keys, time) {
  if (time <= keys[0][0]) return keys[0][1];
  let lo = 0,
    hi = keys.length - 1;
  while (lo < hi) {
    const m = (lo + hi + 1) >> 1;
    if (keys[m][0] <= time) lo = m;
    else hi = m - 1;
  }
  const a = keys[lo],
    b = keys[lo + 1];
  return b ? a[1] + ((b[1] - a[1]) * (time - a[0])) / (b[0] - a[0]) : a[1];
}
const unique = values => values.sort((a, b) => a - b).filter((v, i, a) => !i || v - a[i - 1] > EPS);
export function planTransfer({
  source,
  target,
  token,
  targetBone,
  mode,
  timing,
  value,
  frame,
  knots = [],
}) {
  const [bone, kind, axis] = token.split('/'),
    targetToken = targetBone + '/' + kind + '/' + axis;
  const sc = source.channels[token],
    tc = target.channels[targetToken];
  if (!sc || !tc) fail('源或目标通道不可编辑／已锁定');
  if (!['copy', 'mirror'].includes(mode) || !['fit', 'seconds'].includes(timing))
    fail('未知复制方式');
  const sa = sc.times[0],
    sb = sc.times.at(-1),
    ta = tc.times[0],
    tb = tc.times.at(-1);
  if (!(sb > sa && tb > ta && finite(target.sampleRate) && target.sampleRate > 0))
    fail('通道时间范围无效');
  if (timing === 'seconds' && (Math.abs(sa - ta) > EPS || Math.abs(sb - tb) > EPS))
    fail('保留秒数要求首尾时间一致，请选择按首尾比例适配');
  const toSource = t => (timing === 'seconds' ? t : sa + ((t - ta) * (sb - sa)) / (tb - ta));
  const toTarget = t => (timing === 'seconds' ? t : ta + ((t - sa) * (tb - ta)) / (sb - sa));
  const times = [ta, tb, ...tc.times];
  for (let f = Math.ceil(ta * target.sampleRate); f / target.sampleRate < tb - EPS; f++) {
    const t = f / target.sampleRate;
    if (!tc.times.some(old => Math.abs(old - t) <= 1e-6)) times.push(t);
    if (times.length > 20000) fail('通道过长，请缩短动作后复制（最多 20000 个采样点）');
  }
  const grid = unique(times),
    probes = unique([
      ...grid,
      ...grid.slice(1).map((t, i) => (t + grid[i]) / 2),
      ...knots.filter(t => t >= sa && t <= sb).map(toTarget),
    ]);
  const axes = mode === 'mirror' && kind !== 'rotate' ? ['x', 'y'] : [axis];
  const tokens = axes.map(a => targetBone + '/' + kind + '/' + a);
  const valuesAt = t => {
    const s = toSource(t);
    if (mode === 'copy') return [value('source', token, s, false)];
    const deltas = axes.map(
      a =>
        value('source', bone + '/' + kind + '/' + a, s, false) -
        value('source', bone + '/' + kind + '/' + a, s, true),
    );
    const [sf, tf] = frame(s, t);
    return mirrorDelta(kind, deltas, sf, tf).map((d, i) => value('target', tokens[i], t, true) + d);
  };
  const sampled = probes.map(t => [t, valuesAt(t)]);
  if (sampled.some(([, vs]) => vs.some(v => !finite(v)))) fail('转换结果包含无效或过大的数值');
  if (
    mode === 'mirror' &&
    !sampled.some(([t, vs]) =>
      vs.some((v, i) => Math.abs(v - value('target', tokens[i], t, true)) > 1e-8),
    )
  )
    fail('源通道没有可镜像的草稿改动');
  const lists = [],
    notes = [];
  let maxBetweenFrameError = 0;
  for (let i = 0; i < tokens.length; i++) {
    const tok = tokens[i],
      ch = target.channels[tok];
    const affected = sampled.some(
      ([t, vs]) => Math.abs(vs[i] - value('target', tok, t, true)) > 1e-8,
    );
    if (!ch) {
      if (affected) fail('镜像需要目标 ' + axes[i].toUpperCase() + ' 通道，但该通道不存在或已锁定');
      continue;
    }
    if (Math.abs(ch.times[0] - ta) > EPS || Math.abs(ch.times.at(-1) - tb) > EPS)
      fail('联动通道的首尾时间不同，无法原子复制');
    if (mode === 'mirror' && !affected) continue;
    if (sampled.every(([t, vs]) => Math.abs(vs[i] - value('target', tok, t, false)) <= 1e-8))
      continue;
    let keys;
    if (ch.whole) {
      const d = sampled[0][1][i] - value('target', tok, probes[0], true);
      if (sampled.some(([t, vs]) => Math.abs(vs[i] - value('target', tok, t, true) - d) > 1e-5))
        fail('目标 ' + axes[i] + ' 通道仅支持整条等量偏移，转换后的差量不是常数');
      keys = ch.times.map((t, n) => [t, ch.values[n] + d]);
      const [bn, kind, axis] = tok.split('/'),
        tr = target.tracks?.[bn] ?? {},
        split = tr[kind + axis],
        field = split ? 'value' : axis;
      const original = split ?? tr[kind];
      if (original) {
        const candidate = original.map((k, n) => ({ ...k, [field]: keys[n][1] }));
        if (
          sampled.some(
            ([t, vs]) =>
              Math.abs(transferSample(candidate, t, field, kind === 'scale' ? 1 : 0) - vs[i]) >
              1e-5,
          )
        )
          fail('目标曲线控制点无法保留转换结果，请选择非整条通道');
      }
      notes.push(axes[i] + '：保留原时间与控制点，等量更新键值');
    } else {
      keys = grid.map(t => [t, valuesAt(t)[i]]);
      const deviation = Math.max(...sampled.map(([t, vs]) => Math.abs(atKeys(keys, t) - vs[i])));
      maxBetweenFrameError = Math.max(maxBetweenFrameError, deviation);
      notes.push(axes[i] + '：' + keys.length + ' 点，目标动作整帧采样');
    }
    lists.push([tok, keys]);
  }
  return { lists, notes, range: [ta, tb], sourceRange: [sa, sb], maxBetweenFrameError };
}
