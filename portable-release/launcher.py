"""Portable entry point. Accept local projects or a raw UnityFS actor, never a demo."""
import argparse
import hashlib
import json
import logging
import os
import sys
import tempfile
import webbrowser
from pathlib import Path
from types import SimpleNamespace

APP = Path(__file__).resolve().parent
HOME = APP.parent
DATA = HOME / 'data'
OUTPUT = DATA / 'drafts'
sys.path[:0] = [str(APP / 'editor'), str(APP)]

def actor_project(source):
    from contract import Bundle
    from analysis.spine_bridge.project import export_project
    bundle = Bundle(source, 'actor')
    model, digest = bundle.id, hashlib.sha256(bundle.raw).hexdigest()
    del bundle
    parent = DATA / 'projects' / model / digest
    parent.mkdir(parents=True, exist_ok=True)
    dest = parent / 'project'
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=parent) as tmp:
            staged = Path(tmp) / 'project'
            export_project(staged, model=model, source=source)
            if json.loads((staged/'source-manifest.json').read_bytes())['sourceSha256'] != digest:
                raise ValueError('读取过程中模型文件发生变化，未启用新工程。')
            try: staged.rename(dest)
            except FileExistsError: pass
    if json.loads((dest/'source-manifest.json').read_bytes())['sourceSha256'] != digest:
        raise ValueError('导入缓存与模型文件不匹配。')
    return dest

def run(model, actor, np, output, open_browser, info_file):
    from visual_studio import serve
    model = actor_project(actor) if actor else Path(model)
    from studio_project import MANIFEST, open_work
    if model.name == MANIFEST and model.is_file():
        model = model.parent
    if (model / MANIFEST).is_file():
        if np: raise ValueError('作品清单已包含宝具工程，请留空额外的宝具路径。')
        app = open_work(model.resolve())
        return serve(app.model, app.np, app.output.parent.parent, open_browser, info_file, library_base=OUTPUT)
    for rel in ('mapping.json','source-manifest.json','editable/character.json','source/model.bundle','baseline/generated.json'):
        if not (model/rel).is_file(): raise ValueError(f'不是完整的模型工程：缺少 {rel}。请选择含 mapping.json 的目录。')
    if np and not (Path(np)/'edit.json').is_file(): raise ValueError('宝具工程缺少 edit.json。只编辑角色时请留空。')
    return serve(model, Path(np) if np else None, output, open_browser, info_file, library_base=OUTPUT)

def choose():
    import tkinter as tk
    from tkinter import ttk, filedialog as fd, messagebox as msg
    from studio_toolbox import Library
    root=tk.Tk(); root.title('FGO 战斗美术编辑器 · 便携版'); root.resizable(True,False)
    entries={k:tk.StringVar() for k in ('model','np','home','query')}; region=tk.StringVar(value='Bilibili'); choice={}; catalog=[]; visible=[]
    pane=ttk.Frame(root,padding=16);pane.pack(fill='both',expand=True);pane.columnconfigure(0,weight=1)
    ttk.Label(pane,text='打开本地工程',font=('Microsoft YaHei UI',13,'bold')).grid(row=0,column=0,sticky='w')
    def browse(key,is_file=False):
        val=(fd.askopenfilename(title='选择角色 UnityFS 文件') if is_file else fd.askdirectory(title='选择目录')); 
        if val:entries[key].set(val)
    def field(i,key,label,raw=False):
        ttk.Label(pane,text=label).grid(row=i,column=0,sticky='w',pady=(7,1));line=ttk.Frame(pane);line.grid(row=i+1,column=0,sticky='ew');line.columnconfigure(0,weight=1)
        ttk.Entry(line,textvariable=entries[key],width=58).grid(row=0,column=0,sticky='ew');ttk.Button(line,text='选目录',command=lambda:browse(key)).grid(row=0,column=1)
        if raw:ttk.Button(line,text='选资源文件',command=lambda:browse(key,True)).grid(row=0,column=2)
    field(1,'model','作品目录、角色源工程，或角色 UnityFS 文件',True);field(3,'np','角色源工程的宝具 / 镜头（可选）')
    def local():
        src=Path(entries['model'].get().strip().strip('"')); np=entries['np'].get().strip().strip('"')
        if not entries['model'].get().strip() or not src.exists():return msg.showwarning('请选择资源','请选择一个模型工程目录或角色资源文件。',parent=root)
        project = src.is_dir() or src.name == 'model-maker.project.json'
        choice.update(mode='local',model=src if project else None,actor=None if project else src,np=np or None);root.destroy()
    ttk.Button(pane,text='打开本地编辑器',command=local).grid(row=5,column=0,sticky='e',pady=6)
    ttk.Separator(pane).grid(row=6,column=0,sticky='ew',pady=5);ttk.Label(pane,text='外部 Toolbox 模型库（可选）').grid(row=7,column=0,sticky='w');field(8,'home','已有 Toolbox 安装目录（本包不附带）')
    lib=Library(OUTPUT)
    if lib.config.exists():entries['home'].set(lib.home())
    line=ttk.Frame(pane);line.grid(row=10,column=0,sticky='ew',pady=5);ttk.Combobox(line,textvariable=region,values=('Bilibili','Japan'),width=9,state='readonly').pack(side='left');ttk.Entry(line,textvariable=entries['query'],width=24).pack(side='left',padx=4);ttk.Label(line,text='名称 / 模型 ID').pack(side='left'); lst=tk.Listbox(pane,height=5,exportselection=False);lst.grid(row=11,column=0,sticky='ew'); state={}
    def filt(*_):
        needle=entries['query'].get().strip().lower();visible[:]=[r for r in catalog if needle in (r['id']+' '+r['name']+' '+r['search']).lower()];lst.delete(0,'end');
        for r in visible:lst.insert('end',('已下载' if r['local'] else '未下载')+' · '+r['id']+' · '+r['name'])
    def refresh():
        try:
            cfg=lib.configure(entries['home'].get().strip().strip('"'));res=lib.catalog(region.get());state.update(home=cfg['home'],region=region.get());entries['home'].set(cfg['home']);catalog[:]=res['rows'];filt()
            if not catalog:msg.showinfo('模型库','没有可用模型，请先在对应区服准备本地资源或清单。',parent=root)
        except Exception as ex:msg.showerror('模型库',str(ex),parent=root)
    entries['query'].trace_add('write',filt);ttk.Button(line,text='读取本服列表',command=refresh).pack(side='right')
    def use_library():
        if not lst.curselection() or state.get('region')!=region.get() or state.get('home')!=entries['home'].get():return msg.showwarning('模型库','请先读取当前目录和区服的列表，然后选一个模型。',parent=root)
        row=visible[lst.curselection()[0]]
        if not row['local'] and not msg.askyesno('确认下载',f"使用外部 Toolbox 下载 {row['id']} 并打开？",parent=root):return
        choice.update(mode='library',region=region.get(),home=state['home'],id=row['id']);root.destroy()
    ttk.Button(pane,text='打开选中模型',command=use_library).grid(row=12,column=0,sticky='e',pady=4);root.mainloop();return choice

def main():
    parser=argparse.ArgumentParser(description='FGO Battle Editor Portable');g=parser.add_mutually_exclusive_group();g.add_argument('--model',type=Path);g.add_argument('--actor',type=Path);g.add_argument('--picker',action='store_true',help='打开原生选择窗口');parser.add_argument('--np',type=Path);parser.add_argument('--output',type=Path,default=OUTPUT);parser.add_argument('--no-browser',action='store_true');parser.add_argument('--info-file',type=Path);args=parser.parse_args()
    if args.model or args.actor:return run(args.model,args.actor,args.np,args.output,not args.no_browser,args.info_file)
    if not args.picker:
        from visual_studio import serve
        return serve(None,None,args.output,not args.no_browser,args.info_file,empty=True)
    choice=choose()
    if not choice:return
    if choice['mode']=='local':return run(choice['model'],choice['actor'],choice['np'],args.output,True,None)
    from studio_toolbox import Library
    lib=Library(OUTPUT);result=lib.open(choice['region'],choice['id'],choice['home'],SimpleNamespace(model=None,np=None,output=OUTPUT),None);webbrowser.open(result['url']+'#parts')

if __name__=='__main__':
    # Prefer the embedded Tcl/Tk even if another interpreter set these variables.
    for name,val in [('TCL_LIBRARY','tcl8.6'),('TK_LIBRARY','tk8.6')]:
        path=HOME/'runtime'/'tcl'/val
        if path.exists():os.environ[name]=str(path)
    try: main()
    except Exception as exc:
        import traceback
        detail=traceback.format_exc();where='';
        try:
            log=DATA/'logs'/'startup.log';log.parent.mkdir(parents=True,exist_ok=True)
            with log.open('a',encoding='utf8') as f:f.write(detail+'\n')
            where='\n日志：'+str(log)
        except OSError:pass
        if sys.stderr is not None:print(detail,file=sys.stderr)
        if len(sys.argv)==1:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None,str(exc)+where,'启动失败',16)
        sys.exit(1)
