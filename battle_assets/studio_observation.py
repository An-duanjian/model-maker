"""Build portable read-only evidence from the current in-memory Studio draft."""

from collections import defaultdict
from contextlib import closing, nullcontext
import base64
import hashlib
import hmac
import io
import json
import math
import re
import secrets
import sqlite3
from functools import lru_cache
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from PIL import Image, ImageDraw

from contract import require
from model_observe import SCHEMA, PROPOSAL_SCHEMA, EDIT_FIELDS, MARK_FIELDS, OPS, pose_sample, preview_tracks


@lru_cache(maxsize=1)
def tool_version():
    here = Path(__file__).parent
    files = {here / name for name in ('visual_studio.py','model_observe.py','action_probe.py','geometry.py',
                                      'battle_assets.py','contract.py','studio_picker.pyw')}
    files.update(here.glob('studio_*.py'))
    files.update(p for p in (here/'studio-v4').iterdir() if p.suffix in ('.js','.html','.css'))
    digest=hashlib.sha256()
    for file in sorted(files):
        digest.update(file.relative_to(here).as_posix().encode()+b'\0')
        digest.update(file.read_bytes())
    return {'observation':SCHEMA, 'proposal':PROPOSAL_SCHEMA, 'work':'model-maker.work/1', 'operations':OPS,
            'build':digest.hexdigest()}


def mark_settings(p):
    return {k:p.get(k, {'scope':'single','effect':'scale','timing':'tempo'}.get(k)) for k in MARK_FIELDS
            if k != 'visibleFrames' or k in p}


def rule_parts(app, d):
    marked = {m['source'] for m in d['marks'].values()}
    result = {}
    for k, p in app.by_part.items():
        block = p['lock'] or ('已有继承换肤' if k in d['skins'] else '已绑定表面印记' if k in marked else None)
        result[k] = {'kind':'original','canHide':not block,'hidden':k in d['hidden'],'hideBlockedBy':block}
    for k, p in d['props'].items():
        result[k] = {'kind':'attachment'} | {f:p[f] for f in EDIT_FIELDS}
    for k, p in d['marks'].items():
        result[k] = {'kind':'mark','settings':mark_settings(p)}
    return result


def effective_action(app, d, name):
    clip = app.clip(name)
    for tok, edits in d['keys'].get(name, {}).items():
        if tok in clip['channels']:
            clip['channels'][tok]['edits'] = edits
    return clip


def dependency_hashes(app, d):
    from studio_project import draft_digest as digest
    from studio_motion import reference, motion_revision, decisions
    result, edits = {}, defaultdict(dict)
    result['motion/game']=digest(reference(app))
    result['motion/base']=app.man['sourceSha256']
    verdicts=decisions(app,d)
    for name in app.clip_rates:
        result['action/'+name]=digest([motion_revision(app,d,name),verdicts.get(name)])
    for clip, changes in d['keys'].items():
        for token, value in changes.items():
            edits[token.split('/')[0]][clip+'/'+token] = value
    for b in app.pose_data['bones']:
        name = b['name']
        result['bone/'+name] = digest([result.get('bone/'+b.get('parent','')),edits.get(name)])
    textures = {k:digest(v) for k,v in d['textures'].items()}
    renderers = {k:digest(v) for k,v in d.get('renderers',{}).items()}
    recolors = {k:digest(v) for k,v in d.get('recolors',{}).items()}
    marks = {k:digest(v) for k,v in d['marks'].items()}
    for k,p in app.by_part.items():
        vertices = d['vertices'].get(p['mesh'],{})
        result['part/'+k] = digest([k in d['hidden'],p.get('maskGroup') in d['masked'],d['skins'].get(k),
            renderers.get(p['renderer']),textures.get(p['tex']),recolors.get(p.get('recolorSlot')),
            {str(i):vertices[str(i)] for i in p['ids'] if str(i) in vertices},
            [marks[n] for n,m in sorted(d['marks'].items()) if m['source']==k],
            d.get('swaps',{}).get(k),[result.get('bone/'+b) for b in p['influences']]])
    for k,p in d['marks'].items():
        result['part/'+k]=digest([marks[k],result.get('part/'+p['source']),result.get('part/'+p['over'])])
    for k,p in d['props'].items():
        result['part/'+k]=digest(p)
    from studio_repair import registered_repairs
    for r in registered_repairs(app):
        result['repair/'+r['task']+'/'+str(r['candidate'])]=digest([r['part'],r['sha256'],r['patchSHA256']])
    return result


def record_snapshot(app, sid, draft, view):
    with closing(sqlite3.connect(app.output / 'observations.sqlite3')) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS snapshot (id TEXT UNIQUE, view TEXT, deps TEXT)')
        db.execute('INSERT INTO snapshot VALUES (?,?,?)',(sid,json.dumps(view),json.dumps(dependency_hashes(app,draft))))
        db.execute('DELETE FROM snapshot WHERE rowid NOT IN (SELECT rowid FROM snapshot ORDER BY rowid DESC LIMIT 64)')


def review_snapshot(app, key, d, p):
    snapshot = p['snapshot']
    require(isinstance(snapshot,str) and re.fullmatch(r'[a-f0-9]{32}\.[a-f0-9]{64}',snapshot), '快照编号有误')
    path = app.output / 'observations.sqlite3'
    old = None
    if path.is_file():
        with closing(sqlite3.connect(path)) as db:
            old = db.execute('SELECT view,deps FROM snapshot WHERE id=?',(snapshot,)).fetchone()
    exact = matches(key,d,snapshot)
    require(old or exact, '未找到此作品的观察记录，请重新导出快照')
    if any(o['op']=='action.chain' for o in p['operations']):
        require(old,'骨链提案需要有来源指纹的观察记录，请重新观察')
    if old and (not exact or any(o['op'] in ('repair.apply','action.chain') for o in p['operations'])):
        previous, now = json.loads(old[1]), dependency_hashes(app,d)
        for i, op in enumerate(p['operations'],1):
            deps = []
            part = op.get('part')
            if part:
                deps.append('part/'+part)
            if op['op'].startswith('attachment.'):
                bones = [op.get('bone'), op.get('set',{}).get('bone'),d['props'].get(part,{}).get('bone')]
                deps.extend('bone/'+b for b in bones if b)
            if op['op']=='repair.apply':
                deps.append('repair/'+op['task']+'/'+str(op['candidate']))
            if op['op']=='action.chain':
                deps.extend(['action/'+op['clip'],'motion/'+op['source']])
            if op['op']=='action.key':
                deps.append('bone/'+op['channel'].split('/')[0])
            for dep in deps:
                require(dep in previous and previous[dep]==now.get(dep), f'第 {i} 项依赖已变化：{dep}。请核对该对象并重新观察')
    return json.loads(old[0]) if old else None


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
    renderer = draft.get('renderers',{}).get(p['renderer'],{})
    patch = renderer.get('parts',{}).get(name)
    uv = p['newUV']
    if patch:
        from studio_renderers import region
        slot = app.renderers[p['renderer']]['slots'][p['slot']]
        uv = region(app,p,slot)['uv']
        image = png_image(patch)
    elif skin:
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
    has_art = bool(renderer)
    hide_reason = lock or ('渲染器已有独立设置' if has_art else None) or (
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
        'renderer': p['renderer'], 'material': p['material'], 'repeatUV': p['repeatUV'],
        'adjustedUV': p['adjustedUV'], 'protectedBone': p['protectedBone'],
        'visible': not (hidden or masked) and renderer.get('enabled',True),
        'slot': p.get('slot'), 'tile': p['tile'], 'privatePatch': bool(patch),
        'hidden': hidden,
        'masked': masked,
        'hasInheritedSkin': skin is not None,
        'lock': lock or None,
        'canHide': hide_reason is None,
        'hideBlockedBy': hide_reason,
        'canReplaceSkin': bool(
            can_inherit and not (hidden or marked or has_vertex_edits or has_art)
        ),
        'canEditAtlas': p['tex'] not in app.locked_tex,
        'vertices': len(p['ids']),
        'triangles': len(p['triangles']) // 3,
    }, thumbnail(image, uv, p['triangles'])


def original_thumbnails(app, draft, selected=None):
    # Decode each source atlas once; release it before opening the next. Indices still
    # follow editor draw order, independent of how the thumbnail members are stored.
    by_atlas = defaultdict(list)
    for i, p in enumerate(app.pose_data['parts']):
        if selected is not None and p['name'] not in selected:
            continue
        slot = p.get('recolorSlot')
        private = draft.get('renderers',{}).get(p['renderer'],{}).get('slots',{}).get(p.get('slot'))
        by_atlas[p['tex'], slot if slot in draft.get('recolors', {}) else None, private].append((i, p))
    for (tex, slot, private), rows in by_atlas.items():
        needed = any(
            p['name'] not in draft['skins'] and min(p['crop'][2:]) > 0 for _, p in rows
        )
        replacement = draft['recolors'][slot]['png'] if slot else private or draft['textures'].get(tex)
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


def attachment(draft, selected=None):
    for part, p in draft['props'].items():
        if selected is not None and part not in selected:
            continue
        yield {
            'id': part,
            'label': p['label'],
            'kind': 'attachment',
            'family': p['label'].split(' · ')[0],
            'bone': p['bone'],
            'visible': True,
            'canTransform': True,
            'transform': {k: p[k] for k in ('x', 'y', 'angle', 'scale', 'depth')},
            'vertices': len(p['xy']) // 2,
            'triangles': len(p['tr']) // 3,
        }, thumbnail(png_image(p['png']), p['uv'], p['tr'])
    for part, p in draft['marks'].items():
        if selected is not None and part not in selected:
            continue
        yield {
            'id': part,
            'label': p['label'],
            'kind': 'mark',
            'settings': mark_settings(p),
            'source': p['source'],
            'action': p['clip'],
            'scope': p.get('scope', 'single'),
            'effect': p.get('effect', 'scale'),
        }, thumbnail(png_image(p['png']))


def vertex_observation(app, draft, view, probe):
    from studio_motion import frame_range
    from studio_motion_pose import skin_data
    part = view.get('part')
    host = draft['marks'].get(part, {}).get('source', part)
    v = probe.get('vertex')
    require(type(v) is int and v >= 0 and (host in app.by_part or host in draft['props']), '顶点取景无效')
    mesh = app.by_part.get(host)
    if mesh:
        require(v < len(mesh['uvs']) // 2, '顶点编号超出分片')
        ids, names, joints, _, weights, _ = skin_data(app, mesh)
        totals = {}
        for joint, weight in zip(joints[ids == v], weights[ids == v]):
            if weight > 0:
                name = names[joint]
                totals[name] = totals.get(name, 0) + float(weight)
    else:
        prop = draft['props'][host]
        require(v < len(prop['xy']) // 2, '顶点编号超出附件')
        totals = {prop['bone']: 1.0}
    scan = probe.get('scan')
    if scan is not None:
        require(isinstance(scan, dict) and scan.keys() == {'source','range','valid','skipped','worst'}
                and scan['source'] in ('base','game'), '顶点帧段报告无效')
        frame_range(app, view['clip'], scan['range'])
        lo, hi = scan['range']
        require(all(type(scan[k]) is int and scan[k] >= 0 for k in ('valid','skipped'))
                and scan['valid'] + scan['skipped'] == hi-lo+1, '顶点采样覆盖不符')
        w = scan['worst']
        require((w is None) == (scan['valid'] == 0), '缺少最大偏移帧')
        if w is not None:
            require(w.keys() == {'frame','distance','refXY','draftXY'} and type(w['frame']) is int and lo <= w['frame'] <= hi
                    and all(len(w[k]) == 2 and all(math.isfinite(i) for i in w[k]) for k in ('refXY','draftXY'))
                    and math.isclose(math.dist(w['refXY'],w['draftXY']),w['distance'],abs_tol=1e-6), '顶点偏移无效')
    return {'part':part, 'host':host, 'vertex':v, 'nativeVertex':mesh['ids'][v] if mesh and mesh.get('ids') else None,
            'directWeights':dict(sorted(totals.items(),key=lambda item:-item[1])), 'scan':scan,
            'space':'editor-projection/model-pixels', 'image':'view.png'}


def packet(app, data, key):
    require(
        type(data) == dict and {'draft','view','frame'} <= data.keys() <= {'draft','view','frame','geometry','vertexProbe','worstImage'},
        '无效的观察快照请求',
    )
    d, view = data['draft'], data['view']
    app.validate(d)
    require(type(view) == dict and {'clip','time'} <= view.keys() <= {'clip','time','part','bone','camera','scope'}, '无效的动作取景')
    ids = app.by_part.keys() | d['props'].keys() | d['marks'].keys() | {'swap_'+p for p in d.get('swaps',{})}
    require(('part' not in view or view['part'] in ids) and ('bone' not in view or view['bone'] in app.bone_names), '当前选区有误')
    if 'camera' in view:
        c = view['camera']
        require(type(c) is dict and c.keys()=={'x','y','s'} and all(type(v) in (int,float) and math.isfinite(v) for v in c.values()) and c['s']>0,'取景变换无效')
    selected = None
    if 'scope' in view:
        require(view['scope']=='selection' and view.get('part') in ids, '请选择用于局部观察的分片')
        part = view['part']
        root = d['marks'].get(part,{}).get('source',part)
        anchor = d['props'].get(root,{}).get('bone') or app.by_part.get(root,{}).get('anchor')
        family = d['props'].get(root,{}).get('label','').split(' · ')[0]
        assigned=d.get('families',{}).get(part)
        selected = {part, root} | {k for k,p in app.by_part.items() if p['anchor']==anchor}
        selected.update(k for k,p in d['props'].items() if p['bone']==anchor or (family and p['label'].split(' · ')[0]==family))
        selected.update(k for k,p in d['marks'].items() if p['source'] in selected)
        if assigned: selected.update(k for k,v in d['families'].items() if v==assigned)
    geometry = data.get('geometry',{})
    require(isinstance(geometry,dict) and geometry.keys()<=ids,'本帧部件编号有误')
    for v in geometry.values():
        box = v.get('bounds',[])
        require(v.get('state') in ('hidden','degenerate','expanded') and isinstance(box,list)
                and len(box) in (0,4) and all(type(x) in (int,float) and math.isfinite(x) for x in box), '本帧投影数据无效')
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
        'tool':tool_version(), 'capabilities':app.capabilities, 'attachmentCount':len(d['props']),
        'preview': 'orthographic-studio-projection',
        'pixelsPerUnit': app.pose_data['pixelsPerUnit'],
        'bones': app.pose_data['bones'],
        'groups': app.pose_data['groups'],
        'lockedAnimationBones': sorted(app.locked_bones),
        'limits': {'attachments': 48},
        'parts': [],
        'clips': [],
    }
    from studio_repair import registered_repairs
    model['repairs'] = [{k:v for k,v in row.items() if k!='dependencies'} for row in registered_repairs(app)
                        if selected is None or row['part'] in selected]
    from studio_motion import status
    from studio_pose_library import saved_poses
    model['rendererAssets']=app.renderers
    model['motion']=status(app,d)
    model['motion']['localPoses']=saved_poses(app)
    model['motion']['swaps']=[{'target':k,'donor':v['donor'],'clip':v['clip'],'frames':v['frames'],
                               'geometry':geometry.get('swap_'+k,{}),'custom':'custom' in v} for k,v in d.get('swaps',{}).items()]
    if 'vertexProbe' in data:
        model['vertexProbe'] = vertex_observation(app,d,view,data['vertexProbe'])
    model['bookmarks']=app.pose_bookmarks()
    from studio_project import review_frames, seam_scans
    model['nativeFrames']=review_frames(app,d)
    model['seamScans']=seam_scans(app,d)
    out = io.BytesIO()
    with ZipFile(out, 'w', ZIP_DEFLATED, compresslevel=3) as z:
        z.writestr('view.png', frame_out.getvalue(), ZIP_STORED)
        if 'worstImage' in data:
            probe = model.get('vertexProbe',{})
            require((probe.get('scan') or {}).get('worst') and isinstance(data['worstImage'],str)
                    and len(data['worstImage']) <= 2_000_000, '缺少最大偏移帧或局部图无效')
            with png_image(data['worstImage']) as image:
                require(image.format == 'PNG' and image.size == (640,320), '最大偏移帧局部图尺寸无效')
                png = io.BytesIO()
                image.convert('RGBA').save(png,format='PNG')
            probe['worstImage'] = 'probe-worst.png'
            z.writestr('probe-worst.png',png.getvalue(),ZIP_STORED)
        originals = sorted(original_thumbnails(app, d, selected),key=lambda x:x[0])
        for _, meta, contents in originals:
            index = len(model['parts'])
            model['parts'].append({'index':index} | meta)
            z.writestr(f'parts/{index}.png', contents, ZIP_STORED)
        for meta, contents in attachment(d, selected):
            index = len(model['parts'])
            model['parts'].append({'index': index} | meta)
            z.writestr(f'parts/{index}.png', contents, ZIP_STORED)
        for index, action in enumerate([view['clip']] if selected is not None else app.mapping['animations']):
            clip = effective_action(app,d,action)
            model['clips'].append(
                {
                    'index': index,
                    'id': action,
                    'loop': app.clip_loops[action],
                    'duration': clip['duration'],
                    'sampleRate': clip['sampleRate'],
                }
            )
            from studio_motion import reference
            entry=model['clips'][-1]
            entry['baseTracks']='draft'
            if d['keys'].get(action):
                z.writestr(f'sources/base/{index}.json',encode({'tracks':clip['tracks'],'duration':clip['duration']}))
                entry['baseTracks']='base'
            if model['motion']['game']:
                if model['motion']['game']['sha']==app.man['sourceSha256']:
                    entry['gameTracks']=entry['baseTracks']
                else:
                    original=reference(app,action)
                    if original:
                        entry['gameTracks']='game'
                        z.writestr(f'sources/game/{index}.json',encode(original))
            clip['tracks'] = preview_tracks(clip['tracks'], d['keys'].get(action, {}))
            if action==view['clip']:
                mats = pose_sample(model['bones'],clip['tracks'],time)
            z.writestr(f'actions/{index}.json', encode(clip))
        for row in model['parts']:
            name = row['id']
            if name in d.get('families',{}): row['family']=d['families'][name]
            frame = geometry.get(name,{})
            state = frame.get('state','hidden' if 'geometry' in data else 'unknown')
            if row.get('visible') is False:
                state='hidden'
            elif row['kind']=='attachment':
                a,b,c,e,*_ = mats[row['bone']]['world']
                state='degenerate' if abs(a*e-b*c)<1e-7 else frame.get('state','expanded')
            row['frameState'] = state
            if 'bounds' in frame: row['bounds']=frame['bounds']
        z.writestr('model.json', encode(model))
    record_snapshot(app,sid,d,view)
    return sid, out.getvalue()
