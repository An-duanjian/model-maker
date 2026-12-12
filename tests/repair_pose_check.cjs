const { chromium } = require(process.env.PLAYWRIGHT_CORE);
const { execFileSync } = require('node:child_process');
const path = require('node:path');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const out = process.env.OUT_DIR;

(async () => {
  const browser = await chromium.launch({ headless:true, executablePath:process.env.CHROME });
  const page = await browser.newPage({viewport:{width:1440,height:950}});
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const at = id => page.locator('#' + id);
  const waitText = (id, str) => page.waitForFunction(([id,str]) => document.getElementById(id).textContent.includes(str), [id,str]);
  try {
    await page.goto(process.env.EDITOR_URL + '#parts');
    await at('repairOpen').waitFor({state:'visible'});
    await at('clips').selectOption('wait');
    await at('repairOpen').click();
    await waitText('repairStatus','依次点击');
    await at('repairTarget').selectOption('add_000000002054');
    await at('repairTarget').selectOption('mark_opacity');
    const name = await page.evaluate(async () => {
      const pose = await (await fetch('pose')).json();
      const clip = await (await fetch('clip?id=wait')).json();
      const {bonesAt,skinned} = await import('./render.js');
      const frames = skinned(pose,bonesAt(pose,clip.tracks,0));
      let best, area = 0;
      for (const [i,p] of pose.parts.entries()) {
        if (!p.inherit || p.name.endsWith('p167')) continue;
        const r = frames[i];
        for (let j=0;j<r.tr.length;j+=3) {
          const [a,b,c] = r.tr.slice(j,j+3).map(v => r.xy.slice(v*2,v*2+2));
          const cross = Math.abs((a[0]-c[0])*(b[1]-c[1])-(a[1]-c[1])*(b[0]-c[0]));
          if (cross > area) { best=p.name; area=cross; }
        }
      }
      return best;
    });
    await at('repairTarget').selectOption(name);
    await at('repairView').selectOption('target');
    const point = await at('repairCanvas').evaluate(cv => {
      const {width:w,height:h} = cv, pixels=cv.getContext('2d').getImageData(0,0,w,h).data;
      for (let y=12;y<h-12;y+=3) for (let x=12;x<w-12;x+=3) {
        if ([-10,0,10].every(dy => [-10,0,10].every(dx => pixels[4*((y+dy)*w+x+dx)+3]>240))) return [x,y];
      }
      throw Error('No opaque test patch on selected part');
    });
    const box = await at('repairCanvas').boundingBox();
    const [w,h] = await at('repairCanvas').evaluate(cv => [cv.width,cv.height]);
    async function clickPoint(dx,dy) {
      await page.mouse.click(box.x + (point[0]+dx)*box.width/w,box.y+(point[1]+dy)*box.height/h);
    }
    for(const [dx,dy] of [[-4,-4],[4,-4],[4,4],[-4,4]]) await clickPoint(dx,dy);
    await at('repairTool').selectOption('anchors');
    await clickPoint(-7,0); await clickPoint(7,0);
    await at('repairIntent').fill('沿两个接点补齐衣料');
    const download = page.waitForEvent('download');
    await at('repairPack').click();
    await (await download).saveAs(path.join(out,'repair.zip'));
    execFileSync('py',['-3.13','-B','-X','utf8','-c',[
      'from zipfile import ZipFile','from pathlib import Path','import sys, json, io',
      'from PIL import Image','p=Path(sys.argv[1])','z=ZipFile(p/"repair.zip")',
      'assert set(z.namelist())=={"任务.json","原图.png","蒙版.png","合成原貌.png","移开前件.png","标注.png","绘图要求.txt","绘图交接.json","手动上传.txt"}',
      'assert json.loads(z.read("绘图交接.json"))["mask"]=="蒙版.png"','(p/"task.json").write_bytes(z.read("任务.json"))',
      'original=z.read("原图.png")','(p/"original.png").write_bytes(original)',
      'im=Image.open(io.BytesIO(original)).convert("RGBA")','mask=Image.open(io.BytesIO(z.read("蒙版.png"))).convert("L")',
      'assert len(json.loads(z.read("任务.json"))["anchors"])==2',
      'im.paste((251,41,119,255), mask=mask)','im.save(p/"candidate.png")',
      'im.resize((im.width*2,im.height*2),Image.Resampling.NEAREST).save(p/"candidate-2x.png")',
    ].join('\n'),out]);
    await at('repairClose').click();
    await page.locator('#tabs button[data-mode="bone"]').click();
    await at('repairOpen').click();
    await waitText('repairStatus','依次点击');
    await at('repairManifest').setInputFiles(path.join(out,'task.json'));
    await waitText('repairStatus','已恢复');
    await at('repairFile').setInputFiles(path.join(out,'original.png'));
    await waitText('repairStatus','0 个贴图像素');
    assert(await at('repairApply').isDisabled());
    await at('repairFile').setInputFiles(path.join(out,'candidate.png'));
    await page.waitForFunction(() => !document.querySelector('#repairApply').disabled);
    await at('repairFile').setInputFiles(path.join(out,'candidate-2x.png'));
    await at('repairAlignDialog').waitFor({state:'visible'});
    const task = JSON.parse(fs.readFileSync(path.join(out,'task.json'),'utf8'));
    const rawBox = await at('repairRaw').boundingBox();
    for (const [x,y] of task.anchors) {
      await page.mouse.click(rawBox.x+(x-task.crop[0])*rawBox.width/task.size[0],
        rawBox.y+(y-task.crop[1])*rawBox.height/task.size[1]);
    }
    await at('repairFit').click();
    await page.waitForFunction(() => !document.querySelector('#repairApply').disabled);
    await at('repairDialog').screenshot({path:path.join(out,'repair-preview.png')});
    await at('repairTaskName').fill('衣边两种尺寸');
    await at('repairSaveSession').click();
    await waitText('repairStatus','已保存补画进度');
    await at('repairClose').click();
    await page.reload();
    await at('repairOpen').click();
    await waitText('repairStatus','依次点击');
    await at('repairResume').click();
    await waitText('repairStatus','已恢复 3 张候选');
    assert.equal(await at('repairCandidate').inputValue(),'2');
    assert(await at('repairApply').isEnabled());
    await at('repairApply').click();
    assert(await at('undo').isEnabled());
    await at('preflight').click(); await at('preflightCompare').click();
    await at('poseCompareResult').waitFor({state:'visible',timeout:120000});
    for(const [clip,time] of [['wait',0],['wait',.8],['spell',.1]]) {
      await at('poseCompareClip').selectOption(clip);
      await at('poseCompareTime').fill(String(time));
      await at('poseRemember').click();
    }
    await at('poseBatch').click();
    await page.waitForFunction(() => document.querySelectorAll('#poseSamples button').length===3,null,{timeout:120000});
    await page.locator('#poseSamples button').last().click();
    await at('poseFocus').selectOption('add_000000002054');
    assert.match(await at('posePartDetails').innerText(),/回读影响骨.*Texture2D/);
    assert.equal(await at('poseCompareResult').getAttribute('data-clip'),'spell');
    await at('poseCompareDialog').screenshot({path:path.join(out,'three-poses.png')});
    await at('poseCompareClose').click();
    if (await at('preflightClose').isVisible()) await at('preflightClose').click();
    await at('undo').click();
    await require('./repair_fit_check.cjs')(page,out);
    assert.deepEqual(errors,[]);
  } catch (e) {
    const statuses = await page.locator('#repairStatus,#repairCheckStatus,#attachFitStatus,#poseCompareStatus,#status').allTextContents();
    console.error(statuses,errors);
    throw e;
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode=1; });

