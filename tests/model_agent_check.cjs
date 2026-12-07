const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const { readFileSync, writeFileSync } = require('node:fs');
const { join } = require('node:path');
const { chromium } = require(process.env.PLAYWRIGHT_CORE);
const dir = process.env.OUT_DIR;
const fixture = JSON.parse(readFileSync(join(dir, 'fixture.json'), 'utf8'));
const pw = require(process.env.PLAYWRIGHT_CORE + '/package.json');

async function main() {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME,
    headless: true,
    args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
  });
  const report = { ok: false, browser: pw.version, checks: {} };
  try {
    const page = await browser.newPage({
      acceptDownloads: true,
      viewport: { width: 1280, height: 900 },
    });
    const errors = [];
    const requests = [];
    page.on('pageerror', e => errors.push(String(e)));
    page.on('request', r => {
      if (r.method() === 'POST') requests.push(r.url().split('/').at(-1));
    });
    const expectText = (sel, text, timeout = 20000) =>
      page.waitForFunction(
        ([s, t]) => document.querySelector(s).textContent.includes(t),
        [sel, text],
        { timeout },
      );
    const atRoot = '#agentDialog';
    const open = async () => {
      await page.locator('#observe').click();
      await page.locator(atRoot + '[open]').waitFor();
    };
    const close = async () => {
      await page.locator('#agentClose').click();
      await page.locator(atRoot).waitFor({ state: 'hidden' });
    };
    const importFile = name => page.locator('#agentFile').setInputFiles(join(dir, name));
    const snap = async name => {
      const pending = page.waitForEvent('download', { timeout: 75000 });
      await page.locator('#downloadObservation').click();
      const out = join(dir, name + '.zip');
      await (await pending).saveAs(out);
      return out;
    };
    const plan = (snap, label, operations) => {
      const file = join(dir, label + '-operations.json');
      writeFileSync(file, JSON.stringify(operations));
      execFileSync(fixture.python, [
        '-B',
        '-X',
        'utf8',
        fixture.cli,
        snap,
        'plan',
        file,
        join(dir, label + '.json'),
        '--summary',
        '回归：新增 PNG 挂饰并检查差异',
      ]);
    };
    const edits = [
      { op: 'part.visibility', part: fixture.part, hidden: true },
      {
        op: 'attachment.add',
        label: 'QA Agent 挂饰',
        bone: fixture.bone,
        png: fixture.png,
        x: 150,
        y: 45,
        scale: 1.25,
      },
    ];
    await page.goto(process.env.EDITOR_URL + '#parts');
    await expectText('#dirty', '原始状态');
    await open();
    const first = await snap('first');
    plan(first, 'locked', [{ op: 'part.visibility', part: fixture.locked, hidden: true }]);
    await importFile('locked.json');
    await expectText('#agentStatus', '原始部件只读或不存在');
    assert(await page.locator('#agentApply').isDisabled());
    report.checks.readOnlyRejected = true;
    plan(first, 'wrong-op', [{ op: 'run', command: 'not allowed' }]);
    await importFile('wrong-op.json');
    await expectText('#agentStatus', '不支持的建模操作');
    plan(first, 'valid-first', edits);
    await importFile('valid-first.json');
    await page.locator('#agentReview').waitFor();
    assert.equal(await page.locator('#agentChanges li').count(), 2);
    const render = await page.evaluate(() =>
      ['agentBefore', 'agentAfter'].map(id => document.getElementById(id).toDataURL()),
    );
    assert(render[0] !== render[1], 'the candidate should visibly differ in the sampled pose');
    assert(render.every(r => r.length > 10000));
    await page.locator(atRoot).screenshot({ path: join(dir, 'review.png'), timeout: 15000 });
    await close();
    await expectText('#dirty', '原始状态');
    assert(await page.locator('#undo').isDisabled());
    report.checks.visualDiffAndCancel = true;
    // Returning to the same JSON by undo must not restore the snapshot's editing authority.
    await page.locator('#assets').selectOption(fixture.part);
    await page.getByRole('button', { name: '移除此部件', exact: true }).click();
    await page.locator('#undo').click();
    await expectText('#dirty', '原始状态');
    await open();
    assert(await page.locator('#agentPick').isDisabled());
    const second = await snap('second');
    await importFile('valid-first.json');
    await expectText('#agentStatus', '未使用此页最近的观察快照');
    assert(await page.locator('#agentApply').isDisabled());
    report.checks.staleAfterUndoAndResnapshot = true;
    plan(second, 'valid-second', edits);
    await importFile('valid-second.json');
    await page.locator('#agentReview').waitFor();
    await expectText('#dirty', '原始状态');
    const validation = page.waitForResponse(
      r => r.request().method() === 'POST' && r.url().endsWith('/validate'),
    );
    await page.locator('#agentApply').click();
    const validated = await validation;
    assert.equal(validated.status(), 200);
    await page.locator(atRoot).waitFor({ state: 'hidden' });
    await expectText('#status', '可一步撤销');
    await expectText('#dirty', '未保存');
    const proposalDraft = validated.request().postDataJSON();
    const [prop] = Object.entries(proposalDraft.props);
    assert.equal(prop[1].label, 'QA Agent 挂饰');
    assert(prop[1].tr.length > 6);
    assert.equal(proposalDraft.hidden[fixture.part], true);
    writeFileSync(join(dir, 'applied-draft.json'), JSON.stringify(proposalDraft));
    const hasProp = () =>
      page
        .locator('#assets option')
        .evaluateAll((options, id) => options.some(o => o.value === id), prop[0]);
    assert(await hasProp());
    await page.locator('#undo').click();
    await expectText('#dirty', '原始状态');
    assert(!(await hasProp()));
    assert(await page.locator('#undo').isDisabled());
    await page.locator('#redo').click();
    assert(await hasProp());
    report.checks.atomicUndoRedo = true;
    assert(!requests.includes('save') && !requests.includes('build'));
    assert.deepEqual(errors, []);
    report.ok = true;
  } finally {
    writeFileSync(join(dir, 'browser.json'), JSON.stringify(report, null, 2));
    await browser.close();
  }
}
main().catch(e => {
  console.error(e);
  process.exitCode = 1;
});
