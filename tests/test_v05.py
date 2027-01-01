import csv
import json
import math
import socket
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

from bridge import Bridge, Storage
from mapping import FAST, Mapper, Settings
from profiles import Profiles, calibrate_step
from protocol import CHANNELS, EXPRESSIONS, PLUGIN_NAME, decode_packet
from tests.test_bridge import MockVTS, packet, until
from vts import APIError, register


def frame(**values):
    return decode_packet(packet(values))


class OutputTests(unittest.TestCase):
    def test_independent_wire_order(self):
        path = Path(__file__).resolve().parents[1] / "docs" / "arkit-v6.csv"
        with path.open(encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 61)
        import struct

        for row in rows:
            data = bytearray(packet())
            struct.pack_into("!f", data, len(data) - 244 + int(row["index"]) * 4, 0.75)
            sample = decode_packet(data)
            self.assertEqual(sample.values[row["channel"]], 0.75)
            result = Mapper().map(sample, Settings(mode="extended", channels=CHANNELS), 0)
            self.assertEqual(sum(k.startswith("LLF") for k in result), 52)
            if row["proposedCustomId"]:
                self.assertEqual(result[row["proposedCustomId"]], 0.75)

    def test_raw_and_filtered(self):
        for fps in (30, 60, 120):
            s = Settings(mode="extended", channels=CHANNELS + EXPRESSIONS, smoothing=FAST, tongue_gain=2)
            m = Mapper()
            m.map(frame(), s, 0)
            for i in range(1, fps // 10 + 1):
                out = m.map(frame(TongueOut=0.5, MouthFunnel=0.8, JawOpen=1), s, i / fps)
            self.assertAlmostEqual(out["LLFTongueOut"], 0.5)
            self.assertAlmostEqual(out["TongueOut"], 1 - math.exp(-4))
            self.assertGreater(out["LLFExprVowelO"], 0.7)
            self.assertLessEqual(sum(v for k, v in out.items() if "Vowel" in k), 1)
        self.assertEqual(len(Mapper().map(frame(), Settings(), 0)), 19)

    def test_speed_and_reset(self):
        m = Mapper()
        s = Settings(filter="euro", beta=1)
        m.map(frame(), s, 0)
        self.assertGreater(m.map(frame(HeadYaw=0.4), s, 0.016)["FaceAngleX"], 15)
        m.reset()
        self.assertEqual(m.map(frame(), s, 1)["FaceAngleX"], 0)

    def test_calibration(self):
        s = calibrate_step(Settings(), "自然表情", [frame(TongueOut=0.1)] * 40 + [frame(TongueOut=0.9)])
        for samples in ([frame()] * 29, [frame(TongueOut=0.12)] * 40):
            with self.assertRaises(ValueError):
                calibrate_step(s, "吐舌", samples)
        calibrated = calibrate_step(s, "吐舌", [frame(TongueOut=0.6)] * 40)
        self.assertAlmostEqual(Mapper().map(frame(TongueOut=0.35), calibrated, 1)["TongueOut"], 0.5)
        self.assertFalse(s.peak)

    def test_partial_conflict(self):
        class Client:
            def __init__(self):
                self.custom = [{"name": "LLFJawOpen", "addedBy": "other"}]
                self.calls = []

            def request(self, method, data=None):
                if method == "InputParameterListRequest":
                    return {
                        "defaultParameters": [{"name": "TongueOut", "min": 0, "max": 1}],
                        "customParameters": self.custom,
                    }
                k = data["parameterName"]
                self.calls.append(k)
                if k == "LLFMouthPucker":
                    raise APIError(355, "quota")
                self.custom.append(dict(data, name=k, addedBy=PLUGIN_NAME))

        c = Client()
        register(c, Settings(), self.fail)
        self.assertEqual(c.calls, [])
        s = Settings(mode="extended", channels=["JawOpen", "TongueOut", "MouthPucker"])
        for _ in range(2):
            available, _ = register(c, s, lambda _: None)
            self.assertEqual(set(available), {"TongueOut", "LLFTongueOut"})
        self.assertEqual(c.calls.count("LLFTongueOut"), 1)
        self.assertNotIn("LLFJawOpen", c.calls)


class LocalTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.storage = Storage(Path(d.name))

    def test_profile_roundtrip_and_protection(self):
        p = Profiles(self.storage, Settings(blink_zero=(0.1, 0.2)))
        p.model = "a" * 32
        p.capture(replace(p.settings(), tongue_gain=2))
        p.save()
        p = Profiles(self.storage, Settings())
        p.model = "b" * 32
        self.assertEqual(p.settings().tongue_gain, 1)
        p.model = "a" * 32
        self.assertEqual(p.settings().tongue_gain, 2)
        self.assertEqual(tuple(p.settings().blink_zero), (0.1, 0.2))
        export = p.path.with_name("export.json")
        p.save(export, False)
        self.assertNotIn("blink_zero", export.read_text(encoding="utf8"))
        p.path.write_text('{"schemaVersion":9}')
        bad = Profiles(self.storage, Settings())
        with self.assertRaises(ValueError):
            bad.save()
        self.assertEqual(json.loads(p.path.read_text())["schemaVersion"], 9)

    def test_preview_during_auth(self):
        with MockVTS(pending=True) as mock, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.bind(("127.0.0.1", 0))
            port = udp.getsockname()[1]
            udp.close()
            e = Bridge(Settings(udp_port=port, vts_port=mock.port), self.storage)
            e.start()
            try:
                until(lambda: mock.count("AuthenticationTokenRequest"))
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                    for data in (b"bad", packet({"TongueOut": 1})):
                        sender.sendto(data, ("127.0.0.1", port))
                until(lambda: e.snapshot().values.get("TongueOut") == 1)
                self.assertEqual(e.stats.total["version"], 1)
                self.assertEqual(e.snapshot().sent, 0)
            finally:
                e.stop()
                until(lambda: not e.running)

    def test_filter_profile_and_bad_input(self):
        p = Profiles(self.storage, Settings())
        p.save()
        for patch in (
            {"smoothing": {"tongue": float("nan")}},
            {"channels": ["JawOpen", "JawOpen"]},
            {"notes": {"a": "tongue", "b": "tongue"}},
            {"filter": "unknown"},
        ):
            data = p.data | {"defaultProfile": patch}
            p.path.write_text(json.dumps(data), encoding="utf8")
            with self.assertRaises(ValueError):
                Profiles.read(p.path)

    def test_model_switch_cancels_test(self):
        e = Bridge(Settings(), self.storage)
        e.set_model({"modelLoaded": True, "modelID": "a" * 32})
        e.test = (time.monotonic() - 0.4, {"TongueOut": (0, 1)}, True)
        self.assertEqual(e.outgoing()[0]["TongueOut"], 1)
        e.set_model({"modelLoaded": True, "modelID": "b" * 32})
        self.assertFalse(e.outgoing()[0])
        self.assertIsNone(e.test)
