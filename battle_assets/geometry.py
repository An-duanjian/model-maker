"""Same-topology XYZ and same-binding AnimationClip transfers, offline only."""

from pathlib import Path
import math, struct
from contract import Bundle, require, sha, read_json
from analysis.spine_bridge.writeback import patch_mesh
from UnityPy.helpers.MeshHelper import MeshHandler


def select(bundle, id, kind):
    o = bundle.obj[int(id)]
    require(o.type.name == kind, 'Wrong PathID type; expected ' + kind)
    return o


def mesh_geometry(o):
    h = MeshHandler(o.read())
    h.process()
    return [tuple(p) for p in h.m_Vertices], [
        tuple(int(i) + 1 for i in face) for sub in h.get_triangles() for face in sub
    ]


def part_faces(p):
    """Each triangle of a rig part, as the sorted triple of its mesh vertex indices."""
    ids, tri = p['ids'], p['triangles']
    return (tuple(sorted(ids[i] for i in tri[j : j + 3])) for j in range(0, len(tri), 3))


def index_format(t):
    """Bytes per index and the struct format of one triangle in a Mesh typetree."""
    stride = 4 if t.get('m_IndexFormat') else 2
    return stride, '<3' + ('I' if stride == 4 else 'H')


def submesh_faces(raw, sub, stride, fmt):
    """Yield (bytes, indices, key) for each triangle of one submesh in index buffer raw.
    key is the sorted triple of mesh vertex indices, comparable with part_faces().
    The submesh range is read now, so the caller may rewrite sub while iterating."""
    start, count, base = sub['firstByte'], sub['indexCount'], sub.get('baseVertex', 0)

    def faces():
        for k in range(start, start + count * stride, 3 * stride):
            face = struct.unpack_from(fmt, raw, k)
            yield raw[k : k + 3 * stride], face, tuple(sorted(v + base for v in face))

    return faces()


def obj_export(src, role, id, dest):
    from battle_assets import fresh

    p = fresh(dest)
    b = Bundle(src, role)
    o = select(b, id, 'Mesh')
    verts, faces = mesh_geometry(o)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open('x', encoding='utf8') as f:
        f.write(
            f'# fgo-bundle {sha(b.raw)} mesh {id}\n# Original Unity local coordinates and vertex order. Geometry only.\n'
        )
        f.writelines('v ' + ' '.join(format(n, '.9g') for n in v) + '\n' for v in verts)
        f.writelines('f %d %d %d\n' % face for face in faces)
    return {'obj': str(p), 'vertices': len(verts), 'triangles': len(faces), 'mesh': o.read().m_Name}


def obj_build(src, role, id, obj_path, output):
    from battle_assets import fresh, save

    dest = fresh(output)
    report = fresh(str(output) + '.validation.json')
    b = Bundle(src, role)
    o = select(b, id, 'Mesh')
    verts, faces = mesh_geometry(o)
    new = []
    indices = []
    for line in Path(obj_path).read_text('utf-8-sig').splitlines():
        s = line.split('#', 1)[0].split()
        if not s:
            continue
        if s[0] == 'v':
            require(len(s) == 4, 'Expected XYZ only')
            v = tuple(float(n) for n in s[1:])
            require(all(math.isfinite(n) and abs(n) < 1e12 for n in v), 'Invalid point')
            new.append(struct.unpack('<3f', struct.pack('<3f', *v)))
        elif s[0] == 'f':
            require(len(s) == 4, 'Triangular faces only')
            indices.append(tuple(int(n.split('/')[0]) for n in s[1:]))
        else:
            require(
                s[0] in ('vt', 'vn', 'o', 'g', 's', 'mtllib', 'usemtl'),
                'Unsupported OBJ directive: ' + s[0],
            )
    require(len(verts) == len(new) and faces == indices, 'Topology/order mismatch')
    modified = {i: v for i, v in enumerate(new) if v != verts[i]}
    if modified:
        t = o.read_typetree()
        patch_mesh(t, o, modified)
        b.edit(o, t)
        for rend in b.of('SkinnedMeshRenderer'):
            rt = rend.read_typetree()
            ref = rt['m_Mesh']
            if ref['m_FileID'] or ref['m_PathID'] != o.path_id:
                continue
            box = rt['m_AABB']
            expanded = False
            for i, ax in enumerate('xyz'):
                center, extent = box['m_Center'][ax], box['m_Extent'][ax]
                low, hi = center - extent, center + extent
                l = min(low, min(v[i] for v in modified.values()))
                h = max(hi, max(v[i] for v in modified.values()))
                if l < low or h > hi:
                    box['m_Center'][ax] = (h + l) / 2
                    box['m_Extent'][ax] = (h - l) / 2
                    expanded = True
            if expanded:
                b.edit(rend, rt)
    raw, r = b.encode()
    r.update(mesh=str(id), changedVertices=len(modified), runtimePlaybackVerified=False)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open('xb') as f:
        f.write(raw)
    save(report, r)
    return r


def clip_import(src, donor, role, target_id, donor_id, output):
    from battle_assets import fresh, save

    dest = fresh(output)
    report = fresh(str(output) + '.validation.json')
    b = Bundle(src, role)
    d = Bundle(donor, role)
    require(b.env.assets[0].unity_version == d.env.assets[0].unity_version, 'Unity versions differ')
    o = select(b, target_id, 'AnimationClip')
    ot = o.read_typetree()
    dt = select(d, donor_id, 'AnimationClip').read_typetree()
    require(
        ot.keys() == dt.keys() and ot['m_ClipBindingConstant'] == dt['m_ClipBindingConstant'],
        'Binding order/path/type differs',
    )
    bindings = ot['m_ClipBindingConstant']
    require(
        bindings['genericBindings']
        and not bindings['pptrCurveMapping']
        and all(
            i['typeID'] == 4 and not i.get('isPPtrCurve') and not i['script']['m_PathID']
            for i in bindings['genericBindings']
        ),
        'Only Transform bindings without PPtr curves are supported',
    )
    for k in ot:
        if 'Curves' in k and isinstance(ot[k], list):
            require(not ot[k] and not dt[k], 'Legacy/uncompressed curves unsupported')
        if k not in ('m_Name', 'm_MuscleClip', 'm_MuscleClipSize', 'm_Bounds', 'm_Events'):
            require(ot[k] == dt[k], 'Clip metadata differs: ' + k)
    m, n = ot['m_MuscleClip'], dt['m_MuscleClip']
    require(
        (m['m_StartTime'], m['m_StopTime']) == (n['m_StartTime'], n['m_StopTime']),
        'Different clip time window; retime events separately',
    )
    # Preserve target identity, event list and state mapping. Only the baked motion payload and its bounds change.
    keys = ('m_MuscleClip', 'm_MuscleClipSize', 'm_Bounds')
    if any(ot[k] != dt[k] for k in keys):
        for k in keys:
            ot[k] = dt[k]
        b.edit(o, ot)
    raw, r = b.encode()
    r.update(targetClip=ot['m_Name'], donorHash=sha(d.raw), runtimePlaybackVerified=False)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open('xb') as f:
        f.write(raw)
    save(report, r)
    return r
