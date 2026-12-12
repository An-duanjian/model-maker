// Run against a disposable copy of the 205420 white-shawl work.
const {chromium}=require(process.env.PLAYWRIGHT_CORE);
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {execFileSync}=require('node:child_process');
const base=process.env.EDITOR_URL,out=process.env.OUT_DIR;
(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME,args:['--enable-unsafe-swiftshader']});
  const page=await browser.newPage({viewport:{width:1600,height:1060},acceptDownloads:true});
  const at=id=>page.locator('#'+id),m=id=>at('motion'+id),fit=id=>at('attachFit'+id);
  const tab=t=>page.locator('[data-motion-tab="'+t+'"]').click();
  const get=async route=>(await page.request.get(base+route)).json();
  const wait=(id,word)=>at(id).filter({hasText:word}).waitFor({timeout:90000});
  const errors=[],report={};
  page.on('pageerror',e=>errors.push(e.message));
  async function dl(button,file){
    const event=page.waitForEvent('download',{timeout:90000});
    await button.click();await (await event).saveAs(path.join(out,file));
  }
  function zip(file,member){
    return JSON.parse(execFileSync('py',['-3.13','-X','utf8','-c','import json,sys,zipfile; print(json.dumps(json.loads(zipfile.ZipFile(sys.argv[1]).read(sys.argv[2])), ensure_ascii=False))',path.join(out,file),member],{encoding:'utf8'}));
  }
  const openMotion=async()=>{
    await m('Open').click();await wait('motionRightLabel','F');await m('Dialog').waitFor();
    await page.waitForFunction(()=>!document.querySelector('#motionDialog').inert);
  };
  async function save(){
    const response=page.waitForResponse(r=>r.url()===base+'save' && r.request().method()==='POST');
    await at('save').click();assert((await response).ok());return get('draft');
  }
  async function choose(token){
    await at('filter').fill(token.split('/')[0]);await page.locator('#boneTree [data-channel="'+token+'"]').click();
    await at('filter').fill('');
  }
  async function sheetKey(token,k,add){
    await page.locator('#sheetLabels [data-channel="'+token+'"]').scrollIntoViewIfNeeded();
    const p=await at('sheet').evaluate((el,{token,k})=>{
      const z=JSON.parse(el.dataset.keyState),p=z.points.find(v=>v.token===token && v.k===k),r=el.getBoundingClientRect();
      return [r.left+p.x,r.top+p.y];
    },{token,k});
    if(add)await page.keyboard.down('Shift');
    await page.mouse.click(...p);if(add)await page.keyboard.up('Shift');
  }
  async function pin(side,which){
    const cv=fit(side+'Canvas');
    const q=await cv.evaluate((c,n)=>{
      const g=c.getContext('2d'),{width:w,height:h}=c,a=g.getImageData(0,0,w,h).data,pts=[];
      for(let y=15;y<h-15;y+=6)for(let x=15;x<w-15;x+=6){
        if([0,-3,3,-3*w,3*w].every(i=>a[4*(y*w+x+i)+3]>180))pts.push([x/w,y/h]);
      }
      if(!pts.length)throw Error('no painted pixels');
      return pts[Math.floor(pts.length*n)];
    },which);
    const b=await cv.boundingBox();await page.mouse.click(b.x+b.width*q[0],b.y+b.height*q[1]);
  }
  try{
    await page.goto(base+'#parts');
    const original=await get('draft');
    const pose=await get('pose'),part=suffix=>pose.parts.find(p=>p.name.endsWith('_'+suffix)).name;
    const hair=part('p026'),arm=part('p294'),shoulder=part('p293');
    await page.waitForFunction(s=>Array.from(document.querySelector('#assets').options).some(o=>o.value===s),hair);
    await at('assets').selectOption(hair);await openMotion();
    if(await m('Clip').inputValue()!=='wait'){await m('Clip').selectOption('wait');await wait('motionRightLabel','wait F0');}
    await tab('library');
    await m('Frame').fill('30');await m('Root').selectOption('b0495_joint_hairBack_L_A_a');await m('End').selectOption('b0592_joint_hairBack_L_A_f');
    await m('Shelf').locator('summary').click();
    const title=process.env.POSE_LABEL || '发束 F30 '+Date.now();await m('PoseName').fill(title);await m('PoseSave').click();await wait('motionStatus','已保存');
    await m('Frame').fill('8');await m('Amount').fill('50');await m('PosePreview').click();await wait('motionStatus','6 条可写通道');
    await m('Apply').click();await wait('motionStatus','已应用');
    report.pose=await m('PoseInfo').innerText();
    await tab('weights');await wait('motionWeights','%');
    report.weights=await m('Weights').innerText();assert(report.weights.split('%').length>3);
    const setRange=async val=>m('Angle').evaluate((el,v)=>{el.value=v;el.dispatchEvent(new Event('input'));},val);
    const before=await m('Right').evaluate(el=>el.toDataURL()),leftBefore=await m('Left').evaluate(el=>el.toDataURL());
    await setRange(12);await wait('motionRightLabel','12°');
    assert.notEqual(await m('Right').evaluate(el=>el.toDataURL()),before);
    assert.equal(await m('Left').evaluate(el=>el.toDataURL()),leftBefore);assert(await m('Native').isDisabled());
    await m('Zero').click();await wait('motionRightLabel','0°');assert.equal(await m('Right').evaluate(el=>el.toDataURL()),before);
    assert(await m('Apply').isDisabled());
    await m('From').fill('0');await m('To').fill('12');await m('ProbeScan').click();await wait('motionProbeResult','最大偏移');
    report.peak=await m('ProbeResult').innerText();assert.match(report.peak,/F8\b/);
    await m('Dialog').screenshot({path:path.join(out,'weights.png')});
    await m('Frame').fill('9');await m('ProbeHandoff').click();
    await at('agentProbeInfo').waitFor();await dl(at('downloadObservation'),'point.zip');
    await at('editSpace').click();await m('Dialog').waitFor();
    assert.equal(await m('Frame').inputValue(),'9');
    const model=zip('point.zip','model.json');
    assert.equal(model.vertexProbe.scan.worst.frame,8);assert.equal(model.vertexProbe.worstImage,'probe-worst.png');
    assert.equal(Object.keys(model.vertexProbe.directWeights).length,3);assert(model.vertexProbe.scan.worst.distance>0);
    report.vertex=model.vertexProbe;
    await m('Undo').click();await wait('motionStatus','已撤销');await m('Close').click();
    assert.deepEqual((await get('draft')).keys,original.keys);
    await page.reload();await m('Open').waitFor();await openMotion();await tab('library');
    if(await m('Shelf').getAttribute('open')===null)await m('Shelf').locator('summary').click();
    assert((await m('PoseList').innerText()).includes(title));await m('Close').click();
    await page.locator('#tabs [data-mode="bone"]').click();await at('clips').selectOption('spell');
    const left='b0397_joint_arm_L/rotate/value',right='b0407_joint_arm_R/rotate/value';
    await choose(left);await page.getByRole('button',{name:'固定到共用摄影表',exact:true}).click();
    await choose(right);await at('sheetMode').click();await at('crossSelect').click();
    await sheetKey(right,3,false);await sheetKey(left,3,true);await wait('curveReadout','2 轨 2 键');
    await at('crossOpen').click();await at('retimeDelta').fill('2');await wait('retimeResult','相邻键');assert(await at('retimeApply').isDisabled());
    await at('retimeDelta').fill('1');await at('retimeApply').click();await wait('status','同时调整 2 条轨道');
    const edited=await save();
    for(const tok of [left,right])assert(Math.abs(edited.keys.spell[tok][3][0]-4/30)<1e-6);
    fs.writeFileSync(path.join(out,'retimed.json'),JSON.stringify(edited.keys.spell));
    await at('undo').click();const undone=await save();assert.deepEqual(undone.keys,original.keys);
    report.retime={tracks:[left,right],from:3,to:4,collisionRejected:true,singleUndo:true};
    await choose(left);const axes=['x','y'].map(axis=>left.split('/')[0]+'/scale/'+axis);
    await page.locator('#sheetLabels [data-channel="'+axes[1]+'"]').scrollIntoViewIfNeeded();
    const box=await at('sheet').evaluate((el,tokens)=>{
      const {points}=JSON.parse(el.dataset.keyState),b=el.getBoundingClientRect();
      const pts=points.filter(p=>tokens.includes(p.token) && [2,3].includes(p.k));
      return [Math.min(...pts.map(p=>p.x))+b.x-2,Math.min(...pts.map(p=>p.y))+b.y-4,
        Math.max(...pts.map(p=>p.x))+b.x+2,Math.max(...pts.map(p=>p.y))+b.y+4];
    },axes);
    await page.mouse.move(box[0],box[1]);await page.mouse.down();await page.mouse.move(box[2],box[3],{steps:6});await page.mouse.up();
    await wait('curveReadout','2 轨 4 键');await at('crossOpen').click();
    await at('retimeFactor').fill('0.1');await wait('retimeResult','重叠');assert(await at('retimeApply').isDisabled());
    await at('retimeFactor').fill('2');await wait('retimeResult','F11');await at('retimeDialog').screenshot({path:path.join(out,'retime.png')});
    await at('retimeApply').click();await wait('status','同时调整 2 条轨道');
    const stretched=await save();
    for(const token of axes)assert.deepEqual(stretched.keys.spell[token].slice(2,4).map(x=>Math.round(x[0]*30)),[9,11]);
    report.retime.stretched={tracks:axes,from:[9,10],to:[9,11]};await at('undo').click();assert.deepEqual((await save()).keys,original.keys);
    await page.locator('#tabs [data-mode="parts"]').click();await at('clips').selectOption('wait');
    await at('assets').selectOption(arm);await fit('Open').click();await wait('attachFitStatus','分别在');
    await fit('Moving').selectOption(arm);await fit('Reference').selectOption(shoulder);
    for(const [i,label] of ['袖缘上','袖缘下'].entries()){
      if(i)await fit('Add').click();await fit('Name').fill(label);await fit('Name').press('Tab');
      await pin('Moving',i?.68:.27);await pin('Reference',i?.72:.31);
    }
    await fit('Clip').selectOption('spell');await fit('Scan').click();await wait('attachFitStatus','已按偏移');
    report.seams=await fit('Stats').innerText();
    assert(report.seams.includes('袖缘上') && report.seams.includes('袖缘下'));
    await fit('Dialog').screenshot({path:path.join(out,'seams.png')});
    await dl(fit('Guide'),'seams.zip');
    const guide=zip('seams.zip','pose.json');
    assert.equal(guide.seams.points.length,2);assert.equal(Object.keys(guide.landmarks).length,6);
    const posted=page.waitForResponse(r=>r.url()===base+'seam-review' && !!r.request().postDataJSON()?.scan?.nativeFrames,{timeout:120000});
    await fit('Native').click();await wait('posePartDetails','袖缘下');
    const response=await posted;assert(response.ok(),await response.text());
    const scan=response.request().postDataJSON().scan;
    assert(scan.nativeFrames.length>=2);assert(scan.nativeFrames.every(f=>f.points.length===2));
    assert(scan.nativeFrames.some(f=>f.points.some(p=>p.measure?.distance>0)));
    report.native={frames:scan.nativeFrames.map(f=>({clip:f.clip,time:f.time,distances:f.points.map(p=>p.measure?.distance)})),editor:scan.points};
    await at('poseCompareDialog').screenshot({path:path.join(out,'native.png')});
    await at('poseCompareClose').click();await fit('Close').click();
    await fit('Open').click();await wait('attachFitStatus','分别在');await fit('Restore').click();await wait('attachFitStatus','已恢复 2 对');
    assert.equal(await fit('Pair').locator('option').count(),2);await fit('Close').click();
    const full=await get('attachment-pins');
    const {parts,pins,baseline}=full;
    const storePins=data=>page.evaluate(async pins=>{
      const r=await fetch('attachment-pins',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(pins)});
      if(!r.ok)throw Error((await r.json()).error);
    },data);
    await storePins({parts,pins,baseline});
    await fit('Open').click();await wait('attachFitStatus','分别在');await fit('Restore').click();await wait('attachFitStatus','已恢复两个');
    assert.equal(await fit('Pair').locator('option').count(),1);await fit('Close').click();
    await storePins(full);
    report.legacyUI=true;report.poseName=title;assert.deepEqual(errors,[]);
    fs.writeFileSync(path.join(out,'detail.json'),JSON.stringify(report,null,2));console.log('Pose, weight inspection, retime and multi-point seam workflow passed.');
  }catch(e){
    console.error('UI status',await page.locator('#status,#motionStatus,#motionProbeResult,#attachFitStatus,#poseCompareStatus,#curveReadout,#retimeResult').allTextContents(),errors);
    throw e;
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});

