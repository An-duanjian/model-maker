"""PNG alpha mesh browser + Unity readback; writes only to a new test output.

py -3.13 -B tests/png_mesh_check.py battle_assets tests/.output/png-mesh-run
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import traceback

from golden_master import MODEL, Server

HERE = Path(__file__).resolve().parent


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def readback(bundle_path, draft):
    from contract import Bundle
    from analysis.spine_bridge.common import PIXELS
    from PIL import Image

    bundle = Bundle(bundle_path, 'actor')
    objects = {
        kind: {obj.read().m_Name: obj for obj in bundle.of(kind)}
        for kind in ('Mesh', 'Texture2D')
    }
    reports = {}
    for key, prop in draft['props'].items():
        name = 'spine_prop_' + key
        mesh = objects['Mesh'][name].read_typetree()
        tex = objects['Texture2D'][name].read_typetree()
        data = mesh['m_VertexData']
        count = len(prop['uv']) // 2
        assert data['m_VertexCount'] == count and mesh['m_IndexFormat'] == 0
        assert (
            list(
                struct.unpack('<' + 'H' * len(prop['tr']), bytes(mesh['m_IndexBuffer']))
            )
            == prop['tr']
        )
        raw = bytes(data['m_DataSize'])
        stride = len(raw) // count
        assert stride in (20, 52) and len(raw) == stride * count
        angle = math.radians(prop['angle'])
        cos, sin = math.cos(angle) * prop['scale'], math.sin(angle) * prop['scale']
        for i in range(count):
            px, py = prop['xy'][2 * i : 2 * i + 2]
            u, v = prop['uv'][2 * i : 2 * i + 2]
            want = (
                (prop['depth'] if stride == 52 else 0),
                (prop['y'] + px * sin + py * cos) / PIXELS,
                -(prop['x'] + px * cos - py * sin) / PIXELS,
                u,
                1 - v,
            )
            actual = struct.unpack_from('<5f', raw, stride * i)
            assert all(
                math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-7)
                for a, b in zip(actual, want)
            ), (key, i, actual, want)
        with Image.open(io.BytesIO(base64.b64decode(prop['png']))) as im:
            rgba = im.convert('RGBA').transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        assert rgba.size == (tex['m_Width'], tex['m_Height'])
        assert rgba.tobytes() == bytes(tex['image data'])
        reports[prop['label']] = {'vertices': count, 'triangles': len(prop['tr']) // 3}
    assert len(reports) == 3
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('code', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    code, out = args.code.resolve(), args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    report, server = {'ok': False}, None
    try:
        assert sys.version_info[:2] == (3, 13), 'Use py -3.13 -B'
        sources = [
            code / 'studio-v4' / f for f in ('part_author.js', 'app.js', 'render.js')
        ]
        sources += [
            HERE / f
            for f in ('png_mesh_check.py', 'png_mesh_check.cjs', 'png_mesh_unit.cjs')
        ]
        report['testedFiles'] = {str(p): digest(p) for p in sources}
        sample = [
            MODEL / p
            for p in ('source/model.bundle', 'mapping.json', 'editable/character.json')
        ]
        original = {str(p): digest(p) for p in sample}
        unit = subprocess.check_output(
            ['node', str(HERE / 'png_mesh_unit.cjs')], timeout=60
        )
        report['unit'] = json.loads(unit)
        server = Server(code, out, 'editor', '--model-only')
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
        result = subprocess.run(
            ['node', str(HERE / 'png_mesh_check.cjs')], env=env, timeout=240
        )
        browser = report['browser'] = json.loads(
            (out / 'browser.json').read_text('utf8')
        )
        assert result.returncode == 0 and browser['ok'], browser.get('failure')
        status, _, body = server.call('draft')
        assert status == 200
        bundle = Path(browser['candidate']).resolve()
        assert bundle.is_relative_to(out)
        sys.path.insert(0, str(code))
        report['unityReadback'] = readback(bundle, json.loads(body))
        assert original == {str(p): digest(p) for p in sample}, 'Sample model changed'
        report['sampleUnchanged'] = True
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
