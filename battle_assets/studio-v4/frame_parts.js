export function frameGeometry(row, matrix) {
  if (!row || row.opacity === 0) return {state:'hidden'};
  const xy = row.xy;
  let l=Infinity,r=-Infinity,b=Infinity,t=-Infinity;
  for (let i=0; i<xy.length; i+=2) {
    l=Math.min(l,xy[i]); r=Math.max(r,xy[i]); b=Math.min(b,xy[i+1]); t=Math.max(t,xy[i+1]);
  }
  if (!Number.isFinite(l+r+b+t)) return {state:'degenerate'};
  const bounds = [l,b,r,t];
  if (matrix && Math.abs(matrix[0]*matrix[3]-matrix[1]*matrix[2])<1e-7) return {state:'degenerate',bounds};
  for (let i=0; i<row.tr.length; i+=3) {
    const a=row.tr[i]*2,c=row.tr[i+1]*2,d=row.tr[i+2]*2;
    if (Math.abs((xy[c]-xy[a])*(xy[d+1]-xy[a+1])-(xy[d]-xy[a])*(xy[c+1]-xy[a+1]))>1e-7)
      return {state:'expanded',bounds};
  }
  return {state:'degenerate',bounds};
}
const labels = {expanded:'展开',degenerate:'缩退',hidden:'隐藏',unknown:'未采样'};
export function partOptions(frame, select, query, expanded, empty=false) {
  const previous = select.value, needle=query.trim().toLowerCase();
  const options=empty ? [new Option('无','')] : [];
  for (const p of frame.parts) {
    const label=p.label || p.name.split('_').pop()+' · '+(p.anchor||'').replace(/^b\d+_joint_/,'');
    const state=p.frameState || 'unknown';
    const option=new Option(label+' · '+labels[state],p.name);
    const matches=(!expanded || state==='expanded') && [label,p.name,p.anchor,p.group,p.family].join(' ').toLowerCase().includes(needle);
    if (matches || p.name===previous) {
      if (!matches) option.textContent+='（当前选中）';
      options.push(option);
    }
  }
  select.replaceChildren(...options);
  if (options.some(o => o.value===previous)) select.value=previous;
}
