const labelMode = { keys: '可逐键', whole: '仅整轨偏移', locked: '只读', absent: '无绑定' };
const reasons = {
  'no-binding': '此动作没有对应原生通道',
  'protected-part': '本骨或子骨影响受保护部件',
  'projection-only': '由三维／四元数投影得到，不能独立写回',
  'nonplanar-chain': '本骨或祖先存在非平面变换',
  'zero-setup-scale': '基准缩放为零，倍率不可逆',
  'no-keys': '原映射没有可编辑关键帧',
  unmapped: '此通道不在可逆写回范围内',
  constant: 'Unity 常量存储，不能逐键造波',
  'curve-constraint': '原有曲线／阶梯约束，只允许等量偏移',
};
export function actionSummary(rows) {
  const count = Object.fromEntries(Object.keys(labelMode).map(k => [k, 0]));
  for (const { mode } of rows) count[mode]++;
  return Object.entries(count).filter(([, n]) => n).map(([k, n]) => labelMode[k] + ' ' + n).join(' · ');
}
export function actionRow({ mode, reasons: why }) {
  return [labelMode[mode], why.map(k => reasons[k] ?? k).join('；')];
}

// Parked/collapsed variants can be far outside the drawing. Use only vertices of
// noncollapsed triangles for framing, while keeping all matched vertices in metrics.
function framingRows(parts, bones) {
  const rows = [];
  for (const { xy, tr } of parts) {
    const projected = [];
    for (let i = 0; i < tr.length; i += 3) {
      const a = 2 * tr[i], b = 2 * tr[i + 1], c = 2 * tr[i + 2];
      const area = (xy[b] - xy[a]) * (xy[c + 1] - xy[a + 1]) - (xy[b + 1] - xy[a + 1]) * (xy[c] - xy[a]);
      if (Math.abs(area) > 1e-4)
        projected.push(xy[a], xy[a + 1], xy[b], xy[b + 1], xy[c], xy[c + 1]);
    }
    if (projected.length) rows.push({ xy: projected });
  }
  if (!rows.length)
    return bones.filter(Boolean).map(b => ({ xy: [b[4] - 25, b[5] - 25, b[4] + 25, b[5] + 25] }));
  return rows;
}
function mark(ctx, map, bone) {
  if (!bone) return;
  const [x, y] = map(bone[4], bone[5]);
  const n = Math.hypot(bone[0], bone[2]);
  ctx.strokeStyle = '#ffc66a';
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.arc(x, y, 5, 0, Math.PI * 2);
  ctx.stroke();
  if (n > 1e-8) {
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(x + 21 * bone[0] / n, y - 21 * bone[2] / n);
    ctx.stroke();
  }
}
export function drawPosePair({ canvases, editor, native, bones, fit, draw, overrides = {}, focus = '' }) {
  const pairs = [], issues = {}, partMax = {};
  for (const r of editor) {
    if (!Object.hasOwn(native, r.name)) continue;
    if (r.xy.length !== native[r.name].length) { issues[r.name] = '配对顶点数量不一致'; continue; }
    pairs.push([r, { ...r, ...overrides[r.name], xy: native[r.name] }]);
  }
  let vertices = 0, sum = 0, max = 0, worstPart = '';
  for (const [a, b] of pairs) {
    partMax[a.name] = 0;
    if (Math.abs((a.opacity ?? 1)-(b.opacity ?? 1))>1e-4) issues[a.name]='编辑器与原生显示强度不同';
    for (let i = 0; i < a.xy.length; i += 2) {
      const d = Math.hypot(b.xy[i] - a.xy[i], b.xy[i + 1] - a.xy[i + 1]);
      if (!Number.isFinite(d)) throw Error('候选部件包含无效坐标：' + a.name);
      sum += d * d;
      vertices++;
      partMax[a.name] = Math.max(partMax[a.name], d);
      if (d > max) [max, worstPart] = [d, a.name];
    }
  }
  const rows = [pairs.map(([a]) => a), pairs.map(([, b]) => b)];
  const { width, height } = canvases[0];
  const local = focus && pairs.find(([r]) => r.name === focus);
  const camera = fit(framingRows(local || rows.flat(), bones), width, height);
  if (local) {
    // Leave surrounding art visible, including when an accessory is only a few pixels wide.
    const scale = Math.min(camera.s * 0.72, width / 64);
    camera.x = width / 2 + (camera.x - width / 2) * scale / camera.s;
    camera.y = height / 2 + (camera.y - height / 2) * scale / camera.s;
    camera.s = scale;
  }
  const map = (x, y) => [camera.x + camera.s * x, camera.y - camera.s * y];
  for (let i = 0; i < canvases.length; i++) {
    const ctx = canvases[i].getContext('2d');
    ctx.clearRect(0, 0, width, height);
    draw(rows[i], ctx, map, camera);
    mark(ctx, map, bones[i]);
  }
  return { matched: pairs.length, vertices, max, rms: vertices ? Math.sqrt(sum / vertices) : 0, worstPart, partMax, issues, camera };
}
