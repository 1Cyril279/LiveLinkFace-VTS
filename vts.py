from __future__ import annotations

import json
import threading
import time

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

import body
from mapping import clamp
from protocol import CHANNELS, EXPRESSIONS, PLUGIN_DEVELOPER, PLUGIN_NAME


class APIError(RuntimeError):
    def __init__(self, code: int, message: str):
        self.code = code
        super().__init__(f"VTS 错误 {code}：{message}")


class AuthDenied(RuntimeError):
    pass


class Cancelled(Exception):
    pass


class VTSClient:
    def __init__(self, ws, stop: threading.Event):
        self.ws, self.stop = ws, stop
        self.counter = 0
        self.changed = False
        self.closing_until = None

    def event(self, response):
        if response.get("messageType") == "ModelLoadedEvent" and "modelLoaded" in response.get("data", {}):
            self.changed = True
            return True
        return False

    def drain_events(self):
        # Only this session reads the socket, including while injection is paused.
        for _ in range(16):
            try:
                response = json.loads(self.ws.recv(timeout=0))
            except TimeoutError:
                break
            self.event(response)

    def request(self, message_type: str, data: dict | None = None, timeout: float = 3.0) -> dict:
        # Every response is consumed, so no per-frame WebSocket backlog accumulates.
        if self.closing_until is not None:
            timeout = min(timeout, self.closing_until - time.monotonic())
            if timeout <= 0:
                raise Cancelled()
        if self.stop.is_set() and self.closing_until is None:
            raise Cancelled()
        self.counter += 1
        request_id = f"llf-{self.counter}"
        self.phase = message_type
        self.ws.send(
            json.dumps(
                {
                    "apiName": "VTubeStudioPublicAPI",
                    "apiVersion": "1.0",
                    "requestID": request_id,
                    "messageType": message_type,
                    "data": data or {},
                }
            )
        )
        deadline = time.monotonic() + timeout
        while not self.stop.is_set() or self.closing_until is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"{message_type} 响应超时")
            try:
                response = json.loads(self.ws.recv(timeout=min(0.2, remaining)))
            except TimeoutError:
                continue
            if self.event(response):
                continue
            if response.get("requestID") != request_id:
                continue
            if response.get("messageType") == "APIError":
                detail = response.get("data", {})
                raise APIError(detail.get("errorID", -1), detail.get("message", "未知错误"))
            expected = message_type.removesuffix("Request") + "Response"
            if response.get("messageType") != expected:
                raise RuntimeError(f"VTS 返回非预期消息：{response.get('messageType')}")
            return response.get("data", {})
        raise Cancelled()

    def authenticate(self, storage, port: int, status) -> None:
        identity = {"pluginName": PLUGIN_NAME, "pluginDeveloper": PLUGIN_DEVELOPER}
        token = storage.load_token(port)
        if token:
            try:
                data = self.request("AuthenticationRequest", {**identity, "authenticationToken": token})
                if data.get("authenticated"):
                    return
            except APIError as exc:
                if exc.code != 50:
                    raise
            storage.save_token(port, None)
        status("请到 VTube Studio 点击「允许」", False)
        try:
            data = self.request("AuthenticationTokenRequest", identity, timeout=120)
        except APIError as exc:
            if exc.code == 50:
                raise AuthDenied("VTS 授权被拒绝，请停止后重新开始连接") from exc
            raise
        token = data.get("authenticationToken")
        if not isinstance(token, str) or not token:
            raise AuthDenied("VTS 未返回授权令牌，请停止后重新连接")
        data = self.request("AuthenticationRequest", {**identity, "authenticationToken": token})
        if not data.get("authenticated"):
            raise AuthDenied("VTS 授权失败，请停止后重新连接")
        storage.save_token(port, token)


ERRORS = {
    8: "未认证",
    9: "权限不足",
    50: "授权被拒绝",
    51: "已有授权请求，请处理后重试",
    350: "名称无效",
    351: "范围错误",
    352: "同名冲突",
    353: "说明过长",
    354: "默认名冲突",
    355: "插件额度已满",
    356: "全局额度已满",
    450: "空数据",
    451: "值非法",
    452: "权重非法",
    453: "参数不存在",
    454: "其他插件占用，请逐组排查",
    455: "注入模式错误",
}


def parameters(settings):
    active = {"LLF" + k for k in settings.channels} | set(body.channels(settings.body))
    for k in dict.fromkeys(
        list(settings.channels) + list(CHANNELS) + list(EXPRESSIONS) + ["BodyX", "BodyY", "BodyZ", "Breath"]
    ):
        group = (
            "body" if k.startswith(("Body", "Breath")) else "expression" if k.startswith("Expr") else "raw"
        )
        lo, hi = (-10, 10) if k.startswith("Body") else (-1, 1) if k == "ExprJawX" else (0, 1)
        yield dict(
            id="LLF" + k,
            min=lo,
            max=hi,
            defaultValue=0,
            group=group,
            enabled=settings.mode != "compat" and "LLF" + k in active,
        )


def register(client, settings, log):
    def enumerate_inputs():
        data = client.request("InputParameterListRequest")
        return (
            {p["name"]: (float(p["min"]), float(p["max"])) for p in data.get("defaultParameters", [])},
            {p["name"]: p for p in data.get("customParameters", [])},
        )

    defaults, existing = enumerate_inputs()
    available = {} if settings.mode == "custom" else defaults
    if settings.mode == "compat":
        return available, "兼容模式"
    wanted = {p["id"]: (p["min"], p["max"]) for p in parameters(settings) if p["enabled"]}
    failures = {}
    created = False
    limit = None
    for name, (low, high) in wanted.items():
        if name in existing or name in defaults:
            continue
        if limit:
            failures[name] = limit
            continue
        try:
            client.request(
                "ParameterCreationRequest",
                {
                    "parameterName": name,
                    "explanation": "Live Link Face " + name[3:],
                    "min": low,
                    "max": high,
                    "defaultValue": 0,
                },
            )
            created = True
        except APIError as exc:
            if exc.code not in range(350, 357):
                raise
            failures[name] = ERRORS[exc.code]
            if exc.code in (355, 356):
                limit = failures[name]
    if created:
        _, existing = enumerate_inputs()
    enabled = 0
    for name, bounds in wanted.items():
        p = existing.get(name, {})
        if (
            p.get("addedBy") == PLUGIN_NAME
            and (p.get("min"), p.get("max")) == bounds
            and p.get("defaultValue") == 0
        ):
            available[name] = bounds
            enabled += 1
        else:
            failures.setdefault(name, "未注册、同名冲突或范围不符")
    for key, msg in failures.items():
        log(f"{key} · {msg}")
    return available, f"自定义 {enabled}/{len(wanted)}" + (" · 缺项见日志" if failures else "")


def session(engine, client):
    client.authenticate(engine.storage, engine.settings.vts_port, engine._status)
    try:
        sub = client.request(
            "EventSubscriptionRequest", {"eventName": "ModelLoadedEvent", "subscribe": True, "config": {}}
        )
        events = "ModelLoadedEvent" in sub.get("subscribedEvents", [])
    except APIError:
        events = False
    next_model = deadline = idle_at = 0
    active_key = None
    idle_supported = True
    repaired = False
    blocked = ""
    while not engine.stop_event.is_set():
        now = time.monotonic()
        client.drain_events()
        if client.changed:
            with engine.lock:
                engine.actions.lost()
                engine.invalidate()
                engine.actions.refresh = True
        if client.changed or now >= next_model or engine.refresh.is_set():
            engine.refresh.clear()
            client.changed = False
            model = client.request("CurrentModelRequest")
            if client.changed:
                continue
            engine.set_model(model)
            if active_key is None and engine.state.model_id:
                engine.actions.refresh = True
            next_model = now + (15 if events else 2)
        if engine.inspect.is_set():
            engine.inspect.clear()
            try:
                data = client.request("Live2DParameterListRequest")
                with engine.lock:
                    if not client.changed and data.get("modelID", "").lower() == engine.state.model_id:
                        engine.outputs = data.get("parameters", [])
                        engine.inspect_time = time.monotonic()
            except APIError as exc:
                engine.log(str(exc))
        with engine.lock:
            s = engine.settings
            key = (s.mode, tuple(s.channels), engine.registry_version)
            pending = engine.model_pending
        if pending or client.changed:
            engine.stop_event.wait(0.02)
            continue
        if key != active_key:
            ranges, summary = register(client, s, engine.log)
            active_key = key
            blocked = ""
            with engine.lock:
                engine.summary = summary
                engine.ranges = ranges
            continue
        if blocked:
            engine.actions.disable()
            engine.actions.pump(engine, client)
            engine._status(blocked, True)
            engine.stop_event.wait(0.2)
            continue
        values, valid, stamp, generation = engine.outgoing()
        mapped = engine.mapped_seq
        player = engine.player
        payload = [{"id": k, "value": clamp(v, *ranges[k])} for k, v in values.items() if k in ranges]
        try:
            if payload:
                start = time.monotonic()
                if (
                    client.changed
                    or engine.stop_event.is_set()
                    or generation != engine.generation
                    or player
                    and (not player.send or not player.playing or player.busy)
                    or key[2] != engine.registry_version
                ):
                    continue
                client.request(
                    "InjectParameterDataRequest",
                    {"faceFound": True, "mode": "set", "parameterValues": payload},
                )
                end = time.monotonic()
                with engine.lock:
                    if generation != engine.generation or client.changed or player and not player.send:
                        continue
                    engine.state.sent += 1
                    engine.injected_seq = mapped
                    engine.last_sent = {p["id"]: p["value"] for p in payload}
                    engine.sent_time = end
                    engine.stats.add("tx")
                    engine.stats.sample(
                        end, (end - start) * 1000, None if stamp is None else (start - stamp) * 1000
                    )
                status = "正在驱动模型" if valid else "保持上次动作（手机数据中断）"
                if player:
                    status = "回放中"
                if s.demo:
                    status = "模拟数据"
            else:
                status = "没有可用映射" if values else "等待手机数据"
                if player:
                    status = "回放 · 未发送"
                if not player and now >= idle_at:
                    if idle_supported:
                        try:
                            client.request(
                                "InjectParameterDataRequest",
                                {"faceFound": False, "mode": "set", "parameterValues": []},
                            )
                        except APIError as exc:
                            if exc.code != 450:
                                raise
                            idle_supported = False
                    if not idle_supported:
                        client.request("APIStateRequest")
                    idle_at = now + 0.5
            if not client.changed:
                engine._status("VTS 已连接 · " + status, True)
            repaired = False
        except APIError as exc:
            if exc.code == 453 and not repaired:
                repaired = True
                active_key = None
                continue
            if exc.code not in range(450, 456):
                raise
            blocked = f"暂停输出 {exc.code} · {ERRORS[exc.code]}，请调整后刷新"
        if not client.changed and not engine.stop_event.is_set():
            engine.actions.pump(engine, client)
        deadline = max(deadline + 1 / s.fps, time.monotonic())
        engine.stop_event.wait(max(0, deadline - time.monotonic()))


def serve(engine):
    delay = 1
    while not engine.stop_event.is_set():
        engine._status("正在连接 VTube Studio…", False)
        try:
            with connect(
                f"ws://127.0.0.1:{engine.settings.vts_port}",
                proxy=None,
                open_timeout=2,
                close_timeout=0.5,
                compression=None,
                max_size=2**20,
            ) as ws:
                client = VTSClient(ws, engine.stop_event)
                try:
                    session(engine, client)
                except Cancelled:
                    pass
                finally:
                    if engine.stop_event.is_set():
                        client.closing_until = time.monotonic() + 0.5
                        while (
                            engine.actions.owned
                            and not client.changed
                            and time.monotonic() < client.closing_until
                        ):
                            n = len(engine.actions.owned)
                            engine.actions.pump(engine, client, True)
                            if n == len(engine.actions.owned):
                                break
                    engine.actions.lost()
        except Cancelled:
            break
        except (AuthDenied, APIError) as exc:
            engine._status(ERRORS.get(getattr(exc, "code", None), str(exc)) + "，停止后重试", False)
            break
        except (WebSocketException, OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
            if engine.stop_event.is_set():
                break
            if engine.state.connected:
                delay = 1
            if isinstance(exc, TimeoutError):
                engine.stats.add("timeout")
            engine._status(f"VTS 未连通：{exc} · {delay} 秒后重试", False)
            engine.stop_event.wait(delay)
            delay = min(8, delay * 2)
        finally:
            engine.cancel_test()
    if engine.stop_event.is_set():
        engine._status("已停止；模型参数将在约 1 秒后释放", False)
