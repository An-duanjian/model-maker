"""Action references, versioned artistic reviews and reversible edits to existing curves."""
from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3
import zlib

from analysis.spine_bridge.writeback import verify_project
from contract import require
from model_observe import channel_sample, pose_sample, preview_tracks
from studio_project import current_work, draft_digest, work_paths


def db_path(app):
    return app.output / 'motion.sqlite3'


def register_reference(app, path, cache):
    from studio_workbench import import_actor, local_path
    path = Path(str(path).strip().strip('"'))
    path = local_path(str(path), '原包或造型母版', directory=not path.is_file())
    if path.is_file():
        folder = import_actor(path, cache)
    elif (path/'model-maker.project.json').is_file():
        _, folder, _, _ = work_paths(path)
    else:
        folder = path
    _, manifest, mapping, doc = verify_project(folder)
    require(str(mapping['model']) == str(app.mapping['model']) and doc['bones'] == app.doc['bones']
            and mapping['pixelsPerUnit'] == app.mapping['pixelsPerUnit'],
            '参照角色、骨架设置姿势或模型比例不匹配')
    require(all(k in mapping['attachments'] and mapping['attachments'][k]['vertexIDs'] == a['vertexIDs']
                for k,a in app.mapping['attachments'].items()), '参照的模型分片拓扑不匹配')
    meta = {'label':path.name, 'sha':manifest['sourceSha256']}
    with closing(sqlite3.connect(db_path(app))) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS reference (clip TEXT PRIMARY KEY, data BLOB)')
        db.execute('DELETE FROM reference')
        db.execute('INSERT INTO reference VALUES (?,?)',('', json.dumps(meta)))
        for name, value in doc['animations'].items():
            if name in app.mapping['animations']:
                item = {'tracks':value.get('bones',{}),'duration':mapping['animations'][name]['duration']}
                db.execute('INSERT INTO reference VALUES (?,?)',(name,zlib.compress(json.dumps(item,separators=(',',':')).encode(),1)))
    return meta


def reference(app, clip=''):
    if db_path(app).is_file():
        with closing(sqlite3.connect(db_path(app))) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reference'").fetchone():
                row = db.execute('SELECT data FROM reference WHERE clip=?',(clip,)).fetchone()
                if row:
                    return json.loads(zlib.decompress(row[0]) if clip else row[0])
    return None


def motion_revision(app, draft, clip):
    return draft_digest([app.man['sourceSha256'], clip, draft['keys'].get(clip,{}),
                         {k:v for k,v in draft.get('swaps',{}).items() if v['clip']==clip}])


def decisions(app, draft):
    saved = {}
    if db_path(app).is_file():
        with closing(sqlite3.connect(db_path(app))) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='verdict'").fetchone():
                saved = {(k,r):{'status':s,'note':n} for k,r,s,n in db.execute('SELECT * FROM verdict')}
    result = {}
    root, _ = current_work(app)
    report = root/'动作验收/动作回读记录.json' if root else None
    if report and report.is_file():
        legacy = json.loads(report.read_text('utf-8-sig'))
        # Existing reports bind a verdict to a saved draft. Never attach it to a newer motion.
        disk = app.draft()
        verdict = legacy.get('用户动作验收',{})
        if verdict and legacy.get('draftSHA256')==draft_digest(disk):
            for c in verdict.get('范围',[]):
                if c in app.clip_rates:
                    result[c] = (motion_revision(app,disk,c),{'status':verdict['结论'],'note':verdict.get('反馈','')})
                    if (c,result[c][0]) not in saved:
                        record_decision(app,disk,c,result[c][1]['status'],str(result[c][1]['note']))
    for c in app.clip_rates:
        rev=motion_revision(app,draft,c)
        value=saved.get((c,rev)) or (result[c][1] if c in result and result[c][0]==rev else None)
        if value: result[c]=value
        else: result.pop(c,None)
    return result


def record_decision(app,draft,clip,status,note):
    require(clip in app.clip_rates and status in ('通过','不通过','待评') and isinstance(note,str) and len(note)<=1000,'无效的动作验收记录')
    with closing(sqlite3.connect(db_path(app))) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS verdict (clip TEXT, revision TEXT, status TEXT, note TEXT, PRIMARY KEY(clip,revision))')
        db.execute('INSERT OR REPLACE INTO verdict VALUES (?,?,?,?)',(clip,motion_revision(app,draft,clip),status,note))
    return {'status':status,'note':note}


def source_clip(app,draft,clip,source):
    require(clip in app.clip_rates and source in ('game','base','draft'),'请选择动作来源')
    base=app.doc['animations'][clip].get('bones',{})
    if source=='game':
        value=reference(app,clip)
        require(value,'请先登记含此动作的原包或造型母版')
        return value
    tracks=preview_tracks(base,draft['keys'][clip]) if source=='draft' and draft['keys'].get(clip) else base
    return {'duration':app.mapping['animations'][clip]['duration'],'tracks':tracks}


def branch(bones,root,end=None):
    parents={b['name']:b.get('parent') for b in bones}
    if root=='*': return list(parents)
    require(root in parents,'没有选中骨链起点')
    if end:
        path=[]
        node=end
        while node in parents:
            path.append(node)
            if node==root: return path[::-1]
            node=parents[node]
        raise ValueError('末骨不在起点的后代中')
    names={root}
    for n,p in parents.items():
        if p in names: names.add(n)
    return [n for n in parents if n in names]


def dependencies(bones,names):
    chosen=set(names)
    for b in reversed(bones):
        if b['name'] in chosen: chosen.add(b.get('parent'))
    return [b for b in bones if b['name'] in chosen]


def field_curve(tracks,token):
    bone,kind,axis=token.split('/')
    row=tracks.get(bone,{})
    split=kind+axis in row
    return row.get(kind+axis if split else kind,[]),'value' if split else axis,1 if kind=='scale' else 0


def frame_range(app,clip,frames):
    rate=app.clip_rates[clip]
    last=round(app.mapping['animations'][clip]['duration']*rate)
    require(isinstance(frames,list) and len(frames)==2 and all(type(i) is int for i in frames)
            and 0<=frames[0]<=frames[1]<=last,'帧段超出动作范围')
    return rate,last


def grid_value(curve,token,t):
    keys,field,default=field_curve(curve,token)
    return channel_sample(keys,t,field,default)


def patched_channel(channel, current, token, first, last, rate, final_frame, value_at, extra_times=()):
    """Preserve off-grid knots and both neighbours outside the edited frame window."""
    old=channel['times']
    lo,hi=first/rate,last/rate
    times=set(old)|{k.get('time',0) for k in field_curve(current,token)[0]}
    for f in range(max(0,first-1), min(final_frame,last+1)+1):
        tm=f/rate
        if old[0]+1e-6 < tm < old[-1]-1e-6 and not any(abs(tm-q)<1e-6 for q in times):
            times.add(tm)
    # Native off-grid samples can only be retained when accepted by the target codec.
    for tm in extra_times:
        if old[0]<tm<old[-1] and lo<=tm<=hi and abs(tm*rate-round(tm*rate))<1e-5:
            if not any(abs(tm-q)<1e-6 for q in times): times.add(tm)
    pairs=[]
    for tm in sorted(times):
        if not old[0]-1e-7<=tm<=old[-1]+1e-7: continue
        value=grid_value(current,token,tm)
        if lo-1e-5<=tm<=hi+1e-5: value=value_at(tm,value)
        pairs.append([tm,value])
    # A clip may outlast its last editable key. Such a channel holds its final
    # value and cannot represent a fresh change entirely beyond that key.
    for f in range(max(0,first-1),min(final_frame,last+1)+1):
        tm=f/rate
        if old[0]-1e-6<=tm<=old[-1]+1e-6: continue
        before=grid_value(current,token,tm)
        wanted=value_at(tm,before) if first<=f<=last else before
        actual=field_curve(current,token)[2] if tm<old[0] else pairs[-1][1]
        require(abs(actual-wanted)<1e-5,'原生通道的首尾保持段无法表示此变动：'+token)
    if channel['whole']:
        initial_offset=grid_value(current,token,old[0])-channel['values'][0]
        offsets=[v-grid_value(current,token,tm)+initial_offset for tm,v in pairs]
        require(max(offsets)-min(offsets)<1e-5,'整条偏移通道不能表示此帧段改动：'+token)
        return {str(i):v+offsets[0] for i,v in enumerate(channel['values'])} if abs(offsets[0])>1e-6 else None
    return pairs


def blend(app,draft,op):
    clip=op['clip']; rate,final=frame_range(app,clip,op['frames'])
    amount=op['strength']; mode=op.get('mode','delta')
    require(type(amount) in (int,float) and math.isfinite(amount) and 0<=amount<=3 and mode in ('delta','amplitude'),'摆幅倍率无效')
    names=set(branch(app.pose_data['bones'],op['root'],op.get('end')))
    source=op['source']
    require(source in ('base','game'),'请选择工程底包或已登记原包作为参照')
    ref=source_clip(app,draft,clip,source)
    require(abs(ref['duration']-app.mapping['animations'][clip]['duration'])<1e-4,'参照动作时长与目标不同')
    current=source_clip(app,draft,clip,'draft')['tracks']
    base=source_clip(app,draft,clip,'base')['tracks']
    channels=app.clip(clip)['channels']
    edits=dict(draft['keys'].get(clip,{})); changed=[]; blocked=[]
    start,stop=op['frames']; full=(start,stop)==(0,final)
    for token in app.mapping['animations'][clip]['channels']:
        bone,kind,_=token.split('/')
        if bone not in names or (mode=='amplitude' and kind!='rotate'):continue
        cr,rf=field_curve(current,token),field_curve(ref['tracks'],token)
        if full and mode=='delta' and amount==0 and rf==field_curve(base,token):
            if token in edits: del edits[token]; changed.append(token)
            continue
        if (mode=='delta' and (amount==1 or cr==rf)) or not (cr[0] or rf[0]):continue
        origin=grid_value(ref['tracks'],token,start/rate)
        def target(tm,old):
            rv=grid_value(ref['tracks'],token,tm)
            if mode=='delta':
                delta=old-rv
                if kind=='rotate': delta=(delta+180)%360-180
                return old+delta*(amount-1)
            return origin+(rv-origin)*amount
        # Inspect both knots and samples before calling a protected channel changed.
        times={min(f/rate,ref['duration']) for f in range(start,stop+1)}
        for keys in (rf[0],cr[0]):
            times.update(k.get('time',0) for k in keys if start-1e-5<=k.get('time',0)*rate<=stop+1e-5)
        if all(abs(target(t,v)-v)<1e-6 for t in times for v in [grid_value(current,token,t)]):continue
        if token not in channels: blocked.append(token); continue
        try:
            value=patched_channel(channels[token],current,token,start,stop,rate,final,target,times)
        except ValueError:
            blocked.append(token);continue
        if value is None: edits.pop(token,None)
        else: edits[token]=value
        changed.append(token)
    return {'channels':edits,'changed':changed,'blocked':blocked}


def relative(point,matrix):
    a,b,c,d,x,y=matrix; det=a*d-b*c
    if abs(det)<1e-8:return None
    u,v=point[0]-x,point[1]-y
    return [(d*u-b*v)/det, (a*v-c*u)/det]


def trajectory(app,draft,op):
    clip=op['clip']; rate,final=frame_range(app,clip,op['frames'])
    bones=app.pose_data['bones']
    chain=branch(bones,op['root'],op.get('end'))
    require(op['root']!='*','轨迹需要选一条骨链')
    if not op.get('end'):
        levels={op['root']:0}
        for b in bones:
            if b.get('parent') in levels: levels[b['name']]=levels[b['parent']]+1
        chain=branch(bones,op['root'],max(levels,key=levels.get))
    reference_bone=op.get('relative')
    require(not reference_bone or reference_bone in app.bone_names,'参照骨不存在')
    sample_names=list(dict.fromkeys([chain[0],chain[len(chain)//2],chain[-1]]))
    bones=dependencies(app.pose_data['bones'],sample_names+[reference_bone])
    ref=source_clip(app,draft,clip,op['source']);current=source_clip(app,draft,clip,'draft')
    require(abs(ref['duration']-current['duration'])<1e-4,'两段动作的时长不同')
    curves=[];largest=(-1,None)
    for f in range(op['frames'][0],op['frames'][1]+1):
        t=min(f/rate,current['duration']); pair=[]
        for action in (ref,current):
            mats=pose_sample(bones,action['tracks'],t)
            basis=mats[reference_bone]['world'] if reference_bone else [1,0,0,1,0,0]
            pair.append([relative(mats[n]['world'][4:],basis) for n in sample_names])
        distances=[math.dist(a,b) if a and b else None for a,b in zip(*pair)]
        peak=max((v for v in distances if v is not None),default=-1)
        if peak>largest[0]:largest=(peak,f)
        curves.append({'frame':f,'reference':pair[0],'draft':pair[1],'distance':distances})
    return {'bones':sample_names,'samples':curves,'worstFrame':largest[1],'peak':max(0,largest[0])}


def status(app,draft):
    return {'game':reference(app),'base':{'label':app.model.name,'sha':app.man['sourceSha256']},
            'draft':draft_digest(draft),'revisions':{c:motion_revision(app,draft,c) for c in app.clip_rates},'decisions':decisions(app,draft)}


def guide_registration(app,draft,req,save=False):
    clip,frame,part=req['clip'],req['frame'],req['part']
    frame_range(app,clip,[frame,frame])
    require(part in app.by_part or part in draft.get('props', {}) or part in draft.get('marks', {}), '补画分片不存在')
    key=draft_digest([app.fp,draft_digest(draft),clip,frame,part])
    with closing(sqlite3.connect(db_path(app))) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS guide (id TEXT PRIMARY KEY, registration TEXT)')
        if save:
            cam=req['registration']
            require(set(cam)=={'width','height','x','y','s'} and cam['width']==cam['height']==512
                    and all(math.isfinite(q) for q in cam.values()) and 0<cam['s']<1e6,'补画画布变换无效')
            db.execute('INSERT OR REPLACE INTO guide VALUES (?,?)',(key,json.dumps(cam)))
        row=db.execute('SELECT registration FROM guide WHERE id=?',(key,)).fetchone()
        require(row,'请先在当前草稿、动作和帧导出这张分片的参照包')
        return {'id':key,'camera':json.loads(row[0])}


def guide_pack(app,draft,req):
    import base64, io
    from zipfile import ZipFile, ZIP_DEFLATED
    from PIL import Image
    images={}
    for k in ('part','context','guide'):
        raw=base64.b64decode(req['images'][k],validate=True)
        with Image.open(io.BytesIO(raw)) as im:
            require(im.format=='PNG' and im.size==(512,512),'参照图尺寸无效')
            im.verify()
        images[k]=raw
    note=req['prompt']
    require(isinstance(note,str) and len(note)<=3000,'补画提示词无效')
    reg=guide_registration(app,draft,req,True)
    meta={k:req[k] for k in ('part','clip','frame','landmarks','depth','overlap')}
    if 'seams' in req:
        marks=req['seams']
        require(isinstance(marks,dict) and isinstance(marks.get('points'),list)
                and 1<=len(marks['points'])<=24 and len(json.dumps(marks))<=64000,'补画接缝记录无效')
        meta['seams']=marks
    meta.update(project=app.fp,sourceSHA256=app.man['sourceSha256'],registration=reg,chain=req.get('chain', []))
    out=io.BytesIO()
    with ZipFile(out,'w',ZIP_DEFLATED) as z:
        for k,raw in images.items():z.writestr(k+'.png',raw)
        z.writestr('pose.json',json.dumps(meta,ensure_ascii=False,indent=2))
        z.writestr('提示词.txt',note)
    return out.getvalue()


def dispatch(app,req,cache):
    op=req['op']; draft=req.get('draft')
    if op=='register':return register_reference(app,req['path'],cache)
    if draft is not None:app.validate(draft)
    if op=='guide': return guide_pack(app,draft,req)
    if op=='registration': return guide_registration(app,draft,req)
    if op=='custom':
        reg=guide_registration(app,draft,req)
        require(req.get('registration')==reg['camera'],'补画画布与登记的原帧不符')
    if op in ('pose-list','pose-save','pose-apply','pose-delete'):
        from studio_pose_library import pose_library
        return pose_library(app,draft,req)
    if op=='status':return status(app,draft)
    if op=='verdict':return record_decision(app,draft,req['clip'],req['status'],req['note'])
    if op=='source':return source_clip(app,draft,req['clip'],req['source'])
    if op=='trajectory':return trajectory(app,draft,req)
    if op in ('swap','custom'):
        from studio_swaps import prepare
        return prepare(app,draft,req)
    from studio_motion_pose import motion_pose
    result=blend(app,draft,req) if op=='blend' else motion_pose(app,draft,req)
    if 'channels' in result:
        app.validate(with_channels(draft,req['clip'],result['channels']))
    return result


def with_channels(draft,clip,channels):
    keys=dict(draft['keys'])
    if channels: keys[clip]=channels
    else: keys.pop(clip,None)
    return draft | {'keys':keys}

