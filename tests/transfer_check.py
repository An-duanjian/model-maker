"""Mirror and cross-bone/action transfer through Chrome, with independent Unity readback.

py -3.13 -B tests/transfer_check.py battle_assets tests/.output/transfer-run
Only the new output directory is written; no software packaging.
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


def write(path, obj):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), 'utf8')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('code', type=Path)
    p.add_argument('out', type=Path)
    p.add_argument('--ui-only', action='store_true', help='Development diagnostic, skips readback')
    a = p.parse_args()
    a.code, a.out = a.code.resolve(), a.out.resolve()
    a.out.mkdir(parents=True, exist_ok=False)
    summary = {'checks': {}, 'readback': {}, 'failures': [], 'uiOnly': a.ui_only}
    proc, log = None, None
    try:
        assert sys.version_info[:2] == (3, 13), 'Use py -3.13 -B'
        sys.path.insert(0, str(a.code))
        from visual_studio import Studio
        from analysis.spine_bridge.project import export_project
        from animation_assertions import roundtrip_report

        model = (
            Path(
                os.environ.get(
                    'FGO_SAMPLES', str(HERE.parents[1] / 'analysis/battle-asset-contract')
                )
            )
            / 'model-205420'
        )
        st = Studio(model, None, a.out / 'validation')
        clip = st.clip('wait')
        channels = clip['channels']
        mirror = 'b0061_joint_dressA_R_a/rotate/value'
        token = 'b0059_joint_dressA_L_a/rotate/value'
        assert all(t in channels and not channels[t]['whole'] for t in (token, mirror))
        write(
            a.out / 'fixture-report.json',
            {
                'clip': clip,
                'pose': st.pose(),
                'token': token,
                'mirror': mirror,
                'missing': 'b0253_joint_shoulder_L_K/rotate/value',
                'scaleLeft': 'b0184_joint_bodyA_hip_aux_L',
                'translateLeft': 'b0077_joint_leg_L_B_root',
                'translateRight': 'b0083_joint_leg_R_B_root',
                'singular': 'b0178_joint_dressB_L_b/rotate/value',
                'empty': st.empty(),
            },
        )
        summary['sourceSha256'] = st.man['sourceSha256']
        files = [
            a.code / 'studio-v4' / f
            for f in ['app.js', 'key_batch.js', 'key_transfer.js', 'index.html', 'style.css']
        ]
        files += [
            a.code / 'visual_studio.py',
            HERE / 'transfer_check.py',
            HERE / 'transfer_check.cjs',
            HERE / 'key_transfer_unit.cjs',
            HERE / 'animation_assertions.py',
        ]
        summary['testedFiles'] = {
            str(p.relative_to(HERE.parent)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in files
        }
        unit = subprocess.run(
            ['node', str(HERE / 'key_transfer_unit.cjs')],
            capture_output=True,
            text=True,
            timeout=60,
        )
        (a.out / 'unit.log').write_text(unit.stdout + unit.stderr, 'utf8')
        assert unit.returncode == 0, unit.stderr
        summary['unit'] = json.loads(unit.stdout)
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
                str(model),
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
            CHROME=os.environ.get(
                'CHROME', 'C:/Program Files/Google/Chrome/Application/chrome.exe'
            ),
            PLAYWRIGHT_CORE=os.environ.get(
                'PLAYWRIGHT_CORE',
                str(HERE.parents[1] / 'canvas-preview-plugin/node_modules/playwright-core'),
            ),
        )
        ui = subprocess.run(['node', str(HERE / 'transfer_check.cjs')], env=env, timeout=900)
        report = json.loads((a.out / 'browser.json').read_text('utf8'))
        summary['checks'] = report['checks']
        summary['environment'] = {'python': sys.version, **report.get('environment', {})}
        if ui.returncode or not report.get('ok') or report['errors']:
            summary['failures'].append(report.get('failure', 'Browser failure'))
        assert len(report['checks']) == 27, 'Missing browser checks'
        if not a.ui_only:
            source = a.out / 'source-export'
            export_project(source, source=st.actor.path)
            source_doc = json.loads((source / 'editable/character.json').read_text('utf8'))
            assert set(report['drafts']) == {
                'copy',
                'mirror',
                'cross',
                'crossMirror',
                'translation',
                'scale',
                'constant',
                'reload',
            }
            for name, draft in report['drafts'].items():
                case = a.out / ('roundtrip-' + name)
                case.mkdir()
                result = st.build(draft)
                write(case / 'build.json', result)
                candidate = Path(result['files']['actor'])
                export_project(case / 'export', source=candidate)
                doc = json.loads((case / 'export/editable/character.json').read_text('utf8'))
                check = roundtrip_report(st, draft, candidate, doc, source_doc)
                write(case / 'comparison.json', check)
                summary['readback'][name] = check
                if not check['ok']:
                    summary['failures'].append('readback ' + name)
                print('readback', name, 'OK' if check['ok'] else 'FAIL', flush=True)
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
    for failure in summary['failures']:
        print(failure, file=sys.stderr)
    return 0 if summary['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
