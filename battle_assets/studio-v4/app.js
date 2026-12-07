import { beginEdit } from './edit_transaction.js';
import { renderer, bonesAt, skinned, clamp, sample, meshPreviewCache } from './render.js';
import { sameKeys, valueKeys, shiftKeys, smoothKeys, pasteKeys } from './key_batch.js';
import { mirrorCandidates, planTransfer, transferSample } from './key_transfer.js';
const $ = id => document.getElementById(id),
  el = (name, txt) =>
    Object.assign(document.createElement(name), txt === undefined ? {} : { textContent: txt }),
  set = (id, t) => ($(id).textContent = t);
let draftTag = null;
const api = async (path, body) => {
  let r = await fetch(
    path,
    body
      ? {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            ...(path === 'save' && draftTag ? { 'If-Match': draftTag } : {}),
          },
          body: JSON.stringify(body),
        }
      : {},
  );
  let d = await r.json();
  if (!r.ok) throw Error(d.error || r.status);
  if (path === 'draft' || path === 'save') draftTag = r.headers.get('ETag');
  return d;
};
const view = $('view'),
  g = view.getContext('2d'),
  wc = $('gl'),
  filmCanvas = $('film');
// Local diagnostics are opt-in; no counters are installed on ordinary editor pages.
const perf =
  new URLSearchParams(location.search).get('perf') === '1'
    ? (window.studioPerf = {
        meshFrames: 0,
        meshTopologyBuilds: 0,
        meshProjectionBuilds: 0,
        meshWireBuilds: 0,
        meshUVUploads: 0,
        meshIndexUploads: 0,
        meshPositionUploads: 0,
        meshGpuDraws: 0,
        curveDraws: 0,
        sheetDraws: 0,
        overviewDraws: 0,
      })
    : null;
const previewMesh = meshPreviewCache(perf);
let gpu;
try {
  gpu = renderer(wc, perf);
} catch (e) {
  console.warn(e);
}
let I,
  D,
  saved,
  undo = [],
  redo = [],
  mode = 'tex',
  id = '',
  clipName = '',
  keyNo = 0,
  keySelection = null,
  keyClipboard = null,
  batchOffset = 0,
  batchFrames = 0,
  batchFactor = 1,
  batchPivot = 0,
  batchOpen = false,
  originalCurve = true,
  vertex = 0,
  brush = 14,
  color = '#e45574',
  erase = false,
  plane = 'ZY',
  boneLines = false,
  onionSkin = false,
  timelineView = 'curve',
  treeContext = [],
  treeSelected = null,
  sheetContext = '',
  sheetGeometry = null,
  sheetGesture = null,
  motionOpen = false,
  posing = false,
  wire = true,
  t = 0,
  playing = false,
  cam = null,
  panTool = false,
  spaceHeld = false,
  viewPointer = null,
  filmGesture = null,
  filmView = { s: 1, x: 0, y: 0 },
  gesture = null,
  curveDrag = null,
  W = 0,
  H = 0,
  pose,
  mat = [],
  img = {},
  mesh = {},
  clips = {},
  tracks = {},
  lastTracks = null,
  hit = [],
  curvePts = [],
  curveGeom = null,
  opBusy = false,
  rev = 0,
  draftRevision = 0;
let gizmo = null,
  poseHandle = null,
  hover = null,
  meshPreviewDelta = {},
  lastVerts = null;
let nextFrame = 0,
  timelineDirty = false;
function scheduleDraw(updateTimeline) {
  timelineDirty ||= updateTimeline;
  if (!nextFrame)
    nextFrame = requestAnimationFrame(() => {
      nextFrame = 0;
      const redrawTimeline = timelineDirty;
      timelineDirty = false;
      draw(redrawTimeline);
    });
}
const drawSoon = () => scheduleDraw(true),
  drawViewSoon = () => scheduleDraw(false);
const fr = v => Number(Number(v).toFixed(5)),
  hex = i => i.replace(/^USFGO/, '').replace(/Event$/, '');
const error = e => set('status', '未完成：' + e.message);
const modes = {
  parts: [
    '部件装配',
    '可拆网格 · 蒙皮试装',
    '部件与挂点',
    '点击角色选网格片；选好挂点后导入 PNG 或其他角色导出的部件。',
  ],
  shot: [
    '宝具镜头',
    '序列镜头 · 位置 / 旋转 / 视野角',
    '镜头关键帧',
    '选中曲线和关键帧，在上方播放画面中检查构图。',
  ],
  tex: ['贴图', '图集 · PNG', '画笔与替换', '在图上涂色；滚轮缩放，中键或 Alt＋拖动平移。'],
  mesh: [
    '网格',
    '原始网格 · Unity 局部坐标',
    '顶点编辑',
    '拖动顶点改变当前投影面上的两个坐标；第三轴可在右侧输入。',
  ],
  bone: [
    '骨骼动画',
    '蒙皮预览 · 二维投影',
    '关键帧编辑',
    '点击骨骼选通道；拖动角色上的黄色手柄或底部曲线圆点，直接改当前关键帧。',
  ],
  np: [
    '宝具时间线',
    'Sequence · 编排时间',
    '事件属性',
    '横向拖动事件改触发时间；点击空白可移动时间游标。',
  ],
  cam: [
    '普通镜头',
    'Camera FSM · 常量机位',
    '机位坐标',
    '拖动亮色机位点，或输入精确 XYZ。这是位置示意，不是游戏取景。',
  ],
};
function C() {
  return clips[clipName];
}
function point(e, cv = view) {
  const r = cv.getBoundingClientRect();
  return [e.clientX - r.left, e.clientY - r.top];
}
const map = (x, y) => [cam.x + cam.s * x, cam.y - cam.s * y],
  unmap = (x, y) => [(x - cam.x) / cam.s, (cam.y - y) / cam.s];
function setClock(v) {
  const next = clamp(v, 0, Number($('time').max) || 1);
  if (gesture?.op === 'pose' && next !== t) endViewInput(null, true);
  t = next;
  $('time').value = t;
  set('timecode', t.toFixed(mode === 'bone' ? 3 : 2) + ' s');
  if (mode === 'bone') revealClock();
}
let playRevision = 0;
function stop() {
  const was = playing;
  playing = false;
  playRevision++;
  set('play', '播放');
  if (was && mode === 'bone' && C()?.channels[id]) {
    followKey(nearestKey());
    inspect();
    drawSoon();
  }
}

// View state is deliberately separate from D: navigation, folding and onion skin never edit a draft.
function channelName(token) {
  const [, kind, axis] = token.split('/');
  return (
    ({ rotate: '旋转', translate: '位移', scale: '缩放', shear: '斜切' }[kind] ?? kind) +
    (axis === 'value' ? '' : ' ' + axis.toUpperCase())
  );
}
function boneChannels(bone) {
  const result = new Set(Object.keys(C()?.channels ?? {}).filter(k => k.startsWith(bone + '/')));
  // Tracks absent from the writable map remain visible, but never become edit targets.
  for (const [kind, keys] of Object.entries(C()?.tracks[bone] ?? {})) {
    if (!Array.isArray(keys) || !keys.length) continue;
    for (const axis of ['value', 'x', 'y']) {
      if (!keys.some(k => typeof k[axis] === 'number')) continue;
      const split = kind.match(/^(translate|scale|shear)([xy])$/);
      result.add(bone + '/' + (split ? split[1] + '/' + split[2] : kind + '/' + axis));
    }
  }
  return [...result];
}
function channelCount(token) {
  if (C()?.channels[token]) return keysOf(token).length;
  const [bone, kind, axis] = token.split('/'),
    tr = C()?.tracks[bone] ?? {};
  return (tr[kind + axis] ?? tr[kind] ?? []).length;
}
function displayedKeys(token) {
  if (C()?.channels[token]) return token === id ? liveKeys() : keysOf(token);
  const [bone, kind, axis] = token.split('/'),
    tr = C()?.tracks[bone] ?? {},
    split = tr[kind + axis];
  return (split ?? tr[kind] ?? []).map(k => [k.time ?? 0, k[split ? 'value' : axis]]);
}
function chooseBoneChannel(token) {
  if (!C()?.channels[token]) return;
  if (![...$('assets').options].some(o => o.value === token)) {
    $('filter').value = '';
    list(token);
  }
  $('assets').value = token;
  return select(token, false);
}
function toolDetails(start, label, open = false) {
  const tool = $('tools'),
    details = el('details');
  details.className = 'bone-details';
  details.open = open;
  details.append(el('summary', label), ...Array.from(tool.children).slice(start));
  tool.append(details);
  return details;
}
function renderBoneTree() {
  if (!pose || !C()) return;
  const q = $('filter').value.toLowerCase(),
    signature = [C(), D.keys[clipName], q, area],
    tree = $('boneTree');
  const changed = signature.some((v, i) => v !== treeContext[i]);
  if (changed) {
    const folded = new Map(
      [...tree.querySelectorAll('details')].map(e => [e.dataset.node, e.open]),
    );
    treeContext = signature;
    tree.replaceChildren();
    const groups = new Map();
    let total = 0,
      writable = 0;
    for (const bone of pose.bones) {
      const group = pose.groups[bone.name] ?? '其他';
      if (area && area !== group) continue;
      let channels = boneChannels(bone.name);
      const matches = s => s.toLowerCase().includes(q);
      if (q && !matches(boneLabel(bone.name) + ' ' + bone.name))
        channels = channels.filter(k => matches(k + ' ' + channelName(k)));
      if (!channels.length && (q || boneChannels(bone.name).length)) continue;
      if (!groups.has(group)) groups.set(group, []);
      groups.get(group).push({ bone, channels });
      total++;
      writable += channels.filter(k => C().channels[k]).length;
    }
    const chosen = id.split('/')[0];
    for (const [group, bones] of groups) {
      const section = el('details'),
        heading = el('summary', group + ' · ' + bones.length);
      section.className = 'bone-group';
      section.dataset.node = 'group:' + group;
      section.open = q
        ? true
        : (folded.get(section.dataset.node) ?? bones.some(x => x.bone.name === chosen));
      section.append(heading);
      for (const { bone, channels } of bones) {
        const branch = el('details'),
          label = el('summary', short(bone.name));
        branch.className = 'bone-node';
        branch.dataset.node = bone.name;
        branch.open = q ? true : (folded.get(bone.name) ?? bone.name === chosen);
        label.title = bone.name;
        branch.append(label);
        const populate = () => {
          if (branch.childElementCount > 1) return;
          if (!channels.length) {
            branch.append(el('small', '无动作通道'));
            return;
          }
          for (const token of channels) {
            const editable = !!C().channels[token],
              button = el('button');
            button.type = 'button';
            button.dataset.channel = token;
            button.disabled = !editable;
            button.title = token + (editable ? '' : ' · 当前工程只读／不可写');
            button.append(
              el('span', (editable ? '' : '🔒 ') + channelName(token)),
              el('small', '◆' + channelCount(token)),
            );
            button.onclick = () => {
              chooseBoneChannel(token);
            };
            branch.append(button);
          }
        };
        branch.ontoggle = () => {
          if (branch.open) {
            populate();
            markTreeSelection();
          }
        };
        if (branch.open) populate();
        section.append(branch);
      }
      tree.append(section);
    }
    if (!total) tree.append(el('p', '没有匹配的骨骼或通道'));
    tree.dataset.count = total + ' 根骨骼 · ' + writable + ' 条可写通道';
  }
  set('count', tree.dataset.count ?? '');
  if (treeSelected !== id || changed) {
    const branch = [...tree.querySelectorAll('.bone-node')].find(
      e => e.dataset.node === id.split('/')[0],
    );
    if (branch && treeSelected !== id) {
      branch.open = true;
      branch.parentElement.open = true;
      branch.ontoggle?.();
    }
    markTreeSelection();
    if (treeSelected !== id)
      requestAnimationFrame(() => {
        tree.querySelector('[aria-current="true"]')?.scrollIntoView({ block: 'nearest' });
      });
    treeSelected = id;
  }
}
function markTreeSelection() {
  for (const b of $('boneTree').querySelectorAll('[data-channel]')) {
    b.setAttribute('aria-current', String(b.dataset.channel === id));
    b.classList.toggle('edited', !!D.keys[clipName]?.[b.dataset.channel]);
  }
}
$('boneTree').onkeydown = e => {
  const target = e.target,
    tree = $('boneTree');
  if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
    const all = [...tree.querySelectorAll('summary,button:not(:disabled)')].filter(
        n => n.getClientRects().length,
      ),
      index = all.indexOf(target),
      next = all[index + (e.key === 'ArrowDown' ? 1 : -1)];
    if (next) {
      e.preventDefault();
      next.focus();
    }
  } else if (e.key === 'ArrowRight' && target.tagName === 'SUMMARY') {
    e.preventDefault();
    target.parentElement.open = true;
  } else if (e.key === 'ArrowLeft') {
    const detail = target.closest('details');
    if (detail) {
      e.preventDefault();
      detail.open = false;
      detail.firstElementChild.focus();
    }
  }
};
function timelineWindow() {
  const d = clipDuration();
  set('windowRange', winStart.toFixed(3) + ' – ' + (winStart + winSpan).toFixed(3) + ' s');
  set('zoomLevel', Number((d / winSpan).toFixed(1)) + '×');
  $('zoomOut').disabled = $('zoomAll').disabled = winSpan >= d - 1e-8;
  $('zoomIn').disabled = winSpan <= Math.min(d, Math.max(d / 512, 1 / 120)) + 1e-8;
  const keys = keysOf();
  $('prevKey').disabled = !keys.length || t <= keys[0][0] + 1e-7;
  $('nextKey').disabled = !keys.length || t >= keys.at(-1)[0] - 1e-7;
  overviewDraw(d);
}
function updateTimelineView() {
  $('curve').hidden = timelineView !== 'curve';
  $('sheetViewport').hidden = timelineView !== 'sheet';
  $('sheetMode').setAttribute('aria-pressed', String(timelineView === 'sheet'));
  $('curveMode').setAttribute('aria-pressed', String(timelineView === 'curve'));
  set(
    'curveHelp',
    timelineView === 'sheet'
      ? '当前骨骼 · 点击选点 · Shift 多选 · 横拖改时间 · 双击空白加点 · ↑↓ 换通道 · Delete'
      : '拖空白框选 · Shift 增减 · 拖圆点改值/时间 · 双击加点 · Ctrl+A/C/V · Delete',
  );
}
function switchTimeline(next) {
  cancelCurveInput();
  timelineView = next;
  updateTimelineView();
  inspect();
  drawSoon();
  requestAnimationFrame(() =>
    $('boneTree').querySelector('[aria-current="true"]')?.scrollIntoView({ block: 'nearest' }),
  );
}
$('sheetMode').onclick = () => switchTimeline('sheet');
$('curveMode').onclick = () => switchTimeline('curve');
$('onionSkin').onclick = () => {
  onionSkin = !onionSkin;
  $('onionSkin').setAttribute('aria-pressed', String(onionSkin));
  $('onionSkin').classList.toggle('on', onionSkin);
  $('onionLegend').hidden = !onionSkin || !C()?.channels[id];
  drawSoon();
};
$('boneLines').onclick = () => {
  boneLines = !boneLines;
  $('boneLines').setAttribute('aria-pressed', String(boneLines));
  $('boneLines').classList.toggle('on', boneLines);
  set('boneLines', boneLines ? '隐藏骨架' : '显示骨架');
  drawSoon();
};
function drawSheet() {
  const sheet = $('sheet'),
    bone = id.split('/')[0],
    rows = boneChannels(bone),
    rowHeight = 27,
    signature = clipName + ':' + bone + ':' + rows.join(','),
    labels = $('sheetLabels');
  if (sheetContext !== signature) {
    sheetContext = signature;
    labels.replaceChildren(el('span', '当前骨骼 · 时间 s'));
    for (const token of rows) {
      const button = el('button', channelName(token));
      button.dataset.channel = token;
      button.disabled = !C().channels[token];
      button.title = token;
      button.onclick = () => {
        chooseBoneChannel(token);
      };
      labels.append(button);
    }
  }
  for (const button of labels.querySelectorAll('button')) {
    button.setAttribute('aria-pressed', String(button.dataset.channel === id));
    button.textContent =
      (!C().channels[button.dataset.channel] ? '🔒 ' : '') +
      channelName(button.dataset.channel) +
      ' ◆' +
      channelCount(button.dataset.channel);
  }
  sheet.style.height = 24 + Math.max(1, rows.length) * rowHeight + 'px';
  const [w, h, dpr] = sizeCanvas(sheet);
  if (!w || !h) return;
  if (perf) perf.sheetDraws++;
  const ctx = sheet.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  initWindow();
  timelineWindow();
  const left = 9,
    pw = Math.max(1, w - 21),
    px = s => left + ((s - winStart) / winSpan) * pw;
  const points = [],
    data = [];
  ctx.font = '11px Consolas,monospace';
  ctx.fillStyle = '#293d45';
  ctx.fillRect(0, 0, w, 24);
  const step = niceStep((winSpan * 66) / pw),
    precision = clamp(-Math.floor(Math.log10(step)), 0, 4);
  for (
    let s = Math.ceil(winStart / step - 1e-8) * step;
    s <= winStart + winSpan + 1e-8;
    s += step
  ) {
    ctx.fillStyle = '#385057';
    ctx.fillRect(px(s), 24, 1, h - 24);
    ctx.fillStyle = '#b3cac7';
    ctx.fillText(s.toFixed(precision), clamp(px(s) + 2, 0, w - 34), 16);
  }
  rows.forEach((token, row) => {
    const active = token === id,
      ch = C().channels[token],
      keys = displayedKeys(token),
      y = 24 + row * rowHeight + rowHeight / 2;
    if (active) {
      ctx.fillStyle = '#6eeaff14';
      ctx.fillRect(0, y - rowHeight / 2, w, rowHeight);
    }
    ctx.fillStyle = '#385057';
    ctx.fillRect(0, y + rowHeight / 2 - 1, w, 1);
    const selected = active ? new Set(selectedKeys()) : new Set();
    keys.forEach(([s, v], k) => {
      if (s < winStart - 1e-8 || s > winStart + winSpan + 1e-8) return;
      const x = px(s),
        r = selected.has(k) ? 4.8 : 3.3;
      ctx.fillStyle = selected.has(k)
        ? '#ffd17b'
        : D.keys[clipName]?.[token]
          ? '#e3aa78'
          : '#ace4d6';
      ctx.beginPath();
      ctx.moveTo(x, y - r);
      ctx.lineTo(x + r, y);
      ctx.lineTo(x, y + r);
      ctx.lineTo(x - r, y);
      ctx.closePath();
      ctx.fill();
      points.push({ token, k, x, y });
    });
    data.push({ token, editable: !!ch, count: channelCount(token) });
  });
  if (t >= winStart && t <= winStart + winSpan) {
    ctx.fillStyle = '#ffd17b';
    ctx.fillRect(px(t), 0, 1.5, h);
  }
  sheetGeometry = {
    clip: clipName,
    bone,
    rows: data,
    points,
    left,
    pw,
    start: winStart,
    span: winSpan,
  };
  sheet.dataset.keyState = JSON.stringify({
    ...sheetGeometry,
    channel: id,
    selected: selectedKeys(),
    keys: liveKeys(),
  });
  set('channelLabel', bone ? short(bone) + ' · ' + rows.length + ' 条通道' : clipName);
  set(
    'curveReadout',
    id ? channelName(id) + ' · 已选 ' + selectedKeys().length + ' 点' : '选择可编辑的骨骼通道',
  );
}
const sheet = $('sheet');
sheet.onpointerdown = async e => {
  if (e.button !== 0 || !sheetGeometry || mode !== 'bone') return;
  const [x, y] = point(e, sheet),
    z = sheetGeometry;
  if (z.clip !== clipName || z.bone !== id.split('/')[0]) return;
  e.preventDefault();
  stop();
  sheet.focus({ preventScroll: true });
  if (y < 24) {
    setClock(z.start + clamp((x - z.left) / z.pw, 0, 1) * z.span);
    inspect();
    drawSoon();
    return;
  }
  const row = z.rows[Math.floor((y - 24) / 27)];
  if (!row?.editable) return;
  const hit = z.points
    .filter(p => p.token === row.token && Math.abs(p.x - x) <= 7)
    .sort((a, b) => Math.abs(a.x - x) - Math.abs(b.x - x))[0];
  if (row.token !== id) {
    await chooseBoneChannel(row.token);
  }
  if (!hit) {
    setClock(z.start + clamp((x - z.left) / z.pw, 0, 1) * z.span);
    inspect();
    drawSoon();
    return;
  }
  const keys = keysOf(),
    selected = new Set(selectedKeys(keys));
  keyNo = hit.k;
  if (e.shiftKey) {
    selected.has(hit.k) ? selected.delete(hit.k) : selected.add(hit.k);
    selectKeys([...selected], keys);
  } else if (!selected.has(hit.k)) selectKeys([hit.k], keys);
  setClock(keys[hit.k][0]);
  if (!e.shiftKey) {
    sheetGesture = { pid: e.pointerId, x, clip: clipName, channel: id };
    sheet.setPointerCapture(e.pointerId);
    curveDrag = {
      clip: clipName,
      channel: id,
      start: keys,
      keys: keys.map(k => [...k]),
      indices: [...selectedKeys(keys)],
      active: hit.k,
      span: z.span,
      pw: z.pw,
      axis: 'time',
    };
  }
  inspect();
  drawSoon();
};
sheet.onpointermove = e => {
  const gs = sheetGesture,
    z = curveDrag;
  if (!gs || !z || e.pointerId !== gs.pid || gs.clip !== clipName || gs.channel !== id) return;
  const [x] = point(e, sheet);
  if (Math.abs(x - gs.x) < 4 || z.indices.some(i => !timeMovable(z.start, i))) return;
  try {
    z.keys = shiftKeys(
      z.start,
      z.indices,
      ((x - gs.x) / z.pw) * z.span * C().sampleRate,
      C().sampleRate,
    );
    setClock(z.keys[z.active][0]);
    updateKeyFields();
    drawSoon();
  } catch (e) {
    error(e);
  }
};
function endSheet(e, cancel) {
  const gs = sheetGesture,
    z = curveDrag;
  if (!gs || gs.pid !== e.pointerId) return;
  cancelCurveInput();
  if (!cancel && z && gs.clip === clipName && gs.channel === id) {
    selectKeys(z.indices, z.keys);
    putKeys(z.keys);
  } else {
    if (z) setClock(z.start[z.active][0]);
    inspect();
    drawSoon();
  }
}
sheet.onpointerup = e => endSheet(e, false);
sheet.onpointercancel = sheet.onlostpointercapture = e => endSheet(e, true);
sheet.ondblclick = e => {
  const z = sheetGeometry,
    [x, y] = point(e, sheet),
    row = z?.rows[Math.floor((y - 24) / 27)];
  if (
    !z ||
    y < 24 ||
    row?.token !== id ||
    !row.editable ||
    z.points.some(p => p.token === id && Math.abs(p.x - x) < 8)
  )
    return;
  insertKey(z.start + clamp((x - z.left) / z.pw, 0, 1) * z.span);
};
sheet.onwheel = e => {
  const z = sheetGeometry;
  if (!z || sheetGesture) return;
  e.preventDefault();
  const [x] = point(e, sheet),
    r = clamp((x - z.left) / z.pw, 0, 1),
    delta = e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 200 : 1);
  if (e.ctrlKey || e.metaKey)
    zoomWindow(Math.exp(clamp(delta * 0.0025, -2, 2)), winStart + r * winSpan, r);
  else if (e.shiftKey) panWindow(winStart + ((e.deltaX || delta) / z.pw) * winSpan);
  else $('sheetViewport').scrollTop += delta;
};
sheet.onkeydown = e => {
  if (mode !== 'bone' || !C()?.channels[id]) return;
  if (e.key === 'Escape' && sheetGesture) {
    e.preventDefault();
    endSheet({ pointerId: sheetGesture.pid }, true);
    return;
  }
  if (sheetGesture) return;
  if ((e.ctrlKey || e.metaKey) && ['a', 'c', 'v'].includes(e.key.toLowerCase())) {
    e.preventDefault();
    const k = e.key.toLowerCase();
    if (k === 'a') {
      selectKeys(keysOf().map((_, i) => i));
      inspect();
      drawSoon();
    } else if (k === 'c') copySelected();
    else pasteSelected();
    return;
  }
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (['ArrowUp', 'ArrowDown'].includes(e.key)) {
    e.preventDefault();
    const rows = boneChannels(id.split('/')[0]).filter(k => C().channels[k]),
      n = rows.indexOf(id) + (e.key === 'ArrowDown' ? 1 : -1);
    if (rows[n]) {
      chooseBoneChannel(rows[n]);
    }
    return;
  }
  if (['Delete', 'Insert', 'ArrowLeft', 'ArrowRight', ' ', '+', '=', '-', 'Home'].includes(e.key)) {
    e.preventDefault();
    if (e.key === 'Delete') deleteSelected();
    else if (e.key === 'Insert') insertKey(t);
    else if (e.key === ' ') $('play').click();
    else if (e.key.startsWith('Arrow')) stepKey(e.key === 'ArrowLeft' ? -1 : 1);
    else zoomWindow(e.key === 'Home' ? Infinity : e.key === '-' ? 2 : 0.5);
  }
};
function onionFrames(tr) {
  const bone = id.split('/')[0],
    names = new Set([bone]);
  for (const b of pose.bones) if (names.has(b.parent)) names.add(b.name);
  const frames = [];
  for (const delta of [-3, 3]) {
    const time = clamp(t + delta / C().sampleRate, 0, C().duration);
    if (Math.abs(time - t) < 1e-7) continue;
    const parts = costume(bonesAt(pose, tr, time), clipName, time)
      .filter(p => names.has(p.anchor) && p.opacity !== 0)
      .map(p => ({ name: p.name, xy: Array.from(p.xy), tr: p.tr }));
    frames.push({ time, parts });
  }
  view.dataset.onionState = JSON.stringify({
    clip: clipName,
    bone,
    time: t,
    frames: frames.map(f => ({
      time: f.time,
      parts: f.parts.map(p => ({ name: p.name, point: p.xy.slice(0, 2) })),
    })),
  });
  return frames;
}

function options() {
  if (mode === 'parts')
    return [
      ...Object.entries(D.marks || {})
        .filter(([, v]) => !area || pose?.parts.find(p => p.name === v.source)?.group === area)
        .map(([k, v]) => [k, '独立印记 · ' + v.label]),
      ...Object.entries(D.props).map(([k, p]) => [k, '新增 · ' + p.label]),
      ...(pose?.parts ?? [])
        .filter(p => !area || p.group === area)
        .map(p => [
          p.name,
          (D.masked?.[p.maskGroup]
            ? '贴图已隐藏 · '
            : p.lock
              ? '锁定 · '
              : D.skins[p.name]
                ? '已换肤 · '
                : D.hidden[p.name]
                  ? '已移除 · '
                  : '') +
            p.group +
            ' · ' +
            short(p.anchor) +
            ' · ' +
            p.name.split('_').pop(),
        ]),
    ];
  if (mode === 'shot')
    return Object.entries(I.sceneCurves)
      .filter(([, c]) => c.editable && c.keys.length)
      .map(([k, c]) => [k, shotName(c)]);
  if (mode === 'tex')
    return Object.entries(I.textures).map(([i, v]) => [
      i,
      (i[0] === 'm' ? '角色 · ' : '宝具 · ') + v.name,
    ]);
  if (mode === 'mesh') return Object.entries(I.meshes).map(([i, v]) => [i, v.name]);
  if (mode === 'cam')
    return Object.entries(I.cameras).map(([i, v]) => [i, v.state + ' · ' + i.split(':')[2]]);
  if (mode === 'np')
    return Object.entries(I.events)
      .sort((a, b) => a[1].fields.firetime - b[1].fields.firetime)
      .map(([i, v]) => [
        i,
        (D.events[i]?.firetime ?? v.fields.firetime).toFixed(2) + '  ' + hex(v.class),
      ]);
  return Object.keys(C()?.channels || {})
    .filter(i => !area || pose?.groups[i.split('/')[0]] === area)
    .map(i => [
      i,
      boneLabel(i.split('/')[0]) +
        ' · ' +
        channelName(i) +
        ' · ' +
        i.split('/').slice(1).join('/') +
        (!C().channels[i].whole && C().channels[i].times.length >= 3 ? ' · 可塑' : ''),
    ]);
}
function list(prefer) {
  const q = $('filter').value.toLowerCase();
  let arr = options().filter(([k, v]) => (v + ' ' + k).toLowerCase().includes(q));
  $('assets').replaceChildren(...arr.map(([k, v]) => new Option(v, k)));
  id = arr.some(([k]) => k === prefer) ? prefer : (arr[0]?.[0] ?? '');
  $('assets').value = id;
  set('count', `${arr.length} 项`);
  if (mode === 'bone') renderBoneTree();
}
function field(label, value, fn, { type = 'number', choices, step = 'any', name } = {}) {
  let l = el('label');
  l.className = 'field';
  l.append(el('span', label));
  let inp = el(choices ? 'select' : 'input');
  if (choices) for (let [v, text] of choices) inp.add(new Option(text, v));
  else {
    inp.type = type;
    if (type === 'number') inp.step = step;
  }
  inp.value = value;
  inp.dataset.field = name || label;
  inp.onchange = () => {
    let v = type === 'number' && !choices ? inp.valueAsNumber : inp.value;
    if (typeof v === 'number' && !Number.isFinite(v)) {
      inp.value = value;
      return;
    }
    try {
      fn(v);
    } catch (e) {
      error(e);
      inp.value = value;
    }
  };
  l.append(inp);
  $('tools').append(l);
  return inp;
}
function btn(label, fn, active = false) {
  let b = el('button', label);
  b.className = active ? 'on' : '';
  b.onclick = fn;
  $('tools').append(b);
  return b;
}
function memo(s) {
  let x = el('p', s);
  x.className = 'memo';
  $('tools').append(x);
}
function badges() {
  if (!D) return;
  let changes = [
    'textures',
    'vertices',
    'keys',
    'events',
    'cameras',
    'hidden',
    'props',
    'cameraKeys',
    'skins',
    'marks',
    'masked',
    'recolors',
  ].some(k => Object.keys(D[k] || {}).length);
  set('dirty', D !== saved ? '● 未保存' : changes ? '草稿已保存' : '原始状态');
  $('undo').disabled = !undo.length;
  $('redo').disabled = !redo.length;
  $('save').disabled = opBusy || D === saved;
  $('preflight').disabled = opBusy;
  $('observe').disabled = opBusy || !clipName;
  $('build').disabled = opBusy || !changes;
}
// Copy only the branch being changed. Large PNG strings remain shared across history snapshots.
function replaceAt(root, path, v) {
  let p = { ...root },
    o = p,
    q = root;
  for (let i = 0; i < path.length - 1; i++) {
    let k = path[i];
    o[k] = { ...q?.[k] };
    o = o[k];
    q = q?.[k];
  }
  o[path.at(-1)] = v;
  return p;
}
function commit(path, v) {
  commitDraft(replaceAt(D, path, v));
}
function advanceDraftRevision() {
  draftRevision++;
  agentBasis = null;
}
function commitDraft(next) {
  if (gesture?.tx) endViewInput(null, true);
  undo.push(D);
  if (undo.length > 24) undo.shift();
  redo = [];
  D = next;
  advanceDraftRevision();
  lastTracks = null;
  badges();
  inspect();
  drawSoon();
}
async function undoRedo(back) {
  cancelCurveInput();
  if (gesture?.tx || gesture?.op === 'gizmo') endViewInput(null, true);
  let a = back ? undo : redo,
    b = back ? redo : undo;
  if (!a.length) return;
  let old = D;
  b.push(D);
  D = a.pop();
  advanceDraftRevision();
  keySelection = null;
  lastTracks = null;
  badges();
  for (let k of Object.keys(I.textures))
    if (old.textures[k] !== D.textures[k]) await imageFor(k, true);
  if (mode === 'parts') list(id);
  inspect();
  badges();
  drawSoon();
}
const imageJobs = {};
async function imageFor(i, force = false) {
  if (!force && img[i]) return img[i];
  let sig = D.textures[i] ?? null;
  if (imageJobs[i]?.sig === sig) return imageJobs[i].p;
  const promise = (async () => {
    let im = new Image();
    im.src = sig ? 'data:image/png;base64,' + sig : 'image?id=' + encodeURIComponent(i);
    await im.decode();
    let cv = document.createElement('canvas');
    cv.width = im.width;
    cv.height = im.height;
    cv.getContext('2d', { willReadFrequently: true }).drawImage(im, 0, 0);
    if ((D.textures[i] ?? null) === sig) {
      img[i] = cv;
      drawSoon();
    }
    return cv;
  })();
  imageJobs[i] = { sig, p: promise };
  return promise;
}
async function select(v, fit = true) {
  cancelCurveInput();
  endViewInput(null, true);
  id = v;
  anchor = '';
  if (fit) cam = null;
  vertex = 0;
  keyNo = 0;
  if (mode === 'tex' && id) await imageFor(id);
  if (mode === 'mesh' && id) {
    const k = id;
    mesh[k] ??= await api('mesh?id=' + encodeURIComponent(k));
    if (mesh[k].texture) await imageFor(mesh[k].texture);
  }
  if (mode === 'np' && id) setClock(D.events[id]?.firetime ?? I.events[id].fields.firetime);
  if (mode === 'bone' && id && C()) keyNo = nearestKey();
  if (mode === 'shot' && id) {
    shotKey = 0;
    if (fit) setClock(I.sceneCurves[id].keys[0].time);
  }
  inspect();
  drawSoon();
}
async function changeMode(m) {
  endViewInput(null, true);
  endFilmInput(null, true);
  filmView = { s: 1, x: 0, y: 0 };
  authorPick = null;
  $('newPart').hidden = m !== 'parts' || !I?.partAuthoring;
  $('poseMode').hidden = m !== 'bone';
  $('panView').hidden = $('panView').disabled = m === 'bone';
  if (m === 'bone') {
    panTool = false;
    $('panView').setAttribute('aria-pressed', 'false');
    $('panView').classList.remove('on');
  }
  autoFrame = true;
  const seq = ++rev;
  stop();
  video.pause();
  gesture = null;
  cancelCurveInput();
  mode = m;
  placeTransport(m);
  cam = null;
  id = '';
  $('filter').value = '';
  $('tools').replaceChildren();
  $('clipBox').hidden = !['bone', 'parts', 'cam'].includes(m);
  $('groupBox').hidden = !['parts', 'bone'].includes(m);
  $('scene').hidden = !['shot', 'np', 'cam'].includes(m);
  document.querySelector('main').classList.toggle('sequence', !$('scene').hidden);
  $('transport').hidden = !['bone', 'parts', 'np', 'shot', 'cam'].includes(m);
  $('curveBox').hidden = m !== 'bone';
  set('fit', ['bone', 'parts'].includes(m) ? '显示全身' : '适应画面');
  set('kind', modes[m][1]);
  set(
    'hint',
    modes[m][3] +
      (m === 'bone'
        ? ' 左键仅编辑骨骼；取景平移仅限右键／中键，滚轮缩放。空格／Alt＋左拖不响应；不修改动画坐标。'
        : ' 预览平移：右键／中键拖动，空格＋左键，或开启「平移」后左拖；滚轮缩放。') +
      (['np', 'shot', 'cam'].includes(m) ? ' 上方演出画面可直接左拖；仅调整预览取景。' : ''),
  );
  previewCursors();
  set('toolTitle', modes[m][2]);
  for (let b of $('tabs').children) b.classList.toggle('active', b.dataset.mode === m);
  if (['bone', 'parts', 'shot', 'np', 'cam'].includes(m)) {
    const cn = clipName;
    const [p, c] = await Promise.all([
      pose || api('pose'),
      clips[cn] || api('clip?id=' + encodeURIComponent(cn)),
      ...Object.keys(I.textures)
        .filter(i => i[0] === 'm')
        .map(i => imageFor(i)),
      ...Object.keys(D.vertices)
        .filter(i => !mesh[i])
        .map(async i => {
          mesh[i] = await api('mesh?id=' + encodeURIComponent(i));
          lastVerts = null;
        }),
    ]);
    pose = p;
    clips[cn] = c;
    if (seq !== rev) return;
    $('time').max = c.duration;
    setClock(0);
    setupGroups();
    if (['np', 'shot'].includes(m)) await loadFilm();
    if (seq !== rev) return;
  }
  if (m === 'np' || m === 'shot') {
    $('time').max = I.duration;
    setClock(0);
  }
  list();
  await select(id);
}
function currentXYZ() {
  return D.vertices[id]?.[vertex] ?? mesh[id]?.positions[vertex] ?? [0, 0, 0];
}
function setKey(n, value) {
  let ch = C().channels[id],
    keys = keysOf(),
    old = keys[n][1];
  if (ch.whole) for (let k of keys) k[1] = fr(k[1] + value - old);
  else keys[n][1] = value;
  putKeys(keys);
}
function nearestKey() {
  let ts = keysOf().map(k => k[0]);
  if (!ts.length) return 0;
  return ts.reduce((a, x, i) => (Math.abs(x - t) < Math.abs(ts[a] - t) ? i : a), 0);
}
function inspect() {
  if (!I) return;
  let tool = $('tools');
  tool.replaceChildren();
  if (mode === 'bone') renderBoneTree();
  $('curveBox').hidden = mode !== 'bone';
  set('title', id ? ($('assets').selectedOptions[0]?.textContent ?? id) : '没有匹配的资源');
  if (!id) {
    memo('没有可编辑项目。可清除筛选，或更换工程。');
    return;
  }
  if (mode === 'parts') partTools();
  if (mode === 'shot') shotTools();
  if (mode === 'tex') {
    let x = I.textures[id];
    if (I.lockedTextures.includes(id)) {
      memo('原图集同时用于锁定部件，仅供查看和导出。修改平面部件请用部件装配的专属 PNG。');
      btn('导出原始图集', () => downloadPNG(img[id], x.name + '.png'));
      return;
    }
    if (id.startsWith('n') && I.duration)
      btn('返回宝具播放', async () => {
        let st = lastFilmTime;
        await changeMode('np');
        setClock(st);
        drawSoon();
      });
    field('画笔颜色', color, v => (color = v), { type: 'color' });
    field('笔刷直径 / 像素', brush, v => {
      brush = clamp(v, 1, 256);
      inspect();
    });
    btn(
      erase ? '橡皮擦：开' : '橡皮擦：关',
      () => {
        erase = !erase;
        inspect();
      },
      erase,
    );
    btn('导入替换 PNG', () => $('importPng').click());
    btn('导出当前 PNG', () => {
      let a = el('a');
      a.download = x.name + '.png';
      a.href = img[id].toDataURL();
      a.click();
    });
    memo(`${x.w} × ${x.h}，按原始分辨率绘制。透明区域也能编辑。`);
  }
  if (mode === 'mesh' && mesh[id]) {
    let m = mesh[id],
      v = currentXYZ();
    field(
      '投影视图',
      plane,
      x => {
        if (gesture?.tx) endViewInput(null, true);
        plane = x;
        cam = null;
        inspect();
        drawSoon();
      },
      {
        choices: [
          ['ZY', '正视 · Z / Y'],
          ['XY', '侧视 · X / Y'],
          ['ZX', '俯视 · Z / X'],
        ],
      },
    );
    field(
      '顶点编号',
      vertex,
      n => {
        if (gesture?.tx) endViewInput(null, true);
        vertex = clamp(Math.round(n), 0, m.positions.length - 1);
        inspect();
        drawSoon();
      },
      { step: '1' },
    );
    if (vertexReason(m, vertex)) {
      memo(vertexReason(m, vertex));
      return;
    }
    for (let [i, k] of ['X', 'Y', 'Z'].entries())
      field(k, fr(v[i]), val => {
        let a = [...currentXYZ()];
        a[i] = val;
        commit(['vertices', id, String(vertex)], a);
      });
    btn(wire ? '隐藏线框' : '显示线框', () => {
      wire = !wire;
      inspect();
      drawSoon();
    });
    memo(`${m.positions.length} 个顶点，${m.triangles.length} 个三角面。保留拓扑、UV 和权重。`);
  }
  if (mode === 'bone' && C()) {
    let ch = C().channels[id];
    if (!ch) return;
    set('toolTitle', '关键帧');
    const context = el('div', boneLabel(id.split('/')[0]) + ' · ' + channelName(id));
    context.className = 'bone-context';
    tool.append(context);
    const fieldsStart = tool.children.length;
    let keys = keysOf();
    keyNo = clamp(keyNo, 0, keys.length - 1);
    field(
      '关键帧',
      String(keyNo),
      v => {
        stop();
        keyNo = +v;
        selectKeys([keyNo]);
        setClock(keys[keyNo][0]);
        inspect();
        drawSoon();
      },
      { choices: keys.map(([x], i) => [String(i), `${i + 1} · ${x.toFixed(3)} s`]) },
    );
    field('关键帧值', fr(keys[keyNo][1]), v => {
      selectKeys([keyNo]);
      setKey(keyNo, v);
    });
    let rate = C().sampleRate;
    if (!ch.whole) {
      field('关键帧时间 / 帧', fr(keys[keyNo][0] * rate), v => moveKey(keyNo, v / rate), {
        step: '1',
      });
    }
    const keyFields = el('div');
    keyFields.className = 'key-fields';
    keyFields.append(...Array.from(tool.children).slice(fieldsStart));
    tool.append(keyFields);
    if (!ch.whole) {
      const actionsStart = tool.children.length;
      btn('在播放位置加关键帧', () => insertKey(t));
      btn('删除当前关键帧', () => deleteKey(keyNo));
      const actions = el('div');
      actions.className = 'key-actions';
      actions.append(...Array.from(tool.children).slice(actionsStart));
      tool.append(actions);
    }
    btn('复制／镜像到其他骨骼或动作', openTransfer);
    batchTools(ch);
    if (posing) poseTools();
    const motionStart = tool.children.length;
    motionTools(ch);
    const motion = toolDetails(motionStart, '运动工具与说明', motionOpen);
    motion.ontoggle = () => {
      motionOpen = motion.open;
    };
    memo(
      ch.whole
        ? '此通道仅支持整条等量平移；调整一点会同步偏移其余关键帧。'
        : `可编辑 ${ch.storage} 通道。上下拖曲线上的关键帧改数值，左右拖改时间（按整帧，每秒 ${rate} 帧）；双击曲线加关键帧，Delete 删除。首尾关键帧不能删除或改时间。`,
    );
  }
  if (mode === 'np') {
    filmTools();
    let e = I.events[id],
      f = { ...e.fields, ...D.events[id] };
    memo(`${e.class} → ${e.target || '场景目标'}`);
    let labels = {
      firetime: '触发时间 / 秒',
      playbackSpeed: '播放速度',
      animationName: '角色动作',
      AnimationName: '素材动作',
      volume: '音量',
      nearClipPlane: '近裁剪面',
      farClipPlane: '远裁剪面',
      startTime: '片段起点 / 秒',
      stopTime: '片段终点 / 秒',
    };
    for (let [k, val] of Object.entries(f)) {
      let choices =
        k === 'animationName'
          ? Array.from(new Set([val, ...Object.keys(I.clips)])).map(n => [n, n])
          : undefined;
      field(
        labels[k] || k,
        typeof val === 'number' ? fr(val) : val,
        v => {
          if (k === 'firetime') {
            v = clamp(v, 0, I.duration);
            setClock(v);
          }
          if (k === 'volume') v = clamp(v, 0, 1);
          commit(['events', id, k], v);
          list(id);
        },
        { type: typeof val === 'number' ? 'number' : 'text', choices, name: k },
      );
    }
  }
  if (mode === 'cam') {
    cameraUse();
    let c = I.cameras[id],
      v = D.cameras[id] ?? c.xyz;
    for (let [i, k] of ['X', 'Y', 'Z'].entries())
      field(k, fr(v[i]), n => {
        let a = [...v];
        a[i] = n;
        commit(['cameras', id], a);
      });
    field(
      '投影平面',
      plane,
      x => {
        plane = x;
        cam = null;
        drawSoon();
      },
      {
        choices: [
          ['ZY', 'Z / Y'],
          ['XY', 'X / Y'],
          ['ZX', 'Z / X'],
        ],
      },
    );
    memo(c.state + ' · ' + c.action.split('.').at(-1));
  }
}
function patchedTracks(name = clipName) {
  if (lastTracks === D && tracks._clip === name) return tracks.value;
  let tr = structuredClone(clips[name].tracks),
    lists = [];
  for (let [tok, ed] of Object.entries(D.keys[name] ?? {})) {
    if (Array.isArray(ed)) {
      lists.push([tok, ed]);
      continue;
    }
    let [b, k, f] = tok.split('/'),
      ch = tr[b],
      split = ch[k + f],
      arr = split ?? ch[k];
    for (let [n, v] of Object.entries(ed)) arr[n][split ? 'value' : f] = v;
  }
  // Key numbers refer to the original keys, so the lists go in last, as in the export.
  replaceKeys(tr, lists);
  tracks = { _clip: name, value: tr };
  lastTracks = D;
  return tr;
}
// Put full key lists ([token, [[time, value], ...]] pairs) into Spine bone tracks, as
// visual_studio.replace_keys does for the export. A combined x/y timeline keeps the key
// times of both fields; a field without a list keeps its curve, sampled at the new times.
function replaceKeys(bones, lists) {
  let lines = new Map();
  for (let [tok, keys] of lists) {
    let [b, kind, f] = tok.split('/'),
      name = (f === 'x' || f === 'y') && bones[b][kind + f] ? kind + f : kind;
    if (!lines.has(b + '/' + name)) lines.set(b + '/' + name, { b, kind, name, lists: {} });
    lines.get(b + '/' + name).lists[name === kind ? f : 'value'] = keys;
  }
  for (let { b, kind, name, lists: by } of lines.values()) {
    let old = bones[b][name] ?? [],
      def = kind === 'scale' ? 1 : 0,
      fields = name === 'translate' || name === 'scale' ? ['x', 'y'] : ['value'],
      curves = Object.fromEntries(
        fields.map(f => [f, by[f] ? by[f].map(([time, v]) => ({ time, [f]: v })) : old]),
      ),
      times = [...new Set(fields.flatMap(f => curves[f].map(k => k.time || 0)))].sort(
        (p, q) => p - q,
      );
    bones[b] = {
      ...bones[b],
      [name]: times.map(time => ({
        time,
        ...Object.fromEntries(fields.map(f => [f, sample(curves[f], time, f, def)])),
      })),
    };
  }
}
const axes = () => ['XYZ'.indexOf(plane[0]), 'XYZ'.indexOf(plane[1])];
function range(xs, cut = 0) {
  let a = xs.filter(Number.isFinite).sort((x, y) => x - y);
  if (!a.length) return [-1, 1];
  return [a[Math.floor((a.length - 1) * cut)], a[Math.ceil((a.length - 1) * (1 - cut))]];
}
function fit(xs, ys, cut = 0) {
  let [x, X] = range(xs, cut),
    [y, Y] = range(ys, cut);
  let s = Math.min((W * 0.87) / Math.max(0.01, X - x), (H * 0.83) / Math.max(0.01, Y - y));
  return { s, x: W / 2 - ((X + x) * s) / 2, y: H / 2 + ((Y + y) * s) / 2 };
}
function circle(x, y, r, col) {
  g.fillStyle = col;
  g.beginPath();
  g.arc(x, y, r, 0, Math.PI * 2);
  g.fill();
}
function line(x, y, X, Y, col, width = 1) {
  g.strokeStyle = col;
  g.lineWidth = width;
  g.beginPath();
  g.moveTo(x, y);
  g.lineTo(X, Y);
  g.stroke();
}
function text(s, x, y, c = '#d9e8e9') {
  g.fillStyle = c;
  g.font = '12px system-ui';
  g.fillText(s, x, y);
}
function sizeCanvas(c) {
  let w = c.clientWidth,
    h = c.clientHeight,
    d = Math.min(2, devicePixelRatio);
  if (c.width !== Math.round(w * d) || c.height !== Math.round(h * d)) {
    c.width = Math.round(w * d);
    c.height = Math.round(h * d);
  }
  return [w, h, d];
}
function lane(cls) {
  if (/Camera/.test(cls)) return 0;
  if (/Audio|Bgm/.test(cls)) return 1;
  if (/Anim|Chr/.test(cls)) return 2;
  if (/Bg|CutIn/.test(cls)) return 3;
  if (/Effect|Fade/.test(cls)) return 4;
  return 5;
}
function timeline() {
  let names = ['镜头', '声音', '角色', '背景 / 特写', '特效', '其他'],
    l = 66,
    r = W - 17,
    top = 34,
    rh = Math.max(15, (H - 65) / 6),
    pos = v => l + (v / I.duration) * (r - l);
  hit = [];
  for (let j = 0; j < 6; j++) {
    let y = top + j * rh;
    line(4, y, W - 5, y, '#45606a');
    text(names[j], 6, y + rh * 0.56);
  }
  for (let i = 0; i <= 5; i++) {
    let x = pos((I.duration * i) / 5);
    text(fr((I.duration * i) / 5) + 's', x - 7, 20);
    line(x, 28, x, H - 20, '#34505b');
  }
  let grouped = new Map();
  for (let [k, e] of Object.entries(I.events)) {
    let ln = lane(e.class),
      v =
        gesture?.op === 'event' && gesture.id === k
          ? gesture.value
          : (D.events[k]?.firetime ?? e.fields.firetime),
      x = pos(v),
      base = ln + ':' + Math.round(x / 12),
      num = grouped.get(base) || 0;
    grouped.set(base, num + 1);
    let y = top + rh * (ln + 0.25 + (num % 3) * 0.24);
    hit.push({ k, x, y });
    circle(x, y, k === id ? 6 : 4, k === id ? '#ffd37e' : '#7bd4c3');
  }
  line(pos(t), 25, pos(t), H - 20, '#f2c676', 1.5);
  set('stamp', `${Object.keys(I.events).length} 个事件 · 拖动节点改时间，不模拟粒子与音频`);
}
// A bone channel's keys in the draft, as [time, value] pairs. The draft stores either
// {key number: value} on the original keys or, once keys are added, deleted or moved,
// the full list (channels that are not `whole` only).
function keysOf(tok = id, name = clipName) {
  let ch = clips[name]?.channels[tok],
    ed = D.keys[name]?.[tok];
  if (!ch) return [];
  if (Array.isArray(ed)) return ed.map(k => [...k]);
  return ch.times.map((s, i) => [s, ed?.[i] ?? ch.values[i]]);
}
// The keys on screen: those of a drag in progress, else the draft's.
function liveKeys() {
  return liveLists().find(([k]) => k === id)?.[1] ?? keysOf();
}
// The channels a drag in progress is changing, as [token, keys] pairs.
function liveLists() {
  if (curveDrag) return [[id, curveDrag.keys]];
  if (gesture?.op === 'gizmo') return [[id, gesture.keys]];
  if (gesture?.op === 'pose') return Object.entries(editPreview(gesture)?.keys ?? {});
  return [];
}
// D.keys with channel tok of this clip set to keys, in the smallest draft form: no entry
// for the original keys, key numbers when only values changed, else the full list.
function withKeys(all, tok, keys, name = clipName) {
  let ch = clips[name].channels[tok],
    same = keys.length === ch.times.length && keys.every(([s], i) => s === ch.times[i]),
    ed = keys;
  if (same) {
    ed = {};
    keys.forEach(([, v], i) => {
      if (v !== ch.values[i]) ed[i] = v;
    });
  }
  let edits = { ...all[name] };
  all = { ...all };
  if (same && !Object.keys(ed).length) delete edits[tok];
  else edits[tok] = ed;
  if (Object.keys(edits).length) all[name] = edits;
  else delete all[name];
  return all;
}

// Transfers are planned against a fixed draft snapshot and committed as one undo step.
let transfer = null,
  transferRevision = 0;
function invalidateTransfer(message = '选择目标后生成预览。') {
  transferRevision++;
  if (transfer) transfer.preview = null;
  $('transferApply').disabled = true;
  $('transferPlot').hidden = true;
  delete $('transferDialog').dataset.preview;
  set('transferStatus', message);
}
function transferValue(tr, token, time) {
  const [bone, kind, axis] = token.split('/'),
    ts = tr[bone] ?? {},
    split = ts[kind + axis];
  return transferSample(split ?? ts[kind], time, split ? 'value' : axis, kind === 'scale' ? 1 : 0);
}
function transferFrame(name, boneName, time, tr, matrices) {
  const bone = pose.bones.find(b => b.name === boneName),
    index = pose._idx ?? Object.fromEntries(pose.bones.map((b, i) => [b.name, i])),
    parent = matrices[index[bone.parent]] ?? [1, 0, 0, 1, 0, 0],
    value = (kind, axis, original = false) =>
      transferValue(original ? clips[name].tracks : tr, boneName + '/' + kind + '/' + axis, time),
    sx = (bone.scaleX ?? 1) * value('scale', 'x'),
    rotation = (bone.rotation || 0) + value('rotate', 'value'),
    shearX = (bone.shearX || 0) + value('shear', 'x'),
    shearY = (bone.shearY || 0) + value('shear', 'y'),
    a = ((rotation + shearX) * Math.PI) / 180,
    b = ((rotation + 90 + shearY) * Math.PI) / 180,
    x = [Math.cos(a) * (bone.scaleX ?? 1), Math.sin(a) * (bone.scaleX ?? 1)],
    y = [Math.cos(b) * (bone.scaleY ?? 1), Math.sin(b) * (bone.scaleY ?? 1)];
  return {
    parent,
    angle:
      Math.abs(sx) < 1e-8
        ? NaN
        : (bone.rotation || 0) + value('rotate', 'value', true) + shearX + (sx < 0 ? 180 : 0),
    basis: [
      parent[0] * x[0] + parent[1] * x[1],
      parent[0] * y[0] + parent[1] * y[1],
      parent[2] * x[0] + parent[3] * x[1],
      parent[2] * y[0] + parent[3] * y[1],
    ],
  };
}
async function transferTargets() {
  invalidateTransfer('正在读取目标动作…');
  const context = transfer,
    seq = transferRevision,
    name = $('transferClip').value;
  $('transferBone').replaceChildren();
  $('transferPreview').disabled = true;
  try {
    const clip = clips[name] ?? (await api('clip?id=' + encodeURIComponent(name)));
    clips[name] = clip;
    if (transfer !== context || seq !== transferRevision) return;
    const [bone, kind, axis] = context.token.split('/'),
      mirror = $('transferMode').value === 'mirror',
      pairs = mirrorCandidates(pose.bones, bone);
    if (mirror && pairs.length !== 1)
      throw Error(
        pairs.length
          ? '左右骨名称存在歧义，无法自动配对'
          : '没有唯一的左右对应骨；可改用本地曲线复制',
      );
    const candidates = Object.keys(clip.channels)
      .filter(tok => tok.endsWith('/' + kind + '/' + axis))
      .map(tok => tok.split('/')[0])
      .filter(b => !mirror || b === pairs[0]);
    for (const b of candidates) $('transferBone').append(new Option(b, b));
    if (!candidates.length) throw Error('目标动作没有匹配的可编辑通道（缺失或已锁定）');
    if (candidates.includes(bone)) $('transferBone').value = bone;
    else if (candidates.includes(pairs[0])) $('transferBone').value = pairs[0];
    $('transferPreview').disabled = false;
    set(
      'transferStatus',
      mirror
        ? '镜像同类通道的草稿差量，叠加到目标原始动作；平移／缩放按 XY 联动。'
        : '复制当前整条本地数值曲线，替换目标所选通道。',
    );
  } catch (e) {
    if (transfer === context && seq === transferRevision)
      set('transferStatus', '无法预览：' + e.message);
  }
}
function openTransfer() {
  stop();
  cancelCurveInput();
  gesture = null;
  transfer = { source: clipName, token: id, draft: D, preview: null };
  const [bone, kind, axis] = id.split('/');
  set('transferSource', clipName + ' · ' + bone + ' · ' + kind + '/' + axis);
  $('transferClip').replaceChildren(...Object.keys(I.clips).map(n => new Option(n, n)));
  $('transferClip').value = clipName;
  $('transferMode').value = 'copy';
  $('transferTiming').value = 'fit';
  $('transferDialog').showModal();
  transferTargets();
}
function plotTransfer(plan, targetName) {
  const canvas = $('transferPlot'),
    dialog = $('transferDialog'),
    style = getComputedStyle(dialog),
    width = Math.max(
      240,
      Math.floor(
        dialog.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight),
      ),
    ),
    row = 145;
  canvas.width = width;
  canvas.height = row * plan.lists.length;
  canvas.hidden = !plan.lists.length;
  const c = canvas.getContext('2d');
  c.fillStyle = '#23323a';
  c.fillRect(0, 0, width, canvas.height);
  plan.lists.forEach(([tok, keys], i) => {
    const before = keysOf(tok, targetName),
      all = [...keys, ...before].map(k => k[1]),
      lo = Math.min(...all),
      hi = Math.max(...all),
      padding = Math.max((hi - lo) * 0.12, 0.1),
      x = t => 58 + ((t - plan.range[0]) / (plan.range[1] - plan.range[0])) * (width - 76),
      y = v => i * row + 30 + ((hi + padding - v) / (hi - lo + 2 * padding)) * (row - 58);
    c.font = '12px sans-serif';
    c.fillStyle = '#e2eff1';
    c.fillText(tok.split('/').slice(-2).join('/'), 12, i * row + 18);
    for (const [points, color] of [
      [before, '#a0afb8'],
      [keys, '#ffd37e'],
    ]) {
      c.beginPath();
      c.strokeStyle = color;
      c.lineWidth = 1.5;
      points.forEach(([t, v], n) => (n ? c.lineTo(x(t), y(v)) : c.moveTo(x(t), y(v))));
      c.stroke();
    }
    c.fillStyle = '#a0afb8';
    c.fillText(lo.toFixed(3), 4, i * row + row - 24);
    c.fillText(hi.toFixed(3), 4, i * row + 40);
    c.fillText(plan.range[0].toFixed(3) + ' s', 58, i * row + row - 6);
    c.fillText(plan.range[1].toFixed(3) + ' s', width - 65, i * row + row - 6);
  });
}
function previewTransfer() {
  invalidateTransfer();
  try {
    const context = transfer;
    if (!context || D !== context.draft || context.source !== clipName || context.token !== id)
      throw Error('草稿或源通道已改变，请关闭后重新打开');
    const targetName = $('transferClip').value,
      targetBone = $('transferBone').value,
      mode = $('transferMode').value,
      timing = $('transferTiming').value,
      [bone, kind] = context.token.split('/'),
      source = clips[context.source],
      target = clips[targetName];
    if (!targetBone || !target) throw Error('请先选择可编辑的目标');
    if (
      context.source === targetName &&
      context.token === targetBone + '/' + context.token.split('/').slice(1).join('/')
    )
      throw Error('源和目标是同一通道，请选择另一根骨骼或动作');
    if (mode === 'mirror') {
      const pairs = mirrorCandidates(pose.bones, bone);
      if (pairs.length !== 1 || targetBone !== pairs[0])
        throw Error('镜像目标必须是唯一的左右对应骨');
      if (context.source === targetName) {
        const parents = Object.fromEntries(pose.bones.map(b => [b.name, b.parent]));
        const ancestor = (a, b) => {
          const seen = new Set();
          while (b && !seen.has(b)) {
            if (a === b) return true;
            seen.add(b);
            b = parents[b];
          }
          return false;
        };
        if (ancestor(bone, targetBone) || ancestor(targetBone, bone))
          throw Error('源和目标存在父子依赖，无法独立镜像');
      }
    }
    const sourceTracks = patchedTracks(context.source),
      targetTracks = patchedTracks(targetName),
      frames = new Map(),
      plan = planTransfer({
        source,
        target,
        token: context.token,
        targetBone,
        mode,
        timing,
        knots: Object.keys(source.channels)
          .filter(tok => tok.startsWith(bone + '/' + kind + '/'))
          .flatMap(tok => keysOf(tok, context.source).map(k => k[0])),
        value: (side, tok, time, original) =>
          transferValue(
            original
              ? (side === 'source' ? source : target).tracks
              : side === 'source'
                ? sourceTracks
                : targetTracks,
            tok,
            time,
          ),
        frame: (s, t) => {
          const key = s + ':' + t;
          if (!frames.has(key))
            frames.set(key, [
              transferFrame(context.source, bone, s, sourceTracks, bonesAt(pose, sourceTracks, s)),
              transferFrame(
                targetName,
                targetBone,
                t,
                targetTracks,
                bonesAt(pose, targetTracks, t),
              ),
            ]);
          return frames.get(key);
        },
      });
    const changed = plan.lists.filter(([tok, keys]) => !sameKeys(keys, keysOf(tok, targetName)));
    plan.lists = changed;
    context.preview = { ...plan, targetName, targetBone, draft: D };
    $('transferDialog').dataset.preview = JSON.stringify({
      source: context.source,
      token: context.token,
      targetName,
      targetBone,
      mode,
      timing,
      ...plan,
    });
    set(
      'transferStatus',
      changed.length
        ? targetName +
            ' · ' +
            targetBone +
            '\n' +
            plan.notes.join('；') +
            '\n灰色：目标当前草稿；黄色：复制结果。将覆盖这些目标通道的已有改动；一次撤销可整体恢复。\n按编辑器二维坐标转换，整帧之间线性插值；半帧采样最大差 ' +
            plan.maxBetweenFrameError.toPrecision(3) +
            '（通道单位），不等同于游戏运行验证。'
        : '目标曲线已相同，无需写入。',
    );
    plotTransfer(plan, targetName);
    $('transferApply').disabled = !changed.length;
  } catch (e) {
    set('transferStatus', '无法预览：' + e.message);
  }
}
$('transferMode').onchange = transferTargets;
$('transferClip').onchange = transferTargets;
$('transferBone').onchange = () => invalidateTransfer();
$('transferTiming').onchange = () => invalidateTransfer();
$('transferPreview').onclick = previewTransfer;
$('transferClose').onclick = () => $('transferDialog').close();
$('transferDialog').onclose = () => {
  transfer = null;
  invalidateTransfer();
};
$('transferApply').onclick = () => {
  const plan = transfer?.preview;
  if (!plan || D !== plan.draft || transfer.source !== clipName || transfer.token !== id) {
    invalidateTransfer('草稿或源通道已改变，请重新打开并预览。');
    return;
  }
  let all = D.keys;
  for (const [tok, keys] of plan.lists) all = withKeys(all, tok, keys, plan.targetName);
  $('transferDialog').close();
  commitDraft({ ...D, keys: all });
  set(
    'status',
    '已复制到 ' +
      plan.targetName +
      ' · ' +
      plan.targetBone +
      '；' +
      plan.lists.length +
      ' 个通道，一次撤销可恢复。',
  );
};

function putKeys(keys, tok = id) {
  if (sameKeys(keys, keysOf(tok))) {
    inspect();
    drawSoon();
    return;
  }
  commitDraft({ ...D, keys: withKeys(D.keys, tok, keys) });
}
// Several channels in one undo step; lists holds [token, keys] pairs.
function putChannels(lists) {
  let all = D.keys;
  for (let [tok, keys] of lists) all = withKeys(all, tok, keys);
  commitDraft({ ...D, keys: all });
}
// New key times must be whole frames of the clip (multiples of 1/sampleRate s).
const onFrame = s => Math.round(s * C().sampleRate) / C().sampleRate;
function insertKey(time) {
  let ch = C()?.channels[id];
  if (!ch) return;
  if (ch.whole) {
    error(Error('此通道只能整条偏移，不能加关键帧'));
    return;
  }
  let keys = keysOf(),
    s = onFrame(time),
    at = keys.findIndex(([x]) => x > s - 1e-6);
  if (at >= 0 && Math.abs(keys[at][0] - s) <= 1e-6) {
    keyNo = at;
    selectKeys([at], keys);
    setClock(keys[at][0]);
    inspect();
    drawSoon();
    return;
  }
  if (at <= 0) {
    error(Error('只能在首尾关键帧之间加关键帧'));
    return;
  }
  let [a, va] = keys[at - 1],
    [b, vb] = keys[at];
  keys.splice(at, 0, [s, fr(va + ((vb - va) * (s - a)) / (b - a))]);
  keyNo = at;
  selectKeys([at], keys);
  setClock(s);
  putKeys(keys);
}
function deleteKey(n) {
  let ch = C()?.channels[id],
    keys = keysOf();
  if (!ch) return;
  if (ch.whole || n <= 0 || n >= keys.length - 1) {
    error(Error(ch.whole ? '此通道只能整条偏移，不能删关键帧' : '首尾关键帧不能删除'));
    return;
  }
  keys.splice(n, 1);
  keyNo = keys.reduce((a, [x], i) => (Math.abs(x - t) < Math.abs(keys[a][0] - t) ? i : a), 0);
  selectKeys([keyNo], keys);
  putKeys(keys);
}
// Selection belongs to one exact key timeline, so undo or a channel switch cannot
// reinterpret stale indices as a different set of keys. Playback may move the active point.
function selectKeys(indices, keys = keysOf()) {
  keySelection = {
    clip: clipName,
    channel: id,
    times: keys.map(k => k[0]).join(','),
    indices: [...new Set(indices)].sort((a, b) => a - b),
  };
}
function selectedKeys(keys = keysOf()) {
  if (
    !keySelection ||
    keySelection.clip !== clipName ||
    keySelection.channel !== id ||
    keySelection.times !== keys.map(k => k[0]).join(',')
  )
    selectKeys([clamp(keyNo, 0, keys.length - 1)], keys);
  return keySelection.indices.filter(i => i >= 0 && i < keys.length);
}
function followKey(n) {
  const follow = selectedKeys().length === 1;
  keyNo = n;
  if (follow) selectKeys([n]);
}
function applyBatch(fn) {
  stop();
  cancelCurveInput();
  try {
    const before = keysOf(),
      indices = selectedKeys(before);
    const result = fn(before, indices);
    if (!result) return;
    const keys = Array.isArray(result) ? result : result.keys;
    selectKeys(result.indices ?? indices, keys);
    if (keySelection.indices.length) keyNo = keySelection.indices[0];
    putKeys(keys);
  } catch (e) {
    error(e);
  }
}
function copySelected() {
  const keys = keysOf(),
    indices = selectedKeys(keys);
  if (!indices.length || C().channels[id].whole) return;
  keyClipboard = { clip: clipName, channel: id, keys: indices.map(i => [...keys[i]]) };
  set('status', '已复制 ' + indices.length + ' 点；在本通道的播放位置粘贴，重合点替换数值。');
  inspect();
}
const canPaste = () =>
  keyClipboard?.clip === clipName && keyClipboard.channel === id && !C()?.channels[id]?.whole;
function pasteSelected() {
  if (canPaste()) applyBatch(keys => pasteKeys(keys, keyClipboard.keys, t, C().sampleRate));
}
function deleteSelected() {
  if (C().channels[id].whole) {
    error(Error('此通道只能整条偏移，不能删关键帧'));
    return;
  }
  applyBatch((keys, indices) => {
    const removable = new Set(indices.filter(i => i > 0 && i < keys.length - 1));
    if (!removable.size) {
      error(Error('首尾关键帧不能删除'));
      return;
    }
    const next = keys.filter((_, i) => !removable.has(i));
    keyNo = Math.min(keyNo, next.length - 1);
    set('status', '已删除 ' + removable.size + ' 点；首尾点保留。');
    return { keys: next, indices: [keyNo] };
  });
}
function originalValue(s) {
  const [bn, kind, axis] = id.split('/'),
    tr = C().tracks[bn] ?? {},
    split = tr[kind + axis];
  return sample(split ?? tr[kind], s, split ? 'value' : axis, kind === 'scale' ? 1 : 0);
}
function batchTools(ch) {
  const indices = selectedKeys(),
    start = $('tools').children.length;
  const details = el('details'),
    summary = el('summary', '已选 ' + indices.length + ' 点 · 批量编辑');
  details.className = 'batch-tools';
  details.open = batchOpen || indices.length > 1;
  details.ontoggle = () => {
    batchOpen = details.open;
  };
  details.append(summary);
  const has = indices.length > 0;
  btn('全选本通道', () => {
    selectKeys(keysOf().map((_, i) => i));
    inspect();
    drawSoon();
  });
  btn('清空选点', () => {
    selectKeys([]);
    inspect();
    drawSoon();
  });
  field('选中点数值偏移', batchOffset, v => {
    batchOffset = v;
  });
  btn(ch.whole ? '应用整条偏移' : '应用选点偏移', () => {
    if (batchOffset)
      applyBatch((keys, sel) => valueKeys(keys, sel, v => v + batchOffset, ch.whole));
  }).disabled = !has;
  if (!ch.whole) {
    field(
      '选中点时间偏移 / 帧',
      batchFrames,
      v => {
        batchFrames = Math.round(v);
      },
      { step: '1' },
    );
    btn('应用时间偏移', () =>
      applyBatch((keys, sel) => shiftKeys(keys, sel, batchFrames, C().sampleRate)),
    ).disabled = !has;
    field('选中点数值倍率', batchFactor, v => {
      batchFactor = v;
    });
    field('数值缩放中心', batchPivot, v => {
      batchPivot = v;
    });
    btn('应用数值缩放', () => {
      if (batchFactor !== 1)
        applyBatch((keys, sel) =>
          valueKeys(keys, sel, v => batchPivot + (v - batchPivot) * batchFactor),
        );
    }).disabled = !has;
    btn('平滑选中点', () => applyBatch(smoothKeys)).disabled = !has;
    btn('复制选中点', copySelected).disabled = !has;
    btn('粘贴到播放位置', pasteSelected).disabled = !canPaste();
    btn('删除选中点', deleteSelected).disabled = !has;
    btn('恢复选中点数值', () =>
      applyBatch((keys, sel) => {
        const selected = new Set(sel);
        return keys.map(([s, v], i) => [s, selected.has(i) ? originalValue(s) : v]);
      }),
    ).disabled = !has;
  }
  const restore = btn('恢复本通道原始曲线', () =>
    applyBatch(() => {
      const keys = ch.times.map((s, i) => [s, ch.values[i]]);
      keyNo = clamp(keyNo, 0, keys.length - 1);
      return { keys, indices: [keyNo] };
    }),
  );
  restore.disabled = !D.keys[clipName]?.[id];
  btn(originalCurve ? '隐藏原曲线对照' : '显示原曲线对照', () => {
    originalCurve = !originalCurve;
    inspect();
    drawSoon();
  });
  memo(
    ch.whole
      ? '本通道仅支持整条等量偏移和整条恢复。'
      : '空白处拖框选；Shift 点击增减、Shift 框选追加；Ctrl+A/C/V 在曲线内操作。成组拖动保持顺序、按整帧吸附；含首尾点时只能改值。平滑为一次半强度邻点加权，首尾值保留。恢复选点保留时间；整条恢复同时还原增删与时间。',
  );
  details.append(...Array.from($('tools').children).slice(start));
  $('tools').append(restore, details);
}

function moveKey(n, time) {
  let keys = keysOf();
  if (C().channels[id].whole || n <= 0 || n >= keys.length - 1) throw Error('首尾关键帧不能改时间');
  let s = Math.abs(time - keys[n][0]) < 1e-6 ? keys[n][0] : onFrame(time);
  if (!(s > keys[n - 1][0] + 1e-6 && s < keys[n + 1][0] - 1e-6))
    throw Error('新时间必须在相邻两个关键帧之间');
  if (s === keys[n][0]) return;
  keys[n][0] = s;
  selectKeys([n], keys);
  setClock(s);
  putKeys(keys);
}
// Pose mode edits a whole bone at the playback position: its rotate channel with the ring
// and its translate x/y channels with the cross. It only edits channels the clip already has.
function poseChannels(bn) {
  let ch = C()?.channels ?? {};
  return {
    rotate: [bn + '/rotate/value'].filter(k => ch[k]),
    move: [bn + '/translate/x', bn + '/translate/y'].filter(k => ch[k]),
  };
}
const keyAt = (keys, s) => keys.findIndex(([x]) => Math.abs(x - s) <= 1e-6);
// The value of channel tok at time s, sampled as the preview does.
function trackValue(tok, s) {
  let [b, k, f] = tok.split('/'),
    tr = patchedTracks()[b] ?? {},
    split = tr[k + f];
  return sample(split ?? tr[k], s, split ? 'value' : f, k === 'scale' ? 1 : 0);
}
// Where a pose edit of the channels toks goes: the playback position if each of them has a
// key there, else the nearest whole frame. A channel without a key at that time gets one,
// with the value it already has there. A `whole` channel moves as a whole instead (at = -1).
function posePlan(toks) {
  let whole = k => C().channels[k].whole,
    s = toks.every(k => whole(k) || keyAt(keysOf(k), t) >= 0) ? t : onFrame(t),
    plan = { time: s, keys: {}, at: {}, base: {} };
  for (let k of toks) {
    let keys = keysOf(k),
      i = keyAt(keys, s);
    plan.base[k] = i >= 0 ? keys[i][1] : trackValue(k, s);
    if (i < 0 && !whole(k)) {
      i = keys.findIndex(([x]) => x > s);
      if (i <= 0) throw Error('只能在首尾关键帧之间加关键帧');
      keys.splice(i, 0, [s, fr(plan.base[k])]);
    }
    plan.keys[k] = keys;
    plan.at[k] = whole(k) ? -1 : i;
  }
  return plan;
}
// The plan's keys with deltas[token] added at the plan's time, as [token, keys] pairs.
function poseKeys(plan, deltas) {
  return Object.entries(deltas).map(([k, d]) => [
    k,
    plan.keys[k].map(([s, v], i) => [s, plan.at[k] < 0 || i === plan.at[k] ? fr(v + d) : v]),
  ]);
}
// Store a pose edit as one undo step. Returns false if it changes nothing.
function putPose(plan, deltas) {
  let lists = poseKeys(plan, Object.fromEntries(Object.entries(deltas).filter(([, d]) => fr(d))));
  if (!lists.length) return false;
  setClock(plan.time);
  keyNo = lists.some(([k]) => k === id) && plan.at[id] >= 0 ? plan.at[id] : nearestKey();
  putChannels(lists);
  return true;
}
// The viewport belongs to a clip, not to the editable draft. Neither zooming nor
// seeking changes a key. Original key indices are retained even outside the window.
const curve = $('curve'),
  overview = $('navigator');
let windowClip = '',
  winStart = 0,
  winSpan = 0,
  curveGesture = null,
  navGesture = null;
const clipDuration = () => Math.max(0.00001, Number(C()?.duration) || 0.00001);
function initWindow() {
  const d = clipDuration();
  const signature = clipName + ':' + d;
  if (windowClip !== signature || !(winSpan > 0)) {
    windowClip = signature;
    winStart = 0;
    winSpan = d;
  }
  winSpan = Math.min(winSpan, d);
  winStart = clamp(winStart, 0, d - winSpan);
}
function placeTransport(m) {
  const bone = m === 'bone',
    tr = $('transport');
  document.querySelector('main').classList.toggle('bone-layout', bone);
  $('assets').hidden = bone;
  $('boneTree').hidden = $('boneLegend').hidden = !bone;
  $('onionSkin').hidden = $('boneLines').hidden = !bone;
  $('onionLegend').hidden = !bone || !onionSkin || !C()?.channels[id];
  updateTimelineView();
  if (bone) $('dockTransport').append(tr);
  else $('hint').before(tr);
  $('curveBox').hidden = !bone;
  curveGeom = null;
  curvePts = [];
}
function cancelCurveInput() {
  if (curveGesture?.type === 'box') keySelection = curveGesture.before;
  curveGesture = null;
  navGesture = null;
  sheetGesture = null;
  if (curveDrag) {
    curveDrag = null;
    lastTracks = null;
  }
}
function revealClock() {
  if (!C()) return;
  initWindow();
  if (t < winStart - 1e-7 || t > winStart + winSpan + 1e-7)
    winStart = clamp(t - winSpan * (playing ? 0.12 : 0.5), 0, clipDuration() - winSpan);
}
function zoomWindow(factor, anchor, ratio) {
  if (!C() || curveDrag) return;
  initWindow();
  const d = clipDuration();
  if (anchor === undefined) {
    anchor = t >= winStart && t <= winStart + winSpan ? t : winStart + winSpan / 2;
    ratio = (anchor - winStart) / winSpan;
  }
  winSpan = clamp(winSpan * factor, Math.min(d, Math.max(d / 512, 1 / 120)), d);
  winStart = clamp(anchor - clamp(ratio, 0, 1) * winSpan, 0, d - winSpan);
  drawSoon();
}
function panWindow(start) {
  winStart = clamp(start, 0, clipDuration() - winSpan);
  drawSoon();
}
function stepKey(dir) {
  const ts = keysOf().map(k => k[0]);
  if (!ts.length) return;
  stop();
  let k = dir > 0 ? ts.findIndex(v => v > t + 1e-7) : ts.findLastIndex(v => v < t - 1e-7);
  if (k < 0) k = dir > 0 ? ts.length - 1 : 0;
  keyNo = k;
  selectKeys([k]);
  setClock(ts[k]);
  inspect();
  drawSoon();
}
function niceStep(raw) {
  const mag = 10 ** Math.floor(Math.log10(Math.max(raw, 1e-9))),
    v = raw / mag;
  return (v <= 1 ? 1 : v <= 2 ? 2 : v <= 5 ? 5 : 10) * mag;
}
function overviewDraw(d) {
  const [w, h, dpr] = sizeCanvas(overview);
  if (!w || !h) return;
  if (perf) perf.overviewDraws++;
  const ctx = overview.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const x = (winStart * w) / d,
    width = (winSpan * w) / d;
  ctx.fillStyle = '#a7d6c9';
  ctx.fillRect(x, 1, width, h - 2);
  ctx.strokeStyle = '#397c70';
  ctx.strokeRect(x + 0.5, 1.5, Math.max(0.5, width - 1), Math.max(1, h - 3));
  ctx.fillStyle = '#854b18';
  ctx.fillRect(clamp((t * w) / d, 0, w - 2), 0, 2, h);
}
function graph() {
  const [w, h, dpr] = sizeCanvas(curve);
  if (!w || !h) return;
  if (perf) perf.curveDraws++;
  const ctx = curve.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const ch = C()?.channels[id];
  curvePts = [];
  curveGeom = null;
  delete curve.dataset.keyState;
  initWindow();
  const d = clipDuration(),
    start = winStart,
    end = start + winSpan,
    left = Math.min(58, w * 0.15),
    right = w - 12,
    top = 29,
    bottom = h - 12,
    pw = Math.max(1, right - left),
    ph = Math.max(1, bottom - top),
    px = time => left + ((time - start) / winSpan) * pw;
  ctx.font = '11px Consolas,monospace';
  ctx.lineWidth = 1;
  const line = (x, y, X, Y, color) => {
    ctx.strokeStyle = color;
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(X, Y);
    ctx.stroke();
  };
  ctx.fillStyle = '#293d45';
  ctx.fillRect(0, 0, w, 21);
  ctx.fillStyle = '#bbcfcd';
  ctx.fillText('时间 s', 6, 14);
  const step = niceStep((winSpan * 66) / pw),
    prec = clamp(-Math.floor(Math.log10(step)), 0, 4);
  for (let n = Math.ceil(start / step - 1e-8); n * step <= end + 1e-8; n++) {
    const x = px(n * step);
    line(x, 19, x, h, '#385057');
    ctx.fillStyle = '#b3cac7';
    ctx.fillText((n * step).toFixed(prec), clamp(x + 2, left, w - 34), 14);
  }
  timelineWindow();
  $('prevKey').disabled = !ch || t <= ch.times[0] + 1e-7;
  $('nextKey').disabled = !ch || t >= ch.times.at(-1) - 1e-7;
  if (!ch) {
    set('channelLabel', clipName);
    set('curveReadout', '选择可编辑的骨骼通道');
    return;
  }
  const keys = liveKeys(),
    ts = keys.map(k => k[0]),
    v = keys.map(k => k[1]),
    n = v.length,
    ki = clamp(keyNo, 0, n - 1);
  let lo = 0,
    hi = n - 1;
  while (lo + 1 < n && ts[lo + 1] < start) lo++;
  while (hi > 0 && ts[hi - 1] > end) hi--;
  const selected = new Set(selectedKeys()),
    compare = originalCurve && D.keys[clipName]?.[id],
    original = compare ? ch.times.map((s, i) => [s, ch.values[i]]) : [],
    local = v
      .slice(lo, hi + 1)
      .concat(original.filter(([s]) => s >= start && s <= end).map(k => k[1]));
  // A flat channel still gets room to drag a key: at least ±2 (° or px), ±0.02 for scale.
  let min = Math.min(...local),
    max = Math.max(...local),
    pad = Math.max(
      (max - min) * 0.18,
      Math.abs(max) * 0.005,
      id.split('/')[1] === 'scale' ? 0.02 : 2,
    );
  let low = curveDrag?.low ?? min - pad,
    high = curveDrag?.high ?? max + pad;
  const py = val => bottom - ((val - low) / (high - low)) * ph;
  curveGeom = {
    clip: clipName,
    channel: id,
    left,
    right,
    top,
    bottom,
    pw,
    ph,
    low,
    high,
    start,
    span: winSpan,
  };
  const mid = (low + high) / 2;
  for (let val of [low, mid, high]) {
    let y = py(val);
    line(left, y, right, y, '#354950');
    ctx.fillStyle = '#b1c8c6';
    ctx.fillText(String(Number(val.toPrecision(4))), 3, y + 3);
  }
  ctx.save();
  ctx.beginPath();
  ctx.rect(left - 4, 21, pw + 8, h - 21);
  ctx.clip();
  if (compare) {
    ctx.beginPath();
    for (let j = 0; j <= pw; j += 2) {
      const s = start + (j / pw) * winSpan,
        x = px(s),
        y = py(originalValue(s));
      if (!j) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.strokeStyle = '#b4c7cd88';
    ctx.lineWidth = 1.2;
    ctx.setLineDash([5, 4]);
    ctx.stroke();
    ctx.setLineDash([]);
  }
  ctx.beginPath();
  for (let i = lo; i <= hi; i++) {
    const x = px(ts[i]),
      y = py(v[i]);
    if (i === lo) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
    if (ts[i] >= start - 1e-8 && ts[i] <= end + 1e-8) curvePts.push({ k: i, x, y });
  }
  ctx.strokeStyle = '#91ddc8';
  ctx.lineWidth = 1.6;
  ctx.stroke();
  let lastX = -Infinity;
  const dots = (p, r, col) => {
    ctx.beginPath();
    ctx.arc(p.x, p.y, r, 0, 2 * Math.PI);
    ctx.fillStyle = col;
    ctx.fill();
  };
  // Orange marks a key the draft changed or added.
  const stored = keysOf(),
    orig = new Map(ch.times.map((s, i) => [s, ch.values[i]])),
    changed = i => stored[i] !== undefined && orig.get(stored[i][0]) !== stored[i][1];
  let sel;
  for (let p of curvePts) {
    if (p.k === ki && selected.has(p.k)) {
      sel = p;
      continue;
    }
    if (selected.has(p.k)) {
      dots(p, 5, '#27363a');
      dots(p, 3.8, '#6eeaff');
    } else {
      if (p.x - lastX < 7 && !changed(p.k)) continue;
      dots(p, 2.7, changed(p.k) ? '#e3aa78' : '#ace4d6');
    }
    lastX = p.x;
  }
  if (t >= start - 1e-8 && t <= end + 1e-8) line(px(t), 21, px(t), h, '#f5bd65');
  if (sel) {
    dots(sel, 5.5, '#27363a');
    dots(sel, 3.8, '#ffd17b');
  }
  const box = curveGesture?.type === 'box' && curveGesture.moved ? curveGesture : null;
  if (box) {
    ctx.fillStyle = '#6eeaff22';
    ctx.strokeStyle = '#6eeaff';
    ctx.fillRect(box.x, box.y, box.toX - box.x, box.toY - box.y);
    ctx.strokeRect(box.x, box.y, box.toX - box.x, box.toY - box.y);
  }
  ctx.restore();
  curve.dataset.keyState = JSON.stringify({
    ...curveGeom,
    selected: [...selected],
    active: ki,
    points: curvePts,
    keys,
    original: !!compare,
  });
  if (t >= start - 1e-8 && t <= end + 1e-8) {
    let x = px(t);
    ctx.fillStyle = '#ffd17b';
    ctx.beginPath();
    ctx.moveTo(x - 5, 16);
    ctx.lineTo(x + 5, 16);
    ctx.lineTo(x, 23);
    ctx.fill();
  }
  const [, kind, axis] = id.split('/'),
    prop =
      kind === 'rotate'
        ? '旋转 / °'
        : kind === 'translate'
          ? '位移 ' + axis.toUpperCase()
          : kind === 'scale'
            ? '缩放 ' + axis.toUpperCase()
            : kind + ' ' + axis;
  set('channelLabel', `${short(id.split('/')[0])} · ${prop}`);
  set(
    'curveReadout',
    `第 ${ki + 1}/${n} 点 · ${ts[ki].toFixed(3)} s · 值 ${fr(v[ki])} · 已选 ${selected.size} 点${ch.whole ? ' · 整条偏移' : ''}`,
  );
}

function editSource(op) {
  const target = op === 'vertex' ? [mode, id, vertex, plane] : [mode, clipName, id, posing, t];
  return { version: draftRevision, target: JSON.stringify(target) };
}
const editPreview = z => z.tx.read(editSource(z.op));
const validEditNumber = n => Number.isFinite(n) && Math.abs(n) < 1e10;
function activeMeshPreview() {
  const xyz = gesture?.op === 'vertex' ? editPreview(gesture) : null;
  const live = xyz ? { vertex, xyz } : null;
  return previewMesh.project(mesh[id], plane, D.vertices[id], live);
}
// Only a click needs to inspect all vertices, using the current camera and the same 15px radius.
function pickMeshVertex(x, y) {
  if (!cam || !mesh[id]) return -1;
  const { xy } = activeMeshPreview();
  let best = -1,
    limit = 15 ** 2;
  for (let i = 0; i < xy.length; i += 2) {
    const d = (cam.x + cam.s * xy[i] - x) ** 2 + (cam.y - cam.s * xy[i + 1] - y) ** 2;
    if (d < limit) {
      best = i / 2;
      limit = d;
    }
  }
  return best;
}

function draw(redrawTimeline = true) {
  drawPreview(redrawTimeline);
  view.dataset.viewport = JSON.stringify({
    mode,
    camera: cam,
    panTool,
    panning: gesture?.op === 'pan',
  });
  filmCanvas.dataset.viewport = JSON.stringify({ mode, camera: filmView, panning: !!filmGesture });
}
function drawPreview(redrawTimeline) {
  if (!I || !D) return;
  if (mode !== 'bone' || !onionSkin || !id) delete view.dataset.onionState;
  $('onionLegend').hidden = mode !== 'bone' || !onionSkin || !C()?.channels[id];
  let [w, h, d] = sizeCanvas(view);
  sizeCanvas(wc);
  if (W !== w || H !== h) cam = null;
  W = w;
  H = h;
  if (!w || !h) return;
  g.setTransform(d, 0, 0, d, 0, 0);
  g.clearRect(0, 0, w, h);
  wc.style.visibility = 'hidden';
  hit = [];
  gizmo = poseHandle = null;
  delete view.dataset.poseHandle;
  if (mode === 'bone' && redrawTimeline) timelineView === 'sheet' ? drawSheet() : graph();
  if (!id && mode !== 'parts') return;
  if (['np', 'shot', 'cam'].includes(mode)) drawFilm();
  if (mode === 'shot') {
    drawShot();
    return;
  }
  if (mode === 'np') {
    timeline();
    return;
  }
  if (mode === 'tex') {
    let im = img[id];
    if (!im) return;
    cam ??= fit([0, im.width], [-im.height, 0]);
    g.imageSmoothingEnabled = cam.s < 1;
    let [x, y] = map(0, 0);
    g.drawImage(im, x, y, im.width * cam.s, im.height * cam.s);
    g.strokeStyle = '#86a6af';
    g.strokeRect(x, y, im.width * cam.s, im.height * cam.s);
    if (hover && !gesture) {
      g.beginPath();
      g.arc(...hover, Math.max(2, (brush * cam.s) / 2), 0, 7);
      g.strokeStyle = '#111';
      g.lineWidth = 2;
      g.stroke();
      g.lineWidth = 1;
      g.strokeStyle = erase ? '#ffbba8' : '#fff';
      g.stroke();
    }
    set('stamp', `${Math.round(cam.s * 100)}% · ${im.width} × ${im.height}`);
    return;
  }
  if (mode === 'cam') {
    let v = gesture?.op === 'camera' ? gesture.val : (D.cameras[id] ?? I.cameras[id].xyz),
      [a, b] = axes();
    cam ??= fit([0, v[a], -1, 1], [0, v[b], -1, 1]);
    let [x, y] = map(0, 0),
      [cx, cy] = map(v[a], v[b]);
    line(x, 0, x, H, '#739396');
    line(0, y, W, y, '#739396');
    line(x, y, cx, cy, '#81cdbc', 2);
    circle(cx, cy, 9, '#ffc76b');
    text('机位', cx + 13, cy - 3);
    text('原点', x + 5, y - 7);
    set('stamp', `局部 ${plane[0]} / ${plane[1]} · ${v.map(fr).join(' , ')}`);
    return;
  }
  if (mode === 'mesh') {
    if (!mesh[id]) return;
    const part = activeMeshPreview();
    if (perf) perf.meshFrames++;
    cam ??= fit(part.xs, part.ys);
    if (gpu && part.topology.uv.length && part.tex) {
      wc.style.visibility = 'visible';
      gpu([part], img, cam, w, h);
    }
    if (wire || !gpu) {
      g.save();
      // The cached path stays in model space; only its transform changes during navigation.
      g.setTransform(d * cam.s, 0, 0, -d * cam.s, d * cam.x, d * cam.y);
      g.strokeStyle = '#80e3cf85';
      g.lineWidth = 0.65 / cam.s;
      g.stroke(previewMesh.wirePath(part));
      g.restore();
    }
    if (vertex * 2 < part.xy.length) {
      const [x, y] = map(part.xy[2 * vertex], part.xy[2 * vertex + 1]);
      circle(x, y, 5, '#ffc56f');
      text('#' + vertex, x + 7, y - 4);
    }
    set('stamp', `${plane[0]} / ${plane[1]} · 顶点 ${vertex}`);
    return;
  }
  if ((mode === 'parts' || (mode === 'bone' && C()?.channels[id])) && pose && C()) {
    let tr = patchedTracks(),
      live = liveLists();
    if (live.length) {
      // A copy, so the drag does not touch the tracks cached for the draft.
      tr = { ...tr };
      let moved = [];
      for (let [tok, keys] of live) {
        let [bn, kn, ff] = tok.split('/'),
          name = tr[bn][kn + ff] ? kn + ff : kn,
          f = name === kn ? ff : 'value',
          arr = tr[bn][name];
        // Same key times: change the values and keep each key's curve.
        if (arr.length === keys.length && arr.every((k, i) => (k.time || 0) === keys[i][0]))
          tr[bn] = { ...tr[bn], [name]: arr.map((k, i) => ({ ...k, [f]: keys[i][1] })) };
        else moved.push([tok, keys]);
      }
      replaceKeys(tr, moved);
    }
    const ghosts = mode === 'bone' && onionSkin ? onionFrames(tr) : [];
    if (!ghosts.length) delete view.dataset.onionState;
    mat = bonesAt(pose, tr, t);
    let parts = costume(mat);
    frameModel(parts);
    if (gpu) {
      wc.style.visibility = 'visible';
      gpu(parts, img, cam, w, h);
    } else drawSoftware(parts);
    if (mode === 'parts') {
      paintSelection(parts, id);
      set(
        'stamp',
        D.marks?.[id]
          ? '独立印记 · ' + D.marks[id].label
          : D.props[id]
            ? '新增附件 · 拖动亮色手柄定位'
            : '点击选部件 · 黄色为选中网格片',
      );
      return;
    }
    for (const frame of ghosts)
      for (const part of frame.parts)
        outline(part, null, frame.time < t ? '#5fdad84a' : '#f6a35c45');
    highlightBranch(parts, id.split('/')[0]);
    for (let i = 0; i < mat.length; i++) {
      let b = pose.bones[i],
        v = mat[i],
        [x, y] = map(v[4], v[5]),
        sel = id.startsWith(b.name + '/');
      if (x >= 0 && x < W && y >= 0 && y < H) hit.push({ k: b.name, x, y });
      if (boneLines || !gpu || sel) {
        let par = mat[pose._idx[b.parent]];
        if (par) {
          let [X, Y] = map(par[4], par[5]);
          line(x, y, X, Y, sel ? '#ffc66f' : '#96d9cd88', sel ? 2 : 1);
        }
        circle(x, y, sel ? 5 : 1.5, sel ? '#ffd88a' : '#acdbd1');
      }
    }
    if (posing) drawPose();
    else drawGizmo();
    set('stamp', gpu ? '贴图蒙皮 · 二维投影预览' : '骨架预览 · WebGL 不可用');
  }
}
// Pose mode's handles on the selected bone: a ring to turn it, with a dot on the ring along
// the bone's x axis, and a cross at its origin to move it. Only for channels it has here.
const RING = 36,
  RING_COLOR = '#62d6ff',
  CROSS_COLOR = '#8cf5a0',
  AXIS_COLOR = '#ffffff';
function drawPose() {
  let bn = id.split('/')[0],
    { rotate, move } = poseChannels(bn),
    m = mat[pose._idx[bn]];
  if (!m || !(rotate.length || move.length)) return;
  let [ox, oy] = map(m[4], m[5]);
  if (rotate.length) {
    g.strokeStyle = RING_COLOR;
    g.lineWidth = 2;
    g.beginPath();
    g.arc(ox, oy, RING, 0, 7);
    g.stroke();
    let len = Math.hypot(m[0], m[2]);
    if (len > 1e-9) circle(ox + (m[0] / len) * RING, oy - (m[2] / len) * RING, 5, AXIS_COLOR);
  }
  if (move.length) {
    line(ox - 10, oy, ox + 10, oy, CROSS_COLOR, 2);
    line(ox, oy - 10, ox, oy + 10, CROSS_COLOR, 2);
  }
  text(
    boneLabel(bn) + ' · 姿势',
    clamp(ox + RING + 6, 5, Math.max(6, W - 170)),
    clamp(oy - RING + 8, 15, H - 15),
  );
  poseHandle = { bn, ox, oy, rotate, move };
  view.dataset.poseHandle = JSON.stringify({
    bone: bn,
    x: ox,
    y: oy,
    radius: RING,
    scale: cam.s,
    time: t,
  });
}
// The channels a press at (x, y) on pose mode's handles would edit, or null.
function poseTarget(x, y) {
  let h = poseHandle,
    r = h && Math.hypot(x - h.ox, y - h.oy);
  if (!h) return null;
  if (h.move.length && r < 12) return h.move;
  if (h.rotate.length && Math.abs(r - RING) < 8) return h.rotate;
  return null;
}
const deg = Math.PI / 180,
  wrap = a => ((((a + 180) % 360) + 360) % 360) - 180;
// The angle in degrees of world direction (x, y) in the frame of parent matrix q. It is off
// by a constant 180° when q mirrors, which cancels in the differences it is used for.
const parentAngle = (q, x, y) => Math.atan2(q[0] * y - q[2] * x, q[3] * x - q[1] * y) / deg;
function startPose(toks, x, y) {
  const plan = posePlan(toks),
    bn = poseHandle.bn,
    before = t;
  // Freeze the edit frame and camera scale; subsequent samples never read the live pose.
  const m = bonesAt(pose, patchedTracks(), plan.time),
    i = pose._idx[bn],
    b = m[i],
    q = m[pose._idx[pose.bones[i].parent]] ?? [1, 0, 0, 1, 0, 0],
    [ox, oy] = map(b[4], b[5]),
    baseline = { plan, toks, q, x, y, ox, oy, scale: cam.s };
  if (Math.abs(q[0] * q[3] - q[1] * q[2]) < 1e-12)
    throw Error('该帧父骨骼缩放为零或接近零，不能编辑这根骨骼的姿势');
  const deltas = Object.fromEntries(toks.map(k => [k, 0]));
  const initial = { deltas, keys: Object.fromEntries(poseKeys(plan, deltas)) };
  if (toks[0].endsWith('/rotate/value')) {
    baseline.dir = Math.hypot(b[0], b[2]) > 1e-9 ? [b[0], b[2]] : [q[0], q[2]];
    initial.angle = Math.atan2(oy - y, x - ox) / deg;
    initial.turn = 0;
    initial.local = parentAngle(q, ...baseline.dir);
  }
  setClock(plan.time);
  gesture = {
    op: 'pose',
    clip: clipName,
    channel: id,
    plan,
    before,
    editTime: t,
    tx: beginEdit({
      ...editSource('pose'),
      baseline,
      initial,
      project: projectPose,
      valid: p =>
        p !== null &&
        Object.values(p.keys).every(keys => keys.every(([, v]) => validEditNumber(v))),
      changed: (_, p) => Object.values(p.deltas).some(v => fr(v) !== 0),
    }),
  };
}
// Only winding state belongs to the last accepted sample. Positions and keys are
// always evaluated against the fixed camera, parent matrix and channel plan.
function projectPose(z, [x, y], prev) {
  if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
  const next = { ...prev, deltas: {} };
  if (z.dir) {
    if (Math.hypot(x - z.ox, y - z.oy) < 1) return null;
    const a = Math.atan2(z.oy - y, x - z.ox) / deg,
      turn = prev.turn + wrap(a - prev.angle),
      c = Math.cos(turn * deg),
      s = Math.sin(turn * deg),
      [dx, dy] = z.dir,
      local = parentAngle(z.q, dx * c - dy * s, dx * s + dy * c),
      k = z.toks[0];
    next.deltas[k] = prev.deltas[k] + wrap(local - prev.local);
    Object.assign(next, { angle: a, turn, local });
  } else {
    const q = z.q,
      det = q[0] * q[3] - q[1] * q[2],
      wx = (x - z.x) / z.scale,
      wy = (z.y - y) / z.scale;
    for (const k of z.toks)
      next.deltas[k] = k.endsWith('/x')
        ? (q[3] * wx - q[1] * wy) / det
        : (q[0] * wy - q[2] * wx) / det;
  }
  next.keys = Object.fromEntries(poseKeys(z.plan, next.deltas));
  return next;
}
function startVertex(x, y) {
  const xyz = [...currentXYZ()],
    [a, b] = axes();
  const baseline = { xyz, a, b, x, y, scale: cam.s };
  gesture = {
    op: 'vertex',
    mesh: id,
    vertex,
    tx: beginEdit({
      ...editSource('vertex'),
      baseline,
      initial: xyz,
      project: (base, [X, Y]) => {
        const next = [...base.xyz];
        next[base.a] += (X - base.x) / base.scale;
        next[base.b] -= (Y - base.y) / base.scale;
        return next;
      },
      valid: next => next.every(validEditNumber),
      changed: (base, next) => base.xyz.some((v, i) => v !== next[i]),
    }),
  };
}
function drawGizmo() {
  gizmo = null;
  let [bn, kind, axis] = id.split('/'),
    idx = pose._idx[bn],
    bone = pose.bones[idx],
    m = mat[idx];
  if (!m) return;
  let par = mat[pose._idx[bone.parent]] ?? [1, 0, 0, 1, 0, 0],
    a = axis === 'y' ? 1 : 0,
    q = kind === 'translate' ? par : m,
    vx = q[a] * cam.s,
    vy = -q[a + 2] * cam.s,
    len = Math.hypot(vx, vy);
  if (len < 1e-6) return;
  let [ox, oy] = map(m[4], m[5]),
    ux = vx / len,
    uy = vy / len,
    x = ox + ux * 38,
    y = oy + uy * 38;
  line(ox, oy, x, y, '#ffd484', 2);
  circle(x, y, 6, '#29343a');
  g.strokeStyle = '#ffd484';
  g.lineWidth = 2;
  g.beginPath();
  g.arc(x, y, 6, 0, 7);
  g.stroke();
  text(
    boneLabel(bn) + ' · ' + (kind === 'rotate' ? '旋转' : axis.toUpperCase()),
    clamp(x + 9, 5, Math.max(6, W - 170)),
    clamp(y - 3, 15, H - 15),
    '#ffd484',
  );
  gizmo = {
    x,
    y,
    ox,
    oy,
    ux,
    uy,
    kind,
    perUnit: len,
    sign: par[0] * par[3] - par[1] * par[2] < 0 ? -1 : 1,
  };
}
function nearest(x, y, items, r = 15) {
  let best = null,
    d = r * r;
  for (let v of items) {
    let n = (v.x - x) ** 2 + (v.y - y) ** 2;
    if (n < d) {
      best = v;
      d = n;
    }
  }
  return best;
}
function paint(x, y) {
  let im = img[id],
    ct = im.getContext('2d'),
    [u, yy] = unmap(x, y),
    v = -yy;
  ct.save();
  ct.globalCompositeOperation = erase ? 'destination-out' : 'source-over';
  ct.strokeStyle = ct.fillStyle = color;
  ct.lineWidth = brush;
  ct.lineCap = 'round';
  let prev = gesture.prev;
  if (prev) {
    ct.beginPath();
    ct.moveTo(...prev);
    ct.lineTo(u, v);
    ct.stroke();
  } else {
    ct.beginPath();
    ct.arc(u, v, brush / 2, 0, 7);
    ct.fill();
  }
  ct.restore();
  im.rev = (im.rev || 0) + 1;
  gesture.prev = [u, v];
  drawSoon();
}
function stageCanPan() {
  return !!cam && !['np', 'shot'].includes(mode);
}
function wantsPan(e) {
  return (
    e.button === 1 ||
    e.button === 2 ||
    (mode !== 'bone' && e.button === 0 && (panTool || spaceHeld || e.altKey))
  );
}
function previewCursors() {
  view.style.cursor =
    gesture?.op === 'pan'
      ? 'grabbing'
      : mode === 'bone' && spaceHeld
        ? 'not-allowed'
        : mode !== 'bone' && stageCanPan() && (panTool || spaceHeld)
          ? 'grab'
          : '';
  filmCanvas.style.cursor = filmGesture ? 'grabbing' : 'grab';
}
function endViewInput(e, cancel = false) {
  if (e && e.pointerId !== viewPointer) return;
  const pid = viewPointer;
  viewPointer = null;
  endGesture(cancel);
  if (pid !== null && view.hasPointerCapture(pid)) view.releasePointerCapture(pid);
  previewCursors();
}
function endFilmInput(e, cancel = false) {
  if (!filmGesture || (e && e.pointerId !== filmGesture.pid)) return;
  const z = filmGesture;
  filmGesture = null;
  if (cancel) filmView = { ...z.before };
  if (filmCanvas.hasPointerCapture(z.pid)) filmCanvas.releasePointerCapture(z.pid);
  previewCursors();
  drawSoon();
}
function pointerStart(e) {
  if (![0, 1, 2].includes(e.button) || viewPointer !== null || (e.button !== 0 && !stageCanPan()))
    return;
  if ((!id && mode !== 'parts') || (!cam && !['np', 'shot'].includes(mode))) return;
  // Bone edits and viewport navigation never share a left-button gesture.
  if (mode === 'bone' && e.button === 0 && (spaceHeld || e.altKey)) {
    e.preventDefault();
    return;
  }
  let [x, y] = point(e);
  stop();
  view.focus({ preventScroll: true });
  viewPointer = e.pointerId;
  view.setPointerCapture(e.pointerId);
  if (wantsPan(e) && stageCanPan()) {
    e.preventDefault();
    gesture = { op: 'pan', button: e.button, x, y, cx: cam.x, cy: cam.y, autoFrame };
    autoFrame = false;
    previewCursors();
    drawViewSoon();
    return;
  }
  if (e.button !== 0) return;
  if (mode === 'parts' && authorPick) {
    try {
      authorPick.click(...unmap(x, y));
    } catch (ex) {
      error(ex);
    }
    return;
  }
  if (mode === 'parts') {
    partPick(x, y);
    return;
  }
  if (mode === 'shot') {
    let k = nearest(x, y, hit, 15);
    if (k) {
      shotKey = k.k;
      setClock(I.sceneCurves[id].keys[shotKey].time);
      inspect();
      drawSoon();
    }
    return;
  }
  if (mode === 'tex') {
    if (I.lockedTextures.includes(id)) return;
    let [u, v] = unmap(x, y),
      im = img[id];
    if (u < 0 || -v < 0 || u >= im.width || -v >= im.height) return;
    gesture = { op: 'paint' };
    paint(x, y);
  }
  if (mode === 'mesh') {
    const picked = pickMeshVertex(x, y);
    if (picked < 0) return;
    vertex = picked;
    if (vertexReason(mesh[id], vertex)) {
      inspect();
      drawSoon();
      return;
    }
    startVertex(x, y);
    inspect();
    drawSoon();
  }
  if (mode === 'cam') {
    let v = D.cameras[id] ?? I.cameras[id].xyz,
      [a, b] = axes(),
      [X, Y] = map(v[a], v[b]);
    if (Math.hypot(x - X, y - Y) > 20) return;
    gesture = { op: 'camera', x, y, old: [...v], val: [...v] };
  }
  if (mode === 'np') {
    let v = nearest(x, y, hit);
    if (v) {
      id = v.k;
      $('assets').value = id;
      if (!$('assets').value) {
        $('filter').value = '';
        list(id);
      }
      let z = D.events[id]?.firetime ?? I.events[id].fields.firetime;
      gesture = { op: 'event', id, x, old: z, value: z };
      setClock(z);
      inspect();
    } else {
      gesture = { op: 'scrub' };
      setClock(((x - 66) / (W - 83)) * I.duration);
    }
    drawSoon();
  }
  if (mode === 'bone') {
    let toks = posing && poseTarget(x, y);
    if (toks) {
      try {
        startPose(toks, x, y);
      } catch (ex) {
        error(ex);
        return;
      }
      if (gesture.plan.at[id] >= 0) keyNo = gesture.plan.at[id];
      inspect();
      drawSoon();
      return;
    }
    if (gizmo && Math.hypot(x - gizmo.x, y - gizmo.y) < 14) {
      keyNo = nearestKey();
      let start = keysOf();
      setClock(start[keyNo][0]);
      gesture = {
        op: 'gizmo',
        ...gizmo,
        startX: x,
        startY: y,
        start,
        keys: start.map(k => [...k]),
      };
      inspect();
      drawSoon();
      return;
    }
    let v = nearest(
      x,
      y,
      hit.filter(v => C().channels[v.k + '/rotate/value'] || C().channels[v.k + '/translate/x']),
    );
    if (v) {
      let tok = C().channels[v.k + '/rotate/value'] ? v.k + '/rotate/value' : v.k + '/translate/x';
      $('filter').value = '';
      area = '';
      $('group').value = '';
      list(tok);
      keyNo = nearestKey();
      inspect();
      drawSoon();
    }
  }
}
function pointerMove(e) {
  if (gesture && e.pointerId !== viewPointer) return;
  if (mode === 'bone' && gesture) {
    const mask = gesture.op === 'pan' ? (gesture.button === 1 ? 4 : 2) : 1;
    if (!(e.buttons & mask)) {
      endViewInput(e);
      return;
    }
  }
  if (!gesture) {
    if (mode === 'bone' && (spaceHeld || e.altKey)) {
      view.style.cursor = 'not-allowed';
      return;
    }
    if (mode !== 'bone' && stageCanPan() && (panTool || spaceHeld || e.altKey)) {
      view.style.cursor = 'grab';
      return;
    }
    view.style.cursor = '';
    if (mode === 'tex') {
      hover = point(e);
      drawSoon();
    }
    if (mode === 'bone') {
      let toks = posing && poseTarget(...point(e));
      view.style.cursor = !toks ? '' : toks[0].endsWith('/rotate/value') ? 'grab' : 'move';
    }
    return;
  }
  let [x, y] = point(e),
    z = gesture;
  if (z.op === 'prop') {
    let [u, v] = unmap(x, y),
      off = unbone(z.m, u, v);
    z.dx = off[0] - z.ax;
    z.dy = off[1] - z.ay;
  } else if (z.op === 'pan') {
    cam.x = z.cx + x - z.x;
    cam.y = z.cy + y - z.y;
    drawViewSoon();
    return;
  } else if (z.op === 'paint') paint(x, y);
  else if (z.op === 'event') {
    z.value = fr(clamp(z.old + ((x - z.x) / (W - 83)) * I.duration, 0, I.duration));
    setClock(z.value);
  } else if (z.op === 'gizmo') {
    let delta;
    if (z.kind === 'rotate') {
      let da = Math.atan2(z.oy - y, x - z.ox) - Math.atan2(z.oy - z.startY, z.startX - z.ox);
      delta = ((Math.atan2(Math.sin(da), Math.cos(da)) * 180) / Math.PI) * z.sign;
    } else {
      let k = (x - z.startX) * z.ux + (y - z.startY) * z.uy;
      delta = k / (z.kind === 'scale' ? 42 : z.perUnit);
    }
    z.keys = z.start.map(([s, v], i) => [
      s,
      v + (C().channels[id].whole || i === keyNo ? delta : 0),
    ]);
  } else if (z.tx) {
    if (!z.tx.update(editSource(z.op), [x, y])) return;
    if (z.op === 'pose') updateKeyFields();
  } else if (z.op === 'scrub') setClock(((x - 66) / (W - 83)) * I.duration);
  else if (z.op === 'camera') {
    let [a, b] = axes();
    z.val[a] = z.old[a] + (x - z.x) / cam.s;
    z.val[b] = z.old[b] - (y - z.y) / cam.s;
  }
  drawSoon();
}
function endGesture(cancel = false) {
  let z = gesture;
  gesture = null;
  if (!z) return;
  if (z.op === 'pan') {
    if (cancel && cam) {
      cam.x = z.cx;
      cam.y = z.cy;
      autoFrame = z.autoFrame;
    }
    drawViewSoon();
    return;
  }
  if (z.op === 'prop') {
    if (!cancel && (z.dx || z.dy))
      commit(['props', id], {
        ...D.props[id],
        x: fr(D.props[id].x + z.dx),
        y: fr(D.props[id].y + z.dy),
      });
    drawSoon();
    return;
  }
  if (z.op === 'gizmo') {
    lastTracks = null;
    if (!cancel && z.start[keyNo][1] !== z.keys[keyNo][1]) setKey(keyNo, fr(z.keys[keyNo][1]));
    drawSoon();
    return;
  }
  if (z.tx) {
    if (cancel) z.tx.cancel();
    else if (
      z.tx.finish(editSource(z.op), p => {
        if (z.op === 'pose') putPose(z.plan, p.deltas);
        else commit(['vertices', z.mesh, String(z.vertex)], p);
      })
    )
      return;
    if (
      z.op === 'pose' &&
      mode === 'bone' &&
      id === z.channel &&
      clipName === z.clip &&
      t === z.editTime
    ) {
      setClock(z.before);
      keyNo = nearestKey();
    }
    inspect();
    drawSoon();
    return;
  }
  if (cancel) {
    if (z.op === 'paint') {
      delete imageJobs[id];
      imageFor(id, true).catch(error);
    }
    drawSoon();
    return;
  }
  if (z.op === 'paint') {
    let b = img[id].toDataURL('image/png').split(',')[1];
    delete imageJobs[id];
    commit(['textures', id], b);
  }
  if (z.op === 'event' && z.old !== z.value) {
    commit(['events', id, 'firetime'], z.value);
    list(id);
    inspect();
  }
  if (z.op === 'camera' && z.old.some((v, i) => v !== z.val[i])) commit(['cameras', id], z.val);
  drawSoon();
}
view.onpointerleave = () => {
  if (!hover) return;
  hover = null;
  drawViewSoon();
};
view.onpointerdown = pointerStart;
view.onpointermove = pointerMove;
view.onpointerup = e => endViewInput(e);
view.onpointercancel = view.onlostpointercapture = e => endViewInput(e, true);
view.oncontextmenu = e => {
  if (stageCanPan()) e.preventDefault();
};
view.onauxclick = e => {
  if (e.button === 1 && stageCanPan()) e.preventDefault();
};
view.onwheel = e => {
  if (!stageCanPan() || gesture) return;
  e.preventDefault();
  autoFrame = false;
  let [x, y] = point(e),
    [u, v] = unmap(x, y);
  cam.s = clamp(cam.s * Math.exp(-e.deltaY * 0.0015), 0.001, 40000);
  cam.x = x - u * cam.s;
  cam.y = y + v * cam.s;
  drawViewSoon();
};
filmCanvas.onpointerdown = e => {
  if (filmGesture || ![0, 1, 2].includes(e.button) || $('scene').hidden) return;
  e.preventDefault();
  filmCanvas.focus({ preventScroll: true });
  filmCanvas.setPointerCapture(e.pointerId);
  const [x, y] = point(e, filmCanvas);
  filmGesture = { pid: e.pointerId, x, y, before: { ...filmView } };
  previewCursors();
  drawSoon();
};
filmCanvas.onpointermove = e => {
  if (!filmGesture || e.pointerId !== filmGesture.pid) return;
  const [x, y] = point(e, filmCanvas),
    z = filmGesture;
  filmView.x = z.before.x + x - z.x;
  filmView.y = z.before.y + y - z.y;
  drawSoon();
};
filmCanvas.onpointerup = e => endFilmInput(e);
filmCanvas.onpointercancel = filmCanvas.onlostpointercapture = e => endFilmInput(e, true);
filmCanvas.oncontextmenu = e => e.preventDefault();
filmCanvas.onauxclick = e => {
  if (e.button === 1) e.preventDefault();
};
filmCanvas.onwheel = e => {
  if ($('scene').hidden || filmGesture) return;
  e.preventDefault();
  const [px, py] = point(e, filmCanvas),
    x = px - filmCanvas.clientWidth / 2,
    y = py - filmCanvas.clientHeight / 2,
    old = filmView.s,
    delta = e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? filmCanvas.clientHeight : 1);
  filmView.s = clamp(old * Math.exp(-delta * 0.0015), 0.05, 40);
  filmView.x = x - ((x - filmView.x) * filmView.s) / old;
  filmView.y = y - ((y - filmView.y) * filmView.s) / old;
  drawSoon();
};
window.addEventListener('keydown', e => {
  if (e.key === 'Escape' && !authorPick && (gesture?.op === 'pan' || gesture?.tx || filmGesture)) {
    e.preventDefault();
    endViewInput(null, true);
    endFilmInput(null, true);
    return;
  }
  if (e.code !== 'Space' || e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented) return;
  if (
    document.querySelector('dialog[open]') ||
    e.target.closest?.('input, textarea, select, button, [contenteditable=true]') ||
    [curve, sheet, overview].includes(e.target)
  )
    return;
  e.preventDefault();
  spaceHeld = true;
  previewCursors();
});
window.addEventListener('keyup', e => {
  if (e.code !== 'Space') return;
  spaceHeld = false;
  previewCursors();
});
window.addEventListener('blur', () => {
  spaceHeld = false;
  endViewInput(null, true);
  endFilmInput(null, true);
});
function validGeom() {
  return mode === 'bone' && curveGeom?.clip === clipName && curveGeom.channel === id;
}
function seekOnCurve(x) {
  let z = curveGeom;
  if (!validGeom()) return;
  setClock(z.start + clamp((x - z.left) / z.pw, 0, 1) * z.span);
  let k = nearestKey();
  if (posing) {
    followKey(k);
    inspect();
  } else if (k !== keyNo) {
    followKey(k);
    updateKeyFields();
  }
  drawSoon();
}
function updateKeyFields() {
  const ch = C()?.channels[id],
    tools = $('tools'),
    sel = tools.querySelector('[data-field="关键帧"]'),
    inp = tools.querySelector('[data-field="关键帧值"]'),
    at = tools.querySelector('[data-field="关键帧时间 / 帧"]'),
    k = liveKeys()[keyNo];
  if (!ch || !sel || !inp || !k) return;
  sel.value = keyNo;
  inp.value = fr(k[1]);
  if (at) at.value = fr(k[0] * C().sampleRate);
}
curve.onpointerdown = e => {
  if (!validGeom() || curveGesture || e.button > 1) return;
  const [x, y] = point(e, curve);
  if (x < curveGeom.left - 5) return;
  e.preventDefault();
  curve.focus({ preventScroll: true });
  stop();
  curve.setPointerCapture(e.pointerId);
  const pan = e.altKey || e.button === 1,
    p = !pan && y > 21 ? nearest(x, y, curvePts, 9) : null;
  curveGesture = {
    type: pan ? 'pan' : p ? 'key' : y <= 21 ? 'seek' : 'box',
    pid: e.pointerId,
    x,
    y,
    start: winStart,
  };
  if (p) {
    const keys = keysOf(),
      selected = new Set(selectedKeys(keys));
    keyNo = p.k;
    if (e.shiftKey) {
      if (selected.has(p.k)) selected.delete(p.k);
      else selected.add(p.k);
      selectKeys([...selected], keys);
    } else if (!selected.has(p.k)) selectKeys([p.k], keys);
    setClock(keys[keyNo][0]);
    if (!e.shiftKey)
      curveDrag = {
        ...curveGeom,
        x,
        y,
        active: keyNo,
        indices: [...selectedKeys(keys)],
        start: keys,
        keys: keys.map(k => [...k]),
        axis: '',
      };
    inspect();
    drawSoon();
  } else if (!pan && y <= 21) seekOnCurve(x);
  else if (!pan) {
    Object.assign(curveGesture, {
      before: keySelection,
      add: e.shiftKey ? [...selectedKeys()] : [],
      toX: x,
      toY: y,
      moved: false,
    });
  }
};
const timeMovable = (keys, n) => !C().channels[id].whole && n > 0 && n < keys.length - 1;
curve.onpointermove = e => {
  if (!validGeom()) return;
  let [x, y] = point(e, curve),
    gs = curveGesture;
  if (!gs) {
    let p = y > 21 && nearest(x, y, curvePts, 9);
    curve.style.cursor = e.altKey ? 'grab' : p ? 'move' : 'crosshair';
    curve.title = p ? '第 ' + (p.k + 1) + ' 点 · ' + liveKeys()[p.k][0].toFixed(3) + ' s' : '';
    return;
  }
  if (e.pointerId !== gs.pid) return;
  if (gs.type === 'pan') panWindow(gs.start + ((gs.x - x) / curveGeom.pw) * winSpan);
  else if (gs.type === 'seek') seekOnCurve(x);
  else if (gs.type === 'box') {
    gs.toX = clamp(x, curveGeom.left, curveGeom.right);
    gs.toY = clamp(y, curveGeom.top, curveGeom.bottom);
    gs.moved ||= Math.max(Math.abs(x - gs.x), Math.abs(y - gs.y)) > 4;
    if (gs.moved) {
      selectKeys([
        ...gs.add,
        ...curvePts
          .filter(
            p =>
              p.x >= Math.min(gs.x, gs.toX) &&
              p.x <= Math.max(gs.x, gs.toX) &&
              p.y >= Math.min(gs.y, gs.toY) &&
              p.y <= Math.max(gs.y, gs.toY),
          )
          .map(p => p.k),
      ]);
      drawSoon();
    }
  } else if (curveDrag) {
    const z = curveDrag,
      dx = Math.abs(x - z.x),
      dy = Math.abs(y - z.y);
    if (!z.axis && z.indices.some(i => !timeMovable(z.start, i))) z.axis = 'value';
    if (!z.axis && Math.max(dx, dy) > 4) z.axis = dx > dy ? 'time' : 'value';
    if (z.axis === 'time') {
      try {
        z.keys = shiftKeys(
          z.start,
          z.indices,
          ((x - z.x) / z.pw) * z.span * C().sampleRate,
          C().sampleRate,
        );
        setClock(z.keys[z.active][0]);
      } catch (e) {
        error(e);
      }
    } else if (z.axis === 'value') {
      const delta = ((z.y - y) * (z.high - z.low)) / z.ph,
        selected = new Set(z.indices);
      z.keys = z.start.map(([s, v], i) => [
        s,
        v + (C().channels[id].whole || selected.has(i) ? delta : 0),
      ]);
    }
    updateKeyFields();
    drawSoon();
  }
};
function endCurve(e, cancel) {
  const gs = curveGesture;
  if (!gs || gs.pid !== e.pointerId) return;
  const z = curveDrag;
  if (gs.type === 'box' && !cancel) {
    gs.type = 'finished';
    if (!gs.moved) {
      selectKeys(gs.add);
      seekOnCurve(gs.x);
    } else if (selectedKeys().length) keyNo = selectedKeys()[0];
  }
  cancelCurveInput();
  if (z && !cancel && z.clip === clipName && z.channel === id) {
    let keys = z.keys;
    if (z.axis === 'value') {
      const delta = fr(z.keys[z.active][1]) - z.start[z.active][1];
      keys = valueKeys(z.start, z.indices, v => v + delta, C().channels[id].whole);
    }
    selectKeys(z.indices, keys);
    putKeys(keys);
  } else {
    if (z) setClock(z.start[z.active][0]);
    inspect();
    drawSoon();
  }
}
curve.onpointerup = e => endCurve(e, false);
curve.onlostpointercapture = curve.onpointercancel = e => endCurve(e, true);
curve.ondblclick = e => {
  if (!validGeom()) return;
  const [x, y] = point(e, curve),
    z = curveGeom;
  if (x < z.left || y <= 21 || nearest(x, y, curvePts, 9)) return;
  insertKey(z.start + clamp((x - z.left) / z.pw, 0, 1) * z.span);
};
curve.onwheel = e => {
  if (!validGeom() || curveGesture) return;
  e.preventDefault();
  let [x] = point(e, curve),
    z = curveGeom,
    r = clamp((x - z.left) / z.pw, 0, 1),
    delta = e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 200 : 1);
  if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
    stop();
    panWindow(winStart + ((e.deltaX || delta) / z.pw) * winSpan);
  } else zoomWindow(Math.exp(clamp(delta * 0.0025, -2, 2)), winStart + r * winSpan, r);
};
$('prevKey').onclick = () => stepKey(-1);
$('nextKey').onclick = () => stepKey(1);
$('zoomIn').onclick = () => zoomWindow(0.5);
$('zoomOut').onclick = () => zoomWindow(2);
$('zoomAll').onclick = () => zoomWindow(Infinity);
curve.onkeydown = e => {
  if (e.key === 'Escape' && curveGesture) {
    e.preventDefault();
    endCurve({ pointerId: curveGesture.pid }, true);
    return;
  }
  if ((e.ctrlKey || e.metaKey) && !curveGesture && validGeom()) {
    const key = e.key.toLowerCase();
    if (['a', 'c', 'v'].includes(key)) {
      e.preventDefault();
      if (key === 'a') {
        selectKeys(keysOf().map((_, i) => i));
        inspect();
        drawSoon();
      } else if (key === 'c') copySelected();
      else pasteSelected();
      return;
    }
  }
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === 'Delete' || e.key === 'Insert') {
    e.preventDefault();
    if (validGeom() && !curveGesture) e.key === 'Delete' ? deleteSelected() : insertKey(t);
    return;
  }
  if (['ArrowLeft', 'ArrowRight', ' ', '+', '=', '-', 'Home'].includes(e.key)) {
    e.preventDefault();
    if (e.key === ' ') $('play').click();
    else if (e.key.startsWith('Arrow')) stepKey(e.key === 'ArrowLeft' ? -1 : 1);
    else zoomWindow(e.key === 'Home' ? Infinity : e.key === '-' ? 2 : 0.5);
  }
};
overview.onpointerdown = e => {
  if (e.button !== 0 || mode !== 'bone' || !C() || navGesture) return;
  e.preventDefault();
  stop();
  let [x] = point(e, overview),
    at = clamp(x / overview.clientWidth, 0, 1) * clipDuration();
  navGesture = {
    pid: e.pointerId,
    offset: at >= winStart && at <= winStart + winSpan ? at - winStart : winSpan / 2,
  };
  overview.setPointerCapture(e.pointerId);
  panWindow(at - navGesture.offset);
};
overview.onpointermove = e => {
  if (navGesture?.pid === e.pointerId) {
    let [x] = point(e, overview);
    panWindow((x / overview.clientWidth) * clipDuration() - navGesture.offset);
  }
};
overview.onpointerup =
  overview.onpointercancel =
  overview.onlostpointercapture =
    () => {
      navGesture = null;
    };
$('foldTools').onclick = () => {
  let open = document.querySelector('.inspector').classList.toggle('expanded');
  $('foldTools').setAttribute('aria-expanded', String(open));
  set('foldTools', open ? '收起关键帧属性 ▴' : '关键帧属性 ▾');
};

$('panView').onclick = () => {
  if (mode === 'bone') return;
  endViewInput(null, true);
  endFilmInput(null, true);
  panTool = !panTool;
  $('panView').setAttribute('aria-pressed', String(panTool));
  $('panView').classList.toggle('on', panTool);
  previewCursors();
  drawSoon();
};
$('fit').onclick = () => {
  endViewInput(null, true);
  endFilmInput(null, true);
  filmView = { s: 1, x: 0, y: 0 };
  autoFrame = true;
  cam = null;
  drawViewSoon();
};
$('poseMode').onclick = () => {
  if (gesture?.op === 'pose') endViewInput(null, true);
  posing = !posing;
  $('poseMode').classList.toggle('on', posing);
  $('poseMode').setAttribute('aria-pressed', String(posing));
  inspect();
  drawSoon();
};
$('assets').onchange = () => select($('assets').value, mode !== 'bone').catch(error);
$('filter').oninput = () => {
  let old = id;
  list(old);
  if (old !== id) select(id, false).catch(error);
  else inspect();
};
$('clips').onchange = () => {
  clipName = $('clips').value;
  lastTracks = null;
  changeMode(mode).catch(error);
};
$('time').oninput = () => {
  stop();
  setClock(+$('time').value);
  if (mode === 'bone') {
    followKey(nearestKey());
    inspect();
  }
  drawSoon();
};
$('play').onclick = () => {
  if (playing) {
    stop();
    return;
  }
  playing = true;
  set('play', '暂停');
  const run = ++playRevision;
  let tp = performance.now();
  function tick(now) {
    if (!playing || playRevision !== run) return;
    setClock((t + Math.min(0.15, (now - tp) / 1000)) % (+$('time').max || 1));
    tp = now;
    if (mode === 'bone' && C()?.channels[id]) {
      const k = nearestKey();
      if (k !== keyNo) {
        followKey(k);
        updateKeyFields();
      }
    }
    drawSoon();
    requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);
};
$('importPng').onchange = async e => {
  let f = e.target.files[0],
    k = id;
  e.target.value = '';
  if (!f || I.lockedTextures.includes(k)) return;
  try {
    if (f.type !== 'image/png') throw Error('请选择 PNG 文件');
    let im = await createImageBitmap(f),
      v = I.textures[k];
    if (im.width !== v.w || im.height !== v.h) throw Error(`需要 ${v.w} × ${v.h} 的 PNG`);
    let cv = el('canvas');
    cv.width = im.width;
    cv.height = im.height;
    cv.getContext('2d').drawImage(im, 0, 0);
    im.close();
    img[k] = cv;
    delete imageJobs[k];
    commit(['textures', k], cv.toDataURL().split(',')[1]);
    set('status', '已替换贴图，可在骨骼动画页检查角色外观。');
  } catch (ex) {
    error(ex);
  }
};
async function locatePreflight(target) {
  const tab = [...$('tabs').children].find(b => b.dataset.mode === target.mode && !b.disabled);
  if (!tab) return false;
  if (target.mode === 'bone') {
    if (!Object.hasOwn(I.clips, target.clip)) return false;
    clipName = $('clips').value = target.clip;
    lastTracks = null;
  }
  await changeMode(target.mode);
  if (mode !== target.mode) return false;
  const id = target.mask ? pose?.parts.find(p => p.maskGroup === target.asset)?.name : target.asset;
  if (!id) return false;
  if (mode === 'bone' && !C()?.channels[id]) {
    // Read-only channels are shown in the tree but deliberately cannot become edit targets.
    $('filter').value = id.split('/')[0];
    renderBoneTree();
    const node = [...$('boneTree').querySelectorAll('[data-channel]')].find(
      b => b.dataset.channel === id,
    );
    if (!node) return false;
    for (let row = node.closest('details'); row; row = row.parentElement.closest('details'))
      row.open = true;
    node.scrollIntoView({ block: 'center' });
    return true;
  }
  if (![...$('assets').options].some(o => o.value === id)) return false;
  $('assets').value = id;
  await select(id);
  if (mode !== target.mode || $('assets').value !== id) return false;
  const at = value =>
    typeof value === 'string' && /^(0|[1-9][0-9]*)$/.test(value) ? Number(value) : -1;
  const vertexNo = at(target.vertex),
    key = at(target.key);
  if (mode === 'mesh' && vertexNo >= 0 && vertexNo < mesh[id].positions.length) vertex = vertexNo;
  if (mode === 'shot' && I.sceneCurves[id].keys[key]) {
    shotKey = key;
    setClock(I.sceneCurves[id].keys[key].time);
  }
  if (mode === 'bone' && keysOf()[key]) {
    keyNo = key;
    setClock(keysOf()[key][0]);
  }
  inspect();
  drawSoon();
  return true;
}
function showPreflight(report, version) {
  const dialog = $('preflightDialog'),
    list = $('preflightIssues');
  set(
    'preflightSummary',
    report.ok
      ? '当前草稿通过导出规则检查；尚未生成或回读候选包。'
      : '当前草稿不能导出：' + (report.issues.length + report.omitted) + ' 项问题。',
  );
  list.replaceChildren();
  for (const { code, title, message, hint, target } of report.issues) {
    const item = el('li');
    item.dataset.code = code;
    item.append(el('strong', title));
    if (target) {
      const info = [
        target.clip,
        target.asset,
        target.vertex === undefined ? null : '顶点 ' + target.vertex,
        target.key === undefined ? null : '关键帧 ' + target.key,
        target.field,
      ].filter(Boolean);
      item.append(el('p', info.join(' · ')));
    }
    item.append(el('p', message), el('p', hint));
    if (target) {
      const locate = el('button', '定位对象');
      locate.onclick = async () => {
        dialog.close();
        try {
          if (version !== draftRevision) throw Error('草稿已改变，请重新预检');
          if (!(await locatePreflight(target)))
            throw Error('当前界面找不到此对象，请核对预检中的标识');
          set('status', '预检定位：' + title + '。' + hint);
        } catch (e) {
          error(e);
        }
      };
      item.append(locate);
    }
    list.append(item);
  }
  if (report.omitted)
    list.append(el('li', '还有 ' + report.omitted + ' 项。请先修正已列问题再重查。'));
  dialog.showModal();
}
async function persist(act) {
  if (opBusy || !D) return;
  stop();
  if (gesture?.tx) endViewInput(null, true);
  opBusy = true;
  badges();
  set('status', act === 'save' ? '正在保存草稿…' : '正在检查导出规则…');
  const snapshot = D,
    version = draftRevision;
  try {
    if (act !== 'save') {
      const report = await api('preflight', snapshot);
      if (version !== draftRevision) throw Error('草稿已改变，请重新预检');
      if (act === 'preflight' || !report.ok) {
        set('status', report.ok ? '预检通过，尚未导出' : '导出预检发现问题');
        showPreflight(report, version);
        return;
      }
      set('status', '正在写回并重新读取候选包，请稍候…');
    }
    const result = await api(act, snapshot);
    if (act === 'save') {
      saved = snapshot;
      set('status', '已保存。下次打开同一工程会恢复。');
    } else {
      set('status', '候选包已通过离线回读校验');
      set('resultTitle', '候选包已导出');
      set('resultText', result.output + '\n\n原始工程和模拟器未被修改。校验记录在输出文件夹内。');
      $('result').showModal();
    }
  } catch (e) {
    error(e);
  } finally {
    opBusy = false;
    badges();
  }
}
$('undo').onclick = () => undoRedo(true).catch(error);
$('redo').onclick = () => undoRedo(false).catch(error);
$('save').onclick = () => persist('save');
$('preflight').onclick = () => persist('preflight');
$('observe').onclick = openAgent;
$('downloadObservation').onclick = captureObservation;
$('agentPick').onclick = () => $('agentFile').click();
$('agentFile').onchange = e => {
  const file = e.target.files[0];
  e.target.value = '';
  if (file) stageAgentProposal(file);
};
$('agentApply').onclick = applyAgentProposal;
$('agentClose').onclick = () => $('agentDialog').close();
$('agentDialog').onclose = () => {
  agentRun++;
  clearAgentPreview();
};
$('preflightClose').onclick = () => $('preflightDialog').close();
$('build').onclick = () => persist('build');
$('closeDialog').onclick = () => $('result').close();
window.onkeydown = e => {
  if (
    !D ||
    e.repeat ||
    document.querySelector(
      '#authorDialog[open], #transferDialog[open], #preflightDialog[open], #agentDialog[open]',
    )
  )
    return;
  if (authorPick) {
    if (e.key === 'Escape') {
      e.preventDefault();
      authorPick.back();
    }
    return;
  }
  let key = e.key.toLowerCase();
  if ((e.ctrlKey || e.metaKey) && key === 's') {
    e.preventDefault();
    persist('save');
    return;
  }
  if (
    (e.ctrlKey || e.metaKey) &&
    ['z', 'y'].includes(key) &&
    !['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName)
  ) {
    e.preventDefault();
    undoRedo(key === 'z' && !e.shiftKey).catch(error);
  }
};
window.onbeforeunload = e => {
  if (D && D !== saved) {
    e.preventDefault();
    e.returnValue = '';
  }
};
new ResizeObserver(() => drawSoon()).observe($('stage'));
new ResizeObserver(() => drawSoon()).observe(curve);
new ResizeObserver(() => drawSoon()).observe($('sheetViewport'));
async function init() {
  [I, D] = await Promise.all([api('info'), api('draft')]);
  saved = D;
  set('project', '角色 ' + I.id + ' · 本地工程');
  for (let [m, meta] of Object.entries(modes)) {
    let b = el('button', meta[0]);
    b.dataset.mode = m;
    b.disabled =
      (m === 'shot' && !Object.values(I.sceneCurves).some(c => c.editable && c.keys.length)) ||
      (m === 'np' && !I.duration) ||
      (m === 'cam' && !Object.keys(I.cameras).length);
    b.onclick = () => changeMode(m).catch(error);
    $('tabs').append(b);
  }
  for (let n of Object.keys(I.clips)) $('clips').add(new Option(n, n));
  clipName = I.clips.wait ? 'wait' : Object.keys(I.clips)[0];
  $('clips').value = clipName;
  badges();
  await changeMode(
    modes[location.hash.slice(1)] &&
      !document.querySelector(`[data-mode="${location.hash.slice(1)}"]`)?.disabled
      ? location.hash.slice(1)
      : 'parts',
  );
  if (mode === 'bone') {
    const requested = new URLSearchParams(location.search).get('channel');
    if (requested && C()?.channels[requested]) {
      list(requested);
      await select(requested, false);
    }
  }
  if (location.hash === '#tail' && pose && I.id === '205420') {
    area = '尾巴';
    $('group').value = area;
    list(pose.parts.find(p => p.group === area && p.name.endsWith('p017'))?.name);
    await select(id);
  }
  if (mode === 'parts') {
    let k = new URLSearchParams(location.search).get('mark');
    if (k && D.marks?.[k]) {
      areaReset();
      list(k);
      await select(k, false);
      draw();
      focusSurface(D.marks[k]);
    }
  }
  set('status', I.migration || '本地编辑 · 非平面原件只读，不写入游戏缓存');
}

setInterval(() => {
  if (document.visibilityState === 'visible' || D !== saved) fetch('ping').catch(() => {});
}, 240000);
// Layer editing. All transforms for attachments are in bone-local Spine projection units.
let area = '',
  shotKey = 0,
  amp = 12,
  repeats = 2,
  anchor = '',
  takeOver = false,
  partFrame = [],
  propHandle = null,
  cutin,
  filmPromise,
  filmGPU,
  sceneIndex = {},
  partImages = new Map();
const short = n => n.replace(/^b\d+_/, '').replace(/^joint_/, '');
function boneLabel(n) {
  let a = short(n),
    lr = /(^|_)L(_|$)/i.test(a) ? '左' : /(^|_)R(_|$)/i.test(a) ? '右' : '';
  return lr + (pose?.groups[n] ?? '其他') + ' · ' + a;
}
function setupGroups() {
  let names = [...new Set(Object.values(pose.groups))];
  $('group').replaceChildren(new Option('全部部位', ''), ...names.map(n => new Option(n, n)));
  if (!names.includes(area)) area = '';
  $('group').value = area;
}
$('group').onchange = () => {
  area = $('group').value;
  $('filter').value = '';
  list();
  select(id, false).catch(error);
};
function atBone(m, x, y) {
  return [m[0] * x + m[1] * y + m[4], m[2] * x + m[3] * y + m[5]];
}
function unbone(m, x, y) {
  let det = m[0] * m[3] - m[1] * m[2];
  if (Math.abs(det) < 1e-8) throw Error('该帧骨骼缩放为零，请换一帧或选择其他挂点');
  x -= m[4];
  y -= m[5];
  return [(x * m[3] - y * m[1]) / det, (y * m[0] - x * m[2]) / det];
}
const loadingArt = new Map();
function propImage(k, p) {
  if (partImages.get(k) === p.png) return;
  partImages.set(k, p.png);
  let im = new Image();
  im.src = 'data:image/png;base64,' + p.png;
  let ready = im
    .decode()
    .then(() => {
      if (partImages.get(k) !== p.png) return;
      if (k.startsWith('mark_') || k.startsWith('recolor:')) {
        let c = el('canvas');
        c.width = im.width;
        c.height = im.height;
        c.getContext('2d', { willReadFrequently: true }).drawImage(im, 0, 0);
        img[k] = c;
      } else img[k] = im;
      drawSoon();
    })
    .catch(() => {})
    .finally(() => {
      if (loadingArt.get(k) === ready) loadingArt.delete(k);
    });
  loadingArt.set(k, ready);
}
// Identical local pivot, rotation, scaling and bone transform for fitting and applied props.
function rigidFrame(p, b, x = p.x, y = p.y) {
  const xy = [],
    a = (p.angle * Math.PI) / 180,
    c = p.scale * Math.cos(a),
    s = p.scale * Math.sin(a);
  for (let j = 0; j < p.xy.length; j += 2) {
    let u = p.xy[j],
      v = p.xy[j + 1];
    xy.push(...atBone(b, x + c * u - s * v, y + s * u + c * v));
  }
  return { xy, uv: p.uv, tr: p.tr, anchor: p.bone };
}
function costume(m, activeClip = clipName, local = t) {
  pose._maskByName ??= Object.fromEntries(
    pose.parts.filter(p => p.maskGroup).map(p => [p.name, p.maskGroup]),
  );
  if (lastVerts !== D.vertices) {
    lastVerts = D.vertices;
    meshPreviewDelta = {};
    for (let [mid, ed] of Object.entries(D.vertices)) {
      if (!mesh[mid]) continue;
      meshPreviewDelta[mid] = Object.fromEntries(
        Object.entries(ed).map(([i, v]) => [i, v.map((q, j) => q - mesh[mid].positions[i][j])]),
      );
    }
  }
  let ed = skinDeltas(meshPreviewDelta);
  let raw = skinned(pose, m, ed);
  partFrame = raw.map((p, i) => {
    let a = pose.parts[i],
      skin = D.skins[a.name];
    if (skin) {
      propImage('skin:' + a.name, skin);
      p = { ...p, tex: 'skin:' + a.name, uv: a.newUV };
    } else if (D.recolors?.[a.recolorSlot]) {
      const tex = 'recolor:' + a.recolorSlot;
      propImage(tex, D.recolors[a.recolorSlot]);
      p = { ...p, tex: img[tex] ? tex : p.tex };
    }
    return { ...p, name: a.name, anchor: a.anchor };
  });
  if (D.marks && Object.keys(D.marks).length) {
    let layers = new Map();
    for (const [k, v] of Object.entries(D.marks)) {
      if (D.hidden[v.source]) continue;
      let after = v.over || v.source;
      let arr = layers.get(after) || [];
      arr.push(
        surfaceFrame(
          k,
          v,
          pose.parts.find(p => p.name === v.source),
          m,
          activeClip,
          local,
        ),
      );
      layers.set(after, arr);
    }
    partFrame = partFrame.flatMap(p => [p, ...(layers.get(p.name) || [])]);
  }
  let visible = partFrame.filter(p => !D.hidden[p.name] && !D.masked?.[pose._maskByName?.[p.name]]);
  for (let [k, p] of Object.entries(D.props)) {
    const moving = gesture?.op === 'prop' && k === id;
    propImage(k, p);
    let r = {
      ...rigidFrame(
        p,
        m[pose._idx[p.bone]],
        p.x + (moving ? gesture.dx : 0),
        p.y + (moving ? gesture.dy : 0),
      ),
      tex: k,
      name: k,
    };
    partFrame.push(r);
    visible.push(r);
  }
  return visible;
}
function outline(p, stroke, fill) {
  if (!p) return;
  let { xy, tr } = p;
  g.beginPath();
  for (let j = 0; j < tr.length; j += 3) {
    for (let k = 0; k < 3; k++) {
      let i = tr[j + k] * 2,
        [x, y] = map(xy[i], xy[i + 1]);
      k ? g.lineTo(x, y) : g.moveTo(x, y);
    }
    g.closePath();
  }
  if (fill) {
    g.fillStyle = fill;
    g.fill();
  }
  if (stroke) {
    g.lineWidth = 0.8;
    g.strokeStyle = stroke;
    g.stroke();
  }
}
function paintSelection(parts, k) {
  propHandle = null;
  if (authorPick) {
    outline(
      partFrame.find(r => r.name === authorPick.source),
      '#ffd483',
      '#ffcf6038',
    );
    return;
  }
  if (D.marks?.[k]) return;
  let p = partFrame.find(p => p.name === k);
  outline(p, '#ffd483bb', '#ffcd612b');
  if (D.props[k]) {
    let a = D.props[k],
      m = mat[pose._idx[a.bone]],
      pos = map(...atBone(m, a.x + (gesture?.dx || 0), a.y + (gesture?.dy || 0)));
    propHandle = pos;
    circle(...pos, 7, '#ffd377');
    text('拖动附件', pos[0] + 10, pos[1]);
  }
}
function highlightBranch(parts, bn) {
  let cache = (pose._branch ??= new Map());
  if (!cache.has(bn)) {
    let names = new Set([bn]);
    for (let b of pose.bones) if (names.has(b.parent)) names.add(b.name);
    cache.set(bn, names);
  }
  let names = cache.get(bn);
  if (names.size > 100) return;
  for (let p of parts) if (names.has(p.anchor)) outline(p, null, '#ffc45530');
}
function partPick(x, y) {
  if (propHandle && Math.hypot(x - propHandle[0], y - propHandle[1]) < 14 && D.props[id]) {
    let m = mat[pose._idx[D.props[id].bone]],
      [ax, ay] = unbone(m, ...unmap(x, y));
    gesture = { op: 'prop', m, ax, ay, dx: 0, dy: 0 };
    return;
  }
  let [u, v] = unmap(x, y);
  for (let p of [...partFrame].reverse()) {
    if (D.hidden[p.name] || D.masked?.[pose._maskByName?.[p.name]] || p.opacity === 0) continue;
    let xy = p.xy,
      tr = p.tr;
    for (let j = 0; j < tr.length; j += 3) {
      let [a, b, c] = [tr[j] * 2, tr[j + 1] * 2, tr[j + 2] * 2];
      let area = (i, k) =>
          (xy[k] - xy[i]) * (v - xy[i + 1]) - (xy[k + 1] - xy[i + 1]) * (u - xy[i]),
        s = [area(a, b), area(b, c), area(c, a)],
        sum = s[0] + s[1] + s[2];
      if (Math.abs(sum) < 1e-6 || !(s.every(n => n >= 0) || s.every(n => n <= 0))) continue;
      let im = img[p.tex];
      if (im?.getContext) {
        let U = (s[1] * p.uv[a] + s[2] * p.uv[b] + s[0] * p.uv[c]) / sum,
          V = (s[1] * p.uv[a + 1] + s[2] * p.uv[b + 1] + s[0] * p.uv[c + 1]) / sum;
        if (
          im
            .getContext('2d')
            .getImageData(
              clamp(Math.floor(U * im.width), 0, im.width - 1),
              clamp(Math.floor(V * im.height), 0, im.height - 1),
              1,
              1,
            ).data[3] *
            (p.opacity ?? 1) <
          16
        )
          continue;
      }
      areaReset();
      list(p.name);
      anchor = '';
      inspect();
      drawSoon();
      return;
    }
  }
}
function areaReset() {
  area = '';
  $('group').value = '';
  $('filter').value = '';
}
// Keep the UV art private; scale displacements are applied in bind space before skinning.
const surfaceCache = new WeakMap();
function surfacePulse(v, active, local) {
  const duration = I.clips[active],
    reference = I.clips[v.clip];
  if (!(duration > 0 && reference > 0) || (active !== v.clip && v.scope !== 'all')) return 0;
  let cycles = v.cycles;
  if (active !== v.clip) {
    cycles *= duration / reference;
    if (I.clipLoops?.[active]) cycles = Math.max(1, Math.round(cycles));
  }
  if (v.timing === 'fit') {
    cycles = I.clipFrames?.[active] === 2 && !I.clipLoops?.[active] ? 0.5 : Math.max(1, cycles);
  }
  return (v.amplitude * (1 - Math.cos(2 * Math.PI * cycles * clamp(local / duration, 0, 1)))) / 2;
}
function surfaceFrame(k, v, p, m, active, local) {
  if (v.effect === 'opacity' || v.effect === 'static') {
    propImage(k, v);
    let q = v.effect === 'static' ? 1 : surfacePulse(v, active, local);
    return { name: k, anchor: p.anchor, tex: k, uv: v.uv, xy: p._xy, tr: p.triangles, opacity: q };
  }

  let cache = surfaceCache.get(v);
  if (!cache) {
    const tri = p.triangles.slice(3 * v.triangle, 3 * v.triangle + 3),
      cy = tri.reduce((a, i, n) => a + p.spanYZ[i][0] * v.bary[n], 0),
      cz = tri.reduce((a, i, n) => a + p.spanYZ[i][1] * v.bary[n], 0);
    cache = {
      part: { ...p, uvs: v.uv, tex: k, _xy: null },
      diff: p.spanYZ.map(([y, z]) => [y - cy, z - cz]),
      delta: Object.fromEntries(p.ids.map(i => [i, [0, 0, 0]])),
    };
    surfaceCache.set(v, cache);
  }
  let q = surfacePulse(v, active, local);
  p.ids.forEach((id, i) => {
    cache.delta[id][1] = cache.diff[i][0] * q;
    cache.delta[id][2] = cache.diff[i][1] * q;
  });
  propImage(k, v);
  let r = skinned({ ...pose, parts: [cache.part] }, m, { [p.mesh]: cache.delta })[0];
  return { ...r, name: k, anchor: p.anchor };
}
function focusSurface(v) {
  let r = partFrame.find(a => a.name === v.source);
  if (!r) return;
  let p = pose.parts.find(a => a.name === v.source),
    tri = p.triangles.slice(3 * v.triangle, 3 * v.triangle + 3),
    coord = j => tri.reduce((a, i, n) => a + r.xy[2 * i + j] * v.bary[n], 0),
    x = coord(0),
    y = coord(1);
  autoFrame = false;
  cam = fit([x - 14, x + 14], [y - 10, y + 10]);
  drawSoon();
}
function surfaceTools(v) {
  let k = id,
    alpha = v.effect === 'opacity';
  memo(
    '底片 ' +
      v.source.split('_').pop() +
      ' · ' +
      {
        static: '常显，沿用原片变形，不增加动画轨。',
        opacity: '透明度呼吸，不改变形状。',
        scale: '以定位点为中心独立缩放。',
      }[v.effect || 'scale'],
  );
  btn('放大印记', () => focusSurface(v));
  if (I.partAuthoring) btn('调整表面部件…', () => startAuthor(k));
  if (v.effect !== 'static') {
    field(
      alpha ? '峰值不透明度 / %' : '呼吸幅度 / %',
      fr(100 * v.amplitude),
      x => {
        if (x < 0 || x > (alpha ? 100 : 50))
          throw Error(alpha ? '透明度范围：0–100%' : '幅度范围：0–50%');
        commit(['marks', k, 'amplitude'], x / 100);
      },
      { step: 0.5 },
    );
    if (I.surfaceScope)
      field('呼吸作用范围', v.scope || 'single', x => commit(['marks', k, 'scope'], x), {
        choices: [
          ['single', '仅 ' + v.clip],
          ['all', '全部角色动作'],
        ],
      });
    field(
      '每段 ' + v.clip + ' 呼吸次数',
      v.cycles,
      x => {
        if (!Number.isInteger(x) || x < 1 || x > 8) throw Error('次数必须是 1–8 的整数');
        commit(['marks', k, 'cycles'], x);
      },
      { step: 1 },
    );
    if (alpha)
      field('短动作呼吸', v.timing || 'tempo', x => commit(['marks', k, 'timing'], x), {
        choices: [
          ['tempo', '保持原节奏'],
          ['fit', '适配动作时长'],
        ],
      });
    if (alpha && v.timing === 'fit')
      memo('短动作也会安排一个呼吸；只有两帧的非循环动作只做淡入。');
    else memo(
      '当前设定：每 ' +
        (I.clips[v.clip] / v.cycles).toFixed(2) +
        (v.scope === 'all'
          ? ' 秒一次（参照 ' + v.clip + '）。短动作只播放一段；循环动作首尾衔接。'
          : alpha
            ? ' 秒一次。首尾和其他动作均显示原色。'
            : ' 秒一次。其他动作跟随躯干，不叠加呼吸。'),
    );
  }
  btn('导出印记 PNG', () => {
    if (img[k]) downloadPNG(img[k], k + '.png');
  });
  btn('替换印记 PNG…', () => {
    let f = el('input');
    f.type = 'file';
    f.accept = 'image/png';
    f.onchange = async () => {
      try {
        let file = f.files[0];
        if (!file) return;
        let b = await createImageBitmap(file);
        if (
          file.type !== 'image/png' ||
          Math.max(b.width, b.height) > 2048 ||
          Math.min(b.width, b.height) < 4
        ) {
          b.close();
          throw Error('请选择 4–2048 像素透明 PNG');
        }
        let c = el('canvas');
        c.width = b.width;
        c.height = b.height;
        let ctx = c.getContext('2d');
        ctx.drawImage(b, 0, 0);
        b.close();
        let edges = [
          [0, 0, c.width, 1],
          [0, c.height - 1, c.width, 1],
          [0, 0, 1, c.height],
          [c.width - 1, 0, 1, c.height],
        ];
        if (edges.some(e => ctx.getImageData(...e).data.some((n, i) => i % 4 === 3 && n)))
          throw Error('印记四边须保留至少 1 像素透明边界');
        if (D.marks?.[k]) commit(['marks', k, 'png'], c.toDataURL().split(',')[1]);
      } catch (e) {
        error(e);
      }
    };
    f.click();
  });
  btn('移除独立印记', () => {
    let marks = { ...D.marks };
    delete marks[k];
    commit(['marks'], marks);
    list(v.source);
    inspect();
    drawSoon();
  });
}
function partTools() {
  let p = pose.parts.find(v => v.name === id),
    a = D.props[id];
  if (D.marks?.[id]) return surfaceTools(D.marks[id]);
  if (!p && !a) return;
  btn('放大选中部件', () => {
    let r = partFrame.find(r => r.name === id);
    if (!r) return;
    let x = [],
      y = [];
    for (let i = 0; i < r.xy.length; i += 2) {
      x.push(r.xy[i]);
      y.push(r.xy[i + 1]);
    }
    if (Math.max(...x) - Math.min(...x) < 0.01 || Math.max(...y) - Math.min(...y) < 0.01) {
      set('status', '这个部件在当前帧收起了，请换动作或时间。');
      return;
    }
    autoFrame = false;
    cam = fit(x, y);
    drawSoon();
  });
  if (D.recolors?.[p?.recolorSlot]?.parts.includes(p.name))
    memo('此片使用专属颜色图集，未改原图集、顶点、UV 或蒙皮。');
  if (p?.lock) {
    if (p.maskGroup) {
      let group = p.maskGroup,
        off = D.masked?.[group];
      btn(off ? '恢复贴图（全部动作）' : '隐藏贴图（全部动作）', () => {
        let mask = { ...D.masked };
        if (mask[group]) delete mask[group];
        else mask[group] = true;
        commit(['masked'], mask);
        list(p.name);
        inspect();
      });
      memo(
        '作用于原部件 ' +
          group.split('__').at(-1) +
          ' 的所有预览分片及全部角色动作，不改共享图集。',
      );
    }
    memo('只读 · ' + p.lock + '。保留原形、绑定和动画；不提供移除、替换或网格写入。');
    return;
  }
  if (p && !D.hidden[id]) skinTools(p);
  if (p && D.skins[id]) return;
  let bone = a?.bone || anchor || p.anchor;
  field(
    '挂接骨骼',
    bone,
    v => {
      if (a) commit(['props', id, 'bone'], v);
      else anchor = v;
    },
    { choices: pose.bones.map(b => [b.name, boneLabel(b.name)]) },
  );
  if (p) {
    memo(`归类按主要骨权重：${boneLabel(p.anchor)}。黄色网格为实际选择；同一件衣物可能含多片。`);
    btn(D.hidden[id] ? '恢复此部件' : '移除此部件', () => {
      let h = { ...D.hidden };
      if (h[id]) delete h[id];
      else h[id] = true;
      commit(['hidden'], h);
      list(id);
      inspect();
    });
    btn('导出选中部件 .fgopart', () => {
      try {
        exportPart(p);
      } catch (e) {
        error(e);
      }
    });
    btn('刚性替换（单骨）…', () =>
      I.partAuthoring ? startAuthor(null, p.name) : choosePart(true),
    );
  } else {
    if (I.partAuthoring) btn('调整附件网格与挂点…', () => startAuthor(id));
    field('附件名称', a.label, v => commit(['props', id, 'label'], v.slice(0, 96) || a.label), {
      type: 'text',
    });
    for (let [k, label] of Object.entries({
      x: '水平偏移',
      y: '垂直偏移',
      angle: '局部旋转 / 度',
      scale: '缩放',
      depth: '深度 / Unity 单位',
    }))
      field(label, a[k], v => {
        if ((k === 'scale' && (v <= 0 || v > 100)) || (k === 'depth' && Math.abs(v) > 10))
          throw Error('超出附件允许范围');
        commit(['props', id, k], v);
      });
    btn('删除新增附件', () => {
      let obj = { ...D.props };
      delete obj[id];
      id = '';
      commit(['props'], obj);
      list();
      inspect();
      drawSoon();
    });
  }
  btn('新增 PNG / 模型部件…', () => (I.partAuthoring ? startAuthor() : choosePart(false)));
  memo('PNG 生成新网格；其他角色的 .fgopart 保留三角面和 UV，固定到一个目标骨，不转移多骨蒙皮。');
}
let authorPick = null;
// One scratch context per editor (not one per dialog). Copy each pass immediately,
// before the browser discards the WebGL drawing buffer. Same fallback as the stage.
let fittingScratch, fittingGPU;
function fittingLayer(canvas, rows, cam, images = img) {
  const w = canvas.width,
    h = canvas.height,
    ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, w, h);
  if (!rows.length) return;
  if (!fittingScratch) {
    fittingScratch = el('canvas');
    try {
      fittingGPU = renderer(fittingScratch);
    } catch {
      /* Canvas2D below */
    }
  }
  if (fittingGPU) {
    if (fittingScratch.width !== w) fittingScratch.width = w;
    if (fittingScratch.height !== h) fittingScratch.height = h;
    fittingGPU(rows, images, cam, w, h);
    ctx.drawImage(fittingScratch, 0, 0);
  } else drawSoftware(rows, ctx, (x, y) => [cam.x + cam.s * x, cam.y - cam.s * y], images);
}
// Off-screen actor evidence uses the same skinning, draft textures and materials as the stage.
async function observationLayers(view, state, current) {
  const name = view.clip;
  const [p, clip] = await Promise.all([
    pose || api('pose'),
    clips[name] || api('clip?id=' + encodeURIComponent(name)),
    ...Object.keys(I.textures)
      .filter(k => k[0] === 'm')
      .map(k => imageFor(k)),
    ...Object.keys(state.vertices)
      .filter(k => !mesh[k])
      .map(async k => {
        mesh[k] = await api('mesh?id=' + encodeURIComponent(k));
        lastVerts = null;
      }),
  ]);
  current();
  pose = p;
  clips[name] = clip;
  view.time = clamp(view.time, 0, clip.duration);
  const matrices = bonesAt(pose, patchedTracks(name), view.time);
  costume(matrices, name, view.time);
  await Promise.all(loadingArt.values());
  current();
  return { rows: costume(matrices, name, view.time), allRows: partFrame, matrices };
}
function observationCamera(rows, width, height) {
  let left = Infinity,
    right = -Infinity,
    bottom = Infinity,
    top = -Infinity;
  for (const { xy } of rows) {
    for (let i = 0; i < xy.length; i += 2) {
      if (!Number.isFinite(xy[i]) || !Number.isFinite(xy[i + 1])) continue;
      left = Math.min(left, xy[i]);
      right = Math.max(right, xy[i]);
      bottom = Math.min(bottom, xy[i + 1]);
      top = Math.max(top, xy[i + 1]);
    }
  }
  if (left === Infinity) return { x: width / 2, y: height / 2, s: 1 };
  const s = Math.min(
    (width - 30) / Math.max(1, right - left),
    (height - 30) / Math.max(1, top - bottom),
  );
  return { x: (width - s * (left + right)) / 2, y: (height + s * (top + bottom)) / 2, s };
}
function saveBlob(data, filename) {
  const a = el('a');
  a.href = URL.createObjectURL(data);
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}
let agentBasis,
  agentDraft,
  agentRun = 0;
const agentOpen = () => $('agentDialog').open;
const agentMessage = msg => set('agentStatus', msg);
const agentCurrent = basis => basis?.version === draftRevision && basis.draft === D;
function agentButtons() {
  $('downloadObservation').disabled = opBusy;
  $('agentPick').disabled = opBusy || !agentCurrent(agentBasis);
  $('agentApply').disabled = opBusy || !agentDraft || !agentCurrent(agentDraft.basis);
}
function agentBusy(busy) {
  opBusy = busy;
  badges();
  agentButtons();
}
function clearAgentPreview() {
  agentDraft = null;
  $('agentReview').hidden = true;
  $('agentChanges').replaceChildren();
  agentButtons();
}
function openAgent() {
  if (!D || !clipName || opBusy || agentOpen()) return;
  stop();
  endViewInput(null, true);
  cancelCurveInput();
  if (!agentCurrent(agentBasis)) agentBasis = null;
  clearAgentPreview();
  agentMessage(
    agentBasis
      ? '可以导入针对这份快照的 JSON 提案。'
      : '生成快照后，请保留这个编辑页面不刷新、不修改草稿。',
  );
  $('agentDialog').showModal();
}
function agentGuard(basis, run) {
  if (!agentOpen() || run !== agentRun) throw Error('审阅已关闭');
  if (!agentCurrent(basis) || (basis.id && basis !== agentBasis))
    throw Error('草稿或快照已变化，请重新生成观察快照');
}
async function captureObservation() {
  if (!agentOpen() || !D || !clipName || opBusy) return;
  clearAgentPreview();
  const state = D,
    version = draftRevision;
  const view = { clip: clipName, time: ['parts', 'bone', 'cam'].includes(mode) ? t : 0 };
  const candidate = { draft: state, version, view },
    run = ++agentRun;
  const current = () => agentGuard(candidate, run);
  agentBusy(true);
  agentMessage('正在生成本地只读观察快照…');
  try {
    const canvas = el('canvas');
    canvas.width = 600;
    canvas.height = 600;
    const { rows } = await observationLayers(view, state, current);
    fittingLayer(canvas, rows, observationCamera(rows, canvas.width, canvas.height));
    const response = await fetch('observe', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ draft: state, view, frame: canvas.toDataURL().split(',')[1] }),
    });
    if (!response.ok) throw Error((await response.json()).error || response.status);
    const zip = await response.blob();
    current();
    const id = response.headers.get('X-Model-Observation');
    if (!id) throw Error('快照缺少版本标识');
    agentBasis = { ...candidate, id };
    saveBlob(zip, 'model-' + I.id + '-observation.zip');
    const message =
      '观察快照已下载：' + view.clip + ' · ' + view.time.toFixed(3) + ' s。未保存或修改草稿。';
    set('status', message);
    agentMessage(message);
  } catch (e) {
    if (agentOpen() && run === agentRun) agentMessage('未完成：' + e.message);
  } finally {
    agentBusy(false);
  }
}
const agentFields = {
  label: '名称',
  bone: '挂点',
  x: '水平偏移',
  y: '垂直偏移',
  angle: '角度',
  scale: '缩放',
  depth: '深度',
};
function agentDescription(change) {
  const { op, part, before, after } = change;
  if (op === 'part.visibility')
    return (after ? '隐藏：' : '恢复：') + part + (change.masked ? '（贴图仍被遮罩）' : '');
  if (op === 'attachment.add')
    return (
      '新增附件「' +
      after.label +
      '」 · ' +
      change.vertices +
      ' 顶点 · ' +
      Object.entries(agentFields)
        .filter(([key]) => key !== 'label')
        .map(([key, label]) => label + ' ' + after[key])
        .join('；')
    );
  return (
    '调整附件「' +
    before.label +
    '」：' +
    Object.entries(agentFields)
      .filter(([key]) => before[key] !== after[key])
      .map(([key, label]) => label + ' ' + before[key] + ' → ' + after[key])
      .join('；')
  );
}
function proposalRows(allRows, next, matrices) {
  const keep = allRows.filter(
    row =>
      !Object.hasOwn(next.props, row.name) &&
      !Object.hasOwn(next.hidden, row.name) &&
      !next.masked?.[pose._maskByName[row.name]],
  );
  for (const [k, p] of Object.entries(next.props))
    keep.push({ ...rigidFrame(p, matrices[pose._idx[p.bone]]), tex: k, name: k });
  return keep;
}
async function stageAgentProposal(file) {
  const basis = agentBasis;
  if (opBusy || !agentOpen() || !agentCurrent(basis)) return;
  clearAgentPreview();
  const run = ++agentRun,
    current = () => agentGuard(basis, run);
  agentBusy(true);
  agentMessage('正在检查提案并生成对照预览…');
  try {
    const { decodeProposal, materializeProposal } = await import('./model_agent.js');
    const { proposal, art } = await decodeProposal(file, basis, current);
    current();
    const result = await api('proposal-preview', { draft: basis.draft, proposal });
    current();
    const { next, fresh } = materializeProposal(basis.draft, proposal, art, result);
    const { rows, allRows, matrices } = await observationLayers(
      { ...basis.view },
      basis.draft,
      current,
    );
    const after = proposalRows(allRows, next, matrices);
    const left = $('agentBefore'),
      right = $('agentAfter');
    const view = observationCamera([...rows, ...after], left.width, left.height);
    fittingLayer(left, rows, view);
    fittingLayer(right, after, view, { ...img, ...fresh });
    set('agentSummary', proposal.summary || '（没有提案说明）');
    set(
      'agentView',
      '同一取景对照：' +
        basis.view.clip +
        ' · ' +
        basis.view.time.toFixed(3) +
        ' s（正交投影，不显示 Unity 深度）',
    );
    $('agentChanges').replaceChildren(
      ...result.changes.map(change => el('li', agentDescription(change))),
    );
    agentDraft = { basis, next };
    $('agentReview').hidden = false;
    const collapsed = result.changes.some(change => {
      if (change.op === 'part.visibility') return false;
      const [a, b, c, d] = matrices[pose._idx[change.after.bone]];
      return Math.abs(a * d - b * c) < 1e-7;
    });
    agentMessage(
      collapsed
        ? '校验通过，但有附件挂点在此帧缩到不可见。可换到能看到挂点的动作帧并重新生成快照。'
        : '校验通过。这些更改尚未应用，请检查模型和改动列表。',
    );
  } catch (e) {
    if (agentOpen() && run === agentRun) agentMessage('未接受提案：' + e.message);
  } finally {
    agentBusy(false);
  }
}
async function applyAgentProposal() {
  if (opBusy || !agentOpen() || !agentDraft) return;
  const { basis, next } = agentDraft,
    run = ++agentRun;
  agentBusy(true);
  try {
    agentGuard(basis, run);
    await api('validate', next);
    agentGuard(basis, run);
    commitDraft(next);
    if (mode === 'parts') {
      list(id);
      inspect();
    }
    agentBasis = null;
    $('agentDialog').close();
    set('status', '已应用 Agent 提案，可一步撤销；未保存、未导出。');
  } catch (e) {
    if (agentOpen() && run === agentRun) {
      clearAgentPreview();
      agentMessage('未应用提案：' + e.message);
    }
  } finally {
    agentBusy(false);
  }
}
async function startAuthor(edit = null, replacing = null) {
  try {
    stop();
    const state = D,
      version = rev,
      { openAuthor } = await import('./part_author.js');
    if (mode !== 'parts' || !pose || !C() || state !== D || rev !== version) return;
    const clock = t,
      matrices = bonesAt(pose, patchedTracks(), clock),
      layers = costume(matrices, clipName, clock);
    await Promise.all(loadingArt.values());
    if (mode !== 'parts' || state !== D || rev !== version || clock !== t) return;
    openAuthor({
      I,
      D,
      pose,
      id,
      clipName,
      boneLabel,
      template,
      loadRigidFile,
      edit,
      replacing,
      preferredBone: $('tools').querySelector('[data-field="挂接骨骼"]')?.value,
      fitting: {
        clock,
        layers,
        matrix: name => matrices[pose._idx[name]],
        rigidFrame,
        atBone,
        render: fittingLayer,
      },
      frame: name => partFrame.find(p => p.name === name),
      local: (bone, x, y) => unbone(mat[pose._idx[bone]], x, y),
      picking: (handler, msg) => {
        authorPick = handler;
        set('hint', msg || modes.parts[3]);
        set('status', msg || '');
        drawSoon();
      },
      apply: async (kind, k, v) => {
        if (D !== state) throw Error('草稿已更改，请重新打开新建部件');
        const next = { ...D, [kind]: { ...D[kind], [k]: v } };
        if (replacing) {
          if (kind !== 'props') throw Error('替换仅限单骨附件');
          next.hidden = { ...D.hidden, [replacing]: true };
        }
        await api('validate', next);
        if (D !== state || mode !== 'parts') throw Error('草稿已变化');
        commitDraft(next);
        areaReset();
        list(k);
        inspect();
        drawSoon();
        set('status', '已应用到当前草稿，可撤销；尚未保存。');
      },
    });
  } catch (ex) {
    error(ex);
  }
}
$('newPart').onclick = () => startAuthor();
function choosePart(replace) {
  stop();
  takeOver = replace;
  $('importPart').click();
}
function exportPart(p) {
  let r = partFrame.find(q => q.name === p.name),
    bind = mat[pose._idx[p.anchor]],
    im = img[p.tex],
    uv = r.uv,
    us = uv.filter((_, i) => i % 2 === 0),
    vs = uv.filter((_, i) => i % 2 === 1),
    l = clamp(Math.floor(Math.min(...us) * im.width) - 1, 0, im.width - 1),
    top = clamp(Math.floor(Math.min(...vs) * im.height) - 1, 0, im.height - 1),
    w = clamp(Math.ceil(Math.max(...us) * im.width) + 1, l + 1, im.width) - l,
    h = clamp(Math.ceil(Math.max(...vs) * im.height) + 1, top + 1, im.height) - top,
    cv = el('canvas');
  cv.width = w;
  cv.height = h;
  cv.getContext('2d').drawImage(im, l, top, w, h, 0, 0, w, h);
  let xy = [];
  if (Math.abs(bind[0] * bind[3] - bind[1] * bind[2]) < 1e-8 && p.rest) {
    xy = p.rest.map(fr);
    set('status', '该帧挂点已收起，使用原始绑定姿势导出。');
  } else
    for (let j = 0; j < r.xy.length; j += 2) xy.push(...unbone(bind, r.xy[j], r.xy[j + 1]).map(fr));
  let data = {
    format: 'fgo-rigid-part/1',
    label: short(p.anchor) + '_' + p.name.split('_').pop(),
    xy,
    uv: uv.map((v, i) => (i % 2 ? (v * im.height - top) / h : (v * im.width - l) / w)),
    tr: r.tr,
    png: cv.toDataURL().split(',')[1],
  };
  let url = URL.createObjectURL(new Blob([JSON.stringify(data)], { type: 'application/json' }));
  let link = el('a');
  link.href = url;
  link.download = data.label + '.fgopart';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 15000);
}
async function loadRigidFile(f) {
  if (f.size > 30e6) throw Error('单个部件文件上限 30 MB');
  let p;
  if (f.name.toLowerCase().endsWith('.fgopart')) {
    let d = JSON.parse(await f.text());
    if (
      d.format !== 'fgo-rigid-part/1' ||
      !Array.isArray(d.xy) ||
      d.xy.length < 6 ||
      d.xy.length > 131070 ||
      d.xy.length % 2 ||
      !Array.isArray(d.uv) ||
      d.xy.length !== d.uv.length ||
      !d.xy.concat(d.uv).every(Number.isFinite) ||
      !Array.isArray(d.tr) ||
      !d.tr.length ||
      d.tr.length % 3 ||
      d.tr.length > 400000 ||
      !d.tr.every(i => Number.isInteger(i) && i >= 0 && i < d.xy.length / 2) ||
      typeof d.png !== 'string'
    )
      throw Error('部件文件格式不匹配');
    let test = new Image();
    test.src = 'data:image/png;base64,' + d.png;
    await test.decode();
    if (Math.max(test.width, test.height) > 4096) throw Error('部件图像超过 4096');
    p = { label: String(d.label).slice(0, 96) || '部件', png: d.png, xy: d.xy, uv: d.uv, tr: d.tr };
  } else {
    let b = await createImageBitmap(f);
    if (f.type !== 'image/png' || Math.max(b.width, b.height) > 4096) {
      b.close();
      throw Error('请选择最大 4096 × 4096 的 PNG');
    }
    let cv = el('canvas');
    cv.width = b.width;
    cv.height = b.height;
    cv.getContext('2d').drawImage(b, 0, 0);
    b.close();
    let x = 20,
      y = (x * cv.height) / cv.width;
    p = {
      label: f.name.slice(0, 96),
      png: cv.toDataURL().split(',')[1],
      xy: [-x, -y, x, -y, x, y, -x, y],
      uv: [0, 1, 1, 1, 1, 0, 0, 0],
      tr: [0, 1, 2, 2, 3, 0],
    };
  }
  return p;
}
$('importPart').onchange = async e => {
  let f = e.target.files[0];
  e.target.value = '';
  if (!f) return;
  let existing = id,
    replace = takeOver,
    bind = $('tools').querySelector('[data-field="挂接骨骼"]')?.value;
  try {
    if (!bind) throw Error('请选择挂接骨骼');
    let p = await loadRigidFile(f);
    if (mode !== 'parts' || id !== existing) throw Error('选区已变化，请再次导入');
    let k = 'add_' + crypto.randomUUID().replaceAll('-', '').slice(0, 12);
    undo.push(D);
    if (undo.length > 24) undo.shift();
    redo = [];
    D = {
      ...D,
      props: {
        ...D.props,
        [k]: { ...p, bone: bind, x: 0, y: 0, angle: 0, scale: 1, depth: -0.01 },
      },
      hidden: replace ? { ...D.hidden, [existing]: true } : D.hidden,
    };
    advanceDraftRevision();
    areaReset();
    list(k);
    inspect();
    badges();
    drawSoon();
  } catch (ex) {
    error(ex);
  }
};
// Pose mode's fields: the selected bone's rotation and position where a pose edit would go.
function poseTools() {
  let { rotate, move } = poseChannels(id.split('/')[0]);
  if (!rotate.length && !move.length) {
    memo('姿势模式：这根骨骼在此动作里没有可编辑的旋转或位移通道。');
    return;
  }
  for (let toks of [rotate, move]) {
    if (!toks.length) continue;
    let plan;
    try {
      plan = posePlan(toks);
    } catch (e) {
      memo('姿势模式：' + e.message);
      continue;
    }
    for (let k of toks) {
      let f = k.split('/')[2],
        name = f === 'value' ? '旋转 / °' : '位移 ' + f.toUpperCase(),
        note = C().channels[k].whole
          ? '（整条偏移）'
          : keyAt(keysOf(k), plan.time) < 0
            ? '（插值）'
            : '';
      field(
        name + note,
        fr(plan.base[k]),
        v => {
          let p = posePlan(toks);
          putPose(p, { [k]: v - p.base[k] });
        },
        { name },
      );
    }
  }
  memo(
    '姿势模式：拖外圈旋转、拖中心十字移动整根骨骼，每次拖动撤销一步。播放位置不在关键帧上时，改动写在最近的整帧并自动加关键帧，数值标「插值」；标「整条偏移」的通道整条一起移动。',
  );
}
function motionTools(ch) {
  let name = id.split('/')[0],
    keys = keysOf();
  memo('当前骨骼：' + boneLabel(name) + '。暖色叠层标出由此骨及子骨主要控制的部件。');
  if (ch.whole || keys.length < 3) {
    memo(
      ch.whole
        ? '这个通道不能写入新循环。选择同部位标记「可塑」的通道。'
        : '这个通道只有首尾两个关键帧。先在曲线上双击加关键帧，再写入循环。',
    );
    return;
  }
  let transformed = fn => {
    let vals = keys.map(k => k[1]);
    putKeys(keys.map(([s], i) => [s, fr(fn(vals, s, i))]));
  };
  btn('反转运动方向', () => transformed((v, s, i) => 2 * v[0] - v[i]));
  field(
    '往返次数 / 整段',
    repeats,
    v => {
      repeats = clamp(Math.round(v), 1, 16);
      inspect();
    },
    { step: '1' },
  );
  field('摆幅 / 当前通道单位', amp, v => (amp = v));
  btn('写入往返循环', () => {
    let t0 = keys[0][0],
      span = keys.at(-1)[0] - t0;
    if (span <= 0 || keys.length < repeats * 2 + 1) {
      error(Error('关键帧数不足以表示这些循环，请减少次数或先加关键帧'));
      return;
    }
    transformed((v, s) => v[0] + amp * Math.sin((2 * Math.PI * repeats * (s - t0)) / span));
  });
  memo('方向以首帧为基准翻转；循环替换本通道现有关键帧，首尾相接。其他骨骼和动作长度不变。');
}
// Same sequence clock drives actor, cut-in, and actual serialized BattleCamera keys.
const shotName = c =>
  (({ position: '位置', eulerAngles: '旋转', fieldOfView: '视野角', localScale: '缩放' })[c.prop] ??
    c.prop) + (c.prop === 'fieldOfView' ? ' / 度' : ' ' + c.axis.toUpperCase());
async function loadFilm() {
  if (filmPromise) return filmPromise;
  filmPromise = (async () => {
    let names = new Set(
      Object.values(I.events)
        .filter(e => e.target === '/Actor' && e.fields.animationName)
        .map(e => e.fields.animationName),
    );
    await Promise.all(
      [...names]
        .filter(n => I.clips[n] && !clips[n])
        .map(async n => (clips[n] = await api('clip?id=' + encodeURIComponent(n)))),
    );
    if (I.hasCutin) {
      cutin = await api('cutin');
      await Promise.all([...new Set(cutin.pose.parts.map(p => p.tex))].map(k => imageFor(k)));
    }
    for (let [i, c] of Object.entries(I.sceneCurves)) sceneIndex[[c.target, c.prop, c.axis]] = i;
  })().catch(e => {
    filmPromise = null;
    throw e;
  });
  return filmPromise;
}
function valueAt(ci, time) {
  let c = I.sceneCurves[ci],
    keys = c?.keys;
  if (!keys?.length) return;
  let val = i => D.cameraKeys[ci]?.[i] ?? keys[i].v;
  if (time <= keys[0].time) return val(0);
  let j = keys.findIndex(k => k.time > time);
  if (j < 0) return val(keys.length - 1);
  let i = j - 1,
    a = keys[i],
    b = keys[j],
    span = b.time - a.time,
    u = (time - a.time) / span;
  if (a.b === null || b.a === null) return val(i);
  return (
    (2 * u ** 3 - 3 * u * u + 1) * val(i) +
    (u ** 3 - 2 * u * u + u) * span * a.b +
    (-2 * u ** 3 + 3 * u * u) * val(j) +
    (u ** 3 - u * u) * span * b.a
  );
}
const vec = (target, prop, otherwise) =>
  'xyz'.split('').map((axis, i) => valueAt(sceneIndex[[target, prop, axis]], t) ?? otherwise[i]);
function shotTools() {
  sequenceUse();
  filmTools();
  let c = I.sceneCurves[id];
  shotKey = clamp(shotKey, 0, c.keys.length - 1);
  let k = c.keys[shotKey];
  sequenceAt(k.time);
  field(
    '镜头关键帧',
    shotKey,
    v => {
      shotKey = +v;
      setClock(c.keys[shotKey].time);
      inspect();
      drawSoon();
    },
    { choices: c.keys.map((k, i) => [i, `${k.time.toFixed(3)} s${k.key ? '' : ' · 只读'}`]) },
  );
  if (k.key)
    field(shotName(c), fr(D.cameraKeys[id]?.[shotKey] ?? k.v), v => {
      if (c.prop === 'fieldOfView' && (v < 1 || v > 179)) throw Error('视野角须在 1–179 度之间');
      setClock(k.time);
      commit(['cameraKeys', id, String(shotKey)], v);
    });
  memo(
    `${c.target} · ${c.prop}。改变数值会同步更新曲线和序列内部关键帧。灰点没有唯一匹配，不写回。`,
  );
  btn('在此时刻看宝具时间线', async () => {
    let v = t;
    await changeMode('np');
    setClock(v);
    drawSoon();
  });
}
function drawShot() {
  let c = I.sceneCurves[id],
    v = c.keys.map((k, i) => D.cameraKeys[id]?.[i] ?? k.v),
    min = Math.min(...v),
    max = Math.max(...v),
    pad = Math.max(0.1, (max - min) * 0.15);
  min -= pad;
  max += pad;
  let X = v => 32 + (v / I.duration) * (W - 48),
    Y = v => H - 32 - ((v - min) / (max - min)) * (H - 58);
  line(32, H - 32, W - 15, H - 32, '#87a19b');
  text(fr(max).toString(), 3, 16);
  text('0 s', 28, H - 14);
  text(I.duration + ' s', W - 52, H - 14);
  g.beginPath();
  for (let i = 0; i <= 180; i++) {
    let st = (I.duration * i) / 180,
      x = X(st),
      y = Y(valueAt(id, st));
    i ? g.lineTo(x, y) : g.moveTo(x, y);
  }
  g.strokeStyle = '#8cd8c4';
  g.stroke();
  hit = [];
  c.keys.forEach((k, i) => {
    let x = X(k.time),
      y = Y(v[i]);
    circle(x, y, i === shotKey ? 6 : 4, i === shotKey ? '#ffcc75' : k.key ? '#b2dbcd' : '#768682');
    hit.push({ k: i, x, y });
  });
  line(X(t), 16, X(t), H - 28, '#f4ba64');
  set('stamp', shotName(c) + ' · 点击圆点选择关键帧');
}
function invCamera(dx, dy, dz, rot) {
  let r = rot.map(n => (n * Math.PI) / 180),
    [sx, sy, sz] = r.map(Math.sin),
    [cx, cy, cz] = r.map(Math.cos);
  let x = cy * dx - sy * dz,
    z = sy * dx + cy * dz,
    y = cx * dy + sx * z;
  z = -sx * dy + cx * z;
  return [cz * x + sz * y, -sz * x + cz * y, z];
}
let filmsLoading = new Map();
function fetchClip(n) {
  if (!clips[n] && I.clips[n] && !filmsLoading.has(n))
    filmsLoading.set(
      n,
      api('clip?id=' + encodeURIComponent(n))
        .then(c => {
          clips[n] = c;
          drawSoon();
        })
        .catch(error),
    );
}
function drawFilm() {
  let cv = $('film'),
    [w, h] = sizeCanvas(cv);
  if (!w || !h || !pose) return;
  syncRef();
  if (filmGPU === undefined) filmGPU = renderer(cv);
  let actorClip = clipName,
    cutName = '',
    target = '/Actor',
    m = pose,
    tr = null,
    local = t,
    tag = '',
    cp = [0, 1, -4],
    rot = [0, 0, 0],
    pos = [0, 0, 0],
    fov = 40,
    near = 0.02,
    far = 3000,
    drawParts = [];
  if (mode === 'cam') {
    cp = gesture?.op === 'camera' ? gesture.val : (D.cameras[id] ?? I.cameras[id].xyz);
    tr = patchedTracks();
    tag = '普通机位试拍 · ' + clipName + '（手动配对，固定朝向/FOV）';
  } else {
    let events = Object.entries(I.events)
      .map(([i, e]) => ({
        ...e,
        f: {
          ...e.fields,
          ...D.events[i],
          ...(gesture?.op === 'event' && gesture.id === i ? { firetime: gesture.value } : {}),
        },
      }))
      .filter(e => e.f.firetime <= t + 1e-6)
      .sort((a, b) => b.f.firetime - a.f.firetime);
    let event = events.find(
      e =>
        ((e.target === '/Actor' && e.f.animationName) ||
          (cutin && e.target === cutin.target && e.f.AnimationName)) &&
        t - e.f.firetime <= (e.f.stopTime - e.f.startTime) / (e.f.playbackSpeed || 1) + 0.001,
    );
    let settings = events.find(e => e.class === 'USFGOCameraSettingsEvent');
    if (settings) {
      near = settings.f.nearClipPlane;
      far = settings.f.farClipPlane;
    }
    const camera = '/Cameras/BattleCamera';
    cp = vec(camera, 'position', cp);
    rot = vec(camera, 'eulerAngles', rot);
    fov = valueAt(sceneIndex[[camera, 'fieldOfView', 'x']], t) ?? 40;
    if (event) {
      let f = event.f;
      local = f.startTime + (t - f.firetime) * (f.playbackSpeed || 1);
      target = event.target;
      if (target === '/Actor') {
        actorClip = f.animationName;
        fetchClip(f.animationName);
        tr = clips[f.animationName] ? patchedTracks(f.animationName) : null;
        tag = '角色 · ' + f.animationName;
      } else {
        cutName = f.AnimationName;
        m = cutin.pose;
        tr = cutin.clips[f.AnimationName];
        tag = '宝具特写 · ' + f.AnimationName;
      }
      pos = vec(target, 'position', pos);
    } else {
      let fx = events.find(e => e.class === 'USFGOPlayEffectEvent');
      tag = fx ? '特效段 · ' + fx.target.split('/').pop() + '（粒子不重放）' : '无可重建角色动作';
    }
  }
  if (cutName && cutin.spatial?.[cutName] && filmGPU) {
    drawParts = spatialParts(
      cutin.spatial[cutName],
      local,
      pos,
      vec(target, 'eulerAngles', [0, 0, 0]),
      vec(target, 'localScale', [1, 1, 1]),
      cp,
      rot,
      h,
      fov,
      near,
      far,
    );
  } else if (tr && filmGPU) {
    let matrices = bonesAt(m, tr, local),
      parts = m === pose ? costume(matrices, actorClip, local) : skinned(m, matrices),
      ppu = m.pixelsPerUnit || 100,
      focus = h / (2 * Math.tan((clamp(fov, 1, 179) * Math.PI) / 360));
    let scale = mode === 'cam' ? [1, 1, 1] : vec(target, 'localScale', [1, 1, 1]);
    for (let p of parts) {
      let xy = new Float32Array(p.xy.length),
        ok = true;
      for (let j = 0; j < xy.length; j += 2) {
        let v = invCamera(
          pos[0] - cp[0] + (p.xy[j] / ppu) * scale[0],
          pos[1] - cp[1] + (p.xy[j + 1] / ppu) * scale[1],
          pos[2] - cp[2],
          rot,
        );
        if (v[2] <= near || v[2] > far) {
          ok = false;
          break;
        }
        xy[j] = (focus * v[0]) / v[2];
        xy[j + 1] = (focus * v[1]) / v[2];
      }
      if (ok) drawParts.push({ ...p, xy });
    }
  }
  if (filmGPU)
    filmGPU(drawParts, img, { s: filmView.s, x: w / 2 + filmView.x, y: h / 2 + filmView.y }, w, h);
  if (mode === 'shot') set('usageNow', phaseAt(t));
  set(
    'caption',
    `${tag}  ·  ${Number(fov).toFixed(1)}°  ·  ${t.toFixed(2)} s${!filmGPU ? ' · WebGL 不可用' : cutName ? ' · 特写三维蒙皮' : ' · 二维构图参考'}`,
  );
}
function spatialParts(clip, local, pos, ang, sc, cp, rot, h, fov, near, far) {
  let out = [],
    f = h / (2 * Math.tan((clamp(fov, 1, 179) * Math.PI) / 360)),
    [sx, sy, sz] = ang.map(n => Math.sin((n * Math.PI) / 180)),
    [cx, cy, cz] = ang.map(n => Math.cos((n * Math.PI) / 180)),
    projected = {};
  for (let [mid, m] of Object.entries(clip.meshes)) {
    if (!m.buf) {
      m.buf = new Float32Array(Uint8Array.from(atob(m.data), s => s.charCodeAt(0)).buffer);
      delete m.data;
    }
    let frame = clamp(local * clip.fps, 0, m.frames - 1),
      a = Math.floor(frame) * m.count * 3,
      b = Math.ceil(frame) * m.count * 3,
      q = frame % 1,
      P = [];
    for (let i = 0; i < m.count; i++) {
      let V = [0, 1, 2].map(
        j => (m.buf[a + 3 * i + j] * (1 - q) + m.buf[b + 3 * i + j] * q) * sc[j],
      );
      let x = cz * V[0] - sz * V[1],
        y = sz * V[0] + cz * V[1],
        z = sx * y + cx * V[2];
      let v = invCamera(
        pos[0] - cp[0] + cy * x + sy * z,
        pos[1] - cp[1] + cx * y - sx * V[2],
        pos[2] - cp[2] - sy * x + cy * z,
        rot,
      );
      P.push([(f * v[0]) / v[2], (f * v[1]) / v[2], v[2]]);
    }
    projected[mid] = P;
  }
  for (let part of cutin.pose.parts) {
    let P = part.ids.map(i => projected[part.mesh][i]),
      xy = P.flatMap(p => p.slice(0, 2)),
      tr = [],
      depth = 0;
    for (let j = 0; j < part.triangles.length; j += 3) {
      let tri = part.triangles.slice(j, j + 3);
      if (tri.some(i => P[i][2] < near || P[i][2] > far)) continue;
      tr.push(...tri);
      depth += P[tri[0]][2] + P[tri[1]][2] + P[tri[2]][2];
    }
    if (tr.length) out.push({ xy, tr, tex: part.tex, uv: part.uvs, depth: depth / tr.length });
  }
  return out.sort((a, b) => b.depth - a.depth);
}
let refURL = '',
  referenceOffset = 0,
  lastFilmTime = 0;
const video = $('reference');
function filmTools() {
  btn(refURL ? '更换参考录像…' : '载入参考录像对时…', () => $('refFile').click());
  if (refURL) {
    field('视频偏移 / 秒', referenceOffset, v => {
      referenceOffset = v;
      drawSoon();
    });
    btn('移除参考录像', () => {
      URL.revokeObjectURL(refURL);
      refURL = '';
      video.removeAttribute('src');
      video.load();
      inspect();
      drawSoon();
    });
  }
  btn('编辑宝具贴图', async () => {
    lastFilmTime = t;
    let k =
      Object.entries(I.textures).find(([k, v]) => k[0] === 'n' && /cutin/i.test(v.name))?.[0] ??
      Object.keys(I.textures).find(k => k[0] === 'n');
    if (!k) return;
    await changeMode('tex');
    $('filter').value = '宝具';
    list(k);
    await select(id);
  });
}
function syncRef() {
  let show = Boolean(refURL) && ['np', 'shot'].includes(mode);
  video.hidden = !show;
  $('refTag').hidden = !show;
  if (!show) {
    if (!video.paused) video.pause();
    return;
  }
  if (!Number.isFinite(video.duration)) return;
  let s = clamp(t + referenceOffset, 0, video.duration);
  if (Math.abs(video.currentTime - s) > (playing ? 0.14 : 0.016)) video.currentTime = s;
  if (playing && video.paused && s < video.duration) video.play().catch(() => {});
  else if (!playing && !video.paused) video.pause();
}
$('refFile').onchange = e => {
  let file = e.target.files[0];
  e.target.value = '';
  if (!file) return;
  if (refURL) URL.revokeObjectURL(refURL);
  refURL = URL.createObjectURL(file);
  video.src = refURL;
  video.muted = true;
  video.onloadedmetadata = () => {
    inspect();
    drawSoon();
  };
  video.onerror = () => error(Error('浏览器无法解码参考录像，请尝试 H.264 MP4 或 WebM'));
  video.load();
};
let autoFrame = true,
  skinCache = null,
  skinBase = null,
  skinDelta = null;
function vertexReason(mesh, v) {
  if (mesh.locked?.includes(v)) return '只读：此顶点属于原始非平面或投影不保真的部件。';
  if (
    Object.keys(D.skins).some(k =>
      pose?.parts.find(p => p.name === k && p.mesh === id)?.ids.includes(v),
    )
  )
    return '此顶点已沿用蒙皮替换，请在部件装配调整尺寸。';
  return '';
}
function skinDeltas(base) {
  if (skinCache === D.skins && skinBase === base) return skinDelta;
  let out = { ...base };
  for (let [k, e] of Object.entries(D.skins)) {
    let p = pose.parts.find(p => p.name === k);
    if (!p) continue;
    let row = (out[p.mesh] = { ...out[p.mesh] });
    p.ids.forEach((i, j) => {
      let [dy, dz] = p.spanYZ[j];
      row[i] = [0, dy * (e.high - 1), dz * (e.wide - 1)];
    });
  }
  skinCache = D.skins;
  skinBase = base;
  return (skinDelta = out);
}
function frameModel(parts) {
  if (cam && !autoFrame) return;
  let l = Infinity,
    r = -Infinity,
    b = Infinity,
    u = -Infinity;
  for (let p of parts) {
    for (let j = 0; j < p.xy.length; j += 2) {
      let x = p.xy[j],
        y = p.xy[j + 1];
      if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
      l = Math.min(l, x);
      r = Math.max(r, x);
      b = Math.min(b, y);
      u = Math.max(u, y);
    }
  }
  if (l === Infinity) {
    cam ??= { s: 1, x: W / 2, y: H / 2 };
    return;
  }
  if (
    !cam ||
    cam.x + cam.s * l < W * 0.035 ||
    cam.x + cam.s * r > W * 0.965 ||
    cam.y - cam.s * u < H * 0.045 ||
    cam.y - cam.s * b > H * 0.94
  )
    cam = fit([l, r], [b, u]);
}
function drawSoftware(parts, ctx = g, toScreen = map, images = img) {
  for (let p of parts) {
    let im = images[p.tex];
    if (!im) continue;
    let v = p.xy,
      uv = p.uv;
    for (let j = 0; j < p.tr.length; j += 3) {
      let pts = [],
        src = [];
      for (let a of p.tr.slice(j, j + 3)) {
        pts.push(toScreen(v[2 * a], v[2 * a + 1]));
        src.push([uv[2 * a] * im.width, uv[2 * a + 1] * im.height]);
      }
      let [[x, y], [x1, y1], [x2, y2]] = pts,
        [[u, v0], [u1, v1], [u2, v2]] = src;
      x1 -= x;
      x2 -= x;
      y1 -= y;
      y2 -= y;
      u1 -= u;
      u2 -= u;
      v1 -= v0;
      v2 -= v0;
      let det = u1 * v2 - u2 * v1;
      if (Math.abs(det) < 1e-8 || Math.abs(x1 * y2 - x2 * y1) < 0.03) continue;
      let A = (x1 * v2 - x2 * v1) / det,
        B = (y1 * v2 - y2 * v1) / det,
        C = (x2 * u1 - x1 * u2) / det,
        E = (y2 * u1 - y1 * u2) / det;
      ctx.save();
      ctx.globalAlpha = p.opacity ?? 1;
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.lineTo(x + x1, y + y1);
      ctx.lineTo(x + x2, y + y2);
      ctx.closePath();
      ctx.clip();
      ctx.transform(A, B, C, E, x - A * u - C * v0, y - B * u - E * v0);
      ctx.drawImage(im, 0, 0);
      ctx.restore();
    }
  }
}
function downloadPNG(cv, name) {
  let a = document.createElement('a');
  a.download = name;
  a.href = cv.toDataURL();
  a.click();
}
function template(p) {
  let im = img[p.tex],
    [x, y, w, h] = p.crop,
    cv = el('canvas');
  cv.width = w;
  cv.height = h;
  let ctx = cv.getContext('2d');
  ctx.beginPath();
  for (let j = 0; j < p.triangles.length; j += 3) {
    let pts = p.triangles.slice(j, j + 3).map(i => [p.newUV[2 * i] * w, p.newUV[2 * i + 1] * h]);
    if (
      (pts[1][0] - pts[0][0]) * (pts[2][1] - pts[0][1]) <
      (pts[1][1] - pts[0][1]) * (pts[2][0] - pts[0][0])
    )
      pts.reverse();
    ctx.moveTo(...pts[0]);
    ctx.lineTo(...pts[1]);
    ctx.lineTo(...pts[2]);
    ctx.closePath();
  }
  ctx.clip();
  ctx.drawImage(im, -x, -y);
  return cv;
}
let chosenSkin = '';
function skinTools(p) {
  let bone = p.influences[0];
  field('控制此片的骨骼', bone, v => (bone = v), {
    choices: p.influences.map(n => [n, boneLabel(n)]),
  });
  btn('编辑此骨的动作', async () => {
    let clip = clipName,
      at = t;
    await changeMode('bone');
    areaReset();
    let opts = Object.keys(C().channels).filter(n => n.startsWith(bone + '/')),
      tok = opts.find(n => n.endsWith('/rotate/value')) || opts[0];
    if (!tok) {
      set('status', `动作 ${clip} 没有这根骨的可写通道，请选择另一骨或动作。`);
      return;
    }
    list(tok);
    await select(tok, false);
    setClock(at);
    keyNo = nearestKey();
    inspect();
    drawSoon();
  });
  if (!p.inherit) {
    memo('该片无法可靠分离原 UV 或顶点，不提供继承蒙皮换图。');
    return;
  }
  let e = D.skins[p.name];
  btn('导出此片 PNG 模板', () =>
    downloadPNG(template(p), p.name.split('_').pop() + '-' + short(p.anchor) + '.png'),
  );
  btn(e ? '更换此片 PNG…' : '沿用原蒙皮换 PNG…', () => {
    chosenSkin = p.name;
    $('skinFile').click();
  });
  if (e) {
    for (let [k, n] of [
      ['wide', '横向倍率 / 绑定姿势'],
      ['high', '纵向倍率 / 绑定姿势'],
    ])
      field(n, e[k], v => {
        if (v < 0.05 || v > 8) throw Error('倍率范围 0.05–8');
        commit(['skins', id, k], v);
      });
    btn('还原原始蒙皮部件', () => {
      let d = { ...D.skins };
      delete d[id];
      commit(['skins'], d);
    });
  }
  memo(
    `原片 ${p.ids.length} 顶点、${p.influences.length} 根有效影响骨。照模板方向绘制透明 PNG，留原接缝；宽高倍率改实际网格，不是只拉贴图。`,
  );
}
$('skinFile').onchange = async e => {
  let k = chosenSkin,
    file = e.target.files[0];
  e.target.value = '';
  if (!file) return;
  try {
    let part = pose.parts.find(p => p.name === k);
    if (!part?.inherit || D.hidden[k] || part.ids.some(i => D.vertices[part.mesh]?.[i]))
      throw Error('先还原同一片的顶点或移除操作');
    if (file.type !== 'image/png' || file.size > 30e6) throw Error('请选择小于 30 MB 的透明 PNG');
    let im = await createImageBitmap(file);
    if (Math.max(im.width, im.height) > 4096) {
      im.close();
      throw Error('PNG 最长边不超过 4096 像素');
    }
    im.close();
    let png = await new Promise((ok, fail) => {
      let r = new FileReader();
      r.onerror = () => fail(Error('无法读取 PNG'));
      r.onload = () => ok(r.result.split(',')[1]);
      r.readAsDataURL(file);
    });
    if (k !== id || mode !== 'parts') return;
    commit(['skins', k], { wide: 1, high: 1, ...D.skins[k], png });
    list(k);
    inspect();
  } catch (err) {
    error(err);
  }
};
function cameraUse() {
  let c = I.cameras[id],
    u = I.cameraUsage[id.split(':')[0] + ':' + c.state];
  if (!u) return;
  let n = c.state,
    code = n.match(/UC_(EX|A|B|Q|S)\d/),
    family = { A: 'Arts', Q: 'Quick', B: 'Buster', EX: 'Extra', S: '技能' }[code?.[1]];
  memo(
    `镜头状态：${n}。${family ? '按命名归入 ' + family + ' 分组；以事件路径为准。' : ''}此行是位移常量，不是整段镜头。`,
  );
  for (let e of u.entries)
    memo(
      `入口事件 ${e.event} → ${e.entry}${e.senders.length ? '；Motion 直接发送：' + e.senders.join('、') : '；未确认上游发送状态'}`,
    );
  if (u.before.length) memo('直接前态：' + u.before.map(([s, e]) => s + ' / ' + e).join('；'));
  if (u.after.length) memo('离开：' + u.after.map(([e, s]) => e + ' → ' + s).join('；'));
}
function phaseAt(time) {
  let all = Object.entries(I.events)
    .map(([i, e]) => ({ ...e, f: { ...e.fields, ...D.events[i] } }))
    .filter(e => e.f.firetime <= time + 0.0001)
    .sort((a, b) => b.f.firetime - a.f.firetime);
  let active = all.find(
    e =>
      (e.f.animationName || e.f.AnimationName) &&
      time - e.f.firetime <= (e.f.stopTime - e.f.startTime) / (e.f.playbackSpeed || 1),
  );
  if (active)
    return `${active.target} · ${active.f.animationName || active.f.AnimationName}（${active.f.firetime.toFixed(2)} s 起）`;
  let e = all[0];
  return e ? `最近序列事件：${hex(e.class)} @ ${e.f.firetime.toFixed(2)} s` : '序列开始，尚无事件';
}
function sequenceUse() {
  memo('宝具专用：这些是同一台 BattleCamera 的连续属性，不是七个独立战斗状态。');
}
function sequenceAt(t) {
  let p = el('p', phaseAt(t));
  p.id = 'usageNow';
  p.className = 'memo';
  $('tools').append(p);
}
new ResizeObserver(drawSoon).observe($('scene'));
init().catch(error);
