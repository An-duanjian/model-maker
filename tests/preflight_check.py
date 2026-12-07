"""Validate structured export failures and navigation on a real local project.

py -3.13 -B tests/preflight_check.py battle_assets tests/.output/preflight-run
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import traceback

from golden_master import BODY_MESH, NP, Server

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('code', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    report, server = {'ok': False}, None
    try:
        code = args.code.resolve()
        files = [
            code / name
            for name in (
                'visual_studio.py',
                'studio_preflight.py',
                'studio_marks.py',
                'studio-v4/app.js',
                'studio-v4/edit_transaction.js',
                'studio-v4/index.html',
                'studio-v4/style.css',
            )
        ] + [Path(__file__).resolve(), HERE / 'preflight_check.cjs']
        report['testedFiles'] = {
            str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files
        }
        server = Server(code, out, 'editor', '--np', NP)

        def get(route):
            status, _, body = server.call(route)
            assert status == 200, (status, body)
            return json.loads(body)

        def preflight(d):
            status, _, body = server.call('preflight', d, server.post)
            assert status == 200, (status, body)
            return json.loads(body)

        clean = get('draft')
        mesh = get('mesh?id=' + BODY_MESH)
        clip = get('clip?id=wait')
        info = get('info')
        report['empty'] = preflight(clean)
        assert [i['code'] for i in report['empty']['issues']] == ['draft.empty']
        assert (
            preflight({**clean, 'project': 'other'})['issues'][0]['code']
            == 'draft.project'
        )
        assert (
            preflight({**clean, 'vertices': []})['issues'][0]['code']
            == 'draft.structure'
        )

        locked = mesh['locked'][0]
        editable = next(
            i for i in range(len(mesh['positions'])) if i not in mesh['locked']
        )
        clean_mesh = [v for v in mesh['positions'][editable]]
        clean_mesh[1] += 0.01
        valid = {**clean, 'vertices': {BODY_MESH: {str(editable): clean_mesh}}}
        assert preflight(valid) == {'ok': True, 'issues': [], 'omitted': 0}
        invalid = {
            **clean,
            'vertices': {BODY_MESH: {str(locked): mesh['positions'][locked]}},
        }
        simple = preflight(invalid)
        located = next(i for i in simple['issues'] if i['code'] == 'mesh.locked')
        assert located['target'] == {
            'mode': 'mesh',
            'asset': BODY_MESH,
            'vertex': str(locked),
        }
        d = copy.deepcopy(invalid)
        tok = next(iter(clip['channels']))
        event = next(iter(info['events']))
        d['keys']['wait'] = {tok: {'0': 1e20}}
        d['events'][event] = {'firetime': 'outside'}
        d['textures']['missing-atlas'] = ''
        d['props']['bad'] = {}
        problems = preflight(d)
        by = {i['code']: i for i in problems['issues']}
        assert by['bone.invalid']['target'] == {
            'mode': 'bone',
            'asset': tok,
            'clip': 'wait',
            'key': '0',
        }
        assert by['event.invalid']['target'] == {
            'mode': 'np',
            'asset': event,
            'field': 'firetime',
        }
        assert by['texture.invalid']['target']['asset'] == 'missing-atlas'
        assert by['prop.invalid']['target']['asset'] == 'bad'
        assert not problems['ok'] and problems['omitted'] == 0
        report['multi'] = problems
        status, _, body = server.call('validate', invalid, server.post)
        assert status == 400 and '非平面' in json.loads(body)['error']
        status, _, body = server.call('build', invalid, server.post)
        assert status == 400 and '非平面' in json.loads(body)['error']
        issues = preflight(
            {**clean, 'textures': {f'missing-{i}': '' for i in range(106)}}
        )
        assert len(issues['issues']) == 100 and issues['omitted'] == 6
        assert get('draft') == clean
        assert not list((out / 'editor').rglob('build-*'))
        (out / 'fixture.json').write_text(
            json.dumps(
                {
                    'invalid': invalid,
                    'valid': valid,
                    'target': located['target'],
                    'badBone': {**clean, 'keys': d['keys']},
                    'bone': by['bone.invalid']['target'],
                }
            ),
            'utf8',
        )
        env = dict(
            os.environ,
            EDITOR_URL=server.url,
            OUT_DIR=str(out),
            CHROME=os.environ.get(
                'CHROME', 'C:/Program Files/Google/Chrome/Application/chrome.exe'
            ),
            PLAYWRIGHT_CORE=os.environ.get(
                'PLAYWRIGHT_CORE',
                str(
                    HERE.parents[1]
                    / 'canvas-preview-plugin/node_modules/playwright-core'
                ),
            ),
        )
        run = subprocess.run(
            ['node', str(HERE / 'preflight_check.cjs')], env=env, timeout=120
        )
        report['browser'] = json.loads((out / 'browser.json').read_text('utf8'))
        assert run.returncode == 0 and report['browser']['ok'], report['browser']
        assert get('draft') == clean
        assert not list((out / 'editor').rglob('build-*'))
        report['ok'] = True
    except Exception:
        report['failure'] = traceback.format_exc()
        print(report['failure'], file=sys.stderr)
    finally:
        if server:
            server.close()
        (out / 'summary.json').write_text(
            json.dumps(report, ensure_ascii=False, indent=2), 'utf8'
        )
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
