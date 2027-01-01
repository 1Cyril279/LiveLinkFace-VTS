from types import MappingProxyType

from protocol import CHANNELS

PAIRS = {
    "meanBrowDown",
    "maxNoseSneer",
    "meanMouthFrown",
    "meanEyeWide",
    "maxMouthSmile",
    "diffMouthSmile",
    "meanMouthSmile",
    "meanCheekSquint",
    "diffBrowOuterUp",
    "maxBrowOuterUp",
}
FEATURES = set(CHANNELS) | PAIRS | {"mouth", "absYawDeg", "openEyeLeft", "openEyeRight"}


def features(values, shape, blink, yaw):
    f = {k: shape(k) for k in CHANNELS if k in values}
    if yaw is not None:
        f["absYawDeg"] = abs(yaw)
    if {"JawOpen", "MouthClose"} <= f.keys():
        f["mouth"] = max(0, f["JawOpen"] - 0.3 * f["MouthClose"])
    for side in ("Left", "Right"):
        k = "EyeBlink" + side
        if k in f:
            f[k] = blink[side]
            f["openEye" + side] = 1 - f[k]
    for name in PAIRS:
        base = name[3:] if name.startswith("max") else name[4:]
        x, y = f.get(base + "Left"), f.get(base + "Right")
        if x is not None and y is not None:
            f[name] = (
                max(x, y)
                if name.startswith("max")
                else abs(x - y)
                if name.startswith("diff")
                else (x + y) / 2
            )
    return MappingProxyType(f)


def boost(x, k):
    return x + k * x * (1 - abs(x))
