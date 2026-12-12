"""Run the motion authoring regression against a disposable copy of the 205420 white-shawl work."""
import argparse
import base64
import copy
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'battle_assets'))
from visual_studio import Studio
import numpy as np
from PIL import Image
from model_observe import Observation, pose_sample
from studio_motion import blend, branch, dependencies, grid_value, decisions, record_decision, reference, register_reference, source_clip, trajectory, with_channels
from studio_motion_pose import borrow, catalogue, chain_for, pinned, projected_axis, sample_edited, skin_data, skin_points, solve_ik
from studio_observation import packet
from studio_project import open_work, save_as
from studio_proposals import preview
from studio_swaps import prepare


def unnamed_rig():
    bones = [{'name':'A','scaleX':1.2}, {'name':'B','parent':'A','x':18,'y':4},
             {'name':'C','parent':'B','x':14,'y':1}]
    base = {b['name']:{kind:[{'time':tm, **value} for tm in (0,1)] for kind,value in
            [('rotate',{'value':0}), ('translate',{'x':0,'y':0}), ('scale',{'x':1,'y':1})]} for b in bones}
    source = copy.deepcopy(base)
    source['A']['translate'] = [{'x':6,'y':-3}]
    source['A']['scale'] = [{'x':1.12,'y':.94}]
    app = SimpleNamespace(pose_data={'bones':bones}, bone_names=set(base), by_part={}, clip_rates={'main':5,'ref':5},
                          doc={'animations':{'main':{'bones':base},'ref':{'bones':source}}},
                          mapping={'animations':{k:{'duration':1} for k in ('main','ref')}})
    channels = {f'{n}/{kind}/{ax}':{'times':[0,1],'whole':False}
                for n,track in base.items() for kind,values in track.items() for ax in values[0] if ax!='time'}
    app.clip = lambda name:{'channels':channels}
    prop = {'bone':'C','tr':[0,1,2],'xy':[0,0,4,0,0,6],'angle':90,'scale':2,'x':2,'y':3}
    draft = {'keys':{},'props':{'ribbon':prop}}
    transfer = borrow(app,draft,{'clip':'main','frame':2,'source':'base','referenceClip':'ref','referenceFrame':3,
                                 'root':'C','end':'C','referenceRoot':'A','referenceEnd':'A','fields':['translate','scale']})
    after = source_clip(app, with_channels(draft,'main',transfer['channels']), 'main','draft')['tracks']
    for field, value in [('translate/x',6),('translate/y',-3),('scale/x',1.12),('scale/y',.94)]:
        assert abs(grid_value(after,'C/'+field,.4)-value)<1e-8
    # The driver is below an actively rotating parent. Its displacement is expressed in world pixels.
    target = sample_edited(bones, base, .4, {'A/rotate/value':17})['C']['world']
    tip = np.add(target[4:],[4,-3])
    local = [-4,5.4]  # triangle barycenter [.2,.3,.5], rotated/scaled/translated by the attachment
    surface = tip + np.reshape(target[:4],(2,2)) @ local
    rows = [{'bone':'C','target':tip.tolist()}, {'part':'ribbon','point':{'triangle':0,'bary':[.2,.3,.5]},'target':surface.tolist()}]
    solved = solve_ik(app,draft,{'clip':'main','frames':[2,2],'writableOnly':True,'driver':'B','offset':[4,-3],
                                 'constraints':[r | {'root':'A','end':'A'} for r in rows]})
    assert not solved['blocked'] and solved['peak']<.001
    edited = source_clip(app, with_channels(draft,'main',solved['channels']), 'main','draft')['tracks']
    world = pose_sample(bones,edited,.4)['C']['world']
    assert np.linalg.norm(np.subtract(world[4:],tip))<.001
    assert np.linalg.norm(world[4:]+np.reshape(world[:4],(2,2))@local-surface)<.001
    return {'translationAndScale':transfer['changed'], 'attachmentResidual':solved['peak']}


def general_rig(app, draft):
    clip, frame = 'spell', 8
    tm = frame / app.clip_rates[clip]
    tracks = source_clip(app, draft, clip, 'draft')['tracks']
    bones = app.pose_data['bones']
    arm, hair = [next(p for p in app.by_part.values() if p['name'].endswith('_p'+i)) for i in ('294','026')]
    arm_chain = chain_for(app, arm['name'])
    hair_chain = branch(bones, 'b0495_joint_hairBack_L_A_a', hair['anchor'])
    changes = {n+'/rotate/value': grid_value(tracks, n+'/rotate/value', tm) + delta
               for n, delta in [(arm['anchor'], 5), (hair_chain[-2], -3)]}
    posed = sample_edited(bones, tracks, tm, changes)
    req = {'clip':clip, 'frames':[frame,frame], 'writableOnly':True}
    rows, expected = [], []
    for mesh, chain, labels in [(arm, arm_chain, ['袖口','袖边']), (hair, hair_chain, ['发束末端'])]:
        xy = skin_points(skin_data(app, mesh, draft), posed)
        tri = np.reshape(mesh['triangles'], (-1,3))
        centers = xy[tri].mean(axis=1)
        for i, label in enumerate(labels):
            idx = int((np.argmin if i else np.argmax)(centers[:,0]))
            point = {'triangle':idx, 'bary':[1/3]*3}
            target = centers[idx]
            expected.append(target)
            # A shared joint on two different-length paths. One target follows a real bone.
            space = arm_chain[0] if label=='袖边' else ''
            if space:
                mat = posed[space]['world']
                target = np.linalg.solve(np.reshape(mat[:4],(2,2)), target-mat[4:])
            rows.append({'part':mesh['name'], 'point':point, 'root':chain[-1] if i else chain[0],
                         'end':chain[-1], 'label':label, 'space':space, 'target':target.tolist()})
    rows.append({'root':arm_chain[0],'end':arm_chain[-1],'bone':arm['anchor'],
                 'label':'接缝支点','target':posed[arm['anchor']]['world'][4:]})
    result = solve_ik(app, draft, req | {'constraints': rows})
    assert not result['blocked'] and result['peak'] < .001 and len(result['points']) == 4, result
    edited = with_channels(draft, clip, result['channels'])
    app.validate(edited)
    reread = app.compare_pose({'draft':edited, 'frames':[{'clip':clip,'time':tm}]})['frames'][0]
    assert not reread['issues']
    native = []
    for p, goal in zip(rows, expected):
        mesh = app.by_part[p['part']]
        xy = np.reshape(reread['positions'][mesh['name']], (-1,2))
        actual = pinned(np.reshape(mesh['triangles'], (-1,3)), [p['point']], xy)[0]
        native.append(float(np.linalg.norm(actual-goal)))
    assert max(native) < .002, native

    # A bone origin cannot be moved by rotating that bone alone.
    origin = np.array(posed[arm['anchor']]['world'][4:])
    unreachable = {'root':arm['anchor'], 'end':arm['anchor'], 'bone':arm['anchor'],
                   'target':(origin+[7,0]).tolist()}
    fixed = solve_ik(app, draft, req | {'constraints':[unreachable]})
    assert not fixed['changed'] and abs(fixed['peak']-7) < 1e-5

    # Explicit cross-part mapping does not assume matching bone names or a fixed chain length.
    ref_end = 'b0407_joint_arm_R'
    op = {'clip':clip, 'frame':frame, 'source':'base', 'referenceClip':'wait', 'referenceFrame':30,
          'referenceRoot':ref_end, 'referenceEnd':ref_end, 'root':arm['anchor'], 'end':arm['anchor']}
    transfer = borrow(app, draft, op)
    assert transfer['changed']==[arm['anchor']+'/rotate/value'] and not transfer['blocked']
    dest = source_clip(app, with_channels(draft,clip,transfer['channels']),clip,'draft')['tracks']
    paths = dependencies(bones,[ref_end,arm['anchor']])
    source = pose_sample(paths,source_clip(app,draft,'wait','base')['tracks'],30/app.clip_rates['wait'])
    dest = pose_sample(paths,dest,tm)
    a,b = projected_axis(source,[ref_end],0), projected_axis(dest,[arm['anchor']],0)
    assert np.dot(a,b)/(np.linalg.norm(a)*np.linalg.norm(b)) > .999999
    try:
        borrow(app,draft,op | {'end':arm['anchor'], 'root':arm_chain[0]})
    except ValueError as error:
        assert '骨数' in str(error)
    else:
        raise AssertionError('Accepted an ambiguous chain mapping')
    return {'constraints':[p['label'] for p in rows], 'nativeSurfaceResiduals':native,
            'peak':result['peak'], 'unreachableReported':fixed['peak'], 'chainLengths':[1,len(arm_chain),len(hair_chain)],
            'manualTransfer':[ref_end,arm['anchor']], 'sha256':reread['sha256']}


def check(app, draft, mother, temp):
    find=lambda n: next(p for k,p in app.by_part.items() if k.endswith('_p'+n))
    left, right, donor = find('289'),find('049'),find('117')
    sha=register_reference(app,mother,temp)['sha']
    frames=[0,round(app.clip_rates['wait']*app.mapping['animations']['wait']['duration'])]
    op={'clip':'wait','root':'b0495_joint_hairBack_L_A_a','end':'b0592_joint_hairBack_L_A_f',
        'frames':frames,'source':'game','mode':'amplitude','strength':.8}
    changed=blend(app,draft,op)
    assert len(changed['changed'])==6 and not changed['blocked']
    edited=with_channels(draft,'wait',changed['channels'])
    head=next(b for b in app.bone_names if b.endswith('_joint_head'))
    trace=trajectory(app,edited,op|{'relative':head})
    assert trace['peak']>1 and len(trace['samples'])==frames[1]+1
    restored=blend(app,edited,op|{'mode':'delta','strength':0})
    assert with_channels(edited,'wait',restored['channels'])==draft
    middle=blend(app,edited,op|{'mode':'delta','strength':.5,'frames':[38,56]})
    cropped=with_channels(edited,'wait',middle['channels'])
    for token in middle['changed']:
        for f in (0,32,37,57,76,130):
            tm=f/app.clip_rates['wait']
            assert abs(grid_value(source_clip(app,edited,'wait','draft')['tracks'],token,tm)
                       -grid_value(source_clip(app,cropped,'wait','draft')['tracks'],token,tm))<1e-5
    record_decision(app,edited,'wait','不通过','测试版本')
    assert 'wait' not in decisions(app,draft) and decisions(app,edited)['wait']['status']=='不通过'
    img=BytesIO(); Image.new('RGBA',(8,8)).save(img,'PNG')
    view={'clip':'wait','time':0,'scope':'selection','part':left['name']}
    key='local-regression'
    _,data=packet(app,{'draft':edited,'view':view,'frame':base64.b64encode(img.getvalue()).decode()},key)
    obs_file=temp/'obs.zip';obs_file.write_bytes(data);obs=Observation(obs_file)
    assert obs.action('wait','game')['tracks']==source_clip(app,draft,'wait','game')['tracks']
    assert obs.action('wait','game')['tracks']!=obs.action('wait')['tracks']
    proposal=obs.proposal('单链恢复',[op|{'op':'action.chain','mode':'delta','strength':0,'referenceSHA256':sha}])
    res=preview(app,{'draft':edited,'proposal':proposal},key)
    assert res['motionKeys']=={'wait':{}} and len(res['changes'][0]['poses'])==3
    try: preview(app,{'draft':draft,'proposal':proposal},key)
    except ValueError as ex: assert '依赖已变化' in str(ex)
    else: raise AssertionError('An old snapshot accepted a new action')
    variants=catalogue(app,draft,{'part':left['name'],'source':'game'})['rows']
    intervals=next(row['spans'] for row in variants if row['part']==donor['name'] and row['clip']=='attack_q02')
    assert [7,33] in intervals
    pose=borrow(app,draft,{'clip':'spell','frame':8,'referenceClip':'attack_q02','referenceFrame':20,'source':'game',
                           'variant':donor['name'],'part':left['name']})
    assert len(pose['changed'])==3 and not pose['blocked']
    app.validate(with_channels(draft,'spell',pose['channels']))
    clip='spell'; f=2; rate=app.clip_rates[clip]
    mats=pose_sample(app.pose_data['bones'],source_clip(app,draft,clip,'draft')['tracks'],f/rate)
    legs=[]
    for p in (left,right):
        xy=skin_points(skin_data(app,p),mats); triangles=np.reshape(p['triangles'],(-1,3))
        centers=xy[triangles].mean(axis=1)
        markers=[{'triangle':int(fn(centers[:,0])),'bary':[1/3]*3} for fn in (np.argmin,np.argmax)]
        goals=pinned(triangles,markers,xy)+[.5,.8]
        hip,knee,ankle=[np.array(mats[n]['world'][4:]) for n in chain_for(app,p['name'])]
        ray=ankle-hip; v=knee-hip
        side=1 if (v-ray*(v@ray)/(ray@ray))[0]>=0 else -1
        legs.append({'part':p['name'],'markers':markers,'targets':goals.tolist(),'side':side})
    ik={'clip':clip,'frames':[f,f+2],'legs':legs,'pelvis':'b0024_joint_hip','offset':[0,0]}
    blocked=solve_ik(app,draft,ik|{'offset':[0,-2]})
    assert 'b0024_joint_hip/translate/y' in blocked['blocked'] and blocked['temporary']
    left_ik=solve_ik(app,draft,ik|{'legs':legs[:1]})
    assert not left_ik['blocked'] and left_ik['peak']<.05
    both=solve_ik(app,draft,ik|{'writableOnly':True})
    assert not both['blocked'] and both['held'] and both['changed']
    native_draft=with_channels(edited,clip,both['channels'])
    swap=prepare(app,native_draft,{'op':'swap','clip':clip,'part':left['name'],'donor':donor['name'],'frames':[5,12]})['value']
    native_draft=native_draft|{'swaps':{left['name']:swap}}
    app.validate(native_draft)
    invalid=copy.deepcopy(native_draft);invalid['swaps'][left['name']]['frames']=[-1,2]
    assert any(i['code']=='swap.invalid' for i in app.preflight(invalid)['issues'])
    saved=Path(save_as(app,temp,'reopen',native_draft)['path'])
    reopened=open_work(saved)
    assert reopened.draft()==native_draft and reference(reopened)['sha']==sha
    assert decisions(reopened,edited)['wait']['status']=='不通过'
    times=[(clip,x) for x in [2,3,4,4.75,5,9.5,12.9,13]]+[('wait',15),('attack_q02',20)]
    reread=app.compare_pose({'draft':native_draft,'frames':[{'clip':c,'time':n/app.clip_rates[c]} for c,n in times]})
    native_peak=0
    per_foot={p['name']:0 for p in (left,right)}
    for r,(c,n) in zip(reread['frames'],times):
        assert not r['issues'],r['issues']
        expected=c==clip and 5<=n<13
        assert [r['opacity'][k] for k in (left['name'],'swap_'+left['name'])]==[int(not expected),int(expected)]
        if c==clip and n in (2,3,4):
            for p,pin in zip((left,right),legs):
                xy=np.reshape(r['positions'][p['name']],(-1,2));tri=np.reshape(p['triangles'],(-1,3))
                distance=np.linalg.norm(pinned(tri,pin['markers'],xy)-pin['targets'],axis=1)
                peak=float(max(distance))
                per_foot[p['name']]=max(per_foot[p['name']],peak)
                native_peak=max(native_peak,peak)
    assert abs(native_peak-both['peak'])<.002,(native_peak,both['peak'])
    assert per_foot[left['name']]<.002
    return {'gameSHA256':sha,'hair':{'channels':len(changed['changed']),'samples':len(trace['samples']),
        'max':trace['peak'],'frame':trace['worstFrame'],'completeDraftRestored':True},
        'pose':{'variant':'p117','target':'p289','reference':'attack_q02','frame':20,'spans':intervals,'writableRotations':pose['changed']},
        'ik':{'leftPreviewResidual':left_ik['peak'],'twoFootPreviewResidual':both['peak'],'twoFootNativeResidual':native_peak,
              'heldRotations':both['held'],'nativePeakPerFoot':{k.split('_')[-1]:v for k,v in per_foot.items()},'pelvisBlock':blocked['blocked']},
        'swap':{'interval':[5,12],'verifiedPoses':times},'candidateSHA256':reread['frames'][0]['sha256'],
        'agent':{'restoredChannels':len(res['changes'][0]['channels']),'worstFrames':res['changes'][0]['poses'],'staleRejected':True},
        'generalRig':general_rig(app,draft), 'unnamedRig':unnamed_rig(), 'runtimePlaybackVerified':False}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work',type=Path)
    parser.add_argument('--report',type=Path)
    args=parser.parse_args()
    mother=args.work.resolve()
    original=open_work(mother)
    watched=[original.output/'draft.json',original.actor.path]
    before=[sha256(p.read_bytes()).hexdigest() for p in watched]
    with TemporaryDirectory(prefix='modelmaker-motion-') as tmp:
        folder=Path(tmp)
        copy_path=save_as(original,folder,'fixture',original.draft())['path']
        actor=open_work(Path(copy_path))
        report=check(actor,actor.draft(),mother,folder)
    assert before==[sha256(p.read_bytes()).hexdigest() for p in watched]
    report['motherDraftSHA256']=before[0]
    output=json.dumps(report,ensure_ascii=False,indent=2)
    if args.report: args.report.write_text(output,'utf8')
    print(output)

