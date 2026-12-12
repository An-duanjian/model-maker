"""Read posed meshes from the candidate's Transform hierarchy and skin weights."""
import base64
import io
from collections import defaultdict
from zlib import crc32

import numpy as np
from UnityPy.helpers.MeshHelper import MeshHandler

from analysis.spine_bridge.clip import decode_clip
from analysis.spine_bridge.common import curve_value, matrix, q_euler
from contract import require, sha
from geometry import part_faces


TRANSFORM_TRACKS = {
    'm_LocalPosition': 0,
    'm_LocalRotation': 1,
    'localEulerAnglesRaw': 1,
    'm_LocalScale': 2,
}


def native_matrices(bundle, mapping, clip_id, time, added_bones=()):
    bones = [*mapping['bones'], *added_bones]
    paths = {b['relativePath']: b['pathID'] for b in bones}
    hashes = defaultdict(set)
    for path in paths:
        hashes[crc32(path.encode('utf8', 'surrogateescape'))].add(path)
    local, parent = {}, {}
    for b in bones:
        oid = b['pathID']
        obj = bundle.obj[int(oid)]
        require(obj.type.name == 'Transform', '候选骨骼类型改变：' + oid)
        node = obj.read_typetree()
        parent[oid] = str(node['m_Father']['m_PathID'])
        require(parent[oid] == b['parent'], '候选骨骼父节点改变：' + oid)
        local[oid] = [[node[key][a] for a in axes] for key, axes in (
            ('m_LocalPosition', 'xyz'), ('m_LocalRotation', 'xyzw'), ('m_LocalScale', 'xyz'),
        )]
    obj = bundle.obj[int(clip_id)]
    require(obj.type.name == 'AnimationClip', '候选动作类型改变')
    clip = decode_clip(obj.read_typetree(), hashes)
    at = clip['start'] + time
    require(clip['start'] <= at <= clip['end'] + 1e-7, '采样时刻不在候选动作内')
    for b in clip['bindings']:
        prop = b['property']
        if prop not in TRANSFORM_TRACKS or not b['paths']:
            continue
        require(len(b['paths']) == 1, '候选骨骼路径哈希有歧义')
        v = [curve_value(c, at) for c in b['channels']]
        local[paths[b['paths'][0]]][TRANSFORM_TRACKS[prop]] = q_euler(v) if prop == 'localEulerAnglesRaw' else v
    result = {}
    for b in bones:
        oid = b['pathID']
        m = np.asarray(matrix(*local[oid]))
        up = parent[oid]
        require(up not in local or up in result, '候选骨骼排序无效')
        result[oid] = result[up] @ m if up in result else m
    fade_attribute = (crc32(b'_fade') & 0x0fffffff) | 0x80000000
    fades = {p: curve_value(b['channels'][0], at) for b in clip['bindings']
             if b['binding']['typeID'] == 137 and b['binding']['attribute'] == fade_attribute for p in b['paths']}
    return result, fades


def _skin_mesh(obj, h, rt, transform, mats):
    vertices = np.c_[np.asarray(h.m_Vertices), np.ones(len(h.m_Vertices))]
    if transform is not None:
        return (vertices @ mats[str(transform)].T)[:, :3]
    binds = obj.read_typetree()['m_BindPose']
    nodes = [mats[str(x['m_PathID'])] for x in rt['m_Bones']]
    require(nodes and len(nodes) == len(binds), '候选蒙皮绑定数量不一致')
    bind = np.array([[[p[f'e{r}{c}'] for c in range(4)] for r in range(4)] for p in binds])
    indices = np.asarray(h.m_BoneIndices, dtype=int)
    weights = h.m_BoneWeights
    if weights is None and indices.shape == (len(vertices), 1):
        weights = np.ones_like(indices)
    weights = np.asarray(weights)
    require(indices.ndim == 2 and indices.shape == weights.shape and len(indices) == len(vertices),
            '候选顶点缺少蒙皮权重')
    used = weights != 0
    require(np.all((0 <= indices[used]) & (indices[used] < len(nodes))), '候选骨骼索引越界')
    indices = np.where(used, indices, 0)
    skin = (np.asarray(nodes) @ bind)[indices]
    return np.einsum('vkij,vk,vj->vi', skin[:, :, :3, :], weights, vertices)


def added_parts(bundle, mapping, draft):
    """Resolve private renderers, geometry, and material texture by candidate PPtrs."""
    names = {'spine_prop_' + k: k for k in draft['props']}
    names.update({'studio_' + k: k for k in draft['marks']})
    swap_names=set()
    if draft.get('swaps'):
        from studio_swaps import private_names
        for key in draft['swaps']:
            old,new=private_names(key)
            names.update({old:key,new:'swap_'+key}); swap_names.update((key,'swap_'+key))
    nodes, items, assets, issues = [], {}, {}, {}
    if not names:
        return nodes, items, assets, issues
    paths = {int(b['pathID']): b['relativePath'] for b in mapping['bones']}
    bone_names = {int(b['pathID']): b['spineName'] for b in mapping['bones']}

    def register(tid):
        if tid not in paths:
            node = bundle.obj[tid].read_typetree()
            parent = node['m_Father']['m_PathID']
            require(parent in paths, '新增变换的父骨未配对')
            go = bundle.obj[node['m_GameObject']['m_PathID']].read_typetree()
            paths[tid] = (paths[parent] + '/' + go['m_Name']).lstrip('/')
            nodes.append(dict(pathID=str(tid), parent=str(parent), relativePath=paths[tid]))
            bone_names[tid] = bone_names[parent]
        return paths[tid]

    for go in bundle.of('GameObject'):
        tree = go.read_typetree()
        key = names.get(tree['m_Name'])
        if not key:
            continue
        try:
            require(key not in assets, '候选包存在重名新增部件')
            components = [bundle.obj[c['component']['m_PathID']] for c in tree['m_Component']]
            comp = {o.type.name: o for o in components}
            trans = comp['Transform']
            path = register(trans.path_id)
            renderer = comp.get('SkinnedMeshRenderer') or comp['MeshRenderer']
            rt = renderer.read_typetree()
            if renderer.type.name == 'SkinnedMeshRenderer':
                mesh_id = rt['m_Mesh']['m_PathID']
                joints = [b['m_PathID'] for b in rt['m_Bones']]
                for tid in joints:
                    register(tid)
                rigid = None
            else:
                mesh_id = comp['MeshFilter'].read_typetree()['m_Mesh']['m_PathID']
                rigid = trans.path_id
                joints = [rigid]
            obj = bundle.obj[mesh_id]
            h = MeshHandler(obj.read())
            h.process()
            material = bundle.obj[rt['m_Materials'][0]['m_PathID']]
            props = material.read_typetree()['m_SavedProperties']
            main = dict(props['m_TexEnvs'])['_MainTex']
            tex = bundle.obj[main['m_Texture']['m_PathID']]
            buffer = io.BytesIO()
            tex.read().image.save(buffer, format='PNG')
            uv = np.asarray(h.m_UV0)[:, :2].copy()
            uv[:, 1] = 1 - uv[:, 1]
            tr = [i for sub in h.get_triangles() for face in sub for i in face]
            assets[key] = dict(mesh=str(mesh_id), renderer=str(renderer.path_id), material=str(material.path_id),
                               texture=str(tex.path_id), bones=[bone_names[i] for i in joints],
                               uv=uv.ravel().tolist(), tr=tr, png=base64.b64encode(buffer.getvalue()).decode())
            fade = dict(props['m_Floats']).get('_fade', 1.) if key in swap_names or draft['marks'].get(key, {}).get('effect') == 'opacity' else 1.
            items[key] = (obj, h, rt, rigid, path, fade, tree['m_IsActive'] and rt['m_Enabled'])
        except (ValueError, KeyError, IndexError, TypeError) as e:
            issues[key] = str(e)
            items.pop(key, None)
            assets.pop(key, None)
    for key in names.values():
        if key not in items:
            issues.setdefault(key, '候选包缺少该部件的渲染对象')
    return nodes, items, assets, issues


def sample_bundle(bundle, mapping, parts, clip, time, added=None):
    nodes, items, assets, issues = added or ([], {}, {}, {})
    mats, fades = native_matrices(bundle, mapping, mapping['animations'][clip]['pathID'], time, nodes)
    ppu = mapping['pixelsPerUnit']
    positions, skipped = {}, []
    by_renderer = defaultdict(list)
    for p in parts:
        by_renderer[p['renderer']].append(p)
    meshes, filters = {}, None
    for renderer, group in by_renderer.items():
        ro = bundle.obj[int(renderer)]
        rt = ro.read_typetree()
        transform = None
        if ro.type.name == 'SkinnedMeshRenderer':
            mid = rt['m_Mesh']['m_PathID']
        else:
            require(ro.type.name == 'MeshRenderer', '候选渲染器类型改变')
            if filters is None:
                transforms = {int(b['gameObjectID']): int(b['pathID']) for b in mapping['bones']}
                filters = {}
                for f in bundle.of('MeshFilter'):
                    node = f.read_typetree()
                    go = node['m_GameObject']['m_PathID']
                    if go in transforms:
                        filters[go] = (node['m_Mesh']['m_PathID'], transforms[go])
            mid, transform = filters[rt['m_GameObject']['m_PathID']]
        # Some export stages (e.g. per-part masks) give a renderer a private
        # mesh. Follow its actual candidate pointer, not the source PathID.
        if mid not in meshes:
            obj = bundle.obj[mid]
            h = MeshHandler(obj.read())
            h.process()
            got_faces = {tuple(sorted(f)) for sub in h.get_triangles() for f in sub}
            meshes[mid] = (obj, h, got_faces)
        obj, h, got_faces = meshes[mid]
        comparable = []
        for p in group:
            if max(p['ids']) >= len(h.m_Vertices) or not all(f in got_faces for f in part_faces(p)):
                skipped.append(p['name'])
            else:
                comparable.append(p)
        if not comparable:
            continue
        xyz = _skin_mesh(obj, h, rt, transform, mats)
        for p in comparable:
            xy = xyz[p['ids']][:, [2, 1]] * [-ppu, ppu]
            positions[p['name']] = xy.ravel().tolist()
    opacity = {}
    for name, (obj, h, rt, rigid, path, fade, enabled) in items.items():
        xyz = _skin_mesh(obj, h, rt, rigid, mats)
        positions[name] = (xyz[:, [2, 1]] * [-ppu, ppu]).ravel().tolist()
        opacity[name] = fades.get(path, fade) if enabled else 0.
    return {
        'clip': clip,
        'time': time,
        'sha256': sha(bundle.raw),
        'bones': {
            b['spineName']: [m[2, 2], -m[2, 1], -m[1, 2], m[1, 1], -ppu * m[2, 3], ppu * m[1, 3]]
            for b in mapping['bones'] for m in [mats[b['pathID']]]
        },
        'positions': positions,
        'opacity': opacity,
        'issues': {**{name: '原件拓扑无法配对' for name in skipped}, **issues},
        'unmatchedParts': skipped,
        'runtimePlaybackVerified': False,
    }
