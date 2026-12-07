"""Pose regression: real UI, contract rejection and two independent bundle readbacks.

py -3.13 -B tests/pose_check.py battle_assets tests/.output/pose-run
Optional: --model PATH --chrome EXE --playwright PATH --node EXE
No software packaging; every generated file stays in the new output directory.
"""

from __future__ import annotations
import argparse
import copy
import json
import hashlib
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import traceback
from urllib import error, request

HERE = Path(__file__).resolve().parent


def write(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), 'utf8')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('code', type=Path)
    p.add_argument('out', type=Path)
    p.add_argument(
        '--model',
        type=Path,
        default=Path(
            os.environ.get('FGO_SAMPLES', str(HERE.parents[1] / 'analysis/battle-asset-contract'))
        )
        / 'model-205420',
    )
    p.add_argument(
        '--chrome',
        default=os.environ.get('CHROME', 'C:/Program Files/Google/Chrome/Application/chrome.exe'),
    )
    p.add_argument(
        '--playwright',
        default=os.environ.get(
            'PLAYWRIGHT_CORE',
            str(HERE.parents[1] / 'canvas-preview-plugin/node_modules/playwright-core'),
        ),
    )
    p.add_argument('--node', default='node')
    a = p.parse_args()
    a.code = a.code.resolve()
    a.out = a.out.resolve()
    a.model = a.model.resolve()
    a.out.mkdir(parents=True, exist_ok=False)
    summary = {'checks': {}, 'readback': {}, 'failures': [], 'requiredGroups': []}
    proc = None
    log = None
    try:
        assert sys.version_info[:2] == (3, 13), 'Use py -3.13 -B'
        assert Path(a.chrome).is_file(), 'Chrome missing'
        assert Path(a.playwright).is_dir(), 'Playwright missing'
        assert shutil.which(a.node), 'Node missing'
        sys.path.insert(0, str(a.code))
        from visual_studio import Studio
        from analysis.spine_bridge.project import export_project
        from animation_assertions import roundtrip_report, synthetic_storage_report

        st = Studio(a.model, None, a.out / 'validation')
        clip = st.clip('wait')
        ch = clip['channels']
        cfg = json.loads((HERE / 'fixtures/pose_cases.json').read_text('utf8'))
        summary['requiredGroups'] = cfg['requiredGroups']
        candidates = sorted(
            {k.split('/')[0] for k in ch},
            key=lambda b: (
                sum(
                    len(ch.get(b + '/' + k, {}).get('times', []))
                    for k in ['rotate/value', 'translate/x', 'translate/y']
                ),
                b,
            ),
        )
        sparse = next(
            b
            for b in candidates
            if all(
                b + '/' + k in ch
                and ch[b + '/' + k]['storage'] == 'streamed'
                and ch[b + '/' + k]['storage'] == 'streamed'
                and not ch[b + '/' + k]['whole']
                and len(ch[b + '/' + k]['times']) == 2
                for k in ['rotate/value', 'translate/x', 'translate/y']
            )
        )
        if cfg['preferredSparseBone'] in candidates:
            b = cfg['preferredSparseBone']
            if all(
                b + '/' + k in ch
                and not ch[b + '/' + k]['whole']
                and len(ch[b + '/' + k]['times']) == 2
                for k in ['rotate/value', 'translate/x', 'translate/y']
            ):
                sparse = b
        dense = next(
            k
            for k in sorted(ch)
            if ch[k]['storage'] == 'dense' and not ch[k]['whole'] and '/rotate/' in k
        )
        whole = next(
            k for k in sorted(ch) if ch[k]['whole'] and ('/rotate/' in k or '/translate/' in k)
        )
        fixture = {
            'bone': sparse,
            'dense': dense,
            'whole': whole,
            'clip': clip,
            'pose': st.pose(),
            'empty': st.empty(),
            'source': st.man['sourceSha256'],
            'config': cfg,
        }
        write(a.out / 'fixture-report.json', fixture)
        summary['head'] = subprocess.check_output(
            ['git', 'rev-parse', 'HEAD'], cwd=a.code, text=True
        ).strip()
        summary['source'] = fixture['source']
        evidence_files = [
            a.code / 'studio-v4/app.js',
            a.code / 'studio-v4/edit_transaction.js',
            HERE / 'pose_check.py',
            HERE / 'pose_check.cjs',
            HERE / 'animation_assertions.py',
            HERE / 'fixtures/pose_cases.json',
            HERE / 'golden_master.py',
        ]
        summary['implementationSha256'] = hashlib.sha256(
            b''.join(p.read_bytes() for p in evidence_files)
        ).hexdigest()
        # HTTP server launched exactly against --model (never relies on gm's global model).
        urlfile = a.out / 'url.txt'
        log = (a.out / 'server.log').open('w', encoding='utf8')
        proc = subprocess.Popen(
            [
                sys.executable,
                '-B',
                '-X',
                'utf8',
                str(a.code / 'visual_studio.py'),
                '--model',
                str(a.model),
                '--model-only',
                '--output',
                str(a.out / 'editor'),
                '--info-file',
                str(urlfile),
            ],
            cwd=a.out,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        deadline = time.monotonic() + 120
        while not (urlfile.exists() and urlfile.stat().st_size):
            assert proc.poll() is None and time.monotonic() < deadline, 'Server startup failed'
            time.sleep(0.1)
        env = dict(
            os.environ,
            EDITOR_URL=urlfile.read_text('utf8').strip(),
            OUT_DIR=str(a.out),
            CHROME=a.chrome,
            PLAYWRIGHT_CORE=a.playwright,
        )
        ui = subprocess.run([a.node, str(HERE / 'pose_check.cjs')], env=env, timeout=900)
        report = json.loads((a.out / 'browser.json').read_text('utf8'))
        summary['checks'].update(report['checks'])
        summary['browserErrors'] = report['errors']
        summary['environment'] = {'python': sys.version, **report.get('environment', {})}
        if ui.returncode or report['errors']:
            summary['failures'].append('browser')
        # Negative requests must leave the saved file unchanged, even for manual API access.
        tok = sparse + '/rotate/value'
        times = ch[tok]['times']
        vals = ch[tok]['values']
        mid = math.floor(clip['duration'] / 2 * clip['sampleRate'] + 0.5) / clip['sampleRate']
        good = [[times[0], vals[0]], [mid, vals[0] + 5], [times[-1], vals[-1]]]
        invalid = {
            'off_frame': [
                [times[0], vals[0]],
                [mid + 0.5 / clip['sampleRate'], 2],
                [times[-1], vals[-1]],
            ],
            'unordered': [good[0], good[2], good[1]],
            'duplicate': [good[0], good[1], good[1], good[2]],
            'first_moved': [[times[0] + 1 / clip['sampleRate'], vals[0]], *good[1:]],
            'last_moved': [*good[:-1], [times[-1] - 1 / clip['sampleRate'], vals[-1]]],
            'nan': [[times[0], vals[0]], [mid, float('nan')], [times[-1], vals[-1]]],
        }
        origin = env['EDITOR_URL'].split('/', 3)[:3]
        origin = '/'.join(origin)

        def call(route, doc=None, tag=None):
            headers = {'Origin': origin, 'Content-Type': 'application/json'}
            if tag:
                headers['If-Match'] = tag
            req = request.Request(
                env['EDITOR_URL'] + route,
                data=json.dumps(doc).encode() if doc is not None else None,
                headers=headers,
            )
            try:
                with request.urlopen(req, timeout=180) as r:
                    return r.status, r.headers, r.read()
            except error.HTTPError as e:
                return e.code, e.headers, e.read()

        base = st.empty()
        _, hdr, before = call('draft')
        tag = hdr['ETag']
        negative = {}
        for label, ed in invalid.items():
            d = copy.deepcopy(base)
            d['keys'] = {'wait': {tok: ed}}
            status, _, body = call('save', d, tag)
            negative[label] = status == 400 and call('draft')[2] == before
        # Existing mapping lock and Studio's additional protected-bone lock must both apply.
        locked = next(
            k for k, v in st.mapping['animations']['wait']['channels'].items() if not v['editable']
        )
        d = copy.deepcopy(base)
        d['keys'] = {'wait': {locked: {'0': 5}}}
        negative['mapping_locked'] = call('save', d, tag)[0] == 400 and call('draft')[2] == before
        st.locked_bones.add(sparse)
        try:
            try:
                st.validate(dict(copy.deepcopy(base), keys={'wait': {tok: {'0': vals[0] + 1}}}))
            except ValueError:
                negative['protected_bone'] = True
            else:
                negative['protected_bone'] = False
        finally:
            st.locked_bones.discard(sparse)
        for label, ed in {
            'full_list': [[t, v + 1] for t, v in zip(ch[whole]['times'], ch[whole]['values'])],
            'unequal_offset': {'0': ch[whole]['values'][0] + 1},
        }.items():
            d = copy.deepcopy(base)
            d['keys'] = {'wait': {whole: ed}}
            negative['whole_' + label] = (
                call('save', d, tag)[0] == 400 and call('draft')[2] == before
            )
        storage = synthetic_storage_report()
        write(a.out / 'synthetic-storage.json', storage)
        summary['syntheticStorage'] = storage
        negative.update(storage['rejected'])
        summary['checks']['B02'] = {'ok': all(negative.values()), 'details': negative}
        summary['checks']['B01']['ok'] &= storage['ok']
        # Source is exported once and compared with each specific build returned by Studio.
        source_dir = a.out / 'source-export'
        export_project(source_dir, source=st.actor.path)
        source_doc = json.loads((source_dir / 'editable/character.json').read_text('utf8'))
        for name, draft in report['drafts'].items():
            case = a.out / ('roundtrip-' + name)
            case.mkdir()
            try:
                result = st.build(draft)
                write(case / 'build.json', result)
                bundle = Path(result['files']['actor'])
                export_project(case / 'export', source=bundle)
                doc = json.loads((case / 'export/editable/character.json').read_text('utf8'))
                check = roundtrip_report(st, draft, bundle, doc, source_doc)
                write(case / 'comparison.json', check)
                summary['readback'][name] = check
                print('readback', name, 'OK' if check['ok'] else 'FAIL', flush=True)
            except Exception:
                summary['readback'][name] = {'ok': False, 'error': traceback.format_exc()}
        summary['checks']['C01'] = {
            'ok': all(
                summary['readback'].get(k, {}).get('ok', False)
                for k in ['rotate-existing', 'rotate-insert']
            )
        }
        summary['checks']['C02'] = {
            'syntheticMixedStorage': storage['ok'],
            'ok': storage['ok']
            and all(
                summary['readback'].get(k, {}).get('ok', False)
                for k in ['move-xy', 'move-x', 'dense', 'whole']
            ),
        }
        summary['checks']['C03'] = {
            'ok': bool(summary['readback'])
            and all(
                r.get('ok', False) and r.get('sourceUnchanged') and not r.get('unexpectedChanges')
                for r in summary['readback'].values()
            )
        }
        for name in cfg['requiredGroups']:
            if not summary['checks'].get(name, {}).get('ok'):
                summary['failures'].append(name)
        if any(not r.get('ok') for r in summary['readback'].values()):
            summary['failures'].append('readback')
    except Exception:
        summary['failures'].append(traceback.format_exc())
    finally:
        if proc and proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=20)
        if log:
            log.close()
        summary['ok'] = not summary['failures'] and bool(summary['checks'])
        write(a.out / 'summary.json', summary)
    for name, result in summary['checks'].items():
        print('ok' if result.get('ok') else 'FAIL', name)
    for failure in summary['failures']:
        print(failure, file=sys.stderr)
    return 0 if summary['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
