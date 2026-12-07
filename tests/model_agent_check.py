"""Verify the external Agent protocol with offline fixtures, real Chrome and Unity readback."""

import argparse
from base64 import b64encode
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys

from golden_master import Server

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'deps'))
from PIL import Image, ImageDraw


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('code', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    code, out = args.code.resolve(), args.out.resolve()
    sys.path.insert(0, str(code))
    from model_observe import Observation, pose_sample

    out.mkdir(parents=True, exist_ok=False)
    server = Server(code, out, 'editor')
    try:

        def get(route):
            status, _, raw = server.call(route)
            assert status == 200, raw
            return json.loads(raw)

        status, headers, guide = server.call('agent-guide')
        assert status == 200 and headers['Content-Type'] == 'text/plain; charset=utf-8'
        assert b'model-maker.proposal/v1' in guide
        alpha = Image.new('RGBA', (40, 40))
        draw = ImageDraw.Draw(alpha)
        draw.ellipse((4, 5, 36, 34), fill=(239, 150, 27, 255))
        draw.ellipse((12, 11, 26, 27), fill=(0, 0, 0, 0))
        draw.rectangle((17, 32, 20, 38), fill=(239, 150, 27, 255))
        raw = BytesIO()
        alpha.save(raw, 'PNG')
        pose = get('pose')
        originals = pose['parts']
        matrices = pose_sample(pose['bones'], get('clip?id=wait')['tracks'], 0)

        def visible_anchor(p):
            a, b, c, d, _, _ = matrices[p['anchor']]['world']
            return abs(a * d - b * c) > 0.5

        part = next(p for p in originals if not p['lock'] and visible_anchor(p))
        locked = next(p for p in originals if p['lock'])
        draft = get('draft')
        (out / 'fixture.json').write_text(
            json.dumps(
                {
                    'part': part['name'],
                    'locked': locked['name'],
                    'bone': part['anchor'],
                    'png': b64encode(raw.getvalue()).decode('ascii'),
                    'python': sys.executable,
                    'cli': str(code / 'model_observe.py'),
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
        subprocess.run(
            ['node', str(HERE / 'model_agent_check.cjs')],
            env=env,
            timeout=225,
            check=True,
        )
        assert get('draft') == draft
        assert not list((out / 'editor').rglob('build-*'))
        applied = json.loads((out / 'applied-draft.json').read_text('utf8'))
        pack = Observation(out / 'second.zip')
        prop = next(iter(applied['props']))
        assert len(applied['props'][prop]['tr']) > 6
        # Independent service test: edit an already-added attachment in a matching snapshot,
        # reject a forged/stale snapshot, and verify there is still no draft file write.
        view = pack.model['view']
        status, _, body = server.call(
            'observe',
            {
                'draft': applied,
                'view': view,
                'frame': b64encode(pack.frame()).decode('ascii'),
            },
            server.post,
        )
        assert status == 200, body[:200]
        amended_path = out / 'applied-observation.zip'
        amended_path.write_bytes(body)
        amended = Observation(amended_path)
        assert amended.parts[prop]['kind'] == 'attachment'
        proposal = amended.proposal(
            '调整之前新增的挂饰',
            [{'op': 'attachment.edit', 'part': prop, 'set': {'x': 77, 'angle': -8}}],
        )
        forged = {'draft': applied, 'proposal': {**proposal, 'snapshot': 'bad'}}
        assert server.call('proposal-preview', forged, server.post)[0] == 400
        assert (
            server.call(
                'proposal-preview', {'draft': draft, 'proposal': proposal}, server.post
            )[0]
            == 400
        )
        assert (
            server.call('proposal-preview', {'draft': applied, 'proposal': proposal})[0]
            == 400
        )
        status, _, body = server.call(
            'proposal-preview', {'draft': applied, 'proposal': proposal}, server.post
        )
        assert status == 200, body
        assert json.loads(body)['props'][prop]['x'] == 77
        assert get('draft') == draft
        assert not list((out / 'editor').rglob('build-*'))
        # Only this explicit test action builds; browser review/application never does.
        status, _, body = server.call('build', applied, server.post)
        assert status == 200, body
        built = json.loads(body)
        assert Path(built['output']).is_dir()
        assert get('draft') == draft
        (out / 'summary.json').write_text(
            json.dumps(
                {
                    'ok': True,
                    'checks': json.loads((out / 'browser.json').read_text('utf8'))[
                        'checks'
                    ],
                    'api': [
                        'existing attachment transform',
                        'forged snapshot rejected',
                        'stale draft rejected',
                        'origin check',
                        'no save or build on apply',
                    ],
                    'unityReadback': built,
                },
                ensure_ascii=False,
                indent=2,
            ),
            'utf8',
        )
    finally:
        server.close()


if __name__ == '__main__':
    main()
