"""Resolve region-local camera/NP candidates, stage only user-selected dependencies."""

import json, hashlib, tempfile, re, shutil
from pathlib import Path
from contract import Bundle, require, camera_slots, sha
from battle_assets import np_export, save


def rows(p):
    if not p.is_file():
        return []
    data = json.loads(p.read_bytes())
    data = next(iter(data.values()), []) if isinstance(data, dict) else data
    return [{k.lower(): v for k, v in row.items()} for row in data if isinstance(row, dict)]


def script(r):
    v = next((v for k, v in r.items() if k.startswith('script')), {})
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            v = {}
    return v if isinstance(v, dict) else {}


def index(r):
    entries = set()
    cat = r / 'AssetStorage.txt'
    cache = r / 'Download/Asset'
    prefixes = ('NoblePhantasm', 'NoblePhantasm/Sequence', 'Servants/Camera', 'Servants/Motion')
    rx = re.compile(r'(?:NoblePhantasm/(?:Sequence/)?|Servants/(?:Camera|Motion)/)[0-9]{1,12}')
    if cat.is_file():
        with cat.open(encoding='utf-8-sig') as f:
            for l in f:
                v = l.rstrip('\r\n').split(',')
                if len(v) > 4 and rx.fullmatch(v[4]):
                    entries.add(v[4])
    for pref in prefixes:
        d = cache / pref
        if d.is_dir():
            entries.update(
                pref + '/' + p.name
                for p in d.iterdir()
                if p.is_file() and re.fullmatch('[0-9]{1,12}', p.name)
            )
    return entries


def options(r, n):
    paths = index(r)
    master = {str(x.get('id')): x for x in rows(r / 'mstSvt.json') if str(x.get('type')) != '6'}
    base = n if n in master else n[:-2] + '00'
    sv = master.get(base, {})
    cam = str(script(sv).get('cameraActionId', ''))
    cam = cam if 'Servants/Camera/' + cam in paths else ''
    seqs = {}

    def add(x, label):
        x = str(x)
        if not re.fullmatch('[0-9]{1,12}', x):
            return
        if any(pre + x in paths for pre in ('NoblePhantasm/', 'NoblePhantasm/Sequence/')):
            seqs.setdefault(x, label)

    for row in rows(r / 'mstTreasureDevice.json'):
        if str(row.get('seqid')) != base and str(row.get('id', ''))[:-2] != base[:-2]:
            continue
        add(row.get('seqid'), '宝具记录：基础候选')
        for k, v in script(row).items():
            if re.fullmatch(r'(?:limitSeqId|randomSeqIds)(?:_\d+)?', k):
                for i in v if isinstance(v, list) else [v]:
                    add(i, '宝具记录：' + k)
    for v in paths:
        if v.startswith('NoblePhantasm/') and v.split('/')[-1][:-2] == base[:-2]:
            add(v.split('/')[-1], '同编号段候选，未确认触发')
    return {
        'base': base if sv else '',
        'camera': cam,
        'cameraEvidence': (
            'mstSvt ' + base + ' · cameraActionId' if cam else '未确认，可手动输入已知组号'
        ),
        'sequences': [
            {'id': x, 'label': seqs[x]}
            for x in sorted(seqs, key=lambda x: (x != n, x != base, int(x)))
        ],
    }


def plan(r, n, sel):
    require(isinstance(sel, dict) and set(sel) <= {'camera', 'sequence', 'motion'}, '镜头选项无效')
    require(
        all(isinstance(v, str) and re.fullmatch(r'[0-9]{1,12}', v) for v in sel.values()),
        '请输入有效资源编号',
    )
    require('camera' in sel or 'sequence' in sel, '至少选择一项镜头')
    require('motion' not in sel or 'camera' in sel, 'Motion 需要普通镜头')
    allowed = index(r)
    out = {}
    for role, prefix in [('camera', 'Servants/Camera/'), ('motion', 'Servants/Motion/')]:
        if role in sel:
            out[role] = prefix + sel[role]
    if 'sequence' in sel:
        num = sel['sequence']
        require(
            any(p + num in allowed for p in ('NoblePhantasm/', 'NoblePhantasm/Sequence/')),
            '本区服未收录所选宝具编号',
        )
        base = options(r, n)['base']
        for role, p in [('art', 'NoblePhantasm/'), ('sequence', 'NoblePhantasm/Sequence/')]:
            out[role] = p + (num if p + num in allowed else base)
    for p in out.values():
        require(p in allowed, '本区服缺少镜头依赖：' + p)
    return out


def project(folder, actor, files, known):
    dig = {'actor': hashlib.sha256(actor.read_bytes()).hexdigest()}
    for role, p in files.items():
        b = Bundle(p, role)
        require(b.id == p.name, '镜头资源内部编号不符：' + str(p))
        dig[role] = sha(b.raw)
    key = sha(json.dumps(dig, sort_keys=True).encode())
    variant = folder / ('scene-' + key)
    variant.mkdir(exist_ok=True)
    if known and json.loads((known / 'sources.json').read_bytes()) == dig:
        return known, variant
    dest = variant / 'scene'
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=variant) as tmp:
            stage = Path(tmp) / 'scene'
            if 'sequence' in files:
                np_export(stage, files['art'], files['sequence'], files.get('camera'), actor)
            else:
                stage.mkdir()
                (stage / 'source').mkdir()
                (stage / 'images').mkdir()
                c = Bundle(files['camera'], 'camera')
                shutil.copyfile(files['camera'], stage / 'source/camera.bundle')
                save(
                    stage / 'edit.json',
                    {
                        'format': 'camera-only/1',
                        'events': {},
                        'cameraPositions': camera_slots(c),
                        'artTextures': {},
                        'duration': 0,
                    },
                )
                save(stage / 'sources.json', {k: v for k, v in dig.items() if k != 'motion'})
            if 'motion' in files:
                shutil.copyfile(files['motion'], stage / 'source/motion.bundle')
                (stage / 'sources.json').write_text(json.dumps(dig), 'utf8')
            stage.rename(dest)
    return dest, variant
