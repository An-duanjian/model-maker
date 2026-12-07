'''Open the empty workbench; choose or import a model inside the browser.'''

import tkinter as tk
from tkinter import messagebox


def main():
    from visual_studio import ROOT, serve

    serve(None, None, ROOT / '改模输出/可视化编辑', open_browser=True, empty=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as ex:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror('无法打开战斗资源工作台', str(ex), parent=root)
        root.destroy()
