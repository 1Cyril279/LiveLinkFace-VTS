import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path

from app import App
from bridge import Storage
from tests.test_recording import EXAMPLE


class Window(unittest.TestCase):
    def test_workshop(self):
        with tempfile.TemporaryDirectory() as d:
            root = tk.Tk()
            errors = []
            root.report_callback_exception = lambda *a: errors.append(str(a[1]))
            app = App(root, Storage(Path(d)))
            try:
                root.update()
                app.open_studio()
                w = app.studio
                root.update()
                w.preset("直播增强")
                w.save_axis()
                self.assertEqual(app.settings.axes["X"]["points"][1], [1, 0.2])
                self.assertEqual(app.settings.axes["Y"]["points"][1], [30, 30])
                w.undo()
                w.save_fields()
                w.save_rule()
                self.assertEqual(len(app.settings.rules), 1)
                w.open_file(EXAMPLE)
                for _ in range(100):
                    root.update()
                    time.sleep(0.01)
                    if app.engine.player and not app.engine.player.busy:
                        break
                w.snapshot()
                w.recompute()
                for _ in range(20):
                    root.update()
                    time.sleep(0.01)
                self.assertTrue(w.player().current)
                w.close_file()
                self.assertFalse(errors, errors)
            finally:
                if app.engine.player:
                    app.engine.player.closed = True
                app.close()
                root.mainloop()
