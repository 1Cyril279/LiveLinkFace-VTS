import math
from collections import deque
from statistics import median

PRESETS = {
    "线性": [[0, 0], [30, 30]],
    "直播增强": [[0, 0], [1, 0.2], [3, 2], [5, 6], [10, 15], [15, 24], [20, 30], [30, 30]],
    "稳定": [[0, 0], [2, 1], [10, 9], [30, 30]],
}
STABLE = dict(enabled=False, windowMs=250, lockDeg=0.35, unlockDeg=0.55, releaseDps=30)
GATE = dict(enabled=False, close=0.04, open=0.08)
BODY = dict(
    axes={x: dict(enabled=False, ratio=r) for x, r in zip("XYZ", (0.4, 0.25, 0.35))},
    followMs=120,
    returnMs=250,
    breath=dict(enabled=False, bpm=12, amplitude=0.5),
)


def merge(base, patch, strict=False):
    if not isinstance(patch, dict) or (strict and patch.keys() - base.keys()):
        raise ValueError("未知字段或对象格式错误")
    out = base.copy()
    for k, v in patch.items():
        out[k] = merge(base[k], v, strict) if isinstance(base.get(k), dict) else v
    return out


def defaults(s):
    axes = {x: dict(gain=s.head_gain, deadzoneDeg=0, points=PRESETS["线性"]) for x in "XYZ"}
    eyes = {x: dict(blinkGain=s.blink_gain, openGain=s.eye_open_gain) for x in ("left", "right")}
    return dict(
        axes=merge(axes, s.axes, True),
        eyes=merge(dict(eyes, gazeDeadzone=0, holdClosedMs=0), s.eyes, True),
        stability=merge(STABLE, s.stability, True),
        mouthGate=merge(GATE, s.mouthGate, True),
        body=merge(BODY, s.body, True),
    )


def check(v, lo=0, hi=1, kind=None):
    if (type(v) not in (int, float) if kind is None else type(v) != kind) or not lo <= v <= hi:
        raise ValueError(f"数值或类型无效 {v!r}，范围 {lo}–{hi}")


def validate(s):
    d = defaults(s)
    for a in d["axes"].values():
        check(a["gain"], 0.1, 3)
        check(a["deadzoneDeg"], 0, 5)
        p = a["points"]
        if not isinstance(p, list) or not 2 <= len(p) <= 12 or p[0] != [0, 0]:
            raise ValueError("曲线需要从原点开始的 2–12 个节点")
        x, y = -1, 0
        for pair in p:
            if type(pair) != list or len(pair) != 2:
                raise ValueError("节点格式应为 [输入,输出]")
            check(pair[0], 0, 30)
            check(pair[1], y, 30)
            if pair[0] <= x:
                raise ValueError("节点横坐标必须递增")
            x, y = pair
        if x != 30:
            raise ValueError("曲线必须覆盖 30°")
    e = d["eyes"]
    for side in ("left", "right"):
        for v in e[side].values():
            check(v, 0.1, 3)
    check(e["gazeDeadzone"], 0, 0.2)
    check(e["holdClosedMs"], 0, 300, int)
    a, g, b = d["stability"], d["mouthGate"], d["body"]
    for v in [a["enabled"], g["enabled"], s.mouthEnhanced, b["breath"]["enabled"]]:
        check(v, kind=bool)
    check(a["windowMs"], 100, 500, int)
    check(a["lockDeg"], 0, 2)
    check(a["unlockDeg"], 0, 5)
    if a["lockDeg"] >= a["unlockDeg"]:
        raise ValueError("解锁角度必须大于锁定角度")
    check(a["releaseDps"], 5, 180)
    check(g["close"])
    check(g["open"], g["close"] + 0.02 - 1e-12)
    check(s.recoveryMs, 0, 500, int)
    check(s.microGain)
    for axis in b["axes"].values():
        check(axis["enabled"], kind=bool)
        check(axis["ratio"], -1, 1)
    for k in ("followMs", "returnMs"):
        check(b[k], 0, 1000, int)
    check(b["breath"]["bpm"], 4, 40)
    check(b["breath"]["amplitude"])


def curve(deg, cfg):
    u = min(30, max(0, abs(deg) - cfg["deadzoneDeg"]) * cfg["gain"])
    pts = cfg["points"]
    for (x, y), (a, b) in zip(pts, pts[1:]):
        if u <= a:
            return math.copysign(y + (b - y) * (u - x) / (a - x), deg)
    raise ValueError("节点范围不足")


class Anchor:
    def __init__(self):
        self.samples = deque()
        self.lock = None

    def push(self, t, x, c):
        q = self.samples
        if q and (
            abs(x - q[-1][1]) > c["releaseDps"] * (t - q[-1][0])
            or self.lock is not None
            and abs(x - self.lock) > c["unlockDeg"]
        ):
            q.clear()
            self.lock = None
        q.append((t, x))
        w = c["windowMs"] / 1000
        while len(q) > 1 and t - q[1][0] >= w - 1e-9:
            q.popleft()
        if self.lock is None and len(q) >= 5 and t - q[0][0] >= w - 1e-9:
            vals = [v for _, v in q]
            if max(vals) - min(vals) <= c["lockDeg"]:
                self.lock = median(vals)
        return x if self.lock is None else self.lock
