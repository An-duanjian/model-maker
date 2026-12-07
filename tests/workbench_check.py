'''Regression for empty startup, native picker contracts and real model opening.

py -3.13 -B tests/workbench_check.py battle_assets tests/.output/workbench-run
All writes stay in a new test output directory; no application packaging.
'''

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import time
import traceback
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent


def digest_tree(folder):
    return {
        p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(folder.rglob('*'))
        if p.is_file()
    }


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), 'utf8')


def pythonw_startup_probe(code, out):
    # Exercise the real launch_visual.pyw with GUI Python, isolated output and a captured browser open.
    probe = out / 'pythonw-probe'
    probe.mkdir()
    script = probe / 'launch_probe.py'
    script.write_text(
        'import sys, runpy'
        + chr(10)
        + 'from pathlib import Path'
        + chr(10)
        + 'sys.path.insert(0, '
        + repr(str(code))
        + ')'
        + chr(10)
        + 'import visual_studio'
        + chr(10)
        + 'visual_studio.ROOT = Path('
        + repr(str(probe))
        + ')'
        + chr(10)
        + 'visual_studio.webbrowser.open = lambda url: Path(sys.argv[1]).write_text(url, encoding='
        + repr('utf8')
        + ')'
        + chr(10)
        + 'runpy.run_path('
        + repr(str(code / 'launch_visual.pyw'))
        + ', run_name='
        + repr('__main__')
        + ')'
        + chr(10),
        'utf8',
    )
    executable = Path(sys.executable).with_name('pythonw.exe')
    first, second = probe / 'first.txt', probe / 'second.txt'
    process = subprocess.Popen([str(executable), '-B', str(script), str(first)], cwd=probe)
    try:
        deadline = time.monotonic() + 60
        while not first.exists():
            assert process.poll() is None and time.monotonic() < deadline, 'pythonw launch failed'
            time.sleep(0.1)
        import urllib.request

        url = first.read_text('utf8')
        with urllib.request.urlopen(url + 'info', timeout=5) as response:
            assert json.load(response)['loaded'] is False
        repeat = subprocess.run(
            [str(executable), '-B', str(script), str(second)], cwd=probe, timeout=30
        )
        assert (
            repeat.returncode == 0 and second.read_text('utf8') == url
        ), 'Empty session not reused'
        return {'emptyUrlCaptured': True, 'repeatLaunchReused': True}
    finally:
        if process.poll() is None:
            subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'], capture_output=True)
            process.wait(timeout=15)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('code', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    code, out = args.code.resolve(), args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    report = {'checks': {}, 'failures': []}
    server, log = None, None
    samples = HERE.parents[1] / 'analysis/battle-asset-contract'
    model, np = samples / 'model-205420', samples / 'np-205420'
    before = {'model': digest_tree(model), 'np': digest_tree(np)}
    try:
        assert sys.version_info[:2] == (3, 13), 'Use Python 3.13'
        sys.path.insert(0, str(code))
        import visual_studio
        import studio_workbench

        launcher = runpy.run_path(str(code / 'launch_visual.pyw'))
        with patch.object(visual_studio, 'serve') as serve, patch('tkinter.Tk') as tkroot:
            launcher['main']()
            serve.assert_called_once_with(
                None,
                None,
                visual_studio.ROOT / '改模输出/可视化编辑',
                open_browser=True,
                empty=True,
            )
            tkroot.assert_not_called()
        report['checks']['launcher-starts-without-model-or-native-dialog'] = True
        report['pythonw'] = pythonw_startup_probe(code, out)
        report['checks']['real-pythonw-startup-and-repeat-reuse'] = True
        picker = runpy.run_path(str(code / 'studio_picker.pyw'))
        for kind in ('model', 'np', 'bundle'):
            root = Mock()
            with patch('tkinter.Tk', return_value=root), patch(
                'tkinter.filedialog.askdirectory', return_value=''
            ), patch('tkinter.filedialog.askopenfilename', return_value=''):
                assert picker['pick'](kind) == {'path': '', 'cancelled': True}
                root.destroy.assert_called_once()
        report['checks']['native-picker-cancel-model-np-bundle'] = True
        chosen = str(out / '中文工程 空格')
        with patch('tkinter.Tk', return_value=Mock()), patch(
            'tkinter.filedialog.askdirectory', return_value=chosen
        ):
            assert picker['pick']('model')['path'] == chosen
        with patch('tkinter.Tk', return_value=Mock()) as make, patch(
            'tkinter.filedialog.askdirectory', side_effect=RuntimeError('picker failed')
        ):
            try:
                picker['pick']('model')
                raise AssertionError('Expected picker failure')
            except RuntimeError:
                make.return_value.destroy.assert_called_once()
        with patch.object(
            studio_workbench.subprocess,
            'run',
            return_value=Mock(
                returncode=0, stdout=json.dumps({'path': chosen, 'cancelled': False}), stderr=''
            ),
        ):
            assert studio_workbench.choose('model')['path'] == chosen
        with patch.object(
            studio_workbench.sys, 'executable', str(Path(sys.executable).with_name('pythonw.exe'))
        ), patch.object(
            studio_workbench.subprocess,
            'run',
            return_value=Mock(
                returncode=0, stdout=json.dumps({'path': '', 'cancelled': True}), stderr=''
            ),
        ) as invoke:
            assert studio_workbench.choose('model')['cancelled']
            assert Path(invoke.call_args.args[0][0]).name == 'python.exe'
        report['checks']['native-picker-unicode-cleanup-subprocess-contract'] = True
        assert (
            studio_workbench.local_path(chr(34) + str(model) + chr(34), '模型') == model.resolve()
        )
        report['checks']['copy-as-path-quotes-supported'] = True

        # A project path containing spaces and Chinese, without copying or modifying the source.
        local = out / '中文工程 空格'
        local.mkdir()
        for name in ('mapping.json', 'source-manifest.json'):
            shutil.copyfile(model / name, local / name)
        for name in ('editable', 'source'):
            subprocess.run(
                ['cmd', '/c', 'mklink', '/J', str(local / name), str(model / name)],
                check=True,
                capture_output=True,
            )
        invalid = out / 'incomplete'
        invalid.mkdir()
        invalid_bundle = out / 'invalid.bundle'
        invalid_bundle.write_bytes(b'not a Unity model')
        toolbox = out / 'offline-toolbox'
        cache = toolbox / 'data/Bilibili/Download/Asset/Servants'
        cache.mkdir(parents=True)
        shutil.copyfile(model / 'source/model.bundle', cache / '205420')
        for name in ('FGOAssetToolBox.exe', 'FGOAssetToolBox.dll'):
            (toolbox / name).write_bytes(b'')
        write(toolbox / 'cfg.json', {'WorkDir': 'data'})
        write(
            out / 'fixture.json',
            {
                'model': str(local),
                'sourceModel': str(model),
                'np': str(np),
                'bundle': str(model / 'source/model.bundle'),
                'badBundle': str(invalid_bundle),
                'invalid': str(invalid),
                'toolbox': str(toolbox),
            },
        )
        urlfile = out / 'url.txt'
        log = (out / 'server.log').open('w', encoding='utf8')
        env = dict(os.environ, FGO_SAMPLES=str(out / 'NO_SAMPLES'), PYTHONHASHSEED='0')
        server = subprocess.Popen(
            [
                sys.executable,
                '-B',
                '-X',
                'utf8',
                str(code / 'visual_studio.py'),
                '--empty',
                '--output',
                str(out / 'editor'),
                '--info-file',
                str(urlfile),
            ],
            env=env,
            cwd=out,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        deadline = time.monotonic() + 60
        while not (urlfile.exists() and urlfile.stat().st_size):
            assert (
                server.poll() is None and time.monotonic() < deadline
            ), 'Empty server startup failed'
            time.sleep(0.1)
        env.update(
            EDITOR_URL=urlfile.read_text('utf8').strip(),
            OUT_DIR=str(out),
            CHROME=os.environ.get(
                'CHROME', 'C:/Program Files/Google/Chrome/Application/chrome.exe'
            ),
            PLAYWRIGHT_CORE=os.environ.get(
                'PLAYWRIGHT_CORE',
                str(HERE.parents[1] / 'canvas-preview-plugin/node_modules/playwright-core'),
            ),
        )
        result = subprocess.run(['node', str(HERE / 'workbench_check.cjs')], env=env, timeout=600)
        browser = json.loads((out / 'browser.json').read_text('utf8'))
        report['browser'] = browser
        assert result.returncode == 0 and browser['ok'], browser.get('failure')
        report['checks']['source-projects-unchanged'] = before == {
            'model': digest_tree(model),
            'np': digest_tree(np),
        }
        assert report['checks']['source-projects-unchanged']
        report['testedFiles'] = {
            str(p.relative_to(HERE.parent)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in [
                code / 'visual_studio.py',
                code / 'studio_toolbox.py',
                code / 'studio_workbench.py',
                code / 'studio_picker.pyw',
                code / 'launch_visual.pyw',
                *[
                    code / 'studio-v4' / f
                    for f in ('workbench.html', 'workbench.js', 'workbench.css', 'library.js')
                ],
                HERE / 'workbench_check.py',
                HERE / 'workbench_check.cjs',
            ]
        }
    except Exception:
        report['failures'].append(traceback.format_exc())
    finally:
        if server and server.poll() is None:
            subprocess.run(['taskkill', '/PID', str(server.pid), '/T', '/F'], capture_output=True)
            server.wait(timeout=15)
        if log:
            log.close()
    report['ok'] = not report['failures']
    write(out / 'summary.json', report)
    print(json.dumps(report, ensure_ascii=False), flush=True)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
