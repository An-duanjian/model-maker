"""Read-only Model Maker observations. Python standard library; no editor or network access."""

from __future__ import annotations

import argparse
import base64
import struct
from bisect import bisect_right
from copy import deepcopy
import json
from math import cos, isfinite, radians, sin
from pathlib import Path
from zipfile import BadZipFile, ZipFile

SCHEMA = 'model-maker.observation/v1'
PROPOSAL_SCHEMA = 'model-maker.proposal/v1'
EDIT_FIELDS = ('label', 'bone', 'x', 'y', 'angle', 'scale', 'depth')
MARK_FIELDS = ('label', 'clip', 'cycles', 'amplitude', 'effect', 'scope', 'timing', 'visibleFrames')
OPS = ('part.visibility', 'attachment.edit', 'attachment.add', 'mark.edit', 'action.key', 'action.chain', 'repair.apply')


def validate_operations(operations, summary, parts, bones, clips, action, *, vetted=False, attachment_count=None, repairs=(), motion=None):
    if not isinstance(summary, str) or len(summary) > 1024:
        raise ValueError('summary：提案说明最多 1024 字')
    if not isinstance(operations, list) or not 1 <= len(operations) <= 12:
        raise ValueError('operations：需要 1 至 12 项操作')
    touched, added = set(), 0
    for n, op in enumerate(operations, 1):
        def check(ok, field, why):
            if not ok:
                raise ValueError(f'第 {n} 项 {field}：{why}')
        def number(x, limit):
            return type(x) in (int, float) and abs(x) < limit
        check(type(op) is dict and op.get('op') in OPS, 'op', '请使用支持的操作类型')
        kind, part = op['op'], op.get('part')
        if kind == 'action.chain':
            check({'op','clip','root','source','referenceSHA256','frames','strength'} <= op.keys()
                  <= {'op','clip','root','end','source','referenceSHA256','frames','strength','mode'},'字段','需要骨链、参照指纹、帧段和倍率')
            clip=op['clip']
            check(isinstance(clip,str) and clip in clips,'clip','快照缺少此动作')
            check(op['root'] in bones and (not op.get('end') or op['end'] in bones),'root','骨链起止点不在观察中')
            check(op.get('mode','delta') in ('delta','amplitude') and number(op['strength'],4) and 0<=op['strength']<=3,'strength','倍率范围 0 至 3')
            src=op['source']
            check(src in ('game','base') and motion and motion.get(src) and motion[src]['sha']==op['referenceSHA256'],'referenceSHA256','动作来源指纹已变化或未登记')
            info=action(clip); fr=op['frames']
            check(type(fr) is list and len(fr)==2 and all(type(f) is int for f in fr) and 0<=fr[0]<=fr[1]<=round(info['duration']*info['sampleRate']),'frames','帧段超出来源动作')
            identity=('chain',clip,op['root'],op.get('end'))
        elif kind == 'action.key':
            check(op.keys() == {'op','clip','channel','index','value'}, '字段', '动作键需要 clip、channel、index 和 value')
            clip, token, index = op['clip'], op['channel'], op['index']
            check(isinstance(clip,str) and clip in clips, 'clip', '快照中找不到这个动作')
            channel = action(clip)['channels'].get(token) if isinstance(token,str) else None
            check(channel, 'channel', '通道只读、驱动保护骨或不存在')
            edits = channel.get('edits', {})
            values = [k[1] for k in edits] if isinstance(edits,list) else channel['values']
            check(type(index) is int and 0 <= index < len(values), 'index', '键号超出原动作当前通道')
            old = edits.get(str(index),values[index]) if isinstance(edits,dict) else values[index]
            check(number(op['value'],1e10) and op['value'] != old, 'value', '请输入有变化的有限键值')
            identity = ('channel',clip,token)
        elif kind == 'repair.apply':
            check(op.keys()=={'op','part','task','candidate','sha256'} and isinstance(part,str) and
                  part in parts and type(op['candidate']) is int,'candidate','请使用已登记候选的部件和编号')
            check(any(all(r[k]==op[k] for k in ('part','task','candidate','sha256')) for r in repairs),
                  'sha256','在观察记录中找不到对应任务和已校验的候选')
            identity=('part',part)
        elif kind == 'attachment.add':
            added += 1
            count = attachment_count if attachment_count is not None else sum(p['kind']=='attachment' for p in parts.values())
            check(added <= 4 and count + added <= 48, '数量', '每份最多新增 4 件，工程最多 48 件')
            fields = set(EDIT_FIELDS) | {'op','png'} | ({'mesh'} if vetted else set())
            check({'op','label','bone','png'} <= op.keys() <= fields, '字段', '请提供名称、挂骨和 PNG')
            data = op['png']
            check(isinstance(data,str) and 0 < len(data) <= 8_000_000,'png','请提供 8 MB 以内的 Base64 PNG')
            try:
                raw = base64.b64decode(data, validate=True)
                valid = raw.startswith(b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR') and len(raw) >= 33
                valid = valid and all(0 < v <= 2048 for v in struct.unpack('>II',raw[16:24]))
            except ValueError:
                valid = False
            check(valid,'png','需要最大 2048 × 2048 的 PNG 原始字节')
            identity = None
        else:
            check(isinstance(part,str) and part in parts,'part',f'快照中无此部件 {part}，请用 parts 查询实际 ID')
            row = parts[part]
            identity = ('part',part)
            if kind == 'part.visibility':
                check(op.keys()=={'op','part','hidden'} and type(op['hidden']) is bool,'hidden','显隐值应为布尔值')
                check(row['kind']=='original' and row.get('canHide'),'part',row.get('hideBlockedBy') or '仅支持可编辑原件')
                check(row.get('hidden') != op['hidden'],'hidden','显隐状态没有变化')
            else:
                mark = kind == 'mark.edit'
                check(row['kind']==('mark' if mark else 'attachment'),'part','对象类型不匹配')
                edits = op.get('set')
                check(op.keys()=={'op','part','set'} and isinstance(edits,dict) and
                      0<len(edits) and edits.keys()<=set(MARK_FIELDS if mark else EDIT_FIELDS),'set','含不可写字段或缺少参数')
                values = (row.get('settings',{}) if mark else row|row.get('transform',{}))
                check(any(values.get(k)!=v for k,v in edits.items()),'set','参数没有变化')
                if mark:
                    m = values | edits
                    check(isinstance(m.get('clip'),str) and m['clip'] in clips and m.get('effect') in ('static','scale','opacity') and
                          m.get('scope') in ('all','single') and m.get('timing') in ('fit','tempo') and
                          (m['timing']!='fit' or m['effect']=='opacity'),'set','核对动作、呼吸效果和时间模式')
                    check(type(m.get('cycles')) is int and 1<=m['cycles']<=8 and number(m.get('amplitude'),2)
                          and 0<=m['amplitude']<=(1 if m['effect']=='opacity' else .5),'set','核对循环次数和振幅')
                    if 'visibleFrames' in m:
                        window = m['visibleFrames']
                        check(m['effect']=='opacity' and m['scope']=='single' and isinstance(window,list)
                              and len(window)==2 and all(type(f) is int for f in window) and 0<=window[0]<=window[1],
                              'visibleFrames','单动作透明表面需要按时间排列的起止整帧')
        if identity is not None:
            check(identity not in touched,'目标','同一对象或通道在一份提案中重复')
            touched.add(identity)
        values = op if kind=='attachment.add' else op.get('set',{})
        for k,v in values.items():
            if k == 'label': check(isinstance(v,str) and 0<len(v)<=96,k,'名称限 1 至 96 字')
            if k == 'bone': check(isinstance(v,str) and v in bones,k,'请从快照选择实际挂骨')
            if k in ('x','y','angle','scale','depth'):
                check(number(v,1e6) and (k!='scale' or 0<v<=100) and (k!='depth' or abs(v)<=10),k,'变换数值超出范围')


def channel_sample(keys, time, field, default):
    # Same projection preview interpolation as studio-v4/render.js, not Unity playback.
    i = bisect_right(keys or (), time, key=lambda key: key.get('time', 0)) - 1
    if i < 0:
        return default
    a = keys[i]
    value = a.get(field, default)
    if i + 1 == len(keys) or a.get('curve') == 'stepped':
        return value
    b = keys[i + 1]
    start = a.get('time', 0)
    return value + (b.get(field, default) - value) * (time - start) / (
        b.get('time', 0) - start
    )


def preview_tracks(tracks, edits):
    """Apply indexed changes first, then full channel lists, matching the editor preview."""
    tracks = deepcopy(tracks)
    lists = {}
    for token, ed in edits.items():
        bone, kind, field = token.split('/')
        channels = tracks[bone]
        name = kind + field if kind + field in channels else kind
        f = 'value' if name != kind else field
        if isinstance(ed, list):
            lists.setdefault((bone, kind, name), {})[f] = ed
        else:
            for index, value in ed.items():
                channels[name][int(index)][f] = value
    for (bone, kind, name), fields in lists.items():
        old = tracks[bone][name]
        curves = {
            f: [{'time': t, f: v} for t, v in fields[f]] if f in fields else old
            for f in (('x', 'y') if name in ('translate', 'scale') else ('value',))
        }
        times = sorted({k.get('time', 0) for keys in curves.values() for k in keys})
        default = 1 if kind == 'scale' else 0
        tracks[bone][name] = [
            {'time': t}
            | {f: channel_sample(c, t, f, default) for f, c in curves.items()}
            for t in times
        ]
    return tracks


def pose_sample(bones, tracks, time):
    """Return local and world affine matrices in projected editor units (Y up)."""
    result = {}
    for bone in bones:
        name = bone['name']
        channels = tracks.get(name, {})

        def sample(kind, field, default):
            key = kind + field
            if key in channels:
                return channel_sample(channels[key], time, 'value', default)
            return channel_sample(channels.get(kind), time, field, default)

        x = bone.get('x', 0) + sample('translate', 'x', 0)
        y = bone.get('y', 0) + sample('translate', 'y', 0)
        r = bone.get('rotation', 0) + sample('rotate', 'value', 0)
        sx = bone.get('scaleX', 1) * sample('scale', 'x', 1)
        sy = bone.get('scaleY', 1) * sample('scale', 'y', 1)
        rx = radians(r + bone.get('shearX', 0) + sample('shear', 'x', 0))
        ry = radians(r + 90 + bone.get('shearY', 0) + sample('shear', 'y', 0))
        a, b, c, d = cos(rx) * sx, cos(ry) * sy, sin(rx) * sx, sin(ry) * sy
        local = [a, b, c, d, x, y]
        if bone.get('parent') in result:
            A, B, C, D, X, Y = result[bone['parent']]['world']
            world = [
                A * a + B * c,
                A * b + B * d,
                C * a + D * c,
                C * b + D * d,
                A * x + B * y + X,
                C * x + D * y + Y,
            ]
        else:
            world = local.copy()
        result[name] = {'local': local, 'world': world}
    return result


class Observation:
    """An immutable packet supplied by a person, not a connection to a running editor."""

    def __init__(self, path):
        self.path = Path(path)
        self.model = self._json('model.json')
        if not isinstance(self.model, dict) or self.model.get('schema') != SCHEMA:
            raise ValueError('不支持该版本的 Model Maker 观察包')
        self.parts = {p['id']: p for p in self.model['parts']}
        self.clips = {p['id']: p for p in self.model['clips']}

    def _read(self, member, limit):
        # No extraction, path selected by the protocol and bounded decompression.
        with ZipFile(self.path, 'r') as packet:
            entry = packet.getinfo(member)
            if entry.file_size > limit:
                raise ValueError(f'观察包中的文件过大：{member}')
            return packet.read(entry)

    def _json(self, member):
        return json.loads(self._read(member, 64 * 1024 * 1024))

    def frame(self, worst=False):
        if worst and not self.model.get('vertexProbe',{}).get('worstImage'):
            raise ValueError('此观察包没有顶点最大偏移帧局部图')
        return self._read('probe-worst.png' if worst else 'view.png', 4 * 1024 * 1024)

    def thumbnail(self, part):
        return self._read(f"parts/{self.parts[part]['index']}.png", 4 * 1024 * 1024)

    def action(self, clip, source='draft'):
        info=self.clips[clip]
        if source=='draft':
            return self._json(f"actions/{info['index']}.json")
        pointer=info.get(source+'Tracks')
        if source not in ('base','game') or pointer not in ('draft','base','game'):
            raise ValueError('快照没有这个动作来源')
        item=self.action(clip) if pointer=='draft' else self._json(f"sources/{pointer}/{info['index']}.json")
        return {'tracks':item['tracks'],'duration':item['duration'],'sampleRate':info['sampleRate']}

    def proposal(self, summary, operations):
        """Build a proposal file's data, not a change to the editor or packet."""
        validate_operations(operations, summary, self.parts, self.model['groups'], self.clips, self.action,
                            attachment_count=self.model.get('attachmentCount'),repairs=self.model.get('repairs',()),motion=self.model.get('motion'))
        return {
            'schema': PROPOSAL_SCHEMA,
            'project': self.model['project'],
            'snapshot': self.model['snapshot'],
            'summary': summary,
            'operations': operations,
        }

    def sample(self, clip, time, bone=None):
        if not isfinite(time) or not 0 <= time <= self.clips[clip]['duration']:
            raise ValueError('采样时间超出动作范围')
        pose = pose_sample(self.model['bones'], self.action(clip)['tracks'], time)
        return {
            'clip': clip,
            'time': time,
            'bones': {bone: pose[bone]} if bone else pose,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        'packet', type=Path, help='observation ZIP exported from the editor'
    )
    cmds = parser.add_subparsers(dest='command', required=True)
    cmds.add_parser('info', help='part, bone, action and capability index')
    cmds.add_parser('review',help='registered repair candidates, seam scans and native verification poses')
    parts = cmds.add_parser('parts', help='query physical parts in the captured pose')
    parts.add_argument('--query', default='')
    parts.add_argument('--kind', choices=['original','attachment','mark'])
    parts.add_argument('--state', choices=['expanded','degenerate','hidden','unknown'])
    parts.add_argument('--can', choices=['canHide','canTransform','canReplaceSkin','canEditAtlas'])
    action = cmds.add_parser(
        'action', help='effective action tracks and editable channel rules'
    )
    action.add_argument('clip')
    action.add_argument('--source',choices=('draft','base','game'),default='draft')
    sample = cmds.add_parser('sample', help='projected pose at a time in seconds')
    sample.add_argument('clip')
    sample.add_argument('time', type=float)
    sample.add_argument('--bone')
    frame = cmds.add_parser('frame', help='copy the captured model view to a new PNG')
    frame.add_argument('png', type=Path)
    frame.add_argument('--worst',action='store_true',help='extract the vertex probe peak comparison')
    thumb = cmds.add_parser(
        'thumbnail', help='copy the selected part thumbnail to a new PNG'
    )
    thumb.add_argument('part')
    thumb.add_argument('png', type=Path)
    plan = cmds.add_parser(
        'plan', help='wrap a JSON operations array as a version-bound proposal'
    )
    plan.add_argument('operations', type=Path)
    plan.add_argument('output', type=Path)
    plan.add_argument('--summary', default='')
    args = parser.parse_args()
    try:
        pack = Observation(args.packet)
        if args.command in ('thumbnail', 'frame'):
            data = (
                pack.thumbnail(args.part)
                if args.command == 'thumbnail'
                else pack.frame(args.worst)
            )
            with args.png.open('xb') as f:
                f.write(data)
            return
        if args.command == 'plan':
            with args.operations.open(encoding='utf-8-sig') as f:
                operations = json.load(f)
            if not isinstance(operations, list) or not 1 <= len(operations) <= 12:
                raise ValueError('请提供含 1 至 12 项操作的 JSON 数组')
            data = pack.proposal(args.summary, operations)
            text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
            with args.output.open('x', encoding='utf8') as f:
                f.write(text + '\n')
            return
        if args.command == 'info':
            data = pack.model
        elif args.command == 'review':
            data = {k:pack.model.get(k,[]) for k in ('repairs','seamScans','nativeFrames','bookmarks','motion')}
            if 'vertexProbe' in pack.model:
                data['vertexProbe'] = pack.model['vertexProbe']
        elif args.command == 'parts':
            data = [p for p in pack.parts.values() if (not args.kind or p['kind']==args.kind)
                    and (not args.state or p.get('frameState','unknown')==args.state)
                    and (not args.can or p.get(args.can)) and args.query.casefold() in
                    ' '.join(str(p.get(k,'')) for k in ('id','label','group','bone','family')).casefold()]
        elif args.command == 'action':
            data = pack.action(args.clip,args.source)
        else:
            data = pack.sample(args.clip, args.time, args.bone)
        print(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False))
    except (BadZipFile, KeyError, OSError, ValueError) as e:
        parser.exit(2, f'{e}\n')


if __name__ == '__main__':
    main()
