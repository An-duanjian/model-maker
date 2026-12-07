"""Validate declarative, snapshot-bound modeling proposals. Never publishes or saves."""

from uuid import uuid4

from contract import require
from model_observe import PROPOSAL_SCHEMA
from studio_observation import matches

EDIT_FIELDS = ('label', 'bone', 'x', 'y', 'angle', 'scale', 'depth')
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
    require(matches(key, d, p['snapshot']), '快照不属于当前草稿，请重新生成观察快照')
    app.validate(d)
    operations = p['operations']
    require(
        isinstance(p['summary'], str) and len(p['summary']) <= 1024,
        '提案说明过长或无效',
    )
    require(
        type(operations) == list and 1 <= len(operations) <= MAX_OPERATIONS,
        '提案限 1–12 项',
    )
    next_draft = d | {section: d[section].copy() for section in ('hidden', 'props')}
    touched = set()
    hidden, props, changes = {}, {}, []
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
    return {'changes': changes, 'hidden': hidden, 'props': props}
