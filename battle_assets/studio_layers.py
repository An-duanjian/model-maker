"""Projected rig parts, rigid attachments and linked uSequencer property curves."""

from collections import Counter, defaultdict
import base64, io, math, re, struct
from pathlib import Path
from contract import Bundle, require, read_json
from PIL import Image

RULES = [
    ('头发', 'hair'),
    ('披风', 'cape|cloak|mantle'),
    ('手臂', 'arm|elbow|shoulder'),
    ('手', 'hand|finger|wrist'),
    ('裙摆', 'dress|dresparts|skirt|frill'),
    ('飘带', 'string|ribbon'),
    ('武器', 'weapon|sword|spear'),
    ('腿脚', 'leg|foot|toe|knee'),
    ('头脸', 'head|horn|eye|mouth|neck|face'),
    ('躯干', 'body|hip|spine|waist|chest|breast'),
    ('尾巴', 'tail'),
]


def group(name):
    return next((label for label, rx in RULES if re.search(rx, name, re.I)), '其他')


def rig(doc, m, prefix):
    bones = doc['bones']
    parts = []
    lookup = {b['pathID']: b['spineIndex'] for b in m['bones']}
    skin = next(s['attachments'] for s in doc['skins'] if s['name'] == 'default')
    binds = {}
    for mid, mesh in m['meshes'].items():
        binds[mid] = {
            str(lookup[b]): [bp[k] for k in ('e20', 'e21', 'e22', 'e10', 'e11', 'e12')]
            for b, bp in zip(mesh['boneTransformIDs'], mesh['bindPoses'])
            if b in lookup
        }
    for slot in doc['slots']:
        n = slot.get('attachment')
        a = skin.get(slot['name'], {}).get(n, {})
        v = m['attachments'].get(n, {})
        if a.get('type') != 'mesh' or str(v.get('textureID')) not in m['textures']:
            continue
        weights = Counter()
        src = a['vertices']
        j = 0
        if len(src) != len(a['uvs']):
            while j < len(src):
                count = src[j]
                j += 1
                for _ in range(count):
                    weights[bones[src[j]]['name']] += src[j + 3]
                    j += 4
        bn = weights.most_common(1)[0][0] if weights else slot['bone']
        parts.append(
            {k: a[k] for k in ('vertices', 'triangles', 'uvs')}
            | {
                'name': n,
                'anchor': bn,
                'group': group(bn),
                'tex': prefix + str(v['textureID']),
                'mesh': v['meshID'],
                'bone': slot['bone'],
                'ids': v['vertexIDs'],
            }
        )
        mesh = m['meshes'][v['meshID']]
        bone_id = m['bones'][next(bi for bi, b in enumerate(bones) if b['name'] == bn)]['pathID']
        if bone_id in mesh['boneTransformIDs']:
            bp = mesh['bindPoses'][mesh['boneTransformIDs'].index(bone_id)]
            rest = []
            for idx in v['vertexIDs']:
                pos = mesh['positions'][idx]
                rest.extend(
                    sign
                    * m['pixelsPerUnit']
                    * (
                        sum(bp['e%d%d' % (r, col)] * val for col, val in enumerate(pos))
                        + bp['e%d3' % r]
                    )
                    for r, sign in [(2, -1), (1, 1)]
                )
            parts[-1]['rest'] = rest
    return {
        'bones': bones,
        'parts': parts,
        'binds': binds,
        'pixelsPerUnit': m['pixelsPerUnit'],
        'groups': {b['name']: group(b['name']) for b in bones},
    }


def remove_parts(src, dst, parts):
    """Filter original triangle triplets, preserving material submesh order and untouched vertex streams."""
    bundle = Bundle(src, 'actor')
    by = defaultdict(Counter)
    total = 0
    for p in parts:
        tri, ids = p['triangles'], p['ids']
        by[p['mesh']].update(
            tuple(sorted(ids[i] for i in tri[j : j + 3])) for j in range(0, len(tri), 3)
        )
    for mid, remaining in by.items():
        obj = bundle.obj[int(mid)]
        t = obj.read_typetree()
        raw = bytes(t['m_IndexBuffer'])
        stride = 4 if t.get('m_IndexFormat', 0) else 2
        fmt = '<3' + ('I' if stride == 4 else 'H')
        out = bytearray()
        for sub in t['m_SubMeshes']:
            start, n = sub['firstByte'], sub['indexCount']
            require(
                sub['topology'] == 0 and n % 3 == 0 and start + n * stride <= len(raw),
                'Only complete triangle submeshes supported',
            )
            sub['firstByte'] = len(out)
            kept = 0
            for off in range(start, start + n * stride, 3 * stride):
                trip = tuple(
                    sorted(i + sub.get('baseVertex', 0) for i in struct.unpack_from(fmt, raw, off))
                )
                if remaining[trip]:
                    remaining[trip] -= 1
                    total += 1
                else:
                    out.extend(raw[off : off + stride * 3])
                    kept += 3
            sub['indexCount'] = kept
        require(not +remaining, 'Unmatched source faces: cannot remove this part')
        t['m_IndexBuffer'] = bytes(out)
        bundle.edit(obj, t)
    raw, report = bundle.encode()
    dst.write_bytes(raw)
    return report | {'removedFaces': total}


def valid_prop(k, p, bones):
    require(
        re.fullmatch(r'add_[0-9a-f]{12}', k)
        and isinstance(p, dict)
        and set(p)
        == {'label', 'bone', 'png', 'xy', 'uv', 'tr', 'x', 'y', 'angle', 'scale', 'depth'},
        'Invalid prop schema',
    )
    require(
        p['bone'] in bones and isinstance(p['label'], str) and 0 < len(p['label']) <= 96,
        'Invalid prop name/bone',
    )
    num = lambda n: type(n) in (int, float) and math.isfinite(n) and abs(n) < 1e6
    require(
        all(num(p[k]) for k in ('x', 'y', 'angle', 'scale', 'depth'))
        and 0 < p['scale'] <= 100
        and abs(p['depth']) <= 10,
        'Invalid prop transform',
    )
    xy, uv, tr = p['xy'], p['uv'], p['tr']
    require(
        all(type(a) == list for a in (xy, uv, tr))
        and len(xy) == len(uv)
        and 6 <= len(xy) <= 131070
        and len(xy) % 2 == 0
        and 3 <= len(tr) <= 400000
        and len(tr) % 3 == 0
        and all(num(x) for x in xy + uv)
        and all(type(i) == int and 0 <= i < len(xy) // 2 for i in tr),
        'Invalid prop mesh',
    )
    raw = base64.b64decode(p['png'], validate=True)
    with Image.open(io.BytesIO(raw)) as im:
        require(im.format == 'PNG' and max(im.size) <= 4096, 'Use a PNG at most 4096 × 4096')
        im.verify()


def install_props(doc, props, im):
    skin = next(s['attachments'] for s in doc['skins'] if s['name'] == 'default')
    registry = []
    for k, p in props.items():
        require(k not in skin, 'Prop name already in source')
        (im / (k + '.png')).write_bytes(base64.b64decode(p['png']))
        c = math.cos(math.radians(p['angle'])) * p['scale']
        s = math.sin(math.radians(p['angle'])) * p['scale']
        xy = p['xy']
        v = []
        for x, y in zip(xy[::2], xy[1::2]):
            v.extend([p['x'] + x * c - y * s, p['y'] + x * s + y * c])
        skin[k] = {
            k: {'type': 'mesh', 'path': k, 'uvs': p['uv'], 'vertices': v, 'triangles': p['tr']}
        }
        doc['slots'].append({'name': k, 'attachment': k, 'bone': p['bone']})
        registry.append({'slot': k, 'attachment': k, 'depth': p['depth']})
    return registry


def sequence_curves(bundle):
    rows = {o.path_id: (c, t) for o, c, t in bundle.behaviors()}
    trs = {
        o.read().m_GameObject.path_id: (o.path_id, o.read().m_Father.path_id)
        for o in bundle.of('Transform')
    }
    parents = dict(trs.values())
    cont = {
        trs[t['m_GameObject']['m_PathID']][0]: t['affectedObjectPath']
        for c, t in rows.values()
        if c == 'USTimelineContainer'
    }
    out = {}
    for c, t in rows.values():
        if c != 'USTimelineProperty':
            continue
        i = trs[t['m_GameObject']['m_PathID']][0]
        visited = set()
        while i and i not in cont:
            require(i not in visited, 'Timeline cycle')
            visited.add(i)
            i = parents.get(i, 0)
        target = cont.get(i, '')
        if target != '/Actor' and not target.startswith(('/Cameras/', '/AllEffects/')):
            continue
        for ref in t['propertyList']:
            p = rows[ref['m_PathID']][1]
            prop = p['propertyName']
            if prop not in ('position', 'eulerAngles', 'localScale', 'fieldOfView'):
                continue
            for j, ref in enumerate(p['curves']):
                ci = ref['m_PathID']
                cv = rows[ci][1]
                keys = cv['animationCurve']['m_Curve']
                internal = {}
                axis = 'xyz'[j] if j < 3 else str(j)
                for r in cv['internalKeyframes']:
                    ix = r['m_PathID']
                    key = rows[ix][1]
                    internal.setdefault((key['time'], key['value']), []).append(ix)

                def slope(x):
                    return x if math.isfinite(x) else None

                def row(k):
                    ids = internal.get((k['time'], k['value']), [])
                    return {
                        'time': k['time'],
                        'v': k['value'],
                        'a': slope(k['inSlope']),
                        'b': slope(k['outSlope']),
                        'key': str(ids[0]) if len(ids) == 1 and not k.get('weightedMode') else None,
                    }

                out[str(ci)] = {
                    'target': target,
                    'prop': prop,
                    'axis': axis,
                    'keys': [row(k) for k in keys],
                    'editable': target.startswith('/Cameras/'),
                }
    return out


def apply_camera_keys(seq, changes):
    curves = sequence_curves(seq)
    for ci, ed in changes.items():
        row = curves[ci]
        require(row['editable'], 'Not a camera curve')
        o = seq.obj[int(ci)]
        ct = o.read_typetree()
        keys = ct['animationCurve']['m_Curve']
        for idx, val in ed.items():
            i = int(idx)
            key = row['keys'][i]
            require(
                key['key']
                and math.isfinite(val)
                and (row['prop'] != 'fieldOfView' or 1 <= val <= 179),
                'Unsupported camera key',
            )
            ko = seq.obj[int(key['key'])]
            kt = ko.read_typetree()
            require(kt['curve']['m_PathID'] == int(ci), 'Camera key belongs to another curve')
            kt['value'] = val
            keys[i]['value'] = val
            seq.edit(ko, kt)
        seq.edit(o, ct)


def bake_cutin(project, m, names):
    """Sample actual 3D skin in root-local coordinates. Sequence supplies the root transform."""
    import numpy as np, zlib
    from analysis.spine_bridge.clip import decode_clip
    from analysis.spine_bridge.common import matrix, q_euler, curve_value
    from analysis.spine_bridge.bundle import load_bundle

    env, _ = load_bundle((project / 'source/model.bundle').read_bytes())
    objs = {str(o.path_id): o for o in env.objects}
    bones = m['bones']
    by = {b['relativePath']: i for i, b in enumerate(bones)}
    ids = {b['pathID']: i for i, b in enumerate(bones)}
    hashes = defaultdict(set)
    for path in by:
        hashes[zlib.crc32(path.encode('utf8'))].add(path)
    tpl = [
        [
            list(b[k][a] for a in ('xyzw' if k == 'rotation' else 'xyz'))
            for k in ('position', 'rotation', 'scale')
        ]
        for b in bones
    ]
    meshes = {}
    fps = 30
    for mid, mesh in m['meshes'].items():
        bp = np.array(
            [[[p['e%d%d' % (r, c)] for c in range(4)] for r in range(4)] for p in mesh['bindPoses']]
        )
        v = np.array(mesh['positions'])
        v = np.c_[v, np.ones(len(v))]
        bi = np.array(mesh['boneIndices'])
        weights = np.array(mesh['boneWeights'])
        local = np.einsum('vkij,vj->vki', bp[bi], v) * weights[:, :, None]
        mesh_bones = np.array([ids[i] for i in mesh['boneTransformIDs']])[bi]
        meshes[mid] = (local, mesh_bones)
    result = {}
    for name in names:
        a = m['animations'][name]
        clip = decode_clip(objs[a['pathID']].read_typetree(), hashes)
        tracks = []
        for b in clip['bindings']:
            if len(b['paths']) != 1 or b['property'] == 'non-transform':
                continue
            idx = by[b['paths'][0]]
            prop = b['property']
            require(
                prop
                in ('m_LocalPosition', 'm_LocalRotation', 'm_LocalScale', 'localEulerAnglesRaw'),
                'Unmapped cut-in transform',
            )
            tracks.append((idx, prop, b['channels']))
        frames = {mid: [] for mid in meshes}
        for frame in range(math.ceil(a['duration'] * fps) + 1):
            time = clip['start'] + min(a['duration'], frame / fps)
            trs = [list(b) for b in tpl]
            for i, prop, chs in tracks:
                v = [curve_value(c, time) for c in chs]
                j = {
                    'm_LocalPosition': 0,
                    'm_LocalRotation': 1,
                    'm_LocalScale': 2,
                    'localEulerAnglesRaw': 1,
                }[prop]
                trs[i][j] = q_euler(v) if prop == 'localEulerAnglesRaw' else v
            mats = np.empty((len(bones), 4, 4))
            mats[0] = np.eye(4)
            for i in range(1, len(bones)):
                mats[i] = mats[ids[bones[i]['parent']]] @ matrix(*trs[i])
            for mid, (loc, bi) in meshes.items():
                frames[mid].append(
                    np.einsum('vkij,vkj->vi', mats[bi, :, :], loc)[:, :3].astype('<f4')
                )
        result[name] = {
            'fps': fps,
            'meshes': {
                mid: {
                    'count': len(rows[0]),
                    'frames': len(rows),
                    'data': base64.b64encode(np.array(rows).tobytes()).decode('ascii'),
                }
                for mid, rows in frames.items()
            },
        }
    return result
