"""Build a separate actor/NP Sequence pair to test one additional named action offline."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import tempfile

from contract import Bundle, clip_states, ref, require, sha
from studio_project import draft_digest, open_work


def build_probe(app, clip, event, name, output):
    output = output.resolve()
    require(output.parent.is_dir() and not output.exists(), '请选择现有父目录中的新输出目录')
    require(clip in app.mapping['animations'] and app.np, '小样需要角色动作和配套宝具 Sequence')
    require(isinstance(name,str) and 0 < len(name.strip()) <= 96 and name == name.strip(), '请输入新动作名称')
    original = app.npd['events'].get(event,{})
    require(original.get('class')=='USFGOChrPlayAnimEvent' and original.get('target')=='/Actor',
            '请选择一个发给 /Actor 的角色播放事件')
    draft = app.draft()
    app.validate(draft)
    clip_id = int(app.mapping['animations'][clip]['pathID'])
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        temp = Path(tmp)
        intermediate = temp / 'source'
        inputs = intermediate / 'inputs'
        inputs.mkdir(parents=True)
        actor_path = app._build_actor(draft,intermediate,inputs) if app.actor_changed(draft) else app.actor.path
        actor = Bundle(actor_path,'actor')
        sequence_path = app.np / 'source/sequence.bundle'
        # Use the same NP event edits and camera keys as a formal build.
        if draft['events'] or draft['cameraKeys'] or draft['cameras'] or any(k.startswith('n') for k in draft['textures']):
            report = app._build_np(draft,intermediate,inputs)
            sequence_path = Path(report['output']) / 'NoblePhantasm/Sequence' / Bundle(sequence_path,'sequence').id
        seq = Bundle(sequence_path,'sequence')
        original_states = clip_states(actor)
        require(name not in {s['name'] for group in original_states.values() for s in group}
                and not any(o.read().m_Name==name for o in actor.of('AnimationClip')), '新动作名称已存在')
        owners = [(actor.obj[int(k)],s) for k,g in original_states.items() for s in g if int(s['clip'])==clip_id]
        require(len(owners)==1, '原片段须能定位到唯一的 SimpleAnimation 状态')
        owner, old_state = owners[0]
        tree = owner.read_typetree()
        state = deepcopy(next(s for s in tree['m_States'] if s['name']==old_state['name']))
        template = actor.obj[clip_id]
        clip_tree = template.read_typetree()
        new_id = actor.clone(template,clip_tree | {'m_Name':name})
        state.update(name=name,clip=ref(new_id))
        tree['m_States'].append(state)
        actor.edit(owner,tree)
        actor.preload_with(app.mapping['sourceRoot']['gameObjectID'],'缺少角色预制体预加载范围')
        obj = seq.obj[int(event)]
        event_tree = obj.read_typetree()
        previous = event_tree['animationName']
        seq.edit(obj,event_tree | {'animationName':name})
        stage = temp/'candidate'
        actor_out = stage/'Servants'/actor.id
        sequence_out = stage/'NoblePhantasm/Sequence'/seq.id
        for source,dest in [(actor,actor_out),(seq,sequence_out)]:
            raw,_ = source.encode()
            dest.parent.mkdir(parents=True)
            dest.write_bytes(raw)
        opened = Bundle(actor_out,'actor')
        actual = clip_states(opened)
        expected = deepcopy(original_states)
        expected[str(owner.path_id)].append({'name':name,'clip':str(new_id)})
        require(actual==expected and opened.obj[new_id].read_typetree()['m_Name']==name, '角色状态与片段回读失败')
        require(Bundle(sequence_out,'sequence').obj[int(event)].read_typetree()['animationName']==name,'调用方回读失败')
        proof={'project':app.fp,'draftSHA256':draft_digest(draft),'event':event,'target':'/Actor',
               'previousCall':previous,'state':name,'controllerPathID':str(owner.path_id),
               'sourceClip':clip,'sourceClipPathID':str(clip_id),'newClipPathID':str(new_id),
               'filesSHA256':{p.relative_to(stage).as_posix():sha(p.read_bytes()) for p in (actor_out,sequence_out)},
               'runtimePlaybackVerified':False}
        (stage/'action-probe.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2),'utf8')
        stage.rename(output)
    return proof


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--clip',required=True)
    parser.add_argument('--event',required=True)
    parser.add_argument('--name',required=True)
    args=parser.parse_args()
    app=open_work(args.work.resolve())
    print(json.dumps(build_probe(app,args.clip,args.event,args.name,args.output),ensure_ascii=False,indent=2))
