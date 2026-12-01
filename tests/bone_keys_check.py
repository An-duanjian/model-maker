"""Edit bone keys through the editor in headless Chrome, then check and build the draft.

    py -3.13 -B tests/bone_keys_check.py <battle_assets dir> <out>

Opens the 205420 sample (model and NP, empty draft) on a two-key streamed rotate
channel of `wait`, and runs bone_keys_check.cjs: add a key by double-clicking the
curve, drag it up and three frames later, add and delete a second key, undo and
redo the deletion, save. Then checks the saved draft's key list and builds it.
Exits with status 1 if a check fails. Only <out> is written to.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import golden_master as gm  # noqa: E402
from browser_check import CHROME, PLAYWRIGHT  # noqa: E402


def main(code: Path, out: Path) -> int:
    out = out.resolve()
    out.mkdir(parents=True)
    server = gm.Server(code.resolve(), out, 'keys')
    try:
        clip = json.loads(server.call('clip?id=wait')[2])
        chans = clip['channels']
        tok = next(t for t in sorted(chans) if chans[t]['storage'] == 'streamed'
                   and not chans[t]['whole'] and '/rotate/' in t and len(chans[t]['times']) == 2)
        env = dict(os.environ, EDITOR_URL=server.url, OUT_DIR=str(out), CHROME=CHROME,
                   PLAYWRIGHT_CORE=str(PLAYWRIGHT), CHANNEL=tok,
                   DURATION=str(clip['duration']), RATE=str(clip['sampleRate']))
        r = subprocess.run(['node', str(HERE / 'bone_keys_check.cjs')], env=env, timeout=600)
        if r.returncode:
            return r.returncode
        report = json.loads((out / 'report.json').read_text('utf8'))
        draft_file = next((out / 'keys').glob('*/studio-v4-surface/draft.json'))
        draft = json.loads(draft_file.read_text('utf8'))
        status, _, body = server.call('build', draft, headers=server.post)
        build = json.loads(body)
    finally:
        server.close()

    steps, rate = report['steps'], clip['sampleRate']
    keys = draft['keys'].get('wait', {}).get(tok)
    (t0, v0), (t1, v1) = zip(chans[tok]['times'], chans[tok]['values'])
    inserted = float(steps['inserted']['frame'])
    checks = {
        'no page errors': not report['errors'],
        'double-click added a key': len(steps['inserted']['keys']) == 3 and steps['inserted']['selected'] == '1',
        'dragging up raised it': float(steps['raised']['value']) > float(steps['inserted']['value']),
        'dragging right moved it 3 frames': float(steps['moved']['frame']) == inserted + 3,
        'the button added a second key': len(steps['second']['keys']) == 4,
        'Delete removed it': len(steps['deleted']['keys']) == 3,
        'undo and redo': len(steps['undone']['keys']) == 4 and len(steps['redone']['keys']) == 3,
        'saved': steps['saved']['dirty'] == '草稿已保存',
        'saved as a key list': isinstance(keys, list) and len(keys) == 3,
        'endpoints kept': bool(keys) and keys[0] == [t0, v0] and keys[-1] == [t1, v1],
        'middle key on a frame': bool(keys) and keys[1][0] == (inserted + 3) / rate,
        'middle key above the line': bool(keys) and keys[1][1] > v0 + (v1 - v0) * (keys[1][0] - t0) / (t1 - t0),
        'build succeeded': status == 200 and 'actor' in build.get('files', {}),
    }
    summary = {'channel': tok, 'keys': keys, 'build': build, 'steps': steps, 'checks': checks}
    (out / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=1), 'utf8')
    for name, ok in checks.items():
        print('ok  ' if ok else 'FAIL', name)
    return 0 if all(checks.values()) else 1


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
