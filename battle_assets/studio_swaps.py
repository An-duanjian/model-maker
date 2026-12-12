"""Frame-exclusive skinned variants. Geometry, binding and material stay private to each replacement."""
import base64
from collections import Counter, defaultdict
from hashlib import sha256
from io import BytesIO
import re
import struct

import numpy as np
from PIL import Image
from UnityPy.helpers.MeshHelper import MeshHandler

from analysis.spine_bridge.animation import parse_stream
from analysis.spine_bridge.clip import decode_clip
from contract import Bundle, ref, require
from geometry import part_faces
from model_observe import pose_sample
from studio_layers import remove_faces
from studio_marks import add_node, apply, clone_texture, crc, vertex_buffer, xyz
from studio_motion import frame_range, source_clip
from studio_motion_pose import role


def private_names(part):
    suffix=sha256(part.encode()).hexdigest()[:16]
    return 'studio_swaporig_'+suffix,'studio_swapalt_'+suffix


def remapping(app,target,donor):
    require(role(target['anchor'])==role(donor['anchor']),'源片与备用片的主骨部位或左右侧不匹配')
    lookup=defaultdict(list)
    for name in target['influences']: lookup[role(name)].append(name)
    names={b['name']:i for i,b in enumerate(app.pose_data['bones'])}
    result={}
    for name in donor['influences']:
        options=lookup[role(name)]
        require(len(options)==1,'备用片骨骼不能唯一对应目标：'+name)
        result[str(names[name])]=names[options[0]]
    return result


def source_geometry(app,draft,p):
    mesh=app.mapping['meshes'][p['mesh']]
    edits=draft['vertices'].get(p['mesh'],{})
    ids=p['ids']
    return {'positions':[edits.get(str(i),mesh['positions'][i]) for i in ids],
            'indices':[mesh['boneIndices'][i] for i in ids],'weights':[mesh['boneWeights'][i] for i in ids],
            'uv':p['uvs'],'tr':p['triangles']}


def bind_vertices(app,p,geom,remap):
    """Generate the projected renderer input directly from the native bind poses."""
    mesh=app.mapping['meshes'][p['mesh']]
    indices={b['pathID']:b['spineIndex'] for b in app.mapping['bones']}
    vertices=[]; ppu=app.mapping['pixelsPerUnit']
    for pos,ii,ww in zip(geom['positions'],geom['indices'],geom['weights']):
        vertices.append(sum(w>0 for w in ww))
        for i,w in zip(ii,ww):
            if w>0:
                x,y,z=apply(mesh['bindPoses'][i],pos)
                vertices.extend([remap[str(indices[mesh['boneTransformIDs'][i]])],-z*ppu,y*ppu,w])
    return vertices


def checked_png(encoded):
    require(type(encoded) is str and 0<len(encoded)<=8_000_000,'请提供透明 PNG')
    with Image.open(BytesIO(base64.b64decode(encoded,validate=True))) as im:
        require(im.format=='PNG' and 1<=im.width<=2048 and 1<=im.height<=2048,'透明 PNG 尺寸上限为 2048')
        alpha=im.convert('RGBA').getchannel('A')
        require(alpha.getbbox() and alpha.getextrema()[0]==0,'画布应有透明背景和可见图案')
        return im.size


def native_indices(app,p):
    handler=MeshHandler(app.actor.obj[int(p['mesh'])].read())
    handler.process()
    wanted=set(part_faces(p))
    indices={n:i for i,n in enumerate(p['ids'])}
    result=[indices[n] for sub in handler.get_triangles() for face in sub if tuple(sorted(face)) in wanted for n in face]
    require(len(result)==len(p['triangles']),'原片原生面未配对')
    return result


def signed_areas(points,triangles):
    rows=points[np.asarray(triangles).reshape(-1,3)]
    a,b=rows[:,1]-rows[:,0],rows[:,2]-rows[:,0]
    return a[:,0]*b[:,1]-a[:,1]*b[:,0]


def nearest_weights(q,xy,triangles):
    best=float('inf'); found=None
    for tri in triangles:
        pts=xy[tri]; a,b,c=pts
        matrix=np.column_stack([b-a,c-a])
        if abs(np.linalg.det(matrix))<1e-8: continue
        s,t=np.linalg.solve(matrix,q-a); bary=np.array([1-s-t,s,t])
        if min(bary)>=-1e-7: return tri,np.maximum(bary,0)/np.maximum(bary,0).sum()
        for i,j in ((0,1),(1,2),(2,0)):
            edge=pts[j]-pts[i]
            u=np.clip(np.dot(q-pts[i],edge)/np.dot(edge,edge),0,1)
            delta=q-(pts[i]+edge*u); gap=delta@delta
            if gap<best:
                best=gap; bary=np.zeros(3);bary[i]=1-u;bary[j]=u;found=(tri,bary)
    require(found is not None,'底片在取样帧未展开')
    return found


def make_custom(app,draft,p,req):
    width,height=checked_png(req['png']); uv=req['uv'];tri=req['triangles']
    require(isinstance(uv,list) and 6<=len(uv)<=16000 and len(uv)%2==0 and all(0<=v<=1 for v in uv)
            and isinstance(tri,list) and 3<=len(tri)<=48000 and len(tri)%3==0
            and all(type(i) is int and 0<=i<len(uv)//2 for i in tri),'新轮廓 UV 或三角面无效')
    camera=req['registration']
    require(camera['width']==width and camera['height']==height and 0<camera['s']<1e6,'画布尺寸与姿势参照不匹配')
    frame=req['frame'];rate,_=frame_range(app,req['clip'],[frame,frame])
    bones=app.pose_data['bones']; mesh=app.mapping['meshes'][p['mesh']]; geom=source_geometry(app,draft,p)
    mats=pose_sample(bones,source_clip(app,draft,req['clip'],'draft')['tracks'],frame/rate)
    mapping={b['pathID']:b['spineName'] for b in app.mapping['bones']}
    ppu=app.mapping['pixelsPerUnit']; affines={}
    for i in {i for ii,ww in zip(geom['indices'],geom['weights']) for i,w in zip(ii,ww) if w>0}:
        bm=mesh['bindPoses'][i]; m=mats[mapping[mesh['boneTransformIDs'][i]]]['world']
        bind=np.array([[-ppu*bm[f'e2{k}'] for k in range(4)],[ppu*bm[f'e1{k}'] for k in range(4)]])
        A=np.reshape(m[:4],(2,2))@bind; A[:,3]+=m[4:];affines[i]=A
    def affine(ii,ww):return sum(affines[i]*w for i,w in zip(ii,ww) if w>0)
    xy=np.array([affine(ii,ww)@[*pos,1] for pos,ii,ww in zip(geom['positions'],geom['indices'],geom['weights'])])
    faces=np.array(p['triangles']).reshape(-1,3);pos=[];indices=[];weights=[]
    for u,v in np.array(uv).reshape(-1,2):
        q=np.array([(u*width-camera['x'])/camera['s'],(camera['y']-v*height)/camera['s']])
        face,bary=nearest_weights(q,xy,faces); ws=Counter()
        for vertex,coef in zip(face,bary):
            for i,w in zip(geom['indices'][vertex],geom['weights'][vertex]):
                if w*coef>0:ws[i]+=w*coef
        pairs=ws.most_common(4);total=sum(w for _,w in pairs)
        require(total>1e-8,'新轮廓没有有效蒙皮')
        ii=[i for i,w in pairs];ww=[float(w/total) for i,w in pairs]
        depth=float(sum(geom['positions'][vert][0]*c for vert,c in zip(face,bary)))
        A=affine(ii,ww)
        require(abs(np.linalg.det(A[:,1:3]))>1e-6,'这帧底片折叠，无法绑定新轮廓')
        y,z=np.linalg.solve(A[:,1:3],q-A[:,0]*depth-A[:,3])
        pos.append([depth,float(y),float(z)]);indices.append(ii+[0]*(4-len(ii)));weights.append(ww+[0.]*(4-len(ww)))
    source_areas=signed_areas(xy,native_indices(app,p))
    orientation=np.sign(source_areas.sum())
    require(orientation!=0 and np.abs(source_areas[source_areas*orientation<0]).sum() < .01*np.abs(source_areas).sum(),
            '参照帧有折叠重叠的三角面，请选择展开帧进行绑定')
    new_faces=np.asarray(tri).reshape(-1,3).copy()
    areas=signed_areas(np.asarray(uv).reshape(-1,2)*[width,-height],tri)
    require(np.all(np.abs(areas)>1e-8),'新轮廓有退化三角面')
    flip=areas*orientation<0
    new_faces[flip]=new_faces[flip][:,[0,2,1]]
    out={'positions':pos,'indices':indices,'weights':weights,'uv':uv,'tr':new_faces.ravel().tolist(),'png':req['png']}
    out['vertices']=bind_vertices(app,p,out,remapping(app,p,p))
    return out


def prepare(app,draft,req):
    p=app.by_part[req['part']]
    donor=app.by_part[req['donor']] if req['op']=='swap' else p
    value={'clip':req['clip'],'frames':req['frames'],'donor':donor['name'],'remap':remapping(app,p,donor)}
    if req['op']=='custom':value['custom']=make_custom(app,draft,p,req)
    app.validate(draft|{'swaps':draft.get('swaps',{})|{p['name']:value}})
    return {'value':value}


def validate_swaps(app,draft,check):
    swaps=draft['swaps']
    with check.at('swap.invalid','parts'):
        require(type(swaps) is dict,'动作换片格式无效')
    if not isinstance(swaps,dict):return
    for key,v in swaps.items():
        with check.at('swap.invalid','parts',key):
            require(key in app.by_part and type(v) is dict and {'clip','frames','donor','remap'}<=v.keys()<=
                    {'clip','frames','donor','remap','custom'} and v['donor'] in app.by_part,'动作换片缺少目标或备用片')
            p=app.by_part[key]; donor=app.by_part[v['donor']]
            require(key not in draft['hidden'] and p.get('maskGroup') not in draft['masked'],'目标原片已隐藏')
            require(all(not row['lock'] and row['name'] not in draft['skins'] and
                        app.actor.obj[int(row['renderer'])].type.name=='SkinnedMeshRenderer' and
                        not app.mapping['attachments'][row['name']]['previewUvAdjusted'] for row in (p,donor)),
                    '换片需要可编辑的原始蒙皮面和可重现的 UV')
            require(v['remap']==remapping(app,p,donor),'换片骨骼映射已失配')
            frame_range(app,v['clip'],v['frames'])
            if 'custom' not in v:
                require(key!=v['donor'],'请选择另一张备用片')
                continue
            g=v['custom'];require(key==v['donor'] and isinstance(g,dict) and g.keys()==
                    {'positions','indices','weights','uv','tr','vertices','png'},'新片网格格式无效')
            checked_png(g['png']);n=len(g['positions']);mesh=app.mapping['meshes'][p['mesh']]
            allowed={i for vertex in p['ids'] for i,w in zip(mesh['boneIndices'][vertex],mesh['boneWeights'][vertex]) if w>0}
            require(3<=n<=8000 and len(g['uv'])==2*n and len(g['indices'])==len(g['weights'])==n
                    and len(g['tr'])%3==0 and 3<=len(g['tr'])<=48000 and all(type(i) is int and 0<=i<n for i in g['tr'])
                    and all(0<=v<=1 for v in g['uv']),'新片顶点或三角面越界')
            for pos,ii,ww in zip(g['positions'],g['indices'],g['weights']):
                require(len(pos)==3 and all(abs(x)<1e5 for x in pos) and len(ii)==len(ww)==4
                        and all(type(i) is int and 0<=w<=1 and (w==0 or i in allowed) for i,w in zip(ii,ww))
                        and abs(sum(ww)-1)<1e-5,'新片蒙皮权重无效')
            require(g['vertices']==bind_vertices(app,p,g,v['remap']),'预览与原生绑定坐标不同')


def add_switches(tree,pairs,rate):
    muscle=tree['m_MuscleClip'];stream=muscle['m_Clip']['data']['m_StreamedClip']
    bindings=tree['m_ClipBindingConstant']['genericBindings']
    require(bindings and not muscle['m_ValueArrayReferencePose'] and all(i==-1 for i in muscle['m_IndexArray']),
            '此动作的原生绑定布局尚不支持换片')
    old=parse_stream(stream);old_size=4*len(stream['data']);n=len(pairs)
    frames={t:{i+n:struct.pack('<i',i+n)+r[4:] for i,r in rows.items()} for t,rows in old.items()}
    start,stop=muscle['m_StartTime'],muscle['m_StopTime'];last=round((stop-start)*rate)
    template=next((b for b in bindings if b['typeID']==4 and not b['customType']),None)
    require(template is not None,'动作没有可重用的原生变换绑定格式')
    additions=[];delta=[];taken={row['path'] for row in bindings}
    for i,(h,interval,alternate) in enumerate(pairs):
        require(h not in taken,'换片动画路径冲突');taken.add(h)
        additions.append(dict(template,path=h,attribute=(crc('_fade')&0x0fffffff)|0x80000000,
                              typeID=137,customType=22,isPPtrCurve=0))
        a,b=interval
        def value(f):return float((a<=f<=b)==alternate)
        for f in sorted({0,a,b+1}):
            if f>last:continue
            exact=min(stop,start+f/rate);t=np.float32(exact)
            if float(t)>exact:t=np.nextafter(t,np.float32(-np.inf))
            frames.setdefault(float(t),{})[i]=struct.pack('<i4f',i,0,0,0,value(f))
        delta.append({'m_Start':value(0),'m_Stop':value(last)})
    raw=b''.join(struct.pack('<fi',t,len(rows))+b''.join(r for _,r in sorted(rows.items())) for t,rows in sorted(frames.items()))
    stream.update(curveCount=stream['curveCount']+n,data=list(struct.unpack('<%dI'%(len(raw)//4),raw)))
    bindings[:0]=additions;muscle['m_ValueArrayDelta'][:0]=delta
    tree['m_MuscleClipSize']+=len(raw)-old_size+8*n
    decode_clip(tree,{})


def clone_piece(app,bundle,trees,draft,target,donor,v,name,alternate):
    ro=bundle.obj[int(target['renderer'])];rt=ro.read_typetree()
    go=bundle.obj[rt['m_GameObject']['m_PathID']].read_typetree()
    parent=go['m_Component'][0]['component']['m_PathID']
    geom=v.get('custom') if alternate else None
    custom=geom is not None
    geom=geom or source_geometry(app,draft,donor)
    mp=app.mapping['meshes'][donor['mesh']]; mesh=bundle.obj[int(donor['mesh'])];tree=mesh.read_typetree()
    bones=app.mapping['bones'];lookup={b['pathID']:b for b in bones}
    remap=v['remap'] if alternate else remapping(app,target,target)
    used=sorted({i for ii,ww in zip(geom['indices'],geom['weights']) for i,w in zip(ii,ww) if w>0})
    targets=[bones[remap[str(lookup[mp['boneTransformIDs'][i]]['spineIndex'])]] for i in used]
    binds=[mp['bindPoses'][i] for i in used]; boxes=[]
    for i,bm in zip(used,binds):
        coords=np.array([apply(bm,pos) for pos,ii,ww in zip(geom['positions'],geom['indices'],geom['weights'])
                         if any(j==i and w>0 for j,w in zip(ii,ww))])
        boxes.append({'m_Min':xyz((coords.min(axis=0)-.01).tolist()),'m_Max':xyz((coords.max(axis=0)+.01).tolist())})
    raw,ch,box=vertex_buffer(geom['positions'],geom['uv'],geom['weights'],geom['indices'],{k:i for i,k in enumerate(used)})
    indices=geom['tr']
    if not custom:
        indices=native_indices(app,donor)
    require(not any(tree['m_Shapes'].values()) and not any(v.get('m_NumItems') for v in tree['m_CompressedMesh'].values() if isinstance(v,dict)),
            '此原片带有不支持的压缩或形变')
    tree.update(m_Name=name,m_BindPose=binds,m_BoneNameHashes=[crc(b['relativePath']) for b in targets],m_BonesAABB=boxes,
                m_VariableBoneCountWeights={'m_Data':[]},m_IndexFormat=0,m_IndexBuffer=struct.pack('<%dH'%len(indices),*indices),
                m_VertexData={'m_VertexCount':len(geom['positions']),'m_Channels':ch,'m_DataSize':raw},m_LocalAABB=box,
                m_SubMeshes=[dict(firstByte=0,indexCount=len(indices),topology=0,baseVertex=0,firstVertex=0,vertexCount=len(geom['positions']),localAABB=box)],
                m_StreamData=dict(offset=0,size=0,path=''))
    mid=bundle.clone(mesh,tree)
    material_renderer=bundle.obj[int(donor['renderer'])].read_typetree()
    slot=int(re.search(r'__s(\d+)(?:_|$)',donor['name'])[1])
    mat=bundle.obj[material_renderer['m_Materials'][slot]['m_PathID']];mt=mat.read_typetree()
    props=mt['m_SavedProperties'];main=dict(props['m_TexEnvs'])['_MainTex']
    shader=bundle.obj[mt['m_Shader']['m_PathID']].read_typetree()['m_ParsedForm']['m_Name']
    require(shader=='FGO_CH/AlphaBlendSingleFlat' and dict(props['m_Floats']).get('_fade')==1,
            '原材质未使用已验证的透明度开关')
    main.update(m_Scale=dict(x=1.,y=1.),m_Offset=dict(x=0.,y=0.))
    if custom:
        tid=clone_texture(bundle,bundle.obj[main['m_Texture']['m_PathID']],name,geom['png']);main['m_Texture']=ref(tid)
    props['m_Floats']=[(k,float(not alternate) if k=='_fade' else val) for k,val in props['m_Floats']]
    mt['m_Name']=name;material=bundle.clone(mat,mt)
    gid,_=add_node(bundle,trees,parent,name,go['m_Layer'],True)
    rt.update(m_GameObject=ref(gid),m_Mesh=ref(mid),m_Materials=[ref(material)],m_Bones=[ref(int(b['pathID'])) for b in targets],
              m_BlendShapeWeights=[],m_UpdateWhenOffscreen=True)
    bundle.clone(ro,rt)
    return crc(lookup[str(parent)]['relativePath']+'/'+name)


def build_swaps(app,src,dest,draft):
    bundle=Bundle(src,'actor');trees={};remove=defaultdict(Counter);clips=defaultdict(list)
    for key,v in draft['swaps'].items():
        p=app.by_part[key];names=private_names(key)
        remove[int(p['renderer'])].update(part_faces(p))
        for alternate,donor,name in zip((False,True),(p,app.by_part[v['donor']]),names):
            path=clone_piece(app,bundle,trees,draft,p,donor,v,name,alternate)
            clips[v['clip']].append((path,v['frames'],alternate))
    for rid,faces in remove.items():
        ro=bundle.obj[rid];rt=ro.read_typetree();obj=bundle.obj[rt['m_Mesh']['m_PathID']];mesh=obj.read_typetree()
        remove_faces(mesh,faces);rt['m_Mesh']=ref(bundle.clone(obj,mesh));bundle.edit(ro,rt)
    for clip,specs in clips.items():
        obj=bundle.obj[int(app.mapping['animations'][clip]['pathID'])];tree=obj.read_typetree()
        add_switches(tree,specs,app.clip_rates[clip]);bundle.edit(obj,tree)
    bundle.preload_with(app.mapping['sourceRoot']['gameObjectID'],'角色预载表未匹配')
    raw,report=bundle.encode();dest.write_bytes(raw)
    return report|{'swaps':[{k:v[k] for k in ('clip','frames','donor')}|{'target':name,'custom':'custom' in v} for name,v in draft['swaps'].items()],
                  'runtimePlaybackVerified':False}
