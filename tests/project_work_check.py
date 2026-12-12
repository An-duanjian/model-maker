"""Exercise the public workbench, relocation and proposal re-review on a disposable copy of a real work."""
import argparse
import base64
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import shutil
from golden_master import Server

CODE = Path(__file__).resolve().parents[1] / 'battle_assets'
sys.path.insert(0,str(CODE))
from studio_project import MANIFEST, open_work, save_as
from model_observe import Observation
from PIL import Image


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work',type=Path)
    parser.add_argument('out',type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True,exist_ok=False)
    app = open_work(args.work.resolve())
    original = app.output / 'draft.json'
    before = hashlib.sha256(original.read_bytes()).hexdigest()
    draft = app.draft()
    assert len(draft['props'])==23 and len(draft['marks'])==4
    source = Path(save_as(app,out,'原作品',draft)['path'])
    assert next(source.glob('*.svg')).is_file()
    cloned = open_work(source)
    assert (cloned.output/'draft.json').read_bytes()==original.read_bytes()
    bench = Server(CODE,out,'workbench','--empty')
    def request(url,route,body=None,*,expect=200):
        import urllib.parse
        origin = urllib.parse.urlsplit(url).netloc
        code, _, raw = bench.call(route,body,{'Origin':'http://'+origin,'Content-Type':'application/json'},base=url)
        assert code==expect,(route,code,raw[:800])
        return json.loads(raw)
    try:
        def enter(root):
            return request(bench.url,'project-open',{'model':str(root)})['url']
        url = enter(source/MANIFEST)
        info=request(url,'info')
        assert info['work']['path']==str(source) and request(url,'draft')==draft
        ops = list(draft['props'])
        changed = deepcopy(draft)
        changed['props'][ops[0]]['x'] += 2
        # Two independent editor processes share one draft and one If-Match baseline.
        peer=Server(CODE,out,'peer','--model',cloned.model,'--np',cloned.np,'--output',cloned.output.parent.parent)
        try:
            tag=bench.call('draft',base=url)[1]['ETag']
            other=deepcopy(draft)
            other['props'][ops[0]]['y']+=1
            def save_at(args):
                address,value=args
                return bench.call('save',value,{'Origin':'/'.join(address.split('/')[:3]),
                    'Content-Type':'application/json','If-Match':tag},base=address)[0]
            with ThreadPoolExecutor(max_workers=2) as pool:
                assert sorted(pool.map(save_at,[(url,changed),(peer.url,other)]))==[200,409]
            current_tag=bench.call('draft',base=url)[1]['ETag']
            assert bench.call('save',draft,{'Origin':'/'.join(url.split('/')[:3]),
                              'Content-Type':'application/json','If-Match':current_tag},base=url)[0]==200
        finally:
            peer.close()
        request(url,'project-checkpoint',{'name':'配色完成','draft':draft})
        request(url,'pose-bookmarks',{'clip':'wait','time':.8,'action':'add'})
        result = request(url,'project-save-as',{'name':'另一造型','parent':str(out),'draft':changed})
        sibling = Path(result['path'])
        moved = out/'移动后 中文'
        assert sibling.parent==moved.parent==out
        sibling.rename(moved)
        second = enter(moved)
        assert second!=url and request(second,'draft')==changed and request(url,'draft')==draft
        assert request(second,'info')['work']['id']!=info['work']['id']
        assert {'clip':'wait','time':.8} in request(second,'pose-bookmarks')
        points = request(second,'project-checkpoint',{})['items']
        assert request(second,'project-checkpoint',{'id':points[0]['id']})['draft']==draft
        request(url,'project-save-as',{'name':source.name,'parent':str(out),'draft':draft},expect=400)
        raw=io.BytesIO()
        Image.new('RGBA',(1,1)).save(raw,'PNG')
        payload={'draft':changed,'frame':base64.b64encode(raw.getvalue()).decode(),
                 'view':{'clip':'wait','time':.8,'part':ops[0]}}
        origin=second.split('/',3)[:3]
        headers={'Origin':'/'.join(origin),'Content-Type':'application/json'}
        def observe(body,path):
            status,_,data=bench.call('observe',body,headers,base=second)
            assert status==200,data[:300]
            path.write_bytes(data)
            return Observation(path)
        pack=observe(payload,out/'full.zip')
        states=[r['frameState'] for r in pack.parts.values() if r['kind']=='attachment']
        assert states.count('degenerate')==20 and states.count('expanded')==3,states
        focused=observe(payload|{'view':payload['view']|{'scope':'selection'}},out/'focus.zip')
        assert ops[0] in focused.parts and len(focused.parts)<len(pack.parts) and list(focused.clips)==['wait']
        edit={'op':'attachment.edit','part':ops[0],'set':{'x':changed['props'][ops[0]]['x']+3}}
        proposal=pack.proposal('肩扣',[edit])
        different=deepcopy(changed)
        different['props'][ops[1]]['x']+=1
        assert request(second,'proposal-preview',{'draft':different,'proposal':proposal})['changes']
        different['props'][ops[0]]['y']+=2
        assert '第 1 项' in request(second,'proposal-preview',{'draft':different,'proposal':proposal},expect=400)['error']
        invalid=[edit|{'part':'missing-part'}]
        (out/'ops.json').write_text(json.dumps(invalid),'utf8')
        call=subprocess.run([sys.executable,'-B','-X','utf8',str(CODE/'model_observe.py'),str(out/'full.zip'),
                             'plan',str(out/'ops.json'),str(out/'invalid.json')],capture_output=True)
        assert call.returncode!=0 and not (out/'invalid.json').exists() and b'missing-part' in call.stderr
        assert 'missing-part' in request(second,'proposal-preview',{'draft':changed,'proposal':proposal|{'operations':invalid}},expect=400)['error']
        mark=next(iter(changed['marks']))
        clip=pack.action('wait')
        token,ch=next((k,v) for k,v in clip['channels'].items() if 'edits' not in v)
        actions=[{'op':'mark.edit','part':mark,'set':{'label':'新的印记'}},
                 {'op':'action.key','clip':'wait','channel':token,'index':0,'value':ch['values'][0]+1}]
        response=request(second,'proposal-preview',{'draft':changed,'proposal':pack.proposal('',actions)})
        assert response['marks'][mark]['label']=='新的印记' and token in response['keys']['wait']
        env=dict(os.environ,EDITOR_URL=second,OUT_DIR=str(out),PLAYWRIGHT_CORE=str(CODE.parents[1]/'canvas-preview-plugin/node_modules/playwright-core'),
                 CHROME='C:/Program Files/Google/Chrome/Application/chrome.exe')
        (out/'old-proposal.json').write_text(json.dumps(proposal),'utf8')
        subprocess.run(['node',str(Path(__file__).with_suffix('.cjs'))],env=env,check=True,timeout=240)
        damaged=out/'损坏清单'
        damaged.mkdir()
        (damaged/MANIFEST).write_bytes((source/MANIFEST).read_bytes())
        assert '草稿' in request(bench.url,'project-open',{'model':str(damaged)},expect=400)['error']
        broken = damaged / 'session' / app.fp[:16] / 'studio-v4-surface'
        broken.mkdir(parents=True)
        (broken/'draft.json').write_text('{}','utf8')
        shutil.copytree(source/'sources',damaged/'sources')
        assert '指纹' in request(bench.url,'project-open',{'model':str(damaged)},expect=400)['error']
        assert original.is_file() and hashlib.sha256(original.read_bytes()).hexdigest()==before
        print('23 attachments, 4 marks; isolated copies, moved source art, checkpoints, browser Save As, exact draft SHA-256',before)
        print('wait 0.8:',states.count('expanded'),'expanded;',states.count('degenerate'),'collapsed. Valid and stale proposals verified.')
    finally:
        if bench.proc.poll() is None:
            subprocess.run(['taskkill','/PID',str(bench.proc.pid),'/T','/F'],capture_output=True)
        bench.close()


if __name__=='__main__':
    main()
