const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
(async () => {
  const src = fs.readFileSync(
    path.join(__dirname, '../battle_assets/studio-v4/edit_transaction.js'),
  );
  const { beginEdit } = await import('data:text/javascript;base64,' + src.toString('base64'));
  const source = { version: 11, target: 'left-hand' };
  const create = () =>
    beginEdit({
      ...source,
      baseline: 2,
      initial: 2,
      project: (base, displacement) => base + displacement,
      valid: n => Number.isFinite(n) && Math.abs(n) < 10,
      changed: (base, preview) => base !== preview,
    });
  const published = [];
  const publish = n => published.push(n);
  const edit = create();
  assert.equal(edit.update(source, 6), true);
  assert.equal(edit.update(source, 2), true);
  assert.equal(edit.update(source, Infinity), false);
  assert.equal(edit.read(source), 4, 'The baseline is fixed, and invalid samples do not overwrite');
  assert.equal(edit.finish(source, publish), true);
  assert.equal(edit.finish(source, publish), false);
  assert.equal(edit.update(source, 7), false);
  const noOp = create();
  noOp.update(source, 3);
  noOp.update(source, 0);
  assert.equal(noOp.finish(source, publish), false);
  const cancelled = create();
  cancelled.update(source, 4);
  cancelled.cancel();
  assert.equal(cancelled.read(source), null);
  assert.equal(cancelled.finish(source, publish), false);
  for (const now of [
    { ...source, version: 12 },
    { ...source, target: 'right-hand' },
  ]) {
    const stale = create();
    stale.update(source, 5);
    assert.equal(stale.update(now, 3), false);
    assert.equal(stale.read(source), null, 'Returning to an old context must not revive it');
    assert.equal(stale.finish(now, publish), false);
  }
  assert.deepEqual(published, [4]);
  console.log(
    'edit transaction: fixed baseline, invalid preview, cancellation, staleness and single publish OK',
  );
})().catch(e => {
  console.error(e);
  process.exitCode = 1;
});
