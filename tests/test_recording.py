import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from recording import Clip, Recorder
from tests.test_bridge import frame

EXAMPLE = Path(__file__).resolve().parents[1] / "docs/examples/head-motion.llf.jsonl"


class Files(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.path = self.root / "x.llf.jsonl"

    def test_bad_files(self):
        lines = EXAMPLE.read_text().splitlines()
        for i, row in [
            (0, "{}"),
            (0, lines[0].replace('{"', '{"type":"header","')),
            (1, " " * 16385),
            (1, "[]"),
            (1, lines[1].replace("[0", "[NaN")),
            (1, lines[1].replace("[0", "[1e100")),
            (1, lines[1].replace("[0,", "[")),
            (2, lines[1]),
            (2, lines[2].replace('"segment":0', '"segment":2')),
            (-1, lines[-1].replace('"frames":61', '"frames":62')),
        ]:
            data = lines.copy()
            data[i] = row
            self.path.write_text("\n".join(data))
            with self.assertRaisesRegex(ValueError, "行"):
                Clip(self.path)

    def test_change(self):
        self.path.write_bytes(EXAMPLE.read_bytes())
        c = Clip(self.path)
        self.path.write_text("invalid")
        with self.assertRaises(ValueError):
            next(c.rows())

    def test_recover(self):
        self.path.write_bytes(EXAMPLE.read_bytes()[:-8])
        old = self.path.read_bytes()
        c = Clip(self.path, True)
        out = c.recover(self.root)
        self.assertTrue(Clip(out).info["recovered"])
        self.assertEqual(old, self.path.read_bytes())

    def test_pause_and_gap(self):
        r = Recorder(self.root, "portrait")
        v = frame().values
        r.push(0, v)
        r.pause(10000000)
        r.push(1000000000, v)
        r.pause(3010000000)
        r.push(3020000000, v)
        r.push(5020000000, v)
        r.stop.set()
        r.thread.join(3)
        self.assertFalse(r.error)
        self.assertEqual(
            [(x["t"], x["segment"]) for x in Clip(r.path).rows()], [(0, 0), (20000, 1), (2020000, 2)]
        )

    def test_full(self):
        with patch("threading.Thread.start"):
            r = Recorder(self.root, "portrait")
        v = frame().values
        for i in range(512):
            r.push(i, v)
        r.pause(600)
        r.pause(700)
        r.push(800, v)
        self.assertEqual(r.dropped, 1)
        self.assertEqual(r.segment, 0)
        r.q.get()
        r.push(900, v)
        self.assertEqual(r.segment, 1)

    def test_permission(self):
        self.path.write_text("file")
        r = Recorder(self.path, "portrait")
        r.thread.join(2)
        self.assertTrue(r.error)

    def test_segment_index(self):
        r = Recorder(self.root, "portrait")
        for i in (0, 1, 4, 5, 6):
            r.push(i * 1000000000, frame().values)
        r.stop.set()
        r.thread.join(3)
        c = Clip(r.path)
        self.assertEqual([v["seq"] for v in c.rows(5100000)], [2, 3, 4])
