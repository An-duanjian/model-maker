"""Run the P0 matrix against local, unmodified sample projects with isolated session folders."""
from pathlib import Path
import gzip
import hashlib
import json
import os
import subprocess
import sys
import time
from golden_master import Server, WORKSPACE, MODEL, NP

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'battle_assets'))
from visual_studio import Studio, jb
from model_observe import OPS, SCHEMA, PROPOSAL_SCHEMA


def run(out):
    out.mkdir(parents=True, exist_ok=False)
    report = {}
    projects = [MODEL, *(WORKSPACE/'SpineProjects'/n for n in ('603700','603710','603720')),
                WORKSPACE/'SpineProjects.Japan/2501730']
    for model in projects:
        with (model/'source/model.bundle').open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        start = time.perf_counter()
        st = Studio(model, NP if model == MODEL else None, out/'matrix')
        info = st.info()
        elapsed = time.perf_counter()-start
        assert not st.mesh.loaded, 'decoded mesh at startup'
        assert digest == st.man['sourceSha256']
        cap = info['capabilities']
        assert '没有可导出的修改' in st.preflight(st.empty())['issues'][0]['message']
        assert '找不到' in st.preflight(st.empty() | {'skins':{'missing':{}}})['issues'][0]['message']
        bad_image = {next(k for k in st.textures if k.startswith('m')):'!'}
        assert any('Base64 数据损坏' in i['message'] for i in st.preflight(st.empty() | {'textures':bad_image})['issues'])
        parts = cap['parts']
        assert parts['editable'] + parts['locked'] == len(st.by_part)
        assert sum(parts['reasons'].values()) == parts['locked']
        assert parts['skin'] == sum(p['inherit'] for p in st.by_part.values())
        assert parts['repeat'] == sum(any(a.get('previewUvTileOffset', [])) for a in st.mapping['attachments'].values())
        if st.id == '2501730': assert parts['repeat'] == 7705 and parts['total'] == 9107
        if st.id == '603720': assert sum(r['kind']=='MeshRenderer' for r in cap['renderers']) == 4
        if st.id == '205420': assert cap['cameras']['positions'] and cap['cameras']['curves']
        channels = cap['channels']
        assert sum(channels.values()) == sum(len(m['channels']) for m in st.mapping['animations'].values())
        keys = whole = 0
        for name in info['clips']:
            for ch in st.clip(name)['channels'].values():
                if ch['whole']: whole += 1
                else: keys += 1
        assert (keys, whole) == (channels['keys'], channels['whole'])
        for mid, meta in info['meshes'].items():
            data = st.mesh[mid]
            assert (meta['vertices'],meta['faces']) == (len(data['positions']),len(data['triangles']))
            assert data['locked'] == sorted(st.locked_verts[mid])
        assert info['tool']['operations'] == OPS and info['tool']['observation'] == SCHEMA and info['tool']['proposal'] == PROPOSAL_SCHEMA
        report[st.id] = dict(secondsToInfo=round(elapsed,3), source=digest, capabilities=cap, tool=info['tool'])
        print(st.id, elapsed, parts, flush=True)
        del st
    (out/'matrix.json').write_text(json.dumps(report, ensure_ascii=False, indent=2),encoding='utf8')
    server = Server(ROOT/'battle_assets',out,'large','--model',projects[-1],'--model-only')
    try:
        def get(route, encoding='gzip'):
            status, headers, raw = server.call(route,headers={'Accept-Encoding':encoding})
            assert status == 200
            if encoding == 'gzip;q=0': assert not headers.get('Content-Encoding')
            return json.loads(gzip.decompress(raw) if headers.get('Content-Encoding') else raw), len(raw)
        old, raw_size = get('pose','gzip;q=0')
        skeleton, size = get('skeleton')
        assert all(old[k] == skeleton[k] for k in old if k != 'parts')
        for i, offset in enumerate(range(0,skeleton['count'],skeleton['pageSize'])):
            page, length = get('pose-page?id='+str(i))
            size += length
            assert page['parts'] == old['parts'][offset:offset+skeleton['pageSize']]
        assert size < raw_size/2
        # New per-part diagnostics are additional fields; compare to the old wire layout as well.
        for part in old['parts']:
            for field in ('material','repeatUV','adjustedUV','protectedBone'):
                part.pop(field)
        baseline = len(jb(old))
        assert server.call('pose-page?id=-1')[0] == server.call('pose-page?id=800')[0] == 400
        print('Raw pose and gzip transport',raw_size,size,flush=True)
        (out/'transport.json').write_bytes(jb(dict(previousPoseBytes=baseline,uncompressedPose=raw_size,compressedRig=size)))
        env = dict(os.environ, EDITOR_URL=server.url, OUT_DIR=str(out))
        env.setdefault('CHROME','C:/Program Files/Google/Chrome/Application/chrome.exe')
        env.setdefault('PLAYWRIGHT_CORE',str(WORKSPACE/'canvas-preview-plugin/node_modules/playwright-core'))
        subprocess.run(['node',str(ROOT/'tests/inventory_check.cjs')],env=env,check=True)
    finally:
        server.close()


if __name__ == '__main__':
    run(Path(sys.argv[1]).resolve())
