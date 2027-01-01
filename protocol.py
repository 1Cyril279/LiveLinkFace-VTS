import math
import struct
from dataclasses import dataclass

BLENDSHAPES = [
    "EyeBlinkLeft",
    "EyeLookDownLeft",
    "EyeLookInLeft",
    "EyeLookOutLeft",
    "EyeLookUpLeft",
    "EyeSquintLeft",
    "EyeWideLeft",
    "EyeBlinkRight",
    "EyeLookDownRight",
    "EyeLookInRight",
    "EyeLookOutRight",
    "EyeLookUpRight",
    "EyeSquintRight",
    "EyeWideRight",
    "JawForward",
    "JawLeft",
    "JawRight",
    "JawOpen",
    "MouthClose",
    "MouthFunnel",
    "MouthPucker",
    "MouthLeft",
    "MouthRight",
    "MouthSmileLeft",
    "MouthSmileRight",
    "MouthFrownLeft",
    "MouthFrownRight",
    "MouthDimpleLeft",
    "MouthDimpleRight",
    "MouthStretchLeft",
    "MouthStretchRight",
    "MouthRollLower",
    "MouthRollUpper",
    "MouthShrugLower",
    "MouthShrugUpper",
    "MouthPressLeft",
    "MouthPressRight",
    "MouthLowerDownLeft",
    "MouthLowerDownRight",
    "MouthUpperUpLeft",
    "MouthUpperUpRight",
    "BrowDownLeft",
    "BrowDownRight",
    "BrowInnerUp",
    "BrowOuterUpLeft",
    "BrowOuterUpRight",
    "CheekPuff",
    "CheekSquintLeft",
    "CheekSquintRight",
    "NoseSneerLeft",
    "NoseSneerRight",
    "TongueOut",
    "HeadYaw",
    "HeadPitch",
    "HeadRoll",
    "LeftEyeYaw",
    "LeftEyePitch",
    "LeftEyeRoll",
    "RightEyeYaw",
    "RightEyePitch",
    "RightEyeRoll",
]
PLUGIN_NAME = "LiveLink Face to VTS"
PLUGIN_DEVELOPER = "Local Face Bridge"


class PacketError(ValueError):
    def __init__(self, message, code="length"):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class FaceFrame:
    device: str
    subject: str
    values: dict[str, float]
    layout: str
    frame_number: int
    subframe: float = 0.0


def decode_packet(data: bytes) -> FaceFrame:
    """Read the v6 network layout; never search for floats heuristically.

    PyLiveLinkFace's LE uint32(6) + '$' + 36-byte UUID header is byte-for-byte
    identical to uint8(6) + BE uint32(36) + UUID. One parser handles both.
    """
    if not data or data[0] != 6:
        version = data[0] if data else "空"
        raise PacketError(f"不支持的数据版本 {version}，请选 Live Link（ARKit）模式", "version")

    def string_at(offset: int) -> tuple[str, int]:
        if offset + 4 > len(data):
            raise PacketError("字符串长度缺失")
        length = struct.unpack_from("!I", data, offset)[0]
        offset += 4
        if not 1 <= length <= 1024 or offset + length > len(data):
            raise PacketError("字符串长度无效")
        return data[offset : offset + length].decode("utf-8").rstrip("\x00"), offset + length

    def finish(device: str, subject: str, offset: int, layout: str) -> FaceFrame:
        if len(data) != offset + 17 + 61 * 4:
            raise PacketError(f"数据长度不符：收到 {len(data)} 字节，预期 {offset + 17 + 61 * 4}")
        frame_number, subframe, fps, denominator, count = struct.unpack_from("!IfIIB", data, offset)
        if count != 61:
            raise PacketError(f"通道数量不符：收到 {count}，预期 61", "count")
        if fps == 0 or denominator == 0 or not math.isfinite(subframe):
            raise PacketError("帧率或子帧数据无效", "timing")
        values = struct.unpack_from("!61f", data, offset + 17)
        if not all(math.isfinite(value) for value in values):
            raise PacketError("表情数据含有非有限数值", "nonfinite")
        return FaceFrame(device, subject, dict(zip(BLENDSHAPES, values)), layout, frame_number, subframe)

    try:
        device, offset = string_at(1)
        subject, offset = string_at(offset)
        return finish(device, subject, offset, "ARKit v6")
    except (UnicodeDecodeError, struct.error) as exc:
        raise PacketError("ARKit 帧头或名称编码无效", "encoding") from exc


CHANNELS = tuple(BLENDSHAPES[:52])
EXPRESSIONS = (
    "ExprLipSeal",
    "ExprJawX",
    "ExprRound",
    "ExprWide",
    "ExprTongue",
    *(f"ExprVowel{x}" for x in "AIUEO"),
)
