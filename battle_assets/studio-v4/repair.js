import { pickSurface, surfaceAt, screenPoint, worldPoint } from './surface_points.js';

const $ = id => document.getElementById('repair' + id);
const canvas = (w,h) => Object.assign(document.createElement('canvas'), {width:w,height:h});
const png = cv => cv.toDataURL('image/png').split(',')[1];
const status = msg => { $('Status').textContent = msg; };
const canonical = (_, v) => v && typeof v === 'object' && !Array.isArray(v)
  ? Object.fromEntries(Object.keys(v).sort().map(k => [k,v[k]])) : v;
async function hash(value) {
  const bytes = ArrayBuffer.isView(value) ? value : new TextEncoder().encode(JSON.stringify(value,canonical));
  return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)), x => x.toString(16).padStart(2,'0')).join('');
}
async function decode(data) {
  const im = new Image();
  im.src = 'data:image/png;base64,'+data;
  await im.decode();
  return im;
}
function polygon(ctx, points) {
  ctx.beginPath();
  points.forEach(([x,y],i) => i ? ctx.lineTo(x,y) : ctx.moveTo(x,y));
  ctx.closePath();
}
function annotate(ctx, points, anchors) {
  polygon(ctx,points);
  ctx.fillStyle = 'rgba(35,150,255,.22)'; ctx.fill();
  ctx.strokeStyle = '#48b9ff'; ctx.stroke();
  for (const [i,[x,y]] of anchors.entries()) {
    ctx.fillStyle = '#ffd34f'; ctx.beginPath(); ctx.arc(x,y,3,0,2*Math.PI); ctx.fill();
    ctx.font = 'bold 15px sans-serif'; ctx.fillText(i ? 'B' : 'A',x+4,y-3);
  }
}
function framing(row, part) {
  const xs = row.xy.filter((_,i) => !(i%2)), ys = row.xy.filter((_,i) => i%2);
  const minX = Math.min(...xs), top = Math.max(...ys);
  const w = Math.max(1,Math.max(...xs)-minX), h = Math.max(1,top-Math.min(...ys));
  const s = Math.min(1984/Math.max(w,h), Math.max(1,part.crop[2]/w,part.crop[3]/h,360/Math.max(w,h)));
  return {width:Math.ceil(w*s)+64,height:Math.ceil(h*s)+64,camera:{x:32-minX*s,y:32+top*s,s}};
}
function region(points, anchors, width, height) {
  const xy = points.concat(anchors), xs = xy.map(p => p[0]), ys = xy.map(p => p[1]);
  const x = Math.max(0,Math.floor(Math.min(...xs))-32), y = Math.max(0,Math.floor(Math.min(...ys))-32);
  const w = Math.min(width,Math.ceil(Math.max(...xs))+33)-x, h = Math.min(height,Math.ceil(Math.max(...ys))+33)-y;
  if (w < 1 || h < 1) throw Error('选区在取景外，请重新圈缺口');
  return {crop:[x,y],size:[w,h],cropPolygon:points.map(([u,v]) => [u-x,v-y]),
    cropAnchors:anchors.map(([u,v]) => [u-x,v-y])};
}
function cut(input, task) {
  const out = canvas(...task.size);
  out.getContext('2d').drawImage(input,-task.crop[0],-task.crop[1]);
  return out;
}
function maskCanvas(task) {
  const cv = canvas(...task.size), ctx = cv.getContext('2d');
  ctx.fillStyle = 'black'; ctx.fillRect(0,0,cv.width,cv.height);
  polygon(ctx,task.cropPolygon); ctx.fillStyle = 'white'; ctx.fill();
  return cv;
}
function projection(row, camera, task) {
  const [x,y] = task.crop;
  return row.xy.map((p,i) => i%2 ? camera.y-camera.s*p-y : camera.x+camera.s*p-x);
}
function transferInput(draft, row, camera, task) {
  return {draft,target:row.name,xy:projection(row,camera,task),mask:png(maskCanvas(task))};
}
const proofNames = {texture:'目标贴图',geometry:'网格、UV 或挂点',pose:'采样姿势或取景',
  target:'目标局部画面',full:'局部合成或遮挡',under:'移开前件后的局部画面',access:'回填条件'};
const poseLabel = f => f.clip+' · '+Number(f.time.toFixed(4))+' 秒';

export function repairDialog({api,saveBlob,render,trialRender,fit,state,project,sample,geometry,apply}) {
  const view = $('Canvas'), dialog = $('Dialog');
  let frame, base, target, layers, camera, snapshot, digest, clip, time, savedPoses;
  let points = [], anchors = [], generation = 0, busy = false, revision = 0, timer, pending, report, overlay;
  let candidates = [], selected = -1, trials = [], mismatched = false, forceAlign = false, alternative;
  const current = () => candidates[selected];
  const check = () => {
    if (!dialog.open || state() !== snapshot) throw Error('草稿已变化，请重新打开补画参考');
  };
  const session = () => {
    const epoch = generation;
    return () => { check(); if (epoch !== generation) throw Error('任务已切换'); };
  };
  function controls() {
    for (const box of dialog.querySelectorAll('button,select,input')) box.disabled = busy && box !== $('Close');
    $('Pack').disabled = busy || mismatched || points.length < 3;
    $('Import').disabled = busy || mismatched || !report?.ok;
    $('Apply').disabled = busy || mismatched || !current()?.proposal?.pixels;
    $('Align').disabled = busy || !current() || anchors.length !== 2 || mismatched;
    $('Trial').disabled = busy || !candidates.some(c => c.proposal);
    $('Alternatives').disabled = busy || mismatched || points.length < 3;
    $('Register').disabled = busy || points.length < 3;
    $('Candidate').disabled = busy || !candidates.length;
    $('Fit').disabled = busy || current()?.sourceAnchors.length !== 2;
    $('SaveSession').disabled = busy || mismatched || points.length < 3;
    $('Resume').disabled = busy || !$('Sessions').value;
    $('Back').disabled = busy;
  }
  const guarded = action => async (...args) => {
    if (busy) return;
    busy = true; controls();
    const epoch = generation;
    try { await action(...args); }
    catch (e) {
      if (dialog.open && generation === epoch) {
        status(e.message);
        if ($('AlignDialog').open) $('AlignStatus').textContent = e.message;
      }
    }
    finally { if (epoch === generation) { busy = false; controls(); } }
  };
  function clearCandidates(keepFiles = false) {
    if (keepFiles) {
      for (const c of candidates) Object.assign(c,{result:null,proposal:null,art:null,sourceAnchors:[],autoAlign:false});
    } else {
      for (const c of candidates) c.bitmap.close();
      candidates = []; selected = -1;
      $('Candidate').replaceChildren(new Option('原图','-1'));
    }
    trials = [];
    $('TrialGrid').replaceChildren(); $('TrialArea').hidden = true;
    if ($('View').value === 'result') $('View').value = 'target';
  }
  function redraw() {
    if (!layers) return;
    const ctx = view.getContext('2d'), key = $('View').value;
    ctx.clearRect(0,0,view.width,view.height);
    ctx.drawImage(layers[key] || layers.target,0,0);
    if (key === 'result' && current()?.result) {
      const task = taskData();
      ctx.clearRect(...task.crop,...task.size);
      ctx.drawImage(current().result,...task.crop);
    } else {
      annotate(ctx,points,anchors);
      if (overlay) ctx.drawImage(overlay.image,...overlay.crop);
    }
  }
  function taskData() {
    check();
    if (points.length < 3) throw Error('请至少点三个缺口边界点');
    return {schema:'model-maker.repair/2', project:project(),draft:digest,target:target.name,
      front:$('Front').value,clip,time,frame:time*frame.rate,camera,polygon:points,anchors,
      ...region(points,anchors,view.width,view.height),intent:$('Intent').value};
  }
  function invalidate(keepFiles = false) {
    clearTimeout(timer);
    revision++; pending = report = overlay = alternative = null;
    $('UsePose').hidden = true; $('OtherPose').replaceChildren(); $('OtherPose').hidden = true;
    clearCandidates(keepFiles);
    $('CheckStatus').textContent = points.length < 3 ? '' : '正在检查选区…';
    $('Pack').textContent = '下载补画任务 ZIP';
    if (points.length >= 3) timer = setTimeout(() => inspect().catch(() => {}),250);
    controls(); redraw();
  }
  function inspect() {
    if (pending) return pending;
    const version = revision, active = session(), task = taskData();
    pending = (async () => {
      const reply = await api('repair-check',transferInput(snapshot,target,camera,task));
      const image = reply.overlay ? await decode(reply.overlay) : null;
      active();
      if (version !== revision) throw Error('选区已改变');
      report = reply; overlay = image ? {image,crop:task.crop} : null;
      $('CheckStatus').textContent = reply.ok
        ? '可回填 · 圈中 '+reply.selected+' 个画面像素，对应 '+reply.texels+' 个贴图像素。'
        : '仅作参考 · '+reply.message+'。可撤回边界点或检查其他姿势。';
      $('Pack').textContent = reply.ok ? '下载补画任务 ZIP' : '下载仅供参考的 ZIP';
      redraw(); controls();
      return reply;
    })().catch(e => {
      if (version === revision && dialog.open) { pending = null; $('CheckStatus').textContent = e.message; }
      throw e;
    });
    return pending;
  }
  function renderUnder() {
    const front = $('Front').value;
    render(layers.under, frame.rows.filter(r => r.name !== front), camera);
  }
  function setup() {
    const name = $('Target').value;
    target = frame.rows.find(r => r.name === name); base = frame.parts.find(r => r.name === name);
    if (!target || !base) throw Error('当前帧找不到目标部件');
    for (const o of $('Front').options) o.disabled = o.value === name;
    if ($('Front').value === name) $('Front').value = '';
    const f = framing(target,base);
    view.width = f.width; view.height = f.height; camera = f.camera;
    layers = {full:canvas(f.width,f.height), under:canvas(f.width,f.height), target:canvas(f.width,f.height)};
    render(layers.full,frame.rows,camera);
    render(layers.target,[{...target,opacity:1}],camera);
    renderUnder();
    points = []; anchors = []; mismatched = forceAlign = false; $('Register').hidden = true;
    invalidate();
    status(poseLabel({clip,time})+' · 依次点击缺口边界，可另标两个接点。');
  }
  async function init(name, at, part, front = '', exact = false) {
    const active = session(), sampled = await sample(name,at,snapshot,active);
    active();
    const choices = sampled.parts;
    if (exact && !choices.some(p => p.name === part)) throw Error('目标部件已移除或隐藏，请重新选片并圈定缺口');
    frame = sampled; clip = name; time = at;
    $('Filter').value=''; $('Expanded').checked=false;
    filterParts(); $('Front').value = front;
    if (choices.some(p => p.name === part)) $('Target').value = part;
    else {
      const visible = frame.rows.find(r => r.xy.some((v,i) => Math.abs(v-r.xy[i%2]) > 1));
      if (visible) $('Target').value = visible.name;
    }
    setup();
  }
  async function proofs(task, checkResult) {
    const deps = {texture:checkResult.texture || '',access:checkResult.ok};
    const values = {geometry:geometry(target,base),pose:[target.xy,target.anchor,frame.matrices[target.anchor],target.opacity ?? 1,camera]};
    for (const key of ['target','full','under']) {
      const crop = cut(layers[key],task);
      values[key] = crop.getContext('2d').getImageData(0,0,...task.size).data;
    }
    await Promise.all(Object.entries(values).map(async ([k,v]) => { deps[k] = await hash(v); }));
    return deps;
  }
  const registration = xy => xy.map(p => pickSurface(target,...worldPoint(camera,p)));
  const prompt = () => ['编辑《原图.png》的目标部件。以《标注.png》标蓝处为补画区，蒙版白色表示可编辑。',
    anchors.length === 2 ? '沿 A、B 两个接点处已有的轮廓和线宽接续。' : '',
    $('Intent').value.trim(),'保持画幅与取景，输出同尺寸的干净 PNG。'].filter(Boolean).join('\n');
  $('Pack').onclick = guarded(async () => {
    const active = session(), task = taskData(), checked = await inspect(), images = {};
    task.usage = checked.ok ? 'repair' : 'reference';
    task.check = {counts:checked.counts,texels:checked.texels,message:checked.message};
    task.dependencies = await proofs(task,checked);
    task.surface = {polygon:registration(points),anchors:registration(anchors)};
    for (const key of ['full','under','target']) images[key] = png(cut(layers[key],task));
    images.mask = png(maskCanvas(task));
    const guide = cut(layers.target,task); annotate(guide.getContext('2d'),task.cropPolygon,task.cropAnchors);
    images.guide = png(guide);
    const r = await fetch('repair-pack',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({task,images,prompt:prompt()})});
    if (!r.ok) throw Error((await r.json()).error);
    const blob = await r.blob(); active();
    saveBlob(blob,target.name+(checked.ok ? '-补画任务.zip' : '-仅作参考.zip'));
    status(checked.ok ? '已导出任务。下次可载入任务.json 并回导候选 PNG。' : '已导出参考图。任务记录了本次选区的回填限制。');
  });
  $('Copy').onclick = guarded(async () => { await navigator.clipboard.writeText(prompt()); status('绘图要求已复制'); });
  $('Target').onchange = () => setup();
  function filterParts() {
    if (!frame) return;
    for (const field of ['Target','Front'])
      partOptions(frame,$(field),$('Filter').value,$('Expanded').checked,field==='Front');
    for (const opt of $('Front').options) opt.disabled=opt.value===$('Target').value;
  }
  $('Filter').oninput=filterParts; $('Expanded').onchange=filterParts;
  $('Front').onchange = () => {
    // Registration and UV transfer use the isolated target. Only this reference layer depends on the front.
    renderUnder();
    if ($('View').value === 'under') redraw();
  };
  $('View').onchange = redraw;
  view.onclick = event => {
    if (!frame || busy || $('View').value === 'result') return;
    const r = view.getBoundingClientRect();
    const p = [Math.min(view.width-1,Math.floor((event.clientX-r.left)*view.width/r.width)),
      Math.min(view.height-1,Math.floor((event.clientY-r.top)*view.height/r.height))];
    if ($('Tool').value.startsWith('pick')) {
      const front=$('Tool').value==='pickFront', chosen=front?$('Front'):$('Target');
      const cv=canvas(1,1), matched=[];
      for (const r of [...frame.rows].reverse()) {
        if ((front && r.name===target.name) || r.opacity===0) continue;
        if (!pickSurface(r,...worldPoint(camera,p))) continue;
        render(cv,[r],{...camera,x:camera.x-p[0],y:camera.y-p[1]});
        if (cv.getContext('2d').getImageData(0,0,1,1).data[3]>15) matched.push(r.name);
      }
      if (!matched.length) {status('此处没有可选分片');return;}
      $('Filter').value=''; $('Expanded').checked=false; filterParts();
      chosen.value=matched[(matched.indexOf(chosen.value)+1)%matched.length];
      chosen.onchange(); redraw(); status('选中 '+chosen.selectedOptions[0].text); return;
    }
    if ($('Tool').value === 'anchors') { if (anchors.length === 2) anchors = []; anchors.push(p); }
    else points.push(p);
    invalidate($('Tool').value === 'anchors');
  };
  $('Undo').onclick = () => {
    const pins = $('Tool').value === 'anchors';
    (pins ? anchors : points).pop(); invalidate(pins);
  };
  $('Redraw').onclick = () => {
    points = []; anchors = []; $('Tool').value = 'polygon'; invalidate();
    status('请重新圈定补画边界，可再标 A、B 接点。');
  };
  $('Restore').onclick = () => $('Manifest').click();
  $('Manifest').onchange = guarded(async () => {
    const file = $('Manifest').files[0]; $('Manifest').value = '';
    if (!file) return;
    await restoreTask(JSON.parse(await file.text()));
  });
  async function restoreTask(task) {
    const active = session();
    active();
    if (task.project !== project()) throw Error('任务属于其他角色工程');
    if (!['model-maker.repair/1','model-maker.repair/2'].includes(task.schema) ||
        ![task.polygon,task.anchors].every(arr => Array.isArray(arr) && arr.every(p => Array.isArray(p) && p.length === 2 && p.every(Number.isFinite))) ||
        task.polygon.length < 3 || task.anchors.length > 2 || !task.camera || !(task.camera.s > 0) ||
        ![task.camera.x,task.camera.y,task.camera.s,task.time].every(Number.isFinite)) throw Error('任务版本、姿势或标点无效');
    await init(task.clip,task.time,task.target,task.front,true);
    mismatched = true;
    $('Register').hidden = false;
    const sameView = ['x','y','s'].every(k => camera[k] === task.camera[k]);
    const restorePoints = (list, refs) => list.map((p,i) => {
      if (sameView) return p;
      const material = surfaceAt(target,refs?.[i]), [x,y] = worldPoint(task.camera,p);
      return screenPoint(camera,material || {x,y});
    });
    points = restorePoints(task.polygon,task.surface?.polygon); anchors = restorePoints(task.anchors,task.surface?.anchors);
    $('Intent').value = task.intent || '';
    // A changed dependency requires deliberate registration even when PNG dimensions happen to match.
    const differences = [];
    if (!sameView) differences.push('取景');
    if (($('Front').value || '') !== task.front) differences.push('临时移开的前件');
    if (points.concat(anchors).some(([x,y]) => x<0 || y<0 || x>=view.width || y>=view.height)) {
      points = []; anchors = []; differences.push('标点已超出当前画幅');
    }
    invalidate();
    if (task.draft !== digest) {
      if (task.schema === 'model-maker.repair/2' && task.dependencies && points.length >= 3) {
        const now = await proofs(taskData(),await inspect());
        for (const [k,label] of Object.entries(proofNames)) if (task.dependencies[k] !== now[k]) differences.push(label);
      } else differences.push('旧任务缺少可核对的局部记录');
    }
    active();
    mismatched = differences.length > 0;
    $('Register').hidden = !mismatched;
    status(mismatched ? '需要重新对位 · '+differences.join('、')+'。请核对或重圈缺口，再确认当前标点。'
      : '已恢复导出时的姿势、取景和标点。'+(task.draft !== digest ? '其他草稿修改已保留，局部依赖一致。' : ''));
  }
  $('Register').onclick = guarded(async () => {
    await inspect();
    mismatched = false; forceAlign = true; $('Register').hidden = true;
    status('已按当前草稿重新登记。回导旧候选时须用 A、B 对齐，也可下载新任务。');
  });
  function distinctPoses(list) {
    return list.filter((f,i) => !list.slice(0,i).some(p => p.clip === f.clip && Math.abs(f.time-p.time)<1e-6));
  }
  $('Alternatives').onclick = guarded(async () => {
    const active = session(), refs = registration(points), pins = registration(anchors);
    const nearby = [.25,.5,.75,0,1].map(q => ({clip,time:Math.min(frame.duration,Math.round(frame.duration*q*frame.rate)/frame.rate)}));
    const options = distinctPoses([...savedPoses,...nearby]).filter(p => p.clip !== clip || Math.abs(p.time-time)>1e-6);
    const choices = [];
    for (const f of options) {
      const sampled = await sample(f.clip,f.time,snapshot,active);
      const row = sampled.rows.find(r => r.name === target.name);
      if (!row || row.opacity === 0) continue;
      const cam = framing(row,sampled.parts.find(p => p.name === row.name));
      const remap = items => items.map(p => surfaceAt(row,p)).map(p => p && screenPoint(cam.camera,p));
      const poly = remap(refs), marks = remap(pins);
      const item = {...f,poly:null,marks:[],texels:0};
      if (poly.every(Boolean)) {
        item.poly = poly; item.marks = marks.every(Boolean) ? marks : [];
        const task = region(poly,item.marks,cam.width,cam.height);
        const result = await api('repair-check',transferInput(snapshot,row,cam.camera,task));
        active(); item.texels = result.ok ? result.texels : 0;
      }
      choices.push(item);
    }
    active();
    alternative = choices.sort((a,b) => b.texels-a.texels);
    $('OtherPose').replaceChildren(...alternative.map((p,i) => new Option(poseLabel(p)+(p.texels ? ' · 可回填 '+p.texels+' 纹素' : ' · 需重圈缺口'),i)));
    $('OtherPose').hidden = $('UsePose').hidden = !choices.length;
    status(choices.some(f => f.texels) ? '已在其他姿势重新投影并检查缺口，可切换到已通过的姿势。' :
      '未找到可直接回填的替代姿势。可切换姿势重新圈定，或保留当前参考图。');
  });
  $('UsePose').onclick = guarded(async () => {
    const p = alternative[+$('OtherPose').value], name = target.name, front = $('Front').value;
    await init(p.clip,p.time,name,front,true);
    if (p.texels) { points = p.poly; anchors = p.marks; invalidate(); await inspect(); }
    status(poseLabel(p)+(p.texels ? ' · 已按网格对应关系投影边界，请核对接缝。' : ' · 请在此姿势重新圈缺口。'));
  });
  function redrawTrials() {
    const c = current();
    for (const f of trials) {
      f.caption.textContent = c ? c.name+(c.proposal ? '' : ' · 待对齐') : '原图';
      if (c && !c.proposal) { f.right.getContext('2d').clearRect(0,0,f.right.width,f.right.height); continue; }
      if (c?.proposal?.pixels) {
        const rows = f.rows.map(r => r.name === base.name ? {...r,tex:'repair:trial',uv:c.proposal.section==='skins' ? base.newUV : r.uv} : r);
        trialRender(f.right,rows,f.camera,c.art);
      } else render(f.right,f.rows,f.camera);
    }
  }
  function frameTrials() {
    const zoom = $('TrialZoom').value;
    for (const f of trials) {
      const near = zoom === 'patch' && f.local.length;
      if (near) {
        const xs = f.local.map(p => p.x), ys = f.local.map(p => p.y);
        const l = Math.min(...xs), r = Math.max(...xs), b = Math.min(...ys), t = Math.max(...ys);
        const margin = Math.max(7,.55*Math.max(r-l,t-b));
        f.camera = fit([{xy:[l-margin,b-margin,r+margin,t+margin]}],f.left.width,f.left.height);
      } else {
        const cam = fit(f.row ? [f.row] : f.rows,f.left.width,f.left.height);
        f.camera = {s:.76*cam.s,x:.76*cam.x+.12*f.left.width,y:.76*cam.y+.12*f.left.height};
      }
      const note = !f.row || f.row.opacity === 0 ? ' · 目标不可见' :
        zoom === 'patch' && !near ? ' · 局部无法重定位，显示整个部件' : '';
      f.title.textContent = poseLabel(f)+note;
      render(f.left,f.rows,f.camera);
    }
    redrawTrials();
  }
  $('TrialZoom').onchange = frameTrials;
  function choose(n) {
    selected = n; $('Candidate').value = String(n);
    const c = current();
    $('View').value = c?.result ? 'result' : 'target';
    status(c ? c.name+' · '+(c.proposal ? c.proposal.pixels+' 个贴图像素有变化' : '待标 A、B 对齐') : '原图');
    redraw(); redrawTrials(); controls();
  }
  function showRaw() {
    const c = current(), cv = $('Raw'), ctx = cv.getContext('2d');
    ctx.clearRect(0,0,cv.width,cv.height); ctx.drawImage(c.bitmap,0,0,cv.width,cv.height);
    annotate(ctx,[],c.sourceAnchors.map(([x,y]) => [x*cv.width/c.bitmap.width,y*cv.height/c.bitmap.height]));
    controls();
  }
  function openAlignment() {
    if (anchors.length !== 2) throw Error('请在原图标出 A、B 接点，再载入需要对齐的候选图');
    const c = current(), task = taskData(), guide = $('Guide'), raw = $('Raw');
    [guide.width,guide.height] = task.size;
    const ctx = guide.getContext('2d'); ctx.drawImage(layers.target,-task.crop[0],-task.crop[1]);
    annotate(ctx,task.cropPolygon,task.cropAnchors);
    const scale = Math.min(1,1200/Math.max(c.bitmap.width,c.bitmap.height));
    raw.width = Math.max(1,Math.round(c.bitmap.width*scale)); raw.height = Math.max(1,Math.round(c.bitmap.height*scale));
    $('AlignTitle').textContent = '对齐接点 · '+c.name;
    $('AlignStatus').textContent = '';
    showRaw(); $('AlignDialog').showModal();
  }
  $('Raw').onclick = event => {
    if (busy) return;
    const c = current(), rect = $('Raw').getBoundingClientRect();
    if (c.sourceAnchors.length === 2) c.sourceAnchors = [];
    c.proposal = c.result = c.art = null;
    c.sourceAnchors.push([(event.clientX-rect.left)*c.bitmap.width/rect.width,(event.clientY-rect.top)*c.bitmap.height/rect.height]);
    showRaw(); redrawTrials(); redraw();
  };
  $('Back').onclick = () => $('AlignDialog').close();
  $('Align').onclick = guarded(openAlignment);
  async function preview(c, after, task) {
    const active = session(), [w,h] = task.size;
    const before = cut(layers.target,task), input = transferInput(snapshot,target,camera,task);
    const reply = await api('repair-transfer',{...input,before:png(before),after:png(after)});
    const art = reply.pixels ? await decode(reply.value.png) : null;
    active();
    const mask = maskCanvas(task).getContext('2d').getImageData(0,0,w,h).data;
    const ctx = before.getContext('2d'), pixels = ctx.getImageData(0,0,w,h);
    const incoming = after.getContext('2d').getImageData(0,0,w,h).data;
    for (let i=0;i<incoming.length;i+=4) if (mask[i]>127) pixels.data.set(incoming.subarray(i,i+4),i);
    ctx.putImageData(pixels,0,0);
    Object.assign(c,{result:before,proposal:reply,art});
    choose(candidates.indexOf(c));
  }
  async function fitCandidate(c, task) {
    const [[u,v],[u2,v2]] = c.sourceAnchors, [[x,y],[x2,y2]] = task.cropAnchors;
    const dx = u2-u, dy = v2-v, norm = dx*dx+dy*dy;
    if (norm < 1 || Math.hypot(x2-x,y2-y)<1) throw Error('两个接点须分开');
    const a = ((x2-x)*dx+(y2-y)*dy)/norm, b = ((y2-y)*dx-(x2-x)*dy)/norm;
    const after = canvas(...task.size), ctx = after.getContext('2d');
    ctx.setTransform(a,b,-b,a,x-a*u+b*v,y-b*u-a*v);
    const inverse = ctx.getTransform().inverse();
    for (const [px,py] of task.cropPolygon) {
      const src = inverse.transformPoint(new DOMPoint(px,py));
      if (src.x<0 || src.y<0 || src.x>c.bitmap.width || src.y>c.bitmap.height) throw Error('对齐后的候选图未覆盖整个缺口，请重新标点');
    }
    ctx.drawImage(c.bitmap,0,0); await preview(c,after,task);
  }
  $('Fit').onclick = guarded(async () => {
    await fitCandidate(current(),taskData()); $('AlignDialog').close();
    const next = candidates.findIndex(other => other.autoAlign && !other.proposal);
    if (next >= 0) { candidates[next].autoAlign = false; choose(next); openAlignment(); }
  });
  $('Import').onclick = () => $('File').click();
  $('File').onchange = guarded(async () => {
    const files = [...$('File').files]; $('File').value = '';
    if (!files.length) return;
    const active = session(), task = taskData(), checked = await inspect();
    if (mismatched || !checked.ok) throw Error('请先核对任务并选择可回填区域');
    const waiting = [], errors = [];
    for (const file of files) {
      let bitmap, c;
      try {
        const header = new Uint8Array(await file.slice(0,8).arrayBuffer());
        if (String(header) !== '137,80,78,71,13,10,26,10') throw Error('请选择 PNG');
        bitmap = await createImageBitmap(file); active();
        c = {name:file.name,file,bitmap,sourceAnchors:[]};
        const n = candidates.push(c)-1;
        $('Candidate').add(new Option((n+1)+' · '+c.name,String(n))); choose(n);
        if (forceAlign || bitmap.width !== task.size[0] || bitmap.height !== task.size[1]) { waiting.push(n); continue; }
        const after = canvas(...task.size);
        after.getContext('2d').drawImage(bitmap,0,0);
        await preview(c,after,task);
      } catch (e) {
        if (!c) bitmap?.close();
        active(); errors.push(file.name+' · '+e.message);
      }
    }
    if (waiting.length && anchors.length === 2) {
      for (const n of waiting.slice(1)) candidates[n].autoAlign = true;
      choose(waiting[0]); openAlignment();
    } else if (waiting.length) status('候选尺寸或取景有变化。请先在原图标出 A、B，再对齐。');
    if (errors.length) status(errors.join('。'));
  });
  $('Candidate').onchange = () => choose(+$('Candidate').value);
  async function showTrials(poses) {
    const active = session(), grid = $('TrialGrid');
    grid.replaceChildren(); trials = [];
    const surface = registration(points), sourceCamera = camera;
    for (const f of poses) {
      const sampled = f.clip===clip && f.time===time ? frame : await sample(f.clip,f.time,snapshot,active);
      active();
      const row = sampled.rows.find(r => r.name === base.name), left = canvas(420,250), right = canvas(420,250);
      const local = sampled === frame
        ? points.map(p => { const [x,y] = worldPoint(sourceCamera,p); return {x,y}; })
        : surface.map(p => surfaceAt(row,p));
      const section = document.createElement('section'), title = document.createElement('h3'), pair = document.createElement('div');
      pair.className = 'poseComparePair'; section.append(title,pair);
      let caption;
      for (const cv of [left,right]) {
        const figure = document.createElement('figure'); caption = document.createElement('figcaption');
        caption.textContent = '原图'; figure.append(caption,cv); pair.append(figure);
      }
      trials.push({...f,rows:sampled.rows,row,local:local.every(Boolean) ? local : [],left,right,title,caption});
      grid.append(section);
    }
    frameTrials(); $('TrialArea').hidden = false;
    status('已试装 '+poses.length+' 个姿势。切换候选可在相同取景中逐一比较。');
  }
  $('Trial').onclick = guarded(() => showTrials(distinctPoses([{clip,time},...savedPoses])));
  function sessionOptions({items}) {
    $('Sessions').replaceChildren(...items.map(item => new Option(item.name,item.id)));
    controls();
  }
  const encodeFile = file => new Promise((resolve,reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(',')[1]);
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
  $('SaveSession').onclick = guarded(async () => {
    const active = session(), task = taskData(), checked = await inspect();
    task.dependencies = await proofs(task,checked);
    task.surface = {polygon:registration(points),anchors:registration(anchors)};
    const records = [];
    for (const c of candidates) records.push({name:c.name,png:await encodeFile(c.file),sourceAnchors:c.sourceAnchors,
      aligned:!!c.proposal,after:c.proposal?.pixels ? png(c.result) : null});
    active();
    const name = $('TaskName').value.trim() || target.name+' · '+poseLabel({clip,time});
    const {draft,...projected}=transferInput(snapshot,target,camera,task);
    const result = await api('repair-session',{name,draft,projection:{...projected,before:png(cut(layers.target,task))},
      record:{task,candidates:records,selected,
      poses:trials.map(({clip,time}) => ({clip,time})),zoom:$('TrialZoom').value,forceAlign}});
    active(); sessionOptions(result); status('已保存补画进度 · '+name);
  });
  $('Resume').onclick = guarded(async () => {
    const active = session(), record = await api('repair-session',{id:$('Sessions').value});
    active(); await restoreTask(record.task);
    const reason = $('Status').textContent;
    forceAlign = mismatched || !!record.forceAlign;
    const checked = !mismatched && await inspect();
    for (const item of record.candidates) {
      const bytes = Uint8Array.from(atob(item.png), c => c.charCodeAt(0));
      const file = new File([bytes],item.name,{type:'image/png'}), bitmap = await createImageBitmap(file);
      try { active(); } catch (e) { bitmap.close(); throw e; }
      const c = {name:item.name,file,bitmap,sourceAnchors:item.sourceAnchors}, i = candidates.push(c)-1;
      $('Candidate').add(new Option((i+1)+' · '+c.name,String(i)));
      if (!checked?.ok || !item.aligned) continue;
      if (c.sourceAnchors.length===2) await fitCandidate(c,taskData());
      else if (!forceAlign && bitmap.width===record.task.size[0] && bitmap.height===record.task.size[1]) {
        const cv = canvas(bitmap.width,bitmap.height); cv.getContext('2d').drawImage(bitmap,0,0);
        await preview(c,cv,taskData());
      }
    }
    choose(record.selected); $('TrialZoom').value = record.zoom;
    if (!mismatched && record.poses.length && candidates.some(c => c.proposal)) await showTrials(record.poses);
    status(mismatched ? reason : '已恢复 '+candidates.length+' 张候选和各自的 A、B 接点。');
  });
  $('Apply').onclick = () => {
    const proposal = current()?.proposal;
    if (proposal?.pixels && !mismatched && state() === snapshot) { apply(base.name,proposal); dialog.close(); }
  };
  $('Close').onclick = () => dialog.close();
  dialog.onclose = () => {
    generation++; revision++; busy = false; clearTimeout(timer); clearCandidates();
    frame = layers = snapshot = report = pending = overlay = alternative = null;
  };
  return {async open(name,at,part) {
    if (busy) return;
    generation++; snapshot = state(); frame = layers = null; points = []; anchors = [];
    $('View').value = 'under'; $('Tool').value = 'polygon'; $('Intent').value = ''; $('TrialZoom').value = 'patch';
    dialog.showModal(); status('正在读取当前姿势…');
    await guarded(async () => {
      const active = session();
      const [signature,poses,tasks] = await Promise.all([hash(snapshot),api('pose-bookmarks').catch(e => e),api('repair-session',{})]);
      active(); digest = signature; savedPoses = Array.isArray(poses) ? poses : [];
      sessionOptions(tasks); $('TaskName').value = '';
      await init(name,at,part);
      if (poses instanceof Error) status($('Status').textContent+' 姿势收藏读取失败。'+poses.message);
    })();
  }};
}

import {partOptions} from './frame_parts.js';
