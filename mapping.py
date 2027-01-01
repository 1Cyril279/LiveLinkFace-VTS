import ipaddress
import math
from dataclasses import dataclass, field

import body
import curves
import expressions
import rules
from protocol import BLENDSHAPES, CHANNELS, EXPRESSIONS, FaceFrame


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def eye_direction(values: dict[str, float], side: str) -> tuple[float, float]:
    """Physical eye direction before calibration, gain, inversion, or eye swap."""
    shape = lambda key: clamp(values.get(key, 0.0))
    x = shape(f"EyeLookOut{side}") - shape(f"EyeLookIn{side}")
    if side == "Right":
        x = -x
    y = shape(f"EyeLookUp{side}") - shape(f"EyeLookDown{side}")
    return x, y


@dataclass(frozen=True)
class Settings:
    udp_port: int = 11111
    vts_port: int = 8001
    fps: int = 60
    smoothing_ms: float = 100.0
    blink_smoothing_ms: float = 8.0
    head_gain: float = 1.0
    mouth_gain: float = 1.5
    blink_gain: float = 1.2
    eye_open_gain: float = 1.0
    eye_gain: float = 1.0
    smile_gain: float = 1.0
    brow_gain: float = 1.0
    blink_sync: str = "never"
    tracking_lost: str = "idle"
    phone_orientation: str = "portrait"
    invert_x: bool = False
    invert_y: bool = False
    invert_z: bool = False
    swap_eyes: bool = False
    invert_gaze: bool = False
    demo: bool = False
    head_zero: tuple[float, float, float] = (0.0, 0.0, 0.0)
    gaze_zero: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    blink_zero: tuple[float, float] = (0.0, 0.0)

    source_ip: str = ""
    mode: str = "compat"
    channels: tuple = ()
    filter: str = "ema"
    smoothing: dict = field(default_factory=dict)
    tongue_gain: float = 1.0
    cheek_gain: float = 1.0
    min_cutoff: float = 1.0
    beta: float = 0.05
    d_cutoff: float = 1.0
    gaze_beta: float = 1.0
    neutral: dict = field(default_factory=dict)
    peak: dict = field(default_factory=dict)
    notes: dict = field(default_factory=dict)

    axes: dict = field(default_factory=dict)
    stability: dict = field(default_factory=dict)
    recoveryMs: int = 0
    eyes: dict = field(default_factory=dict)
    mouthGate: dict = field(default_factory=dict)
    mouthEnhanced: bool = False
    microGain: float = 0
    rules: list = field(default_factory=list)
    body: dict = field(default_factory=dict)

    def validate(self) -> None:
        curves.validate(self)
        rules.validate(self.rules)
        if not isinstance(self.source_ip, str):
            raise TypeError("来源应为 IPv4 地址")
        if self.source_ip:
            ipaddress.IPv4Address(self.source_ip)
        if self.mode not in ("compat", "extended", "custom") or self.filter not in ("ema", "euro"):
            raise ValueError("未知输出或滤波模式")
        if (
            not isinstance(self.channels, (list, tuple))
            or len(set(self.channels)) != len(self.channels)
            or set(self.channels) - set(CHANNELS + EXPRESSIONS)
        ):
            raise ValueError("通道重复或不存在")
        if self.mode == "custom" and not self.channels and not body.channels(self.body):
            raise ValueError("仅自定义模式至少需要一个通道")
        for group, allowed, limit in (
            (self.smoothing, GROUPS, 250),
            (self.neutral, CHANNELS, 1),
            (self.peak, CHANNELS, 1),
        ):
            if (
                not isinstance(group, dict)
                or set(group) - set(allowed)
                or any(type(x) not in (int, float) or not 0 <= x <= limit for x in group.values())
            ):
                raise ValueError("平滑或校准数据无效")
        if (
            not isinstance(self.notes, dict)
            or any(not isinstance(x, str) or not x or len(x) > 128 for x in self.notes.values())
            or len(set(self.notes.values())) != len(self.notes)
        ):
            raise ValueError("绑定备注无效或目标重复")
        for k in ("invert_x", "invert_y", "invert_z", "swap_eyes", "invert_gaze", "demo"):
            if type(getattr(self, k)) is not bool:
                raise ValueError("开关值无效")
        if self.blink_sync not in ("never", "always", "when_turning"):
            raise ValueError("同步眨眼模式无效")
        if self.tracking_lost not in ("hold", "idle"):
            raise ValueError("面捕丢失后的模型状态无效")
        if self.phone_orientation not in ("portrait", "landscape_left", "landscape_right", "upside_down"):
            raise ValueError("手机方向必须是竖屏、镜头在左、镜头在右或倒置竖屏")
        for port in (self.udp_port, self.vts_port):
            if type(port) is not int or not 1 <= port <= 65535:
                raise ValueError("端口必须是 1–65535 的整数")
        if type(self.fps) is not int or not 15 <= self.fps <= 120:
            raise ValueError("发送帧率必须是 15–120 的整数")
        limits = {
            "tongue_gain": (0.1, 4),
            "cheek_gain": (0.1, 4),
            "min_cutoff": (0.01, 100),
            "d_cutoff": (0.01, 100),
            "beta": (0, 100),
            "gaze_beta": (0, 100),
            "smoothing_ms": (0, 250),
            "blink_smoothing_ms": (0, 120),
            "head_gain": (0.1, 3),
            "mouth_gain": (0.1, 4),
            "blink_gain": (0.1, 3),
            "eye_open_gain": (0.1, 3),
            "eye_gain": (0.1, 3),
            "smile_gain": (0.1, 3),
            "brow_gain": (0.1, 3),
        }
        for name, (low, high) in limits.items():
            value = getattr(self, name)
            if type(value) not in (float, int) or not math.isfinite(value) or not low <= value <= high:
                raise ValueError(f"{name} 超出允许范围")
        if len(self.head_zero) != 3 or not all(math.isfinite(v) for v in self.head_zero):
            raise ValueError("头部校准值无效")
        if len(self.gaze_zero) != 4 or not all(math.isfinite(v) for v in self.gaze_zero):
            raise ValueError("视线校准值无效")
        if len(self.blink_zero) != 2 or not all(
            isinstance(v, (float, int)) and math.isfinite(v) and 0 <= v < 0.9 for v in self.blink_zero
        ):
            raise ValueError("眼睛开合校准值无效")


GROUPS = ("head", "gaze", "blink", "brow", "mouth", "tongue", "cheek")
FAST = dict(zip(GROUPS, (60, 30, 8, 40, 20, 25, 40)))


def group_for(key):
    if key.startswith("Face"):
        return "head"
    if key.startswith("EyeOpen"):
        return "blink"
    if key.startswith(("Brow", "EyeSmile")):
        return "brow"
    if key.startswith("Eye"):
        return "gaze"
    if key.endswith("Tongue") or key == "TongueOut":
        return "tongue"
    if key == "CheekPuff":
        return "cheek"
    return "mouth"


def sources(s):
    return (
        ("HeadPitch", "HeadYaw", "HeadRoll")
        if s.phone_orientation.startswith("landscape")
        else ("HeadYaw", "HeadPitch", "HeadRoll")
    )


def oriented(v, settings):
    yaw, pitch, roll = (
        v.get(key, 0.0) - settings.head_zero[i] for i, key in enumerate(("HeadYaw", "HeadPitch", "HeadRoll"))
    )
    if settings.phone_orientation == "landscape_left":
        yaw, pitch = pitch, -yaw
    elif settings.phone_orientation == "landscape_right":
        yaw, pitch = -pitch, yaw
    elif settings.phone_orientation == "upside_down":
        yaw, pitch = -yaw, -pitch
    if settings.filter == "euro":
        yaw, pitch = math.remainder(yaw, math.tau), math.remainder(pitch, math.tau)
    if settings.phone_orientation != "portrait" or settings.filter == "euro":
        # Sideways/upside-down poses can cross the -pi/pi roll boundary.
        roll = math.remainder(roll, 2 * math.pi)
    return yaw, pitch, roll


class Mapper:
    def __init__(self):
        self.velocity = {}
        self.raw = {}
        self.previous: dict[str, float] = {}
        self.last_time: float | None = None

        self.cfg = None
        self.settings = None
        self.anchors = {x: curves.Anchor() for x in "XYZ"}
        self.closed = {}
        self.open = False
        self.body = body.Body()
        self.features = {}
        self.last = {}
        self.recovery = None

    def reset(self):
        self.__init__()

    def map(self, frame, settings, now, missing=False):
        v = frame.values
        if self.last_time is not None and now - self.last_time > 1:
            start = self.last if settings.tracking_lost == "hold" else {}
            elapsed = self.body.elapsed
            self.reset()
            self.body.elapsed = elapsed
            if settings.recoveryMs:
                self.recovery = (now, start)
        if getattr(self, "settings", None) is not settings:
            cfg = curves.defaults(settings)
            if self.cfg:
                for axis in "XYZ":
                    if cfg["axes"][axis] != self.cfg["axes"][axis]:
                        self.anchors[axis] = curves.Anchor()
                        for d in (self.velocity, self.previous, self.raw):
                            d.pop("FaceAngle" + axis, None)
            self.cfg = cfg
            self.settings = settings

        def shape(key):
            x = clamp(v.get(key, 0.0))
            b, h = settings.neutral.get(key, 0), settings.peak.get(key, 1)
            if key.startswith(("EyeBlink", "EyeLook")) or h - b < 0.1:
                return x
            return clamp((x - b) / (h - b))

        left_smile, right_smile = shape("MouthSmileLeft"), shape("MouthSmileRight")
        left_brow = clamp(
            0.5
            + 0.5
            * settings.brow_gain
            * (shape("BrowInnerUp") + shape("BrowOuterUpLeft") - shape("BrowDownLeft"))
        )
        right_brow = clamp(
            0.5
            + 0.5
            * settings.brow_gain
            * (shape("BrowInnerUp") + shape("BrowOuterUpRight") - shape("BrowDownRight"))
        )
        yaw, pitch, roll = oriented(v, settings)
        cfg = self.cfg
        blinks = {
            side: clamp(
                (shape("EyeBlink" + side) - b) / max(0.1, settings.peak.get("EyeBlink" + side, 1) - b)
            )
            for side, b in zip(("Left", "Right"), settings.blink_zero)
        }
        self.features = expressions.features(
            v, shape, blinks, math.degrees(yaw) if sources(settings)[0] in v else None
        )
        result = {}
        for axis, value, inverse in zip(
            "XYZ", (yaw, pitch, roll), (settings.invert_x, settings.invert_y, settings.invert_z)
        ):
            angle = math.degrees(value)
            if cfg["stability"]["enabled"] and not missing:
                angle = self.anchors[axis].push(now, angle, cfg["stability"])
            angle = curves.curve(angle, cfg["axes"][axis])
            result[f"FaceAngle{axis}"] = clamp(-angle if inverse else angle, -30.0, 30.0)
        result.update(
            {
                "MouthOpen": clamp((shape("JawOpen") - 0.3 * shape("MouthClose")) * settings.mouth_gain),
                "MouthSmile": clamp(
                    settings.smile_gain
                    * (left_smile + right_smile - shape("MouthFrownLeft") - shape("MouthFrownRight"))
                    / 2,
                    -1,
                    1,
                ),
                "MouthX": clamp(shape("MouthRight") - shape("MouthLeft"), -1, 1),
                "Brows": (left_brow + right_brow) / 2,
                "BrowLeftY": left_brow,
                "BrowRightY": right_brow,
                "CheekPuff": clamp(shape("CheekPuff") * settings.cheek_gain),
                "TongueOut": clamp(shape("TongueOut") * settings.tongue_gain),
                "EyeSmileLeft": clamp(settings.smile_gain * shape("CheekSquintLeft")),
                "EyeSmileRight": clamp(settings.smile_gain * shape("CheekSquintRight")),
            }
        )
        gate = cfg["mouthGate"]
        if gate["enabled"]:
            self.open = (
                result["MouthOpen"] > gate["close"] if self.open else result["MouthOpen"] >= gate["open"]
            )
            if not self.open:
                result["MouthOpen"] = 0
        result["MouthSmile"] = expressions.boost(result["MouthSmile"], settings.microGain)
        for k in ("Brows", "BrowLeftY", "BrowRightY"):
            result[k] = 0.5 + 0.5 * expressions.boost(2 * result[k] - 1, settings.microGain)
        eyes = cfg["eyes"]
        for target_side in ("Left", "Right"):
            side = ("Right" if target_side == "Left" else "Left") if settings.swap_eyes else target_side
            gains = eyes[target_side.lower()]
            blink = blinks[side]
            openness = clamp(1 - blink * gains["blinkGain"] + 0.2 * shape("EyeWide" + side))
            result["EyeOpen" + target_side] = clamp(openness * gains["openGain"])
            gaze_x, gaze_y = eye_direction(v, side)
            offset = 0 if side == "Left" else 2
            gaze_x -= settings.gaze_zero[offset]
            gaze_y -= settings.gaze_zero[offset + 1]
            if settings.invert_gaze:
                gaze_x = -gaze_x
            d = eyes["gazeDeadzone"]
            hold = eyes["holdClosedMs"] / 1000
            closed = hold and blink >= 0.8
            if not closed:
                self.closed.pop(side, None)
            for axis, gaze in zip("XY", (gaze_x, gaze_y)):
                key = f"Eye{target_side}{axis}"
                result[key] = clamp(
                    math.copysign(max(0, abs(gaze) - d) / (1 - d), gaze) * settings.eye_gain, -1, 1
                )
                if closed:
                    result[key] = (
                        self.previous.get(key, 0) if now - self.closed.setdefault(side, now) < hold else 0
                    )
        if settings.mode != "compat":
            p, f = shape("MouthPucker"), shape("MouthFunnel")
            r, o = max(p, f), result["MouthOpen"]
            w = (shape("MouthStretchLeft") + shape("MouthStretchRight")) / 2
            seal = max(shape("MouthClose"), (shape("MouthPressLeft") + shape("MouthPressRight")) / 2)
            derived = {
                "ExprLipSeal": seal,
                "ExprJawX": shape("JawRight") - shape("JawLeft"),
                "ExprRound": r,
                "ExprWide": w,
                "ExprTongue": result["TongueOut"],
            }
            vowels = [
                x * (1 - seal)
                for x in (o * (1 - r) * (1 - w), w * (1 - o) * (1 - r), p * (1 - o), w * o * (1 - r), f * o)
            ]
            if settings.mouthEnhanced and not o:
                vowels = [0] * 5
            derived.update({"ExprVowel" + k: x / max(1, sum(vowels)) for k, x in zip("AIUEO", vowels)})
            result.update({"LLF" + k: x for k, x in derived.items() if k in settings.channels})
        dt = max(0.0, now - self.last_time) if self.last_time is not None else None
        self.last_time = now
        for key, value in result.items():
            # Blinks have an independent time constant; lips retain a short cap.
            tau = settings.smoothing_ms / 1000
            if key.startswith("EyeOpen"):
                tau = settings.blink_smoothing_ms / 1000
            elif key.startswith("Mouth"):
                tau = min(tau, 0.025)
            group = group_for(key)
            tau = settings.smoothing.get(group, tau * 1000) / 1000
            if settings.filter == "euro" and group in ("head", "gaze"):
                if dt is not None and key in self.raw:
                    if dt <= 0:
                        result[key] = self.previous[key]
                        continue

                    def alpha_at(freq):
                        return 1 / (1 + 1 / (2 * math.pi * freq * dt))

                    speed = self.velocity.get(key, 0)
                    speed += alpha_at(settings.d_cutoff) * ((value - self.raw[key]) / dt - speed)
                    self.velocity[key] = speed
                    beta = settings.beta if group == "head" else settings.gaze_beta
                    a = alpha_at(settings.min_cutoff + beta * abs(speed))
                    result[key] = self.previous[key] + a * (value - self.previous[key])
                self.raw[key] = value
            elif dt is not None and tau > 0 and key in self.previous:
                alpha = 1.0 - math.exp(-dt / tau)
                result[key] = self.previous[key] + alpha * (value - self.previous[key])
        if gate["enabled"] and not self.open and result["MouthOpen"] < 0.005:
            result["MouthOpen"] = 0
        if settings.mouthEnhanced and settings.mode != "compat" and not o:
            for k in result:
                if k.startswith("LLFExprVowel"):
                    result[k] = 0
        if settings.blink_sync == "always":
            openness = (result["EyeOpenLeft"] + result["EyeOpenRight"]) / 2
            result["EyeOpenLeft"] = result["EyeOpenRight"] = openness
        elif settings.blink_sync == "when_turning" and abs(math.degrees(yaw)) >= 15 - 1e-9:
            # ARKit provides no per-eye confidence. Prefer the more open eye to
            # suppress false closure from the partially occluded eye when turning.
            openness = max(result["EyeOpenLeft"], result["EyeOpenRight"])
            result["EyeOpenLeft"] = result["EyeOpenRight"] = openness
        if settings.mode != "compat":
            result.update({"LLF" + k: clamp(v.get(k, 0)) for k in settings.channels if k in CHANNELS})
        self.previous = result.copy()
        if settings.mode != "compat":
            self.body.update(result, cfg["body"], dt, missing)
        if self.recovery:
            began, start = self.recovery
            t = clamp((now - began) * 1000 / max(1, settings.recoveryMs))
            if t >= 1:
                self.recovery = None
            for k in result:
                if k.startswith(("FaceAngle", "LLFBody")):
                    x = start.get(k, 0)
                    result[k] = x + (result[k] - x) * t * t * (3 - 2 * t)
        self.last = result.copy()
        return result


def demo_frame(now: float) -> FaceFrame:
    values = dict.fromkeys(BLENDSHAPES, 0.0)
    values.update(
        {
            "HeadYaw": 0.3 * math.sin(now),
            "HeadPitch": 0.15 * math.sin(now * 0.7),
            "HeadRoll": 0.15 * math.sin(now * 0.5),
            "JawOpen": 0.3 * (1 + math.sin(now * 3)),
            "MouthSmileLeft": 0.4,
            "MouthSmileRight": 0.4,
            "EyeBlinkLeft": 1.0 if now % 3 < 0.13 else 0.0,
            "EyeBlinkRight": 1.0 if now % 3 < 0.13 else 0.0,
            "BrowInnerUp": 0.3 * (1 + math.sin(now * 1.5)),
        }
    )
    return FaceFrame("demo", "模拟数据（非手机）", values, "demo", int(now * 60))
