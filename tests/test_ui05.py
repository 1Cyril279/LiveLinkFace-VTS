"""Integration probe for a desktop session with an isolated settings directory."""

import json
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path

from app import App
from bridge import Storage
from protocol import CHANNELS, EXPRESSIONS, PLUGIN_NAME
from tests.test_bridge import MockVTS


class Studio(MockVTS):
    model = "a" * 32

    def __init__(self):
        super().__init__()
        self.custom = []
        self.event = False
        self.inject_error = None

    def exchange(self, ws):
        for message in ws:
            r = json.loads(message)
            kind = r["messageType"]
            data = r["data"]
            out = {}
            if kind == "AuthenticationTokenRequest":
                out["authenticationToken"] = "synthetic"
            elif kind == "AuthenticationRequest":
                out["authenticated"] = True
            elif kind == "CurrentModelRequest":
                out = {"modelLoaded": True, "modelID": self.model, "modelName": self.model[0]}
            elif kind == "InputParameterListRequest":
                out = {
                    "defaultParameters": [{"name": "TongueOut", "min": 0, "max": 1}],
                    "customParameters": self.custom,
                }
            elif kind == "ParameterCreationRequest":
                self.custom.append(dict(data, name=data["parameterName"], addedBy=PLUGIN_NAME))
            elif kind == "Live2DParameterListRequest":
                out = {
                    "modelID": self.model,
                    "parameters": [
                        {"name": "ParamTongue", "min": 0, "max": 1, "value": 0.5, "defaultValue": 0}
                    ],
                }
            elif kind == "InjectParameterDataRequest":
                self.injections.append(data)
                if self.inject_error:
                    code, self.inject_error = self.inject_error, None
                    ws.send(
                        json.dumps(
                            {
                                "requestID": r["requestID"],
                                "messageType": "APIError",
                                "data": {"errorID": code},
                            }
                        )
                    )
                    continue
            if self.event:
                self.event = False
                ws.send(
                    json.dumps(
                        {
                            "messageType": "ModelLoadedEvent",
                            "data": {"modelLoaded": True, "modelID": self.model},
                        }
                    )
                )
            ws.send(
                json.dumps(
                    {
                        "requestID": r["requestID"],
                        "messageType": kind.replace("Request", "Response"),
                        "data": out,
                    }
                )
            )


class InterfaceTests(unittest.TestCase):
    def test_model_roundtrip(self):
        root = tk.Tk()
        root.withdraw()
        errors = []
        root.report_callback_exception = lambda *args: errors.append(args)

        def pump(check):
            end = time.monotonic() + 5
            while not check():
                root.update()
                if errors:
                    raise errors[0][1]
                if time.monotonic() > end:
                    self.fail(str(list(app.engine.logs)[-5:]))
                time.sleep(0.01)

        with tempfile.TemporaryDirectory() as d, Studio() as vts:
            app = App(root, Storage(Path(d)))
            try:
                app.vts_var.set(str(vts.port))
                app.demo_var.set(True)
                app.start()
                pump(lambda: app.engine.state.connected and app.profiles.model == vts.model)
                app.apply_patch_settings(mode="extended", channels=CHANNELS + EXPRESSIONS)
                pump(lambda: len(app.engine.ranges) == 63)
                app.inspect_outputs()
                pump(lambda: app.engine.outputs)
                app.run_action(True)
                pump(
                    lambda: any(
                        any(
                            x["id"] == "LLFEyeBlinkLeft" and x["value"] > 0.95
                            for x in item["parameterValues"]
                        )
                        for item in vts.injections
                    )
                )
                for name in "ba":
                    vts.model = name * 32
                    vts.event = True
                    pump(lambda: app.profiles.model == vts.model and not app.engine.model_pending)
                    self.assertEqual(app.settings.mode, "extended" if name == "a" else "compat")
                    self.assertIsNone(app.engine.test)
                pump(lambda: len(app.engine.ranges) == 63)
                self.assertEqual(len(vts.custom), 62)
                vts.inject_error = 453
                pump(lambda: vts.inject_error is None)
                before = app.engine.state.sent
                pump(lambda: app.engine.state.sent > before)
                vts.inject_error = 454
                pump(lambda: "454" in app.engine.state.vts)
                app.refresh_inputs()
                pump(lambda: "正在驱动" in app.engine.state.vts or "模拟数据" in app.engine.state.vts)
                app.change_person("第二位")
                app.set_groups({"tongue": 12})
                app.apply_filter()
                self.assertEqual(app.settings.smoothing["tongue"], 12)
                self.assertFalse(errors)
            finally:
                app.engine.stop()
                pump(lambda: not app.engine.running)
                root.destroy()
