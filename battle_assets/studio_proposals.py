"""Validate declarative, snapshot-bound modeling proposals. Never publishes or saves."""

from uuid import uuid4

from contract import require
from model_observe import PROPOSAL_SCHEMA, EDIT_FIELDS, validate_operations
from studio_observation import effective_action, mark_settings, review_snapshot, rule_parts

DEFAULTS = {'x': 0, 'y': 0, 'angle': 0, 'scale': 1, 'depth': -0.01}
MAX_OPERATIONS = 12
MAX_ADDITIONS = 4


def values(prop):
    return {k: prop[k] for k in EDIT_FIELDS}


def preview(app, request, key):
    require(request.keys() == {'draft', 'proposal'}, '无效的提案请求')
    d, p = request['draft'], request['proposal']
    require(
        type(p) == dict
        and p.keys() == {'schema', 'project', 'snapshot', 'summary', 'operations'}
        and p['schema'] == PROPOSAL_SCHEMA
        and p['project'] == app.fp,
        '提案格式或工程不匹配',
    )
    app.validate(d)
    operations = p['operations']
    from studio_repair import registered_repairs, registered_patch
    repairs = registered_repairs(app) if isinstance(operations,list) and any(isinstance(o,dict) and o.get('op')=='repair.apply' for o in operations) else []
    from studio_motion import blend, status, trajectory, with_channels
    validate_operations(operations,p['summary'],rule_parts(app,d),app.bone_names,app.mapping['animations'],
                        lambda clip:effective_action(app,d,clip),vetted=True,repairs=repairs,motion=status(app,d))
    view = review_snapshot(app,key,d,p)
    require(
        isinstance(p['summary'], str) and len(p['summary']) <= 1024,
        '提案说明过长或无效',
    )
    require(
        type(operations) == list and 1 <= len(operations) <= MAX_OPERATIONS,
        '提案限 1–12 项',
    )
    next_draft = d | {section: d[section].copy() for section in ('hidden', 'props','marks','keys','skins')}
    touched = set()
    hidden, props, changes = {}, {}, []
    marks, keys = {}, {}
    patches = []
    used_channels, chain_clips = set(), set()
    new_count = 0
    for index, item in enumerate(operations, 1):
        require(type(item) == dict, f'第 {index} 项提案应为对象')
        kind = item.get('op')
        if kind in ('part.visibility', 'attachment.edit'):
            part = item.get('part')
            require(
                isinstance(part, str) and part not in touched,
                f'第 {index} 项对象重复或无效',
            )
            touched.add(part)
        if kind == 'part.visibility':
            require(
                item.keys() == {'op', 'part', 'hidden'}
                and type(item['hidden']) == bool,
                f'第 {index} 项部件显隐格式无效',
            )
            require(
                part in app.by_part and not app.by_part[part]['lock'],
                f'第 {index} 项原始部件只读或不存在',
            )
            after = item['hidden']
            require(after != (part in d['hidden']), f'第 {index} 项可见性没有变化')
            if after:
                next_draft['hidden'][part] = True
            else:
                next_draft['hidden'].pop(part)
            hidden[part] = after
            changes.append(
                {
                    'op': kind,
                    'part': part,
                    'masked': app.by_part[part].get('maskGroup') in d['masked'],
                    'before': not after,
                    'after': after,
                }
            )
        elif kind == 'attachment.edit':
            require(
                item.keys() == {'op', 'part', 'set'}
                and part in d['props']
                and type(item['set']) == dict
                and 0 < len(item['set'])
                and item['set'].keys() <= set(EDIT_FIELDS),
                f'第 {index} 项只允许调整已新增的单骨附件',
            )
            before = values(d['props'][part])
            after = before | item['set']
            require(before != after, f'第 {index} 项附件没有变化')
            next_draft['props'][part] = d['props'][part] | after
            props[part] = after
            changes.append({'op': kind, 'part': part, 'before': before, 'after': after})
        elif kind == 'repair.apply':
            part=item['part']
            section,value,row=registered_patch(app,d,item,repairs)
            next_draft[section][part]=value
            patches.append({'part':part,'section':section,'value':value})
            changes.append({'op':kind,'part':part,'name':row['name'],'pixels':row['pixels'],'sha256':row['sha256']})
        elif kind == 'mark.edit':
            part = item['part']
            before = mark_settings(d['marks'][part])
            marks[part] = before | item['set']
            next_draft['marks'][part] = d['marks'][part] | item['set']
            changes.append({'op':kind,'part':part,'before':before,'after':marks[part]})
        elif kind == 'action.chain':
            clip=item['clip']
            res=blend(app,next_draft,item)
            require(not res['blocked'],'骨链含有无法写回的变化：'+', '.join(res['blocked']))
            require(res['changed'],'骨链在所选帧段没有变化')
            targets={(clip,t) for t in res['changed']}
            require(not used_channels.intersection(targets),'多项操作写入同一通道')
            used_channels.update(targets)
            old=next_draft
            next_draft=with_channels(old,clip,res['channels'])
            chain_clips.add(clip)
            tr=trajectory(app,next_draft,item)
            prev=trajectory(app,old,item)
            ranked=sorted(((max((sum((a-b)**2 for a,b in zip(x,y))**.5 for x,y in zip(p['draft'],q['draft']) if x and y),default=0),p['frame'])
                           for p,q in zip(tr['samples'],prev['samples'])),reverse=True)
            changes.append({'op':kind,'clip':clip,'root':item['root'],'end':item.get('end'),'channels':res['changed'],
                            'source':item['source'],'referenceSHA256':item['referenceSHA256'],'frames':item['frames'],
                            'poses':[{'clip':clip,'time':min(f/app.clip_rates[clip],app.mapping['animations'][clip]['duration']),'frame':f,'distance':dist}
                                     for dist,f in ranked[:3]]})
        elif kind == 'action.key':
            clip, token, at, value = (item[k] for k in ('clip','channel','index','value'))
            require((clip,token) not in used_channels,'多项操作写入同一通道')
            used_channels.add((clip,token))
            ch = effective_action(app,d,clip)['channels'][token]
            edits = ch.get('edits',{})
            if isinstance(edits,list):
                before = edits[at][1]
                changed = list(edits)
                changed[at] = [edits[at][0],value]
            else:
                before = edits.get(str(at),ch['values'][at])
                changed = ({str(i):edits.get(str(i),v)+(value-before) for i,v in enumerate(ch['values'])}
                           if ch['whole'] else edits | {str(at):value})
            keys.setdefault(clip,{})[token] = changed
            next_draft['keys'][clip] = next_draft['keys'].get(clip,{}) | {token:changed}
            changes.append({'op':kind,'clip':clip,'channel':token,'index':at,'whole':ch['whole'],'before':before,'after':value})
        elif kind == 'attachment.add':
            new_count += 1
            require(new_count <= MAX_ADDITIONS, '每份提案最多加入 4 个 PNG 附件')
            fields = set(EDIT_FIELDS) | {'op', 'png', 'mesh'}
            require(
                {'op', 'label', 'bone', 'png', 'mesh'} <= item.keys() <= fields,
                f'第 {index} 项新增附件格式无效',
            )
            mesh = item['mesh']
            require(
                type(mesh) == dict and mesh.keys() == {'xy', 'uv', 'tr'},
                '附件网格格式无效',
            )
            require(
                isinstance(item['png'], str) and 0 < len(item['png']) <= 8_000_000,
                '提案中的 PNG 过大或缺失',
            )
            part = 'add_' + uuid4().hex[:12]
            require(
                part not in next_draft['props'] and part not in app.by_part,
                '附件 ID 冲突，请重查提案',
            )
            prop = (
                DEFAULTS
                | {k: item[k] for k in EDIT_FIELDS if k in item}
                | mesh
                | {'png': item['png']}
            )
            next_draft['props'][part] = prop
            # The browser already has the vetted mesh/PNG from operation index; do not echo it.
            props[part] = values(prop)
            changes.append(
                {
                    'op': kind,
                    'part': part,
                    'index': index - 1,
                    'after': values(prop),
                    'vertices': (
                        len(mesh['xy']) // 2 if isinstance(mesh['xy'], list) else 0
                    ),
                }
            )
        else:
            raise ValueError(f'第 {index} 项不是受支持的建模操作')
    app.validate(next_draft)
    return {'changes': changes, 'hidden': hidden, 'props': props,'marks':marks,'keys':keys,'motionKeys':{c:next_draft['keys'].get(c,{}) for c in chain_clips},'view':view,'patches':patches}
