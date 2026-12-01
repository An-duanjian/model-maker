// Check that two versions of the studio JavaScript have the same syntax tree.
//
//   node tests/js_equivalence.cjs <old dir> <new dir> [file ...]
//
// Positions, comments and literal spelling ('a' vs "a", .5 vs 0.5) are ignored,
// so a pure formatting change passes and any change in program structure fails.
// Needs acorn; set NODE_PATH to a node_modules folder that contains it.
const fs = require('fs');
const path = require('path');
const acorn = require('acorn');

const IGNORED = new Set(['start', 'end', 'loc', 'range', 'raw']);

function parse(file) {
  const text = fs.readFileSync(file, 'utf8');
  return acorn.parse(text, { ecmaVersion: 'latest', sourceType: 'module' });
}

function strip(node) {
  // An empty statement in a statement list (a stray ';') does nothing; prettier drops them.
  if (Array.isArray(node)) return node.filter((n) => n?.type !== 'EmptyStatement').map(strip);
  if (!node || typeof node !== 'object') return node;
  const out = {};
  for (const [key, value] of Object.entries(node)) {
    if (IGNORED.has(key)) continue;
    // TemplateElement keeps its text in value.raw; cooked carries the same meaning.
    if (key === 'value' && value && typeof value === 'object' && 'cooked' in value) {
      out.value = { cooked: value.cooked };
      continue;
    }
    out[key] = typeof value === 'bigint' ? value.toString() + 'n' : strip(value);
  }
  return out;
}

function firstDifference(a, b, where = '') {
  if (typeof a !== typeof b || Array.isArray(a) !== Array.isArray(b)) return where || '/';
  if (!a || typeof a !== 'object') return Object.is(a, b) ? null : where || '/';
  const keys = new Set([...Object.keys(a), ...Object.keys(b)]);
  for (const key of keys) {
    const found = firstDifference(a[key], b[key], `${where}/${key}${a.type ? `(${a.type})` : ''}`);
    if (found) return found;
  }
  return null;
}

const [oldDir, newDir, ...names] = process.argv.slice(2);
const files = names.length ? names : fs.readdirSync(oldDir).filter((n) => n.endsWith('.js'));
let failed = 0;
for (const name of files) {
  const diff = firstDifference(strip(parse(path.join(oldDir, name))), strip(parse(path.join(newDir, name))));
  console.log(`${diff ? 'DIFFERENT' : 'same     '} ${name}${diff ? '  at ' + diff : ''}`);
  if (diff) failed++;
}
process.exit(failed ? 1 : 0);
