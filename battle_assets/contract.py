"""Offline Unity asset contract. No device, cache installation, native hooks, or network."""

from __future__ import annotations
import math, os, re, struct, sys
from pathlib import Path

# The project folder, which holds battle_assets, analysis (spine_bridge) and deps (libraries).
# Keep the next two lines verbatim: portable-release/build_portable.py replaces them by exact text.
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'deps')]  # fmt: skip
try:
    from analysis.spine_bridge.bundle import load_bundle
    from analysis.spine_bridge.common import require, sha, read_json
    from PIL import Image
    import attrs
except ImportError as e:
    # Name the setup step that is missing; the error alone names only a module, such as
    # lz4._version when the Python version is wrong.
    problems = []
    if sys.version_info[:2] != (3, 13):
        problems.append(
            f'需要 Python 3.13，当前是 {sys.version.split()[0]}：'
            'deps 里的编译库只支持 3.13，请用 py -3.13 启动。'
        )
    # The portable build replaces the sys.path line and keeps these folders elsewhere.
    if str(ROOT / 'deps') in sys.path:
        folders = (ROOT / 'analysis/spine_bridge', ROOT / 'deps')
        missing = [str(d) for d in folders if not d.is_dir()]
        if missing:
            problems.append(
                f'项目文件不完整，找不到 {"、".join(missing)}：请重新复制整个 {ROOT.name} 文件夹。'
            )
    if not problems:
        raise
    raise ImportError(''.join(problems) + f'（{e}）') from None

# Optional sample projects such as 205420; they are not part of the project.
SAMPLES = Path(os.environ.get('FGO_SAMPLES') or ROOT / 'samples')


def ref(i):
    """A same-file object reference (PPtr) as it appears in a typetree."""
    return {'m_FileID': 0, 'm_PathID': i}


class Bundle:
    def __init__(self, path, role):
        self.path = Path(path).resolve()
        self.raw = self.path.read_bytes()
        self.env, self.integrity = load_bundle(self.raw)
        self.obj = {o.path_id: o for o in self.env.objects}
        self.original = {i: sha(o.get_raw_data()) for i, o in self.obj.items()}
        self.changed = {}
        headers = [o.read() for o in self.obj.values() if o.type.name == 'AssetBundle']
        require(len(headers) == 1, 'Expected one AssetBundle object')
        self.header = headers[0]
        self.name = self.header.m_AssetBundleName
        masks = {
            'art': r'noblephantasm@\d+',
            'sequence': r'noblephantasm@sequence@\d+',
            'camera': r'servants@camera@\d+',
            'actor': r'servants@\d+',
            'motion': r'servants@motion@\d+',
        }
        require(
            re.fullmatch(masks[role] + r'\.unity3d', self.name, re.I),
            f'Wrong {role} bundle: {self.name}',
        )
        self.id = self.name.split('@')[-1].split('.')[0]
        # Objects created by clone(), in creation order, and the PathID the next one gets.
        self.added = []
        self.next_id = max(self.obj) + 1

    def of(self, k):
        return [o for o in self.obj.values() if o.type.name == k]

    def behaviors(self):
        for o in self.of('MonoBehaviour'):
            s = o.read().m_Script
            require(s.path_id and not s.file_id, 'External/missing MonoScript unsupported')
            yield o, s.read().m_ClassName, o.read_typetree()

    def prefabs(self):
        out = {}
        for key, v in self.header.m_Container:
            if key.lower().endswith('.prefab') and v.asset.path_id and not v.asset.file_id:
                d = v.asset.read()
                if v.asset.type.name == 'GameObject':
                    out.setdefault(d.m_Name, set()).add(str(v.asset.path_id))
        return {k: sorted(v) for k, v in out.items()}

    def edit(self, o, tree):
        self.changed[o.path_id] = sha(o.save_typetree(tree))

    def clone(self, o, tree):
        """Add a copy of object o with the given typetree under a new PathID; returns the PathID."""
        require(self.next_id < 2**63, 'No free PathID')
        n = attrs.evolve(o, path_id=self.next_id, byte_start=0, byte_size=0, data=None)
        self.next_id += 1
        o.assets_file.objects[n.path_id] = n
        self.obj[n.path_id] = n
        self.original[n.path_id] = 'new'
        self.edit(n, tree)
        self.added.append(n.path_id)
        return n.path_id

    def preload_with(self, prefab_id, missing):
        """Append every cloned object to the preload range of the prefab whose GameObject is
        prefab_id, so Unity loads them with it. Fails with `missing` if no entry matches."""
        abo = self.of('AssetBundle')[0]
        ab = abo.read_typetree()
        old = ab['m_PreloadTable']
        table = []
        matched = False
        for _, entry in ab['m_Container']:
            seg = old[entry['preloadIndex'] : entry['preloadIndex'] + entry['preloadSize']]
            entry['preloadIndex'] = len(table)
            if str(entry['asset']['m_PathID']) == prefab_id:
                seg = seg + [ref(i) for i in self.added]
                matched = True
            entry['preloadSize'] = len(seg)
            table.extend(seg)
        require(matched, missing)
        ab['m_PreloadTable'] = table
        self.edit(abo, ab)

    def encode(self):
        raw = self.env.file.save(packer='lz4') if self.changed else self.raw
        env, integrity = load_bundle(raw)
        reread = {o.path_id: o for o in env.objects}
        require(reread.keys() == self.obj.keys(), 'Object set changed')
        for i, o in reread.items():
            require(
                sha(o.get_raw_data()) == self.changed.get(i, self.original[i]),
                'Unexpected object bytes: ' + str(i),
            )

        def streams(env):
            return {k: sha(v.bytes) for k, v in env.file.files.items() if hasattr(v, 'bytes')}

        before = streams(load_bundle(self.raw)[0]) if self.changed else streams(self.env)
        after = streams(env)
        for k, v in before.items():
            require(after.get(k) == v, 'Original resource stream changed: ' + k)
        for i in self.changed:
            if reread[i].type.name == 'Texture2D':
                t = reread[i].read()
                require(t.image.size == (t.m_Width, t.m_Height), 'Image does not decode')
        require(self.path.read_bytes() == self.raw, 'Source changed during build')
        return raw, {
            'sourceSha256': sha(self.raw),
            'resultSha256': sha(raw),
            'changedPathIDs': [str(i) for i in self.changed],
            'unchangedObjects': len(reread) - len(self.changed),
            'allTypeTreesRead': True,
            'originalResourceStreamsVerified': len(before),
            'resourceRangesVerified': integrity['externalResourceRangesComplete'],
            'byteIdentical': raw == self.raw,
        }


def windowed_events(bundle):
    by_go = {}
    parents = {}
    links = {}
    records = {}
    total = []
    for o in bundle.of('Transform'):
        t = o.read_typetree()
        go = t['m_GameObject']['m_PathID']
        by_go[go] = o.path_id
        parents[o.path_id] = t['m_Father']['m_PathID']
    rows = list(bundle.behaviors())
    for o, c, t in rows:
        if c == 'USSequencer':
            total.append(float(t['duration']))
        if c == 'USTimelineContainer':
            links[by_go[t['m_GameObject']['m_PathID']]] = t['affectedObjectPath']
    require(len(total) == 1, 'Expected exactly one USSequencer')
    for o, c, t in rows:
        if not c.startswith('USFGO') or 'firetime' not in t:
            continue
        here = by_go[t['m_GameObject']['m_PathID']]
        seen = set()
        while here and here not in links:
            require(here not in seen, 'Cycle in Transform hierarchy')
            seen.add(here)
            here = parents.get(here, 0)
        editable = {'firetime'}
        if c in ('USFGOChrPlayAnimEvent', 'USFGOPlayAnimationEventWithSpecifiedTime'):
            editable.update(
                ('animationName', 'AnimationName', 'playbackSpeed', 'startTime', 'stopTime')
            )
        if c == 'USFGOCameraSettingsEvent':
            editable.update(('nearClipPlane', 'farClipPlane'))
        if c in ('USFGOPlayAudioEvent', 'USFGOPlayAudioEventRandom'):
            editable.add('volume')
        records[str(o.path_id)] = {
            'class': c,
            'target': links.get(here),
            'fields': {k: t[k] for k in sorted(editable.intersection(t))},
            'authoredDuration': t.get('duration'),
        }
    return total[0], records, sorted(links.values())


def camera_slots(bundle):
    slots = {}
    for o, c, t in bundle.behaviors():
        if c != 'PlayMakerFSM':
            continue
        for si, s in enumerate(t['fsm']['states']):
            d = s['actionData']
            starts = d['actionStartIndex']
            names = d['actionNames']
            for ai, name in enumerate(names):
                if name.rsplit('.', 1)[-1] != 'iTweenMoveUpdate':
                    continue
                for i in range(
                    starts[ai], starts[ai + 1] if ai + 1 < len(starts) else len(d['paramName'])
                ):
                    if (
                        d['paramName'][i] != 'vectorPosition'
                        or d['paramDataType'][i] != 28
                        or d['paramByteDataSize'][i] != 13
                    ):
                        continue
                    pos = d['paramDataPos'][i]
                    raw = bytes(d['byteData'][pos : pos + 13])
                    require(len(raw) == 13, 'Truncated camera literal')
                    if raw[12]:
                        continue  # Variable reference, not a literal.
                    key = f'{o.path_id}:{si}:{ai}:{i}'
                    slots[key] = {
                        'state': s['name'],
                        'action': name,
                        'xyz': list(struct.unpack('<3f', raw[:12])),
                    }
    return slots


def clip_states(art):
    groups = {}
    for o, c, t in art.behaviors():
        if c != 'SimpleAnimation':
            continue
        states = []
        for s in t['m_States']:
            p = s['clip']
            require(
                not p['m_FileID']
                and p['m_PathID'] in art.obj
                and art.obj[p['m_PathID']].type.name == 'AnimationClip',
                'External/missing clip',
            )
            states.append({'name': s['name'], 'clip': str(p['m_PathID'])})
        groups[str(o.path_id)] = states
    return groups


def texture_rows(art):
    result = {}
    for o in art.of('Texture2D'):
        t = o.read()
        result[str(o.path_id)] = {
            'name': t.m_Name,
            'png': str(o.path_id) + '.png',
            'size': [t.m_Width, t.m_Height],
            'format': int(t.m_TextureFormat),
            'mips': t.m_MipCount,
        }
    return result


def inventory(art, seq, cam):
    duration, events, paths = windowed_events(seq)
    prefabs = art.prefabs()
    matches = {}
    for p in paths:
        n = p.rsplit('/', 1)[-1]
        matches[p] = (
            'art-prefab-name-match'
            if len(prefabs.get(n, [])) == 1
            else 'ambiguous-art-name' if n in prefabs else 'scene-or-external/unresolved'
        )
    return {
        'format': 'fgo-battle-assets/1',
        'bundles': {
            r: {'name': b.name, 'sha256': sha(b.raw)}
            for r, b in [('art', art), ('sequence', seq), ('camera', cam)]
            if b
        },
        'duration': duration,
        'trackBindings': matches,
        'events': events,
        'cameraPositions': camera_slots(cam) if cam else {},
        'artStates': clip_states(art),
        'artTextures': texture_rows(art),
    }


def compatible_layout(clip):
    t = clip.read_typetree()
    return (
        t.get('m_Legacy'),
        t.get('m_ClipBindingConstant'),
        [
            (k, len(t.get(k, [])))
            for k in (
                'm_RotationCurves',
                'm_PositionCurves',
                'm_ScaleCurves',
                'm_FloatCurves',
                'm_PPtrCurves',
            )
        ],
    )


def edit_camera_positions(cam, before, after):
    require(before.keys() == after.keys(), 'Changed camera layout')
    changed = []
    camtrees = {}
    for key, b in before.items():
        a = after[key]
        require(
            a.keys() == b.keys() and a['state'] == b['state'] and a['action'] == b['action'],
            'Changed camera binding',
        )
        if a == b:
            continue
        oid, si, ai, i = map(int, key.split(':'))
        v = a['xyz']
        require(
            type(v) == list
            and len(v) == 3
            and all(type(q) in (int, float) and math.isfinite(q) and abs(q) < 3.4e38 for q in v),
            'Bad camera vector',
        )
        if oid not in camtrees:
            camtrees[oid] = cam.obj[oid].read_typetree()
        d = camtrees[oid]['fsm']['states'][si]['actionData']
        pos = d['paramDataPos'][i]
        d['byteData'][pos : pos + 12] = struct.pack('<3f', *v)
        changed.append('camera:' + key)
    for oid, t in camtrees.items():
        cam.edit(cam.obj[oid], t)
    return changed


def finite(v):
    return type(v) in (float, int) and math.isfinite(v) and abs(v) < 3.4e38


def state_names(states):
    """Every state name in a clip_states() result."""
    return {s['name'] for g in states.values() for s in g}


def art_animations(art_states, art):
    """The names an art play-animation event's AnimationName may be set to: the art's
    SimpleAnimation states (art_states, from clip_states) and its AnimationClips."""
    return state_names(art_states) | {o.read().m_Name for o in art.of('AnimationClip')}


def check_event_edit(before, fields, duration, actor_states, art_names):
    """Raise unless `fields`, the complete new field values of the inventory event `before`,
    only change what the NP build can write. Only changed values are checked, in field order.

    actor_states is the set of names the Actor's play-animation event may switch to.
    art_names is called, without arguments, only when an AnimationName changes, and returns
    the names it may change to."""
    for k, v in fields.items():
        if v == before['fields'][k]:
            continue
        if k in ('animationName', 'AnimationName'):
            if (
                k == 'animationName'
                and before['class'] == 'USFGOChrPlayAnimEvent'
                and before['target'] == '/Actor'
            ):
                valid = actor_states
            elif k == 'AnimationName':
                valid = art_names()
            else:
                valid = set()
            require(type(v) == str and v in valid, 'Unproven animation destination: ' + str(v))
        else:
            require(finite(v), k + ' must be finite')
            if k == 'firetime':
                require(0 <= v <= duration, 'Event outside sequence')
            if k == 'volume':
                require(0 <= v <= 1, 'Volume must be 0..1')
            if k == 'playbackSpeed':
                require(v > 0, 'Playback speed must be positive')
            if k in ('startTime', 'stopTime'):
                require(v >= 0, 'Negative new clip time')
    if 'nearClipPlane' in fields:
        require(0 < fields['nearClipPlane'] < fields['farClipPlane'], 'Invalid camera clip planes')
    if (
        'startTime' in fields
        and 'stopTime' in fields
        and (
            fields['startTime'] != before['fields']['startTime']
            or fields['stopTime'] != before['fields']['stopTime']
        )
    ):
        require(fields['startTime'] <= fields['stopTime'], 'Reversed clip interval')


def apply_edits(base, doc, art, seq, cam, images, actor=None):
    require(doc.keys() == base.keys(), 'Document schema changed')
    for k in base.keys() - {'events', 'cameraPositions', 'artStates'}:
        require(doc[k] == base[k], 'Read-only or wrong source: ' + k)
    changed = []
    states = state_names(clip_states(actor)) if actor else set()
    for section in ('events', 'cameraPositions', 'artStates'):
        require(doc[section].keys() == base[section].keys(), 'Added or missing ' + section)
    for oid, b in base['events'].items():
        a = doc['events'][oid]
        require(
            a.keys() == b.keys()
            and all(a[k] == b[k] for k in ('class', 'target', 'authoredDuration'))
            and a['fields'].keys() == b['fields'].keys(),
            'Changed event identity/schema ' + oid,
        )
        if a == b:
            continue
        check_event_edit(
            b, a['fields'], base['duration'], states, lambda: art_animations(base['artStates'], art)
        )
        o = seq.obj[int(oid)]
        t = o.read_typetree()
        for k, v in a['fields'].items():
            if v != b['fields'][k]:
                t[k] = v
        seq.edit(o, t)
        changed.append('event:' + oid)
    if cam:
        changed.extend(edit_camera_positions(cam, base['cameraPositions'], doc['cameraPositions']))
    for key, b in base['artStates'].items():
        a = doc['artStates'][key]
        require(type(a) == list and len(a) == len(b), 'Unsupported state layout')
        allowed = {s['clip'] for s in b}
        o = art.obj[int(key)]
        t = o.read_typetree()
        for i, (old, new) in enumerate(zip(b, a)):
            require(
                new.keys() == old.keys() and new['name'] == old['name'] and new['clip'] in allowed,
                'Unsupported clip mapping',
            )
            if new != old:
                require(
                    compatible_layout(art.obj[int(old['clip'])])
                    == compatible_layout(art.obj[int(new['clip'])]),
                    'Incompatible clip bindings',
                )
                t['m_States'][i]['clip']['m_PathID'] = int(new['clip'])
        if a != b:
            art.edit(o, t)
            changed.append('artStates:' + key)
    for key, info in base['artTextures'].items():
        o = art.obj[int(key)]
        t = o.read()
        old = t.image.convert('RGBA')
        with Image.open(images / info['png']) as im:
            require(
                im.format == 'PNG' and list(im.size) == info['size'],
                'Expected same-size PNG: ' + info['png'],
            )
            new = im.convert('RGBA')
        if old.tobytes() == new.tobytes():
            continue
        t.set_image(new, target_format=info['format'], mipmap_count=info['mips'])
        t.save()
        art.changed[o.path_id] = sha(o.data)
        changed.append('npTexture:' + key)
    return changed
