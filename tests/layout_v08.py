import tkinter as tk
from pathlib import Path
from tempfile import TemporaryDirectory
from tkinter import ttk

from app import App, Storage


def main():
    for factor in (1.333333, 2):
        with TemporaryDirectory() as tmp:
            root = tk.Tk()
            root.tk.call("tk", "scaling", factor)
            a = App(root, Storage(Path(tmp)))
            a.open_studio()
            w = a.studio.win
            nb = next(x for x in w.winfo_children() if isinstance(x, ttk.Notebook))
            for i in range(6):
                nb.select(i)
                w.geometry("980x625+0+0")
                root.update()
                s = nb.nametowidget(nb.select())
                c = next(x for x in s.winfo_children() if isinstance(x, tk.Canvas))
                page = c.winfo_children()[0]
                print(
                    factor,
                    i,
                    page.winfo_reqwidth(),
                    page.winfo_width(),
                    page.winfo_reqheight(),
                    c.cget("scrollregion"),
                )
            a.close()
            root.mainloop()


if __name__ == "__main__":
    main()
