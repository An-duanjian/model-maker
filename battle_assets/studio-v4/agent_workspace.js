import {frameGeometry} from './frame_parts.js';

// Keep the collaboration clock and selection independent of the editor. Both read the same draft.
export function observationDesk(host) {
  const control = name => document.getElementById('agent' + name);
  const canvas = control('Canvas');
  let version = 0, listedDraft, lastEditorSelection = '';
  let probe = null, packet = null, pending = Promise.resolve();

  function selectionKey(view) {
    return JSON.stringify([view.clip, view.time, view.part, view.bone]);
  }
  let searchVersion = 0, page = 0;
  async function filterChoices(part = control('Part').value, bone = control('Bone').value, offset = 0) {
    if (!listedDraft) return;
    const pose = host.pose(), query = control('Query').value.trim().toLowerCase();
    const matches = (id, label, keep) => id === keep || (label + ' ' + id).toLowerCase().includes(query);
    const parts = [new Option('全身', '')];
    for (const [id, item] of Object.entries({...listedDraft.props, ...listedDraft.marks})) {
      const label = item.label || id;
      if (matches(id, label, part)) parts.push(new Option(label, id));
    }
    const request = ++searchVersion;
    let rows = pose.parts;
    const large = rows.length > 512;
    control('Pages').hidden = !large;
    if (large) {
      const result = await host.api(`part-search?id=${offset}&q=${encodeURIComponent(query)}`);
      if (request !== searchVersion) return;
      if (result.project !== host.project()) throw Error('工程已切换，请重新加载');
      page = offset;
      control('Page').textContent = `原件 ${page+1} / ${Math.max(1,Math.ceil(result.total/128))} 页`;
      control('Prev').disabled = !page;
      control('Next').disabled = (page+1)*128 >= result.total;
      rows = result.indices.map(i => pose.parts[i]);
      const selected = part && pose.parts.find(p => p.name === part);
      if (selected && !rows.includes(selected)) rows.unshift(selected);
    }
    for (const item of rows) {
      const label = [item.group, item.name.split('_').at(-1), item.anchor && host.boneLabel(item.anchor)].filter(Boolean).join(' · ');
      if (large || matches(item.name, label + ' ' + item.anchor, part)) parts.push(new Option(label, item.name));
    }
    const bones = [new Option('全部骨骼', '')];
    for (const item of pose.bones) {
      const label = host.boneLabel(item.name);
      if (matches(item.name, label, bone)) bones.push(new Option(label, item.name));
    }
    control('Part').replaceChildren(...parts);
    control('Bone').replaceChildren(...bones);
    control('Part').value = part;
    control('Bone').value = bone;
  }
  async function setSelection(view, draft) {
    if (draft !== listedDraft) {
      control('Clip').replaceChildren(...host.clips().map(name => new Option(name, name)));
      listedDraft = draft;
    }
    control('Query').value = '';
    await filterChoices(view.part || '', view.bone || '');
    control('Clip').value = view.clip;
    control('Focus').checked = !!view.part && view.scope === 'selection';
  }
  async function render(selection = null) {
    const run = ++version, draft = host.state();
    const name = selection?.clip || control('Clip').value;
    const current = () => run === version && draft === host.state() && host.open();
    const check = () => { if (!current()) throw Error('观察取景已变化'); };
    packet = null;
    host.update();
    try {
      const clip = await host.prepare(name, draft, check);
      check();
      if (selection) { await setSelection(selection, draft); check(); }
      const frame = control('Frame'), max = Math.ceil(clip.duration * clip.sampleRate - 1e-5);
      frame.max = max;
      let time = selection?.time;
      if (time == null) {
        if (!Number.isFinite(frame.valueAsNumber) || frame.valueAsNumber < 0 || frame.valueAsNumber > max)
          throw Error('请输入 0 至 ' + max + ' 之间的帧号。');
        time = Math.min(frame.valueAsNumber / clip.sampleRate, clip.duration);
      } else frame.value = Number((time * clip.sampleRate).toFixed(4));
      const part = control('Part').value, bone = control('Bone').value, focus = control('Focus');
      focus.disabled = !part;
      if (!part) focus.checked = false;
      const view = {clip:name, time};
      if (part) view.part = part;
      if (bone) view.bone = bone;
      if (focus.checked) view.scope = 'selection';

      let note = '';
      if (probe) {
        const image = new Image();
        image.src = 'data:image/png;base64,' + probe.frame;
        await image.decode();
        check();
        canvas.width = image.width;
        canvas.height = image.height;
        canvas.getContext('2d').drawImage(image, 0, 0);
        packet = probe;
        note = ' · 顶点 ' + probe.vertexProbe.vertex;
      } else {
        const {rows, matrices} = await host.sample(view, draft, check);
        check();
        const geometry = {};
        for (const row of rows) {
          const prop = draft.props[row.name];
          geometry[row.name] = frameGeometry(row, prop && matrices[host.pose()._idx[prop.bone]]);
        }
        const expanded = rows.filter(row => geometry[row.name].state === 'expanded');
        const target = focus.checked && expanded.find(row => row.name === part);
        if (focus.checked && !target) note = ' · 所选部件在本帧收起，显示全身';
        canvas.width = canvas.height = 600;
        view.camera = host.fit(target ? [target] : expanded, canvas.width, canvas.height);
        host.render(canvas, rows, view.camera);
        packet = {view, geometry, frame:canvas.toDataURL('image/png').split(',')[1]};
      }
      control('Caption').textContent = name + ' · F' + frame.value + note;
    } catch (error) {
      if (!current()) return;
      canvas.getContext('2d').clearRect(0, 0, canvas.width, canvas.height);
      control('Caption').textContent = error.message;
    }
    if (current()) host.update();
  }
  function queue(selection) {
    pending = render(selection);
    return pending;
  }
  function setProbe(value) {
    probe = value;
    control('ProbeInfo').hidden = !value;
    if (!value) return;
    const {vertex, scan} = value.vertexProbe;
    const worst = scan?.worst;
    control('ProbeInfo').textContent = '顶点 ' + vertex + ' · ' + value.view.part.split('_').at(-1) +
      (worst ? ' · 最大偏移 F' + worst.frame + ' / ' + worst.distance.toFixed(3) + ' 模型像素' : '');
  }
  function inherit(value = null) {
    const editor = host.context();
    lastEditorSelection = selectionKey(editor);
    setProbe(value);
    return queue(value?.view || editor);
  }
  const search = offset => filterChoices(undefined, undefined, offset).catch(e => {
    control('Status').textContent = '部件搜索失败，' + e.message;
  });
  control('Query').oninput = () => search(0);
  control('Prev').onclick = () => search(page-1);
  control('Next').onclick = () => search(page+1);
  for (const key of ['Clip', 'Part', 'Bone', 'Focus']) {
    control(key).onchange = () => {
      if (key === 'Part' || key === 'Bone') searchVersion++;
      if (key === 'Clip') control('Frame').value = 0;
      setProbe(null);
      queue();
    };
  }
  control('Frame').oninput = () => { setProbe(null); queue(); };
  control('Sync').onclick = () => inherit();
  return {
    enter(value) {
      if (value || listedDraft !== host.state() || lastEditorSelection !== selectionKey(host.context()))
        return inherit(value);
      if (!packet) return queue(probe?.view);
    },
    leave() { version++; },
    get ready() { return !!packet; },
    get pinned() { return !!probe; },
    async packet() {
      await pending;
      if (!packet) throw Error('请先选定可用的观察取景。');
      return packet;
    },
    sync: () => inherit(),
  };
}

