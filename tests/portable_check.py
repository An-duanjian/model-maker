"""Acceptance test for the portable ZIP built by portable-release/build_portable.py.

    py -3.13 -B tests/portable_check.py <FGO-Battle-Editor-win-x64.zip>

Extracts the ZIP to a new temporary folder whose path has Chinese and spaces,
then runs only the extracted runtime, with PATH, PYTHONPATH and PYTHONHOME
pointing nowhere useful, so nothing from this machine's Python can be used:
  raw      open a bare actor UnityFS file, add a part, save, build, and read
           the built actor bundle back with the packaged UnityPy
  project  open the exported model project with the NP project and its cut-in
Each mode also opens the editor in headless Chrome. The extracted folder is
kept; the summary is printed and written to <folder>/integration.json.

Based on E:/fgo/analysis/editor-portable-qa/integration.py, which saves without
If-Match and so gets 409 since saves require it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from browser_check import CHROME, PLAYWRIGHT  # noqa: E402
from golden_master import MODEL, NP, PROP_FIXTURE, SAMPLES  # noqa: E402

NO_WINDOW = subprocess.CREATE_NO_WINDOW
# Read back the built actor's mesh for the new part: vertex and triangle counts.
READBACK = """from contract import Bundle;import sys
from UnityPy.helpers.MeshHelper import MeshHandler
b=Bundle(sys.argv[1],'actor');o=next(o for o in b.of('Mesh') if sys.argv[2] in o.read().m_Name)
h=MeshHandler(o.read());h.process();print(len(h.m_Vertices),sum(map(len,h.get_triangles())))"""


def isolated_env() -> dict:
    env = os.environ.copy()
    system = Path(env['SYSTEMROOT'])
    env.update(PATH=os.pathsep.join([str(system / 'System32'), str(system)]),
               PYTHONPATH='X:/not-found', PYTHONHOME='X:/not-found')
    # FGO_SAMPLES would let the package find this machine's samples.
    for name in ('TCL_LIBRARY', 'TK_LIBRARY', 'FGO_SAMPLES'):
        env.pop(name, None)
    return env


class Editor:
    """One launcher.py process serving the editor, until close()."""

    def __init__(self, packaged: Path, assets: Path, env: dict, mode: str, args: list):
        stamp = str(time.time_ns())
        info = assets / f'{mode}{stamp}.url'
        self.log = assets / f'{mode}.err'
        with self.log.open('w', encoding='utf8') as err:
            self.proc = subprocess.Popen(
                [str(packaged / 'runtime/python.exe'), '-B', '-X', 'utf8', str(packaged / 'app/launcher.py'),
                 *map(str, args), '--output', str(packaged / 'data' / ('test-output-' + stamp)),
                 '--no-browser', '--info-file', str(info)],
                cwd=assets, env=env, stdout=subprocess.DEVNULL, stderr=err, creationflags=NO_WINDOW)
        try:
            deadline = time.monotonic() + 180
            while not (info.is_file() and info.stat().st_size):
                if self.proc.poll() is not None:
                    raise RuntimeError(self.log.read_text('utf8'))
                if time.monotonic() > deadline:
                    raise TimeoutError(f'{mode}: the editor did not start')
                time.sleep(0.15)
        except BaseException:
            self.close()
            raise
        self.url = info.read_text('utf8')
        parts = urllib.parse.urlsplit(self.url)
        self.origin = parts.scheme + '://' + parts.netloc

    def get(self, route: str):
        with urllib.request.urlopen(self.url + route, timeout=90) as r:
            return r.read(), r.headers

    def json(self, route: str):
        return json.loads(self.get(route)[0])

    def post(self, route: str, data, headers=None):
        headers = {'Content-Type': 'application/json', 'Origin': self.origin, **(headers or {})}
        request = urllib.request.Request(self.url + route, json.dumps(data).encode('utf8'), headers)
        with urllib.request.urlopen(request, timeout=130) as r:
            return json.load(r)

    def close(self):
        self.proc.terminate()
        self.proc.wait(timeout=10)


def check(packaged: Path, assets: Path, env: dict, mode: str, args: list) -> dict:
    editor = Editor(packaged, assets, env, mode, args)
    try:
        meta = editor.json('info')
        assert meta['id'] == '205420'
        assert '自动沿 PNG 轮廓建网格' in editor.get('part_author.js')[0].decode('utf8')
        assert len(editor.json('pose')['parts']) > 100
        assert editor.json('clip?id=wait')['duration'] > 0
        raw, headers = editor.get('draft')
        draft = json.loads(raw)
        assert not draft['props']
        summary = {'model': meta['id'], 'clips': len(meta['clips']), 'npSeconds': meta['duration']}
        if mode == 'raw':
            assert not meta['duration']
            fixture = json.loads(PROP_FIXTURE.read_bytes())
            key, prop = fixture['key'], fixture['prop']
            draft['props'][key] = prop
            editor.post('validate', draft)
            saved = Path(editor.post('save', draft, {'If-Match': headers['ETag']})['path'])
            assert saved.is_relative_to(packaged / 'data')
            assert editor.json('draft')['props'][key] == prop
            built = Path(editor.post('build', draft)['files']['actor'])
            assert built.is_relative_to(packaged / 'data')
            r = subprocess.run([str(packaged / 'runtime/python.exe'), '-B', '-X', 'utf8', '-c', READBACK,
                                str(built), key], env=env, cwd=assets, creationflags=NO_WINDOW, check=True,
                               capture_output=True, text=True, encoding='utf8')
            mesh = list(map(int, r.stdout.split()))
            assert mesh == [len(prop['xy']) // 2, len(prop['tr']) // 3], mesh
            summary.update(saved=True, exported=True, readbackMesh=mesh)
        else:
            assert meta['duration'] > 0 and meta['events'] and meta['cameras']
            assert meta['hasCutin'] and editor.json('cutin')['spatial']
            summary.update(events=len(meta['events']), cameraEntries=len(meta['cameras']),
                           cutinDecoded=True)
        # The test browser opens only the extracted editor, never a tab of the user's.
        browser_env = dict(os.environ, FGO_QA_URL=editor.url, CHROME=CHROME,
                           PLAYWRIGHT_CORE=str(PLAYWRIGHT))
        subprocess.run(['node', str(HERE / 'portable_check.cjs')], env=browser_env, check=True,
                       cwd=assets, timeout=65)
        return summary
    finally:
        editor.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('zip', type=Path)
    archive = parser.parse_args().zip.resolve()
    root = Path(tempfile.mkdtemp(prefix='FGO 独立验收 '))
    with zipfile.ZipFile(archive) as z:
        z.extractall(root)
    packaged = root / 'FGO-Battle-Editor'
    assets = root / '验收素材'
    assets.mkdir()
    source = MODEL / 'source/model.bundle'
    actor = assets / '205420'
    shutil.copyfile(source, actor)
    np = assets / '宝具工程'
    shutil.copytree(NP, np)
    shutil.copytree(SAMPLES / 'np-cutin-205420-preview', np / 'cutin-project')
    env = isolated_env()
    results = {'raw': check(packaged, assets, env, 'raw', ['--actor', actor])}
    model = next((packaged / 'data/projects/205420').glob('*/project'))
    results['project'] = check(packaged, assets, env, 'project', ['--model', model, '--np', np])
    assert hashlib.sha256(actor.read_bytes()).digest() == hashlib.sha256(source.read_bytes()).digest()
    print(json.dumps(results, ensure_ascii=False))
    (root / 'integration.json').write_text(json.dumps(results, indent=2), 'utf8')
    print(root)
    return 0


if __name__ == '__main__':
    sys.exit(main())
