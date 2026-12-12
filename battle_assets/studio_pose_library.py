"""Project-local named poses on the model's existing bone and attachment identities."""
from contextlib import closing
import json
import sqlite3
from uuid import uuid4

from contract import require
from studio_motion import branch, db_path, frame_range, grid_value, source_clip, with_channels
from studio_motion_pose import apply_samples


def saved_poses(app):
    path = db_path(app)
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='local_pose'").fetchone():
            return []
        items = []
        for key, name, body in db.execute('SELECT id,name,body FROM local_pose WHERE model=? ORDER BY name', (app.fp,)):
            pose = json.loads(body)
            items.append({'id':key,'name':name,**{k:pose[k] for k in ('clip','frame','bones','fields')},
                          'part':pose.get('slot',{}).get('part')})
        return items


def pose_library(app, draft, req):
    op, clip = req['op'], req['clip']
    if op == 'pose-list':
        return {'poses':saved_poses(app)}
    with closing(sqlite3.connect(db_path(app))) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS local_pose (model TEXT, id TEXT, name TEXT, body TEXT, PRIMARY KEY(model,id), UNIQUE(model,name))')
        if op == 'pose-save':
            name = req['name'].strip()
            require(0 < len(name) <= 80, '请输入 1 至 80 字的姿势名称')
            frame = req['frame']
            rate, _ = frame_range(app,clip,[frame,frame])
            require(req.get('root') != '*' and req.get('end'), '请选择局部骨链的起骨和末骨')
            bones = branch(app.pose_data['bones'],req['root'],req['end'])
            fields = req.get('fields',[])
            require(isinstance(fields,list) and fields and set(fields) <= {'rotate','scale','translate'}, '请选择要记录的通道')
            src = source_clip(app,draft,clip,'draft')
            tm = min(frame/rate,src['duration'])
            values = {}
            for bone in bones:
                for kind in fields:
                    for axis in (['value'] if kind == 'rotate' else ['x','y']):
                        token = f'{bone}/{kind}/{axis}'
                        values[token] = grid_value(src['tracks'],token,tm)
            pose = {'clip':clip,'frame':frame,'bones':bones,'fields':fields,'values':values}
            if req.get('includeSlot'):
                part = req['part']
                require(part in app.by_part, '随姿势记录显示片需要选中原作分片')
                swap = draft.get('swaps',{}).get(part)
                active = swap and swap['clip'] == clip and swap['frames'][0] <= frame <= swap['frames'][1]
                pose['slot'] = {'part':part,'value':{k:v for k,v in swap.items() if k not in ('clip','frames')} if active else None}
            key = uuid4().hex
            try:
                db.execute('INSERT INTO local_pose VALUES (?,?,?,?)', (app.fp,key,name,json.dumps(pose,ensure_ascii=False)))
            except sqlite3.IntegrityError:
                raise ValueError('作品中已有同名姿势，请更换名称') from None
            return {'id':key}
        row = db.execute('SELECT body FROM local_pose WHERE model=? AND id=?', (app.fp,req['id'])).fetchone()
        require(row, '所选姿势已删除或不属于当前模型')
        if op == 'pose-delete':
            db.execute('DELETE FROM local_pose WHERE model=? AND id=?', (app.fp,req['id']))
            return {}
        require(op == 'pose-apply', '未知姿势操作')
        pose = json.loads(row[0])
    frame, amount = req['frame'], req['amount']
    require(type(amount) in (int,float) and 0 <= amount <= 1, '姿势混合比例应在 0% 至 100%')
    rate, _ = frame_range(app,clip,[frame,frame])
    src = source_clip(app,draft,clip,'draft')
    tm = min(frame/rate,src['duration'])
    samples = {}
    for token, value in pose['values'].items():
        old = grid_value(src['tracks'],token,tm)
        delta = value-old
        if token.endswith('/rotate/value'):
            delta = (delta+180)%360-180
        samples[token] = {frame:old+amount*delta}
    res = apply_samples(app,draft,clip,[frame,frame],samples)
    if req.get('writableOnly'):
        res['held'],res['blocked'],res['temporary'] = res['blocked'],[],{}
    next_draft = with_channels(draft,clip,res['channels'])
    if 'slot' in pose and req.get('includeSlot') and amount == 1:
        slot = pose['slot']
        part, wanted = slot['part'],slot['value']
        swaps = dict(draft.get('swaps',{}))
        prior = swaps.get(part)
        value = slot_at_frame(prior,clip,frame,wanted)
        if prior != value:
            if value is None:
                swaps.pop(part,None)
            else:
                swaps[part] = value
            next_draft['swaps'] = swaps
            res['slot'] = {'part':part,'value':value}
    app.validate(next_draft)
    return res


def slot_at_frame(prior, clip, frame, wanted):
    if prior is None:
        return None if wanted is None else {**wanted,'clip':clip,'frames':[frame,frame]}
    start, end = prior['frames']
    active = prior['clip'] == clip and start <= frame <= end
    old = {k:v for k,v in prior.items() if k not in ('clip','frames')}
    if (old if active else None) == wanted:
        return prior
    if active and wanted is None:
        if start == end: return None
        require(frame in (start,end), '此帧恢复原片会把已有换片区间拆成两段')
        return {**prior,'frames':[start+int(frame==start),end-int(frame==end)]}
    if active and start == end:
        return {**wanted,'clip':clip,'frames':[frame,frame]}
    require(prior['clip'] == clip and wanted == old and frame in (start-1,end+1),
            '已有换片无法用同一连续区间保留，请单独应用骨骼姿势')
    return {**prior,'frames':[min(start,frame),max(end,frame)]}

