"""Planar authoring policy and same-skin artwork replacement on native Unity meshes."""

import base64, copy, io, math, struct
from collections import Counter, defaultdict, deque
from PIL import Image
from contract import Bundle, ref, require
from geometry import index_format, part_faces, submesh_faces
from analysis.spine_bridge.writeback import patch_mesh
from UnityPy.helpers.MeshHelper import MeshHandler


def protect(st):
    bones = st.mapping['bones']
    names = {b['pathID']: b['spineName'] for b in bones}
    parents = {b['spineName']: b['parent'] for b in bones}
    id_by_name = {b['spineName']: b['pathID'] for b in bones}
    rank = {b['spineName']: b['spineIndex'] for b in bones}
    bind_index = {mid: {bid: i for i, bid in reversed(list(enumerate(m['boneTransformIDs'])))}
                  for mid, m in st.mapping['meshes'].items()}
    blocked = set()
    shared = defaultdict(Counter)
    locked = defaultdict(set)
    tx = set()
    for p in st.pose_data['parts']:
        shared[p['mesh']].update(set(p['ids']))
    for p in st.pose_data['parts']:
        a = st.mapping['attachments'][p['name']]
        mesh = st.mapping['meshes'][p['mesh']]
        ids = p['ids']
        vs = [mesh['positions'][i] for i in ids]
        dx = max(v[0] for v in vs) - min(v[0] for v in vs)
        weights = Counter()
        for i in ids:
            for bi, w in zip(mesh['boneIndices'][i], mesh['boneWeights'][i]):
                if w > 1e-8:
                    weights[names[mesh['boneTransformIDs'][bi]]] += w
        msg = (
            '原始顶点有深度差'
            if dx > 1e-5
            else '原始绑定不是可逆平面投影' if not a['editableVertices'] else ''
        )
        p.update(renderer=str(a['rendererID']), lock=msg, depthSpread=dx, influences=list(weights))
        if msg:
            locked[p['mesh']].update(ids)
            tx.add(p['tex'])
            blocked.update(weights)
        u, v = p['uvs'][::2], p['uvs'][1::2]
        _, w, h = st.textures[p['tex']]
        l = max(0, math.floor(min(u) * w) - 1)
        top = max(0, math.floor(min(v) * h) - 1)
        r = min(w, math.ceil(max(u) * w) + 1)
        b = min(h, math.ceil(max(v) * h) + 1)
        p['crop'] = [l, top, r - l, b - top]
        p['newUV'] = [
            (val * (w if j % 2 == 0 else h) - (l if j % 2 == 0 else top))
            / max(1, (r - l if j % 2 == 0 else b - top))
            for j, val in enumerate(p['uvs'])
        ]
        p['material'] = str(a.get('materialID', ''))
        p['repeatUV'] = any(a.get('previewUvTileOffset') or ())
        p['adjustedUV'] = bool(a.get('previewUvAdjusted') or min(u + v) < -1e-7 or max(u + v) > 1.0000001)
        p['inherit'] = (
            not msg
            and min(r - l, b - top) > 0
            and all(shared[p['mesh']][i] == 1 for i in ids)
            and len(ids) == len(set(ids))
            and not p['adjustedUV']
        )
        # Scale about the source joint nearest the root of this piece's actual influences.
        root = min(weights, key=rank.get)
        bp = mesh['bindPoses'][bind_index[p['mesh']][id_by_name[root]]]
        pivot = min(
            vs,
            key=lambda pos: sum(
                (sum(bp[f'e{i}{j}'] * pos[j] for j in range(3)) + bp[f'e{i}3']) ** 2 for i in (1, 2)
            ),
        )
        p['spanYZ'] = [[v[1] - pivot[1], v[2] - pivot[2]] for v in vs]
        p['pivot'] = pivot
    for bn in list(blocked):
        while bn in parents and parents[bn] in names:
            bn = names[parents[bn]]
            blocked.add(bn)
    st.mesh.locked = locked
    for p in st.pose_data['parts']:
        p['protectedBone'] = any(b in blocked for b in p['influences'])
    st.locked_verts = locked
    st.locked_bones = blocked
    st.locked_tex = tx


def validate_skin(p, ed):
    require(p['inherit'] and not p['lock'], '非平面、共享顶点或不保真的 UV：禁止继承写回')
    require(
        isinstance(ed, dict)
        and set(ed) == {'png', 'wide', 'high'}
        and all(type(ed[k]) in (int, float) and 0.05 <= ed[k] <= 8 for k in ('wide', 'high')),
        '尺寸倍率限 0.05–8',
    )
    raw = base64.b64decode(ed['png'], validate=True)
    with Image.open(io.BytesIO(raw)) as im:
        require(im.format == 'PNG' and max(im.size) <= 4096, '使用最大 4096 × 4096 PNG')
        im.verify()


def inherit_build(st, src, dest, edits):
    b = Bundle(src, 'actor')
    by = defaultdict(list)
    summary = []
    for name, e in edits.items():
        p = st.by_part[name]
        validate_skin(p, e)
        a = st.mapping['attachments'][name]
        tex = b.obj[int(a['textureID'])]
        mat = b.obj[int(a['materialID'])]
        tt = tex.read_typetree()
        mt = mat.read_typetree()
        nm = 'studio_skin_' + name
        with Image.open(io.BytesIO(base64.b64decode(e['png']))) as im:
            im = im.convert('RGBA')
            pixels = im.transpose(Image.Transpose.FLIP_TOP_BOTTOM).tobytes()
            tt.update(
                m_Name=nm,
                m_Width=im.width,
                m_Height=im.height,
                m_MipCount=1,
                m_TextureFormat=4,
                m_CompleteImageSize=len(pixels),
                m_StreamData={'path': '', 'offset': 0, 'size': 0},
            )
            tt['image data'] = pixels
        tid = b.clone(tex, tt)
        mt['m_Name'] = nm
        main = next(v for k, v in mt['m_SavedProperties']['m_TexEnvs'] if k == '_MainTex')
        require(main['m_Texture'] == ref(tex.path_id), '该部件没有独立的 _MainTex 贴图槽')
        main.update(m_Texture=ref(tid), m_Scale={'x': 1.0, 'y': 1.0}, m_Offset={'x': 0.0, 'y': 0.0})
        mid = b.clone(mat, mt)
        by[p['mesh']].append((p, e, mid, int(a['materialID'])))
    for mid, items in by.items():
        o = b.obj[int(mid)]
        t = o.read_typetree()
        d = o.read()
        ch = d.m_VertexData.m_Channels[4]
        require(ch.format in (0, 1) and ch.dimension == 2, '仅支持二维浮点 UV0 坐标')
        stream = MeshHandler(d).get_streams(
            d.m_VertexData.m_Channels, d.m_VertexData.m_VertexCount
        )[ch.stream]
        pos = {}
        targets = {}
        si_by = {}
        add_indices = [[] for _ in items]
        vpos = st.mesh[mid]['positions']
        origsubs = t['m_SubMeshes']
        index = bytes(t['m_IndexBuffer'])
        s, fmt = index_format(t)
        for j, (p, e, _, __) in enumerate(items):
            for key in part_faces(p):
                require(key not in targets, '多个部件共享同一三角面')
                targets[key] = j
            for i, (dy, dz) in zip(p['ids'], p['spanYZ']):
                x, y, z = vpos[i]
                pos[i] = [x, y + dy * (e['high'] - 1), z + dz * (e['wide'] - 1)]
        patch_mesh(t, o, pos)
        raw = bytearray(t['m_VertexData']['m_DataSize'])
        for p, e, _, __ in items:
            for i, u, v in zip(p['ids'], p['newUV'][::2], p['newUV'][1::2]):
                struct.pack_into(
                    '<2' + ('f' if ch.format == 0 else 'e'),
                    raw,
                    stream.offset + i * stream.stride + ch.offset,
                    u,
                    1 - v,
                )
        t['m_VertexData']['m_DataSize'] = bytes(raw)
        out = bytearray()
        initial = len(origsubs)
        for si, sub in enumerate(origsubs):
            n = sub['indexCount']
            require(sub['topology'] == 0 and n % 3 == 0, '该网格含非三角形图元')
            faces = submesh_faces(index, sub, s, fmt)
            sub['firstByte'] = len(out)
            for data, face, key in faces:
                j = targets.pop(key, None)
                if j is None:
                    out.extend(data)
                    continue
                require(si_by.setdefault(j, si) == si, '此分片跨多个材质槽，无法安全写回')
                add_indices[j].append(face)
            sub['indexCount'] = (len(out) - sub['firstByte']) // s
        require(not targets, '找不到对应的原始三角面')
        for j, faces in enumerate(add_indices):
            sub = copy.deepcopy(origsubs[si_by[j]])
            sub.update(firstByte=len(out), indexCount=len(faces) * 3)
            origsubs.append(sub)
            for f in faces:
                out.extend(struct.pack(fmt, *f))
        t['m_IndexBuffer'] = bytes(out)
        b.edit(o, t)
        for ro in b.of('SkinnedMeshRenderer'):
            rt = ro.read_typetree()
            if rt['m_Mesh'] != ref(int(mid)):
                continue
            mats = rt['m_Materials']
            require(len(mats) == initial, '子网格与材质槽布局不匹配')
            for j, (p, e, material, orig) in enumerate(items):
                old = mats[si_by[j]]
                mats.append(ref(material) if old == ref(orig) else copy.deepcopy(old))
            # Keep original conservative renderer bounds and expand by maximum local displacement.
            for ax, k in enumerate('xyz'):
                rt['m_AABB']['m_Extent'][k] += max(abs(pos[i][ax] - vpos[i][ax]) for i in pos)
            b.edit(ro, rt)
        summary.extend(
            {
                'part': p['name'],
                'faces': len(add_indices[j]),
                'bones': p['influences'],
                'wide': e['wide'],
                'high': e['high'],
            }
            for j, (p, e, _, __) in enumerate(items)
        )
    # Add the private texture/material to the selected prefab preload range, keep all original objects.
    b.preload_with(st.mapping['sourceRoot']['gameObjectID'], '找不到原始预制体')
    raw, report = b.encode()
    dest.write_bytes(raw)
    return report | {'addedObjects': list(map(str, b.added)), 'parts': summary}


def usage(camera, motion=None):
    send = defaultdict(set)
    if motion:
        for _, c, t in motion.behaviors():
            if c != 'PlayMakerFSM':
                continue
            for s in t['fsm']['states']:
                d = s['actionData']
                starts = d['actionStartIndex'] + [len(d['paramName'])]
                for j, a in enumerate(d['actionNames']):
                    if a.split('.')[-1] != 'FGOUniqueBattleCamera':
                        continue
                    for i in range(starts[j], starts[j + 1]):
                        if d['paramName'][i] == 'eventname' and d['paramDataType'][i] == 18:
                            param = d['fsmStringParams'][d['paramDataPos'][i]]
                            if not param['useVariable']:
                                send[param['value']].add(s['name'])
    out = {}
    for o, c, t in camera.behaviors():
        if c != 'PlayMakerFSM':
            continue
        f = t['fsm']
        edges = defaultdict(list)
        glob = defaultdict(list)
        for tr in f['globalTransitions']:
            glob[tr['toState']].append(tr['fsmEvent']['name'])
        for s in f['states']:
            for tr in s['transitions']:
                edges[tr['toState']].append([s['name'], tr['fsmEvent']['name']])
        for s in f['states']:
            n = s['name']
            seen = {n}
            q = deque([(n, 0)])
            entries = []
            while q:
                k, depth = q.popleft()
                for ev in glob[k]:
                    entries.append({'event': ev, 'entry': k, 'senders': sorted(send[ev])})
                if depth < 3:
                    for src, ev in edges[k]:
                        if src not in seen:
                            seen.add(src)
                            q.append((src, depth + 1))
            out[str(o.path_id) + ':' + n] = {
                'before': edges[n],
                'after': [[r['fsmEvent']['name'], r['toState']] for r in s['transitions']],
                'entries': entries,
                'start': f['startState'] == n,
            }
    return out
