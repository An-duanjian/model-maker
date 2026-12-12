import {pickSurface, surfaceAt, screenPoint, worldPoint} from './surface_points.js';
import {drawSeams} from './attachment_fit.js';
import {vertexWeights,visibleVertices,paintWeights,nearestVertex} from './weight_probe.js';
import {frameGeometry} from './frame_parts.js';
import {alphaContourMesh} from './part_author.js';

const $=name=>document.getElementById('motion'+name);
const val=name=>$(name).value;
const number=name=>$(name).valueAsNumber;
const label=(name,text)=>{$(name).textContent=text;};
const options=(name,items,value)=>{
  const node=$(name);
  node.replaceChildren(...items.map(item=>Array.isArray(item)?new Option(item[1],item[0]):new Option(item,item)));
  if(value!=null && [...node.options].some(o=>o.value===value)) node.value=value;
};
const short=name=>name?.split('__').at(-1)?.replace(/^s\d+_/,'') || '';
const role=name=>name.split('_joint_').at(-1).replace(/(_[LR])_[A-Z]\d*$/i,'$1');
const describe=p=>[p.label || p.group,short(p.name),p.anchor].filter(Boolean).join(' · ');
const canvas=(w,h)=>Object.assign(document.createElement('canvas'),{width:w,height:h});
const pointOn=(cv,event)=>{
  const rect=cv.getBoundingClientRect();
  return [(event.clientX-rect.left)*cv.width/rect.width,(event.clientY-rect.top)*cv.height/rect.height];
};
function dot(ctx,xy,name,color){
  ctx.fillStyle=color;ctx.beginPath();ctx.arc(...xy,3.5,0,2*Math.PI);ctx.fill();
  ctx.font='12px sans-serif';ctx.strokeStyle='#20242c';ctx.lineWidth=3;
  ctx.strokeText(name,xy[0]+6,xy[1]-3);ctx.fillText(name,xy[0]+6,xy[1]-3);
}
function outline(cv,row,cam,color){
  if(!row || row.opacity===0)return;
  const ctx=cv.getContext('2d');ctx.strokeStyle=color;ctx.lineWidth=.6;ctx.beginPath();
  for(let i=0;i<row.tr.length;i+=3){
    for(let k=0;k<3;k++){
      const j=2*row.tr[i+k],x=cam.x+cam.s*row.xy[j],y=cam.y-cam.s*row.xy[j+1];
      k?ctx.lineTo(x,y):ctx.moveTo(x,y);
    }
    ctx.closePath();
  }
  ctx.stroke();
}

export function motionEditor(h){
  const dialog=$('Dialog'), parts=new Map(), parents=new Map(), originals=new Map(), guideNotes=new Map();
  let info,tab='curve',trial=null,meta,trace=null,trajectoryPixels=[],variants=[],points=[],guideMarks=new Map(),picking=null,drag=null;
  let lastApply=null,epoch=0,paintVersion=0,referenceVersion=0,timer=0,busy=false,drawn=null;
  let weights=[],probeScan=null,shelf=[],suspended=null;
  const state=()=>h.state(),clip=()=>val('Clip'),source=()=>val('Source'),part=()=>val('Part');
  const frames=()=>[number('From'),number('To')],frame=()=>number('Frame'),end=()=>Math.round(info.duration*info.sampleRate);
  const msg=text=>label('Status',text);
  const current=(id,basis)=>dialog.open && epoch===id && basis===state();
  const send=(op,args={},draft=state())=>h.api('motion',{op,clip:clip(),source:source(),part:part(),frames:frames(),draft,...args});
  function stop(){clearInterval(timer);timer=0;label('Play','播放');}
  function syncButtons(){
    $('Apply').disabled=busy || !trial || trial.blocked?.length>0 || trial.basis!==state();
    $('Discard').disabled=busy || !trial;
    $('Undo').disabled=busy || !lastApply || lastApply!==state();
    const posed=tab==='weights' && number('Angle')!==0;
    $('Native').disabled=busy || !!trial || posed;
    $('Native').title=posed?'试摆归零后可回读当前草稿':'';
    $('Worst').disabled=trace?.worstFrame==null;
  }
  function resetTrial(resetTrace=false){
    ++epoch;trial=null;picking=null;drag=null;drawn=null;stop();
    if(resetTrace){trace=null;drawPaths();}
    syncButtons();
  }
  function setFrame(f){
    const n=Math.max(0,Math.min(end(),Math.round(f)||0));
    $('Frame').value=$('Scrub').value=n;
  }
  function wrap(name,run,event='onclick'){
    $(name)[event]=async e=>{
      if(busy)return;
      const id=epoch,basis=state();
      busy=true;syncButtons();
      try{await run(e,()=>current(id,basis));}
      catch(error){if(current(id,basis))msg(error.message);}
      finally{busy=false;syncButtons();}
    };
  }
  async function origin(){
    meta=await send('status');
    const decision=meta.decisions[clip()] || {status:'待评',note:''};
    label('Origin','工程底包 '+meta.base.label+' · '+meta.base.sha+'\n游戏参照 '+(meta.game?meta.game.label+' · '+meta.game.sha:'尚未登记')+
      '\n当前草稿 '+meta.draft+'\n'+clip()+' 动作版本 '+meta.revisions[clip()]+' · '+decision.status);
    $('Source').options[1].disabled=!meta.game;
    if(!meta.game)$('Source').value='base';
    $('Verdict').value=decision.status;$('Note').value=decision.note || '';
  }
  async function originalClip(c,src){
    const key=src+'/'+c;
    if(!originals.has(key)) originals.set(key,src==='base'?h.prepare(c):send('source',{clip:c,source:src}));
    try{return await originals.get(key);}
    catch(error){originals.delete(key);throw error;}
  }
  function descendants(root){
    const names=new Set([root]);
    for(const [n,p] of parents)if(names.has(p))names.add(n);
    return [...names];
  }
  const bonePath=(root,end)=>{
    const path=[];
    for(let n=end;parents.has(n);n=parents.get(n)){
      path.unshift(n);if(n===root)return path;
    }
    return [];
  };
  function ancestor(end,count){
    let n=end;
    for(let i=1;i<count && parents.has(parents.get(n));i++)n=parents.get(n);
    return n;
  }
  function refreshEnd(prefer=val('End'),reference=false){
    const root=val(reference?'RefRoot':'Root'),names=descendants(root);
    const all=!reference && tab==='curve';
    options(reference?'RefEnd':'End',all?[...names,['','整条分支']]:names,
      names.includes(prefer) || (all && prefer==='')?prefer:root);
  }
  function selectPartChain(p){
    const influences=new Set(p.influences || [p.anchor]);
    let root=p.anchor;
    for(let n=parents.get(p.anchor);parents.has(n);n=parents.get(n))if(influences.has(n))root=n;
    $('Root').value=root;refreshEnd(p.anchor);
  }
  const activeVariant=()=>val('Variants')===''?null:variants[Number(val('Variants'))];
  function matchReference(){
    const path=bonePath(val('Root'),val('End'));
    const anchor=activeVariant()?.anchor;
    if(anchor && path.length){$('RefRoot').value=ancestor(anchor,path.length);refreshEnd(anchor,true);}
    else {$('RefRoot').value=val('Root');refreshEnd(val('End') || val('Root'),true);}
  }
  function refreshPart(){
    const p=parts.get(part()),native=!!p && !p.kind;
    const donors=native?[...parts.values()].filter(a=>a!==p && !a.kind && role(a.anchor)===role(p.anchor) && !a.lock):[];
    options('Donor',donors.map(a=>[a.name,describe(a)]),state().swaps?.[part()]?.donor);
    $('Swap').disabled=!donors.length || !!p?.lock;
    $('ClearSwap').disabled=!state().swaps?.[part()];
    $('Find').disabled=!native;
    $('Import').disabled=!native || !!p.lock;
    $('Import').title=$('Import').disabled?'独立轮廓换片需要可写的原作分片':'';
    weights=vertexWeights(h.pose(),state(),part());
    const prior=val('ProbeBone'),direct=[...new Set(weights.flat().map(([bone])=>bone))];
    options('ProbeBone',[...new Set([...direct,...parents.keys()])],direct.includes(prior)?prior:(direct[0] || val('Root')));
    $('Vertex').max=Math.max(0,weights.length-1);$('Vertex').value=0;
    clearProbe();
    const movingMark=state().marks?.[part()]?.effect==='scale';
    $('Guide').disabled=$('AddGuide').disabled=!p;
    $('AddSurface').disabled=!p || movingMark;
    $('AddSurface').title=movingMark?'这个印记有独立的缩放轨，可选承载原片取接点，或取末骨原点':'';
    $('PopGuide').disabled=!guideMarks.get(part())?.length;
    const notes=guideNotes.get(part());
    $('Depth').value=notes?.depth || '';$('Overlap').value=notes?.overlap || '';
    variants=[];options('Variants',[['','手动选择参照']]);matchReference();
    if(val('RefClip'))refFrameBounds(number('RefFrame'),null,false).catch(e=>msg(e.message));
  }
  function listPoints(index=$('Points').selectedIndex){
    options('Points',points.map((p,i)=>[String(i),p.label+' · '+short(p.part || p.bone)+' · '+(p.space || '世界坐标')]),String(Math.max(0,Math.min(points.length-1,index))));
    $('MovePoint').disabled=$('RemovePoint').disabled=!points.length;
  }
  function tabTo(next){
    const previousEnd=val('End');
    resetTrial();clearProbe();tab=next;refreshEnd(previousEnd || (next==='curve'?'':(parts.get(part())?.anchor || val('Root'))));
    dialog.querySelectorAll('[data-motion-tab]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.motionTab===next)));
    dialog.querySelectorAll('[data-motion-panel]').forEach(p=>p.hidden=p.dataset.motionPanel!==next);
    if(next==='weights')msg('点取右图顶点查看直接蒙皮权重。左图固定当前草稿帧，右图试摆所选骨。蓝色为 0%，橙红为 100%。帧段扫描用同一造型比较草稿与参照动作。');
    else if(next==='ik')msg('选定起骨和末骨后添加接点。点取时记录当前位置，也可在右图另设目标。');
    else if(next==='library')msg('在左图选择参照动作和帧。参照链与目标链按从起骨到末骨的顺序配对。');
    else if(next==='swap' && state().swaps?.[part()]){
      const v=state().swaps[part()];msg(short(part())+' 已设为 '+v.clip+' F'+v.frames.join('–')+' 换片。');
    }else msg('');
    redraw();
  }
  async function setClip(name,f){
    const loaded=await h.prepare(name);
    if(!dialog.open || name!==clip())return;
    info=loaded;
    for(const k of ['From','To','Frame','Scrub'])$(k).max=end();
    $('From').value=0;$('To').value=end();setFrame(f);points=[];guideMarks.clear();guideNotes.clear();listPoints();
    $('DX').value=$('DY').value=0;$('Driver').value='';$('Space').value='';
    $('Depth').value=$('Overlap').value=$('PointName').value=$('GuideName').value='';
    $('RefClip').value=name;$('RefFrame').min=0;$('RefFrame').max=end();$('RefFrame').value=f;
    refreshPart();await origin();await draw();
  }
  function boneXY(data,name){return data.bones[name]?.slice(4);}
  function inWorld(xy,space,data){
    if(!space)return xy;
    const [a,b,c,d,x,y]=data.bones[space];
    return [a*xy[0]+b*xy[1]+x,c*xy[0]+d*xy[1]+y];
  }
  function toSpace(xy,space,data){
    if(!space)return xy;
    const [a,b,c,d,x,y]=data.bones[space],det=a*d-b*c;
    if(Math.abs(det)<1e-7)throw Error('目标参照骨在这帧缩退，无法取局部坐标。');
    const dx=xy[0]-x,dy=xy[1]-y;
    return [(d*dx-b*dy)/det,(a*dy-c*dx)/det];
  }
  function materialXY(data,p){
    if(p.bone)return boneXY(data,p.bone);
    const hit=surfaceAt(data.rows.find(r=>r.name===p.part),p.mark);
    return hit && [hit.x,hit.y];
  }
  function plot(cv,cam,xy,name,color){
    if(xy)dot(cv.getContext('2d'),screenPoint(cam,{x:xy[0],y:xy[1]}),name,color);
  }
  function drawChain(cv,data,cam,path,color){
    const g=cv.getContext('2d');
    g.strokeStyle=color;g.lineWidth=1.4;g.beginPath();
    path.forEach((n,i)=>{
      const [x,y]=boneXY(data,n);const q=screenPoint(cam,{x,y});
      if(i)g.lineTo(...q);else g.moveTo(...q);
    });
    g.stroke();
    for(const n of path)plot(cv,cam,boneXY(data,n),'',color);
  }
  function redraw(){draw().catch(e=>msg(e.message));}
  async function draw(){
    if(!info || !dialog.open)return;
    const version=++paintVersion,name=clip(),draft=state(),at=Math.min(frame()/info.sampleRate,info.duration);
    const localPose=tab==='library' && trial?.kind==='pose-apply';
    const library=tab==='library' && !localPose,row=library?activeVariant():null,leftName=library?val('RefClip'):name;
    const leftInfo=leftName===name?info:await h.prepare(leftName);
    const ref=await originalClip(leftName,source());
    const rt=Math.min(library?number('RefFrame')/leftInfo.sampleRate:at,ref.duration);
    if(version!==paintVersion || !dialog.open)return;
    const refDraft=tab==='library'?{...draft,hidden:{},masked:{},skins:{},recolors:{},props:{},marks:{},swaps:{}}:
      {...draft,swaps:{}};
    const [left,right]=await Promise.all([
      tab==='weights' || localPose?h.sample(name,at,draft):h.sample(leftName,rt,refDraft,ref.tracks),h.sample(name,at,trial?.next || draft,null,
        trial?.temporary && frame()>=trial.range[0] && frame()<=trial.range[1]?trial.temporary:null,
        tab==='weights'?{bone:val('ProbeBone'),angle:number('Angle')}:null)
    ]);
    if(version!==paintVersion || !dialog.open || state()!==draft)return;
    const cv=$('Right'),partName=part(),lpart=left.rows.find(r=>r.name===(row?.part || partName));
    const rpart=right.rows.find(r=>r.name===partName);
    const path=bonePath(val('Root'),val('End')),refPath=library?bonePath(val('RefRoot'),val('RefEnd')):path;
    const zoom=$('Zoom').checked,probeBone=val('ProbeBone');
    const probeJoints=tab==='weights' && !partName?[parents.get(probeBone),probeBone,[...parents].find(([,p])=>p===probeBone)?.[0]].filter(n=>parents.has(n)):[];
    // Keep the zero-angle camera fixed while the probe moves.
    const posedView=tab==='weights';
    const fit=(zoom?(posedView?[lpart]:[lpart,rpart]):(posedView?left.rows:[...left.rows,...right.rows])).filter(r=>r && r.opacity!==0);
    if(zoom && probeJoints.length>1){
      fit.push({xy:probeJoints.flatMap(n=>boneXY(left,n))});
    }else if(zoom && (tab==='library' || tab==='curve' || !partName)){
      for(const [data,chain] of (posedView?[[left,refPath]]:[[left,refPath],[right,path]])){
        const names=!partName && chain.length===1?[parents.get(chain[0]),...chain].filter(n=>parents.has(n)):chain;
        if(names.length)fit.push({xy:names.flatMap(n=>boneXY(data,n))});
      }
      if(!partName && path.length<=1 && (!path.length || !parents.get(path[0])))fit.push(...right.rows.filter(r=>r.opacity!==0));
    }
    let cam=h.fit(fit,cv.width,cv.height);
    if(zoom){const s=cam.s*.8;cam={x:cv.width/2+(cam.x-cv.width/2)*.8,y:cv.height/2+(cam.y-cv.height/2)*.8,s};}
    h.render($('Left'),left.rows,cam);h.render(cv,right.rows,cam);
    label('LeftLabel',(source()==='game'?'登记原包':'工程底包')+' · '+leftName+' F'+(library?number('RefFrame'):frame()));
    label('RightLabel',(trial?'拟议修改':'当前草稿')+' · '+name+' F'+frame());
    if(tab==='weights'){
      label('LeftLabel','当前草稿 · '+name+' F'+frame());
      label('RightLabel','单骨试摆 '+number('Angle')+'° · '+name+' F'+frame());
      const v=number('Vertex'),bone=val('ProbeBone'),list=weights[v],visible=visibleVertices(rpart).has(v);
      outline(cv,rpart,cam,'#6ac8c5');paintWeights(cv,rpart,cam,weights,bone,v);
      if(probeJoints.length){
        drawChain($('Left'),left,cam,probeJoints,'#86dacf');drawChain(cv,right,cam,probeJoints,'#efba77');
      }
      if(visibleVertices(lpart).has(v))plot($('Left'),cam,[lpart.xy[v*2],lpart.xy[v*2+1]],'v'+v,'#fff');
      label('Weights',list && visible?'v'+v+' · '+list.map(([n,w])=>n+' '+(100*w).toFixed(2)+'%').join('　'):
        part()?'当前顶点在此帧不可见或所在三角面缩退。':'选择目标分片可查看各顶点的权重。');
      $('ProbeHandoff').disabled=!visible || !list;$('ProbeScan').disabled=!list;
    }
    if(tab==='library'){
      if(localPose)label('LeftLabel','应用前草稿 · '+name+' F'+frame());
      outline($('Left'),lpart,cam,'#86dacf');outline(cv,rpart,cam,'#efba77');
      drawChain($('Left'),left,cam,refPath,'#86dacf');
      drawChain(cv,right,cam,path,'#efba77');
    }
    if(tab==='ik' || tab==='swap' || tab==='curve'){
      outline(cv,rpart,cam,'#70d7ce');drawChain(cv,right,cam,path,'#86dacf');
      if(tab==='curve')drawChain($('Left'),left,cam,path,'#86dacf');
    }
    if(tab==='ik'){
      for(const [i,p] of points.entries()){
        const active=i===$('Points').selectedIndex;
        plot(cv,cam,materialXY(right,p),p.label,active?'#ffbd70':'#baac93');
        plot(cv,cam,inWorld(p.target,p.space,right),'×',active?'#8be3cf':'#8ba99f');
      }
      if(val('Driver'))plot(cv,cam,boneXY(right,val('Driver')),'驱动骨','#dfb5ff');
    }
    if(tab==='swap')for(const p of guideMarks.get(partName) || [])plot(cv,cam,materialXY(right,p),p.label,'#ffd78f');
    drawn={right,left,cam,rpart,lpart,frame:frame(),clip:name,part:partName,basis:draft,trial};drawPaths();
  }
  function invalidateProbeScan(){probeScan=null;label('ProbeResult','');}
  function clearProbe(){invalidateProbeScan();$('Angle').value=0;label('Degrees','0°');syncButtons();}
  $('Angle').oninput=()=>{label('Degrees',number('Angle')+'°');syncButtons();redraw();};
  $('Zero').onclick=()=>{$('Angle').value=0;$('Angle').oninput();};
  $('ProbeBone').onchange=()=>{$('Zero').click();};
  $('Vertex').oninput=()=>{++epoch;invalidateProbeScan();redraw();};
  wrap('ProbeScan',async(_,valid)=>{
    const v=number('Vertex'),name=clip(),base=await originalClip(name,source()),draft=state(),target=part();
    const refState={...draft,swaps:{}},range=frames();
    if(!range.every(Number.isInteger) || range[0]<0 || range[1]>end() || range[0]>range[1])throw Error('请选择动作内的帧段。');
    let worst=null,count=0;
    for(let f=range[0];f<=range[1];f++){
      if(!valid())return;
      const t=Math.min(f/info.sampleRate,info.duration);
      if(t>base.duration+1e-6)continue;
      const [a,b]=await Promise.all([h.sample(name,t,refState,base.tracks),h.sample(name,t,draft)]);
      const rows=[a,b].map(d=>d.rows.find(r=>r.name===target));
      if(rows.every(r=>visibleVertices(r).has(v))){
        const [refXY,draftXY]=rows.map(r=>[r.xy[2*v],r.xy[2*v+1]]);
        const distance=Math.hypot(draftXY[0]-refXY[0],draftXY[1]-refXY[1]);
        count++;
        if(!worst || distance>worst.distance)worst={frame:f,distance,refXY,draftXY};
      }
      if(!(f%8)){label('ProbeResult','正在检查 F'+f);await new Promise(requestAnimationFrame);}
    }
    if(!valid())return;
    probeScan={source:source(),range,valid:count,skipped:range[1]-range[0]+1-count,worst};
    if(worst){setFrame(worst.frame);$('Zero').click();await draw();}
    label('ProbeResult',(worst?'最大偏移 '+worst.distance.toFixed(3)+' 模型像素 · F'+worst.frame:'所选范围内没有可测帧')+
      ' · 有效 '+count+'，不可测 '+probeScan.skipped+'。');
  });
  wrap('ProbeHandoff',async(_,valid)=>{
    stop();await draw();if(!valid() || !readyDrawing())return;
    const d=state(),v=number('Vertex'),target=part(),name=clip(),f=frame(),row=drawn.lpart;
    if(!visibleVertices(row).has(v))throw Error('请在展开帧选一个可见顶点。');
    const shot=canvas(512,512),cam=h.fit([row],512,512);
    h.render(shot,drawn.left.rows,cam);
    plot(shot,cam,[row.xy[2*v],row.xy[2*v+1]],'v'+v,'#ffce70');
    const view={clip:name,time:Math.min(f/info.sampleRate,info.duration),part:target,bone:val('ProbeBone'),scope:'selection',camera:cam};
    const geometry=Object.fromEntries(drawn.left.rows.map(r=>[r.name,frameGeometry(r)]));
    const payload={view,geometry,frame:shot.toDataURL().split(',')[1],vertexProbe:{vertex:v,scan:probeScan}};
    if(probeScan?.worst){
      const w=probeScan.worst,t=Math.min(w.frame/info.sampleRate,info.duration),ref=await originalClip(name,probeScan.source);
      const [a,b]=await Promise.all([h.sample(name,t,{...d,swaps:{}},ref.tracks),h.sample(name,t,d)]);
      if(!valid())return;
      const both=[a,b],camera=h.fit(both.map(layer=>layer.rows.find(item=>item.name===target)),320,300);
      const strip=canvas(640,320),g=strip.getContext('2d');
      for(const [i,layer] of both.entries()){
        const img=canvas(320,300);h.render(img,layer.rows,camera);
        plot(img,camera,i?w.draftXY:w.refXY,'v'+v,'#ffce70');g.drawImage(img,320*i,20);
        g.fillStyle='#263743';g.fillRect(i*320,0,320,20);g.fillStyle='#fff';g.font='13px sans-serif';
        g.fillText((i?'当前草稿':probeScan.source==='base'?'工程底包':'登记原包')+' · F'+w.frame,320*i+8,15);
      }
      payload.worstImage=strip.toDataURL().split(',')[1];
    }
    if(valid()){suspended=d;dialog.close();h.handoff(payload);}
  });
  function drawPaths(){
    const cv=$('Paths'),g=cv.getContext('2d');g.clearRect(0,0,cv.width,cv.height);trajectoryPixels=[];
    if(!trace)return;
    const width=cv.width/trace.bones.length;
    trace.bones.forEach((name,i)=>{
      const points=trace.samples.flatMap(s=>[s.reference[i],s.draft[i]]).filter(Boolean);
      if(!points.length)return;
      const cam=h.fit([{xy:points.flat()}],width,cv.height-28);
      for(const [kind,color] of [['reference','#74d5cb'],['draft','#efb66b']]){
        g.strokeStyle=color;g.lineWidth=1.5;g.beginPath();let start=true;
        for(const sample of trace.samples){
          const p=sample[kind][i];if(!p){start=true;continue;}
          const x=i*width+cam.x+p[0]*cam.s,y=24+cam.y-p[1]*cam.s;
          if(start)g.moveTo(x,y);else g.lineTo(x,y);
          start=false;trajectoryPixels.push({x,y,f:sample.frame});
          if(sample.frame===frame()){g.fillStyle=color;g.fillRect(x-2,y-2,4,4);}
        }
        g.stroke();
      }
      g.fillStyle='#dddddd';g.font='13px sans-serif';g.fillText(name,i*width+7,16,width-14);
    });
  }
  const chain=()=>({root:val('Root'),end:val('End'),relative:val('Relative')});
  async function pathScan(draft=state(),valid=()=>true){
    const result=await send('trajectory',chain(),draft);
    if(!valid())return;
    trace=result;syncButtons();drawPaths();
    msg('青色为参照，金色为草稿。最大偏移 '+result.peak.toFixed(3)+' 模型像素 · F'+result.worstFrame+'。');
  }
  function stage(next,res,range,message){
    trial={basis:state(),next,kind:res.kind,blocked:res.blocked || [],temporary:res.temporary,range};
    const scope=range[0]===range[1] && res.worstFrame===range[0]?'':('F'+(range[0]===range[1]?range[0]:range.join('–'))+' · ');
    stop();syncButtons();msg(scope+message+(trial.blocked.length?'\n仅供预览，以下通道无法烘焙：'+trial.blocked.join('、'):''));
    return draw();
  }
  async function stageKeys(op,args,valid){
    const res=await send(op,args);
    if(!valid())return;
    const name=clip(),d=state(),keys={...d.keys};
    if(Object.keys(res.channels).length)keys[name]=res.channels;else delete keys[name];
    let next={...d,keys},swaps=0;
    if(res.slot){
      const values={...d.swaps};if(res.slot.value)values[res.slot.part]=res.slot.value;else delete values[res.slot.part];
      next={...next,swaps:values};swaps=1;
    }
    if(op==='blend' && args.root==='*' && args.strength===0 && d.swaps){
      const rest=Object.entries(d.swaps).filter(([,v])=>v.clip!==name);
      swaps=Object.keys(d.swaps).length-rest.length;
      if(swaps)next={...next,swaps:Object.fromEntries(rest)};
    }
    if(res.worstFrame!=null)setFrame(res.worstFrame);
    const contacts=(res.points || []).map(p=>p.label+' '+p.error.toFixed(3)).join('，');
    const residual=res.peak==null?'':'最大接点残差 '+res.peak.toFixed(3)+' 模型像素 · F'+res.worstFrame+'。'+contacts+'\n';
    const held=res.held?.length?'\n已锁住 '+res.held.join('、'):'';
    if(!res.changed.length && !res.blocked.length && !swaps){
      trial=null;syncButtons();msg(residual+(held?'本次没有可应用的变化。':res.peak==null?'所选通道与参照相同。':'本次求解没有可应用的通道变化。')+held);return draw();
    }
    await stage(next,{...res,kind:op},args.frames || frames(),residual+res.changed.length+' 条可写通道'+
      (swaps?'，更新 '+swaps+' 张显示片':'')+'。'+res.changed.join('、')+held);
  }
  wrap('Trace',(_,v)=>pathScan(trial?.next || state(),v));
  wrap('Blend',(_,v)=>stageKeys('blend',{...chain(),strength:number('Strength'),mode:val('Mode'),frames:frames()},v));
  wrap('Restore',(_,v)=>stageKeys('blend',{...chain(),strength:0,frames:frames()},v));
  wrap('RestoreAll',(_,v)=>stageKeys('blend',{root:'*',strength:0,frames:[0,end()]},v));
  $('Worst').onclick=()=>{if(trace){setFrame(trace.worstFrame);draw().catch(e=>msg(e.message));}};
  $('Paths').onclick=e=>{
    const [x,y]=pointOn($('Paths'),e),hit=trajectoryPixels.reduce((a,b)=>Math.hypot(b.x-x,b.y-y)<Math.hypot(a.x-x,a.y-y)?b:a,{x:Infinity,y:Infinity});
    if(hit.f!=null){setFrame(hit.f);draw().catch(e=>msg(e.message));}
  };
  wrap('Find',async(_,valid)=>{
    msg('正在检查各原作动作中实际展开的三角面…');
    const res=await send('catalogue');
    if(!valid())return;
    variants=res.rows.flatMap(r=>r.spans.map(span=>({...r,span})));
    options('Variants',[['','手动选择参照'],...variants.map((r,i)=>[String(i),short(r.part)+' · '+r.clip+' F'+r.span.join('–')])],variants.length?'0':'');
    await chooseVariant();
    if(valid())msg(variants.length+' 个连续展开区间。');
  });
  async function refFrameBounds(prefer,span,paint=true){
    const version=++referenceVersion,name=val('RefClip'),ref=name===clip()?info:await h.prepare(name);
    const duration=source()==='base'?ref.duration:(await originalClip(name,source())).duration;
    if(version!==referenceVersion || name!==val('RefClip') || !dialog.open)return;
    const [lo,hi]=span || [0,Math.round(duration*ref.sampleRate)];
    $('RefFrame').min=lo;$('RefFrame').max=hi;
    $('RefFrame').value=Math.max(lo,Math.min(hi,Math.round(prefer)||0));
    if(paint)await draw();
  }
  async function chooseVariant(){
    const item=activeVariant();
    if(item)$('RefClip').value=item.clip;
    matchReference();
    await refFrameBounds(item?(item.span[0]+item.span[1])/2:number('RefFrame'),item?.span);
  }
  $('Variants').onchange=()=>{resetTrial();chooseVariant().catch(e=>msg(e.message));};
  wrap('Borrow',(_,valid)=>{
    const fields=['Rotate','Translate','Scale'].filter(k=>$(k).checked).map(k=>k.toLowerCase());
    return stageKeys('borrow',{...chain(),referenceRoot:val('RefRoot'),referenceEnd:val('RefEnd'),fields,
      referenceClip:val('RefClip'),referenceFrame:number('RefFrame'),frame:frame(),frames:[frame(),frame()]},valid);
  });
  const checkedFields=()=>['Rotate','Translate','Scale'].filter(k=>$('Pose'+k).checked).map(k=>k.toLowerCase());
  function showPose(){
    const p=shelf.find(item=>item.id===val('PoseList'));
    $('PosePreview').disabled=$('PoseDelete').disabled=!p;
    label('PoseInfo',p?p.clip+' F'+p.frame+' · '+p.bones.join(' → ')+' · '+p.fields.join('、')+(p.part?' · 显示片 '+short(p.part):''):'尚未保存局部姿势');
  }
  async function loadShelf(prefer=val('PoseList')){
    const result=await send('pose-list');
    if(!dialog.open)return;
    shelf=result.poses;options('PoseList',shelf.map(p=>[p.id,p.name]),prefer);showPose();
  }
  wrap('PoseSave',async(_,valid)=>{
    if(trial)throw Error('先应用或放弃拟议修改，再保存本帧草稿姿势。');
    const res=await send('pose-save',{...chain(),name:val('PoseName'),frame:frame(),fields:checkedFields(),includeSlot:$('PoseSlot').checked});
    if(valid()){await loadShelf(res.id);msg('已保存所选骨链的局部姿势。');}
  });
  wrap('PoseDelete',async(_,valid)=>{
    await send('pose-delete',{id:val('PoseList')});
    if(valid()){await loadShelf();msg('已从工程姿势库移除。');}
  });
  wrap('PosePreview',(_,valid)=>{
    const p=shelf.find(item=>item.id===val('PoseList'));if(!p)return;
    $('Root').value=p.bones[0];refreshEnd(p.bones.at(-1));matchReference();
    return stageKeys('pose-apply',{id:p.id,amount:number('Amount')/100,frame:frame(),frames:[frame(),frame()],
      writableOnly:$('PosePartial').checked,includeSlot:$('PoseSlot').checked},valid);
  });
  $('PoseList').onchange=()=>{resetTrial();showPose();redraw();};
  for(const key of ['Amount','PosePartial','PoseSlot'])$(key).oninput=()=>{resetTrial();redraw();};
  function addConstraint(data,details,xy){
    const space=val('Space');
    const p={...details,root:val('Root'),end:val('End'),space,target:toSpace(xy,space,data)};
    p.label=val('PointName').trim() || (p.bone?short(p.bone):short(p.part))+' '+(points.length+1);
    points.push(p);listPoints(points.length-1);$('PointName').value='';
    msg('已记录 '+p.label+'。可以另设目标，或切换分片和骨链继续添加接点。');
  }
  function beginPick(kind,message){
    resetTrial();picking=kind;msg(message);redraw();
  }
  $('AddSurface').onclick=()=>beginPick('surface','请在右图的目标分片上点取接点。');
  $('AddGuide').onclick=()=>beginPick('guide','请在右图点取需要画师对齐的位置。');
  $('PopGuide').onclick=()=>{
    resetTrial();const list=guideMarks.get(part());list?.pop();$('PopGuide').disabled=!list?.length;redraw();
  };
  wrap('AddBone',async()=>{
    resetTrial();await draw();
    if(!readyDrawing())return;
    const bone=val('End');addConstraint(drawn.right,{bone},boneXY(drawn.right,bone));await draw();
  });
  $('Points').onchange=()=>{
    picking=null;
    const p=points[$('Points').selectedIndex];
    if(p){
      resetTrial();if(p.part && p.part!==part()){$('Part').value=p.part;refreshPart();}
      $('Root').value=p.root;refreshEnd(p.end);matchReference();
    }
    redraw();
  };
  $('MovePoint').onclick=()=>beginPick('target','在右图点击所选接点的新目标位置。');
  $('RemovePoint').onclick=()=>{resetTrial();points.splice($('Points').selectedIndex,1);listPoints();redraw();};
  $('Drag').onclick=()=>{
    if(!val('Driver')){msg('请先选择要平移的驱动骨。');return;}
    $('Zoom').checked=false;beginPick('driver','在右图按住并拖动，松开后预览驱动骨平移和接点约束。');
  };
  wrap('Solve',(_,valid)=>{
    const constraints=points.map(({mark,...p})=>mark?{...p,point:{triangle:mark.face,bary:mark.bary}}:p);
    return stageKeys('ik',{constraints,writableOnly:$('Writable').checked,driver:val('Driver'),
      offset:[number('DX'),number('DY')],frames:frames()},valid);
  });
  function readyDrawing(){
    return drawn && drawn.clip===clip() && drawn.frame===frame() && drawn.part===part() && drawn.basis===state() && drawn.trial===trial;
  }
  const cv=$('Right');
  cv.onpointerdown=e=>{
    if(tab==='weights' && !busy && readyDrawing()){
      const v=nearestVertex(drawn.rpart,drawn.cam,pointOn(cv,e));
      if(v>=0){$('Vertex').value=v;invalidateProbeScan();redraw();}return;
    }
    if(!picking || busy || !readyDrawing())return;
    const q=worldPoint(drawn.cam,pointOn(cv,e));
    try{
      if(picking==='driver'){
        drag={q,dx:number('DX'),dy:number('DY'),cam:drawn.cam};cv.setPointerCapture(e.pointerId);return;
      }
      if(picking==='target'){
        const p=points[$('Points').selectedIndex];
        p.target=toSpace(q,p.space,drawn.right);msg('已更新 '+p.label+' 的目标位置。');
      }else{
        const mark=drawn.rpart && pickSurface(drawn.rpart,...q);
        if(!mark){msg('请点击所选分片内能唯一定位的展开三角面。');return;}
        mark.bary=mark.bary.map(v=>Math.max(0,v));
        const sum=mark.bary.reduce((a,b)=>a+b);mark.bary=mark.bary.map(v=>v/sum);
        if(picking==='guide'){
          const list=guideMarks.get(part()) || [];
          const name=val('GuideName').trim() || '标记 '+(list.length+1);
          list.push({part:part(),mark,label:name});guideMarks.set(part(),list);
          $('GuideName').value='';$('PopGuide').disabled=false;msg('已标记 '+name+'。');
        }else addConstraint(drawn.right,{part:part(),mark},q);
      }
      picking=null;redraw();
    }catch(error){msg(error.message);}
  };
  cv.onpointermove=e=>{
    if(!drag)return;const xy=worldPoint(drag.cam,pointOn(cv,e));
    $('DX').value=(drag.dx+xy[0]-drag.q[0]).toFixed(3);$('DY').value=(drag.dy+xy[1]-drag.q[1]).toFixed(3);
  };
  cv.onpointerup=()=>{if(drag){drag=null;picking=null;$('Solve').click();}};
  cv.onpointercancel=()=>{if(drag){$('DX').value=drag.dx;$('DY').value=drag.dy;}drag=null;picking=null;};
  async function stageSwap(value){
    const d=state(),swaps={...d.swaps};
    const prior=swaps[part()];
    if(prior && prior.clip!==clip())throw Error('此片已设在 '+prior.clip+'。可先切到该动作删除原换片。');
    if(value)swaps[part()]=value;else delete swaps[part()];
    return stage({...d,swaps},{},frames(),value?short(part())+' → '+(value.custom?'补画轮廓':short(value.donor))+' · '+value.clip+' F'+value.frames.join('–'):'已预览恢复原片。');
  }
  wrap('Swap',async(_,v)=>{const r=await send('swap',{donor:val('Donor')});if(v())await stageSwap(r.value);});
  wrap('ClearSwap',()=>stageSwap(null));
  async function exportGuide({name,f,time,p,path,marks=[],seam,depth='',overlap=''},valid){
    const d=state(),data=await h.sample(name,time,d);
    if(!valid())return;
    const src=data.rows.find(r=>r.name===p.name);
    if(frameGeometry(src).state!=='expanded')throw Error('这帧的目标分片隐藏或缩退，请选展开帧。');
    const size=512,focus=[src],known=seam?.points.filter(item=>item.measure) || [];
    if(known.length)focus.push({xy:known.flatMap(({measure:m})=>[...m.actual,...m.expected,...m.reference])});
    const cam=h.fit(focus,size,size);
    cam.x=size/2+(cam.x-size/2)*.8;cam.y=size/2+(cam.y-size/2)*.8;cam.s*=.8;
    const local=canvas(size,size),context=canvas(size,size),annotated=canvas(size,size);
    h.render(local,[src],cam);h.render(context,data.rows,cam);
    annotated.getContext('2d').drawImage(context,0,0);outline(annotated,src,cam,'#65d7ca');
    drawChain(annotated,data,cam,path,'#86dacf');
    const landmarks=Object.create(null);
    for(const mark of marks){
      const xy=materialXY(data,mark);
      if(!xy)throw Error('标记 '+mark.label+' 所在的三角面在本帧缩退。可切回展开帧或撤去该标记。');
      let key=mark.label;
      for(let suffix=2;Object.hasOwn(landmarks,key);suffix++)key=mark.label+' ('+suffix+')';
      landmarks[key]=xy;plot(annotated,cam,xy,key,'#ffd78f');
    }
    if(seam){
      drawSeams(annotated,cam,seam.points);
      seam.points.forEach(({label,measure:m},i)=>{
        if(m)for(const [kind,xy] of [['A',m.actual],['B',m.reference],['目标',m.expected]])landmarks[(i+1)+' '+label+' '+kind]=xy;
      });
    }
    const marked=Object.keys(landmarks);
    const prompt=['为 '+name+' 第 '+f+' 帧的 '+describe(p)+' 补画。',
      '沿用 context.png 中的镜头方向、姿势和图层关系。',depth && '视角要求：'+depth+'。',overlap && '遮挡要求：'+overlap+'。',
      seam?'按 guide.png 中同号的 A（当前接点）、B（参照片）和 ×（接缝目标）对齐，编号和名称见 pose.json。':
      marked.length && '请与 guide.png 中的 '+marked.join('、')+' 对齐。',
      '颜色、线宽和光向取自 part.png 与 context.png。输出同位置的 512×512 透明 PNG，只画目标分片，补全被遮挡的边缘。'].filter(Boolean).join('');
    const images=Object.fromEntries([['part',local],['context',context],['guide',annotated]].map(([k,c])=>[k,c.toDataURL().split(',')[1]]));
    const resp=await fetch('motion',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({op:'guide',draft:d,
      clip:name,part:p.name,frame:f,chain:path,landmarks,seams:seam,registration:{...cam,width:size,height:size},depth,overlap,prompt,images})});
    if(!resp.ok)throw Error((await resp.json()).error);
    const blob=await resp.blob();if(valid())h.saveBlob(blob,name+'-F'+f+'-'+short(p.name)+'-补画.zip');
  }
  async function guide(valid){
    const f=frame();
    await exportGuide({name:clip(),f,time:Math.min(f/info.sampleRate,info.duration),p:parts.get(part()),
      path:bonePath(val('Root'),val('End')),marks:guideMarks.get(part()),depth:val('Depth').trim(),overlap:val('Overlap').trim()},valid);
    if(valid())msg('已导出姿势参照、透明原片、上下文和提示词。');
  }
  wrap('Guide',(_,v)=>guide(v));
  $('Import').onclick=()=>$('PNG').click();
  wrap('PNG',async(_,valid)=>{
    const file=$('PNG').files[0];$('PNG').value='';if(!file)return;
    const reg=await send('registration',{frame:frame()});
    const bitmap=await createImageBitmap(file);const {width,height}=bitmap;
    if(width!==reg.camera.width || height!==reg.camera.height){bitmap.close();throw Error('画布尺寸与导出的姿势参照不同。');}
    const cv=canvas(width,height),ctx=cv.getContext('2d',{willReadFrequently:true});ctx.drawImage(bitmap,0,0);bitmap.close();
    const pixels=ctx.getImageData(0,0,width,height).data,alpha=Uint8Array.from({length:width*height},(_,i)=>pixels[i*4+3]);
    const {uv,tr}=alphaContourMesh(alpha,width,height,8,'normal');
    if(!valid())return;
    const r=await send('custom',{frame:frame(),registration:reg.camera,uv,triangles:tr,png:cv.toDataURL().split(',')[1]});
    if(valid())await stageSwap(r.value);
  },'onchange');
  wrap('Apply',async()=>{
    if(!trial || trial.basis!==state() || trial.blocked.length)return;
    const next=trial.next;await h.api('validate',next);
    if(!dialog.open || !trial || trial.next!==next || trial.basis!==state())return;
    h.commit(next);lastApply=next;resetTrial(true);refreshPart();await origin();await draw();msg('已应用到草稿，可整次撤销。');
  });
  wrap('Undo',async()=>{if(lastApply===state()){await h.undo();lastApply=null;resetTrial(true);refreshPart();await origin();await draw();msg('已撤销本次动作编辑。');}});
  wrap('Discard',async()=>{resetTrial(true);await draw();msg('已放弃这次预览。');});
  wrap('Choose',async()=>{const a=await h.api('project-choose',{kind:'bundle'});if(a.path)$('Path').value=a.path;});
  wrap('Register',async()=>{await send('register',{path:val('Path')});originals.clear();resetTrial(true);await origin();$('Source').value='game';await draw();msg('已登记参照及原包指纹。');});
  wrap('Record',async()=>{await send('verdict',{status:val('Verdict'),note:val('Note')});await origin();msg('已记录这个动作版本的验收意见。');});
  wrap('Native',async()=>{
    const [a,b]=frames(),rate=info.sampleRate,sw=state().swaps?.[part()],range=sw?.clip===clip()?sw.frames:[a,b];
    const set=new Set([frame(),Math.max(0,range[0]-1),range[0],range[1],Math.min(end(),range[1]+1),trace?.worstFrame]);
    const samples=[...set].filter(Number.isFinite).map(f=>({clip:clip(),time:Math.min(info.duration,f/rate)}));
    if(sw){const other=h.clips().find(c=>c!==clip());if(other)samples.push({clip:other,time:0});}
    stop();await h.native(samples);
  });
  $('Close').onclick=()=>dialog.close();dialog.onclose=()=>{if(suspended)return;resetTrial(true);++paintVersion;drawn=null;originals.clear();};
  $('Play').onclick=()=>{
    if(timer){stop();return;}
    const start=performance.now(),base=frame();label('Play','暂停');
    timer=setInterval(()=>{setFrame((base+Math.floor((performance.now()-start)*info.sampleRate/1000))%(end()+1));draw().catch(e=>{stop();msg(e.message);});},1000/Math.min(18,info.sampleRate));
  };
  for(const k of ['Frame','Scrub'])$(k).oninput=()=>{
    if(!info)return;
    stop();++epoch;picking=null;setFrame(number(k));redraw();
  };
  $('RefFrame').onchange=()=>{
    resetTrial();$('RefFrame').value=Math.max(+$('RefFrame').min,Math.min(+$('RefFrame').max,number('RefFrame') || 0));redraw();
  };
  $('RefClip').onchange=()=>{
    resetTrial();$('Variants').value='';refFrameBounds(number('RefFrame')).catch(e=>msg(e.message));
  };
  $('Zoom').onchange=redraw;
  for(const k of ['Depth','Overlap'])$(k).oninput=()=>guideNotes.set(part(),{depth:val('Depth'),overlap:val('Overlap')});
  for(const k of ['From','To','Strength','Mode','Relative','Donor','DX','DY','Driver','Rotate','Translate','Scale','Writable','RefEnd','Space']){
    $(k).onchange=()=>{resetTrial(true);redraw();};
  }
  $('Root').onchange=()=>{resetTrial(true);refreshEnd();matchReference();redraw();};
  $('End').onchange=()=>{resetTrial(true);matchReference();redraw();};
  $('RefRoot').onchange=()=>{resetTrial();refreshEnd(val('RefEnd'),true);redraw();};
  $('Part').onchange=()=>{resetTrial(true);if(part())selectPartChain(parts.get(part()));refreshPart();redraw();};
  $('Source').onchange=()=>{resetTrial(true);refreshPart();redraw();};
  $('Clip').onchange=()=>{resetTrial(true);setClip(clip(),0).catch(e=>msg(e.message));};
  dialog.querySelectorAll('[data-motion-tab]').forEach(b=>b.onclick=()=>tabTo(b.dataset.motionTab));
  return {resume(){
    const prior=suspended;suspended=null;
    if(!prior)return;
    if(prior===state()){dialog.showModal();syncButtons();redraw();$('ProbeHandoff').focus();}
    else {resetTrial(true);++paintVersion;drawn=null;originals.clear();}
  },async exportSeams(detail,check){
    const info=await h.prepare(detail.clip);check();
    const metadata=h.pose().parts.find(p=>p.name===detail.part) || state().props[detail.part] || state().marks[detail.part];
    const seam={baseline:detail.baseline,parts:detail.seamReport.pair.parts,points:detail.points};
    await exportGuide({name:detail.clip,f:Math.round(detail.time*info.sampleRate),time:detail.time,p:{...metadata,name:detail.part},
      path:[],seam},()=>{check();return true;});
  },async open(name,time,selected,bone){
    originals.clear();parts.clear();parents.clear();lastApply=null;tab='curve';info=await h.prepare(name);
    const pose=h.pose(),d=state();
    for(const p of pose.parts)parts.set(p.name,p);
    for(const [name,p] of Object.entries(d.props || {}))parts.set(name,{name,label:p.label,anchor:p.bone,kind:'attachment'});
    for(const [name,m] of Object.entries(d.marks || {})){
      const host=parts.get(m.source);if(host)parts.set(name,{name,label:m.label,anchor:host.anchor,influences:host.influences,kind:'surface'});
    }
    for(const b of pose.bones)parents.set(b.name,b.parent);
    const bones=[...parents.keys()],items=[...parts.values()];
    options('Clip',h.clips(),name);options('RefClip',h.clips(),name);
    const sample=await h.sample(name,time,d);
    const expanded=sample.rows.filter(r=>parts.has(r.name) && frameGeometry(r).state==='expanded');
    const visible=expanded.map(r=>parts.get(r.name));
    if(!bones.length)throw Error('当前模型缺少可编辑的骨架。');
    const target=parts.get(selected) || (!parents.has(bone) && (visible[0] || items[0]));
    options('Part',[['','仅编辑骨链'],...items.map(p=>[p.name,describe(p)])],target?.name || '');
    for(const k of ['Root','RefRoot'])options(k,bones);
    if(target && !parents.has(bone))selectPartChain(target);
    else {$('Root').value=parents.has(bone)?bone:bones[0];refreshEnd(val('Root'));}
    options('Relative',[['','世界坐标'],...bones],'');
    options('Space',[['','世界坐标'],...bones],'');
    options('Driver',[['','未指定'],...bones],'');
    dialog.showModal();$('Source').value='base';$('Zoom').checked=true;
    dialog.inert=true;
    try{await setClip(name,Math.round(time*info.sampleRate));await loadShelf();tabTo('curve');}
    finally{dialog.inert=false;}
  }};
}
