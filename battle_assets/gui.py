"""Small desktop front end; all edits/validation use the same tested offline CLI."""

from pathlib import Path
import os, queue, threading, subprocess, sys, tkinter as tk
from tkinter import ttk, filedialog, messagebox

ROOT = Path(__file__).resolve().parents[1]
# The same folder as contract.SAMPLES; this file does not import contract.
DATA = Path(os.environ.get('FGO_SAMPLES') or ROOT / 'samples')
NP = DATA / 'np-205420'
MODEL = DATA / 'model-205420'
ACTOR = NP / 'source/actor.bundle'
OUT = ROOT / '改模输出'
CLI = Path(__file__).with_name('battle_assets.py')
OPS = {
    '角色：从 Unity 包导出 Spine 工程': (
        'model-export',
        [('角色包', 'file', ACTOR), ('新工程文件夹', 'newdir', OUT / 'model-project')],
    ),
    '角色：写回贴图与 Spine 动画': (
        'model-build',
        [
            ('模型工程', 'dir', MODEL),
            ('已编辑 Spine JSON', 'file', MODEL / 'editable/character.json'),
            ('新候选包', 'new', OUT / 'actor-edited.bundle'),
        ],
    ),
    '网格：导出 Unity XYZ 为 OBJ': (
        'mesh-export',
        [
            ('角色包', 'file', ACTOR),
            ('Mesh PathID', 'text', '-7951170703984724126'),
            ('新 OBJ', 'new', OUT / 'body.obj'),
        ],
    ),
    '网格：从 OBJ 写回同拓扑模型': (
        'mesh-build',
        [
            ('角色包', 'file', ACTOR),
            ('Mesh PathID', 'text', '-7951170703984724126'),
            ('已编辑 OBJ', 'file', OUT / 'body.obj'),
            ('新候选包', 'new', OUT / 'mesh-edited.bundle'),
        ],
    ),
    '骨骼：导入兼容的完整动画片段': (
        'clip-import',
        [
            ('目标角色包', 'file', ACTOR),
            ('动作来源包', 'file', DATA / 'test-run-02/animation-donor.bundle'),
            ('目标 Clip PathID', 'text', '-5461734113081835496'),
            ('来源 Clip PathID', 'text', '-5461734113081835496'),
            ('新候选包', 'new', OUT / 'clip-edited.bundle'),
        ],
    ),
    '宝具：导出素材、事件和镜头': (
        'np-export',
        [
            ('宝具素材包', 'file', NP / 'source/art.bundle'),
            ('Sequence 包', 'file', NP / 'source/sequence.bundle'),
            ('新工程文件夹', 'newdir', OUT / 'np-project'),
            ('角色包（可选）', '--actor', ACTOR),
            ('普通镜头包（可选）', '--camera', NP / 'source/camera.bundle'),
        ],
    ),
    '宝具：写回事件、贴图与镜头': (
        'np-build',
        [
            ('宝具工程', 'dir', NP),
            ('新输出文件夹', 'newdir', OUT / 'np-candidates'),
            ('编辑清单（可选）', '--edit', ''),
            ('贴图目录（可选）', '--images', ''),
        ],
    ),
    '宝具：导入同槽位整套演出': (
        'np-import-pair',
        [
            ('原版宝具工程', 'dir', NP),
            ('已编辑素材包', 'file', NP / 'source/art.bundle'),
            ('已编辑 Sequence', 'file', NP / 'source/sequence.bundle'),
            ('新输出文件夹', 'newdir', OUT / 'whole-np'),
        ],
    ),
    '检查：角色贴图、网格、骨骼引用': (
        'actor-audit',
        [('角色包', 'file', ACTOR), ('新 JSON', 'new', OUT / 'actor-graph.json')],
    ),
}


class App:
    def __init__(self, root):
        self.root = root
        root.title('FGO 战斗资源工作台 · 离线')
        root.geometry('860x540')
        root.minsize(650, 440)
        self.q = queue.Queue()
        self.busy = False
        main = ttk.Frame(root, padding=14)
        main.pack(fill='both', expand=True)
        self.main = main
        ttk.Label(main, text='角色与宝具资源工作台', font=('Microsoft YaHei UI', 16, 'bold')).pack(
            anchor='w'
        )
        ttk.Label(main, text='初始路径来自国服 205420。所有操作生成新文件，不会写入游戏。').pack(
            anchor='w'
        )
        self.choice = tk.StringVar(value=list(OPS)[0])
        menu = ttk.Combobox(main, values=list(OPS), textvariable=self.choice, state='readonly')
        menu.pack(fill='x', pady=7)
        menu.bind('<<ComboboxSelected>>', lambda e: self.form())
        self.formarea = ttk.Frame(main)
        self.formarea.pack(fill='x')
        self.formarea.columnconfigure(1, weight=1)
        actions = ttk.Frame(main)
        actions.pack(fill='x', pady=6)
        self.go = ttk.Button(actions, text='运行并校验', command=self.run)
        self.go.pack(side='left')
        ttk.Button(
            actions,
            text='打开使用说明',
            command=lambda: os.startfile(Path(__file__).with_name('使用说明.md')),
        ).pack(side='left', padx=7)
        self.status = tk.StringVar(value='就绪')
        ttk.Label(actions, textvariable=self.status).pack(side='left')
        self.log = tk.Text(main, height=9, wrap='word')
        self.log.pack(fill='both', expand=True)
        self.form()
        root.after(200, self.poll)

    def form(self):
        for w in self.formarea.winfo_children():
            w.destroy()
        self.values = []
        for i, (label, kind, default) in enumerate(OPS[self.choice.get()][1]):
            v = tk.StringVar(value=str(default))
            self.values.append((kind, v))
            ttk.Label(self.formarea, text=label).grid(row=i, column=0, sticky='w', padx=(0, 8))
            ttk.Entry(self.formarea, textvariable=v).grid(row=i, column=1, sticky='ew', pady=2)
            if kind != 'text':
                ttk.Button(
                    self.formarea, text='选择', command=lambda k=kind, u=v: self.pick(k, u)
                ).grid(row=i, column=2, padx=4)

    def pick(self, k, v):
        if k == 'newdir':
            p = filedialog.askdirectory(title='选父目录；名称沿用输入框，须为未创建的新目录')
            p = str(Path(p) / (Path(v.get()).name or 'new-project')) if p else ''
        elif k in ('dir', '--images'):
            p = filedialog.askdirectory()
        elif k == 'new':
            p = filedialog.asksaveasfilename(initialfile=Path(v.get()).name)
        else:
            p = filedialog.askopenfilename()
        if p:
            v.set(p)

    def args(self):
        exe = Path(sys.executable)
        exe = exe.with_name('python.exe') if exe.name.lower() == 'pythonw.exe' else exe
        cmd = [str(exe), '-B', str(CLI), OPS[self.choice.get()][0]]
        for k, v in self.values:
            s = v.get().strip()
            if k.startswith('--'):
                if s:
                    cmd.extend([k, s])
            else:
                if not s:
                    raise ValueError('请填写所有必填项')
                cmd.append(s)
        return cmd

    def run(self):
        if self.busy:
            return
        try:
            cmd = self.args()
        except ValueError as e:
            messagebox.showerror('参数', str(e))
            return
        self.busy = True
        self.status.set('正在读取、写回或校验…')
        self.go.state(['disabled'])
        self.log.delete('1.0', 'end')

        def worker():
            try:
                r = subprocess.run(
                    cmd,
                    cwd=ROOT,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    env={**os.environ, 'PYTHONIOENCODING': 'utf-8'},
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                )
                self.q.put((r.returncode, r.stdout.decode('utf-8', 'replace')))
            except OSError as e:
                self.q.put((1, str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def poll(self):
        try:
            code, text = self.q.get_nowait()
            self.log.insert('end', text)
            self.status.set('完成' if not code else '未完成：请查看原因')
            self.go.state(['!disabled'])
            self.busy = False
        except queue.Empty:
            pass
        self.root.after(200, self.poll)


if __name__ == '__main__':
    root = tk.Tk()
    if '--self-test' in sys.argv:
        root.withdraw()
    app = App(root)
    if '--self-test' in sys.argv:
        for label in OPS:
            app.choice.set(label)
            app.form()
            assert app.args()[3] == OPS[label][0]
        print('OK', len(OPS), 'GUI command forms')
        root.destroy()
    else:
        root.mainloop()
