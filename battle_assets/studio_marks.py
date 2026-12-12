"""Independent surface ink: a private scale pulse, or a material-only alpha pulse.
The source material, source mesh and existing animation channels are never rewritten here.
"""

from __future__ import annotations
from collections import defaultdict
import base64, copy, io, math, re, struct, zlib
from PIL import Image
from UnityPy.helpers.MeshHelper import MeshHandler
from contract import Bundle, ref, require
from geometry import part_faces
from analysis.spine_bridge.clip import decode_clip


def xyz(q):
    return dict(zip('xyz', q))


def crc(path):
    return zlib.crc32(path.encode('utf8'))


def apply(bind, p):
    return [sum(bind[f'e{r}{c}'] * p[c] for c in range(3)) + bind[f'e{r}3'] for r in range(3)]


def validate_marks(st, d, check):
    marks = d['marks']
    with check.at('mark.limit'):
        require(len(marks) <= 8, '单次最多 8 个独立印记')
    for k, v in marks.items():
        with check.at('mark.invalid', 'parts', k):
            require(
                re.fullmatch(r'mark_[a-z0-9_]{1,40}', k)
                and v.get('effect', 'scale') in ('scale', 'opacity', 'static')
                and v.get('scope', 'single') in ('single', 'all')
                and v.get('timing', 'tempo') in ('tempo', 'fit')
                and (v.get('timing') != 'fit' or v.get('effect') == 'opacity')
                and set(v) - {'effect', 'scope', 'timing', 'visibleFrames'}
                == {
                    'label',
                    'source',
                    'over',
                    'png',
                    'uv',
                    'triangle',
                    'bary',
                    'clip',
                    'cycles',
                    'amplitude',
                },
                '印记格式不匹配',
            )
            p = st.by_part[v['source']]
            require(p['inherit'] and not p['lock'], '印记必须绑定可编辑平面部件')
            front = st.by_part[v['over']]
            require(
                front['mesh'] == p['mesh']
                and st.mapping['attachments'][front['name']]['rendererID']
                == st.mapping['attachments'][p['name']]['rendererID']
                and st.pose_data['parts'].index(front) >= st.pose_data['parts'].index(p),
                '遮挡参考必须是同一渲染器上的前层',
            )
            require(
                v['source'] not in d['hidden']
                and v['source'] not in d['skins']
                and not any(str(i) in d['vertices'].get(p['mesh'], {}) for i in p['ids']),
                '印记底片被移除或改变形状：请先移除印记再重新定位',
            )
            require(
                isinstance(v['label'], str)
                and 0 < len(v['label']) <= 96
                and v['clip'] in st.mapping['animations'],
                '印记名称或动作无效',
            )
            require(
                type(v['cycles']) is int
                and 1 <= v['cycles'] <= 8
                and type(v['amplitude']) in (int, float)
                and 0 <= v['amplitude'] <= (1 if v.get('effect') == 'opacity' else 0.5),
                '透明度峰值限 0–100%，缩放限 0–50%，每段 1–8 次',
            )
            if 'visibleFrames' in v:
                window = v['visibleFrames']
                rate = st.clip_rates[v['clip']]
                require(v.get('effect') == 'opacity' and v.get('scope', 'single') == 'single'
                        and isinstance(window, list) and len(window) == 2
                        and all(type(f) is int for f in window)
                        and 0 <= window[0] <= window[1] <= st.mapping['animations'][v['clip']]['duration'] * rate + 1e-4,
                        '显示帧段需要单动作透明表面和动作范围内的起止整帧')
                mo = st.actor.obj[int(st.mapping['animations'][v['clip']]['pathID'])].read_typetree()['m_MuscleClip']
                de = mo['m_Clip']['data']['m_DenseClip']
                require(abs(de['m_SampleRate'] - rate) < 1e-4 and abs(de['m_BeginTime'] - mo['m_StartTime']) < 1e-5
                        and de['m_FrameCount'] > window[1], '该动作的稠密采样无法逐帧写入此显示区间')
            require(
                type(v['triangle']) is int and 0 <= 3 * v['triangle'] < len(p['triangles']),
                '印记中心不在网格内',
            )
            require(
                len(v['bary']) == 3
                and all(type(n) in (int, float) and 0 <= n <= 1 for n in v['bary'])
                and abs(sum(v['bary']) - 1) < 1e-5,
                '印记中心权重错误',
            )
            require(
                len(v['uv']) == 2 * len(p['ids'])
                and all(type(n) in (int, float) and abs(n) < 2048 for n in v['uv']),
                '印记投影不匹配',
            )
            with Image.open(io.BytesIO(base64.b64decode(v['png'], validate=True))) as im:
                require(
                    im.format == 'PNG' and min(im.size) >= 4 and max(im.size) <= 2048,
                    '需要透明边界的 PNG（4–2048 像素）',
                )
                a = im.convert('RGBA').getchannel('A')
                box = a.getbbox()
                require(
                    box and box[0] > 0 and box[1] > 0 and box[2] < im.width and box[3] < im.height,
                    '印记的四边至少需留 1 像素透明边界',
                )


def add_pulses(tree, specs, windows=None):
    # Bindings partition streamed | dense | constant, not one array per bone.
    muscle = tree['m_MuscleClip']
    data = muscle['m_Clip']['data']
    dense = data['m_DenseClip']
    bs = tree['m_ClipBindingConstant']['genericBindings']
    decoded = decode_clip(tree, {})
    n = dense['m_CurveCount']
    frames = dense['m_FrameCount']
    windows = windows or {}
    dur = muscle['m_StopTime'] - muscle['m_StartTime']
    require(dur > 0, '动作时长无效')
    last_frame = round(dur * dense['m_SampleRate'])
    split = data['m_StreamedClip']['curveCount'] + n
    require(
        n
        and frames >= 2
        and not muscle['m_ValueArrayReferencePose']
        and all(x == -1 for x in muscle['m_IndexArray']),
        '此动作的压缩布局尚不能安全追加呼吸轨',
    )
    at = next(
        (j for j, b in enumerate(decoded['bindings']) if b['scalarOffset'] == split),
        len(bs) if split == len(muscle['m_ValueArrayDelta']) else -1,
    )
    require(at >= 0, '不能拆分绑定向量')
    template = next(
        b for b in bs if b['typeID'] == 4 and b['attribute'] == 3 and not b['customType']
    )
    new = []
    old = dense['m_SampleArray']
    samples = []
    paths = {b['path'] for b in bs}
    require(
        len({h for h, _, _, _ in specs}) == len(specs)
        and not any(h in paths for h, _, _, _ in specs),
        '印记动画路径冲突',
    )
    # Float material tracks use bit 31 plus the property CRC28. Keep the colour vector
    # static: _Color.a also changes which pass handles a pixel in AlphaBlendSingleFlat.
    # The shader applies _fade to opacity AND to its pass threshold.
    delta = []
    for h, amp, cycles, mode in specs:
        window = windows.get(h)
        end = amp * (1 - math.cos(math.tau * cycles)) * 0.5
        if mode == 'opacity':
            new.append(
                dict(
                    template,
                    path=h,
                    typeID=137,
                    attribute=(crc('_fade') & 0x0FFFFFFF) | 0x80000000,
                    customType=22,
                )
            )
            start = 0.0
            if window is not None:
                start = amp if window[0] == 0 else 0.0
                end = amp if window[0] <= last_frame <= window[1] else 0.0
            delta.append({'m_Start': start, 'm_Stop': end})
        else:
            new.append(dict(template, path=h))
            delta.extend({'m_Start': 1.0, 'm_Stop': 1.0 + end} for _ in range(3))
    for f in range(frames):
        samples.extend(old[f * n : (f + 1) * n])
        phase = max(
            0,
            min(
                1, (dense['m_BeginTime'] + f / dense['m_SampleRate'] - muscle['m_StartTime']) / dur
            ),
        )
        for h, amp, cycles, mode in specs:
            window = windows.get(h)
            if window is None:
                q = amp * (1 - math.cos(math.tau * cycles * phase)) * 0.5
            else:
                q = amp if window[0] <= min(f, last_frame) <= window[1] else 0.0
            if mode == 'opacity':
                samples.append(q)
            else:
                samples.extend([1 + q] * 3)
    count = len(delta)
    bs[at:at] = new
    dense.update(m_CurveCount=n + count, m_SampleArray=samples)
    muscle['m_ValueArrayDelta'][split:split] = delta
    tree['m_MuscleClipSize'] += count * (4 * frames + 8)


def add_node(b, trees, parent, name, layer, renderer=False, position=None):
    """Clone a new child GameObject and Transform under Transform `parent` and link it in.
    trees caches parent typetrees so several children can be added to one parent.
    Returns (GameObject id, Transform id). With renderer=True the GameObject also lists
    component trid + 1, so the caller must clone the renderer right after this returns."""
    par = b.obj[parent]
    pt = trees.setdefault(parent, par.read_typetree())
    go = b.obj[pt['m_GameObject']['m_PathID']]
    gid = b.next_id
    trid = gid + 1
    b.clone(
        go,
        {
            'm_Component': [
                {'component': ref(x)} for x in ([trid, trid + 1] if renderer else [trid])
            ],
            'm_Layer': layer,
            'm_Name': name,
            'm_Tag': 0,
            'm_IsActive': True,
        },
    )
    tr = {
        'm_GameObject': ref(gid),
        'm_LocalRotation': dict(x=0, y=0, z=0, w=1),
        'm_LocalPosition': xyz(position or [0] * 3),
        'm_LocalScale': xyz([1] * 3),
        'm_Children': [],
        'm_Father': ref(parent),
    }
    b.clone(par, tr)
    pt['m_Children'].append(ref(trid))
    b.edit(par, pt)
    return gid, trid


def clone_texture(b, tex, name, png):
    """A private copy of the source texture that holds the mark's PNG, clamped at its edges."""
    tt = tex.read_typetree()
    with Image.open(io.BytesIO(base64.b64decode(png))) as im:
        pixels = im.convert('RGBA').transpose(Image.Transpose.FLIP_TOP_BOTTOM).tobytes()
        tt.update(
            m_Name=name,
            m_Width=im.width,
            m_Height=im.height,
            m_TextureFormat=4,
            m_MipCount=1,
            m_CompleteImageSize=len(pixels),
            m_StreamData={'path': '', 'offset': 0, 'size': 0},
        )
        tt['image data'] = pixels
    tt['m_TextureSettings'].update(m_WrapU=1, m_WrapV=1, m_WrapW=1)
    return b.clone(tex, tt)


def clone_material(b, mat, tex, tid, name, mode):
    """A private copy of the source material that samples texture tid and draws one step
    after the source skin. 'opacity' sets _fade to 0 for the clips to animate; 'static'
    sets it to 1. Both reset the _Color tint to white."""
    mt = mat.read_typetree()
    mt['m_Name'] = name
    main = next(val for k, val in mt['m_SavedProperties']['m_TexEnvs'] if k == '_MainTex')
    require(main['m_Texture'] == ref(tex.path_id), '不支持原材质的着色器')
    main.update(m_Texture=ref(tid), m_Scale={'x': 1.0, 'y': 1.0}, m_Offset={'x': 0.0, 'y': 0.0})
    # Draw after the source skin; its actual AlphaBlendSingleFlat shader depth-tests both passes.
    # Do not force an always-on-top overlay: closer hair and equipment must still occlude it.
    queue = mt['m_CustomRenderQueue']
    if queue < 0:
        shader = b.obj[mt['m_Shader']['m_PathID']].read_typetree()['m_ParsedForm']
        require(
            all(
                dict(sub['m_Tags']['tags']).get('QUEUE') == 'Transparent'
                for sub in shader['m_SubShaders']
            ),
            '无法判定底片材质的实际绘制顺序',
        )
        queue = 3000
    if mode == 'opacity':
        shader = b.obj[mt['m_Shader']['m_PathID']].read_typetree()['m_ParsedForm']
        require(shader['m_Name'] == 'FGO_CH/AlphaBlendSingleFlat', '此材质尚未验证透明度播放')
        props = mt['m_SavedProperties']
        require(any(k == '_fade' for k, _ in props['m_Floats']), '印记材质缺少 _fade 参数')
        # Neutral tint preserves the imported artwork; the source body material stays untouched.
        color = next(c for k, c in props['m_Colors'] if k == '_Color')
        color.update(r=1.0, g=1.0, b=1.0, a=1.0)
        props['m_Floats'] = [(k, 0.0 if k == '_fade' else val) for k, val in props['m_Floats']]
    if mode == 'static':
        props = mt['m_SavedProperties']
        props['m_Floats'] = [(k, 1.0 if k == '_fade' else val) for k, val in props['m_Floats']]
        for k, c in props['m_Colors']:
            if k == '_Color':
                c.update(r=1.0, g=1.0, b=1.0, a=1.0)
    mt['m_CustomRenderQueue'] = queue + 1
    return b.clone(mat, mt)


def vertex_buffer(positions, uv, weights, bone_indices, remap):
    """One interleaved stream per vertex: position, UV0, four weights and four bone indices
    (renumbered by remap). Returns the bytes, the 14-entry channel table and the bounds."""
    raw = b''.join(
        struct.pack(
            '<3f2f4f4I',
            *pos,
            u,
            1 - vv,
            *ww,
            *(remap[i] if w > 0 else 0 for i, w in zip(ii, ww)),
        )
        for pos, u, vv, ww, ii in zip(positions, uv[::2], uv[1::2], weights, bone_indices)
    )
    ch = [dict(stream=0, offset=0, format=0, dimension=0) for _ in range(14)]
    for j, off, fmt, n in ((0, 0, 0, 3), (4, 12, 0, 2), (12, 20, 0, 4), (13, 36, 10, 4)):
        ch[j].update(offset=off, format=fmt, dimension=n)
    lo = [min(pos[i] for pos in positions) for i in range(3)]
    hi = [max(pos[i] for pos in positions) for i in range(3)]
    box = {
        'm_Center': xyz([(x + y) / 2 for x, y in zip(lo, hi)]),
        'm_Extent': xyz([(y - x) / 2 + 0.05 for x, y in zip(lo, hi)]),
    }
    return raw, ch, box


def pulse_cycles(st, v, mode):
    """Pulse count per clip that animates the mark. 'static' marks animate nothing.
    One renderer/skin, many clips. Use the original tempo in one-shots; only
    snap looping clips to an integer number of periods so the seam is blue."""
    animations = st.mapping['animations']
    scope = v.get('scope', 'single')
    targets = [] if mode == 'static' else list(animations) if scope == 'all' else [v['clip']]
    reference = animations[v['clip']]['duration']
    require(reference > 0, '呼吸参照动作时长无效')
    out = {}
    for target in targets:
        cycles = v['cycles']
        if target != v['clip']:
            cycles *= animations[target]['duration'] / reference
            if st.clip_loops[target]:
                cycles = max(1, math.floor(cycles + 0.5))
        if v.get('timing') == 'fit':
            # Two stored samples can describe a rise, not a full rise and fall.
            cycles = (
                0.5 if st.clip_frames[target] == 2 and not st.clip_loops[target] else max(1, cycles)
            )
        out[target] = cycles
    return out


def build_marks(st, src, dest, edits):
    b = Bundle(src, 'actor')
    summary = []
    clips = defaultdict(list)
    windows = defaultdict(dict)
    parent_trees = {}
    bones = {x['pathID']: x for x in st.mapping['bones']}
    for key, v in edits.items():
        p = st.by_part[v['source']]
        att = st.mapping['attachments'][p['name']]
        ro = b.obj[int(att['rendererID'])]
        rt = ro.read_typetree()
        go = b.obj[rt['m_GameObject']['m_PathID']].read_typetree()
        parent = go['m_Component'][0]['component']['m_PathID']
        layer = go['m_Layer']
        name = 'studio_' + key
        tex = b.obj[int(att['textureID'])]
        tid = clone_texture(b, tex, name, v['png'])
        mode = v.get('effect', 'scale')
        mid = clone_material(b, b.obj[int(att['materialID'])], tex, tid, name, mode)
        mesh = b.obj[int(p['mesh'])]
        t = mesh.read_typetree()
        h = MeshHandler(mesh.read())
        h.process()
        ids = p['ids']
        positions = [list(h.m_Vertices[i]) for i in ids]
        tri = p['triangles'][3 * v['triangle'] : 3 * v['triangle'] + 3]
        pivot = [sum(positions[i][a] * w for i, w in zip(tri, v['bary'])) for a in range(3)]
        source_w = [h.m_BoneWeights[i] for i in ids]
        source_b = [h.m_BoneIndices[i] for i in ids]
        used = sorted(
            {bone for ii, ww in zip(source_b, source_w) for bone, w in zip(ii, ww) if w > 0}
        )
        remap = {old: n for n, old in enumerate(used)}
        binds = []
        helpers = []
        hashes = []
        boxes = []
        paths = []
        for old in used:
            pid = rt['m_Bones'][old]['m_PathID']
            bone = bones[str(pid)]
            parentpath = bone['relativePath']
            require(crc(parentpath) == t['m_BoneNameHashes'][old], '骨路径哈希不匹配')
            path = parentpath + '/' + name + '_pivot'
            bm = copy.deepcopy(t['m_BindPose'][old])
            anchor = apply(bm, pivot)
            if mode in ('static', 'opacity'):
                # Keep the source's exact skin; neither mode needs helper bones.
                helpers.append(pid)
                binds.append(bm)
                hashes.append(t['m_BoneNameHashes'][old])
                boxes.append(copy.deepcopy(t['m_BonesAABB'][old]))
                continue
            _, helper = add_node(b, parent_trees, pid, name + '_pivot', layer, position=anchor)
            for row in range(3):
                bm[f'e{row}3'] -= anchor[row]
            binds.append(bm)
            helpers.append(helper)
            hashes.append(crc(path))
            paths.append(path)
            coords = [
                apply(bm, pos)
                for pos, ii, ww in zip(positions, source_b, source_w)
                if any(i == old and w > 0 for i, w in zip(ii, ww))
            ]
            boxes.append(
                {
                    'm_Min': xyz([min(x[r] for x in coords) - 0.1 for r in range(3)]),
                    'm_Max': xyz([max(x[r] for x in coords) + 0.1 for r in range(3)]),
                }
            )
        lookup = {i: j for j, i in enumerate(ids)}
        wanted = set(part_faces(p))
        faces = [f for sub in h.get_triangles() for f in sub if tuple(sorted(f)) in wanted]
        require(len(faces) == len(wanted), '印记底片三角面不完整')
        indices = [lookup[i] for f in faces for i in f]
        # Keep the underlying p167 weights, but clear the second opaque skin sheet (p195).
        depth_delta = (
            min(0.0, st.mapping['attachments'][v['over']]['depth'] - att['depth']) - 0.00002
        )
        for pos in positions:
            pos[0] += depth_delta
        raw, ch, box = vertex_buffer(positions, v['uv'], source_w, source_b, remap)
        t.update(
            m_Name=name,
            m_BindPose=binds,
            m_BoneNameHashes=hashes,
            m_BonesAABB=boxes,
            m_VariableBoneCountWeights={'m_Data': []},
            m_IndexFormat=0,
            m_IndexBuffer=struct.pack('<%dH' % len(indices), *indices),
            m_VertexData={'m_VertexCount': len(ids), 'm_Channels': ch, 'm_DataSize': raw},
            m_LocalAABB=box,
            m_SubMeshes=[
                dict(
                    firstByte=0,
                    indexCount=len(indices),
                    topology=0,
                    baseVertex=0,
                    firstVertex=0,
                    vertexCount=len(ids),
                    localAABB=box,
                )
            ],
            m_StreamData=dict(offset=0, size=0, path=''),
        )
        require(
            not any(t['m_Shapes'].values())
            and not any(
                x.get('m_NumItems') for x in t['m_CompressedMesh'].values() if isinstance(x, dict)
            ),
            '不支持压缩或带形变的底片',
        )
        mesh_id = b.clone(mesh, t)
        gid, trid = add_node(b, parent_trees, parent, name, layer, True)
        rt.update(
            m_GameObject=ref(gid),
            m_Mesh=ref(mesh_id),
            m_Materials=[ref(mid)],
            m_Bones=[ref(i) for i in helpers],
            m_CastShadows=0,
            m_ReceiveShadows=0,
            m_BlendShapeWeights=[],
        )
        rid = b.clone(ro, rt)
        if mode == 'opacity':
            path = bones[str(parent)]['relativePath'] + '/' + name
            paths.append(path)
        scope = v.get('scope', 'single')
        pulses = pulse_cycles(st, v, mode)
        for target, cycles in pulses.items():
            clips[target].extend((crc(path), v['amplitude'], cycles, mode) for path in paths)
            if 'visibleFrames' in v:
                windows[target][crc(paths[0])] = v['visibleFrames']
        summary.append(
            dict(
                scope=scope,
                clips=list(pulses),
                effect=mode,
                bindingProperty=(
                    'material._fade'
                    if mode == 'opacity'
                    else 'm_LocalScale' if mode == 'scale' else None
                ),
                key=key,
                source=p['name'],
                over=v['over'],
                depthDelta=depth_delta,
                clip=v['clip'],
                renderer=str(rid),
                mesh=str(mesh_id),
                helpers=[] if mode != 'scale' else [str(i) for i in helpers],
                rendererBones=[str(i) for i in helpers],
                texture=str(tid),
                material=str(mid),
                paths=paths,
                sourceBoneIndices=used,
                vertices=len(ids),
                faces=len(faces),
                amplitude=v['amplitude'],
                cycles=v['cycles'],
                **({'visibleFrames': v['visibleFrames']} if 'visibleFrames' in v else {}),
            )
        )
    for clip, specs in clips.items():
        o = b.obj[int(st.mapping['animations'][clip]['pathID'])]
        t = o.read_typetree()
        add_pulses(t, specs, windows.get(clip))
        b.edit(o, t)
    b.preload_with(st.mapping['sourceRoot']['gameObjectID'], '找不到预制体')
    raw, report = b.encode()
    dest.write_bytes(raw)
    return report | {'marks': summary, 'runtimePlaybackVerified': False}
