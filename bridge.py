"""Live Link (ARKit) UDP receiver and VTube Studio API bridge.

Protocol references:
https://github.com/Jules-NC/GodotARKit/blob/main/arkit_packet.gd
https://github.com/JimWest/PyLiveLinkFace/blob/main/pylivelinkface/pylivelinkface.py
https://github.com/DenchiSoft/VTubeStudio#authentication
https://github.com/DenchiSoft/VTubeStudio#feeding-in-data-for-default-or-custom-parameters
"""

from __future__ import annotations

import json
import math
import socket
import threading
import time
from collections import Counter, deque
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from types import MappingProxyType

from actions import Actions
from diagnostics import WARN, Head
from mapping import Mapper, Settings, clamp, demo_frame, eye_direction
from protocol import BLENDSHAPES, FaceFrame, PacketError, decode_packet
from recording import Recorder
from vts import APIError, AuthDenied, Cancelled, VTSClient, serve

__all__ = [
    "BLENDSHAPES",
    "APIError",
    "AuthDenied",
    "Bridge",
    "Cancelled",
    "FaceFrame",
    "Mapper",
    "PacketError",
    "Settings",
    "Storage",
    "VTSClient",
    "decode_packet",
]


class Stats:
    def __init__(self):
        self.total = Counter()
        self.events = deque(maxlen=30000)
        self.samples = deque(maxlen=1500)
        self.lock = threading.Lock()

    def add(self, key):
        with self.lock:
            self.total[key] += 1
            self.events.append((time.monotonic(), key))

    def sample(self, *row):
        with self.lock:
            self.samples.append(row)

    def report(self, now):
        with self.lock:
            for q in (self.events, self.samples):
                while q and q[0][0] < now - 10:
                    q.popleft()
            total = self.total.copy()
            events = list(self.events)
            rows = list(self.samples)

        def percentiles(i):
            a = sorted(row[i] for row in rows if row[i] is not None)
            return "—" if not a else "/".join(f"{a[math.ceil(p * len(a)) - 1]:.1f}" for p in (0.5, 0.95))

        return (
            total,
            Counter(k for t, k in events),
            Counter(k for t, k in events if t > now - 1),
            percentiles(1),
            percentiles(2),
        )


class Storage:
    def __init__(self, directory: Path | None = None):
        self.directory = directory if directory is not None else Path(__file__).resolve().parent / "data"
        self.directory.mkdir(parents=True, exist_ok=True)

    def load_settings(self) -> Settings:
        path = self.directory / "settings.json"
        if not path.exists():
            return Settings()
        fields = Settings.__dataclass_fields__
        data = json.loads(path.read_text(encoding="utf-8"))
        settings = Settings(**{k: v for k, v in data.items() if k in fields})
        settings.validate()
        # Demo is always an explicit choice each time the app is opened.
        return replace(settings, demo=False)

    def _write(self, name: str, data: dict) -> None:
        path = self.directory / name
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)

    def save_settings(self, settings: Settings) -> None:
        settings.validate()
        self._write("settings.json", asdict(settings))

    def load_token(self, port: int) -> str | None:
        try:
            return json.loads((self.directory / "tokens.json").read_text(encoding="utf-8")).get(str(port))
        except (FileNotFoundError, ValueError):
            return None

    def save_token(self, port: int, token: str | None) -> None:
        try:
            tokens = json.loads((self.directory / "tokens.json").read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            tokens = {}
        if token:
            tokens[str(port)] = token
        else:
            tokens.pop(str(port), None)
        self._write("tokens.json", tokens)


@dataclass(frozen=True)
class FrameContext:
    source_epoch: int
    local_seq: int
    rx_ns: int
    kind: str
    values: MappingProxyType


@dataclass
class Snapshot:
    model_id: str = ""
    model: str = "未载入"
    raw: dict = field(default_factory=dict)
    phone: str = "尚未开始"
    vts: str = "尚未连接"
    connected: bool = False
    source: str = "—"
    layout: str = "—"
    received: int = 0
    invalid: int = 0
    sent: int = 0
    rx_fps: float = 0.0
    tx_fps: float = 0.0
    last_received: float = 0.0
    last_packet: float = 0.0
    values: dict[str, float] = field(default_factory=dict)


class Bridge:
    def __init__(self, settings: Settings, storage: Storage):
        settings.validate()
        self.settings, self.storage = settings, storage
        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.state = Snapshot()
        self.logs: deque[str] = deque(maxlen=300)
        self.accepted = None
        self.latest: tuple[FaceFrame, float] | None = None
        self.threads: list[threading.Thread] = []
        self.udp: socket.socket | None = None
        self.mapper = Mapper()
        self.held_values: dict[str, float] = {}
        self.reset_mapper = False
        self.generation = 0
        self.head = Head()
        self.actions = Actions()
        self.player = self.recorder = None
        self.live_side = 1
        self.baseline = None
        self.comparison = Mapper()
        self.history = deque(maxlen=1200)
        self.mapped_seq = self.injected_seq = self.skipped = 0
        self.inspect_time = 0
        self.registry_version = 0
        self.model_pending = False
        self.manage_models = False
        self.unloaded = False
        self.refresh = threading.Event()
        self.inspect = threading.Event()
        self.wake = threading.Event()
        self.stats = Stats()
        self.outputs = []
        self.ranges = {}
        self.summary = ""
        self.sent_time = 0
        self.last_sent = {}
        self.test = None
        self.sampling = None
        self.source_epoch = 0
        self.peaks = {}
        self.stamp = None
        self.selected_source: tuple[str, str, str] | None = None

    @property
    def running(self) -> bool:
        return any(thread.is_alive() for thread in self.threads)

    def log(self, message: str) -> None:
        with self.lock:
            self.logs.append(f"{time.strftime('%H:%M:%S')}  {message}")

    def snapshot(self) -> Snapshot:
        with self.lock:
            state = replace(self.state, values=self.state.values.copy())
            if not self.stop_event.is_set() and (
                (state.last_packet and time.monotonic() - state.last_packet > 1)
                or (
                    state.last_received
                    and time.monotonic() - state.last_received > 1
                    and state.phone == "手机数据正常"
                )
            ):
                state.phone = "手机数据已中断，等待恢复"
            _, _, one, _, _ = self.stats.report(time.monotonic())
            state.rx_fps = one["accepted"]
            state.tx_fps = one["tx"] if state.connected and state.values else 0
            return state

    def update_settings(self, settings: Settings) -> None:
        settings.validate()
        with self.lock:
            if settings.phone_orientation != self.settings.phone_orientation:
                self.reset_mapper = True
                self.finish_recording()
                self.source_epoch += 1
                self.head = Head()
                self.log("手机方向补偿已更改；摆好手机后请点击「校准」")
            if settings != self.settings:
                only_axes = (
                    replace(settings, axes=self.settings.axes, head_gain=self.settings.head_gain)
                    == self.settings
                )
                if settings.body != self.settings.body or (settings.mode, settings.channels) != (
                    self.settings.mode,
                    self.settings.channels,
                ):
                    self.registry_version += 1
                baseline = self.baseline
                self.invalidate(preserve=only_axes)
                if all(
                    getattr(settings, k) == getattr(self.settings, k)
                    for k in (
                        "phone_orientation",
                        "head_zero",
                        "gaze_zero",
                        "blink_zero",
                        "neutral",
                        "peak",
                        "demo",
                        "mode",
                        "channels",
                        "body",
                    )
                ):
                    self.baseline = baseline
            self.settings = settings

    @property
    def recording(self):
        return self.recorder and self.recorder.thread.is_alive()

    def record(self):
        with self.lock:
            if (
                self.recording
                or self.settings.demo
                or self.player
                or self.test
                or self.sampling
                or not self.selected_source
                or not self.latest
                or time.monotonic() - self.latest[1] > 0.25
                or self.stop_event.is_set()
            ):
                raise ValueError("需要当前手机实时数据，且未在测试或校准")
            self.recorder = Recorder(self.storage.directory / "recordings", self.settings.phone_orientation)
            self.recorder.push(round(self.latest[1] * 1e9), self.latest[0].values)

    def finish_recording(self):
        if self.recording:
            self.recorder.stop.set()
            self.log("正在结束录制，等待写盘")

    def calibrate(self) -> Settings:
        with self.lock:
            if self.recording:
                raise ValueError("录制中不能校准")
            if self.latest is None or time.monotonic() - self.latest[1] > 1:
                raise ValueError("还没有实时手机数据，请先连接手机")
            v = self.latest[0].values
            blink_zero = tuple(clamp(v.get(f"EyeBlink{side}", 0.0)) for side in ("Left", "Right"))
            if any(value >= 0.9 for value in blink_zero):
                raise ValueError("请自然睁开双眼、看向正中后再点击校准")
            self.settings = replace(
                self.settings,
                head_zero=tuple(v[k] for k in ("HeadYaw", "HeadPitch", "HeadRoll")),
                gaze_zero=(*eye_direction(v, "Left"), *eye_direction(v, "Right")),
                blink_zero=blink_zero,
            )
            self.invalidate()
            settings = self.settings
        self.log("已校准头部、视线与眼睛开合；坐姿或手机位置改变时可重新校准")
        return settings

    def start(self) -> None:
        if self.running:
            raise ValueError("上一次连接正在退出，请稍等")
        self.settings.validate()
        udp = None
        self.head = Head()
        self.mapped_seq = self.injected_seq = self.skipped = 0
        if not self.settings.demo and not self.player:
            udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    udp.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                udp.bind(("0.0.0.0", self.settings.udp_port))
                udp.settimeout(0.2)
            except OSError:
                udp.close()
                raise
        self.udp = udp
        self.stop_event.clear()
        self.stats = Stats()
        self.unloaded = False
        self.model_pending = False
        self.actions.lost()
        self.invalidate()
        self.summary = ""
        self.ranges = {}
        self.outputs = []
        self.mapper.reset()
        self.held_values = {}
        self.latest = None
        self.accepted = None
        self.selected_source = None
        self.state = Snapshot(phone="模拟数据（非手机）" if self.settings.demo else "等待手机发送 ARKit 数据")
        self.threads = []
        if udp:
            self.threads.append(threading.Thread(target=self._receive, args=(udp,), daemon=True))
        if self.player:
            self.state.phone = "回放 · 默认本地"
        else:
            self.threads.append(threading.Thread(target=self.preview, daemon=True))
        self.threads.append(threading.Thread(target=serve, args=(self,), daemon=True))
        for thread in self.threads:
            thread.start()
        self.log(
            f"{'回放' if self.player else '模拟模式' if self.settings.demo else '监听 UDP ' + str(self.settings.udp_port)}；VTS 端口 {self.settings.vts_port}"
        )

    def stop(self) -> None:
        self.finish_recording()
        self.stop_event.set()
        self.cancel_test()
        self.sampling = None
        if self.udp:
            self.udp.close()
            self.udp = None
        with self.lock:
            self.invalidate()
            self.state.connected = False
            self.state.phone = "已停止"
            self.state.vts = "已停止；模型参数将在约 1 秒后释放"

    def _receive(self, udp: socket.socket) -> None:
        last_error = {}
        while not self.stop_event.is_set():
            try:
                data, addr = udp.recvfrom(8192)
            except TimeoutError:
                continue
            except OSError as exc:
                if getattr(exc, "winerror", 0) == 10040:
                    self.stats.add("oversize")
                    continue
                if not self.stop_event.is_set():
                    self.stats.add("socket_error")
                    self.log(f"UDP 接收失败：{exc}")
                    self.stop_event.set()
                break
            rx_ns = time.monotonic_ns()
            now = rx_ns / 1e9
            with self.lock:
                self.state.last_packet = now
                if self.settings.source_ip and addr[0] != self.settings.source_ip:
                    self.stats.add("other_source")
                    continue
            try:
                frame = decode_packet(data)
            except PacketError as exc:
                with self.lock:
                    self.stats.add(exc.code)
                    self.state.invalid += 1
                    if self.latest is None or now - self.latest[1] > 1:
                        self.state.source = addr[0]
                        self.state.phone = f"已收到手机数据，但无法解析：{exc}"
                if now - last_error.get(exc.code, -10) > 5:
                    self.log(str(exc))
                    last_error[exc.code] = now
                continue
            source = (addr[0], frame.device, frame.subject)
            with self.lock:
                # Lock to one performer until it stops streaming for two seconds.
                if self.selected_source != source:
                    if self.latest and now - self.latest[1] < 2:
                        self.stats.add("other_source")
                        continue
                    self.finish_recording()
                    self.head = Head()
                    self.selected_source = source
                    self.source_epoch += 1
                    self.invalidate()
                    self.log(f"收到 {frame.subject}（{addr[0]}），{frame.layout}")
                prev = (
                    self.latest[0]
                    if self.latest and now - self.latest[1] <= 1 and self.latest[0].device == frame.device
                    else None
                )
                if prev and frame == prev:
                    self.stats.add("repeat")
                elif prev and (frame.frame_number, frame.subframe) < (prev.frame_number, prev.subframe):
                    self.stats.add("backward")
                elif prev and frame.frame_number > prev.frame_number + 1:
                    self.stats.add("gap")
                if (
                    self.sampling
                    and frame != prev
                    and now <= self.sampling[0]
                    and len(self.sampling[1]) < 512
                ):
                    self.sampling[1].append(frame)
                self.stats.add("accepted")
                if self.head.push(frame, now):
                    self.log(WARN)
                self.accepted = FrameContext(
                    self.source_epoch, self.state.received + 1, rx_ns, "live", MappingProxyType(frame.values)
                )
                if self.recorder:
                    self.recorder.push(rx_ns, self.accepted.values)
                self.latest = frame, now
                self.wake.set()
                self.state.received += 1
                self.state.last_received = now
                self.state.source = f"{frame.subject} · {addr[0]}"
                self.state.layout = frame.layout
                self.state.phone = "手机数据正常"

    def _status(self, text: str, connected: bool) -> None:
        with self.lock:
            if self.state.vts != text:
                self.log(text)
            if not connected:
                if self.state.connected:
                    self.invalidate()
                self.actions.lost()
                if self.player:
                    self.player.send = False
                self.test = None
                self.last_sent = {}
                self.sent_time = 0
            self.state.vts, self.state.connected = text, connected

    def _mapped(self, now: float) -> tuple[dict[str, float], bool]:
        with self.lock:
            settings, latest = self.settings, self.latest
            seq = self.state.received
            baseline = self.baseline
            comparison = self.comparison
            generation = self.generation
            if self.reset_mapper:
                self.mapper.reset()
                self.comparison.reset()
                self.reset_mapper = False
        if settings.demo:
            latest = demo_frame(now), now
            with self.lock:
                self.accepted = FrameContext(
                    self.source_epoch,
                    latest[0].frame_number,
                    round(now * 1e9),
                    "demo",
                    MappingProxyType(latest[0].values),
                )
                self.state.source, self.state.layout = "模拟数据（非手机）", "demo"
        valid = latest is not None and now - latest[1] <= 1.0
        if valid:
            values = self.mapper.map(latest[0], settings, latest[1], self.head.alert)
            other = comparison.map(latest[0], baseline, latest[1], self.head.alert) if baseline else values
        else:
            values = self.held_values.copy() if settings.tracking_lost == "hold" else {}
        with self.lock:
            if generation != self.generation or self.stop_event.is_set():
                return {}, False
            if valid:
                self.skipped += max(0, seq - self.mapped_seq - 1)
                self.mapped_seq = seq
                self.history.append((round(latest[1] * 1e6), (other, values)))
                if not self.test and not self.sampling:
                    self.actions.sample(
                        settings.rules,
                        self.mapper.features,
                        latest[1],
                        generation,
                        not settings.demo and self.state.connected and not self.model_pending,
                    )
                else:
                    self.actions.reset()
                if baseline and not self.live_side:
                    values = other
                self.held_values = values.copy()
                self.state.raw = latest[0].values
                self.stamp = latest[1]
                for k, v in self.state.raw.items():
                    old, t = self.peaks.get(k, (0, 0))
                    if abs(v) >= abs(old) or now - t > 0.6:
                        self.peaks[k] = (v, now)
            else:
                self.state.raw = {}
            self.state.values = values
        return values, valid

    def invalidate(self, preserve=False):
        self.live_side = 1
        self.actions.disable()
        self.actions.preview = type(self.actions.preview)()
        self.actions.features = {}
        if self.player:
            self.player.send = False
        if not preserve:
            self.history.clear()
            self.baseline = None
        self.generation += 1
        self.reset_mapper = self.reset_mapper or not preserve
        self.held_values = {}
        self.state.values = {}
        self.state.raw = {}
        self.stamp = None
        self.last_sent = {}
        self.sent_time = 0
        self.peaks = {}
        self.test = None
        self.sampling = None
        self.wake.set()

    def set_model(self, model):
        import re

        mid = model.get("modelID", "") if model.get("modelLoaded") else ""
        if mid and not re.fullmatch("[0-9a-fA-F]{32}", mid):
            raise ValueError("模型 ID 格式错误")
        with self.lock:
            self.unloaded = model.get("modelLoaded") is False
            mid = mid.lower()
            if mid != self.state.model_id:
                self.actions.lost()
                self.actions.refresh = bool(mid)
                self.invalidate()
                self.outputs = []
                self.ranges = {}
                self.state.model_id = mid
                self.state.model = model.get("modelName", mid) if mid else "未载入"
                self.model_pending = self.manage_models
                self.registry_version += 1

    def preview(self):
        last = None
        while not self.stop_event.is_set():
            self.wake.clear()
            now = time.monotonic()
            with self.lock:
                valid = self.latest and now - self.latest[1] <= 1
                key = (self.state.received, self.generation, bool(valid))
                demo = self.settings.demo
            if self.stop_event.is_set():
                break
            if demo or last != key or self.reset_mapper:
                self._mapped(now)
                last = key
            self.wake.wait(1 / self.settings.fps if demo else 0.04)

    def cancel_test(self):
        with self.lock:
            self.test = None

    def outgoing(self):
        with self.lock:
            if self.player:
                out = (
                    self.player.output()
                    if not self.unloaded and not self.model_pending and self.state.model_id
                    else {}
                )
                return out, bool(out), None, self.generation
            values = self.state.values.copy()
            stamp = self.stamp
            now = time.monotonic()
            valid = stamp is not None and now - stamp <= 1
            if self.unloaded or self.model_pending or (not valid and self.settings.tracking_lost == "idle"):
                values = {}
            if self.test:
                start, targets, send = self.test
                t = now - start
                if t >= 1 or (not valid and stamp is not None):
                    self.test = None
                elif send and not self.unloaded:
                    a = min(1, t * 5, (1 - t) * 5)
                    for k, (base, end) in targets.items():
                        values[k] = base + (end - base) * a
                    valid = True
                    stamp = None
            return values, valid, stamp, self.generation
