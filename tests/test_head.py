import math
import unittest
from unittest.mock import patch

from bridge import Bridge, Settings
from diagnostics import Head
from panels import ACTIONS
from tests.test_bridge import frame


class HeadTest(unittest.TestCase):
    def test_two_streams(self):
        for count in (1443, 1203):
            h = Head()
            n = sum(h.push(frame({"JawOpen": 0.3 * (i % 2)}), i / 60) for i in range(count))
            self.assertEqual(n, 1)
            self.assertTrue(h.alert)
            for i in range(3):
                h.push(frame({"HeadYaw": math.radians(0.3 + i / 10)}), (i + count) / 60)
            self.assertFalse(h.alert)

    def test_no_false_alarm(self):
        for value in (lambda i: {}, lambda i: {"HeadRoll": 0.01, "JawOpen": i % 2}):
            h = Head()
            self.assertFalse(any(h.push(frame(value(i)), i / 60) for i in range(1300)))

    def test_six_pulses(self):
        b = Bridge(Settings(), None)
        b.state.values = {"EyeOpenLeft": 0.3}
        b.stamp = 5
        n = 0
        for title, targets in ACTIONS.items():
            if not title.startswith("头部"):
                continue
            b.state.values = {"EyeOpenLeft": 0.3}
            b.stamp = 5
            n += 1
            b.test = 5, targets, True
            k = next(iter(targets))
            for t, x in ((0.1, 0.5), (0.5, 1), (0.9, 0.5)):
                with patch("bridge.time.monotonic", return_value=5 + t):
                    v = b.outgoing()[0]
                    self.assertAlmostEqual(v[k], targets[k][1] * x)
                    self.assertEqual(v["EyeOpenLeft"], 0.3)
            b.invalidate()
            self.assertIsNone(b.test)
        self.assertEqual(n, 6)
