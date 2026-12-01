"""Golden-master harness: check that a refactor of battle_assets changes no behaviour.

`record` imports one copy of battle_assets and drives it against the local
samples (205420 plus any Toolbox projects). Every observable result goes to
<out>/results.json: CLI results, Studio API data, draft validation verdicts,
HTTP responses and the SHA-256 of every exported file. `compare` prints the
differences between two runs and exits with status 1 if there are any.

    py -3.13 -B tests/golden_master.py record  <battle_assets dir> <out> [--drafts <dir>]
    py -3.13 -B tests/golden_master.py compare <out a> <out b> [--ignore <prefix> ...]

The first run writes the drafts it generated to <out>/drafts. Pass that folder
to later runs with --drafts so that every run builds exactly the same inputs.
Only <out> is written to.
"""
from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
SAMPLES = WORKSPACE / 'analysis/battle-asset-contract'
MODEL = SAMPLES / 'model-205420'
NP = SAMPLES / 'np-205420'
RUN2 = SAMPLES / 'test-run-02'
TOOLBOX_PROJECTS = WORKSPACE / '改模输出/可视化编辑/Toolbox资源库/工程'
REAL_DRAFT = WORKSPACE / '改模输出/可视化编辑/83874077093ae85f/studio-v4-surface/draft.json'
PROP_FIXTURE = WORKSPACE / 'analysis/png-contour-qa/built.json'
TOOLBOX_HOME = WORKSPACE / 'FGOAssetToolBox'
# The project keeps no samples; this points it, and the servers it starts, at the ones above.
# Copies that look for samples elsewhere (改模工具) ignore it.
os.environ.setdefault('FGO_SAMPLES', str(SAMPLES))
BODY_MESH = '-7951170703984724126'
WAIT_CLIP = '-5461734113081835496'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
BUILD_ID = re.compile(r'build-\d{8}-\d{6}-[0-9a-f]{6}')
BIG_JSON = 20000  # JSON files larger than this are stored as a digest only


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def plain(value):
    """JSON-compatible copy with a stable order for sets."""
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted((plain(v) for v in value), key=lambda v: json.dumps(v, default=str))
    if isinstance(value, Path):
        return str(value)
    return value


def digest(value) -> str:
    """Order-sensitive digest, so a refactor that reorders output is noticed."""
    return sha(json.dumps(plain(value), ensure_ascii=False, default=str).encode('utf8'))


class Scrub:
    """Replace run-specific paths and build IDs with stable labels."""

    def __init__(self):
        self.pairs: list[tuple[str, str]] = []

    def add(self, path, label: str) -> None:
        p = Path(path).resolve()
        for form in {str(p), p.as_posix()}:
            self.pairs.append((form, label))
            for ascii_only in (True, False):  # as printed inside JSON text
                self.pairs.append((json.dumps(form, ensure_ascii=ascii_only)[1:-1], label))
        self.pairs.sort(key=lambda pair: -len(pair[0]))

    def __call__(self, value):
        if isinstance(value, str):
            for form, label in self.pairs:
                value = value.replace(form, label)
            return BUILD_ID.sub('build-<ID>', value)
        if isinstance(value, dict):
            return {self(k): self(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self(v) for v in value]
        return value


SCRUB = Scrub()


def attempt(fn):
    """Run fn and record either its scrubbed result or the exception it raised."""
    try:
        return {'ok': SCRUB(plain(fn()))}
    except Exception as e:  # noqa: BLE001 - every failure is an observable result
        return {'error': SCRUB(f'{type(e).__name__}: {e}')}


def tree(root, skip=()):
    """Digest of every file below root. Small JSON files are kept readable."""
    root = Path(root)
    if not root.exists():
        return None
    out = {}
    for p in sorted(root.rglob('*')):
        rel = p.relative_to(root).as_posix()
        if p.is_dir() or rel.split('/')[0] in skip:
            continue
        data = p.read_bytes()
        if p.suffix == '.json' and len(data) <= BIG_JSON:
            out[BUILD_ID.sub('build-<ID>', rel)] = SCRUB(json.loads(data))
        elif p.suffix == '.json':
            out[BUILD_ID.sub('build-<ID>', rel)] = 'json:' + digest(SCRUB(json.loads(data)))
        else:
            out[BUILD_ID.sub('build-<ID>', rel)] = sha(data)
    return out


def png_b64(image) -> str:
    buf = io.BytesIO()
    image.save(buf, 'PNG')
    return base64.b64encode(buf.getvalue()).decode('ascii')


# ---------------------------------------------------------------- drafts


def make_drafts(st) -> tuple[dict, dict]:
    """Valid and invalid drafts for the 205420 Studio, built from its own data."""
    from PIL import Image

    def draft(**sections):
        d = copy.deepcopy(st.empty())
        d.update(copy.deepcopy(sections))
        return d

    real = json.loads(REAL_DRAFT.read_text('utf8'))
    parts, by_part = st.pose_data['parts'], st.by_part
    mark = next(iter(real['marks'].values()))
    fixture = json.loads(PROP_FIXTURE.read_text('utf8'))

    def painted(key):
        with Image.open(st.textures[key][0]) as im:
            im = im.convert('RGBA')
        im.paste((250, 32, 170, 255), (0, 0, 16, 16))
        return png_b64(im)

    actor_tex = next(k for k in sorted(st.textures) if k[0] == 'm' and k not in st.locked_tex)
    np_tex = next(k for k in sorted(st.textures) if k[0] == 'n')
    textures = {actor_tex: painted(actor_tex), np_tex: painted(np_tex)}

    tail = next(p for p in parts if p['group'] == '尾巴' and p['name'].endswith('p017'))
    assert tail['inherit'] and not tail['lock']
    left, top, width, height = tail['crop']
    with Image.open(st.textures[tail['tex']][0]) as im:
        crop = im.convert('RGBA').crop((left, top, left + width, top + height))
    skins = {tail['name']: {'png': png_b64(crop), 'wide': 1.35, 'high': 1.0}}

    reserved = {(p['mesh'], i) for p in (tail, by_part[mark['source']]) for i in p['ids']}
    free, vid = next(
        (p, i) for p in parts if not p['lock'] and p['name'] not in real['hidden']
        for i in p['ids']
        if (p['mesh'], i) not in reserved and i not in st.locked_verts[p['mesh']]
        and all((p['mesh'], j) not in reserved for j in p['ids']))
    x, y, z = st.mesh[free['mesh']]['positions'][vid]
    vertices = {free['mesh']: {str(vid): [x, y, z + 0.01]}}

    channels = st.clip('wait')['channels']
    shaped = next(k for k in sorted(channels)
                  if not channels[k]['whole'] and len(channels[k]['times']) >= 3)
    whole = next((k for k in sorted(channels) if channels[k]['whole']), None)
    keys = {'wait': {shaped: {'1': channels[shaped]['values'][1] + 5}}}
    if whole:
        keys['wait'][whole] = {str(i): v + 0.5 for i, v in enumerate(channels[whole]['values'])}

    ev = st.npd['events']
    anim = next(i for i in sorted(ev) if ev[i]['class'] == 'USFGOChrPlayAnimEvent'
                and ev[i]['target'] == '/Actor' and 'animationName' in ev[i]['fields'])
    lens = next(i for i in sorted(ev) if ev[i]['class'] == 'USFGOCameraSettingsEvent')
    audio = next((i for i in sorted(ev) if 'volume' in ev[i]['fields']), None)
    events = {anim: {'firetime': min(st.npd['duration'], ev[anim]['fields']['firetime'] + 0.1),
                     'playbackSpeed': 0.8, 'animationName': 'attack_a'},
              lens: {'farClipPlane': ev[lens]['fields']['farClipPlane'] + 10}}
    if audio:
        events[audio] = {'volume': 0.5}

    cam_key = sorted(st.npd['cameraPositions'])[0]
    xyz = st.npd['cameraPositions'][cam_key]['xyz']
    cameras = {cam_key: [xyz[0] + 0.25, xyz[1], xyz[2]]}

    curve = next(c for c in sorted(st.sc)
                 if st.sc[c]['editable'] and any(k['key'] for k in st.sc[c]['keys']))
    readonly_curve = next(c for c in sorted(st.sc) if not st.sc[c]['editable'])
    key_no = next(i for i, k in enumerate(st.sc[curve]['keys']) if k['key'])
    camera_keys = {curve: {str(key_no): st.sc[curve]['keys'][key_no]['v'] + 0.1}}

    props = {fixture['key']: fixture['prop']}
    masked = {sorted(st.mask_groups)[0]: True}
    scale_mark = dict(mark, effect='scale', scope='single', amplitude=0.2)
    static_mark = dict(mark, effect='static', scope='single', amplitude=0.2)
    hidden_without_tail = {k: v for k, v in real['hidden'].items() if k != tail['name']}

    valid = {
        'tex_actor': draft(textures={actor_tex: textures[actor_tex]}),
        'tex_np': draft(textures={np_tex: textures[np_tex]}),
        'keys': draft(keys=keys),
        'vertices': draft(vertices=vertices),
        'events': draft(events=events),
        'cameras': draft(cameras=cameras),
        'camera_keys': draft(cameraKeys=camera_keys),
        'props': draft(props=props),
        'skins': draft(skins=skins),
        'masked': draft(masked=masked),
        'hidden': draft(hidden=real['hidden']),
        'marks_opacity_all': copy.deepcopy(real),  # the user's draft; it has no 'masked' key
        'marks_scale': draft(marks={'mark_gm_scale': scale_mark}),
        'marks_static': draft(marks={'mark_gm_static': static_mark}),
        'all': draft(textures=textures, keys=keys, vertices=vertices, events=events,
                     cameras=cameras, cameraKeys=camera_keys, props=props, skins=skins,
                     masked=masked, hidden=hidden_without_tail, marks=real['marks']),
    }
    locked = next(p for p in parts if p['lock'])
    locked_token = next(((clip, tok) for clip, a in sorted(st.mapping['animations'].items())
                         for tok in sorted(a['channels']) if tok.split('/')[0] in st.locked_bones), None)
    opaque = png_b64(Image.new('RGBA', (8, 8), (255, 0, 0, 255)))
    many_props = {f'add_{i:012x}': fixture['prop'] for i in range(49)}
    fields = ev[anim]['fields']
    invalid = {
        'wrong_project': dict(draft(), project='0' * 64),
        'extra_section': dict(draft(), extra={}),
        'hidden_unknown': draft(hidden={'no-such-part': True}),
        'hidden_locked': draft(hidden={locked['name']: True}),
        'props_too_many': draft(props=many_props),
        'prop_bad_schema': draft(props={fixture['key']: {k: v for k, v in fixture['prop'].items() if k != 'depth'}}),
        'prop_bad_bone': draft(props={fixture['key']: dict(fixture['prop'], bone='no-such-bone')}),
        'texture_locked': draft(textures={sorted(st.locked_tex)[0]: textures[actor_tex]}),
        'texture_wrong_size': draft(textures={actor_tex: png_b64(Image.new('RGBA', (8, 8)))}),
        'texture_unknown': draft(textures={'m0': textures[actor_tex]}),
        'skin_locked': draft(skins={locked['name']: skins[tail['name']]}),
        'skin_scale_range': draft(skins={tail['name']: dict(skins[tail['name']], wide=9)}),
        'skin_and_hidden': draft(skins=skins, hidden={tail['name']: True}),
        'vertex_locked': draft(vertices={locked['mesh']: {str(locked['ids'][0]): [0, 0, 0]}}),
        'vertex_out_of_range': draft(vertices={free['mesh']: {str(len(st.mesh[free['mesh']]['positions'])): [0, 0, 0]}}),
        'vertex_too_large': draft(vertices={free['mesh']: {str(vid): [x, y, 1e11]}}),
        'key_out_of_range': draft(keys={'wait': {shaped: {str(len(channels[shaped]['values'])): 0}}}),
        'masked_unknown': draft(masked={'no-such-group': True}),
        'mark_no_border': draft(marks={'mark_gm_scale': dict(scale_mark, png=opaque)}),
        'mark_scale_amplitude': draft(marks={'mark_gm_scale': dict(scale_mark, amplitude=0.9)}),
        'mark_on_hidden_source': draft(marks=real['marks'], hidden={mark['source']: True}),
        'mark_bad_key': draft(marks={'Mark-Upper': scale_mark}),
        'event_unknown_field': draft(events={anim: {'bogus': 1}}),
        'event_out_of_range': draft(events={anim: {'firetime': st.npd['duration'] + 1}}),
        'event_wrong_type': draft(events={anim: {'firetime': 'soon'}}),
        'event_clip_planes': draft(events={lens: {'nearClipPlane': 1e6}}),
        'camera_bad_vector': draft(cameras={cam_key: [1, 2]}),
        'camera_unknown': draft(cameras={'0:0:0:0': [1, 2, 3]}),
        'camera_key_bad_index': draft(cameraKeys={curve: {'99999': 1}}),
        'camera_key_readonly_curve': draft(cameraKeys={readonly_curve: {'0': 1}}),
        # Rules of the NP export. Saving accepted these drafts until validation started
        # applying the same rules (contract.check_event_edit).
        'event_speed_zero': draft(events={anim: {'playbackSpeed': 0}}),
        'event_unknown_animation': draft(events={anim: {'animationName': 'no-such-action'}}),
    }
    if locked_token:
        clip, tok = locked_token
        invalid['key_locked_bone'] = draft(keys={clip: {tok: {'0': 0}}})
    if whole:
        invalid['key_whole_uneven'] = draft(keys={'wait': {whole: {'0': channels[whole]['values'][0] + 1}}})
    if 'startTime' in fields and 'stopTime' in fields:
        invalid['event_reversed_clip'] = draft(events={anim: {'startTime': fields['stopTime'] + 1}})
    return valid, invalid


# Invalid drafts that are also built, to record that the export rejects them the same way.
EXPORT_RULE_CASES = ('event_speed_zero', 'event_unknown_animation', 'event_reversed_clip')


def save_drafts(folder: Path, valid: dict, invalid: dict) -> None:
    for kind, group in (('valid', valid), ('invalid', invalid)):
        (folder / kind).mkdir(parents=True)
        for name, d in group.items():
            (folder / kind / (name + '.json')).write_text(json.dumps(d, ensure_ascii=False), 'utf8')


def load_drafts(folder: Path) -> tuple[dict, dict]:
    def load(kind):
        return {p.stem: json.loads(p.read_text('utf8')) for p in sorted((folder / kind).glob('*.json'))}
    return load('valid'), load('invalid')


# ---------------------------------------------------------------- checks

PUBLIC_API = {
    # Names imported by launchers, the portable build and the QA scripts in E:/fgo/analysis.
    'contract': 'ROOT Bundle require sha read_json windowed_events camera_slots clip_states '
                'texture_rows inventory compatible_layout edit_camera_positions apply_edits',
    'battle_assets': 'save fresh np_export source emit names np_build pair_import audit_actor '
                     'resolve main ROOT Bundle require sha read_json inventory apply_edits '
                     'windowed_events clip_states',
    'geometry': 'select mesh_geometry obj_export obj_build clip_import',
    'visual_studio': 'EX ROOT KEYS Studio Handler serve jb num safe_name getkeys',
    'studio_layers': 'RULES group rig remove_parts valid_prop install_props sequence_curves '
                     'apply_camera_keys bake_cutin',
    'studio_planar': 'protect validate_skin inherit_build usage',
    'studio_masks': 'groups build_masks',
    'studio_marks': 'validate_marks add_pulses build_marks',
    'studio_toolbox': 'REGIONS Library layout names model_lock',
    'studio_dependencies': 'rows script index options plan project',
}


def check_api(results: dict) -> None:
    import importlib
    for module, names in PUBLIC_API.items():
        m = importlib.import_module(module)
        results['api.' + module] = sorted(n for n in names.split() if not hasattr(m, n))


def check_cli_functions(results: dict, out: Path) -> None:
    from battle_assets import audit_actor, np_build, np_export, pair_import, resolve
    from contract import Bundle
    from geometry import clip_import, obj_build, obj_export
    cli = out / 'cli'
    cli.mkdir()
    src = NP / 'source'
    actor = src / 'actor.bundle'

    r = attempt(lambda: np_export(cli / 'np-export', src / 'art.bundle', src / 'sequence.bundle',
                                  src / 'camera.bundle', actor))
    results['cli.np_export'] = [r, tree(cli / 'np-export')]
    r = attempt(lambda: np_build(NP, cli / 'np-build', RUN2 / 'edit-demo.json', RUN2 / 'images'))
    results['cli.np_build'] = [r, tree(cli / 'np-build')]
    r = attempt(lambda: np_build(NP, cli / 'np-build-noedit'))
    results['cli.np_build_noedit'] = [r, tree(cli / 'np-build-noedit')]
    results['cli.np_build_exists'] = attempt(lambda: np_build(NP, cli / 'np-build'))
    for bad in sorted(RUN2.glob('bad *.json')):
        dest = cli / ('rejected-' + bad.stem.replace(' ', '-'))
        results['cli.np_build_' + bad.stem] = [attempt(lambda: np_build(NP, dest, bad)), dest.exists()]
    r = attempt(lambda: pair_import(NP, src / 'art.bundle', src / 'sequence.bundle', cli / 'pair'))
    results['cli.pair_import'] = [r, tree(cli / 'pair')]
    results['cli.pair_import_wrong_slot'] = attempt(
        lambda: pair_import(NP, src / 'sequence.bundle', src / 'art.bundle', cli / 'pair-wrong'))
    results['cli.audit_actor'] = digest(attempt(lambda: audit_actor(actor)))
    for i in range(4):
        results[f'cli.resolve_{i}'] = attempt(lambda: resolve(RUN2 / f'test-index-{i}.txt', 205400, 205420))

    body = cli / 'body.obj'
    r = attempt(lambda: obj_export(actor, 'actor', BODY_MESH, body))
    results['cli.obj_export'] = [r, sha(body.read_bytes()) if body.exists() else None]
    for name, obj in (('edited', RUN2 / 'edited.obj'), ('unchanged', body), ('bad', RUN2 / 'bad.obj')):
        dest = cli / f'mesh-{name}.bundle'
        r = attempt(lambda: obj_build(actor, 'actor', BODY_MESH, obj, dest))
        results['cli.obj_build_' + name] = [r, sha(dest.read_bytes()) if dest.exists() else None]
    results['cli.obj_build_wrong_type'] = attempt(
        lambda: obj_build(actor, 'actor', WAIT_CLIP, RUN2 / 'edited.obj', cli / 'mesh-wrong.bundle'))
    donor = RUN2 / 'animation-donor.bundle'
    dest = cli / 'clip.bundle'
    r = attempt(lambda: clip_import(actor, donor, 'actor', WAIT_CLIP, WAIT_CLIP, dest))
    results['cli.clip_import'] = [r, sha(dest.read_bytes()) if dest.exists() else None]
    target = Bundle(actor, 'actor')
    wait_bindings = target.obj[int(WAIT_CLIP)].read_typetree()['m_ClipBindingConstant']
    other = next(str(o.path_id) for o in sorted(target.of('AnimationClip'), key=lambda o: o.path_id)
                 if o.read_typetree()['m_ClipBindingConstant'] != wait_bindings)
    results['cli.clip_import_wrong_rig'] = attempt(
        lambda: clip_import(actor, donor, 'actor', WAIT_CLIP, other, cli / 'clip-wrong.bundle'))


def run_python(*args, cwd: Path, timeout=900):
    r = subprocess.run([sys.executable, '-B', '-X', 'utf8', *map(str, args)], cwd=cwd,
                       capture_output=True, text=True, encoding='utf8', errors='replace',
                       timeout=timeout, creationflags=NO_WINDOW)
    return {'code': r.returncode, 'stdout': SCRUB(r.stdout), 'stderr': SCRUB(r.stderr)}


def check_cli_processes(results: dict, code: Path, out: Path) -> None:
    proc = out / 'cli-process'
    proc.mkdir()
    tool = code / 'battle_assets.py'
    results['proc.help'] = run_python(tool, '-h', cwd=proc)
    results['proc.resolve'] = run_python(tool, 'resolve', RUN2 / 'test-index-1.txt', 205400, 205420, cwd=proc)
    results['proc.rejected'] = run_python(tool, 'np-build', NP, proc, cwd=proc)
    results['proc.bad_role'] = run_python(tool, 'mesh-export', NP / 'source/actor.bundle', BODY_MESH,
                                          proc / 'x.obj', '--role', 'camera', cwd=proc)
    r = run_python(tool, 'actor-audit', NP / 'source/actor.bundle', proc / 'audit.json', cwd=proc)
    results['proc.actor_audit'] = [r, tree(proc)]
    r = run_python(tool, 'model-build', MODEL, MODEL / 'editable/character.json', proc / 'model.bundle', cwd=proc)
    results['proc.model_build'] = [r, tree(proc, skip=('audit.json',))]
    r = run_python(tool, 'model-export', MODEL / 'source/model.bundle', proc / 'model-project', cwd=proc)
    results['proc.model_export'] = [r, digest(tree(proc / 'model-project'))]
    results['proc.gui_self_test'] = run_python(code / 'gui.py', '--self-test', cwd=proc)


def describe_studio(st) -> dict:
    """Digest of everything a Studio exposes to the browser."""
    info = SCRUB(plain(st.info()))
    small = ('version', 'id', 'project', 'output', 'migration', 'duration', 'clipLoops',
             'lockedTextures', 'hasCutin', 'clips')
    return {
        'info': {k: digest(v) for k, v in info.items()},
        'info.small': {k: info[k] for k in small if k in info},
        'pose': digest(st.pose()),
        'clips': {name: digest(st.clip(name)) for name in st.mapping['animations']},
        'meshes': {mid: digest(m) for mid, m in st.mesh.items()},
        'cutin': digest(st.cutin),
        'mask_groups': {k: [p['name'] for p in v] for k, v in st.mask_groups.items()},
        'locked': digest([{k: sorted(v) for k, v in sorted(st.locked_verts.items())},
                          sorted(st.locked_bones), sorted(st.locked_tex)]),
        'empty': st.empty(),
        'draft': digest(st.draft()),
    }


def build_case(st, d) -> dict:
    try:
        result = st.build(copy.deepcopy(d))
    except Exception as e:  # noqa: BLE001
        return {'error': SCRUB(f'{type(e).__name__}: {e}')}
    inputs = tree(Path(result['output']) / 'inputs')
    return {'ok': SCRUB(plain(result)), 'files': tree(result['output'], skip=('inputs',)),
            # Intermediate stage bundles: their names show which stages ran and in what order.
            'inputs': {'names': sorted(inputs), 'digest': digest(inputs)}}


def check_studio(results: dict, out: Path, valid: dict, invalid: dict) -> None:
    from visual_studio import Studio
    st = Studio(MODEL, NP, out / 'studio')
    results['studio.sample'] = describe_studio(st)
    for group in (valid, invalid):
        for name, d in group.items():
            results['validate.' + name] = attempt(lambda: st.validate(copy.deepcopy(d)))
    for name, d in valid.items():
        results['build.' + name] = build_case(st, d)
    for name in EXPORT_RULE_CASES:
        if name in invalid:
            results['build.' + name] = build_case(st, invalid[name])
    results['build.empty'] = build_case(st, st.empty())
    results['save.invalid'] = attempt(lambda: st.save(copy.deepcopy(invalid['hidden_locked'])))
    results['save.all'] = attempt(lambda: st.save(copy.deepcopy(valid['all'])))
    results['save.roundtrip'] = st.draft() == valid['all']
    results['save.reopen'] = Studio(MODEL, NP, out / 'studio').draft() == valid['all']
    results['save.real_without_masked'] = attempt(lambda: st.save(copy.deepcopy(valid['marks_opacity_all'])))


def check_studio_variants(results: dict, out: Path, valid: dict, invalid: dict) -> None:
    from contract import Bundle
    from studio_dependencies import project as scene_project
    from visual_studio import Studio

    st = Studio(MODEL, None, out / 'model-only')
    results['studio.model_only'] = describe_studio(st)
    results['build.model_only_tex'] = build_case(st, dict(valid['tex_actor'], project=st.fp))
    results['validate.model_only_events'] = attempt(
        lambda: st.validate(dict(copy.deepcopy(valid['events']), project=st.fp)))

    fp16 = valid['keys']['project'][:16]
    legacy_cases = {'v4': ('studio-v4/draft.json', valid['keys']),
                    'v3': ('studio-v3/draft.json', valid['props']),
                    'root_rejected': ('draft.json', invalid['hidden_locked'])}
    for label, (rel, legacy) in legacy_cases.items():
        root = out / ('legacy-' + label)
        f = root / fp16 / rel
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps({k: v for k, v in legacy.items() if k != 'masked'}), 'utf8')
        s = Studio(MODEL, NP, root)
        results['studio.legacy_' + label] = {'migration': SCRUB(s.migration), 'draft': digest(s.draft())}

    files = {}
    for role in ('art', 'sequence', 'camera'):
        b = Bundle(NP / 'source' / (role + '.bundle'), role)
        p = out / 'deps-cache' / role / b.id
        p.parent.mkdir(parents=True)
        shutil.copyfile(b.path, p)
        files[role] = p
    folder = out / 'deps'
    folder.mkdir()
    actor = NP / 'source/actor.bundle'

    def staged(label, chosen, known=None):
        try:
            dest, variant = scene_project(folder, actor, chosen, known)
        except Exception as e:  # noqa: BLE001
            results['deps.' + label] = {'error': SCRUB(f'{type(e).__name__}: {e}')}
            return None
        results['deps.' + label] = {'dest': SCRUB(str(dest)), 'variant': SCRUB(str(variant)),
                                    'files': tree(dest)}
        return dest

    camera_only = staged('camera_only', {'camera': files['camera']})
    staged('sequence', dict(files))
    staged('known', dict(files), NP)
    staged('again', {'camera': files['camera']})
    staged('wrong_name', {'camera': files['art']})
    if camera_only:
        st = Studio(MODEL, camera_only, out / 'camera-only')
        results['studio.camera_only'] = describe_studio(st)
        results['build.camera_only'] = build_case(st, dict(valid['cameras'], project=st.fp))


def check_library(results: dict, out: Path) -> None:
    from studio_dependencies import options, plan
    from studio_toolbox import Library, layout
    lib = Library(out / 'library')
    results['library.settings'] = SCRUB(lib.settings())
    # The default Toolbox folder depends on where the code is; use this machine's Toolbox.
    results['library.configure_first'] = SCRUB(attempt(lambda: lib.configure(str(TOOLBOX_HOME))))
    home = lib.settings()['home']
    for region in ('Bilibili', 'Japan'):
        r = attempt(lambda: lib.catalog(region))
        if 'ok' in r:
            r = {k: (digest(v) if k == 'rows' else v) for k, v in r['ok'].items()}
            r['count'] = len(lib.catalog(region)['rows'])
        results['library.catalog_' + region] = r
    results['library.catalog_bad_region'] = attempt(lambda: lib.catalog('Global'))
    results['library.deps'] = attempt(lambda: lib.dependencies('Bilibili', '205420', home))
    results['library.deps_stale_home'] = attempt(lambda: lib.dependencies('Bilibili', '205420', home + 'x'))
    results['library.deps_bad_id'] = attempt(lambda: lib.dependencies('Bilibili', '20x', home))
    results['library.configure_relative'] = attempt(lambda: lib.configure('relative/dir'))
    results['library.configure_missing'] = attempt(lambda: lib.configure(str(out)))
    results['library.configure'] = attempt(lambda: lib.configure(home))
    model_sha = sha((MODEL / 'source/model.bundle').read_bytes())
    results['library.prepare_sample'] = attempt(lambda: lib.prepare(
        MODEL / 'source/model.bundle', 'Bilibili', '205420', model_sha, out / 'library-folder'))
    data = layout(home)[1] / 'Bilibili'
    results['deps.options'] = attempt(lambda: options(data, '205420'))
    results['deps.plan'] = attempt(lambda: plan(data, '205420', {'camera': '668', 'sequence': '205420'}))
    results['deps.plan_motion_only'] = attempt(lambda: plan(data, '205420', {'motion': '668'}))
    results['deps.plan_bad_id'] = attempt(lambda: plan(data, '205420', {'camera': 'x'}))


def check_extra_models(results: dict, out: Path) -> None:
    """Open every Toolbox model project and build one draft per edit kind."""
    from PIL import Image
    from visual_studio import Studio
    for project in sorted(TOOLBOX_PROJECTS.glob('*/*/*/project')):
        label = project.parts[-4] + '-' + project.parts[-3]
        st = Studio(project, None, out / 'extra' / label)
        results[f'extra.{label}.studio'] = describe_studio(st)
        parts = st.pose_data['parts']
        cases = {}
        free = next((p for p in parts if not p['lock']), None)
        if free:
            cases['hidden'] = {'hidden': {free['name']: True}}
        if st.mask_groups:
            cases['masked'] = {'masked': {sorted(st.mask_groups)[0]: True}}
        skin = next((p for p in parts if p['inherit'] and not p['lock']), None)
        if skin:
            left, top, width, height = skin['crop']
            with Image.open(st.textures[skin['tex']][0]) as im:
                crop = im.convert('RGBA').crop((left, top, left + width, top + height))
            cases['skins'] = {'skins': {skin['name']: {'png': png_b64(crop), 'wide': 1.2, 'high': 0.9}}}
        for clip in sorted(st.mapping['animations']):
            channels = st.clip(clip)['channels']
            tok = next((k for k in sorted(channels) if not channels[k]['whole']), None)
            if tok:
                cases['keys'] = {'keys': {clip: {tok: {'0': channels[tok]['values'][0] + 1}}}}
                break
        for name, sections in cases.items():
            d = dict(st.empty(), **sections)
            results[f'extra.{label}.validate.{name}'] = attempt(lambda: st.validate(d))
            results[f'extra.{label}.build.{name}'] = build_case(st, d)


def key_list_drafts(st, clip: str) -> tuple[dict, dict]:
    """Key edits of clip that replace whole key lists (insert, delete and move keys), as
    valid and invalid {'keys': ...} sections, built from st's own data. The valid cases
    edit different bones, so they can also go into one draft."""
    info = st.clip(clip)
    rate, chans = info['sampleRate'], info['channels']
    tracks = info['tracks']
    used = set()

    def pick(storage, kind, test=lambda ts: True, combined=False):
        """The channel that moves most among those that pass, so that edits show."""
        tok = min((t for t in chans
                   if chans[t]['storage'] == storage and not chans[t]['whole']
                   and t.split('/')[1] == kind and t.split('/')[2] in ('value', 'x')
                   and t.split('/')[0] not in used
                   and (not combined or kind in tracks[t.split('/')[0]])
                   and test(chans[t]['times'])),
                  key=lambda t: (min(chans[t]['values']) - max(chans[t]['values']), t))
        used.add(tok.split('/')[0])
        return tok

    def pairs(tok):
        return [[t, v] for t, v in zip(chans[tok]['times'], chans[tok]['values'])]

    def wide(ts):
        """Index of the first two neighbouring keys at least 2 frames apart, or None."""
        return next((i for i in range(len(ts) - 1) if (ts[i + 1] - ts[i]) * rate >= 2), None)

    def inserted(tok, lift):
        """tok's keys with one more key at the middle frame of the first wide gap."""
        p = pairs(tok)
        i = wide(chans[tok]['times'])
        (a, va), (b, vb) = p[i], p[i + 1]
        t = round((a + b) / 2 * rate) / rate
        return p[:i + 1] + [[t, va + (vb - va) * (t - a) / (b - a) + lift]] + p[i + 1:]

    def thinned(tok):
        """tok's first, middle and last keys: key 1 and others deleted."""
        p = pairs(tok)
        return [p[0], p[len(p) // 2], p[-1]]

    def movable(ts):
        return next((i for i in range(1, len(ts) - 1)
                     if (ts[i] - ts[i - 1]) * rate >= 2 and (ts[i + 1] - ts[i]) * rate >= 3), None)

    one = pick('streamed', 'rotate', lambda ts: len(ts) == 2)
    many = pick('streamed', 'rotate', lambda ts: len(ts) >= 5)
    moved = pick('streamed', 'rotate', lambda ts: movable(ts) is not None)
    dense = pick('dense', 'rotate', lambda ts: wide(ts) is not None)
    shift = pick('streamed', 'translate', lambda ts: wide(ts) is not None, combined=True)
    mixed = pick('streamed', 'translate', lambda ts: len(ts) >= 5, combined=True)
    whole = next(t for t in sorted(chans) if chans[t]['whole'])

    m = pairs(moved)
    i = movable(chans[moved]['times'])
    m[i] = [(round(m[i][0] * rate) + 1) / rate, m[i][1] + 5]  # one frame later, and higher
    y = mixed.replace('/x', '/y')
    valid = {
        'insert_streamed': {one: inserted(one, 25)},
        'delete_streamed': {many: thinned(many)},
        'move_streamed': {moved: m},
        'insert_dense': {dense: inserted(dense, 10)},
        'combined_x_only': {shift: inserted(shift, 15)},
        'combined_x_list_y_numbered': {mixed: thinned(mixed),
                                       y: {'1': chans[y]['values'][1] + 4}},
    }
    ins = inserted(one, 25)
    (a, va), (t, v), (b, vb) = ins
    locked = next(tok for tok in sorted(st.mapping['animations'][clip]['channels'])
                  if tok.split('/')[0] in st.locked_bones)
    invalid = {
        'off_frame': {one: [[a, va], [t + 0.5 / rate, v], [b, vb]]},
        'first_moved': {one: [[a + 1 / rate, va], [t, v], [b, vb]]},
        'last_moved': {one: [[a, va], [t, v], [(round(b * rate) - 1) / rate, vb]]},
        'unordered': {one: [[a, va], [t + 1 / rate, v], [t, v], [b, vb]]},
        'duplicate_frame': {one: [[a, va], [t, v], [t, v], [b, vb]]},
        'bad_value': {one: [[a, va], [t, str(v)], [b, vb]]},
        'bad_pair': {one: [[a, va], [t, v, 0], [b, vb]]},
        'single_key': {one: [[a, va]]},
        'whole_channel': {whole: [[time, value + 1] for time, value in pairs(whole)]},
        'locked_bone': {locked: [[0, 0], [info['duration'], 0]]},
    }
    return ({k: {'keys': {clip: e}} for k, e in valid.items()},
            {k: {'keys': {clip: e}} for k, e in invalid.items()})


def check_key_lists(results: dict, code: Path, out: Path) -> None:
    """Drafts that insert, delete and move bone keys. All valid cases go into one build,
    which model-export then exports again: the edited channels must follow the draft's
    keys, and every other channel must come out as in an export of the original bundle."""
    from visual_studio import Studio, getkeys
    from analysis.spine_bridge.common import sample_times, timeline_value  # path set by contract
    clip = 'wait'
    work = out / 'key-lists'
    st = Studio(MODEL, None, work / 'studio')
    valid, invalid = key_list_drafts(st, clip)
    for group in (valid, invalid):
        for name, sections in group.items():
            d = dict(copy.deepcopy(st.empty()), **sections)
            results['keylists.validate.' + name] = attempt(lambda: st.validate(d))
    edits = {tok: e for v in valid.values() for tok, e in v['keys'][clip].items()}
    d = dict(copy.deepcopy(st.empty()), keys={clip: edits})
    results['keylists.draft'] = digest(edits)
    results['keylists.build'] = build_case(st, d)
    results['keylists.save'] = attempt(lambda: st.save(copy.deepcopy(d)))
    results['keylists.reopen'] = Studio(MODEL, None, work / 'studio').draft() == d
    bundle = next(st.output.glob('build-*/Servants/*'))
    source_export = out / 'cli-process/model-project'
    if not source_export.exists():
        run_python(code / 'battle_assets.py', 'model-export', MODEL / 'source/model.bundle',
                   source_export, cwd=work)
    r = run_python(code / 'battle_assets.py', 'model-export', bundle, work / 'export', cwd=work)
    before = json.loads((source_export / 'editable/character.json').read_text('utf8'))
    after = json.loads((work / 'export/editable/character.json').read_text('utf8'))

    def expected(tok):
        ed = edits.get(tok)
        if isinstance(ed, list):
            return [{'time': t, 'value': v} for t, v in ed], 'value', 0
        ls, f, default = getkeys(st.doc, clip, tok)
        if isinstance(ed, dict):
            ls = [dict(k, **{f: ed[str(i)]}) if str(i) in ed else k for i, k in enumerate(ls)]
        return ls, f, default

    def error(a, b, times):
        return max(abs(timeline_value(a[0], t, a[1], a[2]) - timeline_value(b[0], t, b[1], b[2]))
                   for t in times)

    times = sample_times(st.mapping['animations'][clip]['duration'], st.mapping['samplingFps'])
    bones = {tok.split('/')[0] for tok in edits}
    report = {'export': r['code'], 'edited': {}, 'neighbours': {}, 'changed_elsewhere': []}
    for tok in sorted(st.mapping['animations'][clip]['channels']):
        if tok.split('/')[0] in bones:
            e = round(error(getkeys(after, clip, tok), expected(tok), times), 4)
            if tok in edits:  # and how far the edit moved the curve, to show it is not empty
                report['edited'][tok] = [e, round(error(expected(tok), getkeys(st.doc, clip, tok), times), 4)]
            else:
                report['neighbours'][tok] = e
    for name, a in before['animations'].items():
        for b, ts in a['bones'].items():
            for kind, keys in ts.items():
                if not (name == clip and b in bones) and after['animations'][name]['bones'][b][kind] != keys:
                    report['changed_elsewhere'].append(f'{name}/{b}/{kind}')
    report['ok'] = (r['code'] == 0 and not report['changed_elsewhere']
                    and all(e < 1e-3 and size > 0.01 for e, size in report['edited'].values())
                    and all(e < 1e-3 for e in report['neighbours'].values()))
    results['keylists.export_again'] = report


class Server:
    """visual_studio.py in a child process, as the launchers start it."""

    def __init__(self, code: Path, out: Path, label: str, *args):
        self.info = out / f'{label}-url.txt'
        self.log = out / f'{label}-server.log'
        # Use this machine's Toolbox whatever the code's default Toolbox folder is.
        settings = out / (label + '-library') / 'Toolbox资源库/settings.json'
        settings.parent.mkdir(parents=True)
        settings.write_text(json.dumps({'home': str(TOOLBOX_HOME)}, ensure_ascii=False), 'utf8')
        with self.log.open('w', encoding='utf8') as log:
            self.proc = subprocess.Popen(
                [sys.executable, '-B', '-X', 'utf8', str(code / 'visual_studio.py'), '--model', str(MODEL),
                 '--output', str(out / label), '--library-base', str(out / (label + '-library')),
                 '--info-file', str(self.info), *map(str, args)],
                cwd=out, stdout=log, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
        deadline = time.monotonic() + 180
        while not (self.info.is_file() and self.info.stat().st_size):
            if self.proc.poll() is not None or time.monotonic() > deadline:
                self.close()
                raise RuntimeError('server did not start: ' + self.log.read_text('utf8'))
            time.sleep(0.2)
        self.url = self.info.read_text('utf8').strip()
        self.origin = re.match(r'http://127\.0\.0\.1:\d+', self.url)[0]
        self.post = {'Origin': self.origin, 'Content-Type': 'application/json'}

    def call(self, route, body=None, headers=None, base=None):
        data = None if body is None else body if isinstance(body, bytes) else json.dumps(body).encode('utf8')
        req = urllib.request.Request((base or self.url) + route, data=data)
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=20)


SECURITY_HEADERS = ('Cache-Control', 'X-Content-Type-Options', 'Referrer-Policy', 'Content-Security-Policy')


def check_http(results: dict, code: Path, out: Path, valid: dict, invalid: dict) -> None:
    server = Server(code, out, 'http', '--np', NP)
    try:
        def record(label, route, body=None, headers=None, base=None):
            status, hdrs, raw = server.call(route, body, headers, base)
            entry = {'status': status, 'type': hdrs.get('Content-Type'), 'etag': hdrs.get('ETag'),
                     'headers': {k: hdrs.get(k) for k in SECURITY_HEADERS}}
            if (hdrs.get('Content-Type') or '').startswith('application/json'):
                data = SCRUB(json.loads(raw))
                entry['body'] = data if len(raw) < 2000 else digest(data)
            else:
                entry['sha'] = sha(raw)
            results['http.' + label] = entry
            return status, raw

        for name in ('', 'app.js', 'render.js', 'part_author.js', 'library.js', 'style.css'):
            record('static.' + (name or 'index'), name)
        info = json.loads(server.call('info')[2])
        texture = sorted(k for k in info['textures'] if k[0] == 'm')[0]
        home = json.loads(server.call('library-settings')[2])['home']
        for route in ('ping', 'info', 'draft', 'pose', 'mesh?id=' + BODY_MESH, 'clip?id=wait', 'cutin',
                      'image?id=' + texture, 'library-settings', 'library-catalog?id=Bilibili',
                      'nope', 'mesh?id=0', 'clip?id=no-such-clip'):
            record('get.' + route, route)
        token = server.url.rstrip('/').rsplit('/', 1)[1]
        record('get.bad_token', 'info', base=server.url.replace(token, 'x' * 24))
        record('get.bad_host', 'info', headers={'Host': 'localhost:' + server.origin.rsplit(':', 1)[1]})

        post = server.post
        record('post.validate_ok', 'validate', valid['all'], post)
        record('post.validate_bad', 'validate', invalid['hidden_locked'], post)
        record('post.no_origin', 'validate', valid['keys'], {'Content-Type': 'application/json'})
        record('post.text_plain', 'validate', valid['keys'], {'Origin': server.origin, 'Content-Type': 'text/plain'})
        record('post.unknown_route', 'nope', valid['keys'], post)
        record('post.empty_body', 'validate', b'', post)
        tag = server.call('draft')[1].get('ETag')
        record('post.save_keys', 'save', valid['keys'], post | {'If-Match': tag})
        record('post.save_stale', 'save', valid['props'], post | {'If-Match': tag})
        record('post.save_untagged', 'save', valid['props'], post)
        tag = server.call('draft')[1].get('ETag')
        record('post.save_real', 'save', valid['marks_opacity_all'], post | {'If-Match': tag})
        record('post.save_untagged_opacity', 'save', valid['keys'], post)
        record('get.draft_after_saves', 'draft')
        status, raw = record('post.build', 'build', valid['tex_actor'], post)
        if status == 200:
            results['http.post.build.files'] = tree(json.loads(raw)['output'], skip=('inputs',))
        record('post.build_invalid', 'build', invalid['hidden_locked'], post)
        record('post.library_deps', 'library-deps', {'region': 'Bilibili', 'id': '205420', 'home': home}, post)
        record('post.library_settings_bad', 'library-settings', {'home': 'relative'}, post)
        saved = next((out / 'http').glob('*/studio-v4-surface/draft.json'))
    finally:
        server.close()

    seeded = Server(code, out, 'seeded', '--model-only', '--seed-actor-draft', saved)
    try:
        status, hdrs, raw = seeded.call('draft')
        results['http.seeded.draft'] = {'status': status, 'draft': digest(SCRUB(json.loads(raw)))}
    finally:
        seeded.close()


# ---------------------------------------------------------------- record / compare


def record(code: Path, out: Path, drafts_dir: Path | None) -> int:
    code, out = code.resolve(), out.resolve()
    out.mkdir(parents=True)
    SCRUB.add(out, '<OUT>')
    SCRUB.add(code, '<CODE>')
    SCRUB.add(WORKSPACE, '<WS>')
    sys.path.insert(0, str(code))
    from visual_studio import Studio

    if drafts_dir:
        valid, invalid = load_drafts(drafts_dir.resolve())
    else:
        valid, invalid = make_drafts(Studio(MODEL, NP, out / 'draft-source'))
        save_drafts(out / 'drafts', valid, invalid)

    results = {}
    steps = [
        ('api', lambda: check_api(results)),
        ('cli_functions', lambda: check_cli_functions(results, out)),
        ('cli_processes', lambda: check_cli_processes(results, code, out)),
        ('studio', lambda: check_studio(results, out, valid, invalid)),
        ('studio_variants', lambda: check_studio_variants(results, out, valid, invalid)),
        ('library', lambda: check_library(results, out)),
        ('extra_models', lambda: check_extra_models(results, out)),
        ('key_lists', lambda: check_key_lists(results, code, out)),
        ('http', lambda: check_http(results, code, out, valid, invalid)),
    ]
    failures = 0
    with (out / 'errors.log').open('w', encoding='utf8') as errors:
        for name, step in steps:
            started = time.monotonic()
            try:
                step()
                status = 'ok'
            except Exception as e:  # noqa: BLE001 - keep recording the other sections
                failures += 1
                results['section_error.' + name] = SCRUB(f'{type(e).__name__}: {e}')
                errors.write(f'== {name}\n{traceback.format_exc()}\n')
                status = 'FAILED'
            print(f'{name:16} {status:7} {time.monotonic() - started:6.1f} s', flush=True)
    (out / 'results.json').write_text(
        json.dumps(results, ensure_ascii=False, indent=1, sort_keys=True), 'utf8')
    print(f'{len(results)} results in {out / "results.json"}')
    return 1 if failures else 0


MISSING = '<missing>'


def flatten(value, prefix=''):
    if isinstance(value, dict) and value:
        for k, v in value.items():
            yield from flatten(v, f'{prefix}/{k}' if prefix else k)
    elif isinstance(value, list) and value:
        for i, v in enumerate(value):
            yield from flatten(v, f'{prefix}[{i}]')
    else:
        yield prefix, value


def compare(a: Path, b: Path, ignore: list[str]) -> int:
    left = dict(flatten(json.loads((a / 'results.json').read_text('utf8'))))
    right = dict(flatten(json.loads((b / 'results.json').read_text('utf8'))))
    keys = sorted(left.keys() | right.keys())
    diffs = [k for k in keys if left.get(k, MISSING) != right.get(k, MISSING)
             and not k.startswith(tuple(ignore))]
    for k in diffs:
        print(k)
        for side, values in (('a', left), ('b', right)):
            print(f'  {side}: {str(values.get(k, MISSING))[:300]}')
    print(f'{len(diffs)} difference(s) among {len(keys)} values' + (f' (ignoring {ignore})' if ignore else ''))
    return 1 if diffs else 0


def main() -> int:
    if os.environ.get('PYTHONHASHSEED') != '0':
        # Set iteration order (e.g. bake_cutin's clip names) depends on the hash seed.
        # Fix it so two runs, and the servers they start, are comparable.
        env = dict(os.environ, PYTHONHASHSEED='0')
        return subprocess.run([sys.executable, *sys.argv], env=env).returncode
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    sub = parser.add_subparsers(dest='command', required=True)
    rec = sub.add_parser('record')
    rec.add_argument('code', type=Path)
    rec.add_argument('out', type=Path)
    rec.add_argument('--drafts', type=Path)
    cmp_ = sub.add_parser('compare')
    cmp_.add_argument('a', type=Path)
    cmp_.add_argument('b', type=Path)
    cmp_.add_argument('--ignore', nargs='*', default=[])
    args = parser.parse_args()
    if args.command == 'record':
        return record(args.code, args.out, args.drafts)
    return compare(args.a, args.b, args.ignore)


if __name__ == '__main__':
    sys.exit(main())
