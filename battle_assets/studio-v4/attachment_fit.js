import {pickSurface,surfaceAt,relativeOffset,measureFit,screenPoint,worldPoint} from './surface_points.js';

const $ = id => document.getElementById('attachFit'+id);
const sides = ['Moving','Reference'];
const pause = () => new Promise(resolve => requestAnimationFrame(resolve));
const number = n => Number(n.toFixed(4));
function dot(ctx, pos, color, label) {
  ctx.beginPath(); ctx.arc(pos[0],pos[1],4,0,Math.PI*2);
  ctx.fillStyle = color; ctx.fill(); ctx.strokeStyle = '#162029'; ctx.stroke();
  ctx.font = 'bold 14px sans-serif'; ctx.fillText(label,pos[0]+6,pos[1]-4);
}
function uvEvidence(row,pin) {
  return pin.ids.flatMap(id => [row.uv[2*id],row.uv[2*id+1]]);
}
// Native sampling pairs original vertices by their Unity IDs. For added meshes,
// check the candidate face itself as its winding/order can differ from the draft.
function nativePoint(frame,assets,{name,point}){
  const xy=frame.positions[name],asset=assets[name];
  if(!xy || frame.issues[name] || frame.opacity[name]===0)return null;
  if(asset){
    if(!asset.tr.some((_,i)=>i%3===0 && point.ids.every(id=>asset.tr.slice(i,i+3).includes(id))))return null;
    if(point.uv && uvEvidence(asset,point).some((v,i)=>Math.abs(v-point.uv[i])>1e-4))return null;
  }
  return surfaceAt({xy,tr:point.ids},{...point,face:0});
}
function measurement(a,b,offset){
  const expected=offset && measureFit(a,b,offset);
  return expected?{actual:[a.x,a.y],reference:[b.x,b.y],expected:[expected.x,expected.y],distance:expected.distance}:null;
}
export function nativeFit(start,at,assets,pins){
  const [a,b]=pins.map(pin=>nativePoint(start,assets,pin));
  return a && b?measurement(...pins.map(pin=>nativePoint(at,assets,pin)),relativeOffset(a,b)):null;
}
export function editorFit(start,at,pins){
  const pair=rows=>pins.map(({name,point})=>surfaceAt(rows.find(r=>r.name===name),point));
  const [a,b]=pair(start);
  return a && b?measurement(...pair(at),relativeOffset(a,b)):null;
}
export function nativeFitDistance(start,at,assets,pins){
  return nativeFit(start,at,assets,pins)?.distance ?? null;
}
export function drawSeams(cv,cam,points){
  const ctx=cv.getContext('2d');
  const project=([x,y])=>screenPoint(cam,{x,y});
  for(const [i,p] of points.entries()){
    if(!p.measure)continue;
    const {actual,reference,expected}=p.measure;
    const a=project(actual),goal=project(expected);
    ctx.strokeStyle='#ffcb71';ctx.lineWidth=2;ctx.beginPath();ctx.moveTo(...goal);ctx.lineTo(...a);ctx.stroke();
    dot(ctx,project(reference),'#59dcff','B'+(i+1));dot(ctx,goal,'#bfff81','×'+(i+1));dot(ctx,a,'#ffbd53','A'+(i+1));
  }
}
export function attachmentFit({api,state,clips,sample,prepareScan,render,fit,jump,compare,guide,redrawStage}){
  const dialog=$('Dialog'),msg=text=>{$('Status').textContent=text;};
  let draft,base,baseline,groups=[],selected=0,cameras,detail,report,version=0,busy=false;
  const name=side=>$(side).value;
  const row=(rows,side)=>rows.find(r=>r.name===name(side));
  const complete=g=>sides.every(side=>g.pins[side]);
  const newGroup=()=>({id:crypto.randomUUID(),label:'接缝 '+(groups.length+1),pins:{}});
  const group=()=>groups[selected];
  function listGroups(){
    $('Pair').replaceChildren(...groups.map((g,i)=>new Option((i+1)+' · '+g.label+(complete(g)?'':'（待取点）'),g.id)));
    $('Pair').selectedIndex=selected;$('Name').value=group().label;
  }
  function pack(items=groups){
    return {baseline,parts:Object.fromEntries(sides.map(s=>[s,name(s)])),pins:items[0].pins,pairs:items};
  }
  let lastPair,writes=Promise.resolve();
  function buttons(){
    for(const id of [...sides,'Clip','Restore','Scan','Jump','Guide','Native','Pair','Name','Add','Remove','Filter','Expanded'])$(id).disabled=busy;
    $('Add').disabled=busy || !groups.length || !groups.every(complete) || groups.length>=24;
    $('Scan').disabled=busy || !groups.length || !groups.every(complete) || name('Moving')===name('Reference');
    $('Restore').disabled=busy || !lastPair?.pins;
    $('Jump').disabled=$('Guide').disabled=$('Native').disabled=busy || !detail;
    for(const b of $('Worst').children)b.disabled=busy;
  }
  function active(epoch) {
    if (epoch !== version || state() !== draft || !dialog.open) throw Error('工程或接点检查窗口已变化');
  }
  const work = fn => async (...args) => {
    if (busy) return;
    busy = true; buttons(); const epoch = version, check = () => active(epoch);
    try { await fn(check,...args); }
    catch (e) { if (dialog.open && epoch === version) msg(e.message); }
    finally { if (version === epoch) { busy = false; buttons(); } }
  };
  function resetResults() {
    detail=null;report=null;$('Worst').replaceChildren();$('Result').hidden=true;$('Stats').textContent='';
  }
  function drawSide(side){
    const cv=$(side+'Canvas'),r=row(base.rows,side);
    cameras[side]=fit(r?[r]:[],cv.width,cv.height);render(cv,r?[r]:[],cameras[side]);
    groups.forEach((g,i)=>{
      const p=surfaceAt(r,g.pins[side]);
      if(p)dot(cv.getContext('2d'),screenPoint(cameras[side],p),i===selected?'#ffd274':'#81cfdf',(side==='Moving'?'A':'B')+(i+1));
    });
  }
  function remember(clear=false){
    const ready=groups.filter(complete);
    if((!ready.length || name('Moving')===name('Reference')) && !clear)return;
    if(!ready.length && (!lastPair || sides.some(s=>lastPair.parts[s]!==name(s)) ||
        lastPair.baseline.clip!==baseline.clip || lastPair.baseline.time!==baseline.time))return;
    const next=ready.length?structuredClone(pack(ready)):{clear:true},epoch=version;
    lastPair=ready.length?next:null;
    writes=writes.then(()=>api('attachment-pins',next)).catch(e=>{
      if(epoch===version && dialog.open)msg('工程接缝保存失败。'+e.message);
    });
  }
  function selectPin(side, event) {
    if (busy || !base) return;
    const cv = $(side+'Canvas'), rect = cv.getBoundingClientRect();
    const px = [(event.clientX-rect.left)*cv.width/rect.width,(event.clientY-rect.top)*cv.height/rect.height];
    const r = row(base.rows,side);
    if(!r)return;
    const point = pickSurface(r,...worldPoint(cameras[side],px));
    // Hit the displayed material rather than transparent padding inside a quad.
    render(cv,[r],cameras[side]);
    const alpha = cv.getContext('2d').getImageData(Math.floor(px[0]),Math.floor(px[1]),1,1).data[3];
    if (!point || !alpha) { drawSide(side); msg('请点在可见且只对应一个网格位置的表面'); return; }
    point.uv = uvEvidence(r,point); group().pins[side] = point;
    resetResults(); listGroups();drawSide(side); remember(); buttons();
    msg(complete(group()) ? '已记录两个表面点。选择动作后可逐帧检查。' : '请再点另一片上的对应接点。');
  }
  async function loadBase(clip,time,moving,reference,check) {
    const frame = await sample(clip,time,draft,check); check();
    if (reference && ![moving,reference].every(n => frame.rows.some(r => r.name === n))) throw Error('原基准帧已找不到这两个部件，请重新选点');
    base=frame;baseline={clip,time};groups=[];groups.push(newGroup());selected=0;listGroups();cameras={};
    const options = frame.parts.map(p => [p.label || p.name.split('_').pop()+' · '+(p.anchor||''),p.name]);
    $('Filter').value=''; $('Expanded').checked=false;
    filterParts();
    if (options.some(([,n]) => n===moving)) $('Moving').value = moving;
    $('Reference').value = reference || options.find(([,n]) => n!==name('Moving'))?.[1] || '';
    $('Baseline').textContent = '基准姿势 '+clip+' · '+number(time)+' 秒';
    for (const side of sides) drawSide(side);
    resetResults();
  }
  for (const side of sides) {
    $(side+'Canvas').onclick = event => selectPin(side,event);
    $(side).onchange = () => {
      for(const g of groups)delete g.pins[side];resetResults();listGroups();drawSide(side);buttons();
      msg('请在新选部件上标记接点。');
    };
  }
  $('Pair').onchange=()=>{selected=$('Pair').selectedIndex;listGroups();sides.forEach(drawSide);};
  $('Name').onchange=()=>{
    group().label=$('Name').value.trim() || '接缝 '+(selected+1);listGroups();resetResults();remember();buttons();
  };
  $('Add').onclick=()=>{groups.push(newGroup());selected=groups.length-1;listGroups();resetResults();sides.forEach(drawSide);buttons();};
  $('Remove').onclick=()=>{
    groups.splice(selected,1);if(!groups.length)groups.push(newGroup());
    selected=Math.min(selected,groups.length-1);listGroups();resetResults();sides.forEach(drawSide);remember(true);buttons();
  };
  $('Clip').onchange = () => { resetResults(); buttons(); msg('点击「逐帧检查」采样所选动作。'); };
  function filterParts() {
    if (base) for (const side of sides) partOptions(base,$(side),$('Filter').value,$('Expanded').checked);
  }
  $('Filter').oninput=filterParts; $('Expanded').onchange=filterParts;
  $('Restore').onclick = work(async check => {
    const last = lastPair;
    await loadBase(last.baseline.clip,last.baseline.time,last.parts.Moving,last.parts.Reference,check);
    groups=structuredClone(last.pairs || [{id:'legacy',label:'接缝 1',pins:last.pins}]);selected=0;
    for(const g of groups)for(const side of sides){
      const r=row(base.rows,side),p=g.pins[side];
      if(!surfaceAt(r,p) || uvEvidence(r,p).some((v,i)=>Math.abs(v-p.uv[i])>1e-6))delete g.pins[side];
    }
    listGroups();sides.forEach(drawSide);
    msg(groups.every(complete)?(groups.length===1?'已恢复两个表面接点。':'已恢复 '+groups.length+' 对接缝。'):'网格或可见性已变化，请重新标记缺少的接点。');
  });
  const pairPins=g=>sides.map(side=>({name:name(side),point:g.pins[side]}));
  function offsets(){
    return groups.map(g=>{
      const [a,b]=sides.map(s=>surfaceAt(row(base.rows,s),g.pins[s]));
      if(!a || !b)throw Error(g.label+' 的基准面缩退或不可见。');
      return relativeOffset(a,b);
    });
  }
  function measures(rows,offset){
    const surfaces=sides.map(s=>row(rows,s));
    return groups.map((g,i)=>measurement(...surfaces.map((r,j)=>surfaceAt(r,g.pins[sides[j]])),offset[i]));
  }
  async function inspectFrame(check,item){
    const clip=$('Clip').value,f=await sample(clip,item.time,draft,check);check();
    const points=measures(f.rows,offsets()).map((measure,i)=>({id:groups[i].id,label:groups[i].label,measure,pins:pairPins(groups[i])}));
    const seen=points.filter(p=>p.measure);
    if(!seen.length)throw Error('这一帧的接点不可测量');
    const samples=[baseline,{clip,time:item.time}];
    for(const s of report.points)if(s.worst)samples.push({clip,time:s.worst.time});
    const frames=samples.filter((s,i)=>samples.findIndex(t=>t.clip===s.clip && Math.abs(t.time-s.time)<1e-7)===i);
    detail={clip,time:item.time,part:name('Moving'),baseline,points,frames,seamReport:report};
    const cv=$('Preview'),focus=seen.flatMap(({measure:m})=>[...m.actual,...m.expected,...m.reference]);
    const [x,y]=seen[0].measure.actual,span=Math.max(8,Math.hypot(x-seen[0].measure.reference[0],y-seen[0].measure.reference[1])*.3);
    focus.push(x-span,y-span,x+span,y+span);
    const cam=fit([{xy:focus}],cv.width,cv.height);
    render(cv,f.rows,cam);drawSeams(cv,cam,points);
    $('Frame').textContent=clip+' · F'+number(item.time*f.rate)+' · '+points.map((p,i)=>(i+1)+' '+p.label+' '+
      (p.measure?number(p.measure.distance)+' px':'不可测')).join('　');
    $('Result').hidden=false;
  }
  $('Scan').onclick=work(async check=>{
    resetResults();
    const offset=offsets(),clip=$('Clip').value,scan=await prepareScan(clip,draft,check);check();
    const last=Math.ceil(scan.duration*scan.rate-1e-6),ranked=[];
    const stats=groups.map(({id,label})=>({id,label,valid:0,skipped:0,worst:null}));
    let full=0;
    for(let i=0;i<=last;i++){
      if(!(i%12)){msg('采样 '+clip+' · '+i+' / '+last+' 帧');await pause();check();}
      const time=i===last?scan.duration:i/scan.rate;
      const values=measures(scan.rowsAt(time),offset);
      let peak=null;
      values.forEach((m,n)=>{
        const s=stats[n];if(!m){s.skipped++;return;}
        s.valid++;
        if(!s.worst || m.distance>s.worst.distance)s.worst={time,frame:i,...m};
        if(!peak || m.distance>peak.distance)peak={time,frame:i,distance:m.distance,id:s.id,label:s.label};
      });
      if(peak)ranked.push(peak);
      if(values.every(Boolean))full++;
    }
    ranked.sort((a,b)=>b.distance-a.distance || a.time-b.time);
    report={clip,source:'editor-projection',pair:pack(),valid:ranked.length,skipped:last+1-ranked.length,full,
      points:stats,worst:ranked.slice(0,8)};
    await api('seam-review',{draft,scan:report});check();
    $('Stats').textContent='编辑器采样 '+(last+1)+' 帧 · 全部点可测 '+full+' 帧 · 不可见或网格退化 '+(last+1-full)+' 帧\n'+
      stats.map(s=>s.label+' · 可测 '+s.valid+' / '+(last+1)+(s.worst?' · F'+s.worst.frame+' 最大 '+number(s.worst.distance)+' px':'')).join('\n');
    if(!ranked.length){msg('此动作没有可测的接点。');return;}
    for(const item of ranked.slice(0,8)){
      const button=document.createElement('button');
      button.textContent='F'+item.frame+' · '+item.label+' · '+number(item.distance)+' px';
      button.dataset.time=item.time;button.dataset.distance=item.distance;
      button.onclick=work(check=>inspectFrame(check,item));$('Worst').append(button);
    }
    await inspectFrame(check,ranked[0]);msg('已按偏移从大到小排列。橙色 A 是实际接点，蓝色 B 是参照点，绿色 × 是预期位置。');
  });
  $('Guide').onclick=work(async check=>{if(detail){await guide(detail,check);check();msg('已导出同帧原片、上下文、接缝标注和逐点坐标。');}});
  $('Jump').onclick = () => { if (detail) { const f = detail; dialog.close(); jump(f); } };
  $('Native').onclick = () => { if (detail) compare(detail); };
  $('Close').onclick = () => dialog.close();
  dialog.onclose = () => { version++; busy = false; draft=base=detail=null;groups=[]; redrawStage(); };
  return {async open(clip,time,part) {
    version++; draft = state(); lastPair=null;groups=[];cameras={}; resetResults();
    $('Clip').replaceChildren(...clips().map(n => new Option(n,n))); $('Clip').value = clip;
    dialog.showModal(); msg('正在读取基准姿势…');
    await work(async check => {
      await writes;
      const stored = await api('attachment-pins').catch(e => e);
      check(); lastPair = stored.pins ? stored : null;
      await loadBase(clip,time,part,undefined,check);
      msg('分别在跟随部件和参照部件上点击接点 A、B。'+(stored instanceof Error ? ' 上次接点读取失败。'+stored.message : ''));
    })();
  }};
}
import {partOptions} from './frame_parts.js';
