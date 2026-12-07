"""FGO offline visual editing service. All writes stay in a separate project-specific output tree."""

from __future__ import annotations
import time, urllib.request, re, argparse, base64, bisect, copy, hashlib, io, json, math, os, secrets, shutil, sys, threading, uuid, webbrowser
from datetime import datetime
from functools import cached_property
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from contract import (
    ROOT,
    SAMPLES,
    Bundle,
    art_animations,
    camera_slots,
    check_event_edit,
    clip_states,
    edit_camera_positions,
    require,
    read_json,
    sha,
    state_names,
)
from geometry import mesh_geometry, obj_build
from battle_assets import emit, np_build
from analysis.spine_bridge.animation import timeline_channel
from analysis.spine_bridge.common import timeline_value
from analysis.spine_bridge.writeback import verify_project, writeback
from PIL import Image
from UnityPy.helpers.MeshHelper import MeshHandler
from studio_toolbox import Library
from studio_planar import protect, usage, validate_skin, inherit_build
from studio_masks import groups as mask_groups, build_masks
from studio_marks import validate_marks, build_marks
from studio_recolor import slots as recolor_slots, validate_recolors, build_recolors
from studio_preflight import DraftChecks
from studio_observation import packet as observation_packet
from studio_proposals import preview as preview_proposal
from studio_layers import (
    rig,
    remove_parts,
    valid_prop,
    install_props,
    sequence_curves,
    bake_cutin,
)

HERE = Path(__file__).resolve().parent
ASSETS = HERE / 'studio-v4'
# The editor page's files by route, with fixed content types. mimetypes would read them from
# the Windows registry, where .js can be text/plain; browsers refuse to run that as a module.
JS = 'text/javascript; charset=utf-8'
STATIC = {
    '': ('index.html', 'text/html; charset=utf-8'),
    'app.js': ('app.js', JS),
    'render.js': ('render.js', JS),
    'edit_transaction.js': ('edit_transaction.js', JS),
    'model_agent.js': ('model_agent.js', JS),
    'agent-guide': ('../model_agent_guide.txt', 'text/plain; charset=utf-8'),
    'key_batch.js': ('key_batch.js', JS),
    'key_transfer.js': ('key_transfer.js', JS),
    'part_author.js': ('part_author.js', JS),
    'library.js': ('library.js', JS),
    'style.css': ('style.css', 'text/css; charset=utf-8'),
    'workbench.js': ('workbench.js', JS),
    'workbench.css': ('workbench.css', 'text/css; charset=utf-8'),
}
EX = SAMPLES  # launch_visual.pyw and QA scripts import it under this name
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
# Draft sections that change the actor bundle (textures do too when their key starts with 'm').
ACTOR_KEYS = ('keys', 'vertices', 'props', 'hidden', 'skins', 'marks', 'masked', 'recolors')


def jb(d):
    return json.dumps(d, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf8')


def etag(data):
    return '"' + sha(data) + '"'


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


def moves_as_whole(storage, keys):
    """True if a channel's keys can only be shifted together (constant or curved channels)."""
    return storage == 'constant' or any(k.get('curve') is not None for k in keys)


def key_list(ed, keys, rate):
    """Check a draft's full key list [[time, value], ...] for the channel with the original
    keys keys, and return it as (time, value) pairs. Each time snaps to the original key
    time it matches, or else to the whole frame (a multiple of 1/rate s) it is on. The first
    and last times must not change, so the channel still spans the clip."""
    require(
        type(ed) == list
        and len(ed) >= 2
        and all(type(k) == list and len(k) == 2 and all(num(x) for x in k) for k in ed),
        'Invalid bone key',
    )
    old = [k.get('time', 0) for k in keys]
    out = []
    for t, v in ed:
        i = bisect.bisect_left(old, t - 1e-6)
        if i < len(old) and abs(old[i] - t) <= 1e-6:
            t = old[i]
        else:
            frame = round(t * rate)
            require(abs(t * rate - frame) < 1e-4, '新加的关键帧必须在整帧上')
            t = frame / rate
        out.append((t, v))
    require(out[0][0] == old[0] and out[-1][0] == old[-1], '首尾关键帧的时间不能改')
    require(all(a[0] < b[0] for a, b in zip(out, out[1:])), '关键帧的时间必须递增')
    return out


def replace_keys(doc, clip, lists):
    """Put key lists (token -> pairs from key_list) into clip of a Spine document. A combined
    x/y timeline keeps the key times of both fields: a field without a list keeps its own
    linear curve, sampled at the times the other field adds."""
    bones = doc['animations'][clip]['bones']
    lines = {}
    for tok, pairs in lists.items():
        bone, kind, f = tok.split('/')
        name = kind + f if f in ('x', 'y') and kind + f in bones[bone] else kind
        lines.setdefault((bone, kind, name), {})[f if name == kind else 'value'] = pairs
    for (bone, kind, name), new in lines.items():
        old = bones[bone][name]
        default = 1 if kind == 'scale' else 0
        fields = ('x', 'y') if name in ('translate', 'scale') else ('value',)
        curves = {g: [{'time': t, g: v} for t, v in new[g]] if g in new else old for g in fields}
        times = sorted({k.get('time', 0) for c in curves.values() for k in c})
        bones[bone][name] = [
            {'time': t, **{g: timeline_value(curves[g], t, g, default) for g in fields}}
            for t in times
        ]


def mesh_view(o, attachments):
    """Positions, 0-based triangles, UVs and the only texture (if just one) of an actor Mesh."""
    verts, faces = mesh_geometry(o)
    d = o.read()
    h = MeshHandler(d)
    h.process()
    mid = str(o.path_id)
    ats = [v for v in attachments.values() if v.get('meshID') == mid]
    texids = list(dict.fromkeys('m' + str(v['textureID']) for v in ats if v.get('textureID')))
    return {
        'name': d.m_Name,
        'positions': verts,
        'triangles': [[i - 1 for i in f] for f in faces],
        'uv': [[x, 1 - y] for x, y in h.m_UV0] if h.m_UV0 else [],
        'texture': texids[0] if len(texids) == 1 else None,
    }


class Studio:
    """A model project, and optionally its NP project, opened for editing. Drafts and builds
    go to <output>/<first 16 hex digits of the input fingerprint>/studio-v4-surface."""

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
        self.textures = self._texture_files()
        self.mesh = {
            str(o.path_id): mesh_view(o, self.mapping['attachments']) for o in self.actor.of('Mesh')
        }
        if self.np:
            supplied = read_json(self.np / 'sources.json').get('actor')
            require(
                not supplied or supplied == self.man['sourceSha256'],
                '宝具工程关联的角色包与模型工程不一致，请改选匹配工程或仅打开模型。',
            )
        self.fp = self._fingerprint()
        self._open_output(Path(output).resolve() / self.fp[:16])
        self.busy = threading.Lock()
        self.pose_data = rig(self.doc, self.mapping, 'm')
        self.by_part = {p['name']: p for p in self.pose_data['parts']}
        self.bone_names = set(self.pose_data['groups'])
        self.sc = {}
        self.cutin = None
        self.camera_usage = {}
        self.actor_actions = set()
        protect(self)
        self.mask_groups = mask_groups(self)
        self.recolor_slots = recolor_slots(self)
        if self.np:
            self._read_np_sources()
        self.clip_loops, self.clip_rates, self.clip_frames = {}, {}, {}
        for k, v in self.mapping['animations'].items():
            tree = self.actor.obj[int(v['pathID'])].read_typetree()
            self.clip_loops[k] = bool(tree['m_MuscleClip']['m_LoopTime'])
            self.clip_rates[k] = tree['m_SampleRate']
            dense = tree['m_MuscleClip'].get('m_Clip', {}).get('data', {}).get('m_DenseClip', {})
            self.clip_frames[k] = dense.get('m_FrameCount', 0)
        self.initial = self._starting_draft()

    def _texture_files(self):
        """(PNG path, width, height) by key: 'm<id>' for model images, 'n<id>' for NP art."""
        out = {}
        for i, t in self.mapping['textures'].items():
            out['m' + i] = (
                self.model / 'editable/images' / (safe_name(t['image']) + '.png'),
                t['width'],
                t['height'],
            )
        for i, t in self.npd['artTextures'].items():
            out['n' + i] = (self.np / 'images' / safe_name(t['png']), *t['size'])
        return out

    def _fingerprint(self):
        """SHA-256 over the hashes of every input file. Drafts carry it as their 'project'."""
        files = [
            self.model / 'mapping.json',
            self.model / 'editable/character.json',
            self.model / 'source-manifest.json',
        ]
        if self.np:
            files += [self.np / 'edit.json', self.np / 'sources.json']
        sig = hashlib.sha256()
        for p in files + [t[0] for t in self.textures.values()]:
            sig.update(bytes.fromhex(sha(p.read_bytes())))
        return sig.hexdigest()

    def _open_output(self, base):
        require(
            not any(base.is_relative_to(p) for p in [self.model] + ([self.np] if self.np else [])),
            'Output must be separate from input projects',
        )
        # The newest draft left by an older editor version; see _starting_draft().
        v4, v3 = base / 'studio-v4/draft.json', base / 'studio-v3/draft.json'
        self.legacy = v4 if v4.is_file() else v3 if v3.exists() else base / 'draft.json'
        self.migration = ''
        self.output = base / 'studio-v4-surface'
        self.output.mkdir(parents=True, exist_ok=True)

    def _read_np_sources(self):
        """Linked camera curves, camera state usage and the cut-in preview, from the NP sources."""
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
        # The NP build checks a new Actor animationName against the states of the NP project's
        # own copy of the actor. __init__ checked that copy is this actor.
        if 'actor' in digests:
            self.actor_actions = state_names(clip_states(self.actor))
        if 'camera' in digests:
            c = Bundle(self.np / 'source/camera.bundle', 'camera')
            require(sha(c.raw) == digests['camera'], 'Camera hash mismatch')
            self.camera_usage = usage(c, self._camera_motion(digests))
        # Keep the next line verbatim: portable-release/build_portable.py replaces it by exact text.
        cut=EX/'np-cutin-205420-preview'  # fmt: skip
        manifest = cut / 'source-manifest.json'
        if manifest.is_file() and read_json(manifest)['sourceSha256'] == art_hash:
            self.cutin = self._cutin(cut)

    def _camera_motion(self, digests):
        """The motion bundle whose FSM sends the camera its events: the NP project's own, or
        the known group-668 motion for the one camera bundle it belongs to."""
        if 'motion' in digests:
            motion = Bundle(self.np / 'source/motion.bundle', 'motion')
            require(sha(motion.raw) == digests['motion'], 'Motion source hash mismatch')
            return motion
        mp = EX / 'group668/decrypted/Servants-Motion-668.bundle'
        if (
            digests['camera'].lower()
            == 'e91602cdf1cf04965dc7b0afbffec50b93a6bb5e0c709a8005f1342b4b342cdd'
            and mp.is_file()
            and sha(mp.read_bytes())
            == 'bf3aff804554f8ce56e4e113aa3c1e2bafc7151ac0e506887b4b20f2a4014b06'
        ):
            return Bundle(mp, 'motion')
        return None

    def _cutin(self, cut):
        """Pose, clips and baked placement of the cut-in project shown inside the NP preview."""
        _, _, m, doc = verify_project(cut)
        target = '/AllEffects/' + m['sourceRoot']['path']
        played = {
            e['fields']['AnimationName']
            for e in self.npd['events'].values()
            if e['target'] == target and e['fields'].get('AnimationName') in m['animations']
        }
        return {
            'target': target,
            'pose': rig(doc, m, 'n'),
            'clips': {k: v.get('bones', {}) for k, v in doc['animations'].items()},
            'spatial': bake_cutin(cut, m, played),
        }

    def _starting_draft(self):
        """The draft shown until this version saves its own: an older version's draft if it
        still passes validation, else an empty one, with the reason kept in self.migration."""
        if self.legacy.is_file() and not (self.output / 'draft.json').is_file():
            try:
                legacy = self.empty() | read_json(self.legacy)
                self.validate(legacy)
                return legacy
            except (ValueError, KeyError, TypeError) as e:
                self.migration = (
                    '旧草稿不符合新锁定规则，本次从原版打开。旧文件未改动：'
                    + str(self.legacy)
                    + ' · '
                    + str(e)
                )
        return self.empty()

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
            'clipFrames': self.clip_frames,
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
                    'whole': moves_as_whole(c['storage'], ls),
                    'times': [k.get('time', 0) for k in ls],
                    'values': [k.get(f, default) for k in ls],
                }
        return {
            'duration': m['duration'],
            'sampleRate': self.clip_rates[name],
            'tracks': self.doc['animations'][name].get('bones', {}),
            'channels': out,
        }

    def validate(self, d, check=None):
        """Raise on the first problem, or report issues without ever saving or building."""
        check = check or DraftChecks()
        if isinstance(d, dict) and 'masked' not in d:
            d = {'masked': {}, **d}
        with check.at('draft.project'):
            require(
                type(d) == dict
                and d.keys() - {'recolors'} == set(KEYS) | {'project'}
                and d['project'] == self.fp,
                'Wrong project fingerprint',
            )
        with check.at('draft.structure'):
            if check.issues:
                return
            require(all(type(d[k]) == dict for k in KEYS), 'Invalid draft')
        if check.issues:
            return
        self._check_parts(d, check)
        validate_recolors(self, d, check)
        validate_marks(self, d, check)
        for k, p in d['props'].items():
            with check.at('prop.invalid', 'parts', k):
                valid_prop(k, p, self.bone_names)
        self._check_camera_keys(d['cameraKeys'], check)
        self._check_textures(d['textures'], check)
        self._check_vertices(d['vertices'], check)
        self._check_keys(d['keys'], check)
        self._check_events(d['events'], check)
        self._check_cameras(d['cameras'], check)

    def preflight(self, d):
        check = DraftChecks(collect=True)
        self.validate(d, check)
        if not check.issues:
            with check.at('draft.empty'):
                require(any(d.get(k) for k in (*KEYS, 'recolors')), 'No edits to export')
        return check.report()

    def _check_parts(self, d, check):
        """Item limits, and the locks that keep non-planar parts and their atlases read-only."""
        for i, b in d['hidden'].items():
            with check.at('part.hidden', 'parts', i):
                require(i in self.by_part and b is True, 'Unknown hidden part')
        with check.at('prop.limit'):
            require(len(d['props']) <= 48, 'At most 48 accessories')
        for i in d['hidden']:
            with check.at('part.locked', 'parts', i):
                require(i not in self.by_part or not self.by_part[i]['lock'], '原始非平面部件只读')
        for i in sorted(self.locked_tex.intersection(d['textures'])):
            with check.at('texture.locked', 'tex', i):
                require(False, '共享锁定部件的原始图集只读；请用部件专属 PNG 替换')
        with check.at('skin.limit'):
            require(len(d['skins']) <= 64, '单次最多替换 64 片')
        for n, ed in d['skins'].items():
            with check.at('skin.invalid', 'parts', n):
                p = self.by_part[n]
                validate_skin(p, ed)
                require(
                    n not in d['hidden']
                    and not any(str(i) in d['vertices'].get(p['mesh'], {}) for i in p['ids']),
                    '同一片不能同时移除、逐点修改和继承替换',
                )
        for mid, ed in d['vertices'].items():
            with check.at('mesh.invalid', 'mesh', mid):
                for i in ed:
                    with check.at('mesh.invalid', 'mesh', mid, vertex=i):
                        is_locked = int(i) in self.locked_verts[mid]
                        with check.at('mesh.locked', 'mesh', mid, vertex=i):
                            require(not is_locked, '此顶点归属非平面部件')
        for clip, channels in d['keys'].items():
            with check.at('bone.invalid', clip=clip):
                for k in channels:
                    with check.at('bone.locked', 'bone', k, clip=clip):
                        require(k.split('/')[0] not in self.locked_bones, '该骨骼驱动锁定部件')
        for k, v in d['masked'].items():
            with check.at('part.mask', 'parts', k, mask=True):
                require(k in self.mask_groups and v is True, '未知的锁定部件贴图')

    def _check_camera_keys(self, camera_keys, check):
        for ci, ed in camera_keys.items():
            with check.at('shot.invalid', 'shot', ci):
                row = self.sc[ci]
                require(row['editable'] and isinstance(ed, dict), 'Not an editable camera curve')
                for n, v in ed.items():
                    with check.at('shot.invalid', 'shot', ci, key=n):
                        require(
                            n.isdecimal()
                            and str(int(n)) == n
                            and int(n) < len(row['keys'])
                            and row['keys'][int(n)]['key']
                            and num(v)
                            and (row['prop'] != 'fieldOfView' or 1 <= v <= 179),
                            'Invalid linked camera key',
                        )

    def _check_textures(self, textures, check):
        for i, b in textures.items():
            with check.at('texture.invalid', 'tex', i):
                require(i in self.textures and isinstance(b, str), 'Unknown texture')
                raw = base64.b64decode(b, validate=True)
                with Image.open(io.BytesIO(raw)) as im:
                    require(im.format == 'PNG' and im.size == self.textures[i][1:], 'PNG size mismatch')
                    im.verify()

    def _check_vertices(self, vertices, check):
        for i, ed in vertices.items():
            with check.at('mesh.invalid', 'mesh', i):
                v = self.mesh[i]['positions']
                require(type(ed) == dict, 'Invalid mesh edit')
                for n, xyz in ed.items():
                    with check.at('mesh.invalid', 'mesh', i, vertex=n):
                        require(
                            n.isdigit()
                            and str(int(n)) == n
                            and 0 <= int(n) < len(v)
                            and type(xyz) == list
                            and len(xyz) == 3
                            and all(num(q) for q in xyz),
                            'Invalid vertex',
                        )

    def _check_keys(self, keys, check):
        """Each channel edit is either {key number: value} on the original keys or a full key
        list (key_list), which only linear streamed and dense channels accept."""
        for clip, channels in keys.items():
            with check.at('bone.invalid', clip=clip):
                for tok, ed in channels.items():
                    with check.at('bone.invalid', 'bone', tok, clip=clip):
                        ch = self.mapping['animations'][clip]['channels'][tok]
                        ls, f, default = getkeys(self.doc, clip, tok)
                        require(ch['editable'] and len(ls) > 0, 'Channel is locked')
                        if type(ed) == list:
                            require(
                                not moves_as_whole(ch['storage'], ls),
                                'This channel requires a constant offset',
                            )
                            key_list(ed, ls, self.clip_rates[clip])
                            continue
                        require(type(ed) == dict, 'Invalid bone key')
                        before = check.problem_count
                        for n, v in ed.items():
                            with check.at('bone.invalid', 'bone', tok, clip=clip, key=n):
                                require(
                                    n.isdigit() and str(int(n)) == n and 0 <= int(n) < len(ls) and num(v),
                                    'Invalid bone key',
                                )
                        if check.problem_count != before:
                            continue
                        if moves_as_whole(ch['storage'], ls):
                            dx = [
                                ed.get(str(i), k.get(f, default)) - k.get(f, default)
                                for i, k in enumerate(ls)
                            ]
                            require(max(dx) - min(dx) < 1e-4, 'This channel requires a constant offset')

    def _check_events(self, events, check):
        for i, fields in events.items():
            with check.at('event.invalid', 'np', i):
                event = self.npd['events'][i]
                orig = event['fields']
                require(fields.keys() <= orig.keys(), 'Unknown event field')
                before = check.problem_count
                for k, v in fields.items():
                    with check.at('event.invalid', 'np', i, field=k):
                        require(
                            (isinstance(orig[k], str) and isinstance(v, str) and len(v) < 256)
                            or (not isinstance(orig[k], str) and num(v)),
                            'Bad event value',
                        )
                if check.problem_count != before:
                    continue
                f = orig | fields
                require(0 <= f['firetime'] <= self.npd['duration'], 'Event outside sequence')
                if 'nearClipPlane' in f:
                    require(0 < f['nearClipPlane'] < f['farClipPlane'], 'Invalid camera clipping')
                # The NP build's own rules, so that a draft that saves also exports.
                check_event_edit(
                    event, f, self.npd['duration'], self.actor_actions, lambda: self.art_actions
                )

    @cached_property
    def art_actions(self):
        """The names the NP build accepts for a new AnimationName. Read on first use: it needs
        the art bundle, which opening the editor does not otherwise load."""
        art = Bundle(self.np / 'source/art.bundle', 'art')
        return art_animations(clip_states(art), art)

    def _check_cameras(self, cameras, check):
        for i, v in cameras.items():
            with check.at('camera.invalid', 'cam', i):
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
        require(any(d.get(k) for k in (*KEYS, 'recolors')), 'No edits to export')
        dest = self.output / (
            'build-' + datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6]
        )
        work = dest / 'inputs'
        work.mkdir(parents=True)
        files = {}
        tex = d['textures']
        if any(i[0] == 'm' for i in tex) or any(d.get(k) for k in ACTOR_KEYS):
            files['actor'] = str(self._build_actor(d, dest, work))
        if any(i[0] == 'n' for i in tex) or d['events'] or d['cameras'] or d['cameraKeys']:
            files['np'] = self._build_np(d, dest, work)
        result = {'output': str(dest), 'files': files, 'runtimePlaybackVerified': False}
        (dest / 'complete.json').write_bytes(jb(result))
        return result

    def _copy_images(self, prefix, folder, replaced):
        """Put every image whose key starts with prefix into folder, as the draft's PNG where
        the draft replaces it and as the original file otherwise."""
        folder.mkdir()
        for i, (p, _, __) in self.textures.items():
            if i.startswith(prefix):
                if i in replaced:
                    (folder / p.name).write_bytes(base64.b64decode(replaced[i]))
                else:
                    shutil.copyfile(p, folder / p.name)
        return folder

    def _build_actor(self, d, dest, work):
        """Write the edited actor bundle to dest/Servants/<id> and return that path.

        The stages run in a fixed order and each reads the bundle the previous one wrote.
        The last stage that runs writes the final file; an earlier one writes into work,
        under the name of the stage that reads it next."""
        final = dest / 'Servants' / self.id
        final.parent.mkdir()
        before_mask = work / 'before-mask.bundle' if d['masked'] else final
        recolors = d.get('recolors', {})
        before_colors = work / 'before-recolors.bundle' if recolors else before_mask
        before_marks = work / 'before-marks.bundle' if d['marks'] else before_colors
        before_skins = work / 'before-inherit.bundle' if d['skins'] else before_marks
        src = self._rewrite_actor(d, dest, work, before_skins)
        if d['skins']:
            report = inherit_build(self, src, before_marks, d['skins'])
            (dest / 'inherited-skins.validation.json').write_bytes(jb(report))
            src = before_marks
        if d['marks']:
            report = build_marks(self, src, before_colors, d['marks'])
            (dest / 'surface-marks.validation.json').write_bytes(jb(report))
            src = before_colors
        if recolors:
            report = build_recolors(self, src, before_mask, recolors)
            (dest / 'recolors.validation.json').write_bytes(jb(report))
            src = before_mask
        if d['masked']:
            report = build_masks(self, src, final, d['masked'])
            (dest / 'hidden-textures.validation.json').write_bytes(jb(report))
        return final

    def _rewrite_actor(self, d, dest, work, target):
        """The stages that rewrite existing objects: images, bone keys and props (one Spine
        writeback), then vertex edits, then removed parts. The last of them writes target.
        Returns the bundle the next stage reads: target, or the source if none ran."""
        src = self.actor.path
        if any(i[0] == 'm' for i in d['textures']) or d['keys'] or d['props']:
            doc = copy.deepcopy(self.doc)
            for clip, channels in d['keys'].items():
                for tok, changes in channels.items():
                    if type(changes) == dict:
                        keys, f, _ = getkeys(doc, clip, tok)
                        for n, v in changes.items():
                            keys[int(n)][f] = v
                # Key numbers refer to the original keys, so the lists go in last.
                lists = {
                    tok: key_list(ed, getkeys(self.doc, clip, tok)[0], self.clip_rates[clip])
                    for tok, ed in channels.items()
                    if type(ed) == list
                }
                if lists:
                    replace_keys(doc, clip, lists)
            f = work / 'actor.json'
            im = self._copy_images('m', work / 'actor-images', d['textures'])
            registry = install_props(doc, d['props'], im)
            f.write_bytes(jb(doc))
            o = work / 'actor-stage.bundle' if d['vertices'] or d['hidden'] else target
            writeback(self.model, f, o, im, extra_props=registry)
            src = o
        for pos, (mid, changes) in enumerate(d['vertices'].items()):
            obj = self._write_obj(mid, changes, work / f'{mid}.obj')
            last = not d['hidden'] and pos + 1 == len(d['vertices'])
            o = target if last else work / f'mesh-{pos}.bundle'
            obj_build(src, 'actor', mid, obj, o)
            src = o
        if d['hidden']:
            report = remove_parts(src, target, [self.by_part[k] for k in d['hidden']])
            (dest / 'removed-parts.validation.json').write_bytes(jb(report))
            src = target
        return src

    def _write_obj(self, mid, changes, path):
        """Mesh mid as an OBJ file with the draft's vertex positions, as obj_build expects."""
        mesh = self.mesh[mid]
        with path.open('w', encoding='ascii') as st:
            for n, v in enumerate(mesh['positions']):
                st.write('v ' + ' '.join(format(u, '.9g') for u in changes.get(str(n), v)) + '\n')
            for a, b, c in mesh['triangles']:
                st.write(f'f {a+1} {b+1} {c+1}\n')
        return path

    def _build_np(self, d, dest, work):
        """Write the edited NP bundles to dest/np and return their report."""
        npdoc = copy.deepcopy(self.npd)
        for i, fields in d['events'].items():
            npdoc['events'][i]['fields'].update(fields)
        for i, v in d['cameras'].items():
            npdoc['cameraPositions'][i]['xyz'] = v
        f = work / 'sequence.json'
        f.write_bytes(jb(npdoc))
        if self.npd.get('format') == 'camera-only/1':
            c = Bundle(self.np / 'source/camera.bundle', 'camera')
            changed = edit_camera_positions(c, camera_slots(c), npdoc['cameraPositions'])
            raw, validation = c.encode()
            return emit(
                dest / 'np',
                {'Servants/Camera/' + c.id: raw},
                {'changes': changed, 'validation': validation, 'runtimePlaybackVerified': False},
            )
        im = self._copy_images('n', work / 'np-images', d['textures'])
        return np_build(self.np, dest / 'np', f, im, camera_keys=d['cameraKeys'])


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, data, typ='application/json; charset=utf-8', status=200, etag=None, observation=None):
        data = data if isinstance(data, bytes) else jb(data)
        self.send_response(status)
        if etag:
            self.send_header('ETag', etag)
        if observation:
            self.send_header('X-Model-Observation', observation)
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
            if route == 'workbench' or (route == '' and app is None):
                from studio_workbench import page

                return self.reply(page(ASSETS), 'text/html; charset=utf-8')
            if route == 'workbench-info':
                return self.reply({'workbench': True, 'output': str(self.server.library.base)})
            if route in STATIC:
                name, typ = STATIC[route]
                return self.reply((ASSETS / name).read_bytes(), typ)
            if route == 'ping':
                return self.reply({'ok': True})
            if route == 'library-settings':
                return self.reply(
                    self.server.library.settings()
                    | {'currentRegion': self.server.region, 'currentModel': app.id if app else None}
                )
            if route == 'library-catalog':
                return self.reply(self.server.library.catalog(i))
            if route == 'info' and app is None:
                return self.reply({'workbench': True, 'loaded': False, 'toolboxLibrary': True})
            if route in ('info', 'draft', 'mesh', 'clip', 'cutin', 'pose', 'image') and app is None:
                return self.reply({'error': '请先打开或导入模型'}, status=409)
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
                return self.reply(raw, etag=etag(raw))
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
                in (
                    'validate',
                    'preflight',
                    'observe',
                    'proposal-preview',
                    'save',
                    'build',
                    'library-settings',
                    'library-open',
                    'library-deps',
                    'project-choose',
                    'project-open',
                )
                and self.headers.get('Origin') == f'http://127.0.0.1:{self.server.server_port}'
                and self.headers.get_content_type() == 'application/json',
                'Invalid editing request',
            )
            n = int(self.headers.get('Content-Length') or 0)
            require(0 < n < 100 * 1024 * 1024, 'Payload too large')
            d = json.loads(self.rfile.read(n))
            app = self.server.app
            require(isinstance(d, dict), '请求内容应为对象')
            if route in ('project-choose', 'project-open'):
                if not self.server.workbench_busy.acquire(False):
                    return self.reply({'error': '正在选择或打开模型，请稍后再试'}, status=409)
                try:
                    from studio_workbench import choose, open_local

                    result = (
                        choose(d.get('kind'))
                        if route == 'project-choose'
                        else open_local(d, self.server.library)
                    )
                    return self.reply(result)
                finally:
                    self.server.workbench_busy.release()
            if route in ('validate', 'preflight', 'observe', 'proposal-preview', 'save', 'build') and app is None:
                return self.reply({'error': '请先打开或导入模型'}, status=409)
            if route == 'preflight':
                return self.reply(app.preflight(d))
            if route == 'observe':
                if not app.busy.acquire(False):
                    return self.reply({'error': '另一个保存、导出或观察正在运行'}, status=409)
                try:
                    sid, data = observation_packet(app, d, self.server.token)
                finally:
                    app.busy.release()
                return self.reply(data, 'application/zip', observation=sid)
            if route == 'proposal-preview':
                return self.reply(preview_proposal(app, d, self.server.token))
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
                    # Overwrite only the draft this page loaded or last saved: two pages on
                    # the same project would otherwise silently undo each other's edits.
                    if self.headers.get('If-Match') != etag(jb(app.draft())):
                        return self.reply(
                            {'error': '草稿已有新版，当前页未覆盖它。请另开编辑器查看最新版。'},
                            status=409,
                        )
                    r = {'path': app.save(d)}
                    tag = etag(jb(app.draft()))
                else:
                    r = app.build(d)
            finally:
                app.busy.release()
            self.reply(r, etag=tag)
        except Exception as e:
            self.reply({'error': str(e)}, status=400)


def seed_actor_draft(app, seed):
    """Start app's draft from the actor edits in another project's draft file."""
    old = read_json(Path(seed))
    new = app.empty()
    for k in ACTOR_KEYS:
        if k in old or k in KEYS:
            new[k] = old.get(k, {})
    new['textures'] = {k: v for k, v in old.get('textures', {}).items() if k.startswith('m')}
    app.validate(new)
    if any(new.get(k) for k in (*KEYS, 'recolors')):
        try:
            with (app.output / 'draft.json').open('xb') as target:
                target.write(jb(new))
        except FileExistsError:
            pass


def show_running_editor(record, fp):
    """Open the editor session in `record` in the browser if it still serves project fp.
    Returns True if it did."""
    old = record.read_text('utf8').strip()
    if re.fullmatch(r'http://127\.0\.0\.1:\d{1,5}/[A-Za-z0-9_-]{24}/', old):
        try:
            with urllib.request.urlopen(old + 'info', timeout=1) as r:
                meta = json.load(r)
                match = meta.get('project') == fp and meta.get('partAuthoring')
            if match:
                webbrowser.open(old + '#parts')
                return True
        except (OSError, ValueError):
            pass
    return False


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
    empty=False,
):
    app = None if empty else Studio(model, np, output)
    if empty:
        require(not seed and not resume, '空白工作台不能恢复模型会话或预载草稿')
        Path(output).mkdir(parents=True, exist_ok=True)
    record = Path(output) / 'workbench-session.txt' if empty else app.output / 'editor-session.txt'
    if seed and not (app.output / 'draft.json').exists():
        seed_actor_draft(app, seed)
    if open_browser and record.is_file():
        if empty:
            old = record.read_text('utf8').strip()
            if re.fullmatch(r'http://127[.]0[.]0[.]1:\d{1,5}/[A-Za-z0-9_-]{24}/', old):
                try:
                    with urllib.request.urlopen(old + 'info', timeout=1) as response:
                        if json.load(response).get('workbench'):
                            webbrowser.open(old)
                            return
                except (OSError, ValueError):
                    pass
        elif show_running_editor(record, app.fp):
            return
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
    server.workbench_busy = threading.Lock()
    server.token = token
    server.library = Library(library_base or output)
    server.region = region
    url = f'http://127.0.0.1:{server.server_port}/{server.token}/'
    record.write_text(url, 'utf8')
    server.active = time.monotonic()

    def expire():
        while True:
            time.sleep(300)
            if (
                time.monotonic() - server.active > 4 * 3600
                and not server.workbench_busy.locked()
                and (app is None or not app.busy.locked())
            ):
                server.shutdown()
                return

    threading.Thread(target=expire, daemon=True).start()
    if info_file:
        Path(info_file).write_text(url, 'utf8')
    if sys.stdout:
        print(url, flush=True)
    if open_browser:
        webbrowser.open(url if empty else url + '#parts')
    server.serve_forever()


if __name__ == '__main__':
    a = argparse.ArgumentParser()
    a.add_argument('--model', type=Path, default=EX / 'model-205420')
    a.add_argument('--np', type=Path, default=EX / 'np-205420')
    a.add_argument('--model-only', action='store_true')
    a.add_argument('--empty', action='store_true', help='先打开空白工作台，在页面中选择模型')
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
        empty=x.empty,
    )
