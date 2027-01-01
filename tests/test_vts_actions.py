import json
import socket
import tempfile
import time
import unittest
from pathlib import Path

from bridge import Bridge, Settings, Storage
from rules import template
from tests.test_bridge import MockVTS, packet, until
from vts import APIError

MID = "1" * 32
KEY = "2" * 32
ITEM = dict(hotkeyID=KEY, type="ToggleExpression", name="test", file="test.exp3.json")
HOT = dict(kind="hotkey", hotkeyID=KEY, type="ToggleExpression")
EXP = dict(kind="expression", hotkeyID=KEY, expressionFile=ITEM["file"], fadeTime=0.2)


class Client:
    changed = False
    active = False
    error = None

    def __init__(self):
        self.calls = []

    def request(self, kind, data=None, timeout=None):
        self.calls.append((kind, data))
        if kind == "CurrentModelRequest":
            return dict(modelID=MID, modelLoaded=True)
        if kind == "HotkeysInCurrentModelRequest":
            return dict(modelID=MID, modelLoaded=True, availableHotkeys=[dict(ITEM, hotkeyID="3" * 32), ITEM])
        if self.error:
            raise self.error
        if kind == "HotkeyTriggerRequest":
            return dict(hotkeyID=KEY)
        if kind == "ExpressionStateRequest":
            return dict(modelID=MID, expressions=[dict(file=ITEM["file"], active=self.active)])
        if kind == "ExpressionActivationRequest":
            self.active = data["active"]
        return {}


class Wire(MockVTS):
    def __init__(self):
        super().__init__()
        self.client = Client()

    def exchange(self, ws):
        for raw in ws:
            r = json.loads(raw)
            k = r["messageType"]
            d = self.client.request(k, r["data"])
            if k == "AuthenticationTokenRequest":
                d = dict(authenticationToken="test")
            elif k == "AuthenticationRequest":
                d = dict(authenticated=True)
            elif k == "InputParameterListRequest":
                d = dict(defaultParameters=[dict(name="FaceAngleX", min=-30, max=30)])
            ws.send(json.dumps(dict(requestID=r["requestID"], messageType=k[:-7] + "Response", data=d)))


class ActionsTest(unittest.TestCase):
    def setup_edge(self, action=HOT):
        e = Bridge(Settings(), None)
        e.set_model(dict(modelID=MID, modelLoaded=True))
        c = Client()
        a = e.actions
        a.pump(e, c)
        a.enabled = True
        items = [dict(template("tongue"), action=action)]
        e.stamp = time.monotonic()
        for i in range(31):
            a.sample(
                items, dict(mouth=0.5, TongueOut=int(i >= 12)), e.stamp + (i - 30) / 100, e.generation, True
            )
        self.assertTrue(a.pending)
        return e, a, c

    def test_errors(self):
        for code in [*range(200, 209), 600, 601, 650, 651, 652]:
            e, a, c = self.setup_edge(HOT if code < 600 else EXP)
            c.error = APIError(code, "test")
            a.pump(e, c)
            self.assertFalse(a.pending)
            self.assertEqual(a.enabled, code in (200, 203))
            self.assertEqual(len([1 for k, d in c.calls if k == "HotkeyTriggerRequest"]), int(code < 600))

    def test_model_change(self):
        e, a, c = self.setup_edge()
        e.set_model(dict(modelID="3" * 32, modelLoaded=True))
        e.set_model(dict(modelID=MID, modelLoaded=True))
        a.pump(e, c)
        self.assertFalse(a.enabled)
        self.assertNotIn("HotkeyTriggerRequest", dict(c.calls))

    def test_timeout(self):
        e, a, c = self.setup_edge()
        c.error = TimeoutError()
        with self.assertRaises(TimeoutError):
            a.pump(e, c)
        self.assertFalse(a.enabled)
        self.assertFalse(a.pending)

    def test_expressions(self):
        for manual in (True, False):
            e, a, c = self.setup_edge(EXP)
            c.active = manual
            a.pump(e, c)
            self.assertTrue(c.active)
            a.disable()
            a.pump(e, c)
            self.assertEqual(c.active, manual)
            self.assertEqual(
                [d["active"] for k, d in c.calls if k == "ExpressionActivationRequest"],
                [] if manual else [True, False],
            )

    def test_interlocks(self):
        for name in ("test", "sampling", "player"):
            e, a, c = self.setup_edge()
            setattr(e, name, True)
            a.pump(e, c)
            self.assertNotIn("HotkeyTriggerRequest", dict(c.calls))

    def test_live_and_record(self):
        with (
            Wire() as mock,
            tempfile.TemporaryDirectory() as d,
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock,
        ):
            sock.bind(("127.0.0.1", 0))
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
                u.bind(("127.0.0.1", 0))
                port = u.getsockname()[1]
            e = Bridge(
                Settings(udp_port=port, vts_port=mock.port, rules=[dict(template("tongue"), action=HOT)]),
                Storage(Path(d)),
            )
            e.start()
            try:
                until(lambda: e.state.connected and e.actions.catalog)
                sock.sendto(packet(), ("127.0.0.1", port))
                until(lambda: e.stamp)
                e.actions.enabled = True
                for i in range(45):
                    sock.sendto(packet(dict(JawOpen=0.36, TongueOut=float(i > 14))), ("127.0.0.1", port))
                    time.sleep(0.016)
                    if i == 6:
                        e.record()
                until(lambda: "HotkeyTriggerRequest" in dict(mock.client.calls))
                self.assertEqual(
                    [d for k, d in mock.client.calls if k == "HotkeyTriggerRequest"], [{"hotkeyID": KEY}]
                )
                self.assertGreater(e.state.sent, 5)
            finally:
                e.stop()
                until(lambda: not e.running and not e.recording)
            self.assertTrue(e.recorder.path)

    def test_expired(self):
        e, a, c = self.setup_edge()
        t, g, epoch, act = a.pending[KEY]
        a.pending[KEY] = (t - 1, g, epoch, act)
        a.pump(e, c)
        self.assertFalse(a.pending)
        self.assertNotIn("HotkeyTriggerRequest", dict(c.calls))

    def test_event_during_catalog(self):
        e, a, c = self.setup_edge()
        request = c.request

        def switch(k, *args, **kwargs):
            if k == "HotkeysInCurrentModelRequest":
                c.changed = True
            return request(k, *args, **kwargs)

        c.request = switch
        a.pump(e, c)
        self.assertNotIn("HotkeyTriggerRequest", dict(c.calls))
        self.assertFalse(a.enabled)

    def test_shared_hold(self):
        e, a, c = self.setup_edge(EXP)
        a.pump(e, c)
        self.assertTrue(c.active)
        a.engine.active["second"] = dict(template("tongue"), action=EXP)
        a.engine.active.pop("tongue")
        a.pump(e, c)
        self.assertTrue(c.active)
        a.engine.active.clear()
        a.pump(e, c)
        self.assertFalse(c.active)

    def test_player_session(self):
        from recording import Clip
        from replay import Player
        from tests.test_recording import EXAMPLE

        with Wire() as mock, tempfile.TemporaryDirectory() as d:
            s = Settings(vts_port=mock.port, rules=[dict(template("tongue"), action=HOT)])
            e = Bridge(s, Storage(Path(d)))
            p = e.player = Player(Clip(EXAMPLE), (s, s))
            e.start()
            try:
                until(lambda: e.state.connected and not p.busy)
                self.assertIsNone(e.udp)
                self.assertNotIn("InjectParameterDataRequest", dict(mock.client.calls))
                p.play()
                p.send = True
                until(lambda: e.state.sent > 2)
                until(lambda: p.t > 500000)
                self.assertTrue(p.events)
                self.assertNotIn("HotkeyTriggerRequest", dict(mock.client.calls))
                e.set_model(dict(modelID="c" * 32, modelLoaded=True))
                self.assertFalse(p.send)
                p.pause()
                self.assertFalse(e.outgoing()[0])
            finally:
                e.stop()
                p.closed = True
                p.worker.join(2)
                until(lambda: not e.running)
