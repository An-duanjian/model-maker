const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

module.exports = async function checkWorkflow(page,out) {
  const at = id => page.locator('#'+id), base = process.env.EDITOR_URL;
  const wait = (id,word) => page.waitForFunction(([id,w]) => document.getElementById(id).textContent.includes(w),[id,word]);
  const pose = await (await page.request.get(base+'pose')).json();
  const first = 'add_000000002054', second = 'add_000000002055', foot = 'add_000000002056';
  const original = await (await page.request.get(base+'draft')).json();
  const task = JSON.parse(fs.readFileSync(path.join(out,'task.json'),'utf8'));
  const results = {};
  async function saveDraft(d) {
    await page.evaluate(async d => {
      const current = await fetch('draft');
      const saved = await fetch('save',{method:'POST',headers:{'Content-Type':'application/json','If-Match':current.headers.get('ETag')},body:JSON.stringify(d)});
      if (!saved.ok) throw Error((await saved.json()).error);
    },d);
    await page.goto(base+'#parts'); await page.reload();
    await at('repairOpen').waitFor({state:'visible'});
  }
  async function repair() {
    await at('repairOpen').click(); await wait('repairStatus','依次点击');
  }
  async function restore(data) {
    await at('repairManifest').setInputFiles({name:'任务.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify(data))});
  }
  async function point(id,x,y) {
    const cv = at(id);
    await cv.scrollIntoViewIfNeeded();
    const box = await cv.boundingBox();
    await page.mouse.click(box.x+box.width*x,box.y+box.height*y);
  }
  async function pngData(w,h,color) {
    return Buffer.from(await page.evaluate(([w,h,color]) => {
      const cv=document.createElement('canvas'); cv.width=w; cv.height=h;
      const ctx=cv.getContext('2d'); ctx.fillStyle=color; ctx.fillRect(0,0,w,h); return cv.toDataURL().split(',')[1];
    },[w,h,color]),'base64');
  }
  async function galleryImages() {
    return at('repairTrialGrid').evaluate(g => [...g.querySelectorAll('canvas')].map(cv => cv.toDataURL()));
  }
  async function openFit() {
    await at('attachFitOpen').click(); await wait('attachFitStatus','分别在');
    await at('attachFitClip').selectOption('spell');
  }
  async function scan() {
    await at('attachFitScan').click(); await wait('attachFitStatus','已按偏移');
    return at('attachFitWorst').evaluate(el => [...el.children].map(b => ({time:+b.dataset.time,distance:+b.dataset.distance})));
  }
  const partsTab = page.locator('#tabs button[data-mode="parts"]'), boneTab = page.locator('#tabs button[data-mode="bone"]');
  await partsTab.click();
  const mark = original.marks.mark_static;
  for (const [part,bone] of [[first,original.props[first].bone],['mark_static',pose.parts.find(p => p.name===mark.source).anchor]]) {
    await at('assets').selectOption(part);
    await at('time').evaluate(e => {e.value = '0.8'; e.dispatchEvent(new Event('input',{bubbles:true}));});
    await boneTab.click();
    await page.waitForFunction(n => document.getElementById('boneReport').dataset.bone===n,bone);
    assert.equal(await at('clips').inputValue(),'wait'); assert.equal(await at('time').inputValue(),'0.8');
    await partsTab.click();
    await page.waitForFunction(n => document.getElementById('assets').value===n,part);
    assert.equal(await at('time').inputValue(),'0.8');
  }
  results.attachmentTabRoundTrip = {time:.8,parts:[first,'mark_static']};
  await repair();
  await at('repairTarget').selectOption(first);
  for (const p of [[.01,.01],[.05,.01],[.05,.05],[.01,.05]]) await point('repairCanvas',...p);
  await wait('repairCheckStatus','网格外');
  assert(await at('repairImport').isDisabled());
  const ref = page.waitForEvent('download'); await at('repairPack').click();
  assert((await ref).suggestedFilename().includes('仅作参考'));
  await at('repairDialog').screenshot({path:path.join(out,'invalid-region.png')});
  const legacy = {...task,schema:'model-maker.repair/1'}; delete legacy.dependencies; delete legacy.surface;
  await restore(legacy); await wait('repairStatus','已恢复');
  await restore({...task,project:'other'}); await wait('repairStatus','其他角色工程');
  await at('repairClose').click();
  const updated = structuredClone(original);
  const footBone = pose.bones.find(b => /joint_(ankle|foot)_[LR]$/i.test(b.name));
  assert(footBone,'expected a foot on 205420');
  updated.props[foot] = {...updated.props[first],bone:footBone.name,label:'脚部附件'};
  await saveDraft(updated); await repair();
  await restore(legacy); await wait('repairStatus','旧任务缺少');
  assert(await at('repairImport').isDisabled());
  await restore(task); await wait('repairStatus','局部依赖一致');
  await at('repairAlternatives').click(); await at('repairUsePose').waitFor({state:'visible'});
  const options = await at('repairOtherPose').locator('option').allTextContents();
  assert(options.some(t => t.includes('可回填')),options.join(' '));
  await at('repairUsePose').click(); await wait('repairStatus','网格对应关系');
  await restore(task); await wait('repairStatus','局部依赖一致');
  results.unrelatedDraftRestored = true; results.verifiedAlternativePoses = options.filter(t => t.includes('可回填')).length;
  const covered = structuredClone(updated);
  const centre = await page.evaluate(async ({pose,task,bone}) => {
    const {bonesAt} = await import('./render.js'), clip = await (await fetch('clip?id='+task.clip)).json();
    const m = bonesAt(pose,clip.tracks,task.time)[pose._idx[bone]];
    const x = task.polygon.reduce((a,p) => a+p[0],0)/task.polygon.length;
    const y = task.polygon.reduce((a,p) => a+p[1],0)/task.polygon.length;
    const dx = (x-task.camera.x)/task.camera.s-m[4], dy = (task.camera.y-y)/task.camera.s-m[5];
    const det = m[0]*m[3]-m[1]*m[2];
    return {x:(dx*m[3]-dy*m[1])/det,y:(m[0]*dy-m[2]*dx)/det};
  },{pose,task,bone:updated.props[first].bone});
  covered.props[second] = {...updated.props[first],...centre,scale:5,png:(await pngData(12,12,'#33cc55')).toString('base64')};
  await at('repairClose').click();
  await saveDraft(covered); await repair(); await restore(task); await wait('repairStatus','局部合成或遮挡');
  assert(!(await at('repairStatus').innerText()).includes('目标贴图')); assert(await at('repairImport').isDisabled());
  await at('repairView').selectOption('under');
  const paintedCover = await at('repairCanvas').evaluate(cv => cv.toDataURL());
  await at('repairFront').selectOption(second);
  assert.notEqual(await at('repairCanvas').evaluate(cv => cv.toDataURL()),paintedCover);
  assert(await at('repairRegister').isVisible() && await at('repairImport').isDisabled());
  await at('repairRegister').click(); await wait('repairStatus','已按当前草稿');
  const packing = page.waitForRequest(req => req.url().endsWith('/repair-pack'));
  const download = page.waitForEvent('download');
  await at('repairPack').click(); await download;
  const packed = (await packing).postDataJSON();
  assert.equal(packed.task.front,second);
  assert.notEqual(packed.images.under,packed.images.full);
  assert.equal(packed.task.dependencies.target,task.dependencies.target);
  assert.equal(packed.task.dependencies.under,task.dependencies.full);
  results.changedOcclusionDetected = true;
  await at('repairClose').click(); await saveDraft(updated); await repair(); await restore(task); await wait('repairStatus','局部依赖一致');
  // Submit two distinct full-size paintings, then switch between their actual UV transfers.
  const [w,h] = task.size;
  const files = await Promise.all(['#ff193e','#1673fc'].map(async (color,i) => ({
    name:i?'blue.png':'red.png',mimeType:'image/png',buffer:await pngData(w,h,color)})));
  const replies = [];
  const capture = r => { if (r.url().endsWith('/repair-transfer')) replies.push(r.json()); };
  page.on('response',capture);
  await at('repairFile').setInputFiles(files); await wait('repairStatus','blue.png · ');
  await page.waitForFunction(() => !document.getElementById('repairTrial').disabled);
  const [red,blue] = await Promise.all(replies); assert(red.pixels>0 && blue.pixels>0);
  assert.notEqual(red.value.png,blue.value.png);
  await at('repairTrial').click();
  await at('repairTrialArea').waitFor({state:'visible'});
  const blueFrames = await galleryImages(); assert.equal(blueFrames.length,6);
  await at('repairCandidate').selectOption('0');
  const redFrames = await galleryImages();
  assert(redFrames.some((v,i) => i%2 && v!==blueFrames[i]),'visible candidate difference');
  assert(redFrames.every((v,i) => i%2 || v===blueFrames[i]),'fixed original across switches');
  await at('repairTrialZoom').selectOption('part');
  const fullPart = await galleryImages();
  assert(fullPart.some((v,i) => !(i%2) && v!==redFrames[i]),'local repair framing differs from part framing');
  await at('repairTrialZoom').selectOption('patch');
  await at('repairCandidate').selectOption('-1');
  const source = await galleryImages(); assert(source.every((v,i) => !(i%2) || v===source[i-1]));
  assert(await at('repairApply').isDisabled()); assert(await at('undo').isDisabled());
  // Each incoming size mismatch gets its own A/B registration, which survives switching away.
  const large = await Promise.all(files.map(async (f,i) => ({...f,name:'large-'+f.name,buffer:await pngData(2*w,2*h,i?'#3abcd7':'#fa571c')})));
  await at('repairFile').setInputFiles(large);
  for (let i=0;i<2;i++) {
    await wait('repairAlignTitle',large[i].name);
    for (const [x,y] of task.cropAnchors) await point('repairRaw',(x+(i?1:-1))/w,y/h);
    await at('repairFit').click();
  }
  await at('repairAlignDialog').waitFor({state:'hidden'});
  const candidates = await at('repairCandidate').locator('option').allTextContents();
  const selection = await at('repairCandidate').inputValue(), aligned = await galleryImages();
  const painted = await at('repairCanvas').evaluate(cv => cv.toDataURL());
  for (const front of [foot,'',first]) {
    await at('repairFront').selectOption(front);
    assert.deepEqual(await at('repairCandidate').locator('option').allTextContents(),candidates);
    assert.equal(await at('repairCandidate').inputValue(),selection);
    assert.equal(await at('repairView').inputValue(),'result');
    assert.equal(await at('repairCanvas').evaluate(cv => cv.toDataURL()),painted);
    assert(await at('repairTrialArea').isVisible() && await at('repairApply').isEnabled());
    assert.deepEqual(await galleryImages(),aligned);
  }
  for (const index of ['2','3']) {
    await at('repairCandidate').selectOption(index); await at('repairAlign').click();
    assert(await at('repairFit').isEnabled()); await at('repairBack').click();
  }
  await at('repairCandidate').selectOption('1');
  const viewport = page.viewportSize();
  await page.setViewportSize({...viewport,height:2200});
  await at('repairTrialGrid').screenshot({path:path.join(out,'candidate-gallery.png')});
  await page.setViewportSize(viewport);
  await at('repairApply').click(); await at('save').click(); await wait('dirty','草稿已保存');
  const applied = await (await page.request.get(base+'draft')).json();
  assert.equal(applied[blue.section][task.target].png,blue.value.png); assert.deepEqual(applied.props[foot],updated.props[foot]);
  page.off('response',capture);
  results.frontSwitch = {candidates:candidates.length-1,registered:2,poses:aligned.length/2,selectionPreserved:true,exportedReferenceVerified:true};
  results.gallery = {poses:blueFrames.length/2,candidates:4,independentRegistrations:2,visibleChanges:redFrames.filter((v,i) => i%2 && v!==blueFrames[i]).length,selectedOnly:true};
  await repair(); await restore(task); await wait('repairStatus','需要重新对位');
  assert.match(await at('repairStatus').innerText(),/目标贴图/);
  assert(await at('repairImport').isDisabled());
  await at('repairRegister').click(); await wait('repairStatus','已按当前草稿');
  await at('repairFile').setInputFiles(files[0]);
  await at('repairAlignDialog').waitFor({state:'visible'});
  await at('repairBack').click(); await at('repairClose').click();
  results.changedTextureRequiresAlignment = true;
  // Both fixtures share the exact same shoulder matrix at first. Re-parent only A
  // and keep its pivot at the original world position in the baseline pose.
  updated.props[second] = {...updated.props[first],x:-2,label:'衣领接点'};
  await saveDraft(updated); await openFit();
  await at('attachFitMoving').selectOption(first); await at('attachFitReference').selectOption(second);
  await point('attachFitMovingCanvas',.50,.50); await point('attachFitReferenceCanvas',.51,.51);
  const good = await scan();
  assert(good[0].distance<1e-6,JSON.stringify(good));
  const pair = await (await page.request.get(base+'attachment-pins')).json();
  assert.deepEqual(pair.parts,{Moving:first,Reference:second});
  await at('attachFitClose').click();
  const wrong = await page.evaluate(async ({pose,prop}) => {
    const {bonesAt} = await import('./render.js');
    const track = await (await fetch('clip?id=wait')).json();
    const mats = bonesAt(pose,track.tracks,0), good = mats[pose._idx[prop.bone]];
    const bone = pose.bones.find(b => /joint_(wrist|hand)_R$/i.test(b.name));
    const m = mats[pose._idx[bone.name]], det=m[0]*m[3]-m[1]*m[2];
    const dx=good[0]*prop.x+good[1]*prop.y+good[4]-m[4], dy=good[2]*prop.x+good[3]*prop.y+good[5]-m[5];
    return {bone:bone.name,x:(dx*m[3]-dy*m[1])/det,y:(m[0]*dy-m[2]*dx)/det};
  },{pose,prop:updated.props[first]});
  Object.assign(updated.props[first],wrong);
  await saveDraft(updated); await openFit();
  await at('attachFitRestore').click(); await wait('attachFitStatus','已恢复两个');
  const bad = await scan();
  assert(bad[0].distance>1 && bad.every((v,i) => !i || v.distance<=bad[i-1].distance),JSON.stringify(bad));
  const stats = await at('attachFitStats').innerText();
  assert.match(stats,/不可见或网格退化/);
  await at('attachFitDialog').screenshot({path:path.join(out,'wrong-parent.png')});
  await at('attachFitNative').click(); await wait('posePartDetails','原生接点偏移');
  assert.equal(await at('poseCompareResult').getAttribute('data-clip'),'spell');
  assert.equal(+(await at('poseCompareResult').getAttribute('data-time')),bad[0].time);
  const native = Number((await at('posePartDetails').innerText()).match(/原生接点偏移 ([\d.]+)/)[1]);
  assert(native>1);
  await at('poseCompareClose').click(); await at('attachFitJump').click();
  await page.waitForFunction(time => Math.abs(+document.getElementById('time').value-time)<.001,bad[0].time);
  assert.equal(await at('clips').inputValue(),'spell');
  results.fit = {clip:'spell',stats,sameBoneMax:good[0].distance,wrongBone:wrong.bone,worst:bad[0],nativeAtWorst:native};
  fs.writeFileSync(path.join(out,'workflow.json'),JSON.stringify(results,null,2));
};
