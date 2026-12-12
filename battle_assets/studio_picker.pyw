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
            title = {'model': '选择作品目录或角色源工程', 'np': '选择宝具工程',
                     'parent': '选择新作品的保存位置'}[kind]
            value = filedialog.askdirectory(parent=root, title=title)
        return {'path': value or '', 'cancelled': not bool(value)}
    finally:
        root.destroy()


if __name__ == '__main__':
    print(json.dumps(pick(sys.argv[1]), ensure_ascii=False), flush=True)
