"""Real-browser preview navigation regression; writes only to a new test output.

py -3.13 -B tests/preview_navigation_check.py battle_assets tests/.output/navigation-run
No software packaging. Requires the external 205420 model/NP fixtures and Chrome.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import traceback

from golden_master import NP, Server

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('code', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    code, out = args.code.resolve(), args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    summary = {'checks': {}, 'failures': []}
    server = None
    try:
        assert sys.version_info[:2] == (3, 13), 'Use py -3.13 -B'
        files = [code / 'studio-v4' / f for f in ['app.js', 'index.html', 'style.css']]
        files += [HERE / 'preview_navigation_check.py', HERE / 'preview_navigation_check.cjs']
        summary['testedFiles'] = {
            str(p.relative_to(HERE.parent)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in files
        }
        server = Server(code, out, 'editor', '--np', NP)
        env = dict(
            os.environ,
            EDITOR_URL=server.url,
            OUT_DIR=str(out),
            CHROME=os.environ.get(
                'CHROME', 'C:/Program Files/Google/Chrome/Application/chrome.exe'
            ),
            PLAYWRIGHT_CORE=os.environ.get(
                'PLAYWRIGHT_CORE',
                str(HERE.parents[1] / 'canvas-preview-plugin/node_modules/playwright-core'),
            ),
        )
        ui = subprocess.run(
            ['node', str(HERE / 'preview_navigation_check.cjs')], env=env, timeout=600
        )
        report = json.loads((out / 'browser.json').read_text('utf8'))
        summary['checks'] = report['checks']
        summary['environment'] = {'python': sys.version, **report.get('environment', {})}
        summary['pixels'] = report['pixels']
        summary['timeline'] = report.get('timeline', {})
        summary['browserErrors'] = report['errors']
        assert ui.returncode == 0 and report.get('ok'), report.get('failure')
        assert not report['errors'], report['errors']
        assert len(report['checks']) == 43, 'Missing navigation checks'
    except Exception:
        summary['failures'].append(traceback.format_exc())
    finally:
        if server:
            server.close()
        summary['ok'] = not summary['failures'] and bool(summary['checks'])
        (out / 'summary.json').write_text(
            json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False), 'utf8'
        )
    for failure in summary['failures']:
        print(failure, file=sys.stderr)
    return 0 if summary['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
