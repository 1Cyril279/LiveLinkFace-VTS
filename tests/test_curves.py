import math
import random
import statistics
import unittest

from curves import PRESETS, STABLE, Anchor, curve
from mapping import Mapper, Settings
from tests.test_bridge import frame


def benchmark(hz, kind, stable):
    s = Settings(filter=kind, stability={"enabled": stable})
    m = Mapper()
    rng = random.Random(55)

    def run(i, x):
        return m.map(frame({"HeadYaw": math.radians(x)}), s, i / hz)["FaceAngleX"]

    noise = [run(i, rng.gauss(0, 0.15)) for i in range(hz * 10)]
    for i in range(hz):
        run(i + hz * 10, 0)
    step = [run(i + hz * 11, 20) for i in range(hz * 2)]
    return (
        statistics.pstdev(noise[hz:]),
        next(i + 1 for i, x in enumerate(step) if x >= 18) * 1000 / hz,
        max(0, max(step) - 20),
    )


class Curves(unittest.TestCase):
    def test_benchmark(self):
        for hz in (30, 60, 120):
            for kind, st in [("ema", False), ("euro", False), ("euro", True)]:
                noise, t90, over = benchmark(hz, kind, st)
                self.assertLess(noise, 0.15)
                self.assertLess(t90, 310)
                self.assertLess(over, 1)

    def test_enhanced(self):
        for sign in (-1, 1):
            for x, y in zip([0, 1, 3, 7.5, 10, 20, 40], [0, 0.2, 2, 10.5, 15, 30, 30]):
                self.assertAlmostEqual(
                    curve(sign * x, dict(gain=1, deadzoneDeg=0, points=PRESETS["直播增强"])), sign * y
                )
        for p in [[[0, 0], [0, 2], [30, 30]], [[0, 0], [2, 5], [30, 4]], [[0, 0], [30, math.nan]]]:
            with self.assertRaises(ValueError):
                Settings(axes={"X": {"points": p}}).validate()

    def test_anchor(self):
        for hz in (30, 60, 120):
            a = Anchor()
            for i in range(hz):
                a.push(i / hz, 15 + 0.05 * (i % 2), STABLE)
            self.assertAlmostEqual(a.lock, 15, delta=0.06)
            self.assertEqual(a.push(1, 18, STABLE), 18)

    def test_eyes(self):
        s = Settings(swap_eyes=True, blink_zero=(0.2, 0), eyes={"right": {"blinkGain": 0.5}})
        m = Mapper()
        r = m.map(frame({"EyeBlinkLeft": 0.6}), s, 0)
        self.assertAlmostEqual(r["EyeOpenRight"], 0.75)
        self.assertAlmostEqual(m.features["openEyeLeft"], 0.5)

    def test_gaze(self):
        m = Mapper()
        s = Settings(eyes={"holdClosedMs": 100}, smoothing_ms=0)
        for i, expected in enumerate([0.6, 0.6, 0]):
            r = m.map(frame({"EyeLookOutLeft": 0.6 if not i else 0, "EyeBlinkLeft": int(i > 0)}), s, i * 0.11)
            self.assertAlmostEqual(r["EyeLeftX"], expected)

    def test_mouth(self):
        m = Mapper()
        s = Settings(
            mode="extended",
            channels=["JawOpen", "ExprVowelU"],
            mouthEnhanced=True,
            mouthGate={"enabled": True},
            mouth_gain=1,
            smoothing_ms=0,
        )
        for i, (x, y) in enumerate(zip([0.03, 0.06, 0.08, 0.06, 0.04], [0, 0, 0.08, 0.06, 0])):
            r = m.map(frame({"JawOpen": x, "CheekPuff": 0.8, "MouthPucker": 1}), s, i * 0.1)
            self.assertEqual(r["MouthOpen"], y)
            self.assertEqual(r["CheekPuff"], 0.8)
            self.assertEqual(r["LLFJawOpen"], x)
            if not y:
                self.assertEqual(r["LLFExprVowelU"], 0)

    def test_recovery(self):
        for mode, x in [("idle", 0), ("hold", 10)]:
            s = Settings(tracking_lost=mode, recoveryMs=150, smoothing_ms=0)
            m = Mapper()
            m.map(frame({"HeadYaw": math.radians(10)}), s, 0)
            for i in range(3):
                r = m.map(frame({"HeadYaw": math.radians(20), "JawOpen": 1}), s, 1.2 + i * 0.075)
                self.assertAlmostEqual(r["FaceAngleX"], x + (20 - x) * i / 2)
                self.assertEqual(r["MouthOpen"], 1)
