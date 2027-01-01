import unittest

from body import Body
from curves import BODY, merge
from mapping import Settings
from protocol import CHANNELS, EXPRESSIONS
from vts import parameters


class BodyTests(unittest.TestCase):
    def test_inertia(self):
        cfg = merge(BODY, dict(axes={k: dict(enabled=True) for k in "XYZ"}, breath=dict(enabled=True)))
        s = Settings(mode="extended", channels=CHANNELS + EXPRESSIONS, body=cfg)
        self.assertEqual(sum(p["enabled"] for p in parameters(s)), 66)
        r = dict(FaceAngleX=20, FaceAngleY=-12, FaceAngleZ=30)
        b = Body()
        b.update(r, cfg, 0.12)
        self.assertAlmostEqual(r["LLFBodyX"], 5.06, delta=0.01)
        b.update(r, dict(cfg, followMs=0), 0)
        self.assertEqual([r["LLFBody" + k] for k in "XYZ"], [8, -3, 10])
        b.update(r, cfg, 0.25, True)
        self.assertAlmostEqual(r["LLFBodyX"], 2.94, delta=0.01)

    def test_breath(self):
        b = Body()
        r = {}
        for dt, x in [(0, 0), (2.5, 0.5), (2.5, 0)]:
            b.update(r, merge(BODY, dict(breath=dict(enabled=True))), dt)
            self.assertAlmostEqual(r["LLFBreath"], x)
