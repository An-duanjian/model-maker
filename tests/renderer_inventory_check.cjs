const {chromium}=require(process.env.PLAYWRIGHT_CORE);
const assert=require('node:assert/strict'),path=require('node:path');
(async()=>{
 const browser=await chromium.launch({executablePath:process.env.CHROME,args:['--enable-unsafe-swiftshader']});
 const page=await browser.newPage({viewport:{width:1440,height:900}}),errors=[];
 page.on('pageerror',e=>{errors.push(e.message);console.log(e.message)});
 const at=id=>page.locator('#'+id), shot=name=>page.screenshot({path:path.join(process.env.OUT_DIR,name+'.png')});
 try {
  await page.goto(process.env.EDITOR_URL+'#parts');
  await page.waitForFunction(()=>!document.querySelector('#observe').disabled);
  await at('capabilityOpen').click();await at('trackOpen').click();
  await page.waitForFunction(()=>document.querySelector('#trackList').options.length>0);
  await at('trackReason').selectOption({index:1});await shot('tracks');
  assert((await at('trackKeys').innerText()).length);
  await page.keyboard.press('Escape');await at('rendererOpen').click();await shot('renderer');
  await page.keyboard.press('Escape');await page.keyboard.press('Escape');
  await at('partScope').selectOption('repeat');await at('partWindow').press('Home');
  await page.getByRole('button',{name:'局部换图与渲染器…'}).click();
  await at('assetDownload').waitFor();await shot('tile');
  const png=Buffer.from((await at('assetDownload').getAttribute('href')).split(',')[1],'base64');
  await at('assetFile').setInputFiles({name:'tile.png',mimeType:'image/png',buffer:png});
  await at('assetApply').click();await at('assetDialog').waitFor({state:'hidden'});
  await at('undo').click();assert(await at('build').isDisabled());await at('redo').click();
  await at('save').click(); await page.waitForFunction(()=>document.querySelector('#dirty').textContent.includes('已保存'));
  await page.reload();await page.waitForFunction(()=>!document.querySelector('#observe').disabled);
  await at('build').click();await at('result').waitFor({timeout:90000});
  assert.match(await at('resultText').innerText(),/游戏运行 · 未验证/);await shot('export');
  assert.deepEqual(errors,[]);console.log('Browser checks passed');
 } catch(e){await shot('failure');console.log(await at('assetInfo').textContent(),await at('assetNote').textContent(),await at('status').textContent());throw e}
 finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
