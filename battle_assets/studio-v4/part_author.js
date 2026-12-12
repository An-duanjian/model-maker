// All projections use the part's own cropped UVs (canvas Y down). Store only
// mesh-relative UVs + a barycentric pivot, never a screen/pixel position.
const tag = (name, attrs = {}) => Object.assign(document.createElement(name), attrs);
const suffix = n => n.split('_').at(-1);
const sub = (a, b) => [a[0] - b[0], a[1] - b[1]],
  cross = ([x, y], [u, v]) => x * v - y * u;
function corners(xy, tr, j) {
  return tr.slice(j, j + 3).map(i => [xy[2 * i], xy[2 * i + 1]]);
}
export function locate(xy, tr, x, y) {
  for (let j = tr.length - 3; j >= 0; j -= 3) {
    const [a, b, c] = corners(xy, tr, j),
      u = sub(b, a),
      v = sub(c, a),
      q = sub([x, y], a),
      d = cross(u, v);
    if (Math.abs(d) < 1e-10) continue;
    const s = cross(q, v) / d,
      t = cross(u, q) / d,
      bary = [1 - s - t, s, t];
    if (bary.some(n => n < -1e-7)) continue;
    const pos = bary.map(n => Math.max(0, n)),
      sum = pos.reduce((a, b) => a + b);
    return { triangle: j / 3, bary: pos.map(n => n / sum) };
  }
  return null;
}
function pivot(p, hit) {
  const tri = corners(p.newUV, p.triangles, 3 * hit.triangle);
  return [0, 1].map(j => tri.reduce((s, pt, k) => s + pt[j] * hit.bary[k], 0));
}
function defaultHit(p) {
  const mid = locate(p.newUV, p.triangles, 0.5, 0.5);
  if (mid) return mid;
  let best = 0,
    index = -1;
  for (let j = 0; j < p.triangles.length; j += 3) {
    const [a, b, c] = corners(p.newUV, p.triangles, j),
      area = Math.abs(cross(sub(b, a), sub(c, a)));
    if (area > best) {
      best = area;
      index = j / 3;
    }
  }
  return index < 0 ? null : { triangle: index, bary: [1 / 3, 1 / 3, 1 / 3] };
}
export function project(p, hit, widthPct, angle, aspect) {
  const [cx, cy] = pivot(p, hit),
    [, , w, h] = p.crop,
    r = (angle * Math.PI) / 180,
    c = Math.cos(r),
    s = Math.sin(r),
    width = (w * widthPct) / 100,
    uv = [];
  for (let i = 0; i < p.newUV.length; i += 2) {
    const x = (p.newUV[i] - cx) * w,
      y = (p.newUV[i + 1] - cy) * h;
    uv.push(0.5 + (c * x + s * y) / width, 0.5 + (-s * x + c * y) / (width * aspect));
  }
  return uv;
}
// Draw the actual saved projection, including custom UVs created outside the UI.
function paintMesh(g, p, uv, image) {
  for (let j = 0; j < p.triangles.length; j += 3) {
    const [a, b, c] = corners(uv, p.triangles, j),
      [A, B, C] = corners(p.newUV, p.triangles, j),
      u = sub(b, a),
      v = sub(c, a),
      d = cross(u, v);
    if (Math.abs(d) < 1e-12) continue;
    const U = sub(B, A),
      V = sub(C, A),
      xx = (U[0] * v[1] - V[0] * u[1]) / d,
      yx = (U[1] * v[1] - V[1] * u[1]) / d,
      xy = (V[0] * u[0] - U[0] * v[0]) / d,
      yy = (V[1] * u[0] - U[1] * v[0]) / d;
    g.save();
    g.beginPath();
    g.moveTo(...A);
    g.lineTo(...B);
    g.lineTo(...C);
    g.closePath();
    g.clip();
    g.transform(xx, yx, xy, yy, A[0] - xx * a[0] - xy * a[1], A[1] - yx * a[0] - yy * a[1]);
    g.drawImage(image, 0, 0, 1, 1);
    g.restore();
  }
}

// Ear clipping for a simple (possibly concave) outline in normalized image space.
export function triangulate(points) {
  const n = points.length,
    eps = 1e-9;
  if (n < 3 || n > 96) throw Error('轮廓需要 3–96 个点');
  const side = (a, b, c) => cross(sub(b, a), sub(c, a));
  let area = 0;
  for (let i = 0; i < n; i++) {
    const a = points[i],
      b = points[(i + 1) % n];
    area += cross(a, b);
    if (Math.abs(side(points[(i + n - 1) % n], a, b)) < eps)
      throw Error('轮廓上有重叠或共线点，请撤掉多余的点');
    for (let j = i + 2; j < n; j++) {
      if ((j + 1) % n === i) continue;
      const c = points[j],
        d = points[(j + 1) % n];
      if (
        [0, 1].some(
          k =>
            Math.max(a[k], b[k]) + eps < Math.min(c[k], d[k]) ||
            Math.max(c[k], d[k]) + eps < Math.min(a[k], b[k]),
        )
      )
        continue;
      if (side(a, b, c) * side(a, b, d) <= eps * eps && side(c, d, a) * side(c, d, b) <= eps * eps)
        throw Error('轮廓不能自交；请沿外缘依次点选');
    }
  }
  if (Math.abs(area) < eps) throw Error('轮廓面积过小');
  let ring = Array.from({ length: n }, (_, i) => i),
    out = [];
  if (area > 0) ring.reverse();
  while (ring.length > 3) {
    let before = ring.length;
    for (let j = 0; j < before; j++) {
      let a = ring[(j + before - 1) % before],
        b = ring[j],
        c = ring[(j + 1) % before],
        tri = [a, b, c];
      if (side(points[a], points[b], points[c]) >= -eps) continue;
      if (
        ring.some(
          i =>
            !tri.includes(i) &&
            tri.every((v, k) => side(points[v], points[tri[(k + 1) % 3]], points[i]) <= eps),
        )
      )
        continue;
      out.push(...tri);
      ring.splice(j, 1);
      break;
    }
    if (ring.length === before) throw Error('不能划分此轮廓，请移除重叠点');
  }
  return out.concat(ring);
}
export function openAuthor(env) {
  if (document.querySelector('#authorDialog')) return;
  const { pose, D, I, edit } = env,
    old = D.marks?.[edit],
    rigid = D.props?.[edit],
    parts = pose.parts;
  const eligible = parts.filter(
    p =>
      p.inherit &&
      !p.lock &&
      !D.hidden[p.name] &&
      !D.skins[p.name] &&
      !p.ids.some(i => Object.hasOwn(D.vertices[p.mesh] || {}, i)),
  );
  const eligibleByName = new Map(eligible.map(p => [p.name, p]));
  const dialog = tag('dialog', { id: 'authorDialog' });
  dialog.setAttribute('aria-labelledby', 'authorTitle');
  dialog.innerHTML = `<small class="label">部件装配 / 本地草稿</small><h2 id="authorTitle"></h2><div class="au-grid">
 <section><label>绑定方式<select id="auKind"><option value="props">单骨附件 · 发饰、武器</option><option value="marks">表面部件 · 纹样、布贴</option></select></label>
 <label>部件名称<input id="auName" maxlength="96" placeholder="例如：左肩徽记"></label>
 <label>部件素材<input id="auFile" type="file"></label><small id="auFileHelp"></small>
 <label>筛选骨骼 / 底片<input type="search" id="auSearch" placeholder="输入骨名、部位或 p 编号"></label>
 <div id="auRigid"><label>挂接骨骼<select id="auBone"></select></label><div class="au-pair"><label>水平偏移<input id="auX" type="number" step="any" value="0"></label><label>垂直偏移<input id="auY" type="number" step="any" value="0"></label><label>局部旋转 / °<input id="auAngle" type="number" step="any" value="0"></label><label>缩放倍率<input id="auScale" type="number" step="any" value="1" min="0.001" max="100"></label></div></div>
 <div id="auSurface"><label>蒙皮底片<select id="auSource"></select></label><label>覆盖参考层（图案画在它前面）<select id="auOver"></select></label>
 <label>图案定位<select id="auAlign"><option value="free">自由定位 · 点击设置中心</option><option value="fit">贴合整张底片模板</option></select></label>
 <div id="auProject" class="au-pair"><label>图案宽 / 底片宽 %<input id="auWidth" type="number" min="0.1" max="2000" step="any" value="30"></label><label>顺时针旋转 / °<input id="auTurn" type="number" value="0" step="any"></label></div></div>
 <div id="auShape"><label>附件网格<select id="auMesh"><option value="keep">保留素材网格 / PNG 矩形</option><option value="auto">自动沿 PNG 轮廓建网格</option><option value="outline">自绘轮廓 · 点击素材加点</option></select></label><div id="auTrace" hidden><div class="au-pair"><label>透明度阈值（1–255）<input id="auThreshold" type="number" min="1" max="255" step="1" value="8"></label><label>轮廓精度<select id="auDetail"><option value="adaptive">自适应 · 保留细节</option><option value="normal">标准 · 平滑边缘</option><option value="exact">精确 · 逐像素</option><option value="coarse">简化 · 4 像素采样</option></select></label></div><small id="auTraceInfo" role="status"></small><button id="auToManual" type="button" disabled>转成手绘轮廓微调</button></div><label>素材点选工具<select id="auTool"><option value="none">查看</option><option value="pivot">设置旋转挂点</option><option value="vertex">添加轮廓点</option><option value="move">拖动轮廓点</option></select></label><div class="row"><button id="auPop">撤掉末点</button><button id="auResetPivot">还原挂点</button></div></div>
 <button id="auPick">在角色上点选位置…</button></section>
 <section><div id="auFitting" hidden><div class="au-fit-head"><strong>角色试装</strong><small id="auFrameLabel"></small></div>
 <label>参照部件（不改变挂接骨骼）<select id="auRef"></select></label>
 <div class="au-fit-head"><select id="auView" aria-label="试装取景"><option value="local">目标局部</option><option value="whole">角色全身</option><option value="solo">只看参照片</option></select><span class="au-zoom"><button type="button" id="auOut" aria-label="缩小试装视图">−</button><button type="button" id="auZoom" title="重置试装取景">1×</button><button type="button" id="auIn" aria-label="放大试装视图">＋</button></span><label class="au-check"><input id="auShow" type="checkbox" checked>显示附件</label></div>
 <canvas id="auTry" width="640" height="392" aria-label="当前姿态的角色贴图与单骨附件同尺度试装"></canvas><small id="auFitInfo"></small>
 <div class="au-pair"><label>调整旋转<input id="auDial" type="range" min="-180" max="180" step="1"></label><label>调整缩放<input id="auSize" type="range" min="-9.9658" max="6.6439" step="0.01"></label></div>
 <div class="au-fit-head"><button id="auMatch" type="button">与参照片等宽</button><small>按当前帧网格宽度比对</small></div></div>
 <strong id="auCaption"></strong><canvas id="auCanvas" width="480" height="320" aria-label="部件素材与定位预览"></canvas><small id="auLegend"></small>
 <div id="auAnimation"><label>部件效果<select id="auEffect"><option value="static">常显 · 只随底片变形</option><option value="opacity">透明度呼吸 · 从透明到素材原色</option><option value="scale">缩放呼吸 · 围绕定位点</option></select></label><div id="auPulse"><label>呼吸作用范围<select id="auScope"><option value="single">仅参照动作</option><option value="all">全部角色动作</option></select></label><label>参照动作<select id="auClip"></select></label><div class="au-pair"><label>每段呼吸次数<input id="auCycles" type="number" min="1" max="8" step="1" value="1"></label><label><span id="auAmpLabel"></span><input id="auAmp" type="number" min="0" step="any"></label></div></div></div></section></div>
 <p id="auNote" role="status"></p><div class="libraryActions"><button id="auCancel">取消</button><button class="primary" id="auApply">应用到草稿</button></div>`;
  document.body.append(dialog);
  const $ = s => dialog.querySelector('#au' + s),
    surface = () => $('Kind').value === 'marks',
    source = () => eligibleByName.get($('Source').value),
    say = s => ($('Note').textContent = s);
  const choice = (el, rows, prefer) => {
    el.replaceChildren(...rows.map(([k, l]) => new Option(l, k)));
    if (rows.some(([k]) => k === prefer)) el.value = prefer;
  };
  const sourceLabel = p => `${suffix(p.name)} · ${env.boneLabel(p.anchor)}`;
  const num = s => {
    let el = $(s);
    if (!el.checkValidity() || !el.value.trim() || !Number.isFinite(el.valueAsNumber))
      throw Error('请检查「' + el.parentNode.textContent.trim() + '」的数值范围');
    return el.valueAsNumber;
  };
  let contour = [],
    drag = -1,
    pin = null,
    savedPin = null,
    art = null,
    bitmap = null,
    hit = null,
    base = null,
    box = null,
    request = 0,
    loading = false,
    busy = false,
    choosing = false,
    generatedName = '',
    templates = new Map();
  const selected = parts.find(p => p.name === env.id),
    suggestedBone = rigid?.bone || env.preferredBone || selected?.anchor || D.props[env.id]?.bone;
  const cv = $('Canvas'),
    g = cv.getContext('2d');
  let traced = null,
    alphaPlane = null,
    traceTimer = 0,
    traceError = '',
    originalPivot = null;
  const isAuto = () => !surface() && $('Mesh').value === 'auto';
  function clearTrace() {
    clearTimeout(traceTimer);
    traceTimer = 0;
    traced = null;
    traceError = '';
    alphaPlane = null;
    originalPivot = null;
  }
  function trace() {
    clearTimeout(traceTimer);
    traced = null;
    traceError = '';
    if (!isAuto() || !bitmap) return;
    const input = bitmap;
    syncControls();
    preview();
    traceTimer = setTimeout(() => {
      if (!dialog.isConnected || !isAuto() || input !== bitmap) return;
      try {
        const threshold = num('Threshold');
        if (!alphaPlane) {
          const c = tag('canvas', { width: input.width, height: input.height }),
            ctx = c.getContext('2d', { willReadFrequently: true });
          ctx.drawImage(input, 0, 0);
          const { data } = ctx.getImageData(0, 0, c.width, c.height);
          alphaPlane = new Uint8Array(c.width * c.height);
          for (let i = 0; i < alphaPlane.length; i++) alphaPlane[i] = data[4 * i + 3];
        }
        traced = alphaContourMesh(
          alphaPlane,
          input.width,
          input.height,
          threshold,
          $('Detail').value,
        );
      } catch (e) {
        traceError = e.message;
      }
      syncControls();
      preview();
    }, 70);
  }
  function getUV() {
    const p = source(),
      align = $('Align').value;
    if (!p || !hit) return null;
    if (align === 'keep') return old.uv;
    if (align === 'fit') return p.newUV;
    return project(p, hit, num('Width'), num('Turn'), bitmap ? bitmap.height / bitmap.width : 1);
  }
  const tryOn = env.fitting
    ? createFitting(
        $,
        env,
        () => bitmap,
        () => ({
          ...rigidGeometry(),
          bone: $('Bone').value,
          x: num('X'),
          y: num('Y'),
          angle: num('Angle'),
          scale: num('Scale'),
        }),
      )
    : null;
  function preview() {
    tryOn?.queue();
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.clearRect(0, 0, cv.width, cv.height);
    box = null;
    const p = source(),
      im = surface() ? base : bitmap;
    if (!im) return;
    const z = Math.min((cv.width - 28) / im.width, (cv.height - 28) / im.height),
      w = im.width * z,
      h = im.height * z,
      x = (cv.width - w) / 2,
      y = (cv.height - h) / 2;
    box = { x, y, w, h };
    g.drawImage(im, x, y, w, h);
    if (!surface()) {
      g.save();
      g.translate(x, y);
      g.scale(w, h);
      g.lineWidth = 1.5 / Math.max(w, h);
      g.strokeStyle = '#ffd46b';
      g.fillStyle = '#ffd46b';
      const wire = $('Mesh').value === 'keep' ? art : isAuto() ? traced : null;
      if (wire) {
        g.strokeStyle = '#a5dfd2aa';
        g.beginPath();
        for (let j = 0; j < wire.tr.length; j += 3) {
          const [a, b, c] = corners(wire.uv, wire.tr, j);
          g.moveTo(...a);
          g.lineTo(...b);
          g.lineTo(...c);
          g.closePath();
        }
        g.stroke();
        g.strokeStyle = '#ffd46b';
        if (isAuto()) {
          g.beginPath();
          for (const [a, b] of wire.edges) {
            g.moveTo(wire.uv[2 * a], wire.uv[2 * a + 1]);
            g.lineTo(wire.uv[2 * b], wire.uv[2 * b + 1]);
          }
          g.stroke();
        }
      }
      const nodes = $('Mesh').value === 'outline' ? contour : [];
      if (nodes.length) {
        g.beginPath();
        nodes.forEach(([u, v], i) => (i ? g.lineTo(u, v) : g.moveTo(u, v)));
        g.closePath();
        g.stroke();
        for (const [u, v] of nodes) g.fillRect(u - 2 / w, v - 2 / h, 4 / w, 4 / h);
      }
      const center =
        pin ||
        (isAuto()
          ? originalPivot || [0.5, 0.5]
          : $('Mesh').value === 'keep' || (rigid && art === rigid)
            ? savedPin
            : [0.5, 0.5]);
      if (center) {
        const [u, v] = center;
        g.beginPath();
        g.moveTo(u - 8 / w, v);
        g.lineTo(u + 8 / w, v);
        g.moveTo(u, v - 8 / h);
        g.lineTo(u, v + 8 / h);
        g.stroke();
      }
      g.restore();
      return;
    }
    if (!p || !hit) return;
    const [u, v] = pivot(p, hit);
    g.save();
    g.translate(x, y);
    g.scale(w, h);
    try {
      if (bitmap) paintMesh(g, p, getUV(), bitmap);
    } catch {
      /* Incomplete numeric input during typing. */
    }
    g.restore();
    g.strokeStyle = '#ffda72';
    g.lineWidth = 1.5;
    g.beginPath();
    const X = x + w * u,
      Y = y + h * v;
    g.arc(X, Y, 5, 0, Math.PI * 2);
    g.moveTo(X - 9, Y);
    g.lineTo(X + 9, Y);
    g.moveTo(X, Y - 9);
    g.lineTo(X, Y + 9);
    g.stroke();
  }
  function syncControls() {
    const s = surface(),
      keep = $('Align').value === 'keep';
    $('Rigid').hidden = $('Shape').hidden = s;
    $('Trace').hidden = !isAuto();
    $('ToManual').disabled = !traced?.manual;
    if (isAuto())
      $('TraceInfo').textContent =
        traceError ||
        (traced
          ? `${traced.uv.length / 2} 个顶点 · ${traced.tr.length / 3} 个三角面。` +
            ($('Detail').value === 'adaptive' ? ' 保留阈值以上的像素中心和镂空。' : '') +
            (traced.full ? ' 所有像素均达到阈值，轮廓为矩形。' : '') +
            (traced.manual ? '' : ' 多轮廓、孔洞或复杂边界保留自动网格，不转成单圈手绘。')
          : bitmap
            ? '正在计算轮廓…'
            : '选择 PNG 后自动生成。');
    $('Fitting').hidden = s || !tryOn;
    $('Pop').disabled = !contour.length || $('Mesh').value !== 'outline';
    $('ResetPivot').disabled = !pin;
    $('Surface').hidden = $('Animation').hidden = !s;
    $('Project').hidden = $('Align').value !== 'free';
    $('Pulse').hidden = $('Effect').value === 'static';
    $('Amp').max = $('Effect').value === 'opacity' ? 100 : 50;
    $('AmpLabel').textContent =
      $('Effect').value === 'opacity' ? '峰值不透明度 / %' : '缩放幅度 / %';
    $('Pick').disabled = busy || (s ? !source() || keep : !$('Bone').value);
    $('Caption').textContent = s ? '底片与图案叠合预览' : '附件素材预览';
    $('Legend').textContent = s
      ? '十字是绑定中心。图案裁切在底片网格内；此处显示素材原色，呼吸请在动作播放中检查。'
      : $('Tool').value === 'pivot'
        ? '点素材上的握柄、发根等位置，设为局部旋转挂点。'
        : $('Mesh').value === 'outline'
          ? `沿外缘依次点选（当前 ${contour.length} 点）。可凹，不可自交；末点自动连回起点。`
          : isAuto()
            ? '金线是轮廓，浅绿色线是三角面。调低阈值可保留半透明细节，调高可去掉淡光。'
            : '保留原网格；可切换自动描边或自绘轮廓。';
    $('File').accept = s ? 'image/png' : '.png,.fgopart,image/png';
    $('FileHelp').textContent = s
      ? '4–2048 像素 PNG，四边各留至少 1 像素全透明；不改底图。'
      : 'PNG（最大边 4096）或保留三角面、UV 的 .fgopart。';
    $('Apply').disabled =
      busy || loading || !art || (isAuto() && !traced) || (s ? !hit : !$('Bone').value);
  }
  function restoreProjection(p) {
    const [, , w, h] = p.crop;
    for (let j = 0; j < p.triangles.length; j += 3) {
      const [a, b, c] = corners(p.newUV, p.triangles, j).map(([u, v]) => [u * w, v * h]),
        [A, B, C] = corners(old.uv, p.triangles, j),
        u = sub(b, a),
        v = sub(c, a),
        d = cross(u, v);
      if (Math.abs(d) < 1e-7) continue;
      const x = ((B[0] - A[0]) * v[1] - (C[0] - A[0]) * u[1]) / d,
        y = (u[0] * (C[0] - A[0]) - v[0] * (B[0] - A[0])) / d,
        width = 100 / (w * Math.hypot(x, y));
      if (width >= 0.1 && width <= 2000) {
        $('Width').value = width.toFixed(4);
        $('Turn').value = ((Math.atan2(y, x) * 180) / Math.PI).toFixed(4);
        break;
      }
    }
  }
  function resetSource(preferOld = false) {
    const p = source();
    base = null;
    hit = null;
    const allowKeep = !!old && old.source === p?.name;
    let align = $('Align').value;
    choice(
      $('Align'),
      [
        ...(allowKeep ? [['keep', '保留现有投影（不重排 UV）']] : []),
        ['free', '自由定位 · 点击设置中心'],
        ['fit', '贴合整张底片模板'],
      ],
      preferOld && allowKeep ? 'keep' : align === 'keep' && !allowKeep ? 'free' : align,
    );
    if (p) {
      if (!templates.has(p.name)) {
        if (templates.size >= 4) templates.delete(templates.keys().next().value);
        templates.set(p.name, env.template(p));
      }
      base = templates.get(p.name);
      if (allowKeep && preferOld) restoreProjection(p);
      hit = allowKeep && preferOld ? { triangle: old.triangle, bary: old.bary } : defaultHit(p);
    }
    const over = p
      ? parts.slice(parts.indexOf(p)).filter(q => q.mesh === p.mesh && q.renderer === p.renderer)
      : [];
    choice(
      $('Over'),
      over.map(q => [q.name, q === p ? '本底片 · ' + suffix(p.name) : sourceLabel(q)]),
      preferOld && allowKeep ? old.over : p?.name,
    );
    syncControls();
    preview();
  }
  function filter(initial = false) {
    const q = $('Search').value.trim().toLowerCase(),
      matches = s => s.toLowerCase().includes(q);
    if (surface()) {
      const chosen = $('Source').value,
        rows = eligible.filter(p => matches(p.name + ' ' + sourceLabel(p)));
      choice(
        $('Source'),
        rows.map(p => [p.name, sourceLabel(p)]),
        initial ? old?.source || env.id : chosen,
      );
      if (initial || chosen !== $('Source').value) resetSource(initial);
      else syncControls();
      if (!rows.length)
        say(
          q
            ? '没有匹配的可用底片。'
            : '没有可用平面底片：已锁定、移除、换皮或改过顶点的原片不能作为底片。',
        );
      else say('');
    } else {
      const chosen = $('Bone').value,
        rows = pose.bones.filter(b => matches(b.name + ' ' + env.boneLabel(b.name)));
      choice(
        $('Bone'),
        rows.map(b => [b.name, env.boneLabel(b.name)]),
        initial ? suggestedBone : chosen,
      );
      say(rows.length ? '' : '没有匹配的骨骼。');
      syncControls();
      preview();
    }
  }
  async function setArt(payload, serial, importMode = null) {
    let image = new Image();
    image.src = 'data:image/png;base64,' + payload.png;
    await image.decode();
    if (serial !== request || !dialog.isConnected) return;
    if (
      surface() &&
      (Math.min(image.width, image.height) < 4 || Math.max(image.width, image.height) > 2048)
    )
      throw Error('表面部件需要 4–2048 像素的 PNG');
    art = payload;
    bitmap = image;
    if (!surface()) {
      const h = locate(art.xy, art.tr, 0, 0);
      savedPin = h ? pivot({ newUV: art.uv, triangles: art.tr }, h) : null;
      const height = (40 * image.height) / image.width,
        px = art.uv[0] - art.xy[0] / 40,
        py = art.uv[1] + art.xy[1] / height;
      originalPivot = art.xy.every(
        (v, i) => Math.abs(v - (i % 2 ? (py - art.uv[i]) * height : (art.uv[i] - px) * 40)) < 1e-5,
      )
        ? [px, py]
        : savedPin;
      savedPin ??= originalPivot;
      if (importMode) {
        $('Mesh').value = importMode;
        $('Tool').value = 'none';
      }
      if (isAuto()) trace();
      // Recover our point order only if both the stored triangulation and the
      // UV-to-geometry scale match. Arbitrary imported geometry stays untouched.
      if (art.uv.length <= 192) {
        const nodes = Array.from({ length: art.uv.length / 2 }, (_, i) =>
            art.uv.slice(2 * i, 2 * i + 2),
          ),
          h = (40 * image.height) / image.width,
          dx = art.xy[0] - art.uv[0] * 40,
          dy = art.xy[1] + art.uv[1] * h;
        try {
          if (
            nodes.every(
              ([u, v], i) =>
                Math.abs(art.xy[2 * i] - (u * 40 + dx)) < 1e-5 &&
                Math.abs(art.xy[2 * i + 1] - (dy - v * h)) < 1e-5,
            ) &&
            triangulate(nodes).join() === art.tr.join()
          )
            contour = nodes;
        } catch {
          /* No recoverable simple authored perimeter. */
        }
      }
    }
    if (!$('Name').value || $('Name').value === generatedName) {
      generatedName = payload.label;
      $('Name').value = generatedName;
    }
    preview();
  }
  async function chooseArt() {
    const f = $('File').files[0];
    if (!f) return;
    const serial = ++request;
    loading = true;
    clearTrace();
    contour = [];
    pin = null;
    art = bitmap = null;
    preview();
    syncControls();
    say('正在读取素材…');
    try {
      if (surface() && f.type !== 'image/png') throw Error('表面部件请选择透明 PNG');
      let payload = await env.loadRigidFile(f);
      await setArt(payload, serial, f.name.toLowerCase().endsWith('.fgopart') ? 'keep' : 'auto');
      if (serial === request) say('');
    } catch (e) {
      if (serial === request) say(e.message);
    } finally {
      if (serial === request) {
        loading = false;
        syncControls();
      }
    }
  }
  function rigidGeometry() {
    if (!contour.length && $('Mesh').value === 'outline') throw Error('请先在素材预览上点出轮廓');
    let { xy, uv, tr } = art;
    if (isAuto()) {
      if (!traced) throw Error(traceError || '正在生成轮廓');
      ({ xy, uv, tr } = traced);
      const [u, v] = pin || originalPivot || [0.5, 0.5];
      if (u !== 0.5 || v !== 0.5)
        xy = xy.map(
          (n, i) => n - (i % 2 ? ((0.5 - v) * 40 * bitmap.height) / bitmap.width : (u - 0.5) * 40),
        );
      return { xy, uv, tr };
    }
    if ($('Mesh').value === 'outline') {
      tr = triangulate(contour);
      uv = contour.flat();
      xy = contour.flatMap(([u, v]) => [
        (u - 0.5) * 40,
        ((0.5 - v) * 40 * bitmap.height) / bitmap.width,
      ]);
    }
    const center =
      pin ||
      ($('Mesh').value === 'outline' && rigid && art === rigid && contour.length && savedPin
        ? savedPin
        : null);
    if (center) {
      const hit = locate(uv, tr, ...center);
      if (!hit) throw Error('旋转挂点须落在附件网格内');
      const tri = corners(xy, tr, hit.triangle * 3),
        origin = [0, 1].map(k => tri.reduce((s, p, i) => s + p[k] * hit.bary[i], 0));
      xy = xy.map((v, i) => v - origin[i % 2]);
    }
    return { xy, uv, tr };
  }
  function chooseHit(h) {
    if (!h) throw Error('未点中所选底片的三角面，请在底片内部点选。');
    hit = h;
    preview();
    say('已更新定位中心。');
  }
  cv.onpointerdown = e => {
    if (!box) return;
    const r = cv.getBoundingClientRect(),
      u = (((e.clientX - r.left) * cv.width) / r.width - box.x) / box.w,
      v = (((e.clientY - r.top) * cv.height) / r.height - box.y) / box.h;
    try {
      if (!surface()) {
        if (u < 0 || v < 0 || u > 1 || v > 1) throw Error('请点在素材范围内');
        if ($('Tool').value === 'move') {
          drag = contour.findIndex(
            ([a, b]) =>
              Math.hypot(
                ((a - u) * box.w * r.width) / cv.width,
                ((b - v) * box.h * r.height) / cv.height,
              ) < 12,
          );
          if (drag >= 0) cv.setPointerCapture(e.pointerId);
          else throw Error('请拖动一个已标出的轮廓点');
        } else if ($('Tool').value === 'pivot') pin = [u, v];
        else if ($('Tool').value === 'vertex') {
          if (contour.length >= 96) throw Error('最多 96 个轮廓点');
          contour.push([u, v]);
        }
        syncControls();
        preview();
        say('');
        return;
      }
      if (!source() || $('Align').value === 'keep') return;
      chooseHit(locate(source().newUV, source().triangles, u, v));
    } catch (ex) {
      say(ex.message);
    }
  };
  cv.onpointermove = e => {
    if (drag < 0 || !box) return;
    const r = cv.getBoundingClientRect();
    contour[drag] = [
      ((e.clientX - r.left) * cv.width) / r.width,
      ((e.clientY - r.top) * cv.height) / r.height,
    ].map((n, i) => Math.max(0, Math.min(1, (n - (i ? box.y : box.x)) / (i ? box.h : box.w))));
    preview();
  };
  cv.onpointerup =
    cv.onpointercancel =
    cv.onlostpointercapture =
      () => {
        drag = -1;
      };
  // While picking, only the stage and an explicit return button may receive input.
  $('Pick').onclick = () => {
    if (choosing) return;
    choosing = true;
    const p = source(),
      s = surface(),
      button = tag('button', { className: 'au-back', textContent: '返回设置 · Esc' }),
      stage = document.getElementById('stage');
    stage.append(button);
    const restore = () => {
      choosing = false;
      button.remove();
      for (const node of inert) node.inert = false;
      env.picking(null);
      dialog.showModal();
      preview();
    };
    button.onclick = restore;
    const inert = [
      ...document.querySelectorAll(
        'body > header, body > nav, main > aside, main > .inspector, .center > :not(.stage)',
      ),
    ].filter(el => !el.inert);
    dialog.close();
    for (const node of inert) node.inert = true;
    document.getElementById('view').focus();
    env.picking(
      {
        source: s ? p.name : null,
        back: restore,
        click: (x, y) => {
          if (s) {
            const posed = env.frame(p.name);
            if (!posed) throw Error('此帧没有底片');
            chooseHit(locate(posed.xy, p.triangles, x, y));
          } else {
            const [u, v] = env.local($('Bone').value, x, y);
            $('X').value = u.toFixed(5);
            $('Y').value = v.toFixed(5);
          }
          restore();
        },
      },
      s
        ? '点选高亮底片；若当前帧收起，请返回后改用底片预览。'
        : '点选附件中心，自动换算成所选骨骼的局部偏移。',
    );
  };
  $('Threshold').oninput = $('Detail').onchange = trace;
  $('ToManual').onclick = () => {
    if (!traced?.manual) return;
    const center = pin || originalPivot,
      centered = !center || Math.hypot(center[0] - 0.5, center[1] - 0.5) < 1e-8;
    if (!centered && !locate(traced.uv, traced.tr, ...center)) {
      say('当前挂点在轮廓外，请先在轮廓内选择挂点后再转换。');
      return;
    }
    contour = traced.manual.map(p => p.slice());
    $('Mesh').value = 'outline';
    $('Tool').value = 'move';
    pin = centered ? null : center;
    syncControls();
    preview();
    say('已复制单圈边缘，可拖动轮廓点。');
  };
  $('Tool').onchange = () => {
    if (['move', 'vertex'].includes($('Tool').value)) $('Mesh').value = 'outline';
    syncControls();
    preview();
  };
  $('Mesh').onchange = () => {
    if (isAuto()) trace();
    $('Tool').value = $('Mesh').value === 'outline' ? 'vertex' : 'none';
    syncControls();
    preview();
  };
  $('Pop').onclick = () => {
    contour.pop();
    syncControls();
    preview();
  };
  $('ResetPivot').onclick = () => {
    pin = null;
    syncControls();
    preview();
  };
  $('Kind').onchange = () => {
    clearTrace();
    contour = [];
    pin = null;
    $('Mesh').value = 'keep';
    $('Tool').value = 'none';
    request++;
    loading = false;
    art = bitmap = null;
    $('File').value = '';
    $('Search').value = '';
    if ($('Name').value === generatedName) $('Name').value = '';
    filter(true);
    syncControls();
    preview();
  };
  $('Source').onchange = () => resetSource();
  $('Bone').onchange = () => {
    syncControls();
    tryOn?.queue();
  };
  $('Search').oninput = () => filter();
  $('File').onchange = chooseArt;
  $('Align').onchange = () => {
    if ($('Align').value === 'keep') hit = { triangle: old.triangle, bary: old.bary };
    syncControls();
    preview();
  };
  $('Width').oninput = $('Turn').oninput = preview;
  $('Effect').onchange = () => {
    $('Amp').value = $('Effect').value === 'opacity' ? 100 : 8;
    syncControls();
  };
  const dismiss = () => {
    request++;
    clearTrace();
    tryOn?.dispose();
    dialog.remove();
  };
  $('Cancel').onclick = () => {
    if (!busy) dismiss();
  };
  dialog.oncancel = e => {
    e.preventDefault();
    if (!busy) dismiss();
  };
  dialog.onkeydown = e => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') e.preventDefault();
  };
  $('Apply').onclick = async () => {
    if (!art || busy || loading) return;
    const label = $('Name').value.trim();
    if (!label) return say('请填写部件名称。');
    busy = true;
    syncControls();
    dialog.querySelector('.au-grid').inert = true;
    $('Cancel').disabled = true;
    say('正在校验草稿…');
    try {
      let value,
        kind = $('Kind').value,
        uid = crypto.randomUUID().replaceAll('-', '').slice(0, 12),
        key = edit || (surface() ? 'mark_' : 'add_') + uid;
      if (surface()) {
        const p = source(),
          effect = $('Effect').value;
        value = {
          label,
          source: p.name,
          over: $('Over').value,
          png: art.png,
          uv: getUV(),
          triangle: hit.triangle,
          bary: hit.bary,
          effect,
          ...(effect === 'opacity' && old?.timing ? { timing: old.timing } : {}),
          ...(effect === 'opacity' && old?.visibleFrames && $('Scope').value === 'single'
            && $('Clip').value === old.clip ? {visibleFrames: old.visibleFrames} : {}),
          scope: $('Scope').value,
          clip: $('Clip').value,
          cycles: effect === 'static' ? 1 : num('Cycles'),
          amplitude: effect === 'static' ? 0 : num('Amp') / 100,
        };
      } else
        value = {
          ...art,
          ...rigidGeometry(),
          label,
          bone: $('Bone').value,
          x: num('X'),
          y: num('Y'),
          angle: num('Angle'),
          scale: num('Scale'),
          depth: rigid?.depth ?? -0.01,
          ...(Number.isFinite(rigid?.previewDepth) ? { previewDepth: rigid.previewDepth } : {}),
        };
      await env.apply(kind, key, value);
      dismiss();
    } catch (e) {
      say(e.message);
    } finally {
      busy = false;
      dialog.querySelector('.au-grid').inert = false;
      $('Cancel').disabled = false;
      syncControls();
    }
  };
  dialog.querySelector('h2').textContent = old
    ? '调整表面部件'
    : rigid
      ? '调整单骨附件'
      : env.replacing
        ? '试装并替换原部件'
        : '新建独立部件';
  $('Kind').value = old ? 'marks' : 'props';
  $('Kind').disabled = !!edit || !!env.replacing;
  if (env.replacing) $('Apply').textContent = '应用并移除原部件';
  $('Kind').options[1].disabled = !eligible.length;
  choice(
    $('Clip'),
    Object.keys(I.clips).map(n => [n, n]),
    old?.clip || env.clipName,
  );
  $('Scope').value = old?.scope || 'single';
  $('Effect').value = old ? old.effect || 'scale' : 'static';
  $('Amp').value = old ? 100 * old.amplitude : 8;
  $('Cycles').value = old?.cycles || 1;
  $('Name').value = old?.label || rigid?.label || '';
  if (rigid)
    for (const [field, key] of [
      ['X', 'x'],
      ['Y', 'y'],
      ['Angle', 'angle'],
      ['Scale', 'scale'],
    ])
      $(field).value = rigid[key];
  dialog.showModal();
  filter(true);
  if (!eligible.length) $('Kind').options[1].textContent = '表面部件 · 本模型无可用底片';
  if (edit) {
    const serial = ++request;
    loading = true;
    syncControls();
    setArt(old ? { label: old.label, png: old.png } : rigid, serial)
      .catch(e => say(e.message))
      .finally(() => {
        if (request === serial) {
          loading = false;
          syncControls();
        }
      });
  }
}

// Snapshot of the paused pose. The camera depends on the reference (not on
// candidate scale/rotation), so sizing up never silently zooms the target out.
function fitBounds(row) {
  let l = Infinity,
    r = -Infinity,
    b = Infinity,
    t = -Infinity;
  for (const i of row.tr) {
    const x = row.xy[2 * i],
      y = row.xy[2 * i + 1];
    if (!Number.isFinite(x + y)) continue;
    l = Math.min(l, x);
    r = Math.max(r, x);
    b = Math.min(b, y);
    t = Math.max(t, y);
  }
  return l <= r ? { l, r, b, t } : null;
}
function createFitting($, env, image, readProp) {
  const { layers, matrix, rigidFrame, atBone, render, clock } = env.fitting;
  const canvas = $('Try'),
    ctx = canvas.getContext('2d'),
    w = canvas.width,
    h = canvas.height;
  const buffer = () => tag('canvas', { width: w, height: h }),
    background = buffer(),
    foreground = buffer(),
    overlay = buffer();
  const meta = new Map(env.pose.parts.map(p => [p.name, p])),
    refs = new Map();
  let whole = null;
  const union = (a, b) =>
    !a
      ? b
      : !b
        ? a
        : {
            l: Math.min(a.l, b.l),
            r: Math.max(a.r, b.r),
            b: Math.min(a.b, b.b),
            t: Math.max(a.t, b.t),
          };
  const cut = layers.findIndex(p => p.name === env.edit),
    below = cut < 0 ? layers : layers.slice(0, cut),
    above = cut < 0 ? [] : layers.slice(cut + 1);
  for (const row of layers) {
    if (row.name === env.edit || row.opacity === 0) continue;
    const bb = fitBounds(row);
    if (!bb || bb.r - bb.l < 0.02 || bb.t - bb.b < 0.02) continue;
    whole = union(whole, bb);
    if (meta.has(row.name)) refs.set(row.name, { row, bb, meta: meta.get(row.name) });
  }
  const refName = p => `${suffix(p.name)} · ${env.boneLabel(p.anchor)}`;
  $('Ref').replaceChildren(
    new Option('自动 · 跟随挂接骨骼', ''),
    ...Array.from(refs, ([k, r]) => new Option(refName(r.meta), k)),
  );
  if (env.replacing && refs.has(env.replacing)) $('Ref').value = env.replacing;
  $('FrameLabel').textContent = `${env.clipName} · ${clock.toFixed(2)} 秒`;
  let pending = 0,
    disposed = false,
    lastKey = '',
    ratio = null,
    zoom = 1;
  function autoRef(bone, m) {
    const selected = refs.get(env.id);
    if (selected?.meta.anchor === bone) return selected;
    let best = null,
      score = Infinity;
    for (const r of refs.values()) {
      const { meta: p, bb } = r,
        primary = p.anchor === bone;
      if (!primary && !p.influences?.includes(bone)) continue;
      const d = Math.hypot((bb.l + bb.r) / 2 - m[4], (bb.b + bb.t) / 2 - m[5]);
      const value = (primary ? 0 : 1e7) + d;
      if (value < score) {
        best = r;
        score = value;
      }
    }
    return best;
  }
  function refresh() {
    pending = 0;
    if (disposed || !canvas.isConnected || $('Kind').value !== 'props') return;
    ctx.clearRect(0, 0, w, h);
    ratio = null;
    $('Match').disabled = true;
    const bone = $('Bone').value,
      m = matrix(bone),
      mode = $('View').value;
    if (!m) {
      $('FitInfo').textContent = '选择一根挂接骨骼以显示目标。';
      return;
    }
    const ref = refs.get($('Ref').value) || autoRef(bone, m),
      refBox = ref?.bb,
      local = mode !== 'whole';
    const socket = { l: m[4], r: m[4], b: m[5], t: m[5] },
      bounds = local && refBox ? union(refBox, socket) : union(whole, socket);
    const s =
      zoom *
      Math.min(
        (w * 0.8) / Math.max(4, bounds.r - bounds.l),
        (h * 0.78) / Math.max(4, bounds.t - bounds.b),
      );
    const cam = {
      s,
      x: w / 2 - ((bounds.l + bounds.r) * s) / 2,
      y: h / 2 + ((bounds.b + bounds.t) * s) / 2,
    };
    const key = JSON.stringify([bone, ref?.row.name, mode, zoom]);
    if (key !== lastKey) {
      lastKey = key;
      const solo = mode === 'solo' && ref;
      render(background, solo ? [ref.row] : below, cam);
      render(foreground, solo ? [] : above, cam);
    }
    ctx.drawImage(background, 0, 0);
    const deg = $('Angle').valueAsNumber,
      scale = $('Scale').valueAsNumber;
    if (Number.isFinite(deg))
      $('Dial').value = deg >= -180 && deg <= 180 ? deg : ((((deg + 180) % 360) + 360) % 360) - 180;
    if (scale > 0) $('Size').value = Math.log2(scale);
    const width = refBox ? refBox.r - refBox.l : 0;
    let label = ref ? refName(ref.meta) : '该骨无可见参照片 · 显示全身';
    let note = '';
    const texture = image();
    if (Math.abs(m[0] * m[3] - m[1] * m[2]) < 1e-8) note = '挂点在此帧收起，请换帧比对';
    else if (texture) {
      try {
        const spec = readProp(),
          row = rigidFrame(spec, m),
          box = fitBounds(row);
        row.tex = ':fitting';
        if ($('Show').checked) {
          render(overlay, [row], cam, { ':fitting': texture });
          ctx.drawImage(overlay, 0, 0);
        }
        if (box && width > 0 && box.r > box.l) {
          ratio = (box.r - box.l) / width;
          $('Match').disabled = !(scale / ratio >= 0.001 && scale / ratio <= 100);
          note = `附件宽约为参照片的 ${(100 * ratio).toFixed(1)}%`;
        }
      } catch (ex) {
        note = ex.message;
      }
    } else note = '导入附件后可同尺度比对';
    ctx.drawImage(foreground, 0, 0);
    // Dotted bounds are the source mesh, the cross is the attachment's pivot.
    if (refBox) {
      ctx.save();
      ctx.setLineDash([5, 5]);
      ctx.strokeStyle = '#70e4daaa';
      ctx.lineWidth = 1.5;
      ctx.strokeRect(
        cam.x + s * refBox.l,
        cam.y - s * refBox.t,
        s * width,
        s * (refBox.t - refBox.b),
      );
      ctx.restore();
    }
    const x = $('X').valueAsNumber,
      y = $('Y').valueAsNumber;
    if (Number.isFinite(x + y)) {
      const [wx, wy] = atBone(m, x, y),
        X = cam.x + s * wx,
        Y = cam.y - s * wy;
      if (X >= 0 && X <= w && Y >= 0 && Y <= h) {
        ctx.beginPath();
        ctx.moveTo(X - 8, Y);
        ctx.lineTo(X + 8, Y);
        ctx.moveTo(X, Y - 8);
        ctx.lineTo(X, Y + 8);
        ctx.strokeStyle = '#112028';
        ctx.lineWidth = 4;
        ctx.stroke();
        ctx.strokeStyle = '#ffce70';
        ctx.lineWidth = 2;
        ctx.stroke();
      } else note += ' · 挂点在画框外';
    }
    const missing =
      env.replacing && !refs.has(env.replacing) ? '原部件在此帧收起或已移除，不能用它对比大小' : '';
    $('FitInfo').textContent = [missing, label, note].filter(Boolean).join(' ｜ ');
  }
  function queue() {
    if (!disposed && !pending) pending = requestAnimationFrame(refresh);
  }
  for (const id of ['X', 'Y', 'Angle', 'Scale']) $(id).addEventListener('input', queue);
  for (const id of ['Ref', 'View', 'Show']) $(id).addEventListener('change', queue);
  function setZoom(f) {
    zoom = Math.max(0.125, Math.min(8, f));
    $('Zoom').textContent = Number(zoom.toFixed(2)) + '×';
    $('Out').disabled = zoom === 0.125;
    $('In').disabled = zoom === 8;
    queue();
  }
  $('Out').onclick = () => setZoom(zoom / 1.5);
  $('In').onclick = () => setZoom(zoom * 1.5);
  $('Zoom').onclick = () => setZoom(1);
  $('Dial').oninput = () => {
    $('Angle').value = $('Dial').value;
    queue();
  };
  $('Size').oninput = () => {
    $('Scale').value = Math.max(0.001, Math.min(100, 2 ** $('Size').valueAsNumber)).toFixed(5);
    queue();
  };
  $('Match').onclick = () => {
    refresh();
    if (!ratio || $('Match').disabled) return;
    $('Scale').value = Number(($('Scale').valueAsNumber / ratio).toFixed(6));
    queue();
  };
  return {
    queue,
    dispose: () => {
      disposed = true;
      cancelAnimationFrame(pending);
    },
  };
}

const meshLimitMessage = '轮廓过于复杂。请选「简化」、提高透明度阈值或清除素材里的散点。';
class ContourLimit extends Error {}
function pushBand(quads, a, b) {
  if (!a || a.y === b.y) return;
  if (quads.length >= 24576) throw new ContourLimit(meshLimitMessage);
  quads.push([a.y, a.l, a.r, b.y, b.l, b.r]);
}

// Follow runs independently: a hole splitting one run must not cut an unrelated
// strand. Only a one-to-one continuation with small edge shifts can be smoothed.
function adaptiveBands(alpha, w, h, threshold, transpose) {
  const width = transpose ? h : w,
    height = transpose ? w : h;
  const stride = transpose ? w : 1,
    rowStride = transpose ? 1 : w;
  const quads = [];
  let prev = [],
    ink = 0;
  for (let row = 0; row <= height; row++) {
    const next = [],
      y = 2 * row;
    if (row < height) {
      const off = row * rowStride;
      let l = -1;
      for (let x = 0; x < width; x++) {
        if (alpha[off + x * stride] >= threshold) {
          if (l < 0) l = x;
        } else if (l >= 0) {
          next.push({ l, r: x, overlaps: 0 });
          ink += x - l;
          l = -1;
        }
      }
      if (l >= 0) {
        next.push({ l, r: width, overlaps: 0 });
        ink += width - l;
      }
    }
    // Positive overlap, not mere corner contact, is the raster connectivity rule.
    for (let i = 0, j = 0; i < prev.length && j < next.length;) {
      const a = prev[i],
        b = next[j];
      if (a.l < b.r && b.l < a.r) {
        a.overlaps++;
        b.overlaps++;
        b.mate = a;
      }
      if (a.r <= b.r) i++;
      if (b.r <= a.r) j++;
    }
    for (const b of next) {
      const a = b.mate;
      if (
        b.overlaps === 1 &&
        a.overlaps === 1 &&
        Math.abs(a.l - b.l) <= 1 &&
        Math.abs(a.r - b.r) <= 1
      ) {
        b.band = a.band;
        a.band = null;
        sample(b.band, { y, l: (a.l + b.l) / 2, r: (a.r + b.r) / 2 });
      } else {
        b.band = begin({ y, l: b.l, r: b.r });
      }
      // Do not keep references to the history of previous runs.
      b.mate = null;
      b.overlaps = 0;
      sample(b.band, { y: y + 1, l: b.l, r: b.r });
    }
    for (const a of prev) {
      if (!a.band) continue;
      sample(a.band, { y, l: a.l, r: a.r });
      pushBand(quads, a.band.start, a.band.last);
    }
    prev = next;
  }
  return { quads, ink };

  function begin(p) {
    return { start: p, last: p, loL: -Infinity, hiL: Infinity, loR: -Infinity, hiR: Infinity };
  }
  function sample(band, p) {
    // Pixel centers sit 0.5 px from a run edge. At a seam each edge moved at
    // most 0.5 px, leaving at least 0.5 px between adjacent runs (two linked
    // neighbors use their average gap). Error < 0.25 on both sides preserves
    // order at every seam and center, and therefore in between them too.
    const tol = 0.24;
    let dy = p.y - band.start.y;
    let dl = p.l - band.start.l,
      dr = p.r - band.start.r;
    if (dl < band.loL * dy || dl > band.hiL * dy || dr < band.loR * dy || dr > band.hiR * dy) {
      pushBand(quads, band.start, band.last);
      Object.assign(band, begin(band.last));
      dy = p.y - band.start.y;
      dl = p.l - band.start.l;
      dr = p.r - band.start.r;
    }
    band.loL = Math.max(band.loL, (dl - tol) / dy);
    band.hiL = Math.min(band.hiL, (dl + tol) / dy);
    band.loR = Math.max(band.loR, (dr - tol) / dy);
    band.hiR = Math.min(band.hiR, (dr + tol) / dy);
    band.last = p;
  }
}

function adaptiveContour(alpha, w, h, threshold) {
  let best;
  // Thin horizontal and vertical details have the same opportunity to merge.
  // Pick the cheaper whole mesh; trying the other axis also recovers a budget hit.
  for (const transpose of [false, true]) {
    try {
      const { quads, ink } = adaptiveBands(alpha, w, h, threshold, transpose);
      const mesh = tessellateBands(quads, ink, w, h, 1, transpose);
      if (
        !best ||
        mesh.tr.length < best.tr.length ||
        (mesh.tr.length === best.tr.length && mesh.uv.length < best.uv.length)
      )
        best = mesh;
      if (best.tr.length === 6 && best.uv.length === 8) break;
    } catch (e) {
      if (!(e instanceof ContourLimit)) throw e;
    }
  }
  if (!best) throw new ContourLimit(meshLimitMessage);
  return best;
}

// Tessellate thresholded alpha runs, not their convex hull. A band may have
// several spans (islands/holes). End the band before any split, merge or jump.
// Within a band all edges simplify at the same Y: ordered spans cannot cross.
export function alphaContourMesh(alpha, w, h, threshold = 8, detail = 'normal') {
  if (
    !Number.isInteger(w) ||
    !Number.isInteger(h) ||
    w < 1 ||
    h < 1 ||
    Math.max(w, h) > 4096 ||
    alpha.length !== w * h ||
    !Number.isInteger(threshold) ||
    threshold < 1 ||
    threshold > 255 ||
    !['adaptive', 'exact', 'normal', 'coarse'].includes(detail)
  )
    throw Error('无效的描边参数');
  if (detail === 'adaptive') return adaptiveContour(alpha, w, h, threshold);
  const step = detail === 'coarse' ? 4 : 1,
    exact = detail === 'exact',
    gw = Math.ceil(w / step),
    gh = Math.ceil(h / step),
    tol = exact ? 0 : 0.75;
  const quads = [];
  let start = null,
    last = null,
    lo = [],
    hi = [];
  function emit(a, b) {
    if (!a || !b || a.y === b.y) return;
    for (let i = 0; i < a.x.length; i += 2)
      pushBand(quads, { y: a.y, l: a.x[i], r: a.x[i + 1] }, { y: b.y, l: b.x[i], r: b.x[i + 1] });
  }
  function begin(p) {
    start = last = p;
    lo = Array(p.x.length).fill(-Infinity);
    hi = Array(p.x.length).fill(Infinity);
  }
  function add(y, x) {
    const p = { y, x };
    if (!start) {
      begin(p);
      return;
    }
    if (y === last.y) return;
    // Keep a corridor of admissible slopes per edge. Only discard intermediary
    // scanlines when every endpoint stays within the selected horizontal error.
    let d = y - start.y;
    for (let i = 0; i < x.length; i++) {
      const m = (x[i] - start.x[i]) / d;
      if (m < lo[i] || m > hi[i]) {
        emit(start, last);
        begin(last);
        d = y - start.y;
        break;
      }
    }
    for (let i = 0; i < x.length; i++) {
      const v = x[i] - start.x[i];
      lo[i] = Math.max(lo[i], (v - tol) / d);
      hi[i] = Math.min(hi[i], (v + tol) / d);
    }
    last = p;
  }
  function continuous(a, b) {
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i += 2) {
      if (exact) {
        if (a[i] !== b[i] || a[i + 1] !== b[i + 1]) return false;
      } else if (
        a[i] >= b[i + 1] ||
        b[i] >= a[i + 1] ||
        (i > 0 && (a[i] < b[i - 1] || b[i] < a[i - 1]))
      )
        return false;
    }
    return true;
  }
  let prev = [],
    ink = 0;
  const occupied = new Uint8Array(gw);
  for (let y = 0; y <= gh; y++) {
    const xs = [];
    if (y < gh) {
      occupied.fill(0);
      for (let py = y * step; py < Math.min(h, (y + 1) * step); py++) {
        const off = py * w;
        for (let x = 0; x < w; x++)
          if (alpha[off + x] >= threshold) {
            occupied[Math.floor(x / step)] = 1;
            ink++;
          }
      }
      let inside = 0;
      for (let x = 0; x < gw; x++)
        if (inside !== occupied[x]) {
          inside = occupied[x];
          xs.push(x);
        }
      if (inside) xs.push(gw);
    }
    if (!continuous(prev, xs)) {
      if (prev.length) {
        add(2 * y, prev);
        emit(start, last);
        start = last = null;
      }
      if (xs.length) add(2 * y, xs);
    }
    if (!exact && xs.length) add(2 * y + 1, xs);
    prev = xs;
  }
  return tessellateBands(quads, ink, w, h, step, false);
}

function tessellateBands(quads, ink, w, h, step, transpose) {
  if (!quads.length) throw Error('阈值下没有可见像素，请降低阈值或更换 PNG。');
  const width = transpose ? h : w,
    height = transpose ? w : h,
    gw = Math.ceil(width / step);
  const levels = new Map();
  for (const [y, l, r, Y, L, R] of quads) {
    if (!levels.has(y)) levels.set(y, new Set());
    if (!levels.has(Y)) levels.set(Y, new Set());
    levels.get(y).add(l).add(r);
    levels.get(Y).add(L).add(R);
  }
  const uv = [],
    xy = [],
    tr = [],
    grid = new Map(),
    boundary = new Map();
  // Subdivide horizontal seams at their combined knots. On a branching scanline
  // both sides then share actual vertices and edges (no T-junctions).
  for (const [y, set] of levels)
    levels.set(
      y,
      [...set].sort((a, b) => a - b),
    );
  function id(x, y) {
    const k = y * (gw + 1) + x;
    if (grid.has(k)) return grid.get(k);
    const i = uv.length / 2;
    if (i >= 32768) throw new ContourLimit(meshLimitMessage);
    grid.set(k, i);
    const across = Math.min(width, x * step) / width,
      py =
        (Math.min(height, Math.floor(y / 2) * step) + Math.min(height, Math.ceil(y / 2) * step)) /
        2,
      along = py / height,
      [u, v] = transpose ? [along, across] : [across, along];
    uv.push(u, v);
    xy.push((u - 0.5) * 40, ((0.5 - v) * 40 * h) / w);
    return i;
  }
  function knots(y, l, r) {
    const row = levels.get(y);
    let a = 0,
      b = row.length;
    while (a < b) {
      let m = (a + b) >> 1;
      if (row[m] < l) a = m + 1;
      else b = m;
    }
    const out = [];
    for (; a < row.length && row[a] <= r; a++) out.push(row[a]);
    return out;
  }
  function face(a, b, c) {
    if (transpose) [b, c] = [c, b];
    tr.push(a, b, c);
    for (const [i, j] of [
      [a, b],
      [b, c],
      [c, a],
    ]) {
      const k = Math.min(i, j) * 32768 + Math.max(i, j);
      if (!boundary.delete(k)) boundary.set(k, [i, j]);
    }
  }
  for (const [y, l, r, Y, L, R] of quads) {
    const top = knots(y, l, r),
      bot = knots(Y, L, R);
    let i = 0,
      j = 0;
    while (i + 1 < top.length || j + 1 < bot.length) {
      const a = id(top[i], y),
        b = id(bot[j], Y);
      if (
        j + 1 === bot.length ||
        (i + 1 < top.length && (top[i + 1] - l) * (R - L) <= (bot[j + 1] - L) * (r - l))
      )
        face(a, b, id(top[++i], y));
      else face(a, b, id(bot[++j], Y));
    }
  }
  const edges = [...boundary.values()],
    next = new Map(edges);
  let manual = null;
  // Only offer hand-edit conversion for one simple loop; never silently discard holes/islands.
  if (next.size === edges.length) {
    const first = edges[0][0],
      loop = [];
    let n = first;
    do {
      loop.push(n);
      n = next.get(n);
    } while (n !== undefined && n !== first && loop.length <= edges.length);
    if (n === first && loop.length === edges.length) {
      const points = loop.map(i => uv.slice(2 * i, 2 * i + 2)),
        clean = points.filter(
          (p, i) =>
            Math.abs(
              cross(
                sub(p, points[(i + points.length - 1) % points.length]),
                sub(points[(i + 1) % points.length], p),
              ),
            ) > 1e-12,
        );
      if (clean.length >= 3 && clean.length <= 96) {
        try {
          triangulate(clean);
          manual = clean;
        } catch {
          /* Not representable by the manual tool. */
        }
      }
    }
  }
  return { xy, uv, tr, edges, manual, full: ink === w * h };
}
