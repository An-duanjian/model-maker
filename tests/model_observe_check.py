"""Check the read-only snapshot and SDK against the real local editor and Chrome."""

import argparse
from base64 import b64encode
from hashlib import sha256
from io import BytesIO
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

from golden_master import Server

HERE = Path(__file__).resolve().parent
# Project dependencies are local (this harness, not the stdlib-only client, needs Pillow).
sys.path.insert(0, str(HERE.parent / 'deps'))
from PIL import Image


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('code', type=Path)
    cli.add_argument('out', type=Path)
    args = cli.parse_args()
    code, out = args.code.resolve(), args.out.resolve()
    sys.path.insert(0, str(code))
    from model_observe import Observation

    out.mkdir(parents=True, exist_ok=False)
    server = Server(code, out, 'editor')
    try:

        def get(route):
            status, _, raw = server.call(route)
            assert status == 200, raw
            return json.loads(raw)

        raw_frame = BytesIO()
        Image.new('RGBA', (2, 2), (255, 0, 0, 180)).save(raw_frame, 'PNG')
        parts = get('pose')['parts']
        lock = next(p['name'] for p in parts if p['lock'])
        part = next(p['name'] for p in parts if not p['lock'])
        draft = get('draft')
        action = get('clip?id=wait')
        token, ch = next(
            (t, c) for t, c in action['channels'].items() if t.endswith('/rotate/value')
        )
        bone = token.split('/')[0]
        edit = {str(i): v + 23 for i, v in enumerate(ch['values'])}
        current = {**draft, 'hidden': {part: True}, 'keys': {'wait': {token: edit}}}
        sample_time = ch['times'][0]
        request = {
            'draft': current,
            'view': {'clip': 'wait', 'time': sample_time},
            'frame': b64encode(raw_frame.getvalue()).decode('ascii'),
        }
        assert server.call('observe')[0] == 404
        assert (
            server.call('observe', request, {'Content-Type': 'application/json'})[0]
            == 400
        )
        assert (
            server.call(
                'observe',
                {**request, 'view': {'clip': 'wait', 'time': '0'}},
                server.post,
            )[0]
            == 400
        )
        status, headers, archive = server.call('observe', request, server.post)
        assert status == 200 and headers['Content-Type'] == 'application/zip', archive[
            :200
        ]
        path = out / 'api-observation.zip'
        path.write_bytes(archive)
        pack = Observation(path)
        assert headers['X-Model-Observation'] == pack.model['snapshot']
        assert pack.parts[lock]['lock'] and not pack.parts[lock]['canHide']
        assert pack.parts[part]['canHide'] and not pack.parts[part]['visible']
        assert pack.model['view'] == request['view']
        info = get('info')
        assert pack.model['capabilities'] == info['capabilities']
        assert pack.model['tool'] == info['tool']
        assert pack.model['tool']['proposal'] == 'model-maker.proposal/v1'
        assert pack.parts[part]['renderer'] and pack.parts[part]['material']
        with ZipFile(path) as z:
            assert all(not n.startswith('/') and '..' not in n for n in z.namelist())
            assert not any(n.startswith(('draft', 'textures')) for n in z.namelist())
            reference_files = [n for n in z.namelist() if n.startswith('sources/')]
            assert reference_files
            for name in reference_files:
                folder, variant, filename = name.split('/')
                assert variant in ('base', 'game') and filename.endswith('.json')
                assert filename[:-5].isdecimal()
                reference = json.loads(z.read(name))
                assert 'tracks' in reference and 'duration' in reference
        with Image.open(BytesIO(pack.thumbnail(part))) as im:
            assert im.format == 'PNG' and im.mode == 'RGBA' and max(im.size) <= 256
            assert im.getchannel('A').getbbox()
        tracks = pack.action('wait')['tracks']
        assert math.isclose(tracks[bone]['rotate'][0]['value'], ch['values'][0] + 23)
        mats = pack.sample('wait', sample_time, bone)['bones'][bone]
        assert all(
            len(mats[k]) == 6 and all(map(math.isfinite, mats[k]))
            for k in ('local', 'world')
        )
        try:
            pack.sample('wait', -1)
        except ValueError:
            pass
        else:
            raise AssertionError('negative time accepted')
        result = subprocess.check_output(
            [
                sys.executable,
                '-B',
                '-X',
                'utf8',
                str(code / 'model_observe.py'),
                str(path),
                'sample',
                'wait',
                str(sample_time),
                '--bone',
                bone,
            ],
        )
        assert json.loads(result)['bones'][bone] == mats
        assert get('draft') == draft
        env = dict(
            os.environ,
            EDITOR_URL=server.url,
            OUT_DIR=str(out),
            OBSERVE_FIXTURE=json.dumps({'part': part}),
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
        subprocess.run(
            ['node', str(HERE / 'model_observe_check.cjs')],
            env=env,
            timeout=120,
            check=True,
        )
        browser = Observation(out / 'browser-observation.zip')
        assert not browser.parts[part]['visible'] and browser.parts[part]['hidden']
        assert browser.model['snapshot'] != pack.model['snapshot']
        with Image.open(BytesIO(browser.frame())) as im:
            assert im.size == (600, 600) and im.getchannel('A').getbbox()
        (out / 'view.png').write_bytes(browser.frame())
        assert get('draft') == draft
        assert not list((out / 'editor').rglob('build-*'))
        (out / 'summary.json').write_text(
            json.dumps(
                {
                    'ok': True,
                    'parts': len(browser.parts),
                    'clips': len(browser.clips),
                    'browserFrameSHA256': sha256(browser.frame()).hexdigest(),
                    'checks': [
                        'immutable offline observation',
                        'writable vs locked part',
                        'draft value affects action tracks',
                        'browser capture of unsaved hide',
                        'nonempty rendered frame',
                        'build and saved draft untouched',
                    ],
                },
                indent=2,
            ),
            'utf8',
        )
    finally:
        server.close()


if __name__ == '__main__':
    main()
