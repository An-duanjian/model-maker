"""Renderer-local overrides. Never change source UVs, vertices, weights or shared assets."""
import base64
from collections import Counter, defaultdict
import copy
import io
import math
import re
from PIL import Image
from contract import Bundle, ref, require
from geometry import index_format, part_faces, submesh_faces


def local(bundle, ptr, kind):
    obj = bundle.obj.get(ptr['m_PathID']) if ptr and not ptr['m_FileID'] else None
    return obj if obj and obj.type.name == kind else None


def preload_ranges(tree):
    groups = defaultdict(list)
    for path, entry in tree['m_Container']:
        start, size = entry['preloadIndex'], entry['preloadSize']
        groups[start, size].append((path, entry))
    return groups


def preload_renderers(b, additions):
    # A prefab and imported FBX may have different dependencies. A single FBX range
    # is often shared by dozens of entries. Extend each affected range only once.
    obj = b.of('AssetBundle')[0]
    tree = obj.read_typetree()
    old = tree['m_PreloadTable']
    groups = preload_ranges(tree)
    found, inserts = set(), {}
    for (start,size), entries in groups.items():
        ids = {v['m_PathID'] for v in old[start:start+size] if not v['m_FileID']}
        owners = ids & additions.keys()
        if not owners:
            continue
        found.update(owners)
        extra = [ref(i) for rid in sorted(owners) for i in additions[rid]]
        inserts[start,size] = extra
    require(found==additions.keys(), '新增的材质无法关联渲染器预加载范围')
    # Append private slices so overlapping ranges keep their original offsets.
    table = list(old)
    for (start,size), extra in inserts.items():
        for _,entry in groups[start,size]:
            entry.update(preloadIndex=len(table), preloadSize=size+len(extra))
        table.extend(old[start:start+size])
        table.extend(extra)
    tree['m_PreloadTable'] = table
    b.edit(obj,tree)


def catalog(st):
    b = st.actor
    filters = defaultdict(list)
    for obj in b.of('MeshFilter'):
        tree = obj.read_typetree()
        filters[tree['m_GameObject']['m_PathID']].append(tree.get('m_Mesh'))
    paths = defaultdict(set)
    renderer_ids = {obj.path_id for kind in ('MeshRenderer','SkinnedMeshRenderer') for obj in b.of(kind)}
    header = b.of('AssetBundle')[0].read_typetree()
    for (start,size), entries in preload_ranges(header).items():
        for link in header['m_PreloadTable'][start:start+size]:
            if not link['m_FileID'] and link['m_PathID'] in renderer_ids:
                paths[link['m_PathID']].update(k for k,_ in entries)
    result = {}
    for kind in ('MeshRenderer', 'SkinnedMeshRenderer'):
        for obj in b.of(kind):
            rt = obj.read_typetree()
            go = local(b, rt['m_GameObject'], 'GameObject')
            if not go:
                continue
            pointers = [rt['m_Mesh']] if kind == 'SkinnedMeshRenderer' else filters[go.path_id]
            mesh = local(b, pointers[0], 'Mesh') if len(pointers) == 1 else None
            subs = mesh.read().m_SubMeshes if mesh else []
            rid = str(obj.path_id)
            row = result[rid] = dict(kind=kind, name=go.read().m_Name, enabled=rt['m_Enabled'],
                                     mesh=str(mesh.path_id) if mesh else None, paths=sorted(paths[obj.path_id]), slots={})
            for i, ptr in enumerate(rt['m_Materials']):
                mat = local(b, ptr, 'Material')
                entry = row['slots'][str(i)] = dict(material=str(ptr['m_PathID']), reason='', texture=None)
                if not row['paths']:
                    entry['reason'] = '缺少可追溯的预加载范围'
                    continue
                if len(subs) != len(rt['m_Materials']) or not mat or subs[i].topology != 0:
                    entry['reason'] = '材质、网格或三角子网格无法一一对应'
                    continue
                mt = mat.read_typetree()
                main = dict(mt['m_SavedProperties']['m_TexEnvs']).get('_MainTex')
                entry.update(name=mt['m_Name'], faces=subs[i].indexCount // 3)
                if not main or main['m_Scale'] != dict(x=1, y=1) or main['m_Offset'] != dict(x=0, y=0):
                    entry['reason'] = '缺少主纹理属性或存在额外的 UV 变换'
                    continue
                tex = local(b, main['m_Texture'], 'Texture2D')
                if tex:
                    t = tex.read()
                    entry.update(texture='m'+str(tex.path_id), size=[t.m_Width, t.m_Height],
                                 repeat=[getattr(t.m_TextureSettings, 'm_Wrap'+a, None) == 0 for a in 'UV'])
                elif main['m_Texture'] != ref(0) or not b.of('Texture2D'):
                    entry['reason'] = '外部纹理引用或没有本地纹理模板'
    return result


def tag_parts(st):
    for p in st.by_part.values():
        a = st.mapping['attachments'][p['name']]
        match = re.search(r'__s(\d+)_p\d+(?:__t\d+)?$', p['name'])
        if match:
            p['slot'] = str(int(match[1]))
        p['tile'] = a.get('previewUvTileOffset') or [0, 0]


def split_indices(tree, selections):
    """Partition native index bytes, rejecting even one ambiguous face."""
    raw = bytes(tree['m_IndexBuffer'])
    stride, fmt = index_format(tree)
    buf, extra = bytearray(), []
    for i, sub in enumerate(tree['m_SubMeshes']):
        n, off = sub['indexCount'], sub['firstByte']
        require(sub['topology'] == 0 and n % 3 == 0 and 0 <= off <= off+n*stride <= len(raw), '三角面索引无效')
        faces = list(submesh_faces(raw, sub, stride, fmt))
        sub['firstByte'] = len(buf)
        groups = selections.get(str(i), [])
        owners = {}
        for key, part in groups:
            for face in part_faces(part):
                require(face not in owners, '选中分片重复引用同一三角面')
                owners[face] = key
        counts = Counter(f for _, _, f in faces)
        require(all(counts[f] == 1 for f in owners), '三角面缺失或存在共享面，无法唯一分离')
        chunks = defaultdict(bytearray)
        for data, _, face in faces:
            (chunks[owners[face]] if face in owners else buf).extend(data)
        if groups:
            require(len(buf) > sub['firstByte'], '不能拆空原子网格，请使用整槽换图')
        sub['indexCount'] = (len(buf)-sub['firstByte']) // stride
        for key, _ in groups:
            require(chunks[key], '无法分离空分片')
            extra.append((key, copy.deepcopy(sub), chunks[key]))
    for key, sub, chunk in extra:
        sub.update(firstByte=len(buf), indexCount=len(chunk)//stride)
        buf.extend(chunk)
        tree['m_SubMeshes'].append(sub)
    tree['m_IndexBuffer'] = bytes(buf)
    return [key for key, _, _ in extra]


def region(st, p, slot):
    a = st.mapping['attachments'][p['name']]
    require(not a.get('previewUvAdjusted') and slot['texture'] == p['tex'] and slot['material'] == p['material'],
            '校正过的 UV 或材质不匹配，无法还原原始采样')
    uv = st.mesh[p['mesh']]['uv']
    coords = [uv[i] for i in p['ids']]
    x, y = p['tile']
    require(all(abs(u-x-p['uvs'][2*i]) < 1e-5 and abs(v+y-p['uvs'][2*i+1]) < 1e-5
                for i, (u,v) in enumerate(coords)), '原生 UV 与预览坐标不一致')
    rect = []
    for axis, size in enumerate(slot['size']):
        values = [point[axis]*size for point in coords]
        low, high = math.floor(min(values)), math.ceil(max(values))
        require(0 < high-low <= size, '同一分片跨越多重平铺，无法唯一替换像素')
        require(slot['repeat'][axis] or (0 <= low and high <= size), '跨边界采样需要原纹理启用平铺')
        rect.append((low, high-low))
    (l,w),(t,h) = rect
    return dict(origin=[l,t], size=[w,h], tile=p['tile'], cross=l%slot['size'][0]+w>slot['size'][0] or
                t%slot['size'][1]+h>slot['size'][1], uv=[(v*slot['size'][j]-rect[j][0])/rect[j][1]
                for pt in coords for j,v in enumerate(pt)])


def tiles(rect, size):
    w,h = rect['size']
    x,y = (a%b for a,b in zip(rect['origin'], size))
    for l,u in ((0,x),(size[0]-x,0)):
        for top,v in ((0,y),(size[1]-y,0)):
            if l<w and top<h:
                yield (l,top,min(w,l+size[0]-u),min(h,top+size[1]-v)), (u,v)


def patch_image(st, p, rect, replacement=None):
    atlas = st.actor.obj[int(p['tex'][1:])].read().image.convert('RGBA')
    patch = replacement or Image.new('RGBA', rect['size'])
    for box, (x,y) in tiles(rect, atlas.size):
        l,t,r,b = box
        if replacement is None:
            patch.paste(atlas.crop((x,y,x+r-l,y+b-t)), (l,t))
        else:
            atlas.paste(patch.crop(box), (x,y))
    return patch if replacement is None else atlas


def template(st, name):
    p = st.by_part[name]
    row = st.renderers[p['renderer']]
    slot = row['slots'][p['slot']]
    require(row['kind']=='SkinnedMeshRenderer' and not slot['reason'] and row['mesh']==p['mesh'], '该渲染槽只支持整槽操作')
    rect = region(st, p, slot)
    stream = io.BytesIO()
    patch_image(st, p, rect).save(stream, 'PNG')
    return rect | {'png':base64.b64encode(stream.getvalue()).decode()}


def image(data, size=None):
    require(type(data) is str, '请提供 PNG 图片')
    with Image.open(io.BytesIO(base64.b64decode(data, validate=True))) as im:
        require(im.format=='PNG' and not getattr(im,'is_animated',False), '请选择静态 PNG')
        if size:
            require(im.size == tuple(size), f'换图尺寸应为 {size[0]} × {size[1]} 像素')
        else:
            require(max(im.size)<=4096, '空槽 PNG 最长边不能超过 4096 像素')
        return im.convert('RGBA')


def validate(st, draft):
    edits = draft['renderers']
    require(type(edits) is dict and edits.keys() <= st.renderers.keys(), '渲染器不属于当前工程')
    pixels = 0
    for rid, edit in edits.items():
        row = st.renderers[rid]
        require(type(edit) is dict and edit and edit.keys() <= {'enabled','slots','parts'}, '无效的渲染器设置')
        if 'enabled' in edit:
            require(type(edit['enabled']) is bool and edit['enabled'] != row['enabled'], '请指定与原始值不同的显隐状态')
        slots, parts = edit.get('slots',{}), edit.get('parts',{})
        require(type(slots) is dict and type(parts) is dict and slots.keys() <= row['slots'].keys()
                and parts.keys() <= st.by_part.keys() and (slots or parts or 'enabled' in edit), '无效或空的材质槽修改')
        selected = defaultdict(list)
        for name in parts:
            p = st.by_part[name]
            require(row['kind']=='SkinnedMeshRenderer' and p['renderer']==rid and p['mesh']==row['mesh']
                    and p.get('slot') in row['slots'] and p['slot'] not in slots, '分片与渲染槽不匹配或已整槽换图')
            selected[p['slot']].append((name, p))
        for i in slots.keys() | selected.keys():
            slot = row['slots'][i]
            require(not slot['reason'], slot['reason'])
            require(slot['texture'] not in draft['textures'] and f'r{rid}_s{i}' not in draft.get('recolors',{}), '同槽已有图集修改或专属颜色')
            if i in slots:
                im = image(slots[i],slot.get('size'))
                pixels += im.width*im.height
            for name, p in selected.get(i, []):
                image(parts[name],region(st,p,slot)['size'])
                pixels += math.prod(slot['size'])
            require(pixels <= 32*1024*1024, '私有贴图解码后超过 128 MiB，请减少分片或合并为整槽换图')
        if selected:
            split_indices(st.actor.obj[int(row['mesh'])].read_typetree(), selected)
        for name in draft['skins'].keys() | draft['hidden'].keys() | draft.get('swaps',{}).keys():
            require(st.by_part.get(name,{}).get('renderer') != rid, '同一渲染器已有继承换图、移除或动作换片')
        require(not any(p['renderer']==rid and p.get('maskGroup') in draft['masked'] for p in st.by_part.values()), '该渲染器已使用图集隐藏')


def private_material(b, ptr, im, label):
    mat = local(b,ptr,'Material')
    mt = mat.read_typetree()
    main = dict(mt['m_SavedProperties']['m_TexEnvs'])['_MainTex']
    tex = local(b,main['m_Texture'],'Texture2D')
    tt = (tex or b.of('Texture2D')[0]).read_typetree()
    raw = im.transpose(Image.Transpose.FLIP_TOP_BOTTOM).tobytes()
    tt.update(m_Name=label, m_Width=im.width, m_Height=im.height, m_TextureFormat=4, m_MipCount=1,
              m_CompleteImageSize=len(raw), m_StreamData={'path':'','offset':0,'size':0})
    tt['image data'] = raw
    main['m_Texture'] = ref(b.clone(tex or b.of('Texture2D')[0],tt))
    mt['m_Name'] = label
    return ref(b.clone(mat,mt))


def build(st, src, dest, edits):
    b = Bundle(src,'actor')
    additions = {}
    for rid, edit in sorted(edits.items()):
        first = len(b.added)
        obj = b.obj[int(rid)]
        rt = obj.read_typetree()
        if 'enabled' in edit:
            rt['m_Enabled'] = edit['enabled']
        materials = rt['m_Materials']
        row = st.renderers[rid]
        for i, data in sorted(edit.get('slots',{}).items()):
            slot = row['slots'][i]
            require(materials[int(i)] == ref(int(slot['material'])), '原材质槽发生变化')
            materials[int(i)] = private_material(b, materials[int(i)], image(data,slot.get('size')), f'studio_{rid}_{i}')
        if edit.get('parts'):
            mesh = local(b,rt['m_Mesh'],'Mesh')
            require(str(mesh.path_id)==row['mesh'], '原网格指针已变化')
            tree = mesh.read_typetree()
            selected = defaultdict(list)
            for name in sorted(edit['parts']):
                p = st.by_part[name]
                selected[p['slot']].append((name,p))
            for name in split_indices(tree, selected):
                p = st.by_part[name]
                slot = row['slots'][p['slot']]
                rect = region(st,p,slot)
                im = patch_image(st,p,rect,image(edit['parts'][name], rect['size']))
                ptr = materials[int(p['slot'])]
                require(ptr == ref(int(slot['material'])), '原材质槽发生变化')
                materials.append(private_material(b,ptr,im,f'studio_{rid}_{len(materials)}'))
            tree['m_Name'] += '__studio_private'
            rt['m_Mesh'] = ref(b.clone(mesh,tree))
        b.edit(obj,rt)
        if first < len(b.added):
            additions[int(rid)] = b.added[first:]
    if additions:
        preload_renderers(b, additions)
    raw, report = b.encode()
    dest.write_bytes(raw)
    return report
