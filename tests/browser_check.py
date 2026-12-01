"""Render the editor in headless Chrome and compare two copies of battle_assets.

    py -3.13 -B tests/browser_check.py record  <battle_assets dir> <out> --drafts <golden drafts dir>
    py -3.13 -B tests/browser_check.py compare <out a> <out b>

`record` opens the 205420 sample with the golden-master 'all' draft (so props,
skins, marks and hidden parts are on screen), visits every tab, the part author
and the model library, and saves screenshots plus the visible UI text.
`compare` reports any UI text difference and any screenshot pixel that changed.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import golden_master as gm  # noqa: E402

NODE_MODULES = Path(os.environ.get('FGO_DEVTOOLS', 'C:/temp/fgo-devtools')) / 'node/node_modules'
PLAYWRIGHT = gm.WORKSPACE / 'canvas-preview-plugin/node_modules/playwright-core'
CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe'


def record(code: Path, out: Path, drafts: Path) -> int:
    os.environ['PYTHONHASHSEED'] = '0'
    out = out.resolve()
    out.mkdir(parents=True)
    draft = json.loads((drafts / 'valid/all.json').read_text('utf8'))
    target = out / 'browser' / draft['project'][:16] / 'studio-v4-surface/draft.json'
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps(draft, ensure_ascii=False), 'utf8')
    server = gm.Server(code.resolve(), out, 'browser', '--np', gm.NP)
    try:
        env = dict(os.environ, EDITOR_URL=server.url, OUT_DIR=str(out), CHROME=CHROME,
                   PLAYWRIGHT_CORE=str(PLAYWRIGHT))
        r = subprocess.run(['node', str(HERE / 'browser_check.cjs')], env=env, timeout=600)
    finally:
        server.close()
    summary = json.loads((out / 'summary.json').read_text('utf8'))
    print('page errors:', summary.get('errors'))
    return r.returncode or (1 if summary.get('errors') else 0)


def compare(a: Path, b: Path) -> int:
    from PIL import Image, ImageChops
    left = dict(gm.flatten(json.loads((a / 'summary.json').read_text('utf8'))))
    right = dict(gm.flatten(json.loads((b / 'summary.json').read_text('utf8'))))
    problems = [f'text {k}: {left.get(k)!r} != {right.get(k)!r}'
                for k in sorted(left.keys() | right.keys()) if left.get(k) != right.get(k)]
    for png in sorted(a.glob('*.png')):
        with Image.open(png) as x, Image.open(b / png.name) as y:
            box = ImageChops.difference(x.convert('RGB'), y.convert('RGB')).getbbox()
        if box:
            problems.append(f'pixels {png.name}: changed inside {box}')
    print('\n'.join(problems) or 'UI text and all screenshots identical')
    return 1 if problems else 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    sub = parser.add_subparsers(dest='command', required=True)
    rec = sub.add_parser('record')
    rec.add_argument('code', type=Path)
    rec.add_argument('out', type=Path)
    rec.add_argument('--drafts', type=Path, required=True)
    cmp_ = sub.add_parser('compare')
    cmp_.add_argument('a', type=Path)
    cmp_.add_argument('b', type=Path)
    args = parser.parse_args()
    sys.exit(record(args.code, args.out, args.drafts) if args.command == 'record'
             else compare(args.a, args.b))
