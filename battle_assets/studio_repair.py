"""Package registered pose crops and transfer a masked edit onto one private skin."""
import base64
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED

import numpy as np
from PIL import Image, ImageDraw
from contract import require


def png(value, limit=4096):
    with Image.open(io.BytesIO(base64.b64decode(value, validate=True))) as image:
        require(image.format == 'PNG' and max(image.size) <= limit, 'PNG 尺寸或格式不符合要求')
        return image.convert('RGBA')


def encoded(image):
    buf = io.BytesIO()
    image.save(buf, format='PNG')
    return buf.getvalue()


def package(data):
    task = data['task']
    output = io.BytesIO()
    with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
        for key, name in [('full', '合成原貌'), ('under', '移开前件'), ('target', '原图'), ('mask', '蒙版'), ('guide', '标注')]:
            pic = png(data['images'][key])
            require(list(pic.size) == task['size'], '各参考图的尺寸必须相同')
            archive.writestr(name + '.png', encoded(pic))
        archive.writestr('任务.json', json.dumps(task, ensure_ascii=False, indent=2))
        archive.writestr('绘图要求.txt', data['prompt'])
        brief = {'task':'任务.json', 'input':'原图.png', 'mask':'蒙版.png', 'guide':'标注.png',
                 'context':['合成原貌.png','移开前件.png'], 'size':task['size'], 'prompt':data['prompt'],
                 'maskMeaning':'white=edit', 'output':{'format':'PNG','size':task['size']}}
        archive.writestr('绘图交接.json', json.dumps(brief, ensure_ascii=False, indent=2))
        archive.writestr('手动上传.txt', '上传原图.png、蒙版.png 和标注.png，按需附合成原貌.png 和移开前件.png。\n'
                         + data['prompt'] + '\n下载 PNG 后在补画窗口点「回导候选 PNG」。')
    return output.getvalue()


def session_record(app, request):
    folder = app.output / 'repair-tasks'
    if 'record' in request:
        record = request['record']
        task = record['task']
        require(task.get('project') == app.fp and task.get('schema') == 'model-maker.repair/2'
                and task.get('clip') in app.mapping['animations'], '补画记录不属于当前工程')
        name = request.get('name')
        require(isinstance(name, str) and 0 < len(name.strip()) <= 100, '补画任务名称限 1 至 100 字')
        require(isinstance(record['candidates'], list) and len(record['candidates']) <= 32, '每份记录最多 32 张候选')
        folder.mkdir(exist_ok=True)
        key = uuid4().hex
        with TemporaryDirectory(dir=folder) as tmp:
            entry = Path(tmp) / key
            entry.mkdir()
            items = []
            ready = []
            captured = request.get('projection')
            if captured:
                from studio_observation import dependency_hashes
                draft = request['draft']
                app.validate(draft)
                deps = dependency_hashes(app,draft)
                names = [task['target'],task.get('front')]
                read = ['part/'+n for n in names if n]
                read += ['bone/'+draft['props'][n]['bone'] for n in names if n in draft['props']]
                guarded = {k:deps[k] for k in read}
            for item in record['candidates']:
                raw = base64.b64decode(item['png'], validate=True)
                with Image.open(io.BytesIO(raw)) as im:
                    require(im.format == 'PNG' and max(im.size) <= 8192, '记录仅接受 8192 像素以内的 PNG')
                    im.verify()
                digest = hashlib.sha256(raw).hexdigest()
                (entry / (digest + '.png')).write_bytes(raw)
                items.append({k: item[k] for k in ('name', 'sourceAnchors', 'aligned')} | {'sha256':digest})
                if captured and item.get('after') and item['aligned']:
                    candidate = len(items)-1
                    proposal = transfer(app,captured | {'draft':draft,'target':task['target'],'after':item['after']})
                    if proposal['pixels']:
                        material = base64.b64decode(proposal['value']['png'],validate=True)
                        (entry / f'patch-{candidate}.png').write_bytes(material)
                        ready.append({'task':key,'candidate':candidate,'sha256':digest,'patchSHA256':hashlib.sha256(material).hexdigest(),
                                      'part':task['target'],'name':item['name'],'clip':task['clip'],'time':task['time'],
                                      'section':proposal['section'],'pixels':proposal['pixels'],'dependencies':guarded})
            data = record | {'candidates':items}
            (entry / 'ready.json').write_text(json.dumps(ready,ensure_ascii=False),'utf8')
            (entry / 'record.json').write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), 'utf8')
            (entry / 'name.txt').write_text(name.strip(), 'utf8')
            entry.rename(folder / key)
    elif 'id' in request:
        key = request['id']
        require(isinstance(key, str) and len(key) == 32 and all(c in '0123456789abcdef' for c in key), '补画任务编号有误')
        entry = folder / key
        record = json.loads((entry / 'record.json').read_text('utf8'))
        require(record['task']['project'] == app.fp, '补画任务属于其他工程')
        for item in record['candidates']:
            digest = item['sha256']
            require(isinstance(digest, str) and len(digest) == 64 and all(c in '0123456789abcdef' for c in digest), '无效的候选摘要')
            raw = (entry / (digest + '.png')).read_bytes()
            require(hashlib.sha256(raw).hexdigest() == digest, '候选文件摘要不同：' + item['name'])
            item['png'] = base64.b64encode(raw).decode('ascii')
        return record
    entries = sorted(folder.glob('*/name.txt'), key=lambda f: f.stat().st_mtime_ns, reverse=True)
    return {'items':[{'id':f.parent.name, 'name':f.read_text('utf8')} for f in entries]}


def registered_repairs(app):
    items = []
    for f in sorted((app.output/'repair-tasks').glob('*/ready.json')):
        items.extend(json.loads(f.read_text('utf8')))
    return items


def registered_patch(app,draft,op,records):
    from studio_observation import dependency_hashes
    row = next((r for r in records if all(r[k]==op[k] for k in ('part','task','candidate','sha256'))),None)
    require(row is not None,'找不到此作品已校验的补画候选')
    now = dependency_hashes(app,draft)
    for k,previous in row['dependencies'].items():
        require(now.get(k)==previous,'补画登记后的依赖已改变：'+k)
    task_dir=app.output/'repair-tasks'/row['task']
    original=(task_dir/(row['sha256']+'.png')).read_bytes()
    require(hashlib.sha256(original).hexdigest()==row['sha256'],'已登记候选原图摘要改变')
    raw=(task_dir/f"patch-{row['candidate']}.png").read_bytes()
    require(hashlib.sha256(raw).hexdigest()==row['patchSHA256'],'已登记回填素材摘要改变')
    section,base,*_=repair_surface(app,draft,row['part'])
    require(section==row['section'],'回填部件的类型已改变')
    return section,base | {'png':base64.b64encode(raw).decode('ascii')},row


def inside_triangles(points, index, w, h):
    """Pixel centres and barycentric coordinates; shared edges are checked by correspondence."""
    for ids in index:
        a, b, c = points[ids]
        u, v = b - a, c - a
        det = u[0] * v[1] - u[1] * v[0]
        if abs(det) < 1e-9:
            continue
        lo = np.maximum(0, np.ceil(np.min(points[ids], axis=0) - .5).astype(int))
        hi = np.minimum([w, h], np.floor(np.max(points[ids], axis=0) - .5).astype(int) + 1)
        if np.any(lo >= hi):
            continue
        for top in range(lo[1], hi[1], 96):
            yy, xx = np.mgrid[top:min(top+96, hi[1]), lo[0]:hi[0]]
            x, y = xx + .5 - a[0], yy + .5 - a[1]
            s, t = (x*v[1] - y*v[0])/det, (u[0]*y - u[1]*x)/det
            valid = (s >= -1e-8) & (t >= -1e-8) & (s+t <= 1+1e-8)
            yield ids, yy[valid], xx[valid], s[valid], t[valid]


def mapped(points, index, target, size):
    w, h = size
    coords = np.full((h, w, 2), np.nan, dtype=np.float32)
    ambiguous = np.zeros((h, w), dtype=bool)
    for ids, y, x, s, t in inside_triangles(points, index, w, h):
        a, b, c = target[ids]
        dest = a + s[:, None]*(b-a) + t[:, None]*(c-a)
        old = coords[y, x]
        ambiguous[y, x] |= np.any(np.abs(old - dest) > 1e-3, axis=1)
        coords[y, x] = dest
    return coords, ambiguous


def repair_surface(app, draft, name):
    if name in draft.get('props', {}):
        section = 'props'
        value = draft[section][name]
        uvs, faces = value['uv'], value['tr']
    elif name in draft.get('marks', {}):
        section = 'marks'
        value = draft[section][name]
        uvs, faces = value['uv'], app.by_part[value['source']]['triangles']
    else:
        section = 'skins'
        require(name in app.by_part, '当前工程找不到目标部件')
        p = app.by_part[name]
        require(p['inherit'] and not p['lock'] and name not in draft['hidden'], '该片只支持补画参考')
        value = draft[section].get(name, {'wide': 1, 'high': 1})
        uvs, faces = p['newUV'], p['triangles']
    if 'png' in value:
        base = png(value['png'])
    else:
        recolor = draft.get('recolors', {}).get(p.get('recolorSlot'), {})
        atlas = recolor.get('png') or draft['textures'].get(p['tex'])
        with (png(atlas, max(app.textures[p['tex']][1:])) if atlas else Image.open(app.textures[p['tex']][0])) as image:
            x, y, w, h = p['crop']
            base = image.crop((x, y, x+w, y+h)).convert('RGBA')
        uv = np.asarray(p['newUV']).reshape(-1, 2) * base.size
        matte = Image.new('L', base.size)
        pencil = ImageDraw.Draw(matte)
        for ids in np.asarray(p['triangles']).reshape(-1, 3):
            pencil.polygon([tuple(pt) for pt in uv[ids]], fill=255)
        base = Image.composite(base, Image.new('RGBA', base.size), matte)
    # Validate the actual insertion even before artwork comes back. Adding a skin can
    # conflict with an existing mark, edited vertices or the project's skin limit.
    if name not in draft[section]:
        initial = {**value, 'png': base64.b64encode(encoded(base)).decode()}
        app.validate({**draft, section: {**draft[section], name: initial}})
    return section, value, base, np.asarray(uvs).reshape(-1, 2) * base.size, np.asarray(faces).reshape(-1, 3)


REASONS = {
    'outside': ('红 · 网格外', (255, 58, 65, 205)),
    'fold': ('橙 · 姿势投影重叠', (255, 144, 36, 215)),
    'bounds': ('紫 · UV 超界或退化', (178, 85, 255, 215)),
    'shared': ('黄 · UV 重叠', (255, 219, 36, 220)),
    'empty': ('灰 · 无可回填纹素', (154, 166, 179, 205)),
    'locked': ('灰 · 仅作参考', (154, 166, 179, 205)),
}


def diagnosis(selected, failures, touched, detail=''):
    counts = {key: int(mark.sum()) for key, mark in failures.items() if mark.any()}
    overlay = None
    if counts:
        colors = np.zeros((*selected.shape, 4), dtype=np.uint8)
        for key in counts:
            colors[failures[key]] = REASONS[key][1]
        overlay = base64.b64encode(encoded(Image.fromarray(colors))).decode()
    message = '，'.join(f'{REASONS[k][0]} {n} 像素' for k, n in counts.items())
    return dict(ok=not counts, selected=int(selected.sum()), texels=touched, counts=counts,
                overlay=overlay, message='。'.join(filter(None, (message, detail))))


def screen_samples(uv, xy, faces, top, width, height):
    for ids, ty, tx, s, t in inside_triangles(uv-[0, top], faces, width, height):
        a, b, c = xy[ids]
        u, v = b-a, c-a
        dest = a + s[:, None]*u + t[:, None]*v
        flat = abs(u[0]*v[1]-u[1]*v[0]) < 1e-9
        interior = (s > 1e-8) & (t > 1e-8) & (s+t < 1-1e-8)
        yield ty, tx, dest, interior, flat


def transfer(app, data, *, inspect=False):
    draft, name = data['draft'], data['target']
    app.validate(draft)
    mask = png(data['mask'], 2048)
    selected = np.asarray(mask)[:, :, 0] > 127
    require(selected.any(), '请先圈定补画范围')
    try:
        section, value, base, uv, triangles = repair_surface(app, draft, name)
    except ValueError as error:
        if inspect:
            return diagnosis(selected, {'locked': selected}, 0, str(error))
        raise
    xy = np.asarray(data['xy'], dtype=float).reshape(-1, 2)
    require(xy.shape == uv.shape and np.isfinite(xy).all() and np.abs(xy).max() < 1e8, '无效的姿势投影')
    # Repeated indices describe one surface even if the face was listed twice.
    triangles = np.unique(np.sort(triangles, axis=1), axis=0)
    forward, folded = mapped(xy, triangles, uv, mask.size)
    finite = np.isfinite(forward).all(axis=2)
    failures = dict(outside=selected & ~finite, fold=selected & folded,
                    bounds=selected & finite & np.any((forward < 0) | (forward >= base.size), axis=2),
                    shared=np.zeros_like(selected))
    ab, ac = uv[triangles[:, 1]] - uv[triangles[:, 0]], uv[triangles[:, 2]] - uv[triangles[:, 0]]
    collapsed = np.abs(ab[:, 0]*ac[:, 1] - ab[:, 1]*ac[:, 0]) < 1e-9
    for _, y, x, _, _ in inside_triangles(xy, triangles[collapsed], *mask.size):
        failures['bounds'][y, x] |= selected[y, x]
    del forward, folded
    w, h = mask.size
    if not inspect:
        before, after = (png(data[k], 2048) for k in ('before', 'after'))
        require(before.size == after.size == mask.size, '候选图须与导出的局部图同尺寸')
        old, new, pixels = np.asarray(before), np.asarray(after), np.array(base)
    touched = changed = 0
    # Work in strips so even a 4096px private skin fits in memory. Keep the
    # selected side of a numerically shared edge when its centre falls on a boundary.
    for top in range(0, base.height, 96):
        height = min(96, base.height-top)
        coords = np.full((height, base.width, 2), np.nan)
        overlaps = np.zeros((height, base.width), dtype=bool)
        interior = np.zeros_like(overlaps)
        source = np.full((height, base.width), -1, dtype=np.int32)
        for ty, tx, dest, inner, flat in screen_samples(uv, xy, triangles, top, base.width, height):
            # Independent UV islands can coincide in this pose and separate in another.
            overlaps[ty, tx] |= np.isfinite(coords[ty, tx, 0]) & (inner | interior[ty, tx])
            overlaps[ty, tx] |= np.any(np.abs(coords[ty, tx]-dest) > 1e-4, axis=1)
            interior[ty, tx] |= inner
            coords[ty, tx] = dest
            sx, sy = np.floor(dest).astype(int).T
            valid = (sx >= 0) & (sx < w) & (sy >= 0) & (sy < h)
            keep = valid & selected[sy.clip(0, h-1), sx.clip(0, w-1)]
            if flat:
                failures['fold'][sy[keep], sx[keep]] = True
            source[ty[keep], tx[keep]] = sy[keep]*w + sx[keep]
        conflict = overlaps & (source >= 0)
        if conflict.any():
            # Report every selected footprint of a shared texel, including the
            # earlier triangle when the final triangle projected outside this crop.
            for ty, tx, dest, _, _ in screen_samples(uv, xy, triangles, top, base.width, height):
                sx, sy = np.floor(dest[conflict[ty, tx]]).astype(int).T
                valid = (sx >= 0) & (sx < w) & (sy >= 0) & (sy < h)
                sx, sy = sx[valid], sy[valid]
                failures['shared'][sy, sx] |= selected[sy, sx]
        ty, tx = np.nonzero((source >= 0) & ~overlaps)
        touched += len(tx)
        if not inspect:
            sy, sx = np.divmod(source[ty, tx], w)
            diff = np.any(old[sy, sx] != new[sy, sx], axis=1)
            pixels[top+ty[diff], tx[diff]] = new[sy[diff], sx[diff]]
            changed += int(diff.sum())
    if not touched and not any(mark.any() for mark in failures.values()):
        failures['empty'] = selected
    report = diagnosis(selected, failures, touched)
    if inspect:
        report['texture'] = hashlib.sha256(f'{base.width}x{base.height}:'.encode() + base.tobytes()).hexdigest()
        return report
    require(report['ok'], report['message'])
    entry = {**value, 'png': base64.b64encode(encoded(Image.fromarray(pixels))).decode()}
    app.validate({**draft, section: {**draft[section], name: entry}})
    return {'section': section, 'value': entry, 'pixels': changed}

