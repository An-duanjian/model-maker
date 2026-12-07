'''Native picker, isolated from HTTP worker threads.'''

import json
import sys
import tkinter as tk
from tkinter import filedialog


def pick(kind):
    root = tk.Tk()
    root.withdraw()
    root.attributes('-topmost', True)
    try:
        if kind == 'bundle':
            value = filedialog.askopenfilename(
                parent=root, title='选择原始角色 Unity 模型包', filetypes=[('所有文件', '*')]
            )
        else:
            title = (
                '选择角色工程（含 mapping.json 和 editable 文件夹）'
                if kind == 'model'
                else '选择宝具工程（含 edit.json 和 source 文件夹）'
            )
            value = filedialog.askdirectory(parent=root, title=title)
        return {'path': value or '', 'cancelled': not bool(value)}
    finally:
        root.destroy()


if __name__ == '__main__':
    print(json.dumps(pick(sys.argv[1]), ensure_ascii=False), flush=True)
