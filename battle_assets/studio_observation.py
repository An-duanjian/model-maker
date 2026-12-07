"""Build portable read-only evidence from the current in-memory Studio draft."""

from collections import defaultdict
from contextlib import nullcontext
import base64
import hashlib
import hmac
import io
import json
import math
import re
import secrets
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from PIL import Image, ImageDraw

from contract import require
from model_observe import SCHEMA, preview_tracks


def encode(x, *, canonical=False):
    return json.dumps(
        x,
        ensure_ascii=True,
        separators=(',', ':'),
        allow_nan=False,
        sort_keys=canonical,
    ).encode('utf8')


def signature(key, draft, nonce):
    digest = hashlib.sha256(encode(draft, canonical=True)).hexdigest()
    return hmac.digest(
        key.encode('ascii'), f'observe/v1:{nonce}:{digest}'.encode('ascii'), 'sha256'
    ).hex()


def receipt(key, draft):
    nonce = secrets.token_hex(16)
    return nonce + '.' + signature(key, draft, nonce)


def matches(key, draft, snapshot):
    if not isinstance(snapshot, str) or not re.fullmatch(
        r'[a-f0-9]{32}\.[a-f0-9]{64}', snapshot
    ):
        return False
    nonce, mac = snapshot.split('.')
    return hmac.compare_digest(mac, signature(key, draft, nonce))


def png_image(data):
    return Image.open(io.BytesIO(base64.b64decode(data, validate=True)))


def thumbnail(image, uv=None, triangles=None):
    pic = image.convert('RGBA')
    image.close()
    pic.thumbnail((256, 256), Image.Resampling.LANCZOS)
    if uv is not None:
        matte = Image.new('L', pic.size)
        path = ImageDraw.Draw(matte)
        w, h = pic.size
        points = [(u * w, v * h) for u, v in zip(uv[::2], uv[1::2])]
        for j in range(0, len(triangles), 3):
            path.polygon([points[i] for i in triangles[j : j + 3]], fill=255)
        # Do not leave adjacent atlas pixels recoverable under transparent alpha.
        pic = Image.composite(pic, Image.new('RGBA', pic.size), matte)
    result = io.BytesIO()
    pic.save(result, format='PNG')
    return result.getvalue()


def original_part(app, draft, p, atlas):
    name = p['name']
    lock = p['lock']
    skin = draft['skins'].get(name)
    x, y, w, h = p['crop']
    if skin:
        image = png_image(skin['png'])
    elif w <= 0 or h <= 0:
        image = Image.new('RGBA', (1, 1))
    else:
        image = atlas.crop((x, y, x + w, y + h))
    marked = any(e['source'] == name for e in draft['marks'].values())
    hidden = name in draft['hidden']
    masked = p.get('maskGroup') in draft['masked']
    vertices = draft['vertices'].get(p['mesh'], {})
    has_vertex_edits = any(str(i) in vertices for i in p['ids'])
    can_inherit = p['inherit'] and not lock
    hide_reason = lock or (
        '已有继承换肤' if skin else '已绑定表面印记' if marked else None
    )
    return {
        'id': name,
        'label': name,
        'kind': 'original',
        'bone': p['anchor'],
        'influences': p['influences'],
        'group': p['group'],
        'mesh': p['mesh'],
        'visible': not (hidden or masked),
        'hidden': hidden,
        'masked': masked,
        'hasInheritedSkin': skin is not None,
        'lock': lock or None,
        'canHide': hide_reason is None,
        'hideBlockedBy': hide_reason,
        'canReplaceSkin': bool(
            can_inherit and not (hidden or marked or has_vertex_edits)
        ),
        'canEditAtlas': p['tex'] not in app.locked_tex,
        'vertices': len(p['ids']),
        'triangles': len(p['triangles']) // 3,
    }, thumbnail(image, p['newUV'], p['triangles'])


def original_thumbnails(app, draft):
    # Decode each source atlas once; release it before opening the next. Indices still
    # follow editor draw order, independent of how the thumbnail members are stored.
    by_atlas = defaultdict(list)
    for i, p in enumerate(app.pose_data['parts']):
        slot = p.get('recolorSlot')
        by_atlas[p['tex'], slot if slot in draft.get('recolors', {}) else None].append((i, p))
    for (tex, slot), rows in by_atlas.items():
        needed = any(
            p['name'] not in draft['skins'] and min(p['crop'][2:]) > 0 for _, p in rows
        )
        replacement = draft['recolors'][slot]['png'] if slot else draft['textures'].get(tex)
        source = (
            (
                png_image(replacement)
                if replacement
                else Image.open(app.textures[tex][0])
            )
            if needed
            else nullcontext()
        )
        with source as atlas:
            for i, p in rows:
                meta, png = original_part(app, draft, p, atlas)
                yield i, meta, png


def attachment(draft):
    for part, p in draft['props'].items():
        yield {
            'id': part,
            'label': p['label'],
            'kind': 'attachment',
            'bone': p['bone'],
            'visible': True,
            'canTransform': True,
            'transform': {k: p[k] for k in ('x', 'y', 'angle', 'scale', 'depth')},
            'vertices': len(p['xy']) // 2,
            'triangles': len(p['tr']) // 3,
        }, thumbnail(png_image(p['png']), p['uv'], p['tr'])
    for part, p in draft['marks'].items():
        yield {
            'id': part,
            'label': p['label'],
            'kind': 'mark',
            'source': p['source'],
            'action': p['clip'],
            'scope': p.get('scope', 'single'),
            'effect': p.get('effect', 'scale'),
        }, thumbnail(png_image(p['png']))


def packet(app, data, key):
    require(
        type(data) == dict and data.keys() == {'draft', 'view', 'frame'},
        '无效的观察快照请求',
    )
    d, view = data['draft'], data['view']
    app.validate(d)
    require(type(view) == dict and view.keys() == {'clip', 'time'}, '无效的动作取景')
    action, time = view['clip'], view['time']
    require(
        type(action) == str
        and action in app.mapping['animations']
        and type(time) in (int, float)
        and 0 <= time <= app.mapping['animations'][action]['duration']
        and math.isfinite(time),
        '动作取景不在范围内',
    )
    # The browser already has the renderer and current state. Accept only a bounded PNG
    # (not text, a URL or an arbitrary ZIP member), and re-encode to strip metadata.
    frame = data['frame']
    require(
        isinstance(frame, str) and 0 < len(frame) <= 4_000_000, '观察画面过大或缺失'
    )
    with png_image(frame) as image:
        require(image.format == 'PNG' and max(image.size) <= 720, '观察画面必须是 PNG')
        frame_out = io.BytesIO()
        image.convert('RGBA').save(frame_out, format='PNG')
    sid = receipt(key, d)
    model = {
        'schema': SCHEMA,
        'snapshot': sid,
        'project': app.fp,
        'model': app.id,
        'view': view,
        'preview': 'orthographic-studio-projection',
        'pixelsPerUnit': app.pose_data['pixelsPerUnit'],
        'bones': app.pose_data['bones'],
        'groups': app.pose_data['groups'],
        'lockedAnimationBones': sorted(app.locked_bones),
        'limits': {'attachments': 48},
        'parts': [],
        'clips': [],
    }
    out = io.BytesIO()
    with ZipFile(out, 'w', ZIP_DEFLATED, compresslevel=3) as z:
        z.writestr('view.png', frame_out.getvalue(), ZIP_STORED)
        model['parts'] = [None] * len(app.pose_data['parts'])
        for index, meta, contents in original_thumbnails(app, d):
            model['parts'][index] = {'index': index} | meta
            z.writestr(f'parts/{index}.png', contents, ZIP_STORED)
        for meta, contents in attachment(d):
            index = len(model['parts'])
            model['parts'].append({'index': index} | meta)
            z.writestr(f'parts/{index}.png', contents, ZIP_STORED)
        for index, action in enumerate(app.mapping['animations']):
            clip = app.clip(action)
            model['clips'].append(
                {
                    'index': index,
                    'id': action,
                    'loop': app.clip_loops[action],
                    'duration': clip['duration'],
                    'sampleRate': clip['sampleRate'],
                }
            )
            clip['tracks'] = preview_tracks(clip['tracks'], d['keys'].get(action, {}))
            z.writestr(f'actions/{index}.json', encode(clip))
        z.writestr('model.json', encode(model))
    return sid, out.getvalue()
