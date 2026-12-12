"""On-demand native track inspection and final-file export evidence."""
from collections import Counter, defaultdict
import json
from zlib import crc32
from contract import Bundle, read_json, require, sha
from analysis.spine_bridge.animation import timeline_channel
from analysis.spine_bridge.clip import decode_clip
from UnityPy.enums import ClassIDType


def clip_index(st):
    mapped = {int(c['pathID']): k for k,c in st.mapping['animations'].items()}
    return {str(o.path_id): dict(name=mapped.get(o.path_id) or o.read().m_Name, mapped=o.path_id in mapped)
            for o in st.actor.of('AnimationClip')}


def values(ch):
    if ch['storage']=='constant':
        return [[0, ch['value']]]
    if ch['storage']=='dense':
        return [[ch['beginTime']+i/ch['sampleRate'], v] for i,v in enumerate(ch['values'])]
    return [[k['time'],k['value']] for k in ch['keys']]


def tracks(st, oid):
    item = st.track_index[oid]
    name = item['name']
    mapping = st.mapping['animations'][name]['channels'] if item['mapped'] else {}
    hashes = defaultdict(set)
    for b in st.mapping['bones']:
        path = b['relativePath']
        hashes[crc32(path.encode('utf8','surrogateescape'))].add(path)
    clip = decode_clip(st.actor.obj[int(oid)].read_typetree(),hashes)
    rows, mapped = [], defaultdict(list)
    for token,c in mapping.items():
        mapped[c.get('scalar')].append(token)
    native = set()
    labels = {1:'GameObject · 显隐或状态', 23:'MeshRenderer · 材质或状态', 137:'SkinnedMeshRenderer · 材质或状态',
              21:'Material', 114:'脚本组件', 95:'Animator'}
    labels.update({v.value:v.name for v in ClassIDType if 'Constraint' in v.name})
    for binding in clip['bindings']:
        b = binding['binding']
        kind = b['typeID']
        path = ' / '.join(binding['paths']) or ('根节点' if binding['paths'] else '路径哈希 '+str(b['path']))
        label = binding['property'] if kind==4 else labels.get(kind,'组件 '+str(kind))
        for j,ch in enumerate(binding['channels']):
            scalar = binding['scalarOffset']+j
            native.add(scalar)
            for token in mapped.get(scalar, ['']):
                if token and st.writable_channel(name,token,mapping[token]):
                    continue
                if token:
                    c = mapping[token]
                    reasons = []
                    if token.split('/')[0] in st.locked_bones:
                        reasons.append('影响受保护分片')
                    if c.get('lockedReason'):
                        reasons.append('非平面旋转或祖先变换不可逆')
                    if c.get('factor')==0:
                        reasons.append('初始缩放为零')
                    reason = '、'.join(reasons) or '缺少可写关键帧'
                elif kind!=4 or binding['property']=='unknown':
                    reason = '导入过滤 · 不支持此组件属性'
                elif not binding['paths']:
                    reason = '导入过滤 · 无对应骨骼路径'
                else:
                    reason = '原生分量未映射到可编辑二维轨'
                rows.append(dict(path=path, property=label+'.'+ch['axis'], token=token, scalar=scalar,
                                 typeID=kind, attribute=b['attribute'], reason=reason, storage=ch['storage'], keys=values(ch)))
    for token,c in mapping.items():
        if c.get('scalar') in native:
            continue
        bone,kind,field = token.split('/')
        keys,f = timeline_channel(st.doc['animations'][name]['bones'].get(bone,{}),kind,field)
        rows.append(dict(path=bone, property=kind+'.'+field, token=token, scalar=None, storage=c['storage'],
                         reason='投影预览 · 无原生绑定' if c['storage']=='preview' else '无对应原生绑定',
                         keys=[[k.get('time',0), k.get(f,1 if kind=='scale' else 0)] for k in keys]))
    if item['mapped']:
        for bone,timelines in st.doc['animations'][name]['bones'].items():
            for kind,axes in (('translate','xy'), ('rotate',['value']), ('scale','xy'), ('shear','xy')):
                for field in axes:
                    token = f'{bone}/{kind}/{field}'
                    if token in mapping:
                        continue
                    keys,f = timeline_channel(timelines,kind,field)
                    if keys:
                        rows.append(dict(path=bone,property=kind+'.'+field,token=token,scalar=None,
                                         storage='preview',reason='二维时间线无原生绑定',
                                         keys=[[k.get('time',0),k.get(f,1 if kind=='scale' else 0)] for k in keys]))
    return dict(clip=name, pathID=oid, nativeScalars=len(native), rows=rows, reasons=dict(Counter(r['reason'] for r in rows)))


def ptr(v):
    return f"{v['m_FileID']}:{v['m_PathID']}" if v['m_FileID'] else str(v['m_PathID'])


def describe(o):
    if not o:
        return None
    t = o.read_typetree()
    kind = o.type.name
    out = {'name':t.get('m_Name','')}
    if kind in ('MeshRenderer','SkinnedMeshRenderer','MeshFilter'):
        out.update(gameObject=ptr(t['m_GameObject']))
        if 'm_Mesh' in t:
            out.update(mesh=ptr(t['m_Mesh']))
        if 'm_Materials' in t:
            out.update(materials=list(map(ptr,t['m_Materials'])), enabled=t['m_Enabled'])
    elif kind=='Mesh':
        out.update(submeshes=[{k:s.get(k,0) for k in ('indexCount','firstByte','baseVertex','topology')} for s in t['m_SubMeshes']],
                   indicesSHA256=sha(bytes(t['m_IndexBuffer'])))
    elif kind=='Material':
        out.update(shader=ptr(t['m_Shader']), textures={k:ptr(v['m_Texture']) for k,v in t['m_SavedProperties']['m_TexEnvs']})
    elif kind=='Texture2D':
        out.update(width=t['m_Width'],height=t['m_Height'],format=t['m_TextureFormat'])
    elif kind=='AssetBundle':
        out.update(preload=len(t['m_PreloadTable']), containers=[dict(path=k,asset=ptr(v['asset']),
                   start=v['preloadIndex'],size=v['preloadSize']) for k,v in t['m_Container']])
    return out


def compare(src, final, path):
    require(src.name==final.name, '导出包内部路径与源包不一致')
    rows = []
    for oid in sorted(src.obj.keys() | final.obj.keys()):
        if src.original.get(oid)==final.original.get(oid):
            continue
        a,b = src.obj.get(oid),final.obj.get(oid)
        change = '新增' if not a else '移除' if not b else '修改'
        row = dict(change=change,pathID=str(oid),type=(a or b).type.name,before=describe(a),after=describe(b))
        if row['type']=='AssetBundle' and a and b:
            before,after = a.read_typetree(),b.read_typetree()
            def ranges(tree):
                table = list(map(ptr,tree['m_PreloadTable']))
                slices, result = {}, {}
                for k,v in tree['m_Container']:
                    start,size = v['preloadIndex'],v['preloadSize']
                    require(0 <= start <= start+size <= len(table), '预加载范围越界')
                    if (start,size) not in slices:
                        slices[start,size] = table[start:start+size]
                    result[k,ptr(v['asset'])] = slices[start,size]
                return result
            old,new = ranges(before),ranges(after)
            changes = []
            for key in sorted(old.keys() | new.keys()):
                aa,bb = old.get(key,[]),new.get(key,[])
                if aa!=bb:
                    changes.append(dict(path=key[0],asset=key[1],added=list((Counter(bb)-Counter(aa)).elements()),
                                        removed=list((Counter(aa)-Counter(bb)).elements())))
            row['preloadChanges'] = changes
        rows.append(row)
    return dict(path=path,source=str(src.path), internalPath=final.name, sourceSHA256=sha(src.raw),candidateSHA256=sha(final.raw),
                sourceTypes=dict(Counter(o.type.name for o in src.obj.values())),
                candidateTypes=dict(Counter(o.type.name for o in final.obj.values())),objects=rows,
                actions=[(r['after'] or r['before'])['name'] for r in rows if r['type']=='AnimationClip'])


def export_report(st, d, dest, result):
    evidence = result['evidence']
    roles = {'Servants':'actor', 'np/Servants/Camera':'camera', 'np/NoblePhantasm':'art', 'np/NoblePhantasm/Sequence':'sequence'}
    bundles = []
    for path,digest in evidence['filesSHA256'].items():
        folder,identifier = path.rsplit('/',1)
        role = roles[folder]
        if role=='actor':
            source = st.actor
            expected = st.man['sourceSha256']
        else:
            source = Bundle(st.np/'source'/(role+'.bundle'),role)
            expected = read_json(st.np/'sources.json')[role]
        candidate = Bundle(dest/path,role)
        require(identifier==source.id and sha(candidate.raw)==digest and sha(source.raw)==expected
                and sha(source.path.read_bytes())==expected, '最终候选文件、路径或源包指纹不一致')
        row = compare(source,candidate,path)
        row['pathCheck'] = '资源路径和源包 ID 一致'
        row['frep'] = (dict(expectedMember='Mod/Models/'+identifier, status='仅核对角色 ID，未封装或验证模块版本')
                       if role=='actor' else dict(status='宝具和镜头路由未确认'))
        bundles.append(row)
    frames = evidence['nativeFrames']
    status = dict(editorPreview='仅供参考',draftValidation='通过',offlineReadback='通过',
                  nativePoseSamples=len(frames),samplesWithIssues=sum(bool(f['issues']) for f in frames),
                  sampleSource='角色候选包' if 'actor' in result['files'] else '原角色包', runtimePlaybackVerified=False)
    result['verification'] = status
    result['semanticDiff'] = dict(json='semantic-diff.json',text='差异报告.txt',
                                  objects=sum(len(b['objects']) for b in bundles), bundles=len(bundles))
    report = dict(project=st.fp,draftSHA256=evidence['draftSHA256'],verification=status,bundles=bundles,
                  rendererEdits={rid:dict(enabled=e.get('enabled'),slots=list(e.get('slots',{})),parts=list(e.get('parts',{})),
                                          paths=st.renderers[rid]['paths']) for rid,e in d.get('renderers',{}).items()},
                  edits={k:list(v) for k,v in d.items() if isinstance(v,dict) and v})
    def dump(v):
        return json.dumps(v,ensure_ascii=False)
    lines = ['Model Maker · 源包与最终候选包差异','草稿 SHA-256 '+report['draftSHA256'],
             '预检及离线回读通过。原生姿势采样 %d 帧，含问题 %d 帧。未验证游戏运行。'%(len(frames),status['samplesWithIssues']),
             '草稿范围 '+dump(report['edits']), '渲染器修改 '+dump(report['rendererEdits'])]
    for r in bundles:
        lines.extend(['',r['path']+' · '+r['internalPath'],'源包 '+r['source'], r['pathCheck']+' · FRep '+r['frep'].get('expectedMember','')+' '+r['frep']['status'], '源包类型 '+dump(r['sourceTypes']),
                      '候选类型 '+dump(r['candidateTypes']), '变化动作 '+('、'.join(r['actions']) or '无动作对象变化')])
        for row in r['objects']:
            def summary(obj):
                if not obj:
                    return '无'
                return dump({k:v for k,v in obj.items() if k!='containers'})
            lines.append(f"{row['change']} {row['type']} #{row['pathID']}  {summary(row['before'])} → {summary(row['after'])}")
            for path,added,removed in sorted({(c['path'],tuple(c['added']),tuple(c['removed'])) for c in row.get('preloadChanges',[])}):
                lines.append(f'  预加载 {path} 新增 {dump(added)} 移除 {dump(removed)}')
    (dest/'semantic-diff.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    (dest/'差异报告.txt').write_text('\n'.join(lines),encoding='utf-8-sig')
