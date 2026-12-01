from __future__ import annotations
import argparse, json, sys, math
from pathlib import Path
from contract import (
    ROOT,
    Bundle,
    require,
    sha,
    read_json,
    inventory,
    apply_edits,
    windowed_events,
    clip_states,
)


def save(p, d):
    with p.open('x', encoding='utf8') as f:
        json.dump(d, f, indent=2, ensure_ascii=False, allow_nan=False)


def fresh(p):
    p = Path(p).resolve()
    require(not p.exists(), 'Output already exists: ' + str(p))
    return p


def np_export(project, art, sequence, camera=None, actor=None):
    dest = fresh(project)
    a, s = Bundle(art, 'art'), Bundle(sequence, 'sequence')
    c = Bundle(camera, 'camera') if camera else None
    objects = {
        'art': a,
        'sequence': s,
        **({'camera': c} if c else {}),
        **({'actor': Bundle(actor, 'actor')} if actor else {}),
    }
    doc = inventory(a, s, c)
    dest.mkdir(parents=True)
    (dest / 'images').mkdir()
    (dest / 'source').mkdir()
    for role, b in objects.items():
        (dest / 'source' / (role + '.bundle')).write_bytes(b.raw)
    for oid, r in doc['artTextures'].items():
        a.obj[int(oid)].read().image.convert('RGBA').save(dest / 'images' / r['png'])
    save(dest / 'sources.json', {k: sha(b.raw) for k, b in objects.items()})
    save(dest / 'edit.json', doc)
    return {
        'project': str(dest),
        'artSlot': a.id,
        'sequenceSlot': s.id,
        'events': len(doc['events']),
        'cameraPositionLiterals': len(doc['cameraPositions']),
        'textures': len(doc['artTextures']),
    }


def source(project):
    project = Path(project).resolve()
    hashlist = read_json(project / 'sources.json')
    require(
        {'art', 'sequence'} <= hashlist.keys() <= {'art', 'sequence', 'camera', 'actor', 'motion'},
        'Invalid source roles',
    )
    out = {}
    for k, h in hashlist.items():
        b = Bundle(project / 'source' / (k + '.bundle'), k)
        require(sha(b.raw) == h, 'Source hash changed: ' + k)
        out[k] = b
    return out


def emit(directory, parts, report):
    dest = fresh(directory)
    dest.mkdir(parents=True)
    for path, data in parts.items():
        p = dest / path
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open('xb') as f:
            f.write(data)
    save(dest / 'validation.json', report)
    return {'output': str(dest), 'report': str(dest / 'validation.json')}


def names(a, s, c):
    return {
        'art': f'NoblePhantasm/{a.id}',
        'sequence': f'NoblePhantasm/Sequence/{s.id}',
        **({'camera': f'Servants/Camera/{c.id}'} if c else {}),
    }


def np_build(project, output, edit=None, images=None, *, camera_keys=None):
    fresh(output)
    p = Path(project).resolve()
    src = source(p)
    a, s, c = src['art'], src['sequence'], src.get('camera')
    base = inventory(a, s, c)
    new = read_json(edit or p / 'edit.json')
    changes = apply_edits(base, new, a, s, c, Path(images or p / 'images'), src.get('actor'))
    if camera_keys:
        from studio_layers import apply_camera_keys

        apply_camera_keys(s, camera_keys)
        changes.extend("cameraCurve:" + k for k in camera_keys)
    parts = {}
    r = {}
    routes = names(a, s, c)
    for k in routes:
        parts[routes[k]], r[k] = src[k].encode()
    return emit(
        output,
        parts,
        {
            'format': base['format'],
            'routes': routes,
            'changes': changes,
            'validation': r,
            'runtimePlaybackVerified': False,
        },
    )


def pair_import(project, art, sequence, output):
    """A complete external Unity pair for the *same* target slots, not automatic cross-character retargeting."""
    fresh(output)
    src = source(project)
    a, s = Bundle(art, 'art'), Bundle(sequence, 'sequence')
    origA, origS = src['art'], src['sequence']
    require(a.name == origA.name and s.name == origS.name, 'Pair targets different logical slots')
    base = inventory(origA, origS, None)
    new = inventory(a, s, None)
    root_names = {k for k in origS.prefabs() if k.casefold().startswith('chrsequence')}
    require(root_names and root_names <= s.prefabs().keys(), 'Missing target sequence root(s)')
    for other, old in [(s, origS), (a, origA)]:
        require(
            {c for _, c, _ in other.behaviors()} <= {c for _, c, _ in old.behaviors()},
            'Unrecognised script class in replacement bundle',
        )
    unresolved = []
    for target, status in new['trackBindings'].items():
        if status == 'art-prefab-name-match':
            continue
        require(
            target in base['trackBindings']
            and base['trackBindings'][target] == status
            and status != 'ambiguous-art-name',
            'Unresolved new/changed target: ' + target,
        )
        unresolved.append(target)
    require(math.isfinite(new['duration']) and new['duration'] > 0, 'Invalid sequence duration')
    routes = names(a, s, None)
    for id, r in new['events'].items():
        t = r['fields']['firetime']
        old = base['events'].get(id)
        require(
            math.isfinite(t)
            and (
                0 <= t <= new['duration']
                or old is not None
                and old['fields']['firetime'] == t
                and new['duration'] == base['duration']
            ),
            'Invalid new event time',
        )
    return emit(
        output,
        {routes['art']: a.raw, routes['sequence']: s.raw},
        {
            'kind': 'same-slot pair import',
            'routes': routes,
            'sha256': {k: sha(b.raw) for k, b in [('art', a), ('sequence', s)]},
            'staticTypeTreesAndResourceRanges': True,
            'duration': new['duration'],
            'sceneOrExternalTargetsNotProven': unresolved,
            'runtimePlaybackVerified': False,
        },
    )


def audit_actor(path):
    b = Bundle(path, 'actor')
    rows = []
    mats = {}
    clips = {}

    def ref(p):
        return {'fileID': p.file_id, 'pathID': str(p.path_id)}

    for o in b.of('SkinnedMeshRenderer'):
        d = o.read()
        rows.append(
            {
                'id': str(o.path_id),
                'node': d.m_GameObject.read().m_Name,
                'mesh': ref(d.m_Mesh),
                'bones': [ref(p) for p in d.m_Bones],
                'rootBone': ref(d.m_RootBone),
                'materials': [ref(p) for p in d.m_Materials],
            }
        )
    for o in b.of('Material'):
        t = o.read_typetree()
        mats[str(o.path_id)] = {
            'name': t['m_Name'],
            'slots': {
                k: {'fileID': v['m_Texture']['m_FileID'], 'pathID': str(v['m_Texture']['m_PathID'])}
                for k, v in t['m_SavedProperties']['m_TexEnvs']
            },
        }
    for o in b.of('AnimationClip'):
        t = o.read_typetree()
        clips[str(o.path_id)] = {
            'name': t['m_Name'],
            'bindings': len(t['m_ClipBindingConstant']['genericBindings']),
            'sampleRate': t['m_SampleRate'],
        }
    textures = {}
    for o in b.of('Texture2D'):
        t = o.read()
        s = t.m_StreamData
        textures[str(o.path_id)] = {
            'name': t.m_Name,
            'size': [t.m_Width, t.m_Height],
            'format': int(t.m_TextureFormat),
            'streamPath': s.path,
            'offset': s.offset,
            'bytes': s.size,
        }
    return {
        'bundle': b.name,
        'sha256': sha(b.raw),
        'prefabs': b.prefabs(),
        'renderers': rows,
        'materials': mats,
        'textures': textures,
        'states': clip_states(b),
        'clips': clips,
    }


def resolve(catalog, svt, seq):
    sys.path.insert(0, str(ROOT / 'analysis/scripts'))
    from fgo_asset_index import parse_index

    meta, rows = parse_index(Path(catalog).read_bytes())
    keys = {r['name'] for r in rows}
    out = {}
    for name, prefix in [('sequence', 'NoblePhantasm/Sequence/'), ('art', 'NoblePhantasm/')]:
        preferred = prefix + str(seq)
        key = preferred if preferred in keys else prefix + str(svt)
        out[name] = {
            'preferred': preferred,
            'selected': key,
            'listed': key in keys,
            'fallback': preferred not in keys,
        }
    return {
        'indexVersion': meta['build_version'],
        'svtId': svt,
        'executingSeqId': seq,
        'requests': out,
        'liveTrace': False,
    }


def main():
    parser = argparse.ArgumentParser(description='FGO offline battle asset authoring')
    subs = parser.add_subparsers(dest='op', required=True)

    def sub(cmd, *pos, options=()):
        p = subs.add_parser(cmd)
        for name in pos:
            p.add_argument(name)
        for name in options:
            p.add_argument('--' + name)

    sub('resolve', 'catalog', 'svtId', 'seqId')
    sub('actor-audit', 'actor', 'output')
    sub('model-export', 'actor', 'project', options=['root'])
    sub('model-build', 'project', 'edited', 'output', options=['images'])
    sub('np-export', 'art', 'sequence', 'project', options=['actor', 'camera'])
    sub('np-build', 'project', 'output', options=['edit', 'images'])
    sub('np-import-pair', 'project', 'art', 'sequence', 'output')
    sub('mesh-export', 'actor', 'meshId', 'output', options=['role'])
    sub('mesh-build', 'actor', 'meshId', 'obj', 'output', options=['role'])
    sub('clip-import', 'actor', 'donor', 'targetId', 'donorId', 'output', options=['role'])
    x = parser.parse_args()
    op = x.op
    if hasattr(x, 'role'):
        require(x.role in (None, 'actor', 'art'), '--role must be actor or art')
    if op == 'resolve':
        r = resolve(x.catalog, int(x.svtId), int(x.seqId))
    elif op in ('mesh-export', 'mesh-build', 'clip-import'):
        from geometry import obj_export, obj_build, clip_import

        if op == 'mesh-export':
            r = obj_export(x.actor, x.role or 'actor', x.meshId, x.output)
        elif op == 'mesh-build':
            r = obj_build(x.actor, x.role or 'actor', x.meshId, x.obj, x.output)
        else:
            r = clip_import(x.actor, x.donor, x.role or 'actor', x.targetId, x.donorId, x.output)
    elif op == 'actor-audit':
        p = fresh(x.output)
        d = audit_actor(x.actor)
        p.parent.mkdir(parents=True, exist_ok=True)
        save(p, d)
        r = {'file': str(p)}
    elif op == 'model-export':
        b = Bundle(x.actor, 'actor')
        from analysis.spine_bridge.project import export_project

        r = export_project(x.project, model=b.id, source=x.actor, root=x.root)
    elif op == 'model-build':
        from analysis.spine_bridge.writeback import writeback

        fresh(x.output)
        fresh(str(x.output) + '.validation.json')
        r = writeback(x.project, x.edited, x.output, x.images)
    elif op == 'np-export':
        r = np_export(x.project, x.art, x.sequence, x.camera, x.actor)
    elif op == 'np-build':
        r = np_build(x.project, x.output, x.edit, x.images)
    else:
        r = pair_import(x.project, x.art, x.sequence, x.output)
    print(json.dumps(r, ensure_ascii=True, indent=2))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as e:
        print('Rejected: ' + str(e), file=sys.stderr)
        sys.exit(2)
