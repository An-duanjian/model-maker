"""Planar authoring policy and same-skin artwork replacement on native Unity meshes."""

import base64, copy, io, math, struct
from collections import Counter, defaultdict, deque
import attrs
from PIL import Image
from contract import Bundle, require, sha
from analysis.spine_bridge.writeback import patch_mesh
from UnityPy.helpers.MeshHelper import MeshHandler


def protect(st):
    bones = st.mapping['bones']
    names = {b['pathID']: b['spineName'] for b in bones}
    parents = {b['spineName']: b['parent'] for b in bones}
    id_by_name = {b['spineName']: b['pathID'] for b in bones}
    rank = {b['spineName']: b['spineIndex'] for b in bones}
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
        p['inherit'] = (
            not msg
            and min(r - l, b - top) > 0
            and all(shared[p['mesh']][i] == 1 for i in ids)
            and len(ids) == len(set(ids))
            and not a.get('previewUvAdjusted')
            and min(u + v) >= -1e-7
            and max(u + v) <= 1.0000001
        )
        # Scale about the source joint nearest the root of this piece's actual influences.
        root = min(weights, key=rank.get)
        bp = mesh['bindPoses'][mesh['boneTransformIDs'].index(id_by_name[root])]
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
    for mid, m in st.mesh.items():
        m['locked'] = sorted(locked[mid])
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
    original = set(b.obj)
    next_id = max(original) + 1
    newids = []
    by = defaultdict(list)
    summary = []

    def clone(o, t):
        nonlocal next_id
        require(next_id < 2**63, 'No free PathID')
        n = attrs.evolve(o, path_id=next_id, byte_start=0, byte_size=0, data=None)
        next_id += 1
        o.assets_file.objects[n.path_id] = n
        b.obj[n.path_id] = n
        b.original[n.path_id] = 'new'
        b.edit(n, t)
        newids.append(n.path_id)
        return n.path_id

    def ref(i):
        return {'m_FileID': 0, 'm_PathID': i}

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
        tid = clone(tex, tt)
        mt['m_Name'] = nm
        main = next(v for k, v in mt['m_SavedProperties']['m_TexEnvs'] if k == '_MainTex')
        require(main['m_Texture'] == ref(tex.path_id), 'Not a dedicated _MainTex slot')
        main.update(m_Texture=ref(tid), m_Scale={'x': 1.0, 'y': 1.0}, m_Offset={'x': 0.0, 'y': 0.0})
        mid = clone(mat, mt)
        by[p['mesh']].append((p, e, mid, int(a['materialID'])))
    for mid, items in by.items():
        o = b.obj[int(mid)]
        t = o.read_typetree()
        d = o.read()
        ch = d.m_VertexData.m_Channels[4]
        require(ch.format in (0, 1) and ch.dimension == 2, 'Expected ordinary float UV0')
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
        s = 4 if t.get('m_IndexFormat') else 2
        fmt = '<3' + ('I' if s == 4 else 'H')
        for j, (p, e, _, __) in enumerate(items):
            ids = p['ids']
            tr = p['triangles']
            for k in range(0, len(tr), 3):
                key = tuple(sorted(ids[v] for v in tr[k : k + 3]))
                require(key not in targets, 'Shared face')
                targets[key] = j
            for i, (dy, dz) in zip(ids, p['spanYZ']):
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
            start, n = sub['firstByte'], sub['indexCount']
            require(sub['topology'] == 0 and n % 3 == 0, 'Not triangle geometry')
            sub['firstByte'] = len(out)
            for k in range(start, start + n * s, 3 * s):
                face = struct.unpack_from(fmt, index, k)
                key = tuple(sorted(v + sub['baseVertex'] for v in face))
                j = targets.pop(key, None)
                if j is None:
                    out.extend(index[k : k + 3 * s])
                    continue
                require(si_by.setdefault(j, si) == si, 'Part spans multiple material slots')
                add_indices[j].append(face)
            sub['indexCount'] = (len(out) - sub['firstByte']) // s
        require(not targets, 'Source face mismatch')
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
            require(len(mats) == initial, 'Unexpected submesh/material layout')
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
    abo = next(iter(b.of('AssetBundle')))
    ab = abo.read_typetree()
    tbl = ab['m_PreloadTable']
    rebuilt = []
    matched = 0
    for k, entry in ab['m_Container']:
        refs = tbl[entry['preloadIndex'] : entry['preloadIndex'] + entry['preloadSize']]
        entry['preloadIndex'] = len(rebuilt)
        if str(entry['asset']['m_PathID']) == st.mapping['sourceRoot']['gameObjectID']:
            refs = refs + [ref(i) for i in newids]
            matched += 1
        entry['preloadSize'] = len(refs)
        rebuilt.extend(refs)
    require(matched, 'Missing source prefab')
    ab['m_PreloadTable'] = rebuilt
    b.edit(abo, ab)
    raw, report = b.encode()
    dest.write_bytes(raw)
    return report | {'addedObjects': list(map(str, newids)), 'parts': summary}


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
