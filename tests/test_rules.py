import unittest

from rules import TEMPLATES, Blink, Engine, template, validate


class RuleTests(unittest.TestCase):
    def test_templates(self):
        for name in TEMPLATES:
            r = template(name)
            validate([r])
            if not r["conditions"]:
                continue
            en = {c["feature"]: c["enter"] for c in r["conditions"]}
            ex = {c["feature"]: c["exit"] for c in r["conditions"]}
            e = Engine()
            for i in range(100):
                self.assertFalse(e.update([r], {}, i / 100))
            for t in (1, 1.1):
                e.update([r], ex, t)
            self.assertEqual(sum(len(e.update([r], en, 1.2 + i / 100)) for i in range(200)), 1, name)
            for t in (3.2, 3.3):
                e.update([r], ex, t)
            self.assertFalse(e.active)

    def test_timing_priority(self):
        for duration, count in ((149, 0), (150, 1), (2000, 1)):
            r = template("tongue")
            items = [r, dict(r, ruleID="abc")]
            e = Engine()
            for t in (0, 0.1):
                e.update(items, dict(TongueOut=0, mouth=0), t)
            hits = []
            for i in range(duration + 1):
                t = 0.11 + i / 1000
                f = dict(TongueOut=0.8, mouth=0.36)
                hits.extend(e.update(items, f, t))
                self.assertFalse(e.update(items, f, t))
            self.assertEqual([x["ruleID"] for x in hits], ["abc"] * count)

    def test_blink(self):
        for interval, ok in ((119, False), (120, True), (550, True), (551, False)):
            b = Blink()
            hits = []
            for t in (0, interval, interval + 200):
                for i, x in ((0, 0), (50, 1)):
                    if b.sample(t + i, dict(openEyeLeft=x, openEyeRight=x)):
                        hits.append(t + i)
            self.assertEqual(50 + interval in hits, ok)
            self.assertLessEqual(len(hits), 1)

    def test_gap(self):
        e = Engine()
        for i in range(50):
            self.assertFalse(e.update([template("tongue")], dict(TongueOut=int(i > 2), mouth=0.5), i * 0.16))
