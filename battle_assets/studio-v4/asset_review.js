const $ = id => document.getElementById(id);
const dataURL = png => 'data:image/png;base64,' + png;
const text = (id,value) => $(id).textContent=value;
const options = (select,items) => select.replaceChildren(...items.map(([key,label])=>new Option(label,key)));

export function assetReview(info,api,draft,commit,currentClip) {
  const dialog=$('assetDialog'), renderer=$('assetRenderer'), slot=$('assetSlot');
  const assets=info.rendererAssets;
  let part, patch, revision=0;
  function open(section) {
    $('assetEdit').hidden=section!=='edit';
    $('trackView').hidden=section!=='tracks';
    text('assetTitle',section==='edit'?'渲染器与材质槽':'未支持动画轨 · 只读');
    if (!dialog.open) dialog.showModal();
  }
  function edit(p) {
    part=p;
    open('edit');
    options(renderer,Object.entries(assets).map(([rid,r])=>[rid,`${r.kind==='MeshRenderer'?'静态':'蒙皮'} · ${r.name} · ${rid}`]));
    if (p) renderer.value=p.renderer;
    renderer.onchange();
  }
  renderer.onchange=()=>{
    const r=assets[renderer.value];
    if (!r) { text('assetDetail','没有可用渲染器'); $('assetApply').disabled=true; return; }
    options(slot,Object.entries(r.slots).map(([key,s])=>[key,`槽 ${key} · ${s.name || s.material} · ${s.faces ?? '未知'} 面`]));
    if (part?.renderer===renderer.value && part.slot in r.slots) slot.value=part.slot;
    refresh();
  };
  slot.onchange=()=>refresh();
  $('assetScope').onchange=()=>refresh(true);
  async function refresh(keep=false) {
    const seq=++revision, rid=renderer.value, i=slot.value, r=assets[rid], s=r.slots[i];
    const cur=draft().renderers?.[rid] || {}, canPatch=part?.renderer===rid && part.slot===i && r.kind==='SkinnedMeshRenderer';
    const scope=$('assetScope');
    if(!keep) scope.value=canPatch?'parts':'slots';
    scope.options[0].disabled=!canPatch;
    const local=scope.value==='parts', old=cur[scope.value]?.[local?part.name:i];
    $('assetEnabled').checked=cur.enabled ?? r.enabled;
    $('assetDetail').title=r.paths.join('\n');
    text('assetDetail',`${r.paths.map(p=>p.split('/').pop()).join('、') || '无加载路径'} · 网格 ${r.mesh || '未关联'} · 原始${r.enabled?'显示':'隐藏'}${r.kind==='MeshRenderer'?' · 静态对象请以离线回读为准':''}`);
    text('assetInfo',s?.reason || '读取纹理信息…');
    $('assetFile').value=''; $('assetFile').disabled=true;
    $('assetReset').disabled=!old; $('assetDownload').hidden=true;
    $('assetPreview').hidden=true; $('assetApply').disabled=false;
    text('assetNote',old?'此项已有换图，可重新选择或恢复。':'');
    patch=null;
    if(!s) {text('assetInfo','无材质槽，仅可调整渲染器初始显隐。');return;}
    if(s.reason) return;
    try {
      const t=local ? await api('uv-template?id='+encodeURIComponent(part.name)) : null;
      if(seq!==revision) return;
      patch=t;
      const size=t?.size || s.size;
      text('assetInfo',local ? `平铺坐标 (${t.tile.join(', ')}) · ${t.cross?'跨边界拼接':'单块裁切'} · ${size.join(' × ')} px\n只分离当前片的三角面，保留原生 UV、顶点和权重。`
        : `仅替换当前槽的主贴图 · ${size?size.join(' × ')+' px':'空槽，最长边 4096 px'}\n同一槽内的全部三角面都会使用新贴图。`);
      $('assetFile').disabled=false;
      const src=old || t?.png;
      if(src || info.textures[s.texture]) {
        const url=src?dataURL(src):'image?id='+encodeURIComponent(s.texture);
        $('assetDownload').hidden=false;
        $('assetDownload').href=url;
        $('assetDownload').download=(local?part.name:`renderer_${rid}_${i}`)+'.png';
        await preview(url,seq);
      }
    } catch(e) { if(seq===revision) text('assetInfo',e.message); }
  }
  async function preview(url,seq) {
    const im=new Image(); im.src=url; await im.decode();
    if(seq!==revision) return;
    const c=$('assetPreview'), ctx=c.getContext('2d');
    const scale=Math.min(490/im.width,184/im.height);
    c.width=Math.max(1,Math.round(im.width*scale)); c.height=Math.max(1,Math.round(im.height*scale));
    ctx.imageSmoothingEnabled=scale<1; ctx.drawImage(im,0,0,c.width,c.height);
    if(patch) {
      ctx.strokeStyle='#13dfb1'; ctx.lineWidth=1.4; ctx.beginPath();
      part.triangles.forEach((v,i)=>{
        ctx[i%3?'lineTo':'moveTo'](patch.uv[2*v]*c.width,patch.uv[2*v+1]*c.height);
        if(i%3===2) ctx.closePath();
      }); ctx.stroke();
    }
    c.hidden=false;
  }
  $('assetFile').onchange=async()=>{
    const file=$('assetFile').files[0]; if(!file) return;
    const seq=++revision, url=URL.createObjectURL(file);
    try { await preview(url,seq); } catch { text('assetNote','无法读取所选图片。'); }
    finally { URL.revokeObjectURL(url); }
  };
  async function apply(reset) {
    const seq=revision, snapshot=draft(), rid=renderer.value, edits={...snapshot.renderers}, item={...edits[rid]};
    const scope=$('assetScope').value, key=scope==='parts'?part.name:slot.value;
    const file=$('assetFile').files[0], enabled=$('assetEnabled').checked;
    $('assetApply').disabled=true;
    try {
      if(enabled===assets[rid].enabled) delete item.enabled; else item.enabled=enabled;
      if(reset || file) {
        const values={...item[scope]};
        if(reset) delete values[key];
        else values[key]=await new Promise((resolve,reject)=>{
          const reader=new FileReader(); reader.onload=()=>resolve(reader.result.split(',')[1]);
          reader.onerror=()=>reject(Error('读取 PNG 失败')); reader.readAsDataURL(file);
        });
        if(Object.keys(values).length) item[scope]=values; else delete item[scope];
      }
      if(!reset && !file && enabled===(edits[rid]?.enabled ?? assets[rid].enabled)) throw Error('请选择换图文件或更改渲染器显隐。');
      if(Object.keys(item).length) edits[rid]=item; else delete edits[rid];
      const next={...snapshot,renderers:edits};
      if(!Object.keys(edits).length) delete next.renderers;
      if(next.renderers) {
        text('assetNote','正在核对材质槽和三角面…');
        const result=await api('preflight',next);
        const issue=result.issues.find(x=>x.code==='renderer.invalid');
        if(issue) throw Error(issue.message);
      }
      if(seq!==revision || snapshot!==draft() || !dialog.open) throw Error('选项或草稿已改变，请重试。');
      commit(next); dialog.close(); $('capabilityDialog').close();
    } catch(e) { text('assetNote',e.message); }
    finally { $('assetApply').disabled=false; }
  }
  $('assetApply').onclick=()=>apply(false);
  $('assetReset').onclick=()=>apply(true);
  $('rendererOpen').disabled=!Object.keys(assets).length;
  $('rendererOpen').onclick=()=>edit(null);
  const clips=$('trackClip'), list=$('trackList'), query=$('trackSearch');
  let rows=[], shown=[];
  $('trackOpen').disabled=!Object.keys(info.trackIndex).length;
  $('trackOpen').onclick=()=>{
    open('tracks');
    options(clips,Object.entries(info.trackIndex).map(([key,c])=>[key,c.name+(c.mapped?'':' · 导入过滤')]));
    const selected=Object.entries(info.trackIndex).find(([,c])=>c.mapped && c.name===currentClip());
    if(selected) clips.value=selected[0];
    clips.onchange();
  };
  clips.onchange=async()=>{
    const seq=++revision;
    rows=[]; query.value=''; filter(); text('trackInfo','正在读取原生绑定…');
    try {
      const report=await api('track-report?id='+encodeURIComponent(clips.value));
      if(seq!==revision) return;
      rows=report.rows;
      text('trackInfo',`原生标量 ${report.nativeScalars} · 只读项 ${rows.length}（含预览投影）`);
      options($('trackReason'),[['','全部原因'],...Object.entries(report.reasons).map(([k,n])=>[k,`${k} · ${n}`])]);
      filter();
    } catch(e) { if(seq===revision) text('trackInfo',e.message); }
  };
  function filter() {
    const q=query.value.toLowerCase(), reason=$('trackReason').value;
    shown=rows.filter(r=>(!reason||r.reason===reason)&&[r.path,r.property,r.token,r.attribute].join(' ').toLowerCase().includes(q));
    options(list,shown.map((r,i)=>[i,`${r.token || r.property} · ${r.path.split('/').pop()} · ${r.keys.length} 键`]));
    list.selectedIndex=shown.length?0:-1; list.onchange();
  }
  query.oninput=filter; $('trackReason').onchange=filter;
  list.onchange=()=>{
    const r=shown[list.selectedIndex], canvas=$('trackGraph'), ctx=canvas.getContext('2d');
    ctx.clearRect(0,0,canvas.width,canvas.height);
    text('trackDetail',r?`${r.reason}\n${r.path} · ${r.property} · ${r.storage} · 属性 ${r.attribute ?? '无'}`:'没有匹配的轨道');
    const keys=r?.keys.filter(([t])=>t>-1e30) || [];
    text('trackKeys',keys.map(([t,v])=>`${t.toFixed(5)} s    ${v}`).join('\n'));
    if(!keys.length) return;
    const first=keys[0][0], span=keys.at(-1)[0]-first || 1;
    let low=Infinity, high=-Infinity;
    for(const [,v] of keys) { low=Math.min(low,v); high=Math.max(high,v); }
    ctx.strokeStyle='#147865'; ctx.lineWidth=2; ctx.beginPath();
    for(const [t,v] of keys) ctx.lineTo(6+548*(t-first)/span,high===low?50:94-88*(v-low)/(high-low));
    if(keys.length===1) ctx.lineTo(554,50);
    ctx.stroke();
  };
  dialog.onclose=()=>{ revision++; rows=[]; shown=[]; list.replaceChildren(); };
  return edit;
}
