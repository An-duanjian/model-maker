"""Rig inspector and preflight pose comparison through real Chrome and Unity bundles.

py -3.13 -B tests/rig_review_check.py battle_assets tests/.output/rig-review-new
Optionally --model PATH and --seed DRAFT (actor-only copy); only writes to <out>.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import quote

from golden_master import Server

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('code', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--model', type=Path, default=Path(os.environ['FGO_SAMPLES']) / 'model-205420')
    parser.add_argument('--seed', type=Path)
    a = parser.parse_args()
    out = a.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    model = a.model.resolve()
    source = model / 'source/model.bundle'
    watched = [source] + ([a.seed] if a.seed else [])
    hashes = [hashlib.sha256(p.read_bytes()).hexdigest() for p in watched]
    args = ['--model', model, '--model-only']
    if a.seed:
        args += ['--seed-actor-draft', a.seed.resolve()]
    server = Server(a.code.resolve(), out, 'editor', *args)
    try:
        def call(route, obj=None, expected=200):
            status, headers, body = server.call(route, obj, server.post)
            assert status == expected, (route, status, body[:1200])
            return json.loads(body), headers.get('ETag')

        draft, tag = call('draft')
        pose, _ = call('pose')
        wait, _ = call('clip?id=wait')
        eye, _ = call('clip?id=eye_close')
        time = 0.875  # Deliberately not an integer Unity frame at 30 fps.
        request = {'draft': draft, 'clip': 'wait', 'time': time}
        reference, _ = call('pose-compare', request)
        assert reference['time'] == time and reference['runtimePlaybackVerified'] is False
        assert reference['source'] == ('candidate' if a.seed else 'original')
        assert bool(reference['positions']) and not reference['unmatchedParts']
        assert bool(reference['bones'])
        if not a.seed:
            assert reference['sha256'] == hashes[0]
        for part in pose['parts']:
            if part['name'] in draft['hidden'] or part.get('maskGroup') in draft['masked']:
                assert part['name'] not in reference['positions']
        call('pose-compare', {**request, 'time': -1}, 400)
        call('pose-compare', {**request, 'draft': {**draft, 'project': 'not-this-project'}}, 400)
        call('bone-report?id=does-not-exist', expected=400)

        locked = next(p for p in pose['parts'] if p['lock'])
        protected = next(b for b in locked['influences'] if b in wait['tracks'])
        pr, _ = call('bone-report?id=' + quote(protected))
        assert any('protected-part' in r['reasons'] for r in pr['actions']['wait'])
        assert not any(r['mode'] in ('keys', 'whole') for r in pr['actions']['wait'])
        assert any(p['id'] == locked['name'] and p['direct'] and p['protection'] for p in pr['parts'])
        bone_ids = {b['name']: b for b in pose['bones']}
        # Choose a visibly live attachment with an editable native translation.
        choice = None
        for part in pose['parts']:
            xy = reference['positions'].get(part['name'])
            if not xy or max(xy[::2]) - min(xy[::2]) < 2 or max(xy[1::2]) - min(xy[1::2]) < 2:
                continue
            tok = part['anchor'] + '/translate/y'
            parent = bone_ids[part['anchor']].get('parent')
            pm = reference['bones'].get(parent, [1, 0, 0, 1])
            ch = wait['channels'].get(tok)
            if ch and ch['whole'] and abs(pm[0] * pm[3] - pm[1] * pm[2]) > 0.1:
                choice = (part, tok)
                break
        assert choice, 'The rig-review fixture needs a visible part with a writable translation'
        part, token = choice
        bone = token.split('/')[0]
        report, _ = call('bone-report?id=' + quote(bone))
        assert any(p['id'] == part['name'] and p['direct'] for p in report['parts'])
        for clip, api in [('wait', wait), ('eye_close', eye)]:
            for r in report['actions'][clip]:
                ch = api['channels'].get(r['token'])
                assert (r['mode'] in ('keys', 'whole')) == bool(ch)
                if ch:
                    assert (r['mode'] == 'whole') == ch['whole']
        parent = bone_ids[bone].get('parent')
        if parent:
            parent_report, _ = call('bone-report?id=' + quote(parent))
            assert any(p['id'] == part['name'] and bone in p['via'] for p in parent_report['parts'])
        fixture = dict(time=time, token=token, bone=bone, protected=protected,
                       part=part['name'], lockedPart=locked['name'], source=reference['source'],
                       seeded=bool(a.seed), report=report)
        (out / 'fixture.json').write_text(json.dumps(fixture, ensure_ascii=False), 'utf8')
        env = dict(os.environ, EDITOR_URL=server.url, OUT_DIR=str(out),
                   CHROME=os.getenv('CHROME', 'C:/Program Files/Google/Chrome/Application/chrome.exe'),
                   PLAYWRIGHT_CORE=os.getenv('PLAYWRIGHT_CORE', str(HERE.parents[1] / 'canvas-preview-plugin/node_modules/playwright-core')))
        subprocess.run(['node', str(HERE / 'rig_review_check.cjs')], env=env, check=True, timeout=300)
        browser = json.loads((out / 'browser.json').read_text('utf8'))
        assert browser['ok'], browser
        assert call('draft') == (draft, tag)
        assert not list((out / 'editor').rglob('build-*'))
        assert not list((out / 'editor').rglob('.pose-compare-*'))
        edited = json.loads((out / 'request.json').read_text('utf8'))
        sampled = json.loads((out / 'native.json').read_text('utf8'))
        assert edited['clip'] == 'wait' and edited['time'] == sampled['time'] == time
        assert token in edited['draft']['keys']['wait']
        x, y = reference['bones'][bone][4:]
        ex, ey = sampled['bones'][bone][4:]
        delta = ((ex - x) ** 2 + (ey - y) ** 2) ** 0.5
        assert delta > 0.5, delta
        before, after = reference['positions'][part['name']], sampled['positions'][part['name']]
        assert max(abs(a - b) for a, b in zip(before, after)) > 0.1
        # A separate formal export of the exact unsaved request must produce the
        # same bytes read for the comparison (formal output is only in this test).
        built, _ = call('build', edited['draft'])
        bundle = Path(built['files']['actor'])
        assert bundle.is_relative_to(out)
        assert hashlib.sha256(bundle.read_bytes()).hexdigest() == sampled['sha256']
        evidence=json.loads((bundle.parents[1]/'complete.json').read_text('utf8'))['evidence']
        assert any(f['clip']==sampled['clip'] and f['time']==sampled['time'] and f['actorSHA256']==sampled['sha256']
                   for f in evidence['nativeFrames'])
        assert evidence['filesSHA256'][bundle.relative_to(bundle.parents[1]).as_posix()]==sampled['sha256']
        assert call('draft') == (draft, tag)
        assert hashes == [hashlib.sha256(p.read_bytes()).hexdigest() for p in watched]
        summary = dict(ok=True, source=reference['source'], parts=len(reference['positions']),
                       nativeBoneDelta=delta, browser=browser, sha256=sampled['sha256'])
        (out / 'summary.json').write_text(json.dumps(summary, indent=2, ensure_ascii=False), 'utf8')
        print(f'ok {len(reference["positions"])} matched parts; native bone delta {delta:.4f} px; SHA matches formal build; draft untouched')
    finally:
        server.close()


if __name__ == '__main__':
    main()
