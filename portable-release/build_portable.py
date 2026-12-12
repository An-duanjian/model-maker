"""Build a relocatable Win-x64 ZIP from this editor, the tested wheels and CPython 3.13, offline."""
import argparse, hashlib, importlib.metadata as md, os, shutil, struct, sys, zipfile
from pathlib import Path
SRC=Path(__file__).resolve().parent;ROOT=SRC.parent;EDITOR=ROOT/'battle_assets';LIB=ROOT/'deps';PY=Path(sys.base_prefix)
NAME='FGO-Battle-Editor'; parser=argparse.ArgumentParser();parser.add_argument('new_work_dir',type=Path);args=parser.parse_args();work=args.new_work_dir.resolve();work.mkdir(parents=True,exist_ok=False);dest=work/NAME;app=dest/'app';runtime=dest/'runtime';dep=runtime/'packages';ed=app/'editor';bridge=app/'analysis/spine_bridge'
assert sys.version_info[:2]==(3,13) and os.name=='nt' and struct.calcsize('P')==8

def copy(src,to):to.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(src,to)
def text(to,s):to.parent.mkdir(parents=True,exist_ok=True);to.write_text(s,encoding='utf8')
def replace(s,old,new):assert s.count(old)==1,old;return s.replace(old,new)
for n in 'app.js inventory.js asset_review.js edit_transaction.js index.html key_batch.js key_transfer.js library.js agent_workspace.js model_agent.js part_author.js render.js repair.js surface_points.js attachment_fit.js rig_review.js weight_probe.js motion_editor.js style.css workspace.css workbench.html workbench.js workbench.css'.split():copy(EDITOR/'studio-v4'/n,ed/'studio-v4'/n)
copy(EDITOR/'studio_picker.pyw', ed/'studio_picker.pyw')
copy(EDITOR/'action_probe.py',ed/'action_probe.py')
copy(EDITOR/'studio-v4/frame_parts.js', ed/'studio-v4/frame_parts.js')
for n in 'ToolboxModel.dll ToolboxModel.deps.json ToolboxModel.runtimeconfig.json'.split():copy(EDITOR/'toolbox-bridge/runtime'/n,ed/'toolbox-bridge/runtime'/n)
for n in 'contract geometry battle_assets model_observe studio_inventory studio_renderers studio_audit studio_dependencies studio_layers studio_marks studio_masks studio_motion studio_motion_pose studio_pose_library studio_swaps studio_observation studio_planar studio_pose_compare studio_preflight studio_proposals studio_project studio_recolor studio_repair studio_toolbox studio_workbench visual_studio'.split():
    s=(EDITOR/(n+'.py')).read_text('utf8')
    if n=='contract':s=replace(s,"sys.path[:0]=[str(ROOT),str(ROOT/'deps')]","sys.path.insert(0,str(Path(__file__).resolve().parents[1]))")
    if n=='battle_assets':s=s[:s.index('\ndef pair_import(')] # web NP import/build functions only
    text(ed/(n+'.py'),s)
copy(EDITOR/'model_agent_guide.txt',ed/'model_agent_guide.txt')
# The project's spine_bridge is already patched for this package (analysis/README.md).
for n in '__init__ animation bundle clip common mesh preview project props source writeback'.split():copy(ROOT/'analysis/spine_bridge'/(n+'.py'),bridge/(n+'.py'))
text(app/'analysis/__init__.py','');copy(SRC/'launcher.py',app/'launcher.py');copy(SRC/'README.md',dest/'README.md')
(dest/'启动编辑器.cmd').write_bytes(b'@echo off\r\nsetlocal\r\nif not exist "%~dp0runtime\\pythonw.exe" (echo Extract the complete ZIP first. & pause & exit /b 1)\r\nstart "" "%~dp0runtime\\pythonw.exe" -B -X utf8 "%~dp0app\\launcher.py"\r\n')
for n in 'python.exe pythonw.exe python3.dll python313.dll LICENSE.txt'.split():copy(PY/n,runtime/n)
crt=sorted(Path(os.environ['ProgramFiles']).glob('Microsoft Visual Studio/*/*/VC/Redist/MSVC/*/x64/Microsoft.VC*.CRT/msvcp140.dll'))[-1].parent
for n in 'msvcp140.dll vcruntime140.dll vcruntime140_1.dll'.split():copy(crt/n,runtime/n)
for p in (PY/'DLLs').iterdir():
    if p.suffix.lower() in ('.dll','.pyd') and 'test' not in p.name:copy(p,runtime/'DLLs'/p.name)
# Store stdlib .py sources (no developer site, PIP/IDLE/tests, bytecode or build paths).
skip={'__pycache__','site-packages','test','tests','idlelib','ensurepip','venv','turtledemo','__phello__','_pyrepl'}
with zipfile.ZipFile(runtime/'python313.zip','w',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
    for p in (PY/'Lib').rglob('*.py'):
        rel=p.relative_to(PY/'Lib');
        if not skip.intersection(rel.parts) and p.name!='__hello__.py':z.write(p,rel.as_posix())
text(runtime/'python313._pth','python313.zip\n.\nDLLs\npackages\n../app\n../app/editor\n')
for folder in ['tcl8.6','tk8.6','tcl8']:
    for f in (PY/'tcl'/folder).rglob('*'):
        rel=f.relative_to(PY/'tcl');
        if f.is_file() and 'demos' not in rel.parts and f.suffix not in {'.sh','.lib'}:copy(f,runtime/'tcl'/rel)
# Third-party wheel files: use only the distributions actually required, not another site-packages.
# Keep metadata, bundled data/native libraries and licenses; drop tests, build debris and pip launchers.
exclude={'__pycache__','test','tests','benchmarks','docs','doc','examples','.github','include','_pyinstaller','scripts','bin'}
badsuffix={'.pyc','.pyo','.iobj','.ipdb','.pdb','.lib','.exp','.h','.hpp','.pxd','.pyx','.pyi','.c','.cpp','.o','.a','.rst','.whl'}
locked=['archspec','astc-encoder-py','attrs','brotli','etcpak','fmod_toolkit','fsspec','lz4','pillow','pyfmodex','texture2ddecoder','tpk_ar','UnityPy','numpy']; dists={d.metadata['Name'].lower().replace('_','-'):d for d in md.distributions(path=[str(LIB)])};req=[]
for name in locked:
    d=dists[name.lower().replace('_','-')];req.append(d.metadata['Name']+'=='+d.version);base=d._path.parent.resolve()
    for entry in d.files:
        f=Path(d.locate_file(entry)).resolve()
        if not f.is_file() or not f.is_relative_to(base):continue
        rel=f.relative_to(base);parts={n.lower() for n in rel.parts};legal='licenses' in parts or f.name.lower().startswith(('license','copying','notice','authors','copyright')) or 'license' in f.stem.lower()
        if not legal and (exclude.intersection(parts) or f.suffix.lower() in badsuffix or f.name in {'INSTALLER','RECORD','REQUESTED','direct_url.json','py.typed'} or f.name.lower().startswith(('readme','changelog','contributing'))):continue
        if not legal and (f.suffix.lower() in {'.md','.txt'} and 'dist-info' not in str(rel) and name!='numpy'):continue
        if name=='numpy' and not legal and (('f2py' in parts and f.suffix in {'.f','.f90','.pyf','.meson'}) or f.name.startswith('_') and '_tests.' in f.name):continue
        copy(f,dep/rel)
text(dest/'requirements.txt','# FGO Battle Editor portable | Windows x64 | CPython '+sys.version.split()[0]+'\n# Pinned bundled Python dependencies. No pip or network needed to run the ZIP.\n'+'\n'.join(req)+'\n')
archive=work/(NAME+'-win-x64.zip');files=sorted(f for f in dest.rglob('*') if f.is_file());
with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
    for f in files:z.write(f,f.relative_to(work).as_posix())
print('FILES',len(files),'BYTES',archive.stat().st_size,'SHA256',hashlib.file_digest(archive.open('rb'),'sha256').hexdigest());print(archive)
