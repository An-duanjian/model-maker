"""FGO offline visual editing service. All writes stay in a separate project-specific output tree."""

from __future__ import annotations
import time, urllib.request, re, argparse, base64, copy, hashlib, io, json, math, mimetypes, os, secrets, shutil, sys, threading, uuid, webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from contract import ROOT, Bundle, require, read_json, sha
from geometry import mesh_geometry, obj_build
from battle_assets import np_build
from analysis.spine_bridge.animation import timeline_channel
from analysis.spine_bridge.writeback import writeback
from PIL import Image
from studio_toolbox import Library
from studio_planar import protect, usage, validate_skin, inherit_build
from studio_masks import groups as mask_groups, build_masks
from studio_marks import validate_marks, build_marks
from studio_layers import rig, remove_parts, valid_prop, install_props, sequence_curves

HERE = Path(__file__).resolve().parent
ASSETS = HERE / 'studio-v4'
EX = ROOT / 'analysis/battle-asset-contract'
KEYS = (
    'textures',
    'vertices',
    'keys',
    'events',
    'cameras',
    'hidden',
    'props',
    'cameraKeys',
    'skins',
    'marks',
    'masked',
)


def jb(d):
    return json.dumps(d, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf8')


def num(v):
    return type(v) in (int, float) and math.isfinite(v) and abs(v) < 1e10


def safe_name(v):
    require(
        type(v) == str and Path(v).name == v and not any(x in v for x in ('/', '\\', ':')),
        'Invalid local asset name',
    )
    return v


def getkeys(doc, clip, token):
    bone, kind, f = token.split('/')
    tracks = doc['animations'][clip]['bones'].get(bone, {})
    ls, field = timeline_channel(tracks, kind, f)
    return ls, field, (1 if kind == 'scale' else 0)


class Studio:
    def __init__(self, model, np, output):
        self.model, self.np = Path(model).resolve(), Path(np).resolve() if np else None
        self.mapping = read_json(self.model / 'mapping.json')
        self.doc = read_json(self.model / 'editable/character.json')
        self.man = read_json(self.model / 'source-manifest.json')
        self.actor = Bundle(self.model / 'source/model.bundle', 'actor')
        self.id = self.actor.id
        require(
            self.man['sourceSha256'] == sha(self.actor.raw), 'Actor source fingerprint mismatch'
        )
        self.npd = (
            read_json(self.np / 'edit.json')
            if self.np
            else {'events': {}, 'cameraPositions': {}, 'artTextures': {}, 'duration': 0}
        )
        self.textures = {}
        self.mesh = {}
        for i, t in self.mapping['textures'].items():
            self.textures['m' + i] = (
                self.model / 'editable/images' / (safe_name(t['image']) + '.png'),
                t['width'],
                t['height'],
            )
        for i, t in self.npd['artTextures'].items():
            self.textures['n' + i] = (self.np / 'images' / safe_name(t['png']), *t['size'])
        for o in self.actor.of('Mesh'):
            verts, faces = mesh_geometry(o)
            d = o.read()
            from UnityPy.helpers.MeshHelper import MeshHandler

            h = MeshHandler(d)
            h.process()
            uv = [[x, 1 - y] for x, y in h.m_UV0] if h.m_UV0 else []
            mid = str(o.path_id)
            ats = [v for v in self.mapping['attachments'].values() if v.get('meshID') == mid]
            texids = list(
                dict.fromkeys('m' + str(v['textureID']) for v in ats if v.get('textureID'))
            )
            self.mesh[mid] = {
                'name': d.m_Name,
                'positions': verts,
                'triangles': [[i - 1 for i in f] for f in faces],
                'uv': uv,
                'texture': texids[0] if len(texids) == 1 else None,
            }
        if self.np:
            supplied = read_json(self.np / 'sources.json').get('actor')
            require(
                not supplied or supplied == self.man['sourceSha256'],
                '宝具工程关联的角色包与模型工程不一致，请改选匹配工程或仅打开模型。',
            )
        self.sig = hashlib.sha256()
        for p in (
            [
                self.model / 'mapping.json',
                self.model / 'editable/character.json',
                self.model / 'source-manifest.json',
            ]
            + ([self.np / 'edit.json', self.np / 'sources.json'] if self.np else [])
            + [t[0] for t in self.textures.values()]
        ):
            self.sig.update(bytes.fromhex(sha(p.read_bytes())))
        self.fp = self.sig.hexdigest()
        self.output = Path(output).resolve() / self.fp[:16]
        require(
            not any(
                self.output.is_relative_to(p) for p in [self.model] + ([self.np] if self.np else [])
            ),
            'Output must be separate from input projects',
        )
        self.legacy = (
            self.output / 'studio-v3/draft.json'
            if (self.output / 'studio-v3/draft.json').exists()
            else self.output / 'draft.json'
        )
        self.migration = ''
        v4 = self.output / 'studio-v4/draft.json'
        self.legacy = v4 if v4.is_file() else self.legacy
        self.output = self.output / 'studio-v4-surface'
        self.output.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.busy = threading.Lock()
        self.pose_data = rig(self.doc, self.mapping, 'm')
        self.by_part = {p['name']: p for p in self.pose_data['parts']}
        self.bone_names = set(self.pose_data['groups'])
        self.sc = {}
        self.cutin = None
        self.camera_usage = {}
        protect(self)
        self.mask_groups = mask_groups(self)
        if self.np:
            digests = read_json(self.np / 'sources.json')
            art_hash = None
            if 'sequence' in digests:
                seq = Bundle(self.np / 'source/sequence.bundle', 'sequence')
                art_hash = sha((self.np / 'source/art.bundle').read_bytes())
                require(
                    sha(seq.raw) == digests['sequence'] and art_hash == digests['art'],
                    'Sequence source hash mismatch',
                )
                self.sc = sequence_curves(seq)
            if 'camera' in digests:
                c = Bundle(self.np / 'source/camera.bundle', 'camera')
                require(sha(c.raw) == digests['camera'], 'Camera hash mismatch')
                mp = EX / 'group668/decrypted/Servants-Motion-668.bundle'
                motion = None
                if 'motion' in digests:
                    motion = Bundle(self.np / 'source/motion.bundle', 'motion')
                    require(sha(motion.raw) == digests['motion'], 'Motion source hash mismatch')
                elif (
                    digests['camera'].lower()
                    == 'e91602cdf1cf04965dc7b0afbffec50b93a6bb5e0c709a8005f1342b4b342cdd'
                    and mp.is_file()
                    and sha(mp.read_bytes())
                    == 'bf3aff804554f8ce56e4e113aa3c1e2bafc7151ac0e506887b4b20f2a4014b06'
                ):
                    motion = Bundle(mp, 'motion')
                self.camera_usage = usage(c, motion)
            # Keep the next line verbatim: portable-release/build_portable.py replaces it by exact text.
            cut=EX/'np-cutin-205420-preview'  # fmt: skip
            if (cut / 'source-manifest.json').is_file() and read_json(cut / 'source-manifest.json')[
                'sourceSha256'
            ] == art_hash:
                from analysis.spine_bridge.writeback import verify_project

                _, _, m, doc = verify_project(cut)
                self.cutin = {
                    'target': '/AllEffects/' + m['sourceRoot']['path'],
                    'pose': rig(doc, m, 'n'),
                    'clips': {k: v.get('bones', {}) for k, v in doc['animations'].items()},
                }
                from studio_layers import bake_cutin

                self.cutin['spatial'] = bake_cutin(
                    cut,
                    m,
                    {
                        e['fields']['AnimationName']
                        for e in self.npd['events'].values()
                        if e['target'] == self.cutin['target']
                        and e['fields'].get('AnimationName') in m['animations']
                    },
                )
        self.clip_loops = {
            k: bool(self.actor.obj[int(v['pathID'])].read_typetree()['m_MuscleClip']['m_LoopTime'])
            for k, v in self.mapping['animations'].items()
        }
        self.initial = self.empty()
        if self.legacy.is_file() and not (self.output / 'draft.json').is_file():
            try:
                legacy = self.empty() | read_json(self.legacy)
                self.validate(legacy)
                self.initial = legacy
            except (ValueError, KeyError, TypeError) as e:
                self.migration = (
                    '旧草稿不符合新锁定规则，本次从原版打开。旧文件未改动：'
                    + str(self.legacy)
                    + ' · '
                    + str(e)
                )

    def empty(self):
        return {'project': self.fp, **{k: {} for k in KEYS}}

    def draft(self):
        p = self.output / 'draft.json'
        return self.empty() | (read_json(p) if p.exists() else self.initial)

    def info(self):
        return {
            'version': 4,
            'surfaceMarks': True,
            'surfaceOpacity': True,
            'surfaceScope': True,
            'globalTextureMasks': True,
            'partAuthoring': True,
            'clipLoops': self.clip_loops,
            'migration': self.migration,
            'cameraUsage': self.camera_usage,
            'lockedTextures': sorted(self.locked_tex),
            'sceneCurves': self.sc,
            'hasCutin': self.cutin is not None,
            'project': self.fp,
            'id': self.id,
            'output': str(self.output),
            'textures': {
                k: {
                    'name': (
                        p.stem.split('__')[0]
                        if k[0] == 'm'
                        else self.npd['artTextures'][k[1:]]['name']
                    ),
                    'w': w,
                    'h': h,
                }
                for k, (p, w, h) in self.textures.items()
            },
            'meshes': {
                i: {
                    'name': v['name'],
                    'vertices': len(v['positions']),
                    'faces': len(v['triangles']),
                }
                for i, v in self.mesh.items()
            },
            'clips': {k: round(t['duration'], 5) for k, t in self.mapping['animations'].items()},
            'events': self.npd['events'],
            'cameras': self.npd['cameraPositions'],
            'duration': self.npd['duration'],
        }

    def pose(self):
        return self.pose_data

    def clip(self, name):
        m = self.mapping['animations'][name]
        out = {}
        for tok, c in m['channels'].items():
            if not c['editable'] or tok.split('/')[0] in self.locked_bones:
                continue
            ls, f, default = getkeys(self.doc, name, tok)
            if ls:
                out[tok] = {
                    'storage': c['storage'],
                    'whole': c['storage'] == 'constant'
                    or any(k.get('curve') is not None for k in ls),
                    'times': [k.get('time', 0) for k in ls],
                    'values': [k.get(f, default) for k in ls],
                }
        return {
            'duration': m['duration'],
            'tracks': self.doc['animations'][name].get('bones', {}),
            'channels': out,
        }

    def validate(self, d):
        if isinstance(d, dict) and 'masked' not in d:
            d = {'masked': {}, **d}
        require(
            type(d) == dict and d.keys() == set(KEYS) | {'project'} and d['project'] == self.fp,
            'Wrong project fingerprint',
        )
        require(all(type(d[k]) == dict for k in KEYS), 'Invalid draft')
        require(
            all(i in self.by_part and b is True for i, b in d['hidden'].items()),
            'Unknown hidden part',
        )
        require(len(d['props']) <= 48, 'At most 48 accessories')
        require(not any(self.by_part[n]['lock'] for n in d['hidden']), '原始非平面部件只读')
        require(
            not self.locked_tex.intersection(d['textures']),
            '共享锁定部件的原始图集只读；请用部件专属 PNG 替换',
        )
        require(len(d['skins']) <= 64, '单次最多替换 64 片')
        for n, ed in d['skins'].items():
            p = self.by_part[n]
            validate_skin(p, ed)
            require(
                n not in d['hidden']
                and not any(str(i) in d['vertices'].get(p['mesh'], {}) for i in p['ids']),
                '同一片不能同时移除、逐点修改和继承替换',
            )
        for mid, ed in d['vertices'].items():
            require(not any(int(i) in self.locked_verts[mid] for i in ed), '此顶点归属非平面部件')
        for channels in d['keys'].values():
            require(
                not any(k.split('/')[0] in self.locked_bones for k in channels),
                '该骨骼驱动锁定部件',
            )
        require(
            all(k in self.mask_groups and v is True for k, v in d['masked'].items()),
            '未知的锁定部件贴图',
        )
        validate_marks(self, d)
        for k, p in d['props'].items():
            valid_prop(k, p, self.bone_names)
        for ci, ed in d['cameraKeys'].items():
            row = self.sc[ci]
            require(row['editable'] and isinstance(ed, dict), 'Not an editable camera curve')
            for n, v in ed.items():
                require(
                    n.isdecimal()
                    and str(int(n)) == n
                    and int(n) < len(row['keys'])
                    and row['keys'][int(n)]['key']
                    and num(v)
                    and (row['prop'] != 'fieldOfView' or 1 <= v <= 179),
                    'Invalid linked camera key',
                )
        for i, b in d['textures'].items():
            require(i in self.textures and isinstance(b, str), 'Unknown texture')
            raw = base64.b64decode(b, validate=True)
            with Image.open(io.BytesIO(raw)) as im:
                require(im.format == 'PNG' and im.size == self.textures[i][1:], 'PNG size mismatch')
                im.verify()
        for i, ed in d['vertices'].items():
            v = self.mesh[i]['positions']
            require(type(ed) == dict, 'Invalid mesh edit')
            for n, xyz in ed.items():
                require(
                    n.isdigit()
                    and str(int(n)) == n
                    and 0 <= int(n) < len(v)
                    and type(xyz) == list
                    and len(xyz) == 3
                    and all(num(q) for q in xyz),
                    'Invalid vertex',
                )
        for clip, channels in d['keys'].items():
            for tok, ed in channels.items():
                ch = self.mapping['animations'][clip]['channels'][tok]
                ls, f, default = getkeys(self.doc, clip, tok)
                require(ch['editable'] and len(ls) > 0, 'Channel is locked')
                require(
                    all(
                        n.isdigit() and str(int(n)) == n and 0 <= int(n) < len(ls) and num(v)
                        for n, v in ed.items()
                    ),
                    'Invalid bone key',
                )
                if ch['storage'] == 'constant' or any(k.get('curve') is not None for k in ls):
                    dx = [
                        ed.get(str(i), k.get(f, default)) - k.get(f, default)
                        for i, k in enumerate(ls)
                    ]
                    require(max(dx) - min(dx) < 1e-4, 'This channel requires a constant offset')
        for i, fields in d['events'].items():
            orig = self.npd['events'][i]['fields']
            require(fields.keys() <= orig.keys(), 'Unknown event field')
            for k, v in fields.items():
                require(
                    (isinstance(orig[k], str) and isinstance(v, str) and len(v) < 256)
                    or (not isinstance(orig[k], str) and num(v)),
                    'Bad event value',
                )
            f = orig | fields
            require(0 <= f['firetime'] <= self.npd['duration'], 'Event outside sequence')
            if 'nearClipPlane' in f:
                require(0 < f['nearClipPlane'] < f['farClipPlane'], 'Invalid camera clipping')
        for i, v in d['cameras'].items():
            require(
                i in self.npd['cameraPositions']
                and isinstance(v, list)
                and len(v) == 3
                and all(num(q) for q in v),
                'Bad camera position',
            )

    def save(self, d):
        self.validate(d)
        p = self.output / 'draft.json'
        tmp = self.output / (uuid.uuid4().hex + '.tmp')
        tmp.write_bytes(jb(d))
        os.replace(tmp, p)
        return str(p)

    def build(self, d):
        d = {'masked': {}, **d}
        self.validate(d)
        require(any(d[k] for k in KEYS), 'No edits to export')
        dest = self.output / (
            'build-' + datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6]
        )
        work = dest / 'inputs'
        work.mkdir(parents=True)
        result = {}
        tex = d['textures']
        actorImages = any(i[0] == 'm' for i in tex)
        npImages = any(i[0] == 'n' for i in tex)

        def imgs(prefix, folder):
            folder.mkdir()
            for i, (p, _, __) in self.textures.items():
                if i.startswith(prefix):
                    if i in tex:
                        (folder / p.name).write_bytes(base64.b64decode(tex[i]))
                    else:
                        shutil.copyfile(p, folder / p.name)

        if actorImages or any(
            d[k] for k in ('keys', 'vertices', 'props', 'hidden', 'skins', 'marks', 'masked')
        ):
            final = dest / 'Servants' / self.id
            final.parent.mkdir()
            output_actor = final
            export_actor = work / 'before-mask.bundle' if d['masked'] else final
            final = export_actor
            result_actor = work / 'before-marks.bundle' if d['marks'] else final
            final = result_actor
            final = work / 'before-inherit.bundle' if d['skins'] else final
            src = self.actor.path
            if actorImages or d['keys'] or d['props']:
                doc = copy.deepcopy(self.doc)
                for clip, channels in d['keys'].items():
                    for tok, changes in channels.items():
                        keys, f, _ = getkeys(doc, clip, tok)
                        for n, v in changes.items():
                            keys[int(n)][f] = v
                f = work / 'actor.json'
                im = work / 'actor-images'
                imgs('m', im)
                registry = install_props(doc, d['props'], im)
                f.write_bytes(jb(doc))
                o = work / 'actor-stage.bundle' if d['vertices'] or d['hidden'] else final
                writeback(self.model, f, o, im, extra_props=registry)
                src = o
            for pos, (mid, changes) in enumerate(d['vertices'].items()):
                mesh = self.mesh[mid]
                fp = work / f'{mid}.obj'
                with fp.open('w', encoding='ascii') as st:
                    for n, v in enumerate(mesh['positions']):
                        st.write(
                            'v ' + ' '.join(format(u, '.9g') for u in changes.get(str(n), v)) + '\n'
                        )
                    for a, b, c in mesh['triangles']:
                        st.write(f'f {a+1} {b+1} {c+1}\n')
                o = (
                    final
                    if not d['hidden'] and pos + 1 == len(d['vertices'])
                    else work / f'mesh-{pos}.bundle'
                )
                obj_build(src, 'actor', mid, fp, o)
                src = o
            if d['hidden']:
                (dest / 'removed-parts.validation.json').write_bytes(
                    jb(remove_parts(src, final, [self.by_part[k] for k in d['hidden']]))
                )
            if d['skins']:
                (dest / 'inherited-skins.validation.json').write_bytes(
                    jb(
                        inherit_build(
                            self, final if final.is_file() else src, result_actor, d['skins']
                        )
                    )
                )
            if d['marks']:
                (dest / 'surface-marks.validation.json').write_bytes(
                    jb(
                        build_marks(
                            self,
                            result_actor if result_actor.is_file() else src,
                            export_actor,
                            d['marks'],
                        )
                    )
                )
            if d['masked']:
                (dest / 'hidden-textures.validation.json').write_bytes(
                    jb(
                        build_masks(
                            self,
                            export_actor if export_actor.is_file() else src,
                            output_actor,
                            d['masked'],
                        )
                    )
                )
            result['actor'] = str(output_actor)
        if npImages or d['events'] or d['cameras'] or d['cameraKeys']:
            npdoc = copy.deepcopy(self.npd)
            for i, fields in d['events'].items():
                npdoc['events'][i]['fields'].update(fields)
            for i, v in d['cameras'].items():
                npdoc['cameraPositions'][i]['xyz'] = v
            f = work / 'sequence.json'
            f.write_bytes(jb(npdoc))
            if self.npd.get('format') == 'camera-only/1':
                from contract import camera_slots, edit_camera_positions
                from battle_assets import emit

                c = Bundle(self.np / 'source/camera.bundle', 'camera')
                changed = edit_camera_positions(c, camera_slots(c), npdoc['cameraPositions'])
                raw, validation = c.encode()
                result['np'] = emit(
                    dest / 'np',
                    {'Servants/Camera/' + c.id: raw},
                    {
                        'changes': changed,
                        'validation': validation,
                        'runtimePlaybackVerified': False,
                    },
                )
            else:
                im = work / 'np-images'
                imgs('n', im)
                result['np'] = np_build(self.np, dest / 'np', f, im, camera_keys=d['cameraKeys'])
        result = {'output': str(dest), 'files': result, 'runtimePlaybackVerified': False}
        (dest / 'complete.json').write_bytes(jb(result))
        return result


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, data, typ='application/json; charset=utf-8', status=200, etag=None):
        data = data if isinstance(data, bytes) else jb(data)
        self.send_response(status)
        if etag:
            self.send_header('ETag', etag)
        self.send_header('Content-Type', typ)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header(
            'Content-Security-Policy',
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; media-src blob:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def route(self):
        host = f'127.0.0.1:{self.server.server_port}'
        p = urlsplit(self.path)
        prefix = '/' + self.server.token + '/'
        require(self.headers.get('Host') == host and p.path.startswith(prefix), 'Unknown session')
        self.server.active = time.monotonic()
        return p.path[len(prefix) :], parse_qs(p.query).get('id', [''])[0]

    def do_GET(self):
        try:
            route, i = self.route()
            app = self.server.app
            if route in ('', 'app.js', 'render.js', 'part_author.js', 'library.js', 'style.css'):
                p = ASSETS / (route or 'index.html')
                return self.reply(
                    p.read_bytes(), mimetypes.guess_type(str(p))[0] + '; charset=utf-8'
                )
            if route == 'ping':
                return self.reply({'ok': True})
            if route == 'library-settings':
                return self.reply(
                    self.server.library.settings()
                    | {'currentRegion': self.server.region, 'currentModel': app.id}
                )
            if route == 'library-catalog':
                return self.reply(self.server.library.catalog(i))
            if route == 'info':
                return self.reply(
                    app.info()
                    | {
                        'toolboxLibrary': True,
                        'toolboxRegion': self.server.region,
                        'sourceSHA256': app.man['sourceSha256'],
                    }
                )
            if route == 'draft':
                raw = jb(app.draft())
                return self.reply(raw, etag=chr(34) + sha(raw) + chr(34))
            if route == 'mesh':
                return self.reply(app.mesh[i])
            if route == 'clip':
                return self.reply(app.clip(i))
            if route == 'cutin':
                return self.reply(app.cutin)
            if route == 'pose':
                return self.reply(app.pose())
            if route == 'image':
                return self.reply(app.textures[i][0].read_bytes(), 'image/png')
            self.reply({'error': 'Not found'}, status=404)
        except (ValueError, KeyError, OSError) as e:
            self.reply({'error': str(e)}, status=400)

    def do_POST(self):
        try:
            route, _ = self.route()
            require(
                route
                in ('validate', 'save', 'build', 'library-settings', 'library-open', 'library-deps')
                and self.headers.get('Origin') == f'http://127.0.0.1:{self.server.server_port}'
                and self.headers.get_content_type() == 'application/json',
                'Invalid editing request',
            )
            n = int(self.headers.get('Content-Length') or 0)
            require(0 < n < 100 * 1024 * 1024, 'Payload too large')
            d = json.loads(self.rfile.read(n))
            app = self.server.app
            if route == 'validate':
                app.validate(d)
                return self.reply({'ok': True})
            if route == 'library-settings':
                return self.reply(self.server.library.configure(d['home']))
            if route == 'library-deps':
                return self.reply(self.server.library.dependencies(d['region'], d['id'], d['home']))
            if route == 'library-open':
                return self.reply(
                    self.server.library.open(
                        d['region'],
                        d['id'],
                        d['home'],
                        app,
                        f'http://127.0.0.1:{self.server.server_port}/{self.server.token}/',
                        d.get('dependencies'),
                    )
                )
            if not app.busy.acquire(False):
                return self.reply({'error': 'Another save or build is running'}, status=409)
            tag = None
            try:
                if route == 'save':
                    current = app.draft()
                    expect = chr(34) + sha(jb(current)) + chr(34)
                    provided = self.headers.get('If-Match')
                    needs_tag = any(v.get('effect') == 'opacity' for v in current['marks'].values())
                    if (provided or needs_tag) and provided != expect:
                        return self.reply(
                            {'error': '草稿已有新版，当前页未覆盖它。请另开编辑器查看最新版。'},
                            status=409,
                        )
                    r = {'path': app.save(d)}
                    tag = chr(34) + sha(jb(app.draft())) + chr(34)
                else:
                    r = app.build(d)
            finally:
                app.busy.release()
            self.reply(r, etag=tag)
        except Exception as e:
            self.reply({'error': str(e)}, status=400)


def serve(
    model,
    np,
    output,
    open_browser=False,
    info_file=None,
    resume=False,
    library_base=None,
    region=None,
    seed=None,
):
    app = Studio(model, np, output)
    record = app.output / 'editor-session.txt'
    if seed and not (app.output / 'draft.json').exists():
        old = read_json(Path(seed))
        new = app.empty()
        for k in ('vertices', 'keys', 'hidden', 'props', 'skins', 'marks', 'masked'):
            new[k] = old.get(k, {})
        new['textures'] = {k: v for k, v in old.get('textures', {}).items() if k.startswith('m')}
        app.validate(new)
        if any(new[k] for k in KEYS):
            try:
                with (app.output / 'draft.json').open('xb') as target:
                    target.write(jb(new))
            except FileExistsError:
                pass
    if open_browser and record.is_file():
        old = record.read_text('utf8').strip()
        if re.fullmatch(r'http://127\.0\.0\.1:\d{1,5}/[A-Za-z0-9_-]{24}/', old):
            try:
                with urllib.request.urlopen(old + 'info', timeout=1) as r:
                    meta = json.load(r)
                    match = meta.get('project') == app.fp and meta.get('partAuthoring')
                if match:
                    webbrowser.open(old + '#parts')
                    return
            except (OSError, ValueError):
                pass
    port = 0
    token = secrets.token_urlsafe(18)
    if resume:
        old = record.read_text('utf8').strip()
        match = re.fullmatch(r'http://127\.0\.0\.1:(\d{1,5})/([A-Za-z0-9_-]{24})/', old)
        require(match is not None, 'Unknown local session')
        port = int(match[1])
        token = match[2]
    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.app = app
    server.token = token
    server.library = Library(library_base or output)
    server.region = region
    url = f'http://127.0.0.1:{server.server_port}/{server.token}/'
    record.write_text(url, 'utf8')
    server.active = time.monotonic()

    def expire():
        while True:
            time.sleep(300)
            if time.monotonic() - server.active > 4 * 3600 and not app.busy.locked():
                server.shutdown()
                return

    threading.Thread(target=expire, daemon=True).start()
    if info_file:
        Path(info_file).write_text(url, 'utf8')
    if sys.stdout:
        print(url, flush=True)
    if open_browser:
        webbrowser.open(url + '#parts')
    server.serve_forever()


if __name__ == '__main__':
    a = argparse.ArgumentParser()
    a.add_argument('--model', type=Path, default=EX / 'model-205420')
    a.add_argument('--np', type=Path, default=EX / 'np-205420')
    a.add_argument('--model-only', action='store_true')
    a.add_argument('--output', type=Path, default=ROOT / '改模输出/可视化编辑')
    a.add_argument('--open', action='store_true')
    a.add_argument('--info-file')
    a.add_argument('--resume-session', action='store_true')
    a.add_argument('--library-base', type=Path)
    a.add_argument('--seed-actor-draft', type=Path)
    a.add_argument('--region', choices=('Japan', 'Bilibili'))
    x = a.parse_args()
    serve(
        x.model,
        None if x.model_only else x.np,
        x.output,
        x.open,
        x.info_file,
        x.resume_session,
        x.library_base,
        x.region,
        x.seed_actor_draft,
    )
