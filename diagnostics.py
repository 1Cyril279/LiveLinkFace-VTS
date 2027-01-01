import math
from collections import deque

WARN = "眼嘴在动，头部三轴持续为零。请检查 iPhone → Live Link Face → 流送头部旋转（Stream Head Rotation），再重新开启 LIVE。"
KEYS = ("HeadYaw", "HeadPitch", "HeadRoll", "JawOpen", "EyeBlinkLeft", "EyeBlinkRight")


class Head:
    def __init__(self):
        self.buckets = deque()
        self.last = self.frame = self.clear = None
        self.streak = [0] * 3
        self.alert = False
        self.status = "等待手机数据"
        self.span = (0, 0, 0)
        self.until = -1

    def push(self, f, now):
        if self.last is not None and now - self.last > 0.25:
            self.__init__()
        if f == self.frame:
            return False
        self.frame, self.last = f, now
        v = [f.values[k] for k in KEYS]
        self.streak = [n + 1 if abs(math.degrees(x)) > 0.2 else 0 for n, x in zip(self.streak, v)]
        q = self.buckets
        if not q or int(now * 10) != int(q[-1][0] * 10):
            q.append([now, 0, v, v])
        b = q[-1]
        b[1] += 1
        b[2] = list(map(min, b[2], v))
        b[3] = list(map(max, b[3], v))
        while now - q[0][0] > 10:
            q.popleft()
        if self.alert and max(self.streak) >= 3:
            self.alert = False
            self.until = now
        if now < self.until:
            return False
        self.until = now + 0.09
        lo = list(map(min, zip(*(r[2] for r in q))))
        hi = list(map(max, zip(*(r[3] for r in q))))
        ranges = [a - b for a, b in zip(hi, lo)]
        self.span = tuple(map(math.degrees, ranges[:3]))
        elapsed = now - q[0][0]
        ready = elapsed >= 9.8 and sum(r[1] for r in q) >= 150
        warn = ready and max(map(abs, lo[:3] + hi[:3])) <= 1e-5 and max(ranges[3:]) >= 0.15
        new = warn and not self.alert
        if warn:
            self.alert = True
            self.clear = None
        elif self.clear is None:
            self.clear = now
        elif now - self.clear >= 1:
            self.alert = False
        moving = " ".join(k for k, x in zip(KEYS, self.span) if x >= 0.2)
        self.status = (
            WARN
            if self.alert
            else f"采样 {elapsed:.1f}s / 10s，请转脸、点头、歪头"
            if not ready
            else ("有变化 · " + moving if moving else "尚未观察到明显转动")
        )
        return new
