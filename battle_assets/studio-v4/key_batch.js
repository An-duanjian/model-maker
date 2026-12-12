// Pure key-list operations. Inputs are never mutated; callers commit the result once.
const rounded = v => {
  if (!Number.isFinite(v)) throw Error('计算结果不是有限数值');
  return Number(v.toFixed(5));
};
export const sameKeys = (a, b) =>
  a.length === b.length && a.every((k, i) => k[0] === b[i][0] && k[1] === b[i][1]);
export function valueKeys(keys, indices, fn, whole = false) {
  const selected = new Set(indices);
  if (!selected.size) return keys;
  if (whole) {
    const n = indices[0],
      delta = rounded(fn(keys[n][1], n)) - keys[n][1];
    if (!delta) return keys;
    return keys.map(([s, v]) => [s, rounded(v + delta)]);
  }
  return keys.map(([s, v], i) => {
    const next = selected.has(i) ? fn(v, i) : v;
    return [s, next === v ? v : rounded(next)];
  });
}
// A common frame displacement preserves order; unselected keys form fixed boundaries.
// Original off-grid knots stay exact at zero displacement and snap only when moved.
export function shiftKeys(keys, indices, frames, rate) {
  if (!Number.isFinite(frames) || !(rate > 0)) throw Error('时间偏移无效');
  const selected = new Set(indices);
  frames = Math.round(frames);
  if (!frames || !selected.size) return keys;
  if (selected.has(0) || selected.has(keys.length - 1)) throw Error('选区含首尾点，不能移动时间');
  let lo = -Infinity,
    hi = Infinity;
  for (const i of selected) {
    const f = Math.round(keys[i][0] * rate);
    if (!selected.has(i - 1)) lo = Math.max(lo, Math.floor(keys[i - 1][0] * rate + 1e-4) + 1 - f);
    if (!selected.has(i + 1)) hi = Math.min(hi, Math.ceil(keys[i + 1][0] * rate - 1e-4) - 1 - f);
  }
  if (lo > hi) throw Error('相邻点之间没有可用整帧');
  frames = Math.max(lo, Math.min(hi, frames));
  if (!frames) return keys;
  const result = keys.map(([s, v], i) => [
    selected.has(i) ? (Math.round(s * rate) + frames) / rate : s,
    v,
  ]);
  if (result.some(([s], i) => i && s <= result[i - 1][0] + 1e-6))
    throw Error('选中点对齐整帧后重合，不能移动时间');
  return result;
}
// Use one time transform across tracks. Original endpoints and all unselected keys stay fixed.
export function retimeTracks(selection,rate,delta,factor){
  if(!selection.length || !Number.isFinite(rate) || rate<=0 || !Number.isInteger(delta) || !Number.isFinite(factor) || factor<=0)
    throw Error('请选择关键帧并输入有效的帧偏移和正倍率');
  let origin=Infinity;
  for(const {keys,indices} of selection)for(const i of indices)origin=Math.min(origin,keys[i][0]*rate);
  return selection.map(({token,keys,indices})=>{
    const pick=new Set(indices);
    if(pick.has(0) || pick.has(keys.length-1))throw Error(token+' 含固定首尾键');
    const next=keys.map(([s,v],i)=>{
      if(!pick.has(i))return [s,v];
      const f=s*rate,desired=origin+(f-origin)*factor+delta;
      return [Math.abs(desired-f)<1e-8?s:Math.round(desired)/rate,v];
    });
    if(next.some(([s],i)=>i>0 && s<=next[i-1][0]+1e-6))
      throw Error(token+' 的键将重叠或越过相邻键，请调整偏移、倍率或选区');
    return [token,next];
  });
}
// One simultaneous pass, halfway towards the time-weighted neighbouring chord.
export function smoothKeys(keys, indices) {
  return valueKeys(keys, indices, (v, i) => {
    if (!i || i === keys.length - 1) return v;
    const [a, av] = keys[i - 1],
      [b, bv] = keys[i + 1];
    return (v + av + ((bv - av) * (keys[i][0] - a)) / (b - a)) / 2;
  });
}
export function pasteKeys(keys, copied, time, rate) {
  if (!copied.length) return { keys, indices: [] };
  const delta = Math.round(time * rate) / rate - copied[0][0];
  const incoming = copied.map(([s, v]) => [
    Math.abs(delta) < 1e-6 ? s : Math.round((s + delta) * rate) / rate,
    v,
  ]);
  if (
    incoming.some(
      ([s], i) =>
        s < keys[0][0] - 1e-6 || s > keys.at(-1)[0] + 1e-6 || (i && s <= incoming[i - 1][0] + 1e-6),
    )
  )
    throw Error('粘贴超出首尾范围或对齐整帧后重合，请调整播放位置');
  const result = keys.map(k => [...k]);
  for (const [s, v] of incoming) {
    const at = result.findIndex(k => Math.abs(k[0] - s) <= 1e-6);
    if (at >= 0) result[at][1] = v;
    else result.push([s, v]);
  }
  result.sort((a, b) => a[0] - b[0]);
  return {
    keys: result,
    indices: incoming.map(([s]) => result.findIndex(k => Math.abs(k[0] - s) <= 1e-6)),
  };
}
