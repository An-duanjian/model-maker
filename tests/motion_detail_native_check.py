"""Verify the new authoring paths against the 205420 bundle using only temporary works."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'battle_assets'))
from studio_project import open_work, save_as, seam_scans
from studio_motion import grid_value, source_clip, with_channels
from studio_motion_pose import skin_data, skin_points
from studio_pose_library import pose_library, saved_poses, slot_at_frame
from studio_swaps import prepare
from model_observe import pose_sample
import numpy as np


def check(app, dest, ui):
    d = app.draft()
    parts = {p['name'].split('_')[-1]:p for p in app.by_part.values()}
    hair = parts['p026']
    root, end = 'b0495_joint_hairBack_L_A_a', hair['anchor']
    base = {'clip':'wait','root':root,'end':end,'frame':30,'fields':['rotate']}
    key = pose_library(app,d,{**base,'op':'pose-save','name':'native smoke'})['id']
    apply = {'op':'pose-apply','id':key,'frame':8,'clip':'wait','amount':.5,'writableOnly':False}
    assert not pose_library(app,d,apply | {'amount':0})['changed']
    pose = pose_library(app,d,apply)
    assert len(pose['changed']) == 6 and not pose['blocked']
    d = with_channels(d,'wait',pose['channels'])
    rate = app.clip_rates['wait']
    for token in pose['changed']:
        original = source_clip(app,d,'wait','base')['tracks']
        old = grid_value(original,token,8/rate)
        delta = (grid_value(original,token,30/rate)-old+180)%360-180
        new = source_clip(app,d,'wait','draft')['tracks']
        assert abs(grid_value(new,token,8/rate)-old-delta*.5) < 1e-5
        assert abs(grid_value(new,token,7/rate)-grid_value(original,token,7/rate)) < 1e-5

    arms = ['b0397_joint_arm_L/rotate/value','b0407_joint_arm_R/rotate/value']
    if ui:
        timed = json.loads((ui/'retimed.json').read_bytes())
        assert set(timed) == set(arms)
    else:
        timed = {}
        for tok in arms:
            ch = app.clip('spell')['channels'][tok]
            timed[tok] = [[t,v] for t,v in zip(ch['times'],ch['values'])]
            timed[tok][3][0] = 4/app.clip_rates['spell']
    d = with_channels(d,'spell',timed)
    target, donor = parts['p289']['name'], parts['p117']['name']
    alt = prepare(app,d,{'op':'swap','part':target,'donor':donor,'clip':'spell','frames':[5,12]})['value']
    with_slot = d | {'swaps':{target:alt}}
    slot_id = pose_library(app,with_slot,{'op':'pose-save','name':'single display','clip':'spell','frame':8,
                                          'root':root,'end':root,'fields':['rotate'],'includeSlot':True,'part':target})['id']
    replay = {'op':'pose-apply','clip':'spell','frame':4,'id':slot_id,'includeSlot':True,'amount':1,'writableOnly':True}
    assert 'slot' not in pose_library(app,d,replay | {'amount':.5})
    slot = pose_library(app,d,replay)['slot']
    assert slot['value']['frames'] == [4,4] and slot['value']['donor'] == donor
    d = d | {'swaps':{target:slot['value']}}
    try: slot_at_frame(alt,'spell',8,None)
    except ValueError: pass
    else: raise AssertionError('An existing display interval was split')
    app.validate(d)

    saved = open_work(Path(save_as(app,dest,'reopen',d)['path']))
    assert saved.draft() == d and saved_poses(saved) == saved_poses(app)
    assert pose_library(saved,d,apply)['channels'] != pose['channels']  # A second 50% mix advances towards the stored pose.
    backup = saved.attachment_pins()
    if backup:
        assert backup == app.attachment_pins()
        legacy = {k:backup[k] for k in ('baseline','parts','pins')}
        assert saved.attachment_pins(legacy) == legacy
        assert saved.attachment_pins(backup) == backup
        if ui:
            assert len(backup['pairs']) == 2
            scans = seam_scans(saved,app.draft())
            assert any(len(s.get('points',[])) == 2 and s.get('nativeFrames') for s in scans)
    frames = [('wait',7),('wait',8),('wait',9),('spell',3),('spell',4),('spell',5)]
    native = saved.compare_pose({'draft':d,'frames':[{'clip':c,'time':f/app.clip_rates[c]} for c,f in frames]})
    assert native['source'] == 'candidate'
    raw_errors, delta_from_source = {},{}
    for raw,(clip,f) in zip(native['frames'],frames):
        assert not raw['issues'], raw['issues']
        sample = raw['time']
        tracks = source_clip(saved,d,clip,'draft')['tracks']
        before = source_clip(saved,d,clip,'base')['tracks']
        mats = pose_sample(saved.pose_data['bones'],tracks,sample)
        old = pose_sample(saved.pose_data['bones'],before,sample)
        check_parts = [hair] if clip == 'wait' else [p for p in parts.values() if p['anchor'] in {t.split('/')[0] for t in arms} and p['name'] in raw['positions']]
        assert check_parts
        errs, moves = [],[]
        for p in check_parts:
            skin = skin_data(saved,p,d)
            expected = skin_points(skin,mats)
            got = np.reshape(raw['positions'][p['name']],(-1,2))
            errs.append(float(np.linalg.norm(expected-got,axis=1).max()))
            moves.append(float(np.linalg.norm(expected-skin_points(skin,old),axis=1).max()))
        raw_errors[f'{clip} F{f}'] = max(errs)
        delta_from_source[f'{clip} F{f}'] = max(moves)
        assert max(errs) < .002,(clip,f,max(errs))
        active = int(clip=='spell' and f==4)
        assert raw['opacity']['swap_'+target] == active and raw['opacity'][target] == 1-active
    assert delta_from_source['wait F8'] > .1 and delta_from_source['spell F3'] > .1
    return {'nativeVertexMaxErrors':raw_errors,'movementFromOriginal':delta_from_source,
            'poseChannels':len(pose['changed']),'displayFrame':4,'candidateSHA256':native['frames'][0]['sha256'],
            'reopened':True,'restoredLegacyPins':bool(backup),'savedNativeSeams':bool(ui),'runtimePlaybackVerified':False}


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('work',type=Path)
    p.add_argument('--ui-results',type=Path)
    p.add_argument('--report',type=Path)
    args = p.parse_args()
    original = open_work(args.work)
    file = original.output/'draft.json'
    before = hashlib.sha256(file.read_bytes()).digest()
    with tempfile.TemporaryDirectory() as directory:
        dest = Path(directory)
        app = open_work(Path(save_as(original,dest,'copy',original.draft())['path']))
        result = check(app,dest,args.ui_results)
    assert hashlib.sha256(file.read_bytes()).digest() == before
    text = json.dumps(result,ensure_ascii=False,indent=2)
    if args.report: args.report.write_text(text,'utf8')
    print(text)

