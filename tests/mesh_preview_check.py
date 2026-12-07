"""Dense mesh interaction regression; no downloads or software packaging.

py -3.13 -B tests/mesh_preview_check.py battle_assets tests/.output/mesh-run --model <project> [--model <project>]
Writes editor drafts only under a new test output directory.
"""

from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback

HERE = Path(__file__).resolve().parent


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('code', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--model', type=Path, action='append', required=True)
    args = parser.parse_args()
    code, out = args.code.resolve(), args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    report = {'models': [], 'failures': []}
    sources = [
        code / 'studio-v4/app.js',
        code / 'studio-v4/edit_transaction.js',
        code / 'studio-v4/render.js',
        HERE / 'mesh_preview_check.py',
        HERE / 'mesh_preview_check.cjs',
    ]
    report['testedFiles'] = {str(p.relative_to(HERE.parent)): digest(p) for p in sources}
    try:
        assert sys.version_info[:2] == (3, 13), 'Use py -3.13 -B'
        for i, model in enumerate(args.model):
            model = model.resolve()
            files = [
                model / p
                for p in (
                    'source/model.bundle',
                    'source-manifest.json',
                    'mapping.json',
                    'editable/character.json',
                )
            ]
            before = {str(p): digest(p) for p in files}
            work = out / str(i)
            work.mkdir()
            urlfile = work / 'url.txt'
            with (work / 'server.log').open('w', encoding='utf8') as log:
                server = subprocess.Popen(
                    [
                        sys.executable,
                        '-B',
                        '-X',
                        'utf8',
                        str(code / 'visual_studio.py'),
                        '--model',
                        str(model),
                        '--model-only',
                        '--region',
                        'Japan',
                        '--output',
                        str(work / 'editor'),
                        '--info-file',
                        str(urlfile),
                    ],
                    stdout=log,
                    stderr=log,
                    cwd=code.parent,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                )
                try:
                    deadline = time.monotonic() + 90
                    while not (urlfile.exists() and urlfile.stat().st_size):
                        assert (
                            server.poll() is None and time.monotonic() < deadline
                        ), 'Editor startup failed'
                        time.sleep(0.1)
                    env = dict(
                        os.environ,
                        EDITOR_URL=urlfile.read_text('utf8').strip(),
                        OUT_DIR=str(work),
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
                        ['node', str(HERE / 'mesh_preview_check.cjs')], env=env, timeout=480
                    )
                    browser = json.loads((work / 'browser.json').read_text('utf8'))
                    report['models'].append({'project': str(model), **browser})
                    assert result.returncode == 0 and browser.get('ok'), browser.get('failure')
                    assert before == {str(p): digest(p) for p in files}, 'Model source modified'
                finally:
                    if server.poll() is None:
                        server.terminate()
                        server.wait(timeout=15)
        report['ok'] = True
    except Exception:
        report['failures'].append(traceback.format_exc())
        report['ok'] = False
    (out / 'summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), 'utf8')
    for failure in report['failures']:
        print(failure, file=sys.stderr)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
