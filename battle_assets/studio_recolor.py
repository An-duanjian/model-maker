"""Restricted UV-space RGB recolor. Clones assets for one renderer slot without editing any source mesh, UV, material or atlas."""

import base64
from collections import Counter, defaultdict
import io
import re

from PIL import Image, ImageChops, ImageDraw, ImageFilter
from contract import Bundle, ref, require
from geometry import index_format, part_faces, submesh_faces


def slots(st):
    grouped = defaultdict(list)
    for p in st.pose_data['parts']:
        at = st.mapping['attachments'][p['name']]
        m = re.search(r'__s(\d+)_p\d+(?:__t\d+)?$', p['name'])
        if m:
            grouped[int(at['rendererID']), int(m[1])].append(p)
    result = {}
    for (rid, i), parts in grouped.items():
        ro = st.actor.obj[rid]
        if ro.type.name != 'SkinnedMeshRenderer':
            continue
        rt = ro.read_typetree()
        mats = rt['m_Materials']
        if i >= len(mats) or mats[i]['m_FileID']:
            continue
        mid = mats[i]['m_PathID']
        if any(int(st.mapping['attachments'][p['name']]['materialID']) != mid for p in parts):
            continue
        mt = st.actor.obj[mid].read_typetree()
        main = dict(mt['m_SavedProperties']['m_TexEnvs']).get('_MainTex')
        if not main or main['m_Scale'] != {'x': 1, 'y': 1} or main['m_Offset'] != {'x': 0, 'y': 0}:
            continue
        tid = main['m_Texture']['m_PathID']
        key = f'm{tid}'
        if main['m_Texture']['m_FileID'] or key not in st.textures or any(p['tex'] != key for p in parts):
            continue
        _, w, h = st.textures[key]
        tex = st.actor.obj[tid].read_typetree()
        settings = tex['m_TextureSettings']
        # No alternate sampling/UV transform, mip bleed, or wraparound at the atlas boundary.
        if (tex['m_MipCount'] != 1 or max(w, h) > 4096
            or settings['m_FilterMode'] not in (0, 1) or settings['m_Aniso'] > 1 or not all(
            all(2 <= u * w <= w - 2 and 2 <= v * h <= h - 2
                for u, v in zip(p['uvs'][::2], p['uvs'][1::2])) for p in parts
        )):
            continue
        sref = mt['m_Shader']
        shader = st.actor.obj.get(sref['m_PathID']) if not sref['m_FileID'] else None
        if not shader or shader.read_typetree()['m_ParsedForm']['m_Name'] != 'FGO_CH/AlphaBlendSingleFlat':
            continue
        # The base mapping may not account for auxiliary or unsupported faces; do not expose
        # incomplete slots. Counting alone would not detect two records of the same triangle.
        mesh = st.actor.obj[rt['m_Mesh']['m_PathID']].read_typetree()
        if i >= len(mesh['m_SubMeshes']):
            continue
        sub = mesh['m_SubMeshes'][i]
        if sub['topology'] != 0 or sub['indexCount'] % 3:
            continue
        stride, fmt = index_format(mesh)
        faces = Counter(key for _, _, key in submesh_faces(bytes(mesh['m_IndexBuffer']), sub, stride, fmt))
        if faces != Counter(key for p in parts for key in part_faces(p)):
            continue
        token = f'r{rid}_s{i}'
        result[token] = {'renderer': rid, 'slot': i, 'material': mid, 'tex': key, 'parts': parts}
        for p in parts:
            p['recolorSlot'] = token
    return result


def uv_mask(parts, size, padding=True):
    w, h = size
    image = Image.new('L', size)
    draw = ImageDraw.Draw(image)
    for p in parts:
        uv = p['uvs']
        points = [(u * w - 0.5, v * h - 0.5) for u, v in zip(uv[::2], uv[1::2])]
        faces = p['triangles']
        for j in range(0, len(faces), 3):
            draw.polygon([points[i] for i in faces[j:j + 3]], fill=255)
    return image.filter(ImageFilter.MaxFilter(5)) if padding else image


def allowed_mask(parts, targets, alpha):
    """Include a bilinear gutter, except any pixels that other surfaces could sample."""
    chosen = [p for p in parts if p['name'] in targets]
    rest = [p for p in parts if p['name'] not in targets]
    inside = uv_mask(chosen, alpha.size)
    protected = uv_mask(rest, alpha.size)
    opaque = alpha.point(lambda a: 255 if a else 0)
    return ImageChops.multiply(ImageChops.subtract(inside, protected), opaque)


def png(data, size):
    require(type(data) is str, '专属颜色需为 PNG')
    with Image.open(io.BytesIO(base64.b64decode(data, validate=True))) as im:
        require(im.format == 'PNG' and im.size == size and not getattr(im, 'is_animated', False),
                '专属颜色 PNG 尺寸必须和原图集一致')
        return im.convert('RGBA')


def validate_recolors(st, d, check):
    edits = d.get('recolors', {})
    with check.at('recolor.limit'):
        require(type(edits) is dict and len(edits) <= 4, '单次最多四个专属颜色槽')
    if type(edits) is not dict or len(edits) > 4:
        return
    for key, edit in edits.items():
        with check.at('recolor.invalid', 'parts', key):
            s = st.recolor_slots.get(key)
            require(s and type(edit) is dict and edit.keys() == {'parts', 'png'}, '无效的专属颜色槽')
            names = edit['parts']
            require(type(names) is list and 0 < len(names) <= len(s['parts']) and all(type(x) is str for x in names),
                    '需要有效的目标部件')
            targets = set(names)
            require(len(targets) == len(names) and targets <= {p['name'] for p in s['parts']},
                    '目标部件不属于此渲染槽')
            require(s['tex'] not in d['textures'], '同一源图集不能同时整张替换和使用专属颜色')
            path, w, h = st.textures[s['tex']]
            changed = png(edit['png'], (w, h))
            with Image.open(path) as im:
                old = im.convert('RGBA')
            alpha = old.getchannel('A')
            require(ImageChops.difference(alpha, changed.getchannel('A')).getbbox() is None,
                    '专属颜色不能更改透明度')
            mask = allowed_mask(s['parts'], targets, alpha)
            diff = ImageChops.difference(old.convert('RGB'), changed.convert('RGB'))
            remaining = Image.composite(diff, Image.new('RGB', diff.size), ImageChops.invert(mask))
            require(remaining.getbbox() is None, '专属颜色改变了目标以外或共享 UV 的像素')


def build_recolors(st, src, dest, edits):
    b = Bundle(src, 'actor')
    report = []
    for key, edit in edits.items():
        s = st.recolor_slots[key]
        ro = b.obj[s['renderer']]
        rt = ro.read_typetree()
        slot = s['slot']
        original = b.obj[s['material']]
        require(rt['m_Materials'][slot] == ref(original.path_id), '源材质槽已经改变')
        mat = original.read_typetree()
        main = dict(mat['m_SavedProperties']['m_TexEnvs'])['_MainTex']
        tex = b.obj[main['m_Texture']['m_PathID']]
        tt = tex.read_typetree()
        im = png(edit['png'], (tt['m_Width'], tt['m_Height']))
        rgba = im.transpose(Image.Transpose.FLIP_TOP_BOTTOM).tobytes()
        nm = f'studio_recolor_{key}'
        tt.update(m_Name=nm, m_TextureFormat=4, m_CompleteImageSize=len(rgba),
                  m_StreamData={'path': '', 'offset': 0, 'size': 0})
        tt['image data'] = rgba
        tid = b.clone(tex, tt)
        main['m_Texture'] = ref(tid)
        mat['m_Name'] = nm
        mid = b.clone(original, mat)
        rt['m_Materials'][slot] = ref(mid)
        b.edit(ro, rt)
        report.append(dict(renderer=str(ro.path_id), slot=slot, material=str(mid), texture=str(tid),
                           parts=len(edit['parts'])))
    b.preload_with(st.mapping['sourceRoot']['gameObjectID'], 'Prefab missing')
    raw, verified = b.encode()
    dest.write_bytes(raw)
    return verified | {'recolors': report, 'runtimePlaybackVerified': False}
