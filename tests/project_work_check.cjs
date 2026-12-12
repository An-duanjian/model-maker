const {chromium}=require(process.env.PLAYWRIGHT_CORE);
const assert=require('node:assert/strict');
const path=require('node:path');
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROME,args:['--enable-unsafe-swiftshader']});
  try {
    const page=await browser.newPage();
    const errors=[]; page.on('pageerror',e=>errors.push(e.message));
    const at=id=>page.locator('#'+id);
    await page.goto(process.env.EDITOR_URL+'#parts');
    await at('workMenu').click();
    await at('checkpointName').fill('网页检查点');
    await at('checkpointCreate').click();
    await page.waitForFunction(()=>document.querySelector('#checkpoints').selectedOptions[0]?.text==='网页检查点');
    await at('workClose').click();
    await at('partFamily').fill('近侧左臂');
    assert.equal(await page.locator('#assets option').count(),10);
    await at('partFamily').fill('');
    await at('partExpanded').check();
    await page.waitForFunction(()=>document.querySelectorAll('#assets option[value^="add_"]').length===3);
    await at('partExpanded').uncheck();
    await at('observe').click();
    await at('agentFile').setInputFiles(path.join(process.env.OUT_DIR,'old-proposal.json'));
    await page.waitForFunction(()=>!document.querySelector('#agentReview').hidden || document.querySelector('#agentStatus').textContent.includes('未接受'));
    assert(await at('agentReview').isVisible(),await at('agentStatus').innerText());
    await at('agentApply').click();
    await page.waitForFunction(()=>document.querySelector('#agentStatus').textContent.includes('已应用 Agent 提案'));
    await at('editSpace').click();
    assert(await at('undo').isEnabled());
    await at('workMenu').click();
    await at('checkpointRestore').click();
    await page.waitForFunction(()=>!document.querySelector('#workDialog').open);
    await at('workMenu').click();
    await at('workParent').fill(process.env.OUT_DIR);
    await at('workName').fill('网页另存');
    await at('workSaveAs').click();
    await page.waitForURL(url=>url.href!==process.env.EDITOR_URL+'#parts' && url.hash==='#parts',{timeout:90000});
    await page.waitForFunction(()=>document.querySelector('#project')?.textContent.includes('网页另存'));
    const info=await page.evaluate(async()=>await (await fetch('info')).json());
    assert.equal(info.work.name,'网页另存');
    const tool=label=>page.locator('#tools [data-field="'+label+'"]');
    const tab=mode=>page.locator('#tabs button[data-mode="'+mode+'"]').click();
    const savedDraft=async()=>{
      await Promise.all([page.waitForResponse(r=>r.url().endsWith('/save') && r.status()===200),at('save').click()]);
      await page.waitForFunction(()=>document.querySelector('#dirty').textContent.includes('已保存'));
      return await page.evaluate(async()=>await(await fetch('draft')).json());
    };
    const base=await page.evaluate(async()=>await(await fetch('draft')).json());
    await tab('np');
    await at('assets').selectOption('-4911885089049706581');
    await page.getByRole('button',{name:'打开动作 wait',exact:true}).click();
    const pair=await page.evaluate(async()=>{
      const c=await(await fetch('clip?id=wait')).json();
      const keys=Object.entries(c.channels).filter(([k,v])=>k.endsWith('/rotate/value') && v.times[0]===0);
      return keys.slice(0,2).map(([k])=>k);
    });
    assert.equal(pair.length,2);
    const chooseChannel=async k=>{
      await at('filter').fill(k.split('/')[0]);
      await page.locator('#boneTree button[data-channel="'+k+'"]').click();
    };
    await chooseChannel(pair[0]);
    await page.getByRole('button',{name:'固定到共用摄影表',exact:true}).click();
    await chooseChannel(pair[1]);
    await tool('同帧增量').fill('2');
    await page.getByRole('button',{name:'一起调整当前帧',exact:true}).click();
    const moved=await savedDraft();
    for(const k of pair) assert.notDeepEqual(moved.keys.wait[k],base.keys.wait?.[k]);
    await at('workMenu').click();
    await at('workCompareClip').click();
    await at('workPair').waitFor();
    await at('workRestoreClip').click();
    assert.deepEqual((await savedDraft()).keys,base.keys);
    await tab('mesh');
    const mid=await page.evaluate(async ids=>{
      for(const id of ids) {
        const m=await(await fetch('mesh?id='+id)).json();
        if(m.positions.length-(m.locked?.length || 0)>20) return id;
      }
    },Object.keys(info.meshes));
    await at('assets').selectOption(mid);
    await tool('框选软边（投影像素）').fill('8');
    await tool('框选软边（投影像素）').press('Tab');
    const box=await at('view').boundingBox();
    await page.keyboard.down('Shift');
    await page.mouse.move(box.x+3,box.y+3); await page.mouse.down();
    await page.mouse.move(box.x+box.width-3,box.y+box.height-3,{steps:5}); await page.mouse.up();
    await page.keyboard.up('Shift');
    await page.getByRole('button',{name:'清除顶点选择'}).waitFor();
    const xyz=tool('X');
    await xyz.fill(String(Number(await xyz.inputValue())+.01)); await xyz.press('Tab');
    const meshDraft=await savedDraft();
    assert(Object.keys(meshDraft.vertices[mid]).length>1);
    await at('undo').click(); assert.deepEqual((await savedDraft()).vertices,base.vertices);
    assert.deepEqual(errors,[]);
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});
