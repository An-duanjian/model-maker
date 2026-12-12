import {surfaceAt,screenPoint} from './surface_points.js';

export function vertexWeights(pose,draft,part){
  const host=draft.marks?.[part]?.source || part,prop=draft.props?.[host];
  const mesh=pose.parts.find(p=>p.name===host);
  if(!mesh && !prop)return [];
  const count=(prop?.xy || mesh.uvs).length/2;
  if(prop || mesh.vertices.length===2*count){
    return Array.from({length:count},()=>[[prop?.bone || mesh.bone,1]]);
  }
  const values=mesh.vertices,weights=[];
  let cursor=0;
  for(let vertex=0;vertex<count;vertex++){
    const total=values[cursor++],group=new Map();
    for(let term=0;term<total;term++,cursor+=4){
      const bone=pose.bones[values[cursor]].name,weight=values[cursor+3];
      if(weight>0)group.set(bone,(group.get(bone) || 0)+weight);
    }
    weights.push([...group].sort((a,b)=>b[1]-a[1]));
  }
  return weights;
}

// Only count vertices still used by a visible, non-collapsed triangle.
export function visibleVertices(row){
  const ids=new Set();
  if(!row || row.opacity===0)return ids;
  for(let i=0;i<row.tr.length;i+=3){
    const face=Array.from(row.tr.slice(i,i+3));
    if(surfaceAt(row,{ids:face,face:i/3,bary:[1,0,0]}))for(const v of face)ids.add(v);
  }
  return ids;
}
export function paintWeights(cv,row,cam,weights,bone,selected){
  const g=cv.getContext('2d');
  for(const v of visibleVertices(row)){
    const [x,y]=screenPoint(cam,{x:row.xy[v*2],y:row.xy[v*2+1]});
    const w=weights[v]?.find(([n])=>n===bone)?.[1] || 0;
    g.fillStyle='hsl('+(210-195*Math.min(1,w))+' 85% 58%)';
    g.strokeStyle=v===selected?'#fff':'#19232b';g.lineWidth=v===selected?2:.6;
    g.beginPath();g.arc(x,y,v===selected?6:3,0,Math.PI*2);g.fill();g.stroke();
  }
}
export function nearestVertex(row,cam,q){
  let best=-1,limit=13;
  for(const v of visibleVertices(row)){
    const p=screenPoint(cam,{x:row.xy[2*v],y:row.xy[2*v+1]});
    const d=Math.hypot(p[0]-q[0],p[1]-q[1]);
    if(d<limit){best=v;limit=d;}
  }
  return best;
}
