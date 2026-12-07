// Key-list invariants, independent of the browser and Unity serializer.
const fs = require('fs'),
  path = require('path'),
  assert = require('assert/strict');
(async () => {
  const code = fs.readFileSync(
    path.join(__dirname, '../battle_assets/studio-v4/key_batch.js'),
    'utf8',
  );
  const { shiftKeys, valueKeys, smoothKeys, pasteKeys, sameKeys } = await import(
    'data:text/javascript;base64,' + Buffer.from(code).toString('base64')
  );
  const keys = [
      [0, 0],
      [1, 10],
      [2, -4],
      [3, 12],
      [4, 0],
    ],
    original = JSON.stringify(keys);
  const checks = {};
  const check = (name, fn) => {
    fn();
    checks[name] = true;
  };
  check('offset touches only noncontiguous selection', () =>
    assert.deepEqual(
      valueKeys(keys, [1, 3], v => v + 2),
      [
        [0, 0],
        [1, 12],
        [2, -4],
        [3, 14],
        [4, 0],
      ],
    ),
  );
  check('whole offset has one delta', () =>
    assert.deepEqual(
      valueKeys(keys, [1, 3], v => v + 2, true),
      keys.map(([s, v]) => [s, v + 2]),
    ),
  );
  check('zero operation retains exact precision', () =>
    assert.deepEqual(
      valueKeys([[0, 1.123456789]], [0], v => v),
      [[0, 1.123456789]],
    ),
  );
  check('invalid value rejected', () => assert.throws(() => valueKeys(keys, [1], () => Infinity)));
  check('negative scale around pivot', () =>
    assert.deepEqual(
      valueKeys(keys, [1, 3], v => 2 + (v - 2) * -1),
      [
        [0, 0],
        [1, -6],
        [2, -4],
        [3, -8],
        [4, 0],
      ],
    ),
  );
  check('group displacement', () =>
    assert.deepEqual(shiftKeys(keys, [1, 3], 3, 30), [
      [0, 0],
      [1.1, 10],
      [2, -4],
      [3.1, 12],
      [4, 0],
    ]),
  );
  check('neighbours constrain every selected segment', () =>
    assert.deepEqual(
      shiftKeys(keys, [1, 3], 1000, 30).map(k => k[0]),
      [0, 59 / 30, 2, 119 / 30, 4],
    ),
  );
  check('left boundary clamps', () =>
    assert.equal(shiftKeys(keys, [1, 2], -1000, 30)[1][0], 1 / 30),
  );
  check('endpoints reject group time move', () =>
    assert.throws(() => shiftKeys(keys, [0, 1], 2, 30)),
  );
  check('empty selection is no-op', () => assert.ok(sameKeys(shiftKeys(keys, [], 2, 30), keys)));
  check('subframe drag is no-op', () => assert.ok(sameKeys(shiftKeys(keys, [1], 0.2, 30), keys)));
  check('off-grid original retained at rest', () =>
    assert.deepEqual(
      shiftKeys(
        [
          [0, 0],
          [0.51, 4],
          [2, 0],
        ],
        [1],
        0,
        30,
      ),
      [
        [0, 0],
        [0.51, 4],
        [2, 0],
      ],
    ),
  );
  check('off-grid original snaps only when moved', () =>
    assert.equal(
      shiftKeys(
        [
          [0, 0],
          [0.51, 4],
          [2, 0],
        ],
        [1],
        1,
        30,
      )[1][0],
      16 / 30,
    ),
  );
  check('cannot merge close off-grid selected knots', () =>
    assert.throws(() =>
      shiftKeys(
        [
          [0, 0],
          [0.501, 1],
          [0.502, 2],
          [2, 0],
        ],
        [1, 2],
        1,
        30,
      ),
    ),
  );
  check('smooth simultaneous and endpoints exact', () =>
    assert.deepEqual(smoothKeys(keys, [0, 1, 2, 3, 4]), [
      [0, 0],
      [1, 4],
      [2, 3.5],
      [3, 5],
      [4, 0],
    ]),
  );
  check('smooth weights unequal time intervals', () =>
    assert.equal(
      smoothKeys(
        [
          [0, 0],
          [1, 10],
          [4, 8],
        ],
        [1],
      )[1][1],
      6,
    ),
  );
  check('paste merges coincident key and adds new', () =>
    assert.deepEqual(
      pasteKeys(
        keys,
        [
          [1, 5],
          [2, 6],
        ],
        2,
        30,
      ),
      {
        keys: [
          [0, 0],
          [1, 10],
          [2, 5],
          [3, 6],
          [4, 0],
        ],
        indices: [2, 3],
      },
    ),
  );
  check('paste preserves unselected keys', () =>
    assert.deepEqual(pasteKeys(keys, [[1, 5]], 1.5, 30).keys, [
      [0, 0],
      [1, 10],
      [1.5, 5],
      [2, -4],
      [3, 12],
      [4, 0],
    ]),
  );
  check('paste out of bounds is atomic rejection', () =>
    assert.throws(() =>
      pasteKeys(
        keys,
        [
          [1, 5],
          [3, 6],
        ],
        3,
        30,
      ),
    ),
  );
  check('paste collision after snapping rejected', () =>
    assert.throws(() =>
      pasteKeys(
        keys,
        [
          [1.001, 5],
          [1.002, 6],
        ],
        2,
        30,
      ),
    ),
  );
  check('source data never mutated', () => assert.equal(JSON.stringify(keys), original));
  console.log(JSON.stringify({ ok: true, checks }, null, 2));
})().catch(e => {
  console.error(e);
  process.exit(1);
});
