import json
import tempfile
import unittest
from pathlib import Path

from bridge import Settings, Storage
from profiles import Profiles
from tests.test_recording import EXAMPLE


class ProfileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.storage = Storage(Path(tmp.name))
        self.p = Profiles(self.storage, Settings())

    def test_example_export(self):
        p = self.p
        p.data = Profiles.read(EXAMPLE.with_name("profile-v2.json"))
        p.model = next(iter(p.data["models"]))
        self.assertEqual(p.settings().body["axes"]["X"]["ratio"], 0.4)
        out = p.path.with_name("public.json")
        p.save(out, False)
        self.assertNotIn("hotkeyID", out.read_text(encoding="utf8"))
        self.assertIn("hotkeyID", p.settings().rules[0]["action"])

    def test_migrate(self):
        p = self.p
        d = p.data
        d.update(
            schemaVersion=1,
            defaultProfile=dict(head_gain=1.7, blink_gain=1.3),
            models={"A" * 32: dict(eye_open_gain=0.8)},
        )
        old = p.path.with_name("profiles.v1.json")
        old.write_text(json.dumps(d))
        before = old.read_bytes()
        for _ in range(2):
            p = Profiles(self.storage, Settings())
            p.model = "a" * 32
            s = p.settings()
            self.assertEqual(s.axes["Z"]["gain"], 1.7)
            self.assertEqual(s.eyes["left"]["openGain"], 0.8)
            p.capture(s)
            p.save()
            self.assertNotIn("head_gain", p.path.read_text(encoding="utf8"))
            self.assertEqual(old.read_bytes(), before)

    def test_protection(self):
        for patch in (
            {"axes": {"X": {"gain": True}}},
            {"unknown": 0},
            {"rules": [{}]},
            {"body": {"axes": {"Z": {"ratio": 5}}}},
        ):
            p = self.p
            p.data["defaultProfile"] = patch
            p.path.write_text(json.dumps(p.data))
            self.assertTrue(Profiles(self.storage, Settings()).blocked)
