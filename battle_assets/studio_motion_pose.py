"""Transfer poses and solve named point constraints on the projected model skeleton."""
import math
import re

import numpy as np

from contract import require
from model_observe import pose_sample
from studio_motion import branch, dependencies, frame_range, grid_value, patched_channel, source_clip


def role(name):
    return re.sub(r'(?<=_[LR])_[A-Z](?:\d+)?$', '', name.split('_joint_')[-1], flags=re.I)


def skin_data(app, part, draft=None):
    bones=app.pose_data['bones']
    data=part['vertices']; count=len(part['uvs'])//2
    if len(data)==count*2:
        return (np.arange(count), [part['bone']], np.zeros(count,dtype=int),
                np.asarray(data).reshape(-1,2), np.ones(count), count)
    ids=[]; joints=[]; points=[]; weights=[]
    edits=(draft or {}).get('vertices',{}).get(part.get('mesh'),{})
    ppu=app.pose_data['pixelsPerUnit']
    i=0
    for vertex in range(count):
        repeat=int(data[i]); i+=1
        delta=None
        if edits and str(part['ids'][vertex]) in edits:
            idx=part['ids'][vertex]
            delta=np.subtract(edits[str(idx)],app.mapping['meshes'][part['mesh']]['positions'][idx])
        for _ in range(repeat):
            joint,x,y,weight=data[i:i+4]; i+=4
            if delta is not None:
                bind=app.pose_data['binds'][part['mesh']].get(str(joint))
                if bind:
                    x-=ppu*np.dot(bind[:3],delta); y+=ppu*np.dot(bind[3:],delta)
            ids.append(vertex); joints.append(bones[int(joint)]['name']); points.append([x,y]); weights.append(weight)
    names=list(dict.fromkeys(joints))
    return np.asarray(ids),names,np.array([names.index(n) for n in joints]),np.asarray(points),np.asarray(weights),count


def skin_points(skin,mats):
    ids,names,bi,local,weights,count=skin
    m=np.array([mats[n]['world'] for n in names])[bi]
    xy=np.einsum('nij,nj->ni',m[:,:4].reshape(-1,2,2),local)+m[:,4:]
    return np.column_stack([np.bincount(ids,weights*xy[:,i],minlength=count) for i in range(2)])


def catalogue(app,draft,req):
    target=app.by_part[req['part']]; source=req['source']
    family=draft.get('families',{}).get(target['name'])
    parts=[p for p in app.pose_data['parts'] if role(p['anchor'])==role(target['anchor'])
           or (family and draft['families'].get(p['name'])==family)]
    skins=[skin_data(app,p) for p in parts]; triangles=[np.asarray(p['triangles']).reshape(-1,3) for p in parts]
    bones=dependencies(app.pose_data['bones'],[n for skin in skins for n in skin[1]])
    rows=[]
    for clip in app.clip_rates:
        ref=source_clip(app,draft,clip,source)
        end=round(ref['duration']*app.clip_rates[clip]); intervals=[[] for _ in parts]
        for f in range(end+1):
            mats=pose_sample(bones,ref['tracks'],min(f/app.clip_rates[clip],ref['duration']))
            for i,skin in enumerate(skins):
                xy=skin_points(skin,mats)[triangles[i]]
                a=xy[:,1]-xy[:,0];b=xy[:,2]-xy[:,0]
                if np.max(abs(a[:,0]*b[:,1]-a[:,1]*b[:,0]),initial=0)<=1e-6:continue
                spans=intervals[i]
                if spans and spans[-1][1]==f-1:spans[-1][1]=f
                else:spans.append([f,f])
        for p,spans in zip(parts,intervals):
            if spans:rows.append({'part':p['name'],'anchor':p['anchor'],'clip':clip,'spans':spans})
    return {'rows':rows}


def chain_for(app, part):
    """Default for older requests that only identify a native mesh."""
    parents = {b['name']: b.get('parent') for b in app.pose_data['bones']}
    path = [app.by_part[part]['anchor']]
    while len(path) < 3 and parents.get(path[0]) in parents:
        path.insert(0, parents[path[0]])
    return path


def selected_chain(app, root, end):
    require(root and end and root != '*', '请选择一条连续骨链的起骨和末骨')
    return branch(app.pose_data['bones'], root, end)


def triangle_point(triangles, marker):
    require(isinstance(marker, dict), '缺少表面点')
    index, bary = marker.get('triangle'), marker.get('bary')
    require(type(index) is int and 0 <= index < len(triangles)
            and isinstance(bary, list) and len(bary) == 3
            and all(type(v) in (int, float) and 0 <= v <= 1 for v in bary)
            and abs(sum(bary) - 1) < 1e-5, '标记须落在所选分片的三角面内')
    return triangles[index], np.asarray(bary)


def pinned(triangles, markers, xy):
    return np.asarray([weights @ xy[ids] for ids, weights in
                       (triangle_point(triangles, marker) for marker in markers)])


def local_angle(world, parent):
    m=np.asarray(parent[:4]).reshape(2,2)
    require(abs(np.linalg.det(m))>1e-7,'该帧父骨缩退，无法求解')
    v=np.linalg.solve(m,world)
    return math.degrees(math.atan2(v[1],v[0]))


def turn_to(tracks, edits, token, tm, angle):
    value=grid_value(tracks,token,tm)+angle
    edits[token]=value
    return value


def sample_edited(bones,tracks,tm,edits):
    if not edits:return pose_sample(bones,tracks,tm)
    piece=dict(tracks)
    for token,val in edits.items():
        bn,kind,field=token.split('/')
        ch=piece[bn]=dict(piece.get(bn,{}))
        if field in ('x','y'): ch[kind+field]=[{'value':val}]
        else: ch[kind]=[{'value':val}]
    return pose_sample(bones,piece,tm)


def apply_samples(app,draft,clip,frames,samples):
    channels=app.clip(clip)['channels'];rate,last=frame_range(app,clip,frames)
    tracks=source_clip(app,draft,clip,'draft')['tracks']; result=dict(draft['keys'].get(clip,{})); changed=[]
    blocked=[];temporary={}
    for token,values in samples.items():
        if all(abs(v-grid_value(tracks,token,f/rate))<1e-6 for f,v in values.items()):continue
        xs=list(values); ys=list(values.values())
        try:
            require(token in channels,'缺少可写通道')
            pairs=patched_channel(channels[token],tracks,token,*frames,rate,last,
                                  lambda tm,old:float(np.interp(tm*rate,xs,ys)))
        except ValueError:
            blocked.append(token)
            temporary[token]=[[f/rate,v] for f,v in values.items()]
            continue
        if pairs is None:result.pop(token,None)
        else:result[token]=pairs
        changed.append(token)
    return {'channels':result,'changed':changed,'blocked':blocked,'temporary':temporary}


def projected_axis(mats, path, index):
    m = mats[path[index]]['world']
    if index + 1 < len(path):
        ray = np.subtract(mats[path[index + 1]]['world'][4:], m[4:])
        if np.linalg.norm(ray) > 1e-6:
            return ray
    return np.array([m[0], m[2]])


def borrow(app, draft, req):
    clip, frame = req['clip'], req['frame']
    rate, _ = frame_range(app, clip, [frame, frame])
    reference, ref_frame = req['referenceClip'], req['referenceFrame']
    src = source_clip(app, draft, reference, req['source'])
    ref_rate = app.clip_rates[reference]
    require(type(ref_frame) is int and 0 <= ref_frame <= round(src['duration'] * ref_rate), '参照帧超出动作范围')
    ref_time = min(ref_frame / ref_rate, src['duration'])
    orig = (selected_chain(app, req.get('referenceRoot'), req.get('referenceEnd'))
            if 'referenceRoot' in req else chain_for(app, req['variant']))
    dest = (selected_chain(app, req.get('root'), req.get('end'))
            if 'root' in req else chain_for(app, req['part']))
    require(len(orig) == len(dest), f'请配对相同骨数的骨链，当前为参照 {len(orig)} 骨、目标 {len(dest)} 骨')
    fields = req.get('fields', ['rotate'])
    require(isinstance(fields, list) and fields and set(fields) <= {'rotate', 'translate', 'scale'}, '请选择要借用的通道')
    bones = dependencies(app.pose_data['bones'], orig + dest)
    parents = {b['name']: b.get('parent') for b in bones}
    ref = pose_sample(bones, src['tracks'], ref_time)
    dst = source_clip(app, draft, clip, 'draft')
    tm = min(frame / rate, dst['duration'])
    edits = {}
    for a, b in zip(orig, dest):
        for kind in ('translate', 'scale'):
            if kind in fields:
                for axis in 'xy':
                    edits[f'{b}/{kind}/{axis}'] = grid_value(src['tracks'], f'{a}/{kind}/{axis}', ref_time)
    if 'rotate' in fields:
        for i, bone in enumerate(dest):
            mats = sample_edited(bones, dst['tracks'], tm, edits)
            ray, desired = projected_axis(mats, dest, i), projected_axis(ref, orig, i)
            require(min(np.linalg.norm(ray), np.linalg.norm(desired)) > 1e-6,
                    f'骨轴在所选帧缩退，无法对齐 {orig[i]} 和 {bone}')
            parent = mats[parents[bone]]['world'] if parents[bone] else [1, 0, 0, 1, 0, 0]
            delta = local_angle(desired, parent) - local_angle(ray, parent)
            turn_to(dst['tracks'], edits, bone + '/rotate/value', tm, (delta + 180) % 360 - 180)
    return apply_samples(app, draft, clip, [frame, frame], {k: {frame: v} for k, v in edits.items()})


def mesh_terms(app, draft, part, marker):
    """Homogeneous local coordinates, accumulated by influence for one material point."""
    prop = draft.get('props', {}).get(part)
    if prop:
        ids, bary = triangle_point(np.reshape(prop['tr'], (-1, 3)), marker)
        x, y = bary @ np.reshape(prop['xy'], (-1, 2))[ids]
        a = math.radians(prop['angle'])
        c, s = prop['scale'] * math.cos(a), prop['scale'] * math.sin(a)
        return {prop['bone']: [prop['x'] + c*x - s*y, prop['y'] + s*x + c*y, 1]}
    mark = draft.get('marks', {}).get(part)
    if mark:
        require(mark['effect'] in ('static', 'opacity'), '缩放印记请在承载原片取接点，或选用骨点')
        part = mark['source']
    require(part in app.by_part, '分片不存在或没有独立的可求解网格')
    mesh = app.by_part[part]
    vertices, bary = triangle_point(np.reshape(mesh['triangles'], (-1, 3)), marker)
    ids, names, indices, local, weights, count = skin_data(app, mesh, draft)
    factors = np.zeros(count)
    np.add.at(factors, vertices, bary)
    weighted = weights * factors[ids]
    terms = np.zeros((len(names), 3))
    np.add.at(terms, indices, np.column_stack((local, np.ones(len(local)))) * weighted[:, None])
    return {n: row for n, row in zip(names, terms) if np.any(row)}


def legacy_constraints(app, req):
    rows = []
    for leg in req.get('legs', []):
        chain = chain_for(app, leg['part'])
        require(len(leg['markers']) == len(leg['targets']) == 2, '旧格式需要一对表面点')
        for i, (mark, goal) in enumerate(zip(leg['markers'], leg['targets'])):
            rows.append({'label': f"{leg['part']} {i+1}", 'root': chain[0], 'end': chain[-1],
                         'part': leg['part'], 'point': mark, 'target': goal})
    return rows


def legacy_start(app, request, terms, free, bones, tracks, tm, edits):
    """Honor the explicit projected bend direction in older two-contact requests."""
    turns = {}
    parents = {b['name']: b.get('parent') for b in bones}
    for index, item in enumerate(request):
        side = item.get('side')
        require(side in (-1, 1), '旧格式接点需要投影方向')
        path = chain_for(app, item['part'])
        if len(path) != 3 or not any(n in free for n in path):
            continue
        mats = sample_edited(bones, tracks, tm, edits | turns)
        a,b,c = [np.array(mats[n]['world'][4:]) for n in path]
        marks = []
        for point in terms[2*index:2*index+2]:
            xy = np.zeros(2)
            for name, local in point.items():
                world = mats[name]['world']
                xy += np.reshape(world[:4],(2,2)) @ local[:2] + np.multiply(world[4:],local[2])
            marks.append(xy)
        goal = np.asarray(item['targets'])
        require(len(marks)==2 and goal.shape==(2,2), '旧格式需要一对表面点')
        u,v = marks[1]-marks[0],goal[1]-goal[0]
        require(min(np.linalg.norm(u),np.linalg.norm(v))>1e-5, '接点在本帧重合')
        ang = math.atan2(v[1],v[0])-math.atan2(u[1],u[0])
        cos,sin = math.cos(ang),math.sin(ang)
        tip = goal[0]+np.array([[cos,-sin],[sin,cos]])@(c-marks[0])
        first,second,distance = np.linalg.norm(b-a),np.linalg.norm(c-b),np.linalg.norm(tip-a)
        require(min(first,second,distance)>1e-5, '骨链在本帧缩退')
        axis = (tip-a)/distance
        d = np.clip(distance, abs(first-second)+1e-6, first+second-1e-6)
        proj = (first**2-second**2+d**2)/(2*d)
        normal = np.array([-axis[1],axis[0]])
        if normal[0]*side<0:
            normal = -normal
        pivot = a+axis*proj+normal*math.sqrt(max(0,first**2-proj**2))
        for i, desired in enumerate([pivot-a,tip-pivot]):
            name = path[i]
            if name not in free:
                continue
            mats = sample_edited(bones, tracks, tm, edits | turns)
            parent = mats[parents[name]]['world'] if parents[name] else [1,0,0,1,0,0]
            angle = local_angle(desired,parent)-local_angle(projected_axis(mats,path,i),parent)
            turn_to(tracks, turns, name+'/rotate/value', tm, (angle+180)%360-180)
    return np.array([turns.get(n+'/rotate/value', grid_value(tracks,n+'/rotate/value',tm))
                     - grid_value(tracks,n+'/rotate/value',tm) for n in free])


def closest_angles(residual, angles):
    """Damped least squares with batched finite differences in degrees."""
    count = len(angles)
    if not count:
        return angles
    probe = np.vstack((np.zeros(count), .04 * np.eye(count)))
    for _ in range(36):
        samples = residual(angles + probe)
        error = samples[0]
        if np.max(abs(error)) < .0002:
            break
        jac = (samples[1:] - error).T / .04
        step = np.linalg.lstsq(np.vstack((jac, .004 * np.eye(count))),
                               np.r_[-error, np.zeros(count)], rcond=None)[0]
        step /= max(1, max(abs(step)) / 24)
        trials = angles + np.array([1, .5, .25, .125])[:, None] * step
        scores = np.linalg.norm(residual(trials), axis=1)
        best = int(np.argmin(scores))
        if scores[best] >= np.linalg.norm(error) - 1e-9:
            break
        angles = trials[best]
    return angles


def constraint_geometry(app, draft, req, rows):
    bones = app.pose_data['bones']
    names = {b['name'] for b in bones}
    joints, terms, fixed = set(), [], []
    for row in rows:
        path = selected_chain(app, row.get('root'), row.get('end'))
        joints.update(path)
        if 'point' in row:
            part = row.get('part')
            swap = draft.get('swaps', {}).get(part)
            if swap and swap['clip'] == req['clip']:
                start, stop = swap['frames']
                require(stop < req['frames'][0] or start > req['frames'][1], '此区间的原网格已换片，请改用骨点或调整帧段')
            point = mesh_terms(app, draft, part, row['point'])
        else:
            require(row.get('bone') in names, '所选骨点不存在')
            point = {row['bone']: [0, 0, 1]}
        affecting = {b['name'] for b in dependencies(bones, point)}
        require(affecting.intersection(path), '所选骨链无法驱动此接点')
        target = np.asarray(row.get('target'), dtype=float)
        require(target.shape == (2,) and np.isfinite(target).all(), '接点目标坐标无效')
        space = row.get('space')
        if space:
            require(space in names, '目标参照骨不存在')
            point[space] = np.subtract(point.get(space, [0, 0, 0]), [*target, 1])
            target = np.zeros(2)
        terms.append(point)
        fixed.append(target)
    return joints, terms, np.asarray(fixed)


def residual_function(bones, free, mats, terms, fixed, driver, offset):
    """Batch forward kinematics for the current frame, including nonuniform scale and shear."""
    index = {b['name']: i for i, b in enumerate(bones)}
    driver_index = index.get(driver)
    coeff = np.zeros((len(terms), len(bones), 3))
    for i, point in enumerate(terms):
        for name, local in point.items():
            coeff[i, index[name]] = local
    geometry = []
    for bone in bones:
        name = bone['name']
        a, b, c, d, x, y = mats[name]['local']
        matrix = np.array([[a, b, x], [c, d, y], [0., 0., 1.]])
        geometry.append((index.get(bone.get('parent')), free.index(name) if name in free else None, matrix))

    def evaluate(values):
        values = np.atleast_2d(values)
        worlds = np.empty((len(values), len(bones), 3, 3))
        for i, (parent, column, matrix) in enumerate(geometry):
            local = matrix
            if column is not None:
                angles = np.radians(values[:, column])
                cos, sin = np.cos(angles), np.sin(angles)
                rotate = np.stack((cos, -sin, sin, cos), axis=1).reshape(-1, 2, 2)
                local = np.broadcast_to(matrix, (len(values), 3, 3)).copy()
                local[:, :2, :2] = rotate @ matrix[:2, :2]
            worlds[:, i] = local if parent is None else worlds[:, parent] @ local
            if i == driver_index:
                worlds[:, i, :2, 2] += offset
        points = np.einsum('nbxy,pby->npx', worlds[:, :, :2], coeff)
        return (points - fixed).reshape(len(values), -1)
    return evaluate


def driver_edits(driver, parents, mats, tracks, tm, offset):
    parent = parents[driver]
    linear = np.reshape(mats[parent]['world'][:4], (2, 2)) if parent else np.eye(2)
    require(abs(np.linalg.det(linear)) > 1e-7, '驱动骨的父骨在本帧缩退')
    edits = {}
    for axis, delta in zip('xy', np.linalg.solve(linear, offset)):
        turn_to(tracks, edits, driver + '/translate/' + axis, tm, float(delta))
    return edits


def solve_ik(app, draft, req):
    clip, frames = req['clip'], req['frames']
    rate, _ = frame_range(app, clip, frames)
    src = source_clip(app, draft, clip, 'draft')
    tracks = src['tracks']
    legacy = req.get('legs') if 'constraints' not in req else None
    rows = legacy_constraints(app, req) if legacy is not None else req.get('constraints', [])
    require(isinstance(rows, list) and all(isinstance(r, dict) for r in rows), '接点列表无效')
    joints, terms, fixed = constraint_geometry(app, draft, req, rows)
    driver = req.get('driver', req.get('pelvis'))
    offset = np.asarray(req.get('offset', [0, 0]), dtype=float)
    require(offset.shape == (2,) and np.isfinite(offset).all(), '驱动骨位移无效')
    moving = bool(np.any(offset))
    require(rows or moving, '请添加接点或指定驱动骨位移')
    require(not moving or driver in app.bone_names, '请选择要平移的驱动骨')
    needed = joints.union(*(set(point) for point in terms))
    if moving:
        needed.add(driver)
    bones = dependencies(app.pose_data['bones'], needed)
    parents = {b['name']: b.get('parent') for b in bones}
    channels = app.clip(clip)['channels']
    free, held = [], []
    for name in parents:
        if name not in joints:
            continue
        token = name + '/rotate/value'
        if req.get('writableOnly') and (token not in channels or channels[token]['whole']):
            held.append(token)
        else:
            free.append(name)
    samples, errors, worst_points = {}, [], []
    peak, worst_frame = -1, frames[0]
    previous = None
    for frame in range(frames[0], frames[1] + 1):
        tm = min(frame / rate, src['duration'])
        mats = pose_sample(bones, tracks, tm)
        edits = {}
        distances = []
        if rows:
            evaluate = residual_function(bones, free, mats, terms, fixed, driver if moving else None, offset)
            base = np.array([grid_value(tracks, n + '/rotate/value', tm) for n in free])
            start = np.zeros(len(free)) if previous is None else (previous - base + 180) % 360 - 180
            if legacy:
                seed_edits = driver_edits(driver, parents, mats, tracks, tm, offset) if moving else {}
                start = legacy_start(app, legacy, terms, free, bones, tracks, tm, seed_edits)
            angles = closest_angles(evaluate, start)
            # A straight chain may have zero derivative along the requested direction.
            if len(free) > 1 and np.linalg.norm(evaluate(angles)) > .03:
                perturb = np.tile([6., -12.], (len(free) + 1) // 2)[:len(free)]
                for seed in (start + perturb, start - perturb):
                    other = closest_angles(evaluate, seed)
                    if np.linalg.norm(evaluate(other)) + .0001 < np.linalg.norm(evaluate(angles)):
                        angles = other
            anchor = previous if previous is not None else base
            previous = anchor + (base + angles - anchor + 180) % 360 - 180
            for name, value in zip(free, previous):
                edits[name + '/rotate/value'] = float(value)
            distances = np.linalg.norm(evaluate(angles).reshape(-1, 2), axis=1).tolist()
        if moving:
            final = sample_edited(bones, tracks, tm, edits) if edits else mats
            edits.update(driver_edits(driver, parents, final, tracks, tm, offset))
        for token, value in edits.items():
            samples.setdefault(token, {})[frame] = value
        error = max(distances, default=0.)
        errors.append(error)
        if error > peak:
            peak, worst_frame = error, frame
            worst_points = [{'label': str(row.get('label') or f'接点 {i+1}'), 'error': v}
                            for i, (row, v) in enumerate(zip(rows, distances))]
    result = apply_samples(app, draft, clip, frames, samples)
    if legacy:
        contacts = {}
        for row, match in zip(rows, worst_points):
            contacts.setdefault(row['part'], []).append(match['error'])
        result['worstContacts'] = contacts
    return result | {'peak': peak, 'worstFrame': worst_frame, 'residuals': errors,
                     'held': held, 'points': worst_points}


def motion_pose(app,draft,req):
    if req['op']=='catalogue':return catalogue(app,draft,req)
    if req['op']=='borrow':return borrow(app,draft,req)
    if req['op']=='ik':return solve_ik(app,draft,req)
    raise ValueError('未知动作操作')

