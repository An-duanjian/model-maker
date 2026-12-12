"""Exercise UV repair and native sampling with a temporary 205420 editor session."""
import argparse
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from golden_master import MODEL, Server

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'battle_assets'))
from visual_studio import Studio
from studio_repair import encoded, png, transfer
from PIL import Image, ImageDraw


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out', type=Path)
    parser.add_argument('--model', type=Path, default=MODEL)
    parser.add_argument('--browser', action='store_true')
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    studio = Studio(args.model.resolve(), None, out / 'direct')
    d = studio.empty()
    part = next(p for p in studio.pose()['parts'] if p['inherit'] and p['name'].endswith('p167'))
    im = Image.new('RGBA', (12, 12))
    ImageDraw.Draw(im).polygon([(5,1),(10,5),(6,10),(1,6)], fill=(199,156,58,255))
    im.putpixel((5, 6), (67, 82, 31, 255))
    art = base64.b64encode(encoded(im)).decode()
    key = 'add_000000002054'
    shoulder = next(b for b in studio.bone_names if b.endswith('_joint_shoulder_L'))
    d['props'][key] = dict(label='试验肩扣', bone=shoulder, png=art, x=2, y=0,
                           angle=0, scale=1, depth=-.01, xy=[-7,7,7,7,7,-7,-7,-7],
                           uv=[0,0,1,0,1,1,0,1], tr=[0,1,2,2,3,0])
    for effect in ('scale', 'opacity', 'static'):
        d['marks']['mark_' + effect] = dict(label=effect, source=part['name'], over=part['name'],
            png=art, uv=part['newUV'], triangle=0, bary=[.3,.3,.4], clip='wait', cycles=2,
            amplitude=.4, effect=effect)
    frames = [dict(clip='wait', time=0.), dict(clip='wait', time=.8), dict(clip='spell', time=.1)]
    # Apply an edit to a real accessory through its existing draft validator.
    changed_art = im.copy()
    changed_art.putpixel((5,6),(217,45,108,255))
    patch_mask = Image.new('L', im.size)
    patch_mask.putpixel((5,6),255)
    req = dict(draft=d, target=key, xy=[0,0,12,0,12,12,0,12],before=art,
               after=base64.b64encode(encoded(changed_art)).decode(),
               mask=base64.b64encode(encoded(patch_mask)).decode())
    prop_patch = transfer(studio,req)
    assert prop_patch['section'] == 'props' and prop_patch['pixels'] == 1
    assert prop_patch['value']['bone'] == shoulder
    assert png(prop_patch['value']['png']).tobytes() == changed_art.tobytes()
    with patch.object(studio, '_build_actor', wraps=studio._build_actor) as build:
        batch = studio.compare_pose(dict(draft=d, frames=frames))
        assert build.call_count == 1
        assert set(batch['assets']) == set(d['props']) | set(d['marks'])
        assert batch['assets'][key]['bones'] == [shoulder]
        assert png(batch['assets'][key]['png']).getpixel((5,6)) == im.getpixel((5,6))
        for f, sampled in zip(frames, batch['frames']):
            single = studio.compare_pose(dict(draft=d, **f))
            for prop in ('positions', 'bones', 'opacity', 'sha256', 'issues'):
                assert sampled[prop] == single[prop], prop
            assert not sampled['issues']
        assert build.call_count == 1
        assert batch['frames'][1]['opacity']['mark_opacity'] > .1
        assert batch['frames'][2]['opacity']['mark_opacity'] == 0
    # A deliberate wrong parent must be reported from the candidate, independent of draft labels.
    wrong = part['anchor']
    d['props'][key]['bone'] = wrong
    moved = studio.compare_pose(dict(draft=d, **frames[1]))
    assert moved['assets'][key]['bones'] == [wrong]
    assert moved['positions'][key] != batch['frames'][1]['positions'][key]
    d['props'][key]['bone'] = shoulder
    # Private-skin pixels outside the approved polygon must survive the inverse mapping exactly.
    from types import SimpleNamespace
    base = Image.new('RGBA', (16,16), (3,4,7,255))
    mask = Image.new('L', base.size)
    ImageDraw.Draw(mask).rectangle((3,3,7,7),fill=255)
    edit = base.copy()
    edit.putpixel((5,5), (20,30,99,255))
    edit.putpixel((12,12),(33,22,11,255))
    b64 = lambda pic: base64.b64encode(encoded(pic)).decode()
    quad = dict(inherit=True,lock='',newUV=[0,0,1,0,1,1,0,1],triangles=[0,1,2,2,3,0])
    draft = dict(skins={'p':{'png':b64(base),'wide':1,'high':1}},hidden={})
    app = SimpleNamespace(validate=lambda _:None, by_part={'p':quad})
    req = dict(draft=draft,target='p',xy=[0,0,16,0,16,16,0,16],before=b64(base),after=b64(edit),mask=b64(mask))
    reply = transfer(app, req)
    base.putpixel((5,5),edit.getpixel((5,5)))
    assert reply['section'] == 'skins' and reply['pixels'] == 1 and png(reply['value']['png']).tobytes() == base.tobytes()
    for section in ('props', 'marks'):
        private = dict(png=req['before'], uv=quad['newUV'], tr=quad['triangles'], source='p')
        edited = transfer(app,{**req,'target':'addition','draft':{**draft,section:{'addition':private}}})
        assert edited['section'] == section and png(edited['value']['png']).tobytes() == base.tobytes()
    assert transfer(app, dict(req, after=req['before']))['pixels'] == 0
    clean = transfer(app, req, inspect=True)
    assert clean['ok'] and clean['texels'] == clean['selected'] == 25 and not clean['overlay']
    # Two separate, simultaneously visible triangles share the very same UVs.
    # Repainting one would also repaint the other even though their screen positions differ.
    folded = {**quad, 'newUV':[0,0,1,0,1,1]*2, 'triangles':[0,1,2,3,4,5]}
    app.by_part['p'] = folded
    one = Image.new('L',(16,16))
    one.putpixel((5,3),255)
    invalid = [
        ('shared', folded, [0,0,16,0,16,16, 20,0,36,0,36,16]),
        ('shared', folded, [0,0,16,0,16,16]*2),
        ('fold', {**folded,'newUV':[0,0,.5,0,.5,.5, .5,0,1,0,1,.5]}, [0,0,16,0,16,16, 5.5,3.5,5.5,3.5,5.5,3.5]),
        ('fold', {**folded,'newUV':[0,0,.5,0,.5,.5, .5,0,1,0,1,.5]}, [0,0,16,0,16,16]*2),
        ('outside', quad, [10,10,26,10,26,26,10,26]),
        ('bounds', {**quad,'newUV':[2,0,3,0,3,1,2,1]}, req['xy']),
        ('bounds', {**quad,'newUV':[0,0,.5,.5,1,1,0,0]}, req['xy']),
        ('locked', {**quad,'lock':True}, req['xy']),
        ('empty', {**quad,'newUV':[0,0,.001,0,.001,.001,0,.001]}, req['xy']),
    ]
    for reason, geometry, xy in invalid:
        app.by_part['p'] = geometry
        item = dict(req,mask=b64(one),xy=xy)
        checked = transfer(app,item,inspect=True)
        assert not checked['ok'] and checked['counts'][reason] == 1, checked['message']
        assert png(checked['overlay']).getchannel('A').getbbox() == (5,3,6,4)
        try:
            transfer(app,item)
        except ValueError as e:
            assert str(e) in checked['message']
        else:
            raise AssertionError(reason+' should block writeback')
    # Adding a private skin to an existing mark's source is rejected by draft validation.
    marked = transfer(studio,dict(req,draft=d,target=part['name']),inspect=True)
    assert marked['counts'].get('locked') and '印记' in marked['message']
    assert studio.pose_bookmarks() == []
    studio.pose_bookmarks({**frames[1], 'action':'add'})
    reopened = Studio(args.model.resolve(), None, out/'direct')
    assert reopened.pose_bookmarks() == [frames[1]]
    assert reopened.pose_bookmarks({**frames[1], 'action':'add'}) == [frames[1]]
    assert reopened.pose_bookmarks({**frames[1], 'action':'remove'}) == []
    if args.browser:
        seed = out / 'seed.json'
        seed.write_text(json.dumps(d), 'utf8')
        server = Server(ROOT/'battle_assets', out, 'browser', '--model', args.model.resolve(), '--model-only', '--seed-actor-draft', seed)
        try:
            env = dict(os.environ, EDITOR_URL=server.url, OUT_DIR=str(out),
                       CHROME=os.getenv('CHROME', 'C:/Program Files/Google/Chrome/Application/chrome.exe'),
                       PLAYWRIGHT_CORE=os.getenv('PLAYWRIGHT_CORE', str(ROOT.parent/'canvas-preview-plugin/node_modules/playwright-core')))
            subprocess.run(['node', str(ROOT/'tests/repair_pose_check.cjs')], env=env, check=True, timeout=300)
            from model_observe import Observation
            from studio_observation import packet
            from studio_proposals import preview
            editor = Studio(args.model.resolve(),None,out/'browser')
            record_draft=editor.draft()
            tiny = base64.b64encode(encoded(Image.new('RGBA',(1,1)))).decode()
            _, blob=packet(editor,{'draft':record_draft,'view':{'clip':'wait','time':0},'frame':tiny},'test-key')
            obs_path=out/'repair-observation.zip'
            obs_path.write_bytes(blob)
            obs=Observation(obs_path)
            choices=obs.model['repairs']
            assert len(choices)==2 and len({r['sha256'] for r in choices})==2
            choice=choices[-1]
            operation={'op':'repair.apply'}|{k:choice[k] for k in ('part','task','candidate','sha256')}
            result=preview(editor,{'draft':record_draft,'proposal':obs.proposal('回填',[operation])},'new-session')
            assert result['changes'][0]['pixels']>0 and result['patches'][0]['section']=='skins'
        finally:
            server.close()
        saved_pair = Studio(args.model.resolve(), None, out/'browser').attachment_pins()
        assert saved_pair['baseline'] == {'clip':'wait','time':0} and len(saved_pair['pins']['Reference']['bary']) == 3
    (out/'summary.json').write_text(json.dumps(dict(ok=True, sampleCount=len(frames),
        nativeParts=list(batch['assets']), browser=args.browser, projectBookmarks=True,
        maskedPixelsVerified=True, overlappingUVRejected=True,
        preflightReasons=sorted({x[0] for x in invalid}), repairTargets=['skins','props','marks'],
        workflow=json.loads((out/'workflow.json').read_text('utf8')) if args.browser else None), ensure_ascii=False, indent=2), 'utf8')
    print('Passed native candidate sampling, one build, three poses, changed bone and masked UV round trip.')


if __name__ == '__main__':
    main()

