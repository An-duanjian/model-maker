// Open a disposable 205420 work in EDITOR_URL. Exercises both UI entry points and the actual observation format.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const {chromium} = require(process.env.PLAYWRIGHT_CORE);

async function main() {
  const base = process.env.EDITOR_URL;
  const out = fs.mkdtempSync(path.join(process.env.OUT_DIR,'workspace-ui-'));
  const browser = await chromium.launch({executablePath:process.env.CHROME, args:['--enable-unsafe-swiftshader']});
  const page = await browser.newPage({viewport:{width:1440,height:900},acceptDownloads:true});
  const errors = [];
  const bookmark = action => page.request.post(base + 'pose-bookmarks', {
    data:{clip:'wait',time:.8,action}, headers:{Origin:new URL(base).origin},
  });
  let addedBookmark = false;
  page.on('pageerror', error => errors.push(error.message));
  const at = id => page.locator('#' + id);
  const ready = () => page.waitForFunction(() => !document.querySelector('#downloadObservation').disabled);
  const snap = file => page.screenshot({path:path.join(out,file)});
  const family = page.locator('#tools [data-field="所属衣件"]');
  const manual = () => page.evaluate(() => {
    const value = id => document.getElementById(id).value;
    return {part:value('assets'),clip:value('clips'),time:value('time'),filter:value('filter'),
      camera:JSON.parse(document.getElementById('view').dataset.viewport).camera};
  });
  const checkWidth = async () => assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  try {
    await page.goto(base + '#parts');
    await page.waitForFunction(() => !document.getElementById('observe').disabled);
    const data = await (await page.request.get(base+'pose')).json();
    const part = data.parts.find(p => p.name.endsWith('_p294'));
    const prior = await (await page.request.get(base+'draft')).json();
    await at('clips').selectOption('wait');
    await at('assets').selectOption(part.name);
    await at('time').evaluate(el => {el.value=.8; el.dispatchEvent(new Event('input'));});
    await page.waitForFunction(() => document.querySelector('#timecode').textContent.startsWith('0.80'));
    await snap('workspace-edit.png');
    const savedFamily = await family.inputValue();
    await at('filter').fill('p294');
    await family.fill('右栏与协作区联调');
    await family.press('Tab');
    await at('dirty').filter({hasText:'未保存'}).waitFor();
    await page.locator('#tools').getByRole('button',{name:'放大选中部件'}).click();
    await page.waitForFunction(() => JSON.parse(document.querySelector('#view').dataset.viewport).camera);
    const before = await manual();
    assert.deepEqual([before.clip,before.time,before.part],['wait','0.8',part.name]);
    await at('observe').click();
    await ready();
    assert(await at('editorMain').isHidden() && await at('save').isHidden());
    assert.equal(await at('agentPart').inputValue(),part.name);
    assert.equal(await at('agentFrame').inputValue(),'24');
    await snap('workspace-agent.png');
    await at('agentQuery').fill('p293');
    assert.equal(await at('agentPart').locator('option').count(),3);
    assert.equal(await at('agentPart').inputValue(),part.name);
    await at('agentQuery').fill(part.anchor);
    assert(await at('agentBone').locator('option').count() <= 3);
    await at('agentQuery').fill('');
    await at('agentClip').selectOption('spell');
    await at('agentFrame').fill('99999');
    await at('agentCaption').filter({hasText:'请输入'}).waitFor();
    assert(await at('downloadObservation').isDisabled());
    await at('agentFrame').fill('9');
    await at('agentBone').selectOption(part.anchor);
    await at('agentFocus').check();
    await ready();
    const file = path.join(out,'workspace-selection.zip');
    const dl = page.waitForEvent('download');
    await at('downloadObservation').click();
    await (await dl).saveAs(file);
    const read = 'import json,sys,zipfile;print(json.dumps(json.loads(zipfile.ZipFile(sys.argv[1]).read("model.json")),ensure_ascii=False))';
    const model = JSON.parse(execFileSync('py',['-3.13','-X','utf8','-c',read,file],{encoding:'utf8',maxBuffer:8*1024*1024}));
    assert.deepEqual(model.clips.map(c=>c.id),['spell']);
    assert.deepEqual([model.view.time,model.view.part,model.view.scope,model.view.bone],[.3,part.name,'selection',part.anchor]);
    const target = model.parts.find(p => p.id===part.name);
    assert.equal(target.family,'右栏与协作区联调');
    assert(target.canHide && model.parts.length < data.parts.length);
    assert.deepEqual((await (await page.request.get(base+'draft')).json()),prior);
    await page.goBack();
    await at('editorMain').waitFor();
    assert.deepEqual(await manual(),before);
    await page.goForward();
    await ready();
    assert.equal(await at('agentFrame').inputValue(),'9');

    const marks = await (await page.request.get(base+'pose-bookmarks')).json();
    if (!marks.some(view => view.clip === 'wait' && view.time === .8)) {
      assert((await bookmark('add')).ok());
      addedBookmark = true;
    }
    const opsFile = path.join(out,'workspace-operations.json'), proposal = path.join(out,'workspace-proposal.json');
    fs.writeFileSync(opsFile,JSON.stringify([{op:'part.visibility',part:part.name,hidden:true}]));
    execFileSync('py',['-3.13','-B','-X','utf8',path.resolve(__dirname,'../battle_assets/model_observe.py'),
      file,'plan',opsFile,proposal,'--summary','检查左上臂分片与相邻衣袖的遮挡'],{encoding:'utf8'});
    const review = async () => {
      await at('agentFile').setInputFiles(proposal);
      await at('agentReview').waitFor();
      assert(await at('agentApply').isEnabled());
    };
    await review();
    assert.equal(target.frameState,'degenerate');
    await at('agentView').filter({hasText:'观察部件在本帧收起 · 全身'}).waitFor();
    await at('agentPose').selectOption({label:'wait · 0.800 s'});
    await at('agentView').filter({hasText:'局部 · p294'}).waitFor();
    const closeup = await at('agentBefore').evaluate(el=>el.toDataURL());
    await snap('workspace-review.png');
    await at('agentReviewFocus').uncheck();
    await at('agentView').filter({hasText:'全身'}).waitFor();
    assert.notEqual(await at('agentBefore').evaluate(el=>el.toDataURL()),closeup);
    await at('editSpace').click();
    assert.deepEqual(await manual(),before);
    await at('observe').click();
    assert(await at('agentReview').isVisible());
    await at('agentClose').click();
    assert(await at('agentObservation').isVisible() && await at('agentReview').isHidden());
    await review();
    await at('agentApply').click();
    await at('agentStatus').filter({hasText:'已应用'}).waitFor();
    await at('editSpace').click();
    await at('undo').click();
    assert.equal(await family.inputValue(),'右栏与协作区联调');
    await at('undo').click();
    assert.equal(await family.inputValue(),savedFamily);
    assert.deepEqual((await (await page.request.get(base+'draft')).json()),prior);
    await at('observe').click();
    await at('agentSync').click();
    await ready();
    assert.equal(await at('agentClip').inputValue(),'wait');
    await review();
    await at('editSpace').click();
    await family.fill('提案依赖重新检查');
    await family.press('Tab');
    await at('observe').click();
    await at('agentStatus').filter({hasText:'草稿已变化'}).waitFor();
    assert(await at('agentReview').isHidden() && await at('agentApply').isDisabled());
    await at('editSpace').click();
    await at('undo').click();
    await at('nativeReview').click();
    await at('poseCompareResult').waitFor({timeout:120000});
    assert.equal(await at('poseCompareResult').getAttribute('data-clip'),'wait');
    await at('poseCompareClose').click();
    await at('observe').click();
    await ready();
    await page.reload();
    await at('agentWorkspace').waitFor();
    await ready();
    assert.equal(await at('observe').getAttribute('aria-current'),'page');

    await page.setViewportSize({width:390,height:844});
    await checkWidth();
    await at('editSpace').click();
    await checkWidth();
    assert(await at('assetBrowser').isHidden() && await at('properties').isHidden());
    await at('mobileAssets').click();
    await at('assets').selectOption(part.name);
    await at('mobileProps').click();
    await family.waitFor();
    assert(await at('assetBrowser').isHidden());
    await at('mobileProps').click();
    await snap('workspace-mobile.png');
    await at('compactMode').selectOption('bone');
    await page.locator('#boneTree [data-channel]').first().waitFor();
    await checkWidth();
    await at('observe').click();
    await ready();
    await checkWidth();
    assert(await at('agentBone').inputValue());
    assert.deepEqual(errors,[]);
    console.log('Desktop and 390px workflows, independent camera/clock, scoped ZIP, staged proposal, undo and deep link passed.');
  } finally {
    try { if (addedBookmark) assert((await bookmark('remove')).ok()); }
    finally { await browser.close(); }
  }
}

main().catch(error => {console.error(error);process.exitCode=1;});

