// Data that a texture-only session never needs. A complete pose is published atomically:
// editing or sampling a partial model would change occlusion, picking and frame bounds.
export async function loadRig(api, project, progress) {
  const {count, pageSize, project: source, ...rig} = await api('skeleton');
  if (source !== project) throw Error('工程已切换，请重新打开页面');
  const parts = new Array(count);
  let next = 0, loaded = 0;
  async function worker() {
    while (next * pageSize < count) {
      const page = next++, start = page * pageSize;
      const data = await api('pose-page?id=' + page);
      if (data.project !== project || data.offset !== start || data.parts.length !== Math.min(pageSize, count-start))
        throw Error('分片数据与工程不符，请重新打开页面');
      data.parts.forEach((p, i) => parts[start+i] = p);
      loaded += data.parts.length;
      progress(loaded, count);
    }
  }
  await Promise.all([worker(), worker(), worker()]);
  return {...rig, parts};
}

export async function loadMesh(id) {
  const response = await fetch('mesh-data?id=' + encodeURIComponent(id));
  if (!response.ok) throw Error((await response.json()).error || '无法读取网格');
  const data = await response.arrayBuffer(), size = new DataView(data).getUint32(0, true);
  const meta = JSON.parse(new TextDecoder().decode(new Uint8Array(data, 4, size)));
  let offset = 4 + size;
  function rows(type, count, width) {
    const flat = new type(data, offset, count * width);
    offset += flat.byteLength;
    // Editable XYZ values use normal arrays so draft JSON remains unchanged.
    return Array.from({length:count}, (_, i) => Array.from(flat.subarray(i*width, (i+1)*width)));
  }
  return {...meta, positions:rows(Float64Array, meta.positions, 3), uv:rows(Float64Array, meta.uv, 2),
    triangles:rows(Uint32Array, meta.triangles, 3), locked:new Uint32Array(data, offset, meta.locked)};
}

const $ = id => document.getElementById(id);
export function showInventory(info) {
  const {parts:p, channels:c, cameras, renderers, ...stats} = info.capabilities;
  const summary = $('capabilityOpen'), panel = $('capabilityBody');
  const fixed = renderers.filter(r => r.kind === 'MeshRenderer').length;
  const multi = renderers.filter(r => r.slots > 1).length;
  summary.textContent = `能力报告 · ${p.editable} / ${p.total} 片可编辑`;
  summary.title = `可沿用蒙皮换图 ${p.skin} 片，锁定 ${p.locked} 片，重复 UV ${p.repeat} 片`;
  summary.onclick = () => $('capabilityDialog').showModal();
  summary.disabled = false;
  $('capabilityTitle').textContent = `${info.id} · 工程能力报告`;
  const line = (tag, text) => {
    const node = document.createElement(tag);
    node.textContent = text;
    panel.append(node);
  };
  const reasons = entries => Object.entries(entries).map(([label,n]) => `${label} ${n}`).join(' · ');
  line('h3', `原始分片 ${p.total} · 可编辑 ${p.editable} · 可沿用蒙皮换图 ${p.skin}`);
  line('p', `锁定 ${p.locked} 片。${reasons(p.reasons)}`);
  line('p', '可编辑表示原件未锁定。换图还要求顶点独立、UV 可还原，草稿冲突由导出预检查验。');
  if (p.repeat || p.adjusted) line('aside', `重复 UV ${p.repeat} 片（非零平铺偏移），预览校正或越界 ${p.adjusted} 片。两类可重叠，校正或越界片不支持继承换图。`);
  line('h3', `骨骼 ${stats.bones} · 动作 ${stats.clips} · 可写通道 ${c.keys + c.whole}`);
  line('p', `可逐键 ${c.keys} · 仅整轨偏移 ${c.whole} · 仅预览 ${c.preview} · 只读 ${c.locked}`);
  if (c.locked) line('p', `只读主因分布（保护骨骼 ${stats.protectedBones} 根）\n${reasons(stats.channelReasons)}`);
  line('h3', `网格 ${stats.meshes} · 材质 ${stats.materials} · Renderer ${renderers.length}`);
  line('p', `蒙皮 ${renderers.length-fixed} · 静态 ${fixed} · 多材质槽 ${multi}。二维预览的深度和遮挡为近似结果。`);
  const mapped = renderers.filter(r => r.parts > 0).length;
  if (mapped !== renderers.length) line('p', `其中 ${mapped} 个渲染器有对应的预览分片。部件列表只显示已映射的分片。`);
  if (fixed) line('aside', '检测到静态 MeshRenderer。可在「渲染器与材质槽」设置初始显隐和私有贴图。未映射对象不显示在二维舞台。');
  if (stats.materials > 1 || multi) line('aside', '包含多个材质或材质槽。按槽换图会复制材质和贴图。局部换图还会检查面归属并创建私有网格。');
  line('h3', '镜头');
  line('p', cameras.loaded ? `普通机位可写 XYZ 常量 ${cameras.positions} 组 · 宝具镜头含可写键的曲线 ${cameras.curves} 条` : '未加载镜头或宝具工程，暂不统计镜头。');
}

// Keep the native select for small projects and other tabs. With a large rig it
// mirrors only the selection, so existing title, preflight and edit paths agree.
export function partWindow(onSelect) {
  const box = $('partWindow'), content = box.firstElementChild, select = $('assets');
  const height = 30;
  let rows = [], current = -1;
  function draw() {
    if (box.hidden) return;
    const start = Math.max(0, Math.floor(box.scrollTop / height) - 4);
    const end = Math.min(rows.length, Math.ceil((box.scrollTop + box.clientHeight) / height) + 4);
    const nodes = [];
    box.removeAttribute('aria-activedescendant');
    for (let i=start; i<end; i++) {
      const [value, label] = rows[i], row = document.createElement('div');
      row.id = 'partRow' + i;
      row.dataset.value = value;
      row.setAttribute('role','option');
      row.setAttribute('aria-selected', String(i === current));
      row.setAttribute('aria-posinset', i+1);
      row.setAttribute('aria-setsize', rows.length);
      if (i === current) box.setAttribute('aria-activedescendant', row.id);
      row.style.top = i * height + 'px';
      row.style.height = height + 'px';
      row.title = label + ' · ' + value;
      const code = value.split('_').at(-1);
      row.textContent = label.endsWith(' · ' + code) ? code + ' · ' + label.slice(0,-code.length-3) : label;
      row.onclick = () => choose(i);
      nodes.push(row);
    }
    content.replaceChildren(...nodes);
  }
  function reveal() {
    select.replaceChildren(...(current < 0 ? [] : [new Option(rows[current][1], rows[current][0], true, true)]));
    if (current < 0 || current * height < box.scrollTop) box.scrollTop = Math.max(0, current * height);
    else if ((current+1) * height > box.scrollTop + box.clientHeight)
      box.scrollTop = (current+1) * height - box.clientHeight;
    draw();
  }
  function choose(index) {
    if (!rows.length) return;
    current = Math.max(0, Math.min(index, rows.length - 1));
    reveal();
    onSelect(rows[current][0]);
  }
  box.onscroll = draw;
  new ResizeObserver(draw).observe(box);
  box.onkeydown = event => {
    const step = Math.max(1, Math.floor(box.clientHeight / height));
    const targets = {Home:0, End:rows.length-1, ArrowDown:current+1, ArrowUp:current-1,
      PageUp:current-step, PageDown:current+step};
    if (!Object.hasOwn(targets, event.key)) return;
    event.preventDefault();
    event.stopPropagation();
    choose(targets[event.key]);
  };
  return (items, id, virtual, bone) => {
    box.hidden = !virtual;
    select.hidden = virtual || bone;
    rows = virtual ? items : [];
    if (!virtual) {
      select.replaceChildren(...items.map(([key, label]) => new Option(label, key)));
      select.value = id;
      return;
    }
    current = rows.findIndex(([key]) => key === id);
    content.style.height = rows.length * height + 'px';
    reveal();
  };
}
