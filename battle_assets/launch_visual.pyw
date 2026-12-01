"""Open the 205420 sample with one click if it is in the samples folder; otherwise, or with
--choose, select exported projects."""

import sys, tkinter as tk
from tkinter import filedialog, messagebox
from pathlib import Path

if __name__ == '__main__':
    root = tk.Tk()
    root.withdraw()
    try:
        # Imported here so the error box below also shows a wrong Python version or missing
        # project files: pythonw has no console to print them to.
        from visual_studio import EX, ROOT, serve

        m, n = EX / 'model-205420', EX / 'np-205420'
        if '--choose' in sys.argv or not m.is_dir():
            start = EX if EX.is_dir() else ROOT
            value = filedialog.askdirectory(
                title='选择角色工程（含 mapping.json 和 editable 文件夹）', initialdir=start
            )
            if not value:
                sys.exit(0)
            m = Path(value)
            n = None
            if messagebox.askyesno(
                '宝具工程', '同时加载对应的宝具和镜头工程？\n只编辑角色模型时请选择“否”。'
            ):
                value = filedialog.askdirectory(
                    title='选择宝具工程（含 edit.json 和 source 文件夹）', initialdir=start
                )
                if not value:
                    sys.exit(0)
                n = Path(value)
        root.destroy()
        serve(m, n, ROOT / '改模输出/可视化编辑', True)
    except Exception as ex:
        messagebox.showerror('无法打开可视化编辑器', str(ex))
