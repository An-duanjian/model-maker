// Browser regression for the 205420 white-shawl fixture in a disposable studio.
const {chromium}=require(process.env.PLAYWRIGHT_CORE);
const assert=require('node:assert/strict');
const path=require('node:path');
const fs=require('node:fs');
const {execFileSync}=require('node:child_process');

(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME,args:['--enable-unsafe-swiftshader']});
  const page=await browser.newPage({acceptDownloads:true,viewport:{width:1440,height:1000}});
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  const ui=id=>page.locator('#motion'+id);
  const tab=name=>page.locator('[data-motion-tab="'+name+'"]').click();
  const message=s=>ui('Status').filter({hasText:s}).waitFor();
  const report={};
  const partId=(element,suffix)=>element.evaluate((el,s)=>Array.from(el.options).find(o=>o.value.endsWith(s)).value,suffix);
  async function renderPoint(){
    return page.evaluate(async()=>{
      const {skinned,bonesAt}=await import('./render.js');
      const {pickSurface}=await import('./surface_points.js');
      const pose=await (await fetch('pose')).json();
      const clip=await (await fetch('clip?id='+encodeURIComponent(document.querySelector('#motionClip').value))).json();
      const target=document.querySelector('#motionPart').value;
      const t=document.querySelector('#motionFrame').valueAsNumber/clip.sampleRate;
      const index=pose.parts.findIndex(p=>p.name===target);
      const row=skinned(pose,bonesAt(pose,clip.tracks,t))[index],xy=Array.from(row.xy);
      const xs=xy.filter((_,i)=>i%2===0),ys=xy.filter((_,i)=>i%2);
      const left=Math.min(...xs),right=Math.max(...xs),bottom=Math.min(...ys),top=Math.max(...ys);
      const cv=document.querySelector('#motionRight'),s=.8*Math.min((cv.width-30)/Math.max(1,right-left),(cv.height-30)/Math.max(1,top-bottom));
      let winner,area=0;
      for(let i=0;i<row.tr.length;i+=3){
        const [a,b,c]=Array.from(row.tr.slice(i,i+3),v=>xy.slice(2*v,2*v+2));
        const size=Math.abs((b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]));
        const x=(a[0]+b[0]+c[0])/3,y=(a[1]+b[1]+c[1])/3;
        if(size>area && pickSurface(row,x,y)){
          area=size;winner=[.5+s*(x-(right+left)/2)/cv.width,.5-s*(y-(top+bottom)/2)/cv.height];
        }
      }
      if(!winner)throw Error('No unique surface triangle on '+target);
      return winner;
    });
  }
  async function clickCanvas(q){
    const cv=ui('Right');await cv.scrollIntoViewIfNeeded();
    const box=await cv.boundingBox();await page.mouse.click(box.x+q[0]*box.width,box.y+q[1]*box.height);
  }
  async function guide(file){
    const download=page.waitForEvent('download');
    await ui('Guide').click();await (await download).saveAs(path.join(process.env.OUT_DIR,file));
  }
  try{
    await page.goto(process.env.EDITOR_URL+'#parts');
    const assets=page.locator('#assets');
    await page.waitForFunction(()=>Array.from(document.querySelector('#assets').options).some(o=>o.value.endsWith('_p294')));
    const arm=await partId(assets,'_p294');
    await assets.selectOption(arm);await ui('Open').click();await ui('Dialog').waitFor();
    await ui('RightLabel').filter({hasText:'F'}).waitFor();
    assert.equal(await ui('Part').inputValue(),arm);
    assert.equal(await ui('End').inputValue(),'b0397_joint_arm_L');
    assert.equal(await ui('Root').inputValue(),'b0397_joint_arm_L');
    await ui('Clip').selectOption('spell');await ui('RightLabel').filter({hasText:'spell F0'}).waitFor();
    await ui('Frame').fill('8');await ui('RightLabel').filter({hasText:'spell F8'}).waitFor();
    await tab('swap');await page.locator('[data-motion-panel="swap"] summary').click();
    await guide('arm-guide.zip');
    const q=await renderPoint();
    await ui('GuideName').fill('衣袖边缘');await ui('AddGuide').click();await clickCanvas(q);await message('已标记');
    await ui('Depth').fill('沿用该帧的镜头');await ui('Overlap').fill('袖缘覆盖内衬');await guide('arm-marked.zip');
    await tab('ik');await ui('Root').selectOption('b0087_joint_shoulder_L_All');await ui('From').fill('8');await ui('To').fill('8');
    await ui('PointName').fill('袖缘');await ui('AddSurface').click();await clickCanvas(q);await message('已记录');
    await ui('MovePoint').click();await clickCanvas([q[0]+.015,q[1]-.01]);await message('已更新');
    await ui('PointName').fill('旋转中心');await ui('AddBone').click();await message('已记录 旋转中心');
    await ui('Solve').click();await message('最大接点残差');
    report.armSolve=await ui('Status').innerText();
    assert(report.armSolve.includes('袖缘') && report.armSolve.includes('旋转中心'));
    assert(await ui('Apply').isEnabled());
    await ui('Dialog').screenshot({path:path.join(process.env.OUT_DIR,'arm-workbench.png')});
    await ui('Apply').click();await message('已应用');
    await ui('Undo').click();await message('已撤销');
    const hair=await partId(ui('Part'),'_p026');
    await ui('Part').selectOption(hair);
    assert.equal(await ui('Points').locator('option').count(),2);
    await tab('library');await ui('Root').selectOption('b0495_joint_hairBack_L_A_a');
    await ui('End').selectOption('b0592_joint_hairBack_L_A_f');
    await ui('RefClip').selectOption('wait');await ui('RefFrame').fill('30');await ui('RefFrame').press('Tab');
    await ui('LeftLabel').filter({hasText:'wait F30'}).waitFor();
    await ui('Borrow').click();await message('条可写通道');
    report.hairBorrow=await ui('Status').innerText();assert(report.hairBorrow.includes('6 条可写通道'));
    await ui('Discard').click();await message('已放弃');
    await tab('swap');await guide('hair-guide.zip');
    report.guides=JSON.parse(execFileSync('py',['-3.13','-B','-X','utf8','-c',[
      'import sys,json,io', 'from pathlib import Path', 'from PIL import Image', 'from zipfile import ZipFile',
      'root=Path(sys.argv[1]); result={}',
      'for name,part,n in [("arm-guide","p294",0),("arm-marked","p294",1),("hair-guide","p026",0)]:',
      ' with ZipFile(root/(name+".zip")) as z:',
      '  assert set(z.namelist())=={"guide.png","context.png","part.png","pose.json","提示词.txt"}',
      '  meta=json.loads(z.read("pose.json")); prompt=z.read("提示词.txt").decode()',
      '  assert meta["part"].endswith(part) and len(meta["landmarks"])==n and meta["frame"]==8 and meta["clip"]=="spell"',
      '  assert ("袖缘覆盖内衬" in prompt)==bool(n) and meta["overlap"]==("袖缘覆盖内衬" if n else "")',
      '  assert meta["depth"]==("沿用该帧的镜头" if n else "") and meta["chain"]',
      '  if n: assert "衣袖边缘" in prompt and "衣袖边缘" in meta["landmarks"]',
      '  for k in ["part","context","guide"]:',
      '   im=Image.open(io.BytesIO(z.read(k+".png"))).convert("RGBA"); assert im.size==(512,512) and im.getchannel("A").getbbox()',
      '   if k=="part": assert im.getchannel("A").getextrema()[0]==0',
      '  result[name]={"part":part,"markers":n,"chain":len(meta["chain"])}',
      'print(json.dumps(result))'].join('\n'),process.env.OUT_DIR],{encoding:'utf8'}));
    await tab('ik');await ui('Clip').selectOption('wait');await ui('RightLabel').filter({hasText:'wait F0'}).waitFor();
    assert.equal(await ui('Points').locator('option').count(),0);
    const tip=await ui('End').inputValue();await ui('Part').selectOption('');
    assert(await ui('AddSurface').isDisabled());assert.equal(await ui('End').inputValue(),tip);
    await ui('PointName').fill('骨点');await ui('AddBone').click();await message('已记录 骨点');
    report.boneOnly=tip;
    assert.deepEqual(errors,[]);
    fs.writeFileSync(path.join(process.env.OUT_DIR,'browser.json'),JSON.stringify(report,null,2));
    console.log(JSON.stringify(report));
  }catch(e){
    console.error('Workbench',await ui('Status').textContent(),errors);throw e;
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
