"""Bone workspace UI regression, including dope-sheet drafts and Unity readback.

py -3.13 -B tests/layout_check.py battle_assets tests/.output/layout-run
Only the new test output directory is written; no application packaging.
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


def write(path, value):
    Path(path).write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), 'utf8'
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('code', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--ui-only', action='store_true')
    args = parser.parse_args()
    code, out = args.code.resolve(), args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    summary = {'checks': {}, 'readback': {}, 'failures': [], 'uiOnly': args.ui_only}
    proc, log = None, None
    try:
        assert sys.version_info[:2] == (3, 13), 'Use py -3.13 -B'
        sys.path.insert(0, str(code))
        from visual_studio import Studio
        from analysis.spine_bridge.project import export_project
        from animation_assertions import roundtrip_report

        samples = Path(
            os.environ.get(
                'FGO_SAMPLES', str(HERE.parents[1] / 'analysis/battle-asset-contract')
            )
        )
        model = samples / 'model-205420'
        st = Studio(model, None, out / 'validation')
        token = 'b0059_joint_dressA_L_a/rotate/value'
        write(
            out / 'fixture-report.json',
            {
                'clip': st.clip('wait'),
                'pose': st.pose(),
                'empty': st.empty(),
                'token': token,
            },
        )
        summary['sourceSha256'] = st.man['sourceSha256']
        files = [code / 'studio-v4' / f for f in ['app.js', 'index.html', 'style.css']]
        files += [HERE / 'layout_check.py', HERE / 'layout_check.cjs']
        summary['testedFiles'] = {
            str(p.relative_to(HERE.parent)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in files
        }
        urlfile = out / 'url.txt'
        log = (out / 'server.log').open('w', encoding='utf8')
        proc = subprocess.Popen(
            [
                sys.executable,
                '-B',
                '-X',
                'utf8',
                str(code / 'visual_studio.py'),
                '--model',
                str(model),
                '--model-only',
                '--output',
                str(out / 'editor'),
                '--info-file',
                str(urlfile),
            ],
            cwd=out,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        deadline = time.monotonic() + 120
        while not (urlfile.exists() and urlfile.stat().st_size):
            assert (
                proc.poll() is None and time.monotonic() < deadline
            ), 'Server startup failed'
            time.sleep(0.1)
        env = dict(
            os.environ,
            EDITOR_URL=urlfile.read_text('utf8').strip(),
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
        ui = subprocess.run(
            ['node', str(HERE / 'layout_check.cjs')], env=env, timeout=900
        )
        report = json.loads((out / 'browser.json').read_text('utf8'))
        summary['checks'] = report['checks']
        summary['environment'] = {
            'python': sys.version,
            **report.get('environment', {}),
        }
        assert (
            ui.returncode == 0 and report.get('ok') and not report['errors']
        ), report.get('failure', report['errors'])
        assert len(report['checks']) >= 25, 'Missing UI checks'
        if not args.ui_only:
            source = out / 'source-export'
            export_project(source, source=st.actor.path)
            source_doc = json.loads(
                (source / 'editable/character.json').read_text('utf8')
            )
            assert set(report['drafts']) == {'insert', 'move', 'group'}
            for name, draft in report['drafts'].items():
                case = out / ('roundtrip-' + name)
                case.mkdir()
                result = st.build(draft)
                write(case / 'build.json', result)
                candidate = Path(result['files']['actor'])
                export_project(case / 'export', source=candidate)
                doc = json.loads(
                    (case / 'export/editable/character.json').read_text('utf8')
                )
                check = roundtrip_report(st, draft, candidate, doc, source_doc)
                write(case / 'comparison.json', check)
                summary['readback'][name] = check
                assert check['ok'], 'readback ' + name
                print('readback', name, 'OK', flush=True)
    except Exception:
        summary['failures'].append(traceback.format_exc())
    finally:
        if proc and proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=20)
        if log:
            log.close()
        summary['ok'] = not summary['failures'] and bool(summary['checks'])
        write(out / 'summary.json', summary)
    for failure in summary['failures']:
        print(failure, file=sys.stderr)
    return 0 if summary['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
