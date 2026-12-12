const { chromium } = require(process.env.PLAYWRIGHT_CORE);
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const out = process.env.OUT_DIR;
const f = JSON.parse(fs.readFileSync(path.join(out, 'fixture.json'), 'utf8'));
const report = { ok: false, pageErrors: [], checks: [] };
let page, browser;
const l = id => page.locator('#' + id);
const visible = loc => loc.waitFor({ state: 'visible' });

async function readyBone(bone) {
  await page.waitForFunction(b => {
    const r = document.querySelector('#boneReport');
    return r.dataset.bone === b && !r.hidden && !document.querySelector('#boneReportData').hidden;
  }, bone);
}
async function channel() {
  await page.locator('#tabs button[data-mode="bone"].active').waitFor();
  await visible(l('boneReportData'));
  await l('filter').fill(f.bone);
  await page.locator(`#boneTree button[data-channel="${f.token}"]`).click();
  await readyBone(f.bone);
}
async function chooseTreeBone(bone) {
  await l('filter').fill(bone);
  await page.locator(`#boneTree .bone-node[data-node="${bone}"] > summary`).click();
  await readyBone(bone);
}
const seek = (time=f.time) => l('time').evaluate((e, at) => {
  e.value = at;
  e.dispatchEvent(new Event('input', {bubbles:true}));
}, time);
async function showPreflight() {
  await l('preflight').click();
  await visible(l('preflightCompare'));
}
const samplingResponse = () => page.waitForResponse(r =>
  r.url().endsWith('/pose-compare') && r.request().method() === 'POST', { timeout: 120000 });
async function viewComparison() {
  await showPreflight();
  const response = samplingResponse();
  await l('preflightCompare').click();
  const result = await response;
  assert.equal(result.status(), 200, await result.text());
  await visible(l('poseCompareResult'));
  return result;
}

(async () => {
  browser = await chromium.launch({headless: true, executablePath: process.env.CHROME});
  page = await browser.newPage({viewport: {width: 1440, height: 1000}});
  page.setDefaultTimeout(35000);
  page.on('pageerror', e => report.pageErrors.push(e.message));
  let writes = [];
  page.on('request', r => {
    if (r.method() === 'POST' && /\/(save|build)$/.test(r.url())) writes.push(r.url());
  });
  await page.goto(process.env.EDITOR_URL + '#bone');
  await channel();
  if (!(await l('boneInfluence').evaluate(e => e.open))) await l('boneInfluenceTitle').click();
  const part = l('boneInfluenceList').locator(`[data-part="${f.part}"]`);
  await visible(part);
  assert.match(await part.textContent(), /直接权重/);
  await part.getByRole('button').click();
  await page.locator('#tabs button[data-mode="parts"].active').waitFor();
  await page.waitForFunction(n => document.querySelector('#assets').value === n, f.part);
  const partsTab = page.locator('#tabs button[data-mode="parts"]'), boneTab = page.locator('#tabs button[data-mode="bone"]');
  const control = page.locator('[data-field="控制此片的骨骼"]');
  const pose = await (await page.request.get(process.env.EDITOR_URL+'pose')).json();
  const draft = await (await page.request.get(process.env.EDITOR_URL+'draft')).json();
  const multi = pose.parts.find(p => !p.lock && !draft.hidden[p.name] && p.influences.length>1);
  const targetPart = multi?.name || f.part;
  await l('assets').selectOption(targetPart);
  const influence = multi?.influences[1] || await control.inputValue();
  await control.selectOption(influence);
  await seek(.8);
  for (const entry of [boneTab,page.getByRole('button',{name:'编辑此骨的动作',exact:true})]) {
    await entry.click(); await readyBone(influence);
    assert.equal(await l('clips').inputValue(),'wait');
    assert.equal(await l('time').inputValue(),'0.8');
    assert.match(await l('timecode').textContent(),/0\.800 s/);
    await partsTab.click();
    await page.waitForFunction(n => document.querySelector('#assets').value===n,targetPart);
    assert.equal(await control.inputValue(),influence); assert.equal(await l('time').inputValue(),'0.8');
  }
  report.navigation = {clip:'wait',time:.8,part:targetPart,bone:influence,topTab:true,inspector:true};
  report.checks.push('part, selected influence and exact pose survive both entry points and return');
  await boneTab.click();
  await channel();
  report.checks.push('direct influence and jump to part');

  await l('bonePolicyTitle').click();
  await l('bonePolicyClip').selectOption('eye_close');
  assert.equal(await l('clips').inputValue(), 'wait');
  assert.equal(await l('bonePolicyList').locator('[data-mode="whole"]').count(),
    f.report.actions.eye_close.filter(r => r.mode === 'whole').length);
  report.checks.push('per-action reasons without changing timeline selection');
  await chooseTreeBone(f.protected);
  assert.match(await l('title').textContent(), /只读/);
  await l('bonePolicyClip').selectOption('wait');
  assert.match(await l('bonePolicyList').textContent(), /受保护部件/);
  assert.equal(await page.locator('[data-field="关键帧值"]').count(), 0);
  await l('clips').selectOption('eye_close');
  await readyBone(f.protected);
  assert.equal(await l('time').inputValue(),'0');
  assert.equal(await l('bonePolicyClip').inputValue(), 'eye_close');
  await l('clips').selectOption('wait');
  await readyBone(f.protected);
  if (!(await l('boneInfluence').evaluate(e => e.open))) await l('boneInfluenceTitle').click();
  const locked = l('boneInfluenceList').locator(`[data-part="${f.lockedPart}"]`);
  assert.match(await locked.textContent(), /深度差|不可逆平面投影/);
  await page.screenshot({path: path.join(out, 'rig-inspector.png')});
  await channel();
  report.checks.push('read-only bone remains selected across actions');

  await seek();
  let response = await viewComparison();
  assert.equal(response.request().postDataJSON().time, f.time);
  assert.equal(await l('poseCompareResult').getAttribute('data-source'), f.source);
  assert.match(await l('poseCompareStatus').textContent(), /26\.25/);
  await l('poseCompareClose').click();
  report.checks.push('same-frame baseline with no draft mutation');

  await seek();
  const val = page.locator('[data-field="关键帧值"]');
  await val.fill(String(Number(await val.inputValue()) + 8));
  await val.press('Tab');
  await page.waitForFunction(() => document.querySelector('#dirty').textContent.includes('未保存'));
  await seek();
  response = await viewComparison();
  const json = await response.json();
  assert.equal(json.source, 'candidate');
  assert.equal(json.time, f.time);
  assert.equal(await l('poseCompareResult').getAttribute('data-sha256'), json.sha256);
  assert.match(await l('poseCompareMetrics').textContent(), /配对顶点.*偏差/);
  assert.match(await l('poseCompareBone').textContent(), /黄色.*投影 X 轴角/);
  for (const id of ['poseCompareEditor', 'poseCompareNative']) {
    const count = await l(id).evaluate(cv => cv.getContext('2d')
      .getImageData(0, 0, cv.width, cv.height).data.filter((v, i) => i % 4 === 3 && v).length);
    assert.ok(count > 100, id + ' must show actual skinned art');
  }
  fs.writeFileSync(path.join(out, 'request.json'), JSON.stringify(response.request().postDataJSON()));
  fs.writeFileSync(path.join(out, 'native.json'), JSON.stringify(json));
  await l('poseCompareDialog').screenshot({path: path.join(out, 'same-frame.png')});
  report.checks.push('unsaved edits reach actual native candidate, shared camera and vertices');

  await l('poseCompareTime').fill('0.8965');
  assert.equal(await l('poseCompareResult').isHidden(), true);
  const next = samplingResponse();
  await l('poseCompareSample').click();
  const nextData = await (await next).json();
  await visible(l('poseCompareResult'));
  assert.equal(nextData.sha256, json.sha256);
  assert.equal(nextData.time, 0.8965);
  assert.notDeepEqual(nextData.bones, json.bones);
  await l('poseCompareClose').click();
  assert.match(await l('dirty').textContent(), /未保存/);
  assert.deepEqual(writes, []);
  assert.deepEqual(report.pageErrors, []);
  report.checks.push('repeat at fractional time and no save/build requests');
  report.ok = true;
})().catch(e => {
  report.failure = e.stack;
  console.error(e);
  process.exitCode = 1;
}).finally(async () => {
  if (!report.ok && page) await page.screenshot({path: path.join(out, 'failure.png')}).catch(() => {});
  if (browser) await browser.close();
  fs.writeFileSync(path.join(out, 'browser.json'), JSON.stringify(report, null, 2));
});
