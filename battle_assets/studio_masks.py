"""Persistent renderer-local hiding. No animation keys, erased atlas pixels or deleted faces."""

from collections import Counter, defaultdict
import copy, re
from contract import Bundle, ref, require
from geometry import index_format, part_faces, submesh_faces


def groups(st):
    out = defaultdict(list)
    compatible = {}
    for p in st.pose_data['parts']:
        if p['lock']:
            mid = int(st.mapping['attachments'][p['name']]['materialID'])
            if mid not in compatible:
                mt = st.actor.obj[mid].read_typetree()
                sh = mt['m_Shader']
                shader = st.actor.obj.get(sh['m_PathID']) if not sh['m_FileID'] else None
                props = mt['m_SavedProperties']
                tex = dict(props['m_TexEnvs']).get('_MainTex', {}).get('m_Texture', {})
                compatible[mid] = bool(
                    shader
                    and shader.read_typetree()['m_ParsedForm']['m_Name']
                    == 'FGO_CH/AlphaBlendSingleFlat'
                    and tex.get('m_FileID') == 0
                    and tex.get('m_PathID') in st.actor.obj
                    and '_AddColor' in dict(props['m_Colors'])
                )
            if not compatible[mid]:
                continue
            key = re.sub(r'__t[0-9]+$', '', p['name'])
            p['maskGroup'] = key
            out[key].append(p)
    return dict(out)


def build_masks(st, src, dest, selection):
    b = Bundle(src, 'actor')
    targets = defaultdict(lambda: defaultdict(Counter))
    summary = []
    for key in selection:
        for p in st.mask_groups[key]:
            a = st.mapping['attachments'][p['name']]
            si = int(re.search(r'__s(\d+)_p\d+$', key)[1])
            targets[int(a['rendererID'])][si].update(part_faces(p))
    for rid, slots in targets.items():
        ro = b.obj[rid]
        rt = ro.read_typetree()
        mesh = b.obj[rt['m_Mesh']['m_PathID']]
        t = mesh.read_typetree()
        subs = t['m_SubMeshes']
        require(len(subs) == len(rt['m_Materials']), '无法唯一对应渲染材质槽')
        raw = bytes(t['m_IndexBuffer'])
        stride, fmt = index_format(t)
        buf = bytearray()
        extra = []
        faces_n = 0
        for i, sub in enumerate(subs):
            n = sub['indexCount']
            off = sub['firstByte']
            require(
                sub['topology'] == 0 and n % 3 == 0 and off + n * stride <= len(raw),
                '非三角面索引暂不支持',
            )
            faces = submesh_faces(raw, sub, stride, fmt)
            sub['firstByte'] = len(buf)
            if i not in slots:
                buf.extend(raw[off : off + n * stride])
                continue
            want = slots[i]
            masked = bytearray()
            separate = copy.deepcopy(sub)
            for data, _, key in faces:
                if want[key]:
                    masked.extend(data)
                    want[key] -= 1
                else:
                    buf.extend(data)
            require(masked and not +want, '无法与原三角面一一匹配，未执行隐藏')
            sub['indexCount'] = (len(buf) - sub['firstByte']) // stride
            separate['indexCount'] = len(masked) // stride
            extra.append((i, separate, masked))
            faces_n += len(masked) // (3 * stride)
        require(len(extra) == len(slots), '缺失原材质槽')
        for i, sub, data in extra:
            # Preserve winding/base vertex, original mesh and original shared material. New slot only on selected renderer.
            sub['firstByte'] = len(buf)
            buf.extend(data)
            subs.append(sub)
            mat = b.obj[rt['m_Materials'][i]['m_PathID']]
            mt = mat.read_typetree()
            require(
                b.obj[mt['m_Shader']['m_PathID']].read_typetree()['m_ParsedForm']['m_Name']
                == 'FGO_CH/AlphaBlendSingleFlat',
                '此材质尚未验证透明渲染，保留原件',
            )
            props = mt['m_SavedProperties']
            main = dict(props['m_TexEnvs'])['_MainTex']
            tex = b.obj[main['m_Texture']['m_PathID']]
            tt = tex.read_typetree()
            tt.update(
                m_Name='studio_hidden_rgba',
                m_Width=2,
                m_Height=2,
                m_TextureFormat=4,
                m_MipCount=1,
                m_CompleteImageSize=16,
                m_StreamData={'path': '', 'offset': 0, 'size': 0},
            )
            tt['image data'] = bytes(16)
            main['m_Texture'] = ref(b.clone(tex, tt))
            mt['m_Name'] = 'studio_hidden_' + str(i)
            dict(props['m_Colors'])['_AddColor'].update(r=0.0, g=0.0, b=0.0, a=0.0)
            props['m_Floats'] = [
                (k, {'_fade': 1.0, '_BlendSrc': 5.0, '_BlendDst': 10.0}.get(k, v))
                for k, v in props['m_Floats']
            ]
            rt['m_Materials'].append(ref(b.clone(mat, mt)))
        t['m_Name'] += '__studio_mask'
        t['m_IndexBuffer'] = bytes(buf)
        require(len(buf) == sum(s['indexCount'] for s in subs) * stride, '索引区范围不一致')
        rt['m_Mesh'] = ref(b.clone(mesh, t))
        b.edit(ro, rt)
        summary.append(
            dict(
                renderer=str(rid),
                sourceMesh=str(mesh.path_id),
                privateMesh=str(rt['m_Mesh']['m_PathID']),
                maskedFaces=faces_n,
            )
        )
    b.preload_with(st.mapping['sourceRoot']['gameObjectID'], '缺失角色预制体')
    raw, report = b.encode()
    dest.write_bytes(raw)
    return report | {
        'groups': list(selection),
        'renderers': summary,
        'scope': 'all actor animations',
        'runtimePlaybackVerified': False,
    }
