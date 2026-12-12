// Surface coordinates are relative to a particular triangle in the actual posed mesh.
function basis(row, ids) {
  if (!row || row.opacity === 0) return null;
  const [a,b,c] = ids.map(i => [row.xy[2*i], row.xy[2*i+1]]);
  const u = [b[0]-a[0], b[1]-a[1]], v = [c[0]-a[0], c[1]-a[1]];
  const det = u[0]*v[1]-u[1]*v[0];
  if (!Number.isFinite(det) || Math.abs(det) <= 1e-8*Math.max(1, Math.hypot(...u)*Math.hypot(...v))) return null;
  return {a,u,v,det};
}

const local = ({u,v,det}, x, y) => [(x*v[1]-y*v[0])/det, (u[0]*y-u[1]*x)/det];

export function pickSurface(row, x, y) {
  let found, weights;
  for (let i = 0; i < row.tr.length; i += 3) {
    const ids = Array.from(row.tr.slice(i,i+3)), tri = basis(row,ids);
    if (!tri) continue;
    const [s,t] = local(tri, x-tri.a[0], y-tri.a[1]);
    const bary = [1-s-t,s,t];
    if (bary.some(n => n < -1e-7)) continue;
    if (found) {
      // A shared edge represents the same material point in both incident triangles.
      if (!ids.every((id,j) => Math.abs((weights.get(id) || 0)-bary[j]) < 1e-6)) return null;
    } else {
      found = {face:i/3,ids,bary};
      weights = new Map(ids.map((id,j) => [id,bary[j]]));
    }
  }
  return found || null;
}

export function surfaceAt(row, point) {
  if (!point || !row || !Array.isArray(point.ids) || point.ids.length !== 3 ||
      !Array.isArray(point.bary) || point.bary.length !== 3 || !point.bary.every(Number.isFinite) ||
      !point.ids.every((v,i) => row.tr[3*point.face+i] === v)) return null;
  const tri = basis(row,point.ids);
  if (!tri) return null;
  const [,s,t] = point.bary;
  return {...tri, x:tri.a[0]+tri.u[0]*s+tri.v[0]*t, y:tri.a[1]+tri.u[1]*s+tri.v[1]*t};
}

export function relativeOffset(moving, reference) {
  return local(reference, moving.x-reference.x, moving.y-reference.y);
}

export function measureFit(moving, reference, offset) {
  if (!moving || !reference) return null;
  const [s,t] = offset;
  const x = reference.x+s*reference.u[0]+t*reference.v[0];
  const y = reference.y+s*reference.u[1]+t*reference.v[1];
  return {x,y, distance:Math.hypot(moving.x-x, moving.y-y)};
}

export const screenPoint = (camera, p) => [camera.x+camera.s*p.x, camera.y-camera.s*p.y];
export const worldPoint = (camera, [x,y]) => [(x-camera.x)/camera.s, (camera.y-y)/camera.s];
