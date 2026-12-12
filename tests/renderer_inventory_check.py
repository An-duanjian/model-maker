from pathlib import Path
import sys,io,base64,json,struct,os,subprocess
from collections import Counter
from golden_master import WORKSPACE,MODEL,NP,Server
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'battle_assets'))
from visual_studio import Studio,Bundle,sha,read_json
import studio_renderers as sr
import studio_audit as audit
from geometry import submesh_faces,index_format
from PIL import Image


def png(size):
    buf=io.BytesIO()
    Image.new('RGBA',tuple(size),(211,14,149,255)).save(buf,'PNG')
    return base64.b64encode(buf.getvalue()).decode()


def build(st,d):
    assert st.preflight(d)['ok'],st.preflight(d)
    result=st.build(d)
    dest=Path(result['output'])
    assert read_json(dest/'complete.json')==result and result['runtimePlaybackVerified'] is False
    diff=read_json(dest/'semantic-diff.json')
    assert diff['draftSHA256']==result['evidence']['draftSHA256']
    assert sha(st.actor.path.read_bytes())==st.man['sourceSha256']
    for row in diff['bundles']:
        assert sha((dest/row['path']).read_bytes())==row['candidateSHA256']
        assert not any(obj['change']=='移除' for obj in row['objects'])
    return result,Bundle(Path(result['files']['actor']),'actor')


def faces(t):
    return Counter(tri for sub in t['m_SubMeshes'] for _,tri,_ in submesh_faces(bytes(t['m_IndexBuffer']),sub,*index_format(t)))


def material_image(b,ptr):
    mat=b.obj[ptr['m_PathID']].read_typetree()
    tex=dict(mat['m_SavedProperties']['m_TexEnvs'])['_MainTex']['m_Texture']
    return b.obj[tex['m_PathID']].read().image


def run(out):
    out.mkdir(parents=True,exist_ok=False)
    log={}
    rect=dict(origin=[-1,3],size=[3,3])
    segments=list(sr.tiles(rect,(4,4)))
    assert len(segments)==4 and sum((r-l)*(b-t) for (l,t,r,b),_ in segments)==9
    mock={'m_IndexBuffer':struct.pack('<12H',0,1,2,2,1,3,4,5,6,6,5,7),
          'm_SubMeshes':[dict(indexCount=6,firstByte=i*12,topology=0) for i in range(2)]}
    part=dict(ids=[4,5,6],triangles=[0,1,2]);before=faces(mock)
    assert sr.split_indices(mock,{'1':[('a',part)]})==['a'] and faces(mock)==before
    assert [s['indexCount'] for s in mock['m_SubMeshes']]==[6,3,3]
    try: sr.split_indices(mock,{'2':[('a',part),('b',part)]})
    except ValueError: pass
    else: raise AssertionError('ambiguous face accepted')
    st=Studio(WORKSPACE/'SpineProjects/603720',None,out)
    static=[k for k,r in st.renderers.items() if r['kind']=='MeshRenderer']
    assert len(static)==4
    rid=next(p['renderer'] for p in st.by_part.values())
    slot=st.renderers[rid]['slots']['0']
    d=st.empty()|{'renderers':{static[0]:{'slots':{'0':png((64,64))}},static[1]:{'enabled':False},rid:{'slots':{'0':png(slot['size'])}}}}
    result,b=build(st,d)
    for key in [static[0],rid]:
        rt=b.obj[int(key)].read_typetree()
        assert material_image(b,rt['m_Materials'][0]).getpixel((2,2))==(211,14,149,255)
    header=b.of('AssetBundle')[0].read_typetree()
    for path,entry in header['m_Container']:
        ids={r['m_PathID'] for r in header['m_PreloadTable'][entry['preloadIndex']:entry['preloadIndex']+entry['preloadSize']]}
        for key in (static[0],rid):
            mat=b.obj[int(key)].read_typetree()['m_Materials'][0]['m_PathID']
            assert (mat in ids)==(int(key) in ids),path
    assert not b.obj[int(static[1])].read_typetree()['m_Enabled']
    assert all(b.original[int(i)]==st.actor.original[int(i)] for i in static[2:])
    log[st.id]=result;print(st.id,result['semanticDiff'],flush=True)
    st=Studio(WORKSPACE/'SpineProjects.Japan/2501730',None,out)
    p=next(p for p in st.by_part.values() if p['repeatUV'] and not p['adjustedUV'])
    rid=p['renderer'];rect=sr.template(st,p['name']);assert p['lock'] and rect['tile']==[0,1]
    d=st.empty()|{'renderers':{rid:{'parts':{p['name']:png(rect['size'])}}}}
    adjusted=next(p for p in st.by_part.values() if p['repeatUV'] and p['adjustedUV'])
    for edit in [{'parts':{adjusted['name']:png((1,1))}}, {'slots':{'0':png((1,1))}}, {'enabled':1}, {'slots':{'3':''}}]:
        assert not st.preflight(st.empty()|{'renderers':{rid:edit}})['ok']
    result,b=build(st,d)
    rt=b.obj[int(rid)].read_typetree()
    assert len(rt['m_Materials'])==2
    old=st.actor.obj[int(p['mesh'])].read_typetree(); new=b.obj[rt['m_Mesh']['m_PathID']].read_typetree()
    assert old['m_VertexData']==new['m_VertexData'] and old['m_BindPose']==new['m_BindPose'] and faces(old)==faces(new)
    assert new['m_SubMeshes'][1]['indexCount']==len(p['triangles'])
    assert all(b.original[i]==digest for i,digest in st.actor.original.items() if i!=int(rid) and st.actor.obj[i].type.name!='AssetBundle')
    im=material_image(b,rt['m_Materials'][1]);assert im.getpixel(tuple(v%a for v,a in zip(rect['origin'],im.size)))==(211,14,149,255)
    # Reopen the real two-submesh result and replace just its second slot.
    from types import SimpleNamespace
    st2=SimpleNamespace(actor=b,renderers=sr.catalog(SimpleNamespace(actor=b)))
    assert len(st2.renderers[rid]['slots'])==2
    second=out/'second-slot.bundle'
    sr.build(st2,b.path,second,{rid:{'slots':{'1':png(im.size)}}})
    b2=Bundle(second,'actor');rt2=b2.obj[int(rid)].read_typetree()
    assert rt2['m_Mesh']==rt['m_Mesh'] and rt2['m_Materials'][0]==rt['m_Materials'][0]
    assert rt2['m_Materials'][1]!=rt['m_Materials'][1]
    assert material_image(b2,rt2['m_Materials'][1]).getpixel((0,0))==(211,14,149,255)
    from studio_observation import original_thumbnails
    _,meta,thumb=next(original_thumbnails(st,d,{p['name']}))
    assert meta['privatePatch'] and Image.open(io.BytesIO(thumb)).getbbox()
    counts=Counter()
    native=Counter(f for _,_,f in submesh_faces(bytes(old['m_IndexBuffer']),old['m_SubMeshes'][0],*index_format(old)))
    for target in st.by_part.values():
        if not target['repeatUV']: continue
        try:
            sr.region(st,target,st.renderers[rid]['slots']['0'])
            assert all(native[f]==1 for f in sr.part_faces(target))
            counts['unique']+=1
        except ValueError:
            assert target['adjustedUV']
            counts['adjusted']+=1
    assert counts=={'unique':7231,'adjusted':474}
    report=audit.tracks(st,str(st.mapping['animations']['wait']['pathID']))
    assert any(r['scalar'] is None for r in report['rows'])
    log[st.id]=result|{'trackReasons':report['reasons'],'repeatUV':dict(counts),'secondSlotIsolated':True};print(st.id,result['semanticDiff'],flush=True)
    st=Studio(MODEL,NP,out)
    key=next(iter(st.npd['cameraPositions']));xyz=st.npd['cameraPositions'][key]['xyz']
    rid=next(iter(st.renderers));d=st.empty()|{'renderers':{rid:{'enabled':False}},'cameras':{key:[xyz[0]+.25,*xyz[1:]]}}
    sample=st.compare_pose(dict(draft=d,clip='wait',time=0));result,b=build(st,d)
    assert result['semanticDiff']['bundles']==4 and result['verification']['nativePoseSamples']==1
    assert sample['sha256']==sha(b.raw)
    d['cameras'][key][0]+=.125
    from studio_project import review_frames
    assert not review_frames(st,d)
    log[st.id]=result;print(st.id,result['semanticDiff'],flush=True)
    (out/'checks.json').write_text(json.dumps(log,indent=2,ensure_ascii=False),encoding='utf8')
    server=Server(ROOT/'battle_assets',out,'browser','--model',WORKSPACE/'SpineProjects.Japan/2501730','--model-only')
    try:
        env=dict(os.environ,EDITOR_URL=server.url,OUT_DIR=str(out),CHROME='C:/Program Files/Google/Chrome/Application/chrome.exe',PLAYWRIGHT_CORE=str(WORKSPACE/'canvas-preview-plugin/node_modules/playwright-core'))
        subprocess.run(['node',ROOT/'tests/renderer_inventory_check.cjs'],env=env,check=True)
    finally: server.close()


if __name__=='__main__': run(Path(sys.argv[1]).resolve())
