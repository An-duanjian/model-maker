// Orthographic rendering of actual weighted Spine-bridge attachments, not Unity playback.
const rad = Math.PI / 180;
export const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
export function sample(keys, t, f, def) {
  if (!keys?.length) return def;
  let lo = 0,
    hi = keys.length - 1;
  if (t < (keys[0].time || 0)) return def;
  while (lo < hi) {
    let k = (lo + hi + 1) >> 1;
    if ((keys[k].time || 0) <= t) lo = k;
    else hi = k - 1;
  }
  let a = keys[lo],
    b = keys[lo + 1],
    x = a[f] ?? def;
  if (!b || a.curve === 'stepped') return x;
  let v = clamp((t - (a.time || 0)) / ((b.time || 0) - (a.time || 0)), 0, 1);
  return x + ((b[f] ?? def) - x) * v;
}
export function bonesAt(pose, tracks, t) {
  let m = [],
    names = (pose._idx ??= Object.fromEntries(pose.bones.map((b, i) => [b.name, i])));
  for (let b of pose.bones) {
    let tr = tracks?.[b.name] ?? {},
      val = (k, f, d) => sample(tr[k + f] ?? tr[k], t, tr[k + f] ? 'value' : f, d),
      x = (b.x || 0) + val('translate', 'x', 0),
      y = (b.y || 0) + val('translate', 'y', 0),
      r = (b.rotation || 0) + sample(tr.rotate, t, 'value', 0),
      sx = (b.scaleX ?? 1) * val('scale', 'x', 1),
      sy = (b.scaleY ?? 1) * val('scale', 'y', 1),
      rx = (r + (b.shearX || 0) + val('shear', 'x', 0)) * rad,
      ry = (r + 90 + (b.shearY || 0) + val('shear', 'y', 0)) * rad,
      A = Math.cos(rx) * sx,
      B = Math.cos(ry) * sy,
      C = Math.sin(rx) * sx,
      D = Math.sin(ry) * sy,
      q = m[names[b.parent]];
    m.push(
      q
        ? [
            q[0] * A + q[1] * C,
            q[0] * B + q[1] * D,
            q[2] * A + q[3] * C,
            q[2] * B + q[3] * D,
            q[0] * x + q[1] * y + q[4],
            q[2] * x + q[3] * y + q[5],
          ]
        : [A, B, C, D, x, y],
    );
  }
  return m;
}
export function skinned(pose, mat, deltas = {}) {
  return pose.parts.map(p => {
    let v = p.vertices,
      n = p.uvs.length / 2,
      out = (p._xy ??= new Float32Array(n * 2)),
      j = 0;
    const weighted = v.length !== 2 * n,
      changes = deltas[p.mesh],
      bind = pose.binds?.[p.mesh],
      ppu = pose.pixelsPerUnit || 100;
    for (let i = 0; i < n; i++) {
      let x = 0,
        y = 0;
      if (weighted) {
        let cnt = v[j++];
        for (let a = 0; a < cnt; a++) {
          let bi = v[j++],
            b = mat[bi],
            lx = v[j++],
            ly = v[j++],
            w = v[j++],
            delta = changes?.[p.ids?.[i]],
            q = bind?.[bi];
          if (delta && q) {
            lx -= ppu * (q[0] * delta[0] + q[1] * delta[1] + q[2] * delta[2]);
            ly += ppu * (q[3] * delta[0] + q[4] * delta[1] + q[5] * delta[2]);
          }
          x += (b[0] * lx + b[1] * ly + b[4]) * w;
          y += (b[2] * lx + b[3] * ly + b[5]) * w;
        }
      } else {
        let b = mat[pose._idx[p.bone]],
          lx = v[j++],
          ly = v[j++];
        x = b[0] * lx + b[1] * ly + b[4];
        y = b[2] * lx + b[3] * ly + b[5];
      }
      out[i * 2] = x;
      out[i * 2 + 1] = y;
    }
    return { xy: out, uv: p.uvs, tr: p.triangles, tex: p.tex };
  });
}
// Keep only the active mesh: up to three settled planes and one live drag preview.
// Draft edits are copy-on-write per mesh; the edit branch is its data version.
export function meshPreviewCache(perf) {
  let source, edits, topology, planes, live;
  function project(mesh, plane, vertices, preview) {
    if (mesh !== source) {
      source = mesh;
      topology = {
        uv: new Float32Array(mesh.uv.flat()),
        indices: mesh.triangles.flat(),
        vertexCount: mesh.positions.length,
      };
      planes = new Map();
      edits = vertices;
      live = null;
      if (perf) perf.meshTopologyBuilds++;
    } else if (edits !== vertices) {
      edits = vertices;
      planes.clear();
      live = null;
    }
    const a = 'XYZ'.indexOf(plane[0]),
      b = 'XYZ'.indexOf(plane[1]);
    let base = planes.get(plane);
    if (!base) {
      const xy = new Float32Array(topology.vertexCount * 2);
      let l = Infinity,
        r = -Infinity,
        bottom = Infinity,
        top = -Infinity;
      mesh.positions.forEach((p, i) => {
        const q = edits?.[i] ?? p;
        xy[2 * i] = q[a];
        xy[2 * i + 1] = q[b];
        // Fit uses the original, unedited vertices, with their original precision.
        if (Number.isFinite(p[a])) {
          l = Math.min(l, p[a]);
          r = Math.max(r, p[a]);
        }
        if (Number.isFinite(p[b])) {
          bottom = Math.min(bottom, p[b]);
          top = Math.max(top, p[b]);
        }
      });
      base = {
        xy,
        topology,
        tex: mesh.texture,
        xs: l <= r ? [l, r] : [-1, 1],
        ys: bottom <= top ? [bottom, top] : [-1, 1],
      };
      planes.set(plane, base);
      if (perf) perf.meshProjectionBuilds++;
    }
    if (!preview) {
      live = null;
      return base;
    }
    const i = preview.vertex * 2,
      x = Math.fround(preview.xyz[a]),
      y = Math.fround(preview.xyz[b]);
    if (base.xy[i] === x && base.xy[i + 1] === y) {
      live = null;
      return base;
    }
    if (live?.base !== base || live.i !== i || live.x !== x || live.y !== y) {
      const xy = base.xy.slice();
      xy[i] = x;
      xy[i + 1] = y;
      live = { base, i, x, y, part: { ...base, xy, wire: null } };
      if (perf) perf.meshProjectionBuilds++;
    }
    return live.part;
  }
  function wirePath(part) {
    if (part.wire) return part.wire;
    const path = new Path2D(),
      {
        xy,
        topology: { indices },
      } = part;
    for (let i = 0; i < indices.length; i += 3) {
      const a = 2 * indices[i],
        b = 2 * indices[i + 1],
        c = 2 * indices[i + 2];
      path.moveTo(xy[a], xy[a + 1]);
      path.lineTo(xy[b], xy[b + 1]);
      path.lineTo(xy[c], xy[c + 1]);
      // Explicitly close each triangle; closePath on dense paths stalls Chromium.
      path.lineTo(xy[a], xy[a + 1]);
    }
    if (perf) perf.meshWireBuilds++;
    return (part.wire = path);
  }
  return { project, wirePath };
}

function expandPairs(values, indices) {
  const out = new Float32Array(indices.length * 2);
  for (let i = 0; i < indices.length; i++) {
    const j = 2 * indices[i];
    out[2 * i] = values[j];
    out[2 * i + 1] = values[j + 1];
  }
  return out;
}

export function renderer(canvas, perf) {
  let g = canvas.getContext('webgl', { alpha: true, premultipliedAlpha: true, antialias: true });
  if (!g) return null;
  function shader(type, s) {
    let sh = g.createShader(type);
    g.shaderSource(sh, s);
    g.compileShader(sh);
    if (!g.getShaderParameter(sh, g.COMPILE_STATUS)) throw Error(g.getShaderInfoLog(sh));
    return sh;
  }
  let prog = g.createProgram();
  g.attachShader(
    prog,
    shader(
      g.VERTEX_SHADER,
      'attribute vec2 position,uv; uniform vec4 viewport; varying vec2 V;void main(){V=uv; gl_Position=vec4(position*viewport.xy+viewport.zw,0.,1.);}',
    ),
  );
  g.attachShader(
    prog,
    shader(
      g.FRAGMENT_SHADER,
      'precision ' +
        (g.getShaderPrecisionFormat(g.FRAGMENT_SHADER, g.HIGH_FLOAT)?.precision
          ? 'highp'
          : 'mediump') +
        ' float;varying vec2 V; uniform sampler2D atlas;uniform float opacity;uniform float premul;void main(){vec4 c=texture2D(atlas,V);gl_FragColor=vec4(c.rgb*mix(1.,opacity,premul),c.a*opacity);}',
    ),
  );
  g.linkProgram(prog);
  if (!g.getProgramParameter(prog, g.LINK_STATUS)) return null;
  g.useProgram(prog);
  let p = g.getAttribLocation(prog, 'position'),
    u = g.getAttribLocation(prog, 'uv'),
    vp = g.getUniformLocation(prog, 'viewport'),
    op = g.getUniformLocation(prog, 'opacity'),
    pm = g.getUniformLocation(prog, 'premul'),
    buf = g.createBuffer(),
    tex = new Map();
  let meshBuffers,
    meshLayout = true;
  function dynamicLayout() {
    if (!meshLayout) return;
    g.bindBuffer(g.ARRAY_BUFFER, buf);
    g.vertexAttribPointer(p, 2, g.FLOAT, false, 16, 0);
    g.vertexAttribPointer(u, 2, g.FLOAT, false, 16, 8);
    meshLayout = false;
  }
  g.enableVertexAttribArray(p);
  g.enableVertexAttribArray(u);
  dynamicLayout();
  function drawMesh(part) {
    const buffers = (meshBuffers ??= {
      xy: g.createBuffer(),
      uv: g.createBuffer(),
      index: g.createBuffer(),
    });
    const { topology, xy } = part;
    if (buffers.topology !== topology) {
      const large = topology.vertexCount > 65536;
      // Keep caching on WebGL 1 devices without uint indices, using expanded pairs there only.
      const indexed = !large || g.getExtension('OES_element_index_uint');
      buffers.type = indexed ? (large ? g.UNSIGNED_INT : g.UNSIGNED_SHORT) : null;
      buffers.topology = topology;
      buffers.positions = null;
      g.bindBuffer(g.ARRAY_BUFFER, buffers.uv);
      g.bufferData(
        g.ARRAY_BUFFER,
        indexed ? topology.uv : expandPairs(topology.uv, topology.indices),
        g.STATIC_DRAW,
      );
      if (perf) perf.meshUVUploads++;
      if (indexed) {
        g.bindBuffer(g.ELEMENT_ARRAY_BUFFER, buffers.index);
        g.bufferData(
          g.ELEMENT_ARRAY_BUFFER,
          large ? new Uint32Array(topology.indices) : new Uint16Array(topology.indices),
          g.STATIC_DRAW,
        );
        if (perf) perf.meshIndexUploads++;
      }
    }
    if (buffers.positions !== xy) {
      g.bindBuffer(g.ARRAY_BUFFER, buffers.xy);
      g.bufferData(
        g.ARRAY_BUFFER,
        buffers.type ? xy : expandPairs(xy, topology.indices),
        g.DYNAMIC_DRAW,
      );
      buffers.positions = xy;
      if (perf) perf.meshPositionUploads++;
    }
    if (!meshLayout) {
      g.bindBuffer(g.ARRAY_BUFFER, buffers.xy);
      g.vertexAttribPointer(p, 2, g.FLOAT, false, 0, 0);
      g.bindBuffer(g.ARRAY_BUFFER, buffers.uv);
      g.vertexAttribPointer(u, 2, g.FLOAT, false, 0, 0);
      meshLayout = true;
    }
    if (buffers.type) g.drawElements(g.TRIANGLES, topology.indices.length, buffers.type, 0);
    else g.drawArrays(g.TRIANGLES, 0, topology.indices.length);
    if (perf) perf.meshGpuDraws++;
  }
  g.enable(g.BLEND);
  g.blendFuncSeparate(g.SRC_ALPHA, g.ONE_MINUS_SRC_ALPHA, g.ONE, g.ONE_MINUS_SRC_ALPHA);
  let scratch = new Float32Array(0);
  return function draw(parts, images, cam, w, h) {
    g.viewport(0, 0, canvas.width, canvas.height);
    g.clearColor(0, 0, 0, 0);
    g.clear(g.COLOR_BUFFER_BIT);
    g.uniform4f(vp, (2 * cam.s) / w, (2 * cam.s) / h, (2 * cam.x) / w - 1, 1 - (2 * cam.y) / h);
    for (let part of parts) {
      let img = images[part.tex];
      if (!img || part.opacity === 0) continue;
      let pmode = part.opacity !== undefined;
      g.uniform1f(op, part.opacity ?? 1);
      g.uniform1f(pm, pmode ? 1 : 0);
      g.blendFuncSeparate(
        pmode ? g.ONE : g.SRC_ALPHA,
        g.ONE_MINUS_SRC_ALPHA,
        g.ONE,
        g.ONE_MINUS_SRC_ALPHA,
      );
      let rec = tex.get(part.tex);
      if (!rec) {
        rec = { t: g.createTexture() };
        tex.set(part.tex, rec);
      }
      g.bindTexture(g.TEXTURE_2D, rec.t);
      if (rec.img !== img || rec.rev !== img.rev || rec.pm !== pmode) {
        rec.pm = pmode;
        for (let k of [g.TEXTURE_MIN_FILTER, g.TEXTURE_MAG_FILTER])
          g.texParameteri(g.TEXTURE_2D, k, g.LINEAR);
        for (let k of [g.TEXTURE_WRAP_S, g.TEXTURE_WRAP_T])
          g.texParameteri(g.TEXTURE_2D, k, g.CLAMP_TO_EDGE);
        g.pixelStorei(g.UNPACK_PREMULTIPLY_ALPHA_WEBGL, pmode);
        g.texImage2D(g.TEXTURE_2D, 0, g.RGBA, g.RGBA, g.UNSIGNED_BYTE, img);
        rec.img = img;
        rec.rev = img.rev;
      }
      if (part.topology) {
        drawMesh(part);
        continue;
      }
      dynamicLayout();
      let n = part.tr.length * 4;
      if (scratch.length < n) scratch = new Float32Array(n);
      let j = 0;
      for (let i of part.tr) {
        let k = i * 2;
        scratch[j++] = part.xy[k];
        scratch[j++] = part.xy[k + 1];
        scratch[j++] = part.uv[k];
        scratch[j++] = part.uv[k + 1];
      }
      g.bufferData(g.ARRAY_BUFFER, scratch.subarray(0, n), g.DYNAMIC_DRAW);
      g.drawArrays(g.TRIANGLES, 0, part.tr.length);
    }
  };
}
