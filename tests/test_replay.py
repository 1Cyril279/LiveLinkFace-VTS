import csv
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path

from mapping import Settings
from recording import Clip
from replay import Clock, Player, compare, export, metrics
from rules import template
from tests.test_bridge import until
from tests.test_recording import EXAMPLE


class Playback(unittest.TestCase):
    def setUp(self):
        self.c = Clip(EXAMPLE)
        self.s = Settings(smoothing_ms=0, rules=[template("tongue")])
        self.pair = (self.s, self.s)

    def test_example(self):
        rows = list(compare(self.c, self.pair))
        self.assertEqual(len(rows), 61)
        self.assertEqual([r[0]["seq"] for r in rows if r[2][0]], [27])
        self.assertEqual(sum(r[0]["v"][51] > 0.7 for r in rows), 15)
        for key, target in (("X", 15), ("Y", 9.945), ("Z", 0)):
            self.assertAlmostEqual(max(r[1][0]["FaceAngle" + key] for r in rows), target, delta=0.001)
        self.assertTrue(all(a == b for row, (a, b), hits in rows))

    def test_speed(self):
        for speed in (0.25, 0.5, 1, 1.5, 2):
            c = Clock()
            c.rate(speed, 0)
            self.assertEqual(c.media(round(1e9 / speed)), 1000000)
            c.rate(1, round(1e9 / speed))
            self.assertEqual(c.media(round(1e9 / speed) + 100000000), 1100000)

    def test_seek_step(self):
        p = Player(self.c, self.pair)
        try:
            until(lambda: not p.busy)
            p.seek(450000)
            until(lambda: not p.busy)
            self.assertEqual(p.current, list(compare(self.c, self.pair))[27])
            self.assertFalse(p.output())
            p.seek(p.t, True)
            until(lambda: not p.busy)
            self.assertEqual(p.current[0]["seq"], 28)
            p.play()
            until(lambda: not p.playing)
            self.assertFalse(p.error)
        finally:
            p.closed = True
            p.worker.join(2)

    def test_csv(self):
        with tempfile.TemporaryDirectory() as d:
            for name, n, settings in (("raw", 64, None), ("same", 6, self.pair)):
                path = Path(d) / (name + ".csv")
                export(self.c, path, settings, ["FaceAngleX"])
                with path.open() as f:
                    rows = list(csv.reader(f))
                self.assertEqual(len(rows), 62)
                self.assertTrue(all(len(row) == n for row in rows))
                if settings:
                    self.assertTrue(all(float(x[-1]) == 0 for x in rows[1:]))
            stop = threading.Event()
            stop.set()
            with self.assertRaises(InterruptedError):
                export(self.c, Path(d) / "cancel.csv", cancel=stop)
            self.assertEqual(len(list(Path(d).iterdir())), 2)

    def test_single_axis(self):
        for row, (a, b), hits in compare(self.c, [self.s, replace(self.s, axes={"X": {"gain": 0.5}})]):
            self.assertAlmostEqual(a.pop("FaceAngleX") / 2, b.pop("FaceAngleX"))
            self.assertEqual(a, b)
        values = metrics(self.c, self.pair, "FaceAngleX", 0, 999999)
        self.assertEqual(values[0], values[1])
